"""Feature acceptance through FastAPI, DBOS and real isolated Git worktrees."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import feature, feature_io
from sdlc_graph.api import app
from sdlc_graph.feature import (
    FeatureActions,
    FeatureProject,
    Plan,
    _finding_limit,
    _review_diff_chunks,
)
from sdlc_graph.feature_flows import FEATURE_GRAPH
from sdlc_graph.feature_review import CandidateReview, checklist
from sdlc_graph.harness import WorktreeHarness
from sdlc_graph.runners import NativeHarness

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


def test_review_diff_chunks_cover_large_file_sets(tmp_path, monkeypatch):
    repo = tmp_path / "features" / "chunk-review" / "repository.git"
    repo.mkdir(parents=True)
    git = WorktreeHarness._git
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Review test")
    git(repo, "config", "user.email", "review@example.invalid")
    files = repo / "src"
    files.mkdir()
    for index in range(43):
        (files / f"module_{index:02}.ts").write_text(
            "\n".join(f"export const value_{index}_{line} = {line};" for line in range(45)) + "\n"
        )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Base")
    base = git(repo, "rev-parse", "HEAD").strip().decode()
    for index in range(43):
        path = files / f"module_{index:02}.ts"
        additions = "\n".join(
            f"export const added_{index}_{line} = {line};" for line in range(35)
        )
        path.write_text(path.read_text() + additions + "\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Large candidate")
    candidate = git(repo, "rev-parse", "HEAD").strip().decode()
    requests = []

    class FakeRunner:
        def inspect(self, request, schema):
            assert schema is CandidateReview
            requests.append(request)
            # Every chunk independently finds the same anchor with different
            # wording; the reviewer must return it once.
            return CandidateReview.model_validate(
                {
                    "findings": [
                        {
                            "criterion": "AC-01",
                            "evidence": {
                                "path": "src/module_00.ts",
                                "line": 1,
                                "quote": "export const value_0_0 = 0;",
                            },
                            "requested_outcome": f"Preserve the contract ({len(requests)}).",
                            "constraint": None,
                        }
                    ]
                }
            )

    monkeypatch.setattr(FeatureActions, "runner", property(lambda _: FakeRunner()))
    action = FeatureActions(
        "chunk-review",
        "root/acceptance",
        1,
        tmp_path,
        {
            "base_sha": base,
            "review_policy": 2,
            "spec": {"title": "Review", "brief": "Review chunks", "acceptance": ["Check all files"]},
        },
        {"implement": {"commit_sha": candidate}},
    )
    result = action._structured_review("acceptance")
    assert len(requests) > 1
    assert all(len(request.prompt.encode()) < 26_000 for request in requests)
    assert all("Changed files in the complete candidate" in request.prompt for request in requests)
    assert result.output["diff_chunks"] == len(requests)
    assert result.output["status"] == "block"
    assert len(result.output["findings"]) == 1
    assert result.output["findings"][0]["evidence"]["line"] == 1


def test_review_diff_chunks_cover_large_single_file():
    lines = [b"diff --git a/file.txt b/file.txt\n", b"index 000..111 100644\n",
             b"--- a/file.txt\n", b"+++ b/file.txt\n", b"@@ -1 +1 @@\n"]
    lines.extend(f"+unique-line-{index:05d}-payload\n".encode() for index in range(2000))
    chunks = _review_diff_chunks(b"".join(lines), limit=1200)
    assert len(chunks) > 1
    assert all(len(chunk) <= 1200 for chunk in chunks)
    joined = b"".join(chunks)
    for index in (0, 999, 1999):
        assert f"+unique-line-{index:05d}-payload".encode() in joined


def test_review_finding_limit_scales_with_chunked_reviews():
    # A single-diff review keeps its original budget; chunked reviews scale up,
    # but stay within what the repair prompt can carry.
    assert _finding_limit(1) == 12
    assert _finding_limit(3) == 18
    assert _finding_limit(8) == 48
    assert _finding_limit(100) == 48


def test_project_policy_accepts_full_repository_scope(tmp_path):
    project = FeatureProject.model_validate(
        {
            "name": "Stratus",
            "checkout": tmp_path,
            "base_branch": "jj:@-",
            "allowed_paths": ["*"],
            "check_image": "python:3.12-alpine",
            "checks": [{"name": "Smoke", "argv": ["true"]}],
        }
    )
    assert project.allowed_paths == ["*"]


def _source_checkout_with_candidate(tmp_path: Path) -> tuple[Path, Path, str]:
    source = tmp_path / "source"
    source.mkdir()
    git = WorktreeHarness._git
    git(source, "init", "-b", "main")
    (source / "modules").mkdir()
    (source / "modules" / "example.py").write_text("VALUE = 1\n")
    (source / "notes.txt").write_text("keep me\n")
    git(source, "add", ".")
    git(source, "commit", "-m", "Base")
    target = source / "modules" / "example.py"
    target.write_text("VALUE = 2\n")
    content = git(source, "diff", "--binary", "--no-ext-diff")
    target.write_text("VALUE = 1\n")
    # The patch lives outside the checkout so applying it adds no stray files.
    patch = tmp_path / "candidate.patch"
    patch.write_bytes(content)
    return source, patch, hashlib.sha256(content).hexdigest()


def test_apply_patch_lands_the_verified_diff_on_the_source_workspace(tmp_path):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    git = WorktreeHarness._git
    base = git(source, "rev-parse", "HEAD").strip()
    # An unrelated local edit must survive the handoff.
    (source / "notes.txt").write_text("local edit\n")
    applied = feature_io.apply_patch(source, patch, expected_sha=digest)
    assert applied == {"files": ["modules/example.py"], "patch_sha256": digest}
    assert (source / "modules" / "example.py").read_text() == "VALUE = 2\n"
    assert (source / "notes.txt").read_text() == "local edit\n"
    status = git(source, "status", "--porcelain").decode().splitlines()
    assert status == [" M modules/example.py", " M notes.txt"]
    assert git(source, "rev-parse", "HEAD").strip() == base


def test_apply_patch_refuses_conflicting_local_edits(tmp_path):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    (source / "modules" / "example.py").write_text("VALUE = 99\n")
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="does not apply cleanly"
    ):
        feature_io.apply_patch(source, patch, expected_sha=digest)
    assert (source / "modules" / "example.py").read_text() == "VALUE = 99\n"


def test_apply_patch_validates_the_patch_and_checkout(tmp_path):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="no longer stored"
    ):
        feature_io.apply_patch(source, tmp_path / "missing.patch", expected_sha=digest)
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="does not match"
    ):
        feature_io.apply_patch(source, patch, expected_sha="0" * 64)
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="root of its Git checkout"
    ):
        feature_io.apply_patch(source / "modules", patch, expected_sha=digest)
    assert (source / "modules" / "example.py").read_text() == "VALUE = 1\n"


def test_apply_and_commit_creates_a_local_commit_on_the_base_branch(tmp_path):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    git = WorktreeHarness._git
    base = git(source, "rev-parse", "HEAD").strip().decode()
    (source / "untracked.txt").write_text("leave me\n")
    committed = feature_io.apply_and_commit(
        source,
        patch,
        expected_sha=digest,
        branch="main",
        candidate_sha="c" * 40,
        title="Set the example target",
        run_id="run-1",
    )
    assert committed["files"] == ["modules/example.py"]
    assert committed["patch_sha256"] == digest
    assert committed["commit_sha"] != base
    assert git(source, "rev-parse", "HEAD").strip().decode() == committed["commit_sha"]
    assert git(source, "rev-parse", "HEAD^").strip().decode() == base
    assert (source / "modules" / "example.py").read_text() == "VALUE = 2\n"
    assert (source / "notes.txt").read_text() == "keep me\n"
    assert (source / "untracked.txt").read_text() == "leave me\n"
    assert git(source, "status", "--porcelain").decode().splitlines() == [
        "?? untracked.txt"
    ]
    message = git(source, "log", "-1", "--format=%B").decode()
    assert "Set the example target" in message
    assert f"Verified candidate: {'c' * 40}" in message
    assert "Feature run: run-1" in message


def test_apply_and_commit_refuses_dirty_or_wrong_branch(tmp_path):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    git = WorktreeHarness._git
    base = git(source, "rev-parse", "HEAD").strip().decode()
    (source / "modules" / "example.py").write_text("VALUE = 99\n")
    options = {
        "expected_sha": digest,
        "candidate_sha": "c" * 40,
        "title": "Set the example target",
        "run_id": "run-1",
    }
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="requires a clean source"
    ):
        feature_io.apply_and_commit(source, patch, branch="main", **options)
    assert (source / "modules" / "example.py").read_text() == "VALUE = 99\n"
    assert git(source, "rev-parse", "HEAD").strip().decode() == base

    git(source, "checkout", "--", "modules/example.py")
    git(source, "checkout", "-b", "feature")
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="different branch than main"
    ):
        feature_io.apply_and_commit(source, patch, branch="main", **options)
    git(source, "checkout", "--detach")
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="detached HEAD"
    ):
        feature_io.apply_and_commit(source, patch, branch="main", **options)
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="supports jj:@- or a Git branch"
    ):
        feature_io.apply_and_commit(source, patch, branch="jj:main", **options)
    assert git(source, "rev-parse", "HEAD").strip().decode() == base


def test_apply_and_commit_creates_a_jj_change_on_jj_working_copy(tmp_path):
    import shutil
    if shutil.which("jj") is None:
        pytest.skip("jj is not installed")
    source = tmp_path / "jj-source"
    def jj(*args: str) -> bytes:
        return subprocess.run(
            [
                "jj", "--no-pager", "--repository", str(source),
                "--config", "user.name=Test", "--config", "user.email=test@example.invalid",
                *args,
            ],
            check=True, capture_output=True, timeout=30,
        ).stdout
    subprocess.run(
        ["jj", "git", "init", "--colocate", str(source)],
        check=True, capture_output=True, timeout=30,
    )
    (source / "modules").mkdir()
    (source / "modules" / "example.py").write_text("VALUE = 1\n")
    (source / "notes.txt").write_text("keep me\n")
    jj("commit", "-m", "Base")
    base = jj("log", "--no-graph", "-r", "@-", "-T", "commit_id").decode().strip()
    patch_bytes = (
        b"diff --git a/modules/example.py b/modules/example.py\n"
        b"--- a/modules/example.py\n"
        b"+++ b/modules/example.py\n"
        b"@@ -1 +1 @@\n"
        b"-VALUE = 1\n"
        b"+VALUE = 2\n"
    )
    patch = tmp_path / "jj.patch"
    patch.write_bytes(patch_bytes)
    digest = hashlib.sha256(patch_bytes).hexdigest()

    committed = feature_io.apply_and_commit(
        source, patch, expected_sha=digest, branch="jj:@-",
        candidate_sha="c" * 40, title="Set the example target", run_id="run-jj",
    )
    assert committed["files"] == ["modules/example.py"]
    assert committed["commit_sha"] != base
    assert jj("log", "--no-graph", "-r", "@-", "-T", "commit_id").decode().strip() == committed["commit_sha"]
    assert jj("log", "--no-graph", "-r", "@--", "-T", "commit_id").decode().strip() == base
    assert jj("diff", "--name-only") == b""
    assert (source / "modules" / "example.py").read_text() == "VALUE = 2\n"
    message = jj("log", "--no-graph", "-r", "@-", "-T", "description").decode()
    assert "Set the example target" in message
    assert f"Verified candidate: {'c' * 40}" in message
    assert "Feature run: run-jj" in message

    (source / "notes.txt").write_text("dirty\n")
    with pytest.raises(feature_io.FeatureInfrastructureError, match="clean source workspace"):
        feature_io.apply_and_commit(
            source, patch, expected_sha=digest, branch="jj:@-",
            candidate_sha="c" * 40, title="Set", run_id="run-jj",
        )


def test_apply_and_commit_restores_checkout_when_commit_fails(tmp_path, monkeypatch):
    source, patch, digest = _source_checkout_with_candidate(tmp_path)
    real = WorktreeHarness._git
    base = real(source, "rev-parse", "HEAD").strip().decode()

    def git(repo, *args, **kwargs):
        if args and args[0] == "commit":
            raise feature.HarnessError("commit failed")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(WorktreeHarness, "_git", staticmethod(git))
    with pytest.raises(
        feature_io.FeatureInfrastructureError, match="source workspace was restored"
    ):
        feature_io.apply_and_commit(
            source,
            patch,
            expected_sha=digest,
            branch="main",
            candidate_sha="c" * 40,
            title="Set the example target",
            run_id="run-1",
        )
    assert (source / "modules" / "example.py").read_text() == "VALUE = 1\n"
    assert real(source, "status", "--porcelain") == b""
    assert real(source, "rev-parse", "HEAD").strip().decode() == base


def test_unregistered_feature_is_unavailable(monkeypatch):
    monkeypatch.delenv("SDLC_FEATURE_PROJECTS", raising=False)
    with closing(TestClient(app, base_url="http://127.0.0.1")) as client:
        assert client.get("/api/feature-projects").json() == []
        assert (
            client.post(
                "/api/runs", json={"graph_id": FEATURE_GRAPH, "mode": "codex"}
            ).status_code
            == 422
        )


def _wait_for(client, run_id, status):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200
        run = response.json()
        if run["status"] == status:
            return run
        assert run["status"] not in {"failed", "rejected", "succeeded"}, run["error"]
        time.sleep(0.1)
    pytest.fail(f"Timed out waiting for {status}: {run['status']}")


@pytest.mark.integration
@pytest.mark.parametrize(
    "scenario",
    [
        "repair",
        "disagreement",
        "evidence",
        "check_infrastructure",
        "source_changed",
        "apply_handoff",
        "commit_handoff",
    ],
)
def test_feature_review_routing(monkeypatch, tmp_path, database_url, scenario):
    source = tmp_path / "source"
    source.mkdir()
    git = WorktreeHarness._git
    git(source, "init", "-b", "main")
    (source / "modules").mkdir()
    (source / "modules" / "example.py").write_text("VALUE = 1\n")
    (source / ".gitattributes").write_text("modules/example.py export-ignore\n")
    git(source, "add", ".")
    git(source, "commit", "-m", "Base")
    base = git(source, "rev-parse", "HEAD").strip()
    # Work in the committed project and preserve existing local edits.
    (source / "modules" / "example.py").write_text("VALUE = 99\n")

    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "allowed_paths": ["modules"],
                "check_image": "fixture:locally-available",
                "checks": [
                    {"name": "Acceptance suite", "argv": ["python", "-m", "unittest"]}
                ],
            }
        )
    )
    monkeypatch.delenv("SDLC_FEATURE_PROJECTS", raising=False)
    monkeypatch.setenv("SDLC_FEATURE_WORKSPACE_ROOTS", str(tmp_path))
    monkeypatch.setenv("SDLC_FEATURE_WORKSPACE_POLICY", str(policy))
    monkeypatch.setenv("SDLC_DATABASE_URL", database_url)
    monkeypatch.setenv("SDLC_GRAPH_DIR", str(WORKFLOWS))
    monkeypatch.setenv("SDLC_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", "true")
    monkeypatch.delenv("SDLC_ENABLE_CODEX", raising=False)

    restoring = False

    def fake_inspect(self, request, schema):
        assert self.name == "pi"
        if schema is Plan:
            assert (
                self.worktrees.read_file(request.base_ref, "modules/example.py")
                == "VALUE = 1\n"
            )
            return Plan(
                summary="Update the example",
                tasks=["Update VALUE"],
                verification=["Verify VALUE"],
            )
        assert schema is CandidateReview
        assert "Candidate diff" in request.prompt
        code = self.worktrees.read_file(request.base_ref, "modules/example.py")
        acceptance = "as the acceptance reviewer" in request.prompt
        finding = {
            "criterion": "AC-02",
            "evidence": {"path": "modules/example.py", "line": 1, "quote": "VALUE = 2"},
            "requested_outcome": "Add an explanatory comment",
            "constraint": None,
        }
        if scenario == "evidence" and not restoring and acceptance:
            finding["evidence"]["quote"] = "Unrelated past candidate"
        elif scenario == "disagreement" and '"version": 1' in request.prompt:
            finding["constraint"] = {
                "subject": "comment",
                "when": "value-updates",
                "direction": "require" if acceptance else "forbid",
            }
            finding["requested_outcome"] = (
                "Keep the comment" if acceptance else "Omit the comment"
            )
        elif not (
            scenario in {"repair", "apply_handoff", "commit_handoff"}
            and acceptance
            and "#" not in code
        ):
            if scenario == "disagreement":
                assert (
                    '"version": 2' in request.prompt
                    and '"direction": "forbid"' in request.prompt
                )
            return CandidateReview(findings=[])
        return CandidateReview.model_validate({"findings": [finding]})

    def fake_coding(self, request):
        def edit(checkout):
            feedback = request.prompt.partition(
                "Fix these findings on the current candidate: "
            )[2]
            content = (
                "VALUE = 0\n"
                if scenario in {"repair", "apply_handoff", "commit_handoff"}
                else "VALUE = 2\n"
            )
            if "Acceptance suite" in feedback:
                content = "VALUE = 2\n"
            if "explanatory comment" in feedback:
                content = "# Required feature value\nVALUE = 2\n"
            (checkout / "modules" / "example.py").write_text(content)

        return self.worktrees.apply(request, edit)

    def fake_check(source_archive, **settings):
        assert settings["argv"] == ["python", "-m", "unittest"]
        assert settings["image"] == "sha256:" + "a" * 64
        with tarfile.open(fileobj=source_archive) as archive:
            member = archive.extractfile("modules/example.py")
            assert member is not None
            code = member.read()
        if scenario == "check_infrastructure" and b"VALUE = 2" in code:
            return 124, "The sandbox timed out."
        return (
            (1, "Acceptance assertion failed")
            if b"VALUE = 0" in code
            else (0, "Passed")
        )

    monkeypatch.setattr(NativeHarness, "inspect", fake_inspect)
    monkeypatch.setattr(NativeHarness, "run", fake_coding)
    monkeypatch.setattr(feature, "isolated_check", fake_check)
    monkeypatch.setattr(
        feature, "resolve_check_image", lambda image: "sha256:" + "a" * 64
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/feature-runners").json()["default"] == "pi"
        assert client.get("/api/feature-workspaces/config").json() == {
            "roots": [str(tmp_path.resolve())]
        }
        escaped = tmp_path / "outside"
        escaped.symlink_to(tmp_path.parent, target_is_directory=True)
        for invalid in (escaped, source / "modules"):
            assert (
                client.post(
                    "/api/feature-workspaces",
                    json={"name": "Invalid", "path": str(invalid)},
                ).status_code
                == 422
            )
        registered = client.post(
            "/api/feature-workspaces", json={"name": "Example", "path": str(source)}
        )
        assert registered.status_code == 201, registered.text
        project = registered.json()
        assert project in client.get("/api/feature-projects").json()
        location = client.get(f"/api/feature-projects/{project['id']}/run-options").json()
        assert location["base_ref"] == "main"
        assert location["default_run_in"] == "managed"
        assert location["options"] == [{"id": "managed", "name": "Kata-managed worktree", "directory": None}]

        graph = client.get(f"/api/graphs/{FEATURE_GRAPH}").json()
        graph["id"] = "feature-flow-repair-test"
        existing = client.get(f"/api/graphs/{graph['id']}")
        expected = existing.json()["version"] if existing.status_code == 200 else 0
        graph["nodes"]["repair"]["max_visits"] = 4
        forged = json.loads(json.dumps(graph))
        next(edge for edge in forged["edges"] if edge["source"] == "draft")[
            "target"
        ] = "accept"
        assert (
            client.post("/api/feature-flows/validate", json=forged).status_code == 422
        )
        assert client.post("/api/feature-flows/validate", json=graph).status_code == 200
        revision = client.post(
            "/api/feature-flows", json={"graph": graph, "expected_version": expected}
        )
        assert revision.status_code == 201, revision.text
        assert revision.json()["version"] == expected + 1
        assert (
            client.post(
                "/api/feature-flows",
                json={"graph": graph, "expected_version": expected},
            ).status_code
            == 409
        )
        assert (
            client.post("/api/runs", json={"graph_id": graph["id"]}).status_code == 422
        )
        request = {
            "project": project["id"],
            "flow_id": graph["id"],
            "flow_version": expected + 1,
            "spec": {
                "title": "Set the example target",
                "brief": "Update VALUE and explain why the new value is used.",
                "acceptance": [
                    "VALUE equals 2",
                    "The new value has an explanatory comment",
                ],
            },
        }
        assert client.post("/api/features", json={**request, "expected_base_sha": "0" * 40}).status_code == 409
        assert client.post("/api/features", json={**request, "run_in": "/unapproved"}).status_code == 422
        response = client.post("/api/features", json={
            **request, "run_in": "managed", "expected_base_sha": location["base_sha"],
        })
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        base_path = f"/api/runs/{run_id}"
        if scenario in {"evidence", "check_infrastructure"}:
            failed = _wait_for(client, run_id, "failed")
            assert "evidence_failed" in failed["error"]
            assert failed["result"]["outputs"]["checks"]["status"] == (
                "pass" if scenario == "evidence" else "evidence_failure"
            )
            assert "repair" not in failed["result"]["outputs"]
            assert "package" not in failed["result"]["outputs"]
            assert client.get(f"{base_path}/feature-patch").status_code == 404
            if scenario == "check_infrastructure":
                # Continue from the failing gate instead of redoing the whole run.
                proceed = client.post(
                    f"{base_path}/proceed",
                    json={"request_id": str(uuid4()), "runner": "pi"},
                )
                assert proceed.status_code == 202, proceed.text
                continued_id = proceed.json()["id"]
                assert continued_id != run_id
                continued = _wait_for(client, continued_id, "failed")
                assert "evidence_failed" in continued["error"]
                assert set(continued["inputs"]["_sdlc_seed_outputs"]) == {
                    "plan",
                    "implement",
                    "checks",
                }
                assert (
                    continued["result"]["outputs"]["implement"]["commit_sha"]
                    == failed["result"]["outputs"]["implement"]["commit_sha"]
                )
                continued_events = client.get(
                    f"/api/runs/{continued_id}/events"
                ).json()
                started = {
                    event["node_id"]
                    for event in continued_events
                    if event["kind"] == "node.started"
                }
                assert "checks" in started
                assert "plan" not in started and "implement" not in started
                return
            candidate = failed["result"]["outputs"]["implement"]["commit_sha"]
            digest = checklist(request["spec"]["acceptance"])["digest"]
            assert (
                client.post(
                    f"{base_path}/resume-integration",
                    json={"candidate": candidate, "checklist_digest": "a" * 64},
                ).status_code
                == 409
            )
            restoring = True
            payload = {"candidate": candidate, "checklist_digest": digest}
            restored = client.post(f"{base_path}/resume-integration", json=payload)
            assert restored.status_code == 202, restored.text
            assert (
                client.post(f"{base_path}/resume-integration", json=payload).json()
                == restored.json()
            )
            resumed = _wait_for(client, restored.json()["id"], "waiting_approval")
            assert resumed["graph"]["entry"] == "resume"
            assert (
                resumed["inputs"]["_sdlc_feature"]["resume"]["candidate"] == candidate
            )
            rows = client.get(f"/api/runs/{resumed['id']}/artifacts").json()
            assert any(
                item["kind"] == "feature-checkpoint"
                and item["data"]["source_run"] == run_id
                for item in rows
            )
            assert any(
                item["kind"] == "feature-checks"
                and item["data"].get("source_run") == run_id
                for item in rows
            )
            assert all(
                item["node_id"] not in {"baseline", "plan", "implement", "repair"}
                for item in rows
            )
            return
        if scenario == "disagreement":
            pending = _wait_for(client, run_id, "needs_decision")
            assert pending["status"] == "needs_decision"
            (gate,) = client.get(f"{base_path}/approvals").json()
            assert gate["node_id"] == "needs_decision"
            (artifact,) = [
                item
                for item in client.get(f"{base_path}/artifacts").json()
                if item["id"] in gate["artifact_ids"]
            ]
            assert artifact["data"]["route"] == "needs_decision"
            assert set(artifact["data"]["positions"]) == {
                "acceptance",
                "maintainability",
            }
            assert client.get(f"{base_path}/feature-patch").status_code == 404
            assert (
                client.post(
                    f"{base_path}/approvals/{gate['id']}",
                    json={
                        "approved": False,
                        "actor": "Fixture reviewer",
                    },
                ).status_code
                == 202
            )
            _wait_for(client, run_id, "waiting_approval")
            events = client.get(f"{base_path}/events").json()
            for stage, count in {
                "baseline": 1,
                "plan": 1,
                "implement": 1,
                "checks": 2,
                "acceptance": 2,
                "maintainability": 2,
                "repair": 0,
            }.items():
                assert (
                    sum(
                        event["kind"] == "node.started" and event["node_id"] == stage
                        for event in events
                    )
                    == count
                )
            return
        paused = _wait_for(client, run_id, "waiting_approval")
        if scenario == "source_changed":
            git(source, "commit", "--allow-empty", "-m", "New base")
            (gate,) = client.get(f"{base_path}/approvals").json()
            assert (
                client.post(
                    f"{base_path}/approvals/{gate['id']}",
                    json={
                        "approved": True,
                        "actor": "Fixture reviewer",
                    },
                ).status_code
                == 202
            )
            failed = _wait_for(client, run_id, "failed")
            assert "FeatureCandidateError" in failed["error"]
            assert "accept" not in failed["result"]["outputs"]
            return
        assert paused["inputs"]["_sdlc_feature"]["runner"] == "pi"
        assert paused["graph_version"] == expected + 1
        assert paused["graph"]["nodes"]["repair"]["max_visits"] == 4
        graph["nodes"]["repair"]["max_visits"] = 5
        assert (
            client.post(
                "/api/feature-flows",
                json={"graph": graph, "expected_version": expected + 1},
            ).status_code
            == 201
        )
        assert client.post("/api/features", json=request).status_code == 409
        assert client.get(base_path).json()["graph_version"] == expected + 1
        archive = client.get(f"{base_path}/openspec")
        assert archive.status_code == 200
        assert archive.content == client.get(f"{base_path}/openspec").content
        with ZipFile(io.BytesIO(archive.content)) as documents:
            assert {name.split("/", 3)[-1] for name in documents.namelist()} == {
                ".openspec.yaml",
                "proposal.md",
                "design.md",
                "tasks.md",
                "specs/feature/spec.md",
            }
            spec = next(
                name for name in documents.namelist() if name.endswith("/spec.md")
            )
            assert b"VALUE equals 2" in documents.read(spec)
        artifacts = client.get(f"{base_path}/artifacts").json()
        (candidate,) = [
            artifact
            for artifact in artifacts
            if artifact["kind"] == "feature-candidate"
        ]
        (handoff,) = [
            artifact for artifact in artifacts if artifact["kind"] == "feature-handoff"
        ]
        assert handoff["parent_ids"] == [candidate["id"]]
        patch = client.get(f"{base_path}/feature-patch")
        assert patch.status_code == 200
        assert b"+VALUE = 2" in patch.content
        assert b"+# Required feature value" in patch.content
        assert (
            hashlib.sha256(patch.content).hexdigest()
            == candidate["data"]["patch_sha256"]
        )
        events = client.get(f"{base_path}/events").json()
        assert any(
            event["kind"] == "edge.selected"
            and event["data"].get("source") == "checks"
            and event["data"].get("target") == "repair"
            for event in events
        )
        assert any(
            event["kind"] == "edge.selected"
            and event["data"].get("source") == "review_route"
            and event["data"].get("target") == "repair"
            for event in events
        )
        assert not any(artifact["kind"] == "feature-outcome" for artifact in artifacts)
        (approval,) = client.get(f"{base_path}/approvals").json()
        assert approval["artifact_ids"] == [handoff["id"]]
        assert approval["node_id"] == "outcome_review"
        assert approval["handoff"] is None
        if scenario in {"apply_handoff", "commit_handoff"}:
            # The patch can only land where the source checkout is clean.
            git(source, "checkout", "--", "modules/example.py")
            decision = {
                "approved": True,
                "actor": "Fixture reviewer",
                "handoff": "apply" if scenario == "apply_handoff" else "commit",
            }
        else:
            # A handoff the project policy cannot honor is rejected before recording.
            unavailable = client.post(
                f"{base_path}/approvals/{approval['id']}",
                json={"approved": True, "actor": "Fixture reviewer", "handoff": "pr"},
            )
            assert unavailable.status_code == 409
            decision = {"approved": True, "actor": "Fixture reviewer"}
        accepted = client.post(
            f"{base_path}/approvals/{approval['id']}", json=decision
        )
        assert accepted.status_code == 202
        if scenario in {"apply_handoff", "commit_handoff"}:
            [recorded] = [
                row
                for row in client.get(f"{base_path}/approvals").json()
                if row["id"] == approval["id"]
            ]
            assert recorded["handoff"] == (
                "apply" if scenario == "apply_handoff" else "commit"
            )
        _wait_for(client, run_id, "succeeded")
        (outcome,) = [
            artifact
            for artifact in client.get(f"{base_path}/artifacts").json()
            if artifact["kind"] == "feature-outcome"
        ]
        assert outcome["data"]["commit_sha"] == candidate["data"]["commit_sha"]
        assert outcome["data"]["approval_id"] == approval["id"]
        assert outcome["data"]["handoff"] == (
            "apply"
            if scenario == "apply_handoff"
            else "commit"
            if scenario == "commit_handoff"
            else "patch"
        )
        assert outcome["uri"].endswith("/feature-patch")
        if scenario == "apply_handoff":
            assert outcome["data"]["applied"] == {
                "files": ["modules/example.py"],
                "patch_sha256": candidate["data"]["patch_sha256"],
            }
        if scenario == "commit_handoff":
            committed = outcome["data"]["committed"]
            assert committed["files"] == ["modules/example.py"]
            assert committed["patch_sha256"] == candidate["data"]["patch_sha256"]
            assert committed["commit_sha"] != base
            assert (
                git(source, "rev-parse", "HEAD").strip().decode()
                == committed["commit_sha"]
            )

    if scenario == "commit_handoff":
        # The approved patch is committed on the base branch with a clean tree.
        assert git(source, "rev-parse", "HEAD").strip().decode() != base
        assert (source / "modules" / "example.py").read_text() == (
            "# Required feature value\nVALUE = 2\n"
        )
        assert git(source, "status", "--porcelain") == b""
        return
    assert git(source, "rev-parse", "HEAD").strip() == base
    if scenario == "apply_handoff":
        # The approved patch landed in the source checkout without a commit.
        assert (source / "modules" / "example.py").read_text() == (
            "# Required feature value\nVALUE = 2\n"
        )
        assert git(source, "status", "--porcelain").decode().splitlines() == [
            " M modules/example.py"
        ]
    else:
        assert (source / "modules" / "example.py").read_text() == "VALUE = 99\n"


def test_check_container_uses_no_candidate_host_mounts(monkeypatch, tmp_path):
    commands = []

    def run(command, **_options):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    def check(command, _archive, _timeout):
        commands.append(command)
        return 0, "check result"

    monkeypatch.setattr(feature_io.subprocess, "run", run)
    monkeypatch.setattr(feature_io, "_run_check", check)
    archive = tmp_path / "candidate.tar"
    archive.write_bytes(b"tar input")
    with archive.open("rb") as stream:
        assert feature_io.isolated_check(
            stream,
            image="project:test",
            argv=["python", "-m", "unittest"],
            timeout=30,
            operation="fixture",
        ) == (0, "check result")
    _, command = commands
    assert command[command.index("--network") + 1] == "none"
    assert (
        "--read-only" in command
        and "--privileged" not in command
        and "--volume" not in command
    )
    assert command[command.index("--user") + 1] == "65534:65534"
    assert "HOME=/check-home" in command
    for path in ("/workspace", "/check-home"):
        mount = next(arg for arg in command if arg.startswith(f"{path}:"))
        assert {"mode=0700", "uid=65534", "gid=65534", "nodev"} <= set(mount.split(","))
    assert command[-3:] == ["python", "-m", "unittest"]


def test_check_capture_retains_only_a_bounded_tail(tmp_path):
    archive = tmp_path / "candidate.tar"
    archive.touch()
    with archive.open("rb") as stream:
        code, tail = feature_io._run_check(
            [sys.executable, "-c", "print('x' * 100_000); print('final check output')"],
            stream,
            5,
        )
    assert code == 0
    assert len(tail) == 6000
    assert tail.endswith("final check output\n")


def test_draft_replay_reuses_same_candidate(monkeypatch, tmp_path):
    repo = "example/project"
    calls = []
    pr = []

    def git(_path, *args, **kwargs):
        assert kwargs["github_auth"] is True
        calls.append(args)
        if args[-1] == "refs/heads/main":
            return b"base\trefs/heads/main\n"
        return b""

    def gh(_path, *args):
        assert args[args.index("--repo") + 1] == f"github.com/{repo}"
        if args[:2] == ("pr", "list"):
            return json.dumps(pr).encode()
        assert "--draft" in args
        pr.append(
            {
                "url": f"https://github.com/{repo}/pull/42",
                "headRefOid": "verified",
                "isCrossRepository": False,
                "isDraft": True,
                "state": "OPEN",
            }
        )
        return b""

    monkeypatch.setattr(WorktreeHarness, "_git", staticmethod(git))
    monkeypatch.setattr(feature_io, "_gh", gh)
    for _ in range(2):
        url = feature_io.publish_draft(
            tmp_path,
            repository=repo,
            base_branch="main",
            branch="sdlc-feature/run",
            base_sha="base",
            commit="verified",
            title="Feature",
            body="Evidence",
        )
        assert url.endswith("/pull/42")
    assert sum("push" in command for command in calls) == 1
    assert any(
        "--force-with-lease=refs/heads/sdlc-feature/run:" in command
        for command in calls
    )
    pr[0]["url"] = f"https://example.invalid/{repo}/pull/42"
    with pytest.raises(feature_io.FeatureInfrastructureError):
        feature_io.publish_draft(
            tmp_path,
            repository=repo,
            base_branch="main",
            branch="sdlc-feature/run",
            base_sha="base",
            commit="verified",
            title="Feature",
            body="Evidence",
        )
    assert sum("push" in command for command in calls) == 1


def test_validate_handoff_rejects_changed_base_before_recording(monkeypatch):
    from fastapi import HTTPException
    from sdlc_graph import api

    approval = {"id": "approval-1", "node_id": "outcome_review"}
    run = {
        "inputs": {
            "_sdlc_feature": {
                "project": "example",
                "base_sha": "a" * 40,
                "project_fingerprint": "old-policy",
            }
        }
    }
    store = SimpleNamespace(
        list_approvals=lambda _run_id: [approval],
        get_run=lambda _run_id: run,
    )
    project = SimpleNamespace(
        id="example",
        base_branch="main",
        github_repo=None,
        fingerprint=lambda: "old-policy",
    )
    monkeypatch.setattr(api.runtime, "get_store", lambda: store)
    monkeypatch.setattr(api, "projects", lambda: {"example": project})
    monkeypatch.setattr(api, "_project_base", lambda _project: "b" * 40)
    with pytest.raises(HTTPException) as raised:
        api._validate_handoff("run-1", "approval-1", "apply")
    assert raised.value.status_code == 409
    assert "base commit or workspace policy changed" in raised.value.detail
