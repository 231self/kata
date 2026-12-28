"""Disposable end-to-end checks for the spec-level local commit grant."""

import json
import subprocess
import sys
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path

from delivery import BINARY, fixture, request, server

WORKER = [BINARY, "queue:work", "--stop-when-empty"]
CHANGE = Path("docs/openspec/changes/message")


def post(path, body, expected=202):
    return request("/api/" + path, expected, method="POST", payload=body)


def get(run_id):
    return request("/api/runs/" + run_id)


def imported(title):
    markdown = f"## ADDED Requirements\n\n### Requirement: {title}\nThe message SHALL change.\n"
    preview = post("feature-spec/openspec-preview", {"markdown": markdown}, 200)
    return {
        "change": "imported-spec",
        "markdown": markdown,
        "digest": preview["digest"],
        "requirements": [1],
    }


def configure_second_requirement(implementation):
    # The second patch must apply on the first commit, never on the original base.
    code = implementation.read_text()
    marker = "if title=='retry-implement'"
    assert code.count(marker) == 1
    second = """if title=='Other display':
    assert data['supervision']['position']==2
    assert len(data['supervision']['regression_requirements'])==1
    assert 'message SHALL change' in data['supervision']['regression_requirements'][0]
    patch=patch.replace('-before','-after').replace('+after','+second')
"""
    implementation.write_text(code.replace(marker, second + marker))


class Scenario(ABC):
    """Each scenario gets its own checkout, registry, worker environment and server."""

    def __init__(self, root):
        self.root = root
        self.env, self.repo, self.git, self.base = fixture(root)
        self.registry = root / "projects.json"
        scratch = root / "scratch"
        scratch.mkdir(mode=0o700)
        self.env["KATA_SCRATCH_ROOT"] = str(scratch)
        configure_second_requirement(root / "implement")

    def run(self):
        with server(self.env):
            snapshot = request("/api/feature-projects/messages/openspec/message")
            self.selection = {
                "change": "message",
                "digest": snapshot["digest"],
                "requirements": [1, 2],
            }
            self.act()
            self.assertions()

    @abstractmethod
    def act(self):
        """Drive the scenario through the public API and real queue worker."""

    @abstractmethod
    def assertions(self):
        """Verify persisted results and checkout effects."""

    def payload(self, **overrides):
        return {
            "project": "messages",
            "runner": "pi",
            "flow_id": "feature-bootstrap",
            "flow_version": 2,
            "expected_base_sha": self.base,
            "openspec": self.selection,
            "authorization": "verified-local-commits",
            **overrides,
        }

    def start(self, **overrides):
        return post("supervisors", self.payload(**overrides))["id"]

    def drain(self, *options):
        subprocess.run([*WORKER, *options], env=self.env, check=True, timeout=120)

    def assert_no_commit(self):
        assert self.git("rev-parse", "HEAD") == self.base

    def assert_blocked(self, parent):
        assert parent["status"] == "failed" and not parent["steps"], parent.get("error")
        self.assert_no_commit()


class InvalidHandoffs(Scenario):
    def act(self):
        for override in (
            {"authorization": None},
            {"handoff": "pr"},
            {"execution": "docker"},
        ):
            post("supervisors", self.payload(**override), 422)
        for ids in ([1], [2, 1], [1, 1]):
            partial = dict(self.selection, requirements=ids)
            post("supervisors", self.payload(openspec=partial), 422)
        stale = dict(self.selection, digest="invalid")
        post("supervisors", self.payload(openspec=stale), 409)
        post("supervisors", self.payload(expected_base_sha="0" * 40), 409)

    def assertions(self):
        self.assert_no_commit()
        assert not self.git("status", "--porcelain")


class QueuedStop(Scenario):
    def act(self):
        self.owner = self.start()
        post("supervisors", self.payload(), 409)
        post(f"runs/{self.owner}/stop", {})
        self.drain()

    def assertions(self):
        assert get(self.owner)["status"] == "stopped"
        self.assert_no_commit()


class SpecDrift(Scenario):
    def act(self):
        self.owner = self.start()
        spec = self.repo / CHANGE / "specs/display/spec.md"
        spec.write_text(spec.read_text().replace("readable", "unreadable"))
        self.drain()

    def assertions(self):
        self.assert_blocked(get(self.owner))


class PolicyDrift(Scenario):
    def act(self):
        self.owner = self.start()
        self.drain("--max-jobs=1")
        projects = json.loads(self.registry.read_text())
        projects["messages"]["name"] = "Changed project"
        self.registry.write_text(json.dumps(projects))
        self.drain()

    def assertions(self):
        parent = get(self.owner)
        self.assert_blocked(parent)
        assert "run_id" not in parent["plan"][1]
        assert not get(parent["plan"][0]["run_id"])["approvals"]


class ManualIsolation(Scenario):
    def act(self):
        # Sending the grant to an ordinary feature must not delegate its outcome.
        single = dict(self.selection, requirements=[1])
        self.manual = post("features", self.payload(openspec=single))["id"]
        self.drain()
        self.assert_pending()
        self.reject_forged_actor()
        self.owner = self.start()
        self.drain()

    def reject_forged_actor(self):
        approval = get(self.manual)["approvals"][0]["id"]
        post(
            f"runs/{self.manual}/approvals/{approval}",
            {"actor": "kata-supervisor:fake", "approved": True, "handoff": "commit"},
            409,
        )

    def assert_pending(self):
        feature = get(self.manual)
        assert feature["status"] == "waiting_approval"
        assert not feature.get("supervisor_id")

    def assertions(self):
        assert get(self.owner)["status"] == "succeeded"
        self.assert_pending()


class BlockedReview(Scenario):
    def act(self):
        self.owner = self.start(openspec=imported("safety-stop"))
        self.drain()

    def assertions(self):
        parent = get(self.owner)
        self.assert_blocked(parent)
        assert get(parent["plan"][0]["run_id"])["status"] == "failed"


class InterruptedChecks(Scenario):
    def act(self):
        self.owner = self.start(openspec=imported("interrupted"))
        self.drain()

    def assertions(self):
        parent = get(self.owner)
        self.assert_blocked(parent)
        chain = request(f"/api/runs/{self.owner}/chain")["runs"]
        assert len(chain) == 3
        assert parent["plan"][0]["run_id"] == chain[-1]["id"]
        assert all(get(run["id"])["status"] == "failed" for run in chain[1:])


class ActiveIntervention(Scenario):
    """Pause at the implementation fixture's ready signal, not a timing guess."""

    def act(self):
        self.owner = self.start(openspec=imported("stop-active"))
        with subprocess.Popen(WORKER, env=self.env) as worker:
            try:
                self.await_implementation(worker)
                self.intervene()
            finally:
                (self.root / "release").touch()
            assert worker.wait(timeout=75) == 0

    def await_implementation(self, worker):
        ready = self.root / "started"
        deadline = time.monotonic() + 45
        while (
            not ready.exists() and worker.poll() is None and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        assert ready.exists(), "Worker did not reach implementation"
        self.child = get(self.owner)["active_child"]
        assert self.child

    @abstractmethod
    def intervene(self):
        """Change authority while the child is still running."""

    def assert_child_cancelled(self):
        child = get(self.child)
        assert child["status"] == "stopped"
        assert not any(a["status"] == "approved" for a in child["approvals"])
        self.assert_no_commit()


class ActiveStop(ActiveIntervention):
    def intervene(self):
        post(f"runs/{self.owner}/stop", {})

    def assertions(self):
        assert get(self.owner)["status"] == "stopped"
        self.assert_child_cancelled()


class SameShaBranchSwitch(ActiveIntervention):
    def intervene(self):
        self.git("switch", "-qc", "other")

    def assertions(self):
        assert get(self.owner)["status"] == "failed"
        self.assert_child_cancelled()


class OrderedCommits(Scenario):
    def act(self):
        self.owner = self.start()
        self.drain("--max-jobs=1")
        self.assert_first_dispatch()
        self.drain("--max-jobs=1")
        self.assert_second_dispatch()
        request(f"/api/runs/{self.first}", 409, method="DELETE")
        self.drain("--concurrency=2")

    def assert_first_dispatch(self):
        parent = get(self.owner)
        assert parent["status"] == "running" and parent["step_count"] == 0
        self.first = parent["active_child"]
        assert get(self.first)["status"] == "queued"

    def assert_second_dispatch(self):
        parent = get(self.owner)
        assert parent["status"] == "running" and parent["step_count"] == 1
        assert parent["plan"][0]["run_id"] == self.first
        assert parent["plan"][0]["commit"] == self.git("rev-parse", "HEAD")
        self.second = parent["active_child"]
        assert get(self.second)["status"] == "queued"

    def assertions(self):
        parent = get(self.owner)
        assert parent["mode"] == "supervisor" and parent["status"] == "succeeded", (
            parent.get("error")
        )
        assert parent["step_count"] == 2 and parent["active_child"] is None
        assert [item["run_id"] for item in parent["plan"]] == [self.first, self.second]
        self.assert_commit_chain(parent)
        assert (self.repo / "src/message").read_text() == "second\n"
        assert (self.repo / CHANGE / "tasks.md").read_text().count("[x]") == 2
        assert not self.git("status", "--porcelain")

    def assert_commit_chain(self, parent):
        head = self.base
        for index, item in enumerate(parent["plan"], 1):
            assert item["base"] == head == self.git("rev-parse", item["commit"] + "^")
            self.assert_feature(get(item["run_id"]), index, item["candidate"])
            head = item["commit"]
        assert parent["commit"] == head == self.git("rev-parse", "HEAD")

    def assert_feature(self, child, index, candidate):
        assert child["supervisor_id"] == self.owner and child["mode"] == "feature"
        assert child["status"] == "succeeded" and child["handoff"] == "commit"
        selection = child["inputs"]["_sdlc_feature"]["openspec_source"]
        assert selection["requirements"] == [index]
        assert child["candidate"] == candidate
        assert len(child["checks"]) == 2
        assert set(child["reviews"]) == {"acceptance", "maintainability"}
        for receipt in [*child["checks"], *child["reviews"].values()]:
            assert receipt["passed"] and receipt["candidate"] == candidate
        self.assert_approval(child, candidate)

    def assert_approval(self, child, candidate):
        (approval,) = child["approvals"]
        assert approval["actor"] == "kata-supervisor:" + self.owner
        assert approval["status"] == "approved" and approval["candidate"] == candidate
        post(
            f"runs/{child['id']}/approvals/{approval['id']}",
            {"actor": "operator", "approved": True, "handoff": "commit"},
            409,
        )


class ReviewRepair(Scenario):
    def act(self):
        self.owner = self.start(openspec=imported("supervised"))
        self.drain()

    def assertions(self):
        parent = get(self.owner)
        assert parent["status"] == "succeeded", parent.get("error")
        feature = get(parent["plan"][0]["run_id"])
        nodes = [step["node_id"] for step in feature["steps"]]
        assert "repair" in nodes and nodes.count("checks") == 2
        assert feature["approvals"][0]["actor"] == "kata-supervisor:" + self.owner
        assert feature["approvals"][0]["candidate"] == feature["candidate"]


class JjHandoff(Scenario):
    def __init__(self, root):
        super().__init__(root)
        (root / ".jjconfig.toml").write_text(
            '[user]\nname = "Test"\nemail = "test@example.invalid"\n'
        )
        self.jj("git", "init", "--colocate")
        projects = json.loads(self.registry.read_text())
        projects["messages"]["base_branch"] = "jj:@-"
        self.registry.write_text(json.dumps(projects))

    def jj(self, *args):
        return subprocess.check_output(
            ["jj", *args], cwd=self.repo, env=self.env, text=True
        ).strip()

    def act(self):
        pending = self.repo / "local-work"
        pending.write_text("uncommitted\n")
        post("supervisors", self.payload(), 409)
        assert pending.read_text() == "uncommitted\n"
        pending.unlink()
        self.owner = self.start()
        self.drain()

    def assertions(self):
        parent = get(self.owner)
        assert parent["status"] == "succeeded", parent.get("error")
        assert (
            self.jj("log", "--no-graph", "-r", "@-", "-T", "commit_id")
            == parent["commit"]
        )
        assert (
            self.jj("log", "--no-graph", "-r", "@---", "-T", "commit_id") == self.base
        )
        assert not self.jj("diff", "--summary")
        assert (self.repo / "src/message").read_text() == "second\n"


def main():
    scenarios = [
        InvalidHandoffs,
        QueuedStop,
        SpecDrift,
        PolicyDrift,
        ManualIsolation,
        BlockedReview,
        InterruptedChecks,
        ActiveStop,
        SameShaBranchSwitch,
        OrderedCommits,
        ReviewRepair,
    ]
    if "--jj" in sys.argv:
        scenarios.append(JjHandoff)
    for scenario in scenarios:
        with tempfile.TemporaryDirectory(prefix="kata-supervisor-") as temp:
            scenario(Path(temp)).run()
        print(f"Supervisor: {scenario.__name__} passed", flush=True)


if __name__ == "__main__":
    main()
