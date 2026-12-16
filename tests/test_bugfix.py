from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import api, feature, runtime
from sdlc_graph.feature import FeatureActions, FeatureCandidateError
from sdlc_graph.feature_flows import BUGFIX_GRAPH
from sdlc_graph.graph import load_graph
from sdlc_graph.harness import CodingResult, WorktreeHarness
from sdlc_graph.models import ActionResult

_BASE, _PARENT, _TEST, _FIX = (letter * 40 for letter in "abcd")
_PATH = "tests/unit/test_kata_bugfix.py"
_SPEC = {"title": "Reject incomplete fixtures", "brief": "Fix the offline validator", "acceptance": ["Reject incomplete fixtures"]}


def _actions(tmp_path):
    return FeatureActions("bugfix", "reproduce", 1, tmp_path, {
        "base_sha": _BASE, "spec": _SPEC,
        "bugfix": {"candidate": _PARENT, "test_path": _PATH},
    }, {})


def test_bugfix_seals_a_failed_regression_before_running_the_fix(tmp_path, monkeypatch):
    actions = _actions(tmp_path)
    calls = []
    monkeypatch.setattr(FeatureActions, "_require_current_base", lambda _: None)
    monkeypatch.setattr(FeatureActions, "_spec_context", lambda _: "Test description")
    monkeypatch.setattr(FeatureActions, "runner", property(lambda _: SimpleNamespace(run=lambda request: CodingResult(
        operation_id=request.operation_id, base_sha=request.base_ref, commit_sha=_TEST, changed_paths=(_PATH,),
    ))))
    monkeypatch.setattr(WorktreeHarness, "_git", staticmethod(lambda _repo, _command, commit, *_: (
        b"" if commit == _PARENT else b"100644 blob 123\ttests/unit/test_kata_bugfix.py\n"
    )))
    monkeypatch.setattr(FeatureActions, "_edit", lambda _, base: calls.append(base))
    monkeypatch.setattr(FeatureActions, "_bugfix_regression", lambda *_: {"exit_code": 2, "output": "pytest collection error"})
    actions.outputs["reproduce"] = actions.reproduce_bug().output
    assert actions.outputs["reproduce"]["status"] == "not_reproduced"
    with pytest.raises(FeatureCandidateError, match="regression must fail"):
        actions.implement()
    assert calls == []
    monkeypatch.setattr(FeatureActions, "_bugfix_regression", lambda *_: {
        "exit_code": 1, "output": f"FAILED {_PATH}::test_bugfix_regression - Failed: DID NOT RAISE ValueError",
    })
    actions.outputs["reproduce"] = actions.reproduce_bug().output
    assert actions.outputs["reproduce"]["status"] == "reproduced"
    actions.implement()
    assert calls == [_TEST]


def test_bugfix_does_not_accept_a_skipped_regression(tmp_path, monkeypatch):
    actions = _actions(tmp_path)
    actions.outputs["implement"] = {"commit_sha": _FIX}
    monkeypatch.setattr(FeatureActions, "_require_current_base", lambda _: None)
    monkeypatch.setattr(FeatureActions, "_checks", lambda _self, commit, _label: ActionResult(output={
        "commit_sha": commit, "status": "pass", "passed": True, "checks": [{"name": "Lint", "exit_code": 0}],
    }))
    monkeypatch.setattr(FeatureActions, "_bugfix_regression", lambda *_: {"exit_code": 0, "output": "1 skipped"})
    assert actions.checks().output["status"] == "actionable_failure"
    monkeypatch.setattr(FeatureActions, "_bugfix_regression", lambda *_: {
        "name": "Focused regression", "exit_code": 0, "output": f"PASSED {_PATH}::test_bugfix_regression",
    })
    assert [check["name"] for check in actions.checks().output["checks"]] == ["Focused regression", "Lint"]


@pytest.mark.parametrize("terminal_failure", [False, True])
def test_api_launches_bugfix_and_rechecks_parent_after_acceptance(monkeypatch, terminal_failure):
    workflows = Path(__file__).resolve().parents[1] / "workflows"
    original = load_graph(workflows / "feature.yaml")
    bugfix_graph = load_graph(workflows / "bugfix.yaml")
    snapshots = {original.id: original, BUGFIX_GRAPH: bugfix_graph}
    parent, child = str(uuid4()), str(uuid4())
    source_input = {"project": "example", "run_in": "managed", "base_sha": _BASE, "project_fingerprint": "policy",
                    "spec": _SPEC, "runner": "pi"}
    parent_run = {"id": parent, "mode": "feature", "status": "failed", "graph": original.model_dump(mode="json"),
                  "inputs": {"_sdlc_feature": source_input}, "result": {"outputs": {
                      "repair": {"commit_sha": _PARENT}, "checks": {"commit_sha": _PARENT},
                      "acceptance": {}, "maintainability": {},
                  }}}
    if terminal_failure:
        parent_run["error"] = "Workflow reached terminal verification_failed."
    records = {parent: parent_run}
    captured = []
    monkeypatch.setattr(runtime, "get_graph", snapshots.__getitem__)
    monkeypatch.setattr(runtime, "get_store", lambda: SimpleNamespace(
        get_run=records.get, get_artifacts=lambda _: [{"kind": "feature-commit", "data": {"commit_sha": _PARENT}}],
        get_events=lambda _: [] if terminal_failure else [{"kind": "node.failed", "node_id": "repair"}],
    ))
    monkeypatch.setattr(runtime, "start_run", lambda flow, **kw: captured.append((flow, kw["inputs"])) or kw["run_id"])
    monkeypatch.setattr(api, "available", lambda _: True)
    def fake_intake(_project, spec, runner, *, run_in):
        return {**source_input, "spec": spec.model_dump(), "runner": runner, "run_in": run_in}

    registry = {"example": SimpleNamespace(allowed_paths=["tests"], check_image="fixture:check")}
    monkeypatch.setattr(feature, "projects", lambda: registry)
    monkeypatch.setattr(api, "projects", lambda: registry)
    monkeypatch.setattr(feature, "intake", fake_intake)
    monkeypatch.setattr(api, "intake", fake_intake)
    monkeypatch.setattr(api, "preflight_bugfix_image", lambda image: {"ready": True, "image": "sha256:" + "a" * 64, "image_name": image})
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        launch = client.post(f"/api/runs/{parent}/bugfix", json={"request_id": str(uuid4()), "spec": _SPEC, "test_path": _PATH})
        assert launch.status_code == 202, launch.text
        flow, inputs = captured[0]
        assert flow.id == BUGFIX_GRAPH
        child_input = inputs["_sdlc_feature"]
        assert child_input["proceed"] == {"source_run": parent, "candidate": _PARENT}
        validated = {"commit_sha": _FIX, "passed": True}
        records[child] = {
            "id": child, "mode": "feature", "status": "failed",
            "graph": bugfix_graph.model_dump(mode="json"), "inputs": inputs,
            "error": "Workflow reached terminal evidence_failed.",
            "result": {"outputs": {
                "implement": {"commit_sha": _PARENT},
                "reproduce": {"status": "reproduced"},
                "checks": {"commit_sha": _PARENT, "passed": True},
                "review_route": {"commit_sha": _PARENT, "route": "evidence_failure"},
            }},
        }
        if terminal_failure:
            retry = client.post(f"/api/runs/{child}/proceed", json={"request_id": str(uuid4())})
            assert retry.status_code == 202, retry.text
            retry_graph, retry_inputs = captured[-1]
            assert "implement" not in retry_graph.nodes and "repair" not in retry_graph.nodes
            assert retry_graph.transitions("intake", {})[0].target == "checks"
            assert retry_inputs["_sdlc_feature"]["bugfix"] == child_input["bugfix"]
            assert retry_inputs["_sdlc_feature"]["proceed"] == {"source_run": child, "candidate": _PARENT}
            assert set(retry_inputs[runtime.SEED_INPUT]) == {"reproduce", "implement"}
        records[child] = {"id": child, "graph_id": BUGFIX_GRAPH, "status": "waiting_approval",
                          "inputs": inputs, "result": {"outputs": {
                              "reproduce": {"status": "reproduced"},
                              "checks": validated, "acceptance": validated, "maintainability": validated,
                              "package": {"commit_sha": _FIX, "base_sha": _PARENT},
                              "accept": {"commit_sha": _FIX, "handoff": "patch"},
                          }}}
        proceed = {"request_id": str(uuid4()), "bugfix_run": child, "run_in": "managed"}
        assert client.post(f"/api/runs/{parent}/proceed", json=proceed).status_code == 409
        records[child]["status"] = "succeeded"
        response = client.post(f"/api/runs/{parent}/proceed", json=proceed)
        assert response.status_code == 202, response.text
        flow, inputs = captured[-1]
        assert flow.name == "Feature continuation from Run project checks"
        assert inputs["_sdlc_feature"]["spec"] == _SPEC
        assert inputs["_sdlc_feature"]["run_in"] == "managed"
        assert inputs["_sdlc_feature"]["proceed"] == {"source_run": parent, "candidate_source_run": child, "candidate": _FIX}
        assert set(inputs[runtime.SEED_INPUT]) == {"repair"}


def test_bugfix_preflight_and_suggest_endpoints(monkeypatch):
    parent = str(uuid4())
    source_input = {
        "project": "example", "run_in": "managed", "base_sha": _BASE,
        "project_fingerprint": "policy", "spec": _SPEC, "runner": "pi",
    }
    parent_run = {
        "id": parent, "mode": "feature", "status": "failed",
        "error": "Node repair exhausted its visit budget of 3.",
        "inputs": {"_sdlc_feature": source_input},
        "result": {"outputs": {"repair": {"commit_sha": _PARENT}}},
    }
    registry = {"example": SimpleNamespace(allowed_paths=["tests"], check_image="fixture:check")}
    artifacts = [{"kind": "feature-commit", "data": {"commit_sha": _PARENT, "changed_paths": ["app.py"]}}]
    store = SimpleNamespace(
        get_run=lambda run_id: parent_run if run_id == parent else None,
        get_artifacts=lambda _run_id: artifacts,
        get_events=lambda _run_id: [],
    )
    monkeypatch.setattr(runtime, "get_store", lambda: store)
    monkeypatch.setattr(api, "available", lambda _: True)
    monkeypatch.setattr(api, "projects", lambda: registry)
    monkeypatch.setattr(feature, "projects", lambda: registry)
    checked = []

    def ready(image):
        checked.append(image)
        return {"ready": True, "image": "sha256:" + "a" * 64, "image_name": image}

    monkeypatch.setattr(api, "preflight_bugfix_image", ready)
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(f"/api/runs/{parent}/bugfix/preflight")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "ready": True, "image": "sha256:" + "a" * 64, "image_name": "fixture:check"
        }
        assert checked == ["fixture:check"]

        def missing_pytest(_image):
            raise api.FeatureInfrastructureError(
                "The project check image must include pytest before starting a Bugfix"
            )

        monkeypatch.setattr(api, "preflight_bugfix_image", missing_pytest)
        failed = client.post(f"/api/runs/{parent}/bugfix/preflight")
        assert failed.status_code == 409
        assert "must include pytest" in failed.json()["detail"]

        started = []
        monkeypatch.setattr(runtime, "start_run", lambda *args, **kwargs: started.append(args) or "child")
        workflow_path = Path(__file__).resolve().parents[1] / "workflows" / "bugfix.yaml"
        monkeypatch.setattr(api, "graph", lambda _id: load_graph(workflow_path))
        monkeypatch.setattr(feature, "intake", lambda _project, spec, runner, *, run_in: {
            **source_input, "spec": spec.model_dump(), "runner": runner, "run_in": run_in,
        })
        launch = client.post(
            f"/api/runs/{parent}/bugfix",
            json={"request_id": str(uuid4()), "spec": _SPEC, "test_path": _PATH},
        )
        assert launch.status_code == 409
        assert "must include pytest" in launch.json()["detail"]
        assert started == []

        suggestion = api.BugfixSuggestion(
            title="Gate beta on verified evidence",
            expected_behavior="Caller-supplied booleans must not enable beta without verified records.",
            test_path="tests/test_transport_gate.py",
            rationale="Uses the AC-05 blocker.",
        )
        monkeypatch.setattr(api, "suggest_fields", lambda runner, run, arts, events: suggestion)
        suggested = client.post(f"/api/runs/{parent}/bugfix/suggest", json={"runner": "pi"})
        assert suggested.status_code == 200, suggested.text
        assert suggested.json() == suggestion.model_dump()
