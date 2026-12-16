"""Continuing a failed feature run from the stage that stopped it."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sdlc_graph import api, runtime
from sdlc_graph.feature_flows import (
    continuation_missing,
    continuation_seed,
    proceed_entry,
    proceed_flow,
)
from sdlc_graph.graph import load_graph
from sdlc_graph.runner_models import ModelOption
from sdlc_graph.runtime import SEED_INPUT, _initial_state

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


def _template():
    return load_graph(WORKFLOWS / "feature.yaml")


def test_proceed_flow_reroutes_the_baseline_and_drops_completed_stages():
    flow = proceed_flow(_template(), "checks")
    assert flow.entry == "intake"
    assert flow.name == "Feature continuation from Run project checks"
    assert [edge.target for edge in flow.edges if edge.source == "baseline"] == [
        "checks",
        "base_failed",
    ]
    assert "plan" not in flow.nodes and "implement" not in flow.nodes
    # Later stages and every terminal stay on the path to an accepted outcome.
    for kept in ("checks", "review", "repair", "package", "done", "declined"):
        assert kept in flow.nodes


def test_proceed_flow_keeps_the_full_graph_when_entering_planning():
    template = _template()
    plan = proceed_flow(template, "plan")
    assert plan.nodes.keys() == template.nodes.keys()
    assert [edge.target for edge in plan.edges if edge.source == "baseline"] == [
        "plan",
        "base_failed",
    ]
    accept = proceed_flow(template, "accept")
    assert set(accept.nodes) == {"intake", "baseline", "base_failed", "accept", "spec_progress", "done"}


def test_proceed_entry_maps_failures_to_continuation_stages():
    nodes = _template().nodes

    def entry(failed=None, terminal=None, outputs=None):
        return proceed_entry(
            failed_node=failed, terminal=terminal, nodes=nodes, outputs=outputs or {}
        )

    assert entry(failed="implement") == "implement"
    assert entry(failed="checks") == "checks"
    assert entry(failed="acceptance") == "review"
    assert entry(failed="review_join") == "review"
    assert entry(failed="resolve_review") == "needs_decision"
    assert entry(failed="repair") == "repair"
    # Snapshot stages carry no reusable work.
    assert entry(failed="intake") is None
    assert entry(failed="baseline") is None
    assert entry() is None
    assert entry(terminal="decision_expired") == "needs_decision"
    assert entry(terminal="declined") == "outcome_review"
    assert entry(terminal="base_failed") is None
    # evidence_failed continues at whichever gate produced it.
    passing = {"checks": {"status": "pass", "passed": True}}
    failing = {"checks": {"status": "evidence_failure", "passed": False}}
    assert entry(terminal="evidence_failed", outputs=passing) == "review"
    assert entry(terminal="evidence_failed", outputs=failing) == "checks"
    assert entry(terminal="evidence_failed") == "checks"


def test_continuation_missing_requires_reusable_evidence():
    candidate = {"implement": {"commit_sha": "c" * 40}}
    assert continuation_missing("plan", {}) == []
    assert continuation_missing("implement", {"plan": {}}) == []
    assert continuation_missing("implement", {}) == ["plan"]
    assert continuation_missing("checks", candidate) == []
    assert continuation_missing("checks", {}) == ["implementation"]
    complete = {
        **candidate,
        "checks": {"status": "pass"},
        "acceptance": {"passed": True},
        "maintainability": {"passed": True},
    }
    assert continuation_missing("package", complete) == []
    assert continuation_missing("package", candidate) == [
        "checks",
        "acceptance",
        "maintainability",
    ]
    assert continuation_missing("draft", {"package": {}}) == []
    assert continuation_missing("draft", {}) == ["package"]


def test_continuation_seed_keeps_only_readable_evidence():
    outputs = {
        "intake": {"check_image": "sha256:image"},
        "baseline": {"status": "pass"},
        "review": {"branches": {}},
        "evidence_failed": {"terminal": "evidence_failed", "status": "failed"},
        "plan": {"summary": "Design"},
        "implement": {"commit_sha": "c" * 40},
        "checks": {"status": "pass"},
    }
    # Stage outputs stay seeded even when that stage is the continuation entry:
    # a visit-budget failure leaves earlier successful visits to work from.
    assert set(continuation_seed(outputs)) == {"plan", "implement", "checks"}
    assert continuation_seed({}) == {}


def test_initial_state_seeds_completed_outputs_without_sharing():
    seeded = {"plan": {"summary": "Reuse me"}}
    state = _initial_state({SEED_INPUT: seeded, "feedback": []})
    assert state.outputs == seeded
    assert state.artifact_ids == [] and state.frontier == [] and state.changes == {}
    state.outputs["plan"]["summary"] = "Changed"
    assert seeded["plan"]["summary"] == "Reuse me"
    assert _initial_state({}).outputs == {}


def _failed_source(
    *, failed_node=None, terminal=None, status="failed", outputs=None, error=None
):
    workflow = load_graph(WORKFLOWS / "feature.yaml")
    spec = {
        "title": "Scope",
        "brief": "Selected requirements",
        "acceptance": ["One requirement"],
    }
    choice = {"model": "provider/example", "effort": "high"}
    run_id = str(uuid4())
    source = {
        "id": run_id,
        "status": status,
        "mode": "feature",
        "graph": workflow.model_dump(mode="json"),
        "inputs": {
            "_sdlc_feature": {
                "base_sha": "a" * 40,
                "project_fingerprint": "policy",
                "project": "example",
                "spec": spec,
                "runner": "pi",
                "workspace_dir": "/approved/existing-workspace",
                "node_models": {"plan": choice, "implement": choice},
            }
        },
        "result": {"outputs": outputs or {}},
        "error": error
        or (
            "Workflow reached terminal " + terminal + "."
            if terminal
            else f"Node {failed_node} failed after 1 attempt(s) (RunnerTimeout)."
        ),
    }
    events = (
        [{"kind": "node.failed", "node_id": failed_node, "data": {"error": "boom"}}]
        if failed_node
        else []
    )
    return source, events, choice


def _patch(monkeypatch, holder, captured, base):
    def start(graph, *, mode, inputs, run_id):
        assert mode == "feature"
        captured.append((graph, inputs))
        holder["records"][run_id] = {"id": run_id}
        return run_id

    monkeypatch.setattr(
        runtime,
        "get_store",
        lambda: SimpleNamespace(
            get_run=holder["records"].get,
            get_events=lambda run_id: holder["events"]
            if run_id in holder["records"]
            else [],
        ),
    )
    monkeypatch.setattr(runtime, "start_run", start)
    monkeypatch.setattr(api, "available", lambda _: True)
    monkeypatch.setattr(
        api,
        "model_catalog",
        lambda _: [
            ModelOption(id="provider/example", label="Example", efforts=["low", "high"])
        ],
    )
    monkeypatch.setattr(
        api,
        "intake",
        lambda project, spec, runner, *, run_in: {
            **base,
            "project": project,
            "spec": spec.model_dump(),
            "runner": runner,
            "run_in": run_in,
        },
    )


def test_proceed_continues_from_the_failed_stage_with_completed_outputs(
    monkeypatch,
):
    source, events, choice = _failed_source(
        failed_node="implement",
        outputs={
            "intake": {"check_image": "sha256:image"},
            "baseline": {"status": "pass"},
            "plan": {"summary": "Design"},
            "implement": {"commit_sha": "c" * 40, "changed_paths": []},
        },
    )
    base = {"base_sha": "a" * 40, "project_fingerprint": "policy"}
    holder = {"records": {source["id"]: source}, "events": events}
    captured = []
    _patch(monkeypatch, holder, captured, base)
    url = f"/api/runs/{source['id']}/proceed"
    payload = {"request_id": str(uuid4()), "runner": "pi", "timeout_seconds": 900}

    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(url, json=payload)
        assert response.status_code == 202, response.text
        assert response.json()["id"] != source["id"]
        assert client.post(url, json=payload).json() == response.json()
        assert len(captured) == 1
        graph, inputs = captured[0]
        assert graph.entry == "intake"
        assert graph.name.startswith("Feature continuation from Implement")
        assert "plan" not in graph.nodes and "implement" in graph.nodes
        request = inputs["_sdlc_feature"]
        assert request["proceed"] == {
            "source_run": source["id"],
            "candidate": "c" * 40,
        }
        assert request["review_policy"] == 2
        assert request["run_in"] == "configured"
        assert request["node_models"] == {"implement": choice}
        # The failed stage's earlier visits and the skipped planning stage are
        # reused; snapshot stages run again in this run.
        seed = inputs[SEED_INPUT]
        assert set(seed) == {"plan", "implement"}
        assert "intake" not in seed and "baseline" not in seed

        notes = {**payload, "request_id": str(uuid4()), "repair_instructions": "Test the edge case first."}
        assert client.post(url, json=notes).status_code == 422

        # A moved baseline is rejected instead of silently continuing.
        base["base_sha"] = "b" * 40
        changed = {**payload, "request_id": str(uuid4())}
        assert client.post(url, json=changed).status_code == 409
        assert len(captured) == 1
        base["base_sha"] = "a" * 40

        # A runner switch drops the previous run's per-stage model choices.
        switched = {**payload, "request_id": str(uuid4()), "runner": "opencode"}
        assert client.post(url, json=switched).status_code == 202
        assert "node_models" not in captured[-1][1]["_sdlc_feature"]


def test_proceed_from_repair_snapshots_instructions_without_replacing_spec(monkeypatch):
    candidate = "c" * 40
    source, events, _ = _failed_source(
        failed_node="repair",
        outputs={"plan": {}, "repair": {"commit_sha": candidate}, "checks": {"status": "pass"},
                 "acceptance": {}, "maintainability": {}},
    )
    holder = {"records": {source["id"]: source}, "events": events}
    captured = []
    _patch(monkeypatch, holder, captured, {"base_sha": "a" * 40, "project_fingerprint": "policy"})
    instructions = "First reproduce the coverage gap, then fix and retest it."
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(f"/api/runs/{source['id']}/proceed", json={
            "request_id": str(uuid4()), "runner": "pi", "repair_instructions": instructions,
        })
    assert response.status_code == 202, response.text
    workflow, inputs = captured[0]
    request = inputs["_sdlc_feature"]
    assert workflow.name == "Feature continuation from Repair candidate"
    assert request["repair_instructions"] == instructions
    assert request["spec"] == source["inputs"]["_sdlc_feature"]["spec"]
    assert request["proceed"]["candidate"] == candidate


def test_proceed_rejects_runs_without_reusable_work(monkeypatch):
    holder = {"records": {}, "events": []}
    captured = []
    _patch(
        monkeypatch,
        holder,
        captured,
        {"base_sha": "a" * 40, "project_fingerprint": "policy"},
    )
    cases = [
        _failed_source(failed_node="intake", outputs={"intake": {}}),
        _failed_source(terminal="base_failed", outputs={"baseline": {"status": "fail"}}),
        _failed_source(failed_node=None, outputs={}, error="Workflow interrupted by OSError."),
        _failed_source(status="running", failed_node="implement"),
        _failed_source(failed_node="resume", outputs={}),
    ]
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        for source, events, _choice in cases:
            holder["records"] = {source["id"]: source}
            holder["events"] = events
            response = client.post(
                f"/api/runs/{source['id']}/proceed",
                json={"request_id": str(uuid4()), "runner": "pi"},
            )
            assert response.status_code == 409, response.text
    assert captured == []


def test_proceed_rejects_missing_completed_evidence(monkeypatch):
    source, events, _choice = _failed_source(
        failed_node="package",
        outputs={"plan": {}, "implement": {"commit_sha": "c" * 40}},
    )
    holder = {"records": {source["id"]: source}, "events": events}
    _patch(
        monkeypatch,
        holder,
        [],
        {"base_sha": "a" * 40, "project_fingerprint": "policy"},
    )
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(
            f"/api/runs/{source['id']}/proceed",
            json={"request_id": str(uuid4()), "runner": "pi"},
        )
        assert response.status_code == 409
        assert "checks" in response.json()["detail"]


def test_proceed_builtin_flow_adopts_current_limits_but_custom_flow_keeps_snapshot(monkeypatch):
    source, events, _ = _failed_source(
        failed_node="repair",
        outputs={"plan": {}, "repair": {"commit_sha": "c" * 40},
                 "checks": {"status": "pass"}, "acceptance": {}, "maintainability": {}},
    )
    source["graph"]["max_steps"] = 45
    source["graph"]["nodes"]["repair"]["max_visits"] = 3
    holder = {"records": {source["id"]: source}, "events": events}
    captured = []
    _patch(monkeypatch, holder, captured, {"base_sha": "a" * 40, "project_fingerprint": "policy"})
    monkeypatch.setattr(api, "graph", lambda graph_id: _template() if graph_id == "feature-bootstrap" else None)
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(f"/api/runs/{source['id']}/proceed", json={
            "request_id": str(uuid4()), "runner": "pi",
        })
    assert response.status_code == 202, response.text
    workflow, _inputs = captured[0]
    assert workflow.max_steps == 80
    assert workflow.nodes["repair"].max_visits == 6

    custom, custom_events, _ = _failed_source(
        failed_node="repair",
        outputs={"plan": {}, "repair": {"commit_sha": "c" * 40},
                 "checks": {"status": "pass"}, "acceptance": {}, "maintainability": {}},
    )
    custom["graph"]["id"] = "feature-flow-custom"
    custom["graph"]["max_steps"] = 45
    custom["graph"]["nodes"]["repair"]["max_visits"] = 2
    holder["records"][custom["id"]] = custom
    holder["events"] = custom_events
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(f"/api/runs/{custom['id']}/proceed", json={
            "request_id": str(uuid4()), "runner": "pi",
        })
    assert response.status_code == 202, response.text
    custom_workflow, _inputs = captured[-1]
    assert custom_workflow.max_steps == 45
    assert custom_workflow.nodes["repair"].max_visits == 2
