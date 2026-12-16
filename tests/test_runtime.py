"""Exercises the durable scheduler against DBOS and a real database."""

import hashlib
import sys
import threading
import time
from collections import Counter
from types import ModuleType
from uuid import NAMESPACE_URL, uuid5

import pytest
from sdlc_graph import feature_io, runtime
from sdlc_graph.graph import WorkflowGraph
from sdlc_graph.harness import RunnerTimeout
from sdlc_graph.models import ActionResult, ArtifactDraft

pytestmark = pytest.mark.integration


@pytest.fixture
def factory(monkeypatch, tmp_path, database_url):
    graphs = tmp_path / "graphs"
    graphs.mkdir()
    (graphs / "minimal.yaml").write_text(
        "id: minimal\nname: Minimal\nentry: done\nnodes: {done: {kind: terminal}}\n"
    )
    actions = ModuleType("sdlc_graph.actions")
    monkeypatch.setitem(sys.modules, "sdlc_graph.actions", actions)
    runtime.configure(
        database_url=database_url, work_root=tmp_path / "work", graph_dir=graphs
    )
    try:
        runtime.launch()
        yield actions
    finally:
        runtime.shutdown()


def wait_until(predicate):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if value := predicate():
            return value
        time.sleep(0.05)
    pytest.fail("Timed out waiting for the durable workflow projection")


def wait_approval(run_id):
    return wait_until(
        lambda: next(
            (
                row
                for row in runtime.get_store().list_approvals(run_id)
                if row["status"] == "pending"
            ),
            None,
        )
    )


def wait_finished(run_id):
    def terminal_projection():
        run = runtime.get_store().get_run(run_id)
        if run and run["status"] in {"failed", "rejected", "succeeded", "stopped"}:
            return run
        return None

    return wait_until(terminal_projection)


def edges(*pairs):
    return [{"source": source, "target": target} for source, target in pairs]


def release_graph(timeout=30):
    return WorkflowGraph.model_validate(
        {
            "id": "test-release",
            "name": "Test release",
            "entry": "fork",
            "nodes": {
                "fork": {"kind": "fork", "join": "join"},
                "first": {"kind": "action", "handler": "first", "max_attempts": 2},
                "second": {"kind": "action", "handler": "second"},
                "join": {"kind": "join"},
                "package": {"kind": "action", "handler": "package"},
                "approve": {"kind": "approval", "params": {"timeout_seconds": timeout}},
                "release": {"kind": "action", "handler": "release"},
                "success": {"kind": "terminal"},
                "failure": {"kind": "terminal", "params": {"status": "failed"}},
            },
            "edges": [
                *edges(
                    ("fork", "first"),
                    ("fork", "second"),
                    ("first", "join"),
                    ("second", "join"),
                    ("join", "package"),
                    ("package", "approve"),
                ),
                {
                    "source": "approve",
                    "target": "release",
                    "condition": {"path": "output.approved", "op": "eq", "value": True},
                },
                *edges(("approve", "failure"), ("release", "success")),
            ],
        }
    )


def test_failed_feature_enqueues_one_child_and_preserves_approval(factory, monkeypatch):
    sha = "c" * 40
    graph = WorkflowGraph.model_validate({
        "id": "feature-flow-auto", "name": "Auto", "entry": "implement", "auto_bugfix": True,
        "nodes": {
            "implement": {"kind": "action", "handler": "implement"},
            "checks": {"kind": "action", "handler": "checks"},
            "repair": {"kind": "action", "handler": "implement", "max_visits": 1},
            "failed": {"kind": "terminal", "params": {"status": "failed"}},
        },
        "edges": [*edges(("implement", "checks")),
                  {"source": "checks", "target": "repair",
                   "condition": {"path": "output.status", "op": "eq", "value": "actionable_failure"}},
                  *edges(("checks", "failed"), ("repair", "checks"))],
    })
    child_graph = WorkflowGraph.model_validate({
        "id": "feature-bugfix", "name": "Bugfix", "entry": "outcome_review",
        "nodes": {"outcome_review": {"kind": "approval"}, "done": {"kind": "terminal"}},
        "edges": edges(("outcome_review", "done")),
    })
    monkeypatch.setitem(runtime._graphs, child_graph.id, child_graph)

    def execute(handler, **_):
        if handler == "implement":
            output = {"commit_sha": sha}
            return ActionResult(output=output, artifacts=[
                ArtifactDraft(kind="feature-commit", name="Saved candidate", data=output),
            ])
        return ActionResult(output={
            "commit_sha": sha, "passed": False, "status": "actionable_failure",
            "checks": [{"name": "Tests", "exit_code": 1,
                        "output": "E   AssertionError\nFAILED tests/test_example.py::test_regression - AssertionError"}],
        })

    def prepare(parent, _previous, proposal, _repo):
        assert proposal.candidate == sha
        assert runtime.get_store().get_run(parent)["status"] == "failed"
        return {"bugfix": {"parent_run": parent, "candidate": sha}, "run_in": "managed"}

    factory.execute_action = execute
    monkeypatch.setattr(runtime.auto_bugfix, "prepare", prepare)
    previous = {"runner": "pi"}
    parent = runtime.start_run(graph, mode="feature", inputs={runtime.FEATURE_INPUT: previous})
    child = str(uuid5(NAMESPACE_URL, f"sdlc/{parent}/auto-bugfix"))
    approval = wait_approval(child)
    assert approval["node_id"] == "outcome_review"
    store = runtime.get_store()
    assert store.get_run(child)["inputs"][runtime.FEATURE_INPUT]["bugfix"]["parent_run"] == parent

    def launched():
        return [row for row in store.get_events(parent) if row["kind"] == "bugfix.auto_launched"]

    assert wait_until(launched)[0]["data"]["run_id"] == child
    proposal = runtime.auto_bugfix.BugfixProposal(sha, "tests/test_example.py::test_regression", "fix", "pytest")
    runtime._launch_bugfix(parent, previous, proposal)
    assert len(launched()) == 1
    assert store.get_run(parent)["status"] == "failed"


def test_runner_timeout_has_a_safe_recovery_code(factory):
    def execute(*_, **__):
        raise RunnerTimeout("private runner details must not be published")

    factory.execute_action = execute
    graph = WorkflowGraph.model_validate(
        {
            "id": "timeout-test",
            "name": "Timeout test",
            "entry": "implement",
            "nodes": {
                "implement": {
                    "kind": "action",
                    "handler": "implement",
                    "label": "Implement feature",
                },
                "done": {"kind": "terminal"},
            },
            "edges": edges(("implement", "done")),
        }
    )
    run_id = runtime.start_run(graph, mode="demo")
    run = wait_finished(run_id)
    assert run["status"] == "failed"
    assert "runner’s time limit" in run["error"]
    [failure] = [
        event
        for event in runtime.get_store().get_events(run_id)
        if event["kind"] == "node.failed"
    ]
    assert failure["data"]["code"] == "runner_timeout"
    assert "private runner details" not in str(failure)


def test_stop_waits_for_parallel_action_cleanup_then_discards_only_that_run(
    factory, tmp_path
):
    ready = threading.Barrier(3, timeout=12)
    drained = set()
    lock = threading.Lock()

    def execute(handler, *, run_id, work_root, **_):
        assert handler in {"first", "second"}
        directory = (
            work_root / "fixture-runs" / hashlib.sha256(run_id.encode()).hexdigest()
        )
        directory.mkdir(parents=True, exist_ok=True)
        change = directory / handler
        change.write_text("private run change")
        with change.open("rb") as stream:
            ready.wait()
            try:
                feature_io._run_check(
                    [sys.executable, "-c", "import time; time.sleep(12)"], stream, 15
                )
                pytest.fail("Stop should interrupt the active subprocess")
            finally:
                with lock:
                    drained.add(handler)

    factory.execute_action = execute
    original = tmp_path / "untouched.txt"
    original.write_text("untouched")
    run_id = runtime.start_run(release_graph(), mode="demo")
    ready.wait()
    directory = (
        tmp_path / "work" / "fixture-runs" / hashlib.sha256(run_id.encode()).hexdigest()
    )
    with pytest.raises(runtime.RunConflict):
        runtime.discard_changes(run_id)
    assert runtime.stop_run(run_id) == "stopping"
    assert wait_finished(run_id)["status"] == "stopped"
    assert drained == {"first", "second"}
    assert {item.name for item in directory.iterdir()} == {"first", "second"}
    assert runtime.stop_run(run_id) == "stopped"
    runtime.discard_changes(run_id)
    runtime.discard_changes(run_id)
    assert not directory.exists()
    assert original.read_text() == "untouched"
    assert [event["kind"] for event in runtime.get_store().get_events(run_id)].count(
        "run.changes_discarded"
    ) == 1


def test_stop_interrupts_pending_approval_without_releasing(factory):
    def execute(handler, **_):
        assert handler != "release"
        return ActionResult(
            output={}, artifacts=[ArtifactDraft(kind=handler, name=handler)]
        )

    factory.execute_action = execute
    run_id = runtime.start_run(release_graph(), mode="demo")
    pending = wait_approval(run_id)
    assert runtime.stop_run(run_id) == "stopping"
    with pytest.raises(runtime.ApprovalConflict):
        runtime.approve_run(run_id, pending["id"], approved=True, actor="Reviewer")
    assert wait_finished(run_id)["status"] == "stopped"
    assert runtime.get_store().list_approvals(run_id)[0]["status"] == "cancelled"
    assert not any(
        item["kind"] == "release" for item in runtime.get_store().get_artifacts(run_id)
    )


def test_parallel_retry_lineage_approval_and_feedback(factory):
    barrier = threading.Barrier(2, timeout=8)
    calls = Counter()

    def execute(handler, *, run_id, attempt, outputs, **_):
        calls[run_id, handler] += 1
        if handler in {"first", "second"} and attempt == 1:
            barrier.wait()
        if handler == "first" and attempt == 1:
            raise RuntimeError("This diagnostic should not enter the activity feed")
        if handler == "package":
            assert outputs["first"]["handler"] == "first"
            assert outputs["second"]["handler"] == "second"
        return ActionResult(
            output={"handler": handler},
            artifacts=[ArtifactDraft(kind=handler, name=handler)],
        )

    factory.execute_action = execute
    graph = release_graph()
    store = runtime.get_store()
    run_id = runtime.start_run(graph, mode="demo")
    pending = wait_approval(run_id)
    assert calls[run_id, "release"] == 0
    assert store.get_run(run_id)["status"] == "waiting_approval"
    artifacts = {item["kind"]: item for item in store.get_artifacts(run_id)}
    assert set(artifacts["package"]["parent_ids"]) == {
        artifacts["first"]["id"],
        artifacts["second"]["id"],
    }
    assert pending["artifact_ids"] == [artifacts["package"]["id"]]
    runtime.approve_run(
        run_id, pending["id"], approved=True, actor="Reviewer", reason="Verified"
    )
    runtime.approve_run(
        run_id, pending["id"], approved=True, actor="Reviewer", reason="Verified"
    )
    with pytest.raises(runtime.ApprovalConflict):
        runtime.approve_run(run_id, pending["id"], approved=False, actor="Reviewer")
    assert wait_finished(run_id)["status"] == "succeeded"
    assert calls[run_id, "release"] == 1
    event_rows = store.get_events(run_id)
    retry = next(event for event in event_rows if event["kind"] == "node.retry")
    assert retry["data"] == {"attempt": 1, "error": "RuntimeError"}
    assert sum(event["kind"] == "node.started" for event in event_rows) == 8
    feedback = store.add_feedback(
        run_id, metric="latency.p95", value=25, detail="follow-up measurement"
    )
    next_run = runtime.start_run(graph, mode="demo")
    next_approval = wait_approval(next_run)
    snapshot, *_ = store.get_run(next_run)["inputs"]["feedback"]
    assert snapshot["id"] == feedback["id"]
    assert snapshot["run_id"] == run_id
    runtime.approve_run(next_run, next_approval["id"], approved=False, actor="Reviewer")
    assert wait_finished(next_run)["status"] == "rejected"
    assert calls[next_run, "release"] == 0


def test_expired_approval_fails_closed(factory):
    factory.execute_action = lambda handler, **_: ActionResult(
        output={"handler": handler}
    )
    run_id = runtime.start_run(release_graph(timeout=1), mode="demo")
    pending = wait_approval(run_id)
    assert wait_finished(run_id)["status"] == "failed"
    assert runtime.get_store().list_approvals(run_id)[0]["status"] == "expired"
    with pytest.raises(runtime.ApprovalConflict):
        runtime.approve_run(run_id, pending["id"], approved=True, actor="Late reviewer")
    assert not any(
        event["node_id"] == "release"
        for event in runtime.get_store().get_events(run_id)
    )


@pytest.mark.parametrize(
    ("budget", "expected"),
    [
        ({"max_steps": 2}, "Run step budget of 2 exhausted."),
        ({"max_visits": 2}, "Node loop exhausted its visit budget of 2."),
    ],
)
def test_feedback_cycles_terminate_under_budget(factory, budget, expected):
    factory.execute_action = lambda *_args, **_kwargs: ActionResult(
        output={"passed": False}
    )
    graph = WorkflowGraph.model_validate(
        {
            "id": "test-budget",
            "name": "Bounded loop",
            "entry": "loop",
            "max_steps": budget.get("max_steps", 100),
            "nodes": {
                "loop": {
                    "kind": "action",
                    "handler": "loop",
                    "max_visits": budget.get("max_visits"),
                },
                "done": {"kind": "terminal"},
            },
            "edges": [
                {
                    "source": "loop",
                    "target": "done",
                    "condition": {"path": "output.passed", "op": "eq", "value": True},
                },
                *edges(("loop", "loop")),
            ],
        }
    )
    run_id = runtime.start_run(graph, mode="demo")
    run = wait_finished(run_id)
    assert run["step_count"] == 2
    assert run["status"] == "failed"
    assert run["error"] == expected
