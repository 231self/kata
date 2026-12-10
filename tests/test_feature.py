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
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import feature, feature_io
from sdlc_graph.api import app
from sdlc_graph.feature import (
    Plan,
    Review,
)
from sdlc_graph.feature_flows import FEATURE_GRAPH
from sdlc_graph.harness import WorktreeHarness
from sdlc_graph.runners import NativeHarness

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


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
def test_feature_repairs_and_waits_for_exactly_one_outcome_review(
    monkeypatch, tmp_path, database_url
):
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
        assert schema is Review
        assert "Verified git diff" in request.prompt
        code = self.worktrees.read_file(request.base_ref, "modules/example.py")
        if "acceptance criteria" in request.prompt and "#" not in code:
            return Review(
                findings=["modules/example.py needs a short explanatory comment"]
            )
        return Review(findings=[])

    def fake_coding(self, request):
        def edit(checkout):
            feedback = request.prompt.partition(
                "Fix these findings on the current candidate: "
            )[2]
            content = "VALUE = 0\n"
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
        response = client.post("/api/features", json=request)
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        base_path = f"/api/runs/{run_id}"
        paused = _wait_for(client, run_id, "waiting_approval")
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
            and event["data"].get("source") == "review_join"
            and event["data"].get("target") == "repair"
            for event in events
        )
        assert not any(artifact["kind"] == "feature-outcome" for artifact in artifacts)
        (approval,) = client.get(f"{base_path}/approvals").json()
        assert approval["artifact_ids"] == [handoff["id"]]
        assert approval["node_id"] == "outcome_review"
        accepted = client.post(
            f"{base_path}/approvals/{approval['id']}",
            json={"approved": True, "actor": "Fixture reviewer"},
        )
        assert accepted.status_code == 202
        _wait_for(client, run_id, "succeeded")
        (outcome,) = [
            artifact
            for artifact in client.get(f"{base_path}/artifacts").json()
            if artifact["kind"] == "feature-outcome"
        ]
        assert outcome["data"]["commit_sha"] == candidate["data"]["commit_sha"]
        assert outcome["data"]["approval_id"] == approval["id"]

    assert git(source, "rev-parse", "HEAD").strip() == base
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
