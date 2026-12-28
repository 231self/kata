"""Disposable end-to-end checks for the spec-level local commit grant."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from delivery import BINARY, fixture, request, server


def post(path, body, expected=202):
    return request("/api/" + path, expected, method="POST", payload=body)


def get(run):
    return request("/api/runs/" + run)


def setup(root):
    env, repo, git, base = fixture(root)
    # The second implementation requires the first commit; it cannot apply on base.
    implementation = root / "implement"
    code = implementation.read_text()
    marker = "if title=='retry-implement'"
    assert code.count(marker) == 1
    implementation.write_text(
        code.replace(
            marker,
            """if title=='Other display':
    assert data['supervision']['position']==2
    assert len(data['supervision']['regression_requirements'])==1
    assert 'message SHALL change' in data['supervision']['regression_requirements'][0]
    patch=patch.replace('-before','-after').replace('+after','+second')
"""
            + marker,
        )
    )
    env["KATA_SCRATCH_ROOT"] = str(root / "scratch")
    Path(env["KATA_SCRATCH_ROOT"]).mkdir(mode=0o700)

    return env, repo, git, base


def exercise(root):
    env, repo, git, base = setup(root)

    def drain(*options):
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty", *options],
            env=env,
            check=True,
            timeout=120,
        )

    with server(env):
        snapshot = request("/api/feature-projects/messages/openspec/message")
        selection = {
            "change": "message",
            "digest": snapshot["digest"],
            "requirements": [1, 2],
        }
        launch = {
            "project": "messages",
            "runner": "pi",
            "flow_id": "feature-bootstrap",
            "flow_version": 2,
            "expected_base_sha": base,
            "openspec": selection,
            "authorization": "verified-local-commits",
        }
        for change in [
            {"authorization": None},
            {"handoff": "pr"},
            {"execution": "docker"},
            {"openspec": dict(selection, requirements=[1])},
            {"openspec": dict(selection, requirements=[2, 1])},
            {"openspec": dict(selection, requirements=[1, 1])},
        ]:
            post("supervisors", dict(launch, **change), 422)
        post(
            "supervisors", dict(launch, openspec=dict(selection, digest="invalid")), 409
        )
        post("supervisors", dict(launch, expected_base_sha="0" * 40), 409)
        stopped = post("supervisors", launch)["id"]
        post("supervisors", launch, 409)
        post("runs/" + stopped + "/stop", {})
        drain()
        assert get(stopped)["status"] == "stopped" and git("rev-parse", "HEAD") == base

        stale = post("supervisors", launch)["id"]
        spec = repo / "docs/openspec/changes/message/specs/display/spec.md"
        original = spec.read_text()
        spec.write_text(original.replace("readable", "unreadable"))
        drain()
        assert get(stale)["status"] == "failed" and not get(stale)["steps"]
        assert git("rev-parse", "HEAD") == base
        spec.write_text(original)

        def imported(title):
            md = f"## ADDED Requirements\n\n### Requirement: {title}\nThe message SHALL change.\n"
            draft = post("feature-spec/openspec-preview", {"markdown": md}, 200)
            return dict(
                launch,
                openspec={
                    "change": "imported-spec",
                    "markdown": md,
                    "digest": draft["digest"],
                    "requirements": [1],
                },
            )

        # An ordinary feature never inherits the grant, even if a caller sends it there.
        normal = post(
            "features", dict(launch, openspec=dict(selection, requirements=[1]))
        )["id"]
        drain()
        pending = get(normal)
        assert pending["status"] == "waiting_approval" and not pending.get(
            "supervisor_id"
        )
        post(
            f"runs/{normal}/approvals/{pending['approvals'][0]['id']}",
            {"actor": "kata-supervisor:fake", "approved": True, "handoff": "commit"},
            409,
        )

        failed = post("supervisors", imported("safety-stop"))["id"]
        drain()
        blocked = get(failed)
        assert blocked["status"] == "failed" and not blocked["steps"], blocked.get(
            "error"
        )
        assert get(blocked["plan"][0]["run_id"])["status"] == "failed"
        assert git("rev-parse", "HEAD") == base

        interrupted = post("supervisors", imported("interrupted"))["id"]
        drain()
        retry = get(interrupted)
        assert retry["status"] == "failed", retry["status"]
        children = request(f"/api/runs/{interrupted}/chain")["runs"]
        assert len(children) == 3 and retry["plan"][0]["run_id"] == children[-1]["id"]
        assert all(get(r["id"])["status"] == "failed" for r in children[1:])
        assert git("rev-parse", "HEAD") == base

        # Park implementation on the fixture's explicit ready signal. The child
        # must never commit after parent cancellation or a same-SHA branch swap.
        for action in ("stop", "switch"):
            owner = post("supervisors", imported("stop-active"))["id"]
            with subprocess.Popen(
                [BINARY, "queue:work", "--stop-when-empty"], env=env
            ) as worker:
                try:
                    deadline = time.monotonic() + 45
                    while (
                        not (root / "started").exists()
                        and worker.poll() is None
                        and time.monotonic() < deadline
                    ):
                        time.sleep(0.05)
                    assert (root / "started").exists()
                    child = get(owner)["active_child"]
                    assert child
                    if action == "stop":
                        post("runs/" + owner + "/stop", {})
                    else:
                        git("switch", "-qc", "other")
                finally:
                    (root / "release").touch()
                assert worker.wait(timeout=75) == 0
            (root / "started").unlink()
            (root / "release").unlink()
            assert get(owner)["status"] == ("stopped" if action == "stop" else "failed")
            assert get(child)["status"] == "stopped"
            assert not any(a["status"] == "approved" for a in get(child)["approvals"])
            assert git("rev-parse", "HEAD") == base
            if action == "switch":
                git("switch", "-q", "main")

        # Restart workers at both dispatch boundaries; queued children must keep
        # the exact grant and no completed requirement may run twice.
        owner = post("supervisors", launch)["id"]
        drain("--max-jobs=1")
        dispatched = get(owner)
        assert dispatched["status"] == "running" and dispatched["step_count"] == 0
        first = dispatched["active_child"]
        assert get(first)["status"] == "queued"
        drain("--max-jobs=1")
        midway = get(owner)
        assert midway["step_count"] == 1 and midway["status"] == "running"
        assert midway["plan"][0]["run_id"] == first
        assert midway["plan"][0]["commit"] == git("rev-parse", "HEAD")
        assert get(midway["active_child"])["status"] == "queued"
        request(f"/api/runs/{first}", 409, method="DELETE")
        drain("--concurrency=2")
        parent = get(owner)
        assert parent["plan"][1]["run_id"] == midway["active_child"]
        assert parent["mode"] == "supervisor" and parent["status"] == "succeeded", (
            parent["plan"],
            parent.get("error"),
        )
        assert parent["step_count"] == 2 and parent["active_child"] is None
        head = base
        for index, item in enumerate(parent["plan"], 1):
            child = get(item["run_id"])
            assert child["supervisor_id"] == owner and child["mode"] == "feature"
            assert child["status"] == "succeeded" and child["handoff"] == "commit"
            assert child["inputs"]["_sdlc_feature"]["openspec_source"][
                "requirements"
            ] == [index]
            assert item["base"] == head == git("rev-parse", item["commit"] + "^")
            head = item["commit"]
            assert item["candidate"] == child["candidate"]
            assert len(child["checks"]) == 2 and all(
                c["passed"] and c["candidate"] == item["candidate"]
                for c in child["checks"]
            )
            assert set(child["reviews"]) == {"acceptance", "maintainability"}
            assert all(
                r["passed"] and r["candidate"] == item["candidate"]
                for r in child["reviews"].values()
            )
            (approval,) = child["approvals"]
            assert (
                approval["actor"] == "kata-supervisor:" + owner
                and approval["status"] == "approved"
            )
            assert approval["candidate"] == item["candidate"]
            post(
                f"runs/{child['id']}/approvals/{approval['id']}",
                {"actor": "operator", "approved": True, "handoff": "commit"},
                409,
            )
        assert parent["commit"] == head == git("rev-parse", "HEAD")
        assert (repo / "src/message").read_text() == "second\n"
        assert (spec.parents[2] / "tasks.md").read_text().count("[x]") == 2
        assert not git("status", "--porcelain")
        assert get(normal)["status"] == "waiting_approval"

        # A fresh pasted spec exercises the actual review -> repair -> re-review path.
        git("checkout", base, "--", "src/message")
        git("commit", "-qm", "new fixture")
        fix = post(
            "supervisors",
            dict(imported("supervised"), expected_base_sha=git("rev-parse", "HEAD")),
        )["id"]
        drain()
        repaired = get(fix)
        assert repaired["status"] == "succeeded", repaired.get("error")
        feature = get(repaired["plan"][0]["run_id"])
        assert any(s["node_id"] == "repair" for s in feature["steps"])
        assert sum(s["node_id"] == "checks" for s in feature["steps"]) == 2
        assert feature["approvals"][0]["actor"] == "kata-supervisor:" + fix
        assert feature["approvals"][0]["candidate"] == feature["candidate"]
        # Policy drift after dispatch cannot inherit a previous grant.
        registry = root / "projects.json"
        original_policy = registry.read_text()
        changed = json.loads(original_policy)
        changed["messages"]["name"] = "Changed project"
        pinned = git("rev-parse", "HEAD")
        drift = post("supervisors", dict(launch, expected_base_sha=pinned))["id"]
        drain("--max-jobs=1")
        registry.write_text(json.dumps(changed))
        try:
            drain()
            blocked = get(drift)
            assert blocked["status"] == "failed" and not blocked["steps"]
            assert "run_id" not in blocked["plan"][1]
            assert not get(blocked["plan"][0]["run_id"])["approvals"]
            assert git("rev-parse", "HEAD") == pinned
        finally:
            registry.write_text(original_policy)
        print(
            "Supervisor: scope, stop, drift, manual isolation, blocked review, worker restarts, two ordered commits and repair passed"
        )


def exercise_jj(root):
    env, repo, _, base = setup(root)
    (root / ".jjconfig.toml").write_text(
        '[user]\nname = "Test"\nemail = "test@example.invalid"\n'
    )

    def jj(*args):
        return subprocess.check_output(
            ["jj", *args], cwd=repo, env=env, text=True
        ).strip()

    jj("git", "init", "--colocate")
    registry = root / "projects.json"
    projects = json.loads(registry.read_text())
    projects["messages"]["base_branch"] = "jj:@-"
    registry.write_text(json.dumps(projects))
    with server(env):
        spec = request("/api/feature-projects/messages/openspec/message")
        launch = {
            "authorization": "verified-local-commits",
            "project": "messages",
            "runner": "pi",
            "flow_id": "feature-bootstrap",
            "flow_version": 2,
            "expected_base_sha": base,
            "openspec": {
                "change": "message",
                "digest": spec["digest"],
                "requirements": [1, 2],
            },
        }
        pending = repo / "local-work"
        pending.write_text("uncommitted\n")
        post("supervisors", launch, 409)
        assert pending.read_text() == "uncommitted\n"
        pending.unlink()
        owner = post("supervisors", launch)["id"]
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty"],
            env=env,
            check=True,
            timeout=120,
        )
        parent = get(owner)
        assert parent["status"] == "succeeded", (parent.get("error"), parent["plan"])
        assert (
            jj("log", "--no-graph", "-r", "@-", "-T", "commit_id") == parent["commit"]
        )
        assert jj("log", "--no-graph", "-r", "@---", "-T", "commit_id") == base
        assert not jj("diff", "--summary")
        assert (repo / "src/message").read_text() == "second\n"
        print("Supervisor: verified jj:@- handoffs passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="kata-supervisor-") as temp:
        exercise(Path(temp))
    if "--jj" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="kata-supervisor-jj-") as temp:
            exercise_jj(Path(temp))
