from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sdlc_graph import auto_bugfix, feature
from sdlc_graph.feature_review import REVIEWERS
from sdlc_graph.graph import WorkflowGraph, load_graph

_SHA = "a" * 40
_REFERENCE = "tests/unit/test_validator.py"
_RED = f"E   AssertionError: unexpectedly accepted\nFAILED {_REFERENCE}::test_rejects_invalid - AssertionError"


@pytest.fixture
def opted_in() -> WorkflowGraph:
    graph = load_graph(Path(__file__).resolve().parents[1] / "workflows" / "feature.yaml")
    return graph.model_copy(update={"id": "feature-flow-offline", "auto_bugfix": True})


def _failure(output: str = _RED, exit_code: int = 1):
    return {"outputs": {
        "implement": {"commit_sha": _SHA},
        "checks": {"commit_sha": _SHA, "status": "actionable_failure", "passed": False,
                   "checks": [{"name": "Unit tests", "exit_code": exit_code, "output": output}]},
    }}


@pytest.mark.parametrize("output,exit_code", [
    (_RED, 124), (_RED, 125), ("Error: please authenticate", 1),
    (f"FAILED {_REFERENCE}::test_rejects_invalid - ConnectionError", 1),
    (_RED + "\nERROR collecting tests/unit/test_other.py", 1),
    (_RED + f"\nFAILED {_REFERENCE}::test_other", 1),
    (_RED.replace("tests/unit/", "tests/../"), 1),
])
def test_ambiguous_or_operational_check_is_not_eligible(opted_in, output, exit_code):
    assert not auto_bugfix.propose(opted_in, _failure(output, exit_code), repair_budget=True, fresh={"checks"})


def test_only_fresh_exact_candidate_failure_on_an_opted_in_flow(opted_in):
    result = _failure()
    propose = auto_bugfix.propose
    assert not propose(opted_in, result, repair_budget=False, fresh={"checks"})
    assert not propose(opted_in, result, repair_budget=True, fresh=set())
    assert not propose(opted_in.model_copy(update={"auto_bugfix": False}), result, repair_budget=True, fresh={"checks"})
    assert not propose(opted_in.model_copy(update={"id": "feature-bugfix"}), result, repair_budget=True, fresh={"checks"})
    proposal = propose(opted_in, result, repair_budget=True, fresh={"checks"})
    assert proposal and proposal.candidate == _SHA and proposal.source == "pytest"
    result["outputs"]["repair"] = {"commit_sha": "b" * 40}
    assert not propose(opted_in, result, repair_budget=True, fresh={"checks"})


def test_verification_terminal_must_have_been_entered_from_the_actionable_gate(opted_in):
    graph = opted_in.model_copy(update={"edges": [
        edge.model_copy(update={"target": "evidence_failed"})
        if edge.source == "checks" and edge.target == "repair" else edge for edge in opted_in.edges
    ]})
    result = {**_failure(), "terminal": "evidence_failed", "terminal_from": "review_route"}
    assert auto_bugfix.propose(graph, result, repair_budget=False, fresh={"checks"}) is None
    result["terminal_from"] = "checks"
    assert auto_bugfix.propose(graph, result, repair_budget=False, fresh={"checks"}) is not None


def test_review_agreement_targets_one_offline_bug_not_external_evidence(opted_in):
    external = {"criterion": "AC-02", "constraint": None, "requested_outcome": "Attach actual PR links",
                "evidence": {"path": "docs/issues.md", "line": 1, "quote": "TBD"}}
    defect = {"criterion": "AC-01", "constraint": None, "requested_outcome": "Reject incomplete create",
              "evidence": {"path": "tooling/validator.py", "line": 1, "quote": "return True"},
              "offline_bugfix": {"test_path": _REFERENCE, "expected_behavior": "Reject incomplete create."}}
    result = _failure()
    outputs = result["outputs"]
    outputs["checks"].update(status="pass", passed=True)
    evidence = {"commit_sha": _SHA, "checklist_digest": "criteria"}
    outputs["review_route"] = {**evidence, "route": "actionable_failure"}
    for reviewer in REVIEWERS:
        outputs[reviewer] = {**evidence, "status": "block", "reviewer": reviewer,
                             "findings": deepcopy([external, defect])}

    def select():
        return auto_bugfix.propose(opted_in, result, repair_budget=True, fresh={"review_route"})

    proposal = select()
    assert proposal and proposal.source == "independent_reviews"
    assert proposal.expected_behavior == "Reject incomplete create."
    outputs["review_route"]["route"] = "needs_decision"
    assert select() is None
    outputs["review_route"]["route"] = "actionable_failure"
    outputs["acceptance"]["findings"].pop()
    assert select() is None


def test_preflight_pins_policy_uses_managed_and_ignores_non_pytest_reports(opted_in, tmp_path, monkeypatch):
    proposal = auto_bugfix.propose(opted_in, _failure(), repair_budget=True, fresh={"checks"})
    parent = str(uuid4())
    previous = {"project": "example", "base_sha": "b" * 40, "project_fingerprint": "fixed",
                "runner": "pi", "run_in": "dirty-workspace", "runner_timeout_seconds": 1800}
    check = SimpleNamespace(name="Unit tests", argv=["python", "-m", "pytest"])
    registry = {"example": SimpleNamespace(allowed_paths=["tests"], checks=[check])}
    monkeypatch.setattr(auto_bugfix, "available", lambda _: True)
    monkeypatch.setattr(auto_bugfix, "projects", lambda: registry)
    monkeypatch.setattr(feature, "projects", lambda: registry)
    monkeypatch.setattr(feature, "intake", lambda _project, spec, _runner, *, run_in: {
        **previous, "spec": spec.model_dump(), "run_in": run_in,
    })
    monkeypatch.setattr(auto_bugfix.WorktreeHarness, "_git", staticmethod(lambda *args: (
        b"100644 blob abc" if args[-1] == _REFERENCE else b""
    )))
    request = auto_bugfix.prepare(parent, previous, proposal, tmp_path)
    assert request["run_in"] == "managed"
    assert request["runner_timeout_seconds"] == 600
    assert request["bugfix"] == {"parent_run": parent, "candidate": _SHA,
                                 "test_path": proposal.regression_path(parent), "automatic": True}
    check.argv = ["ruff", "check"]
    assert auto_bugfix.prepare(parent, previous, proposal, tmp_path) is None
