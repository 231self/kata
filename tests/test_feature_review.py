"""Test the focused contract that distinguishes conflicts from independent blockers."""

from types import SimpleNamespace

import pytest
from sdlc_graph.feature import FeatureActions
from sdlc_graph.feature_flows import continuation_seed
from sdlc_graph.feature_review import (
    REVIEW_POLICY,
    Evidence,
    ReviewEvidenceError,
    checklist,
    locate_evidence,
    route_reviews,
    update_blocker_ledger,
)
from sdlc_graph.harness import CodingResult, WorktreeHarness


def test_opposite_requests_for_different_triggers_are_actionable():
    candidate = "a" * 40
    agreed = checklist(["Retain authorization under benign operator actions."])
    checks = {"commit_sha": candidate, "status": "pass", "passed": True}
    proof = {"path": "example.py", "line": 3, "quote": "verified"}
    reviewers = {}
    for focus, when, direction in (
        ("acceptance", "operator-declines", "require"),
        ("maintainability", "verification-fails", "forbid"),
    ):
        reviewers[focus] = {
            "reviewer": focus,
            "commit_sha": candidate,
            "checklist_digest": agreed["digest"],
            "status": "block",
            "passed": False,
            "findings": [
                {
                    "criterion": "AC-01",
                    "evidence": proof,
                    "requested_outcome": f"{direction} keeping authorization after {when}",
                    "constraint": {
                        "subject": "authorization",
                        "when": when,
                        "direction": direction,
                    },
                }
            ],
        }
    assert (
        route_reviews(candidate, agreed, checks, reviewers)["route"]
        == "actionable_failure"
    )
    reviewers["maintainability"]["commit_sha"] = "b" * 40
    partial = route_reviews(candidate, agreed, checks, reviewers)
    assert partial["route"] == "actionable_failure"
    assert partial["partial_evidence"] is True
    assert "maintainability" in partial["review_errors"]
    reviewers["acceptance"]["commit_sha"] = "b" * 40
    assert (
        route_reviews(candidate, agreed, checks, reviewers)["route"]
        == "evidence_failure"
    )


def _reports(candidate, agreed, *findings):
    return {
        reviewer: {
            "reviewer": reviewer, "commit_sha": candidate, "checklist_digest": agreed["digest"],
            "status": "block" if findings else "pass", "passed": not findings, "findings": list(findings),
        }
        for reviewer in ("acceptance", "maintainability")
    }


def _finding(**overrides):
    return {
        "criterion": "AC-01", "requested_outcome": "Keep an in-scope source visible",
        "evidence": {"path": "coverage.py", "line": 4, "quote": "excluded"},
        "constraint": None, **overrides,
    }


def _decision(candidate, agreed, reports):
    checks = {"commit_sha": candidate, "status": "pass", "passed": True}
    return route_reviews(candidate, agreed, checks, reports)


def test_blocker_ledger_deduplicates_recurs_and_only_clears_after_valid_reviews():
    a, b, c = (char * 40 for char in "abc")
    agreed = checklist(["Account for every in-scope source."])
    first = _reports(a, agreed, _finding())
    ledger = update_blocker_ledger(_decision(a, agreed, first), first)
    assert len(ledger["open"]) == 1
    blocker = ledger["open"][0]
    assert blocker["reviewers"] == ["acceptance", "maintainability"]
    assert blocker["review_count"] == 1
    assert update_blocker_ledger(_decision(a, agreed, first), first, ledger)["open"] == [blocker]

    second = _reports(b, agreed, _finding(
        blocker_key=blocker["id"], requested_outcome="Still report excluded batches as a coverage gap",
        evidence={"path": "planner.py", "line": 22, "quote": "coverage_complete = True"},
    ))
    second_ledger = update_blocker_ledger(_decision(b, agreed, second), second, ledger)
    recurring = second_ledger["open"][0]
    assert recurring["id"] == blocker["id"]
    assert recurring["first_seen_sha"] == a and recurring["last_seen_sha"] == b
    assert recurring["review_count"] == 2
    assert recurring["evidence"]["line"] == 22

    stale = _reports(c, agreed)
    stale["maintainability"]["commit_sha"] = b
    assert update_blocker_ledger(_decision(c, agreed, stale), stale, second_ledger) == second_ledger
    passing = _reports(c, agreed)
    cleared = update_blocker_ledger(_decision(c, agreed, passing), passing, second_ledger)
    assert cleared["open"] == []
    assert cleared["cleared"] == [recurring]


def test_continuation_bootstraps_a_blocker_list_and_keeps_it_through_a_check_failure(tmp_path, monkeypatch):
    a, b = (char * 40 for char in "ab")
    acceptance = ["Account for every in-scope source."]
    agreed = checklist(acceptance)
    reports = _reports(a, agreed, _finding())
    legacy = {**reports, "review_route": _decision(a, agreed, reports)}
    seed = continuation_seed(legacy)
    assert "blocker_ledger" not in legacy["review_route"]
    assert seed["review_route"]["blocker_ledger"]["open"][0]["last_seen_sha"] == a
    actions = FeatureActions("test", "root/1:repair", 1, tmp_path, {
        "review_policy": REVIEW_POLICY, "spec": {"title": "Examples", "brief": "Repair coverage", "acceptance": acceptance},
    }, {**seed, "repair": {"commit_sha": b}, "checks": {"commit_sha": b, "status": "actionable_failure", "passed": False}})
    captured = {}
    def edit(_self, base, feedback):
        captured.update(base=base, feedback=feedback)
        return SimpleNamespace(
            output={"commit_sha": "c" * 40, "changed_paths": ["example.py"]},
            artifacts=[],
        )
    monkeypatch.setattr(FeatureActions, "_edit", edit)
    repaired = actions.repair()
    assert captured["base"] == b
    assert "checks" in captured["feedback"]
    assert captured["feedback"]["prior_blockers"]["reviewed_commit"] == a
    assert captured["feedback"]["prior_blockers"]["items"][0]["outcome"] == "Keep an in-scope source visible"
    assert repaired.output["repair_progress"]["strategy"] == "fix_checks"
    assert repaired.artifacts[-1].kind == "feature-repair-progress"


def test_operator_instructions_only_reach_the_repair_prompt(tmp_path, monkeypatch):
    prompts = []
    candidate = "a" * 40
    instructions = "Reproduce the excluded-batches coverage gap first."
    actions = FeatureActions("test", "root/3:repair", 1, tmp_path, {
        "repair_instructions": instructions, "base_sha": candidate,
        "spec": {"title": "Examples", "brief": "Repair coverage", "acceptance": ["Keep the original acceptance criteria"]},
    }, {})

    def run(request):
        prompts.append(request.prompt)
        return CodingResult(operation_id=request.operation_id, base_sha=candidate,
                            commit_sha="b" * 40, changed_paths=("example.py",))

    monkeypatch.setattr(FeatureActions, "runner", property(lambda _self: SimpleNamespace(run=run)))
    monkeypatch.setattr(FeatureActions, "policy", property(lambda _self: SimpleNamespace(allowed_paths=["*"])))
    monkeypatch.setattr(WorktreeHarness, "_git", staticmethod(lambda *_: b""))
    actions.implement()
    actions._edit(candidate, {"checks": "Regression failed"})
    assert instructions not in prompts[0]
    assert instructions in prompts[1]
    assert "do not change the acceptance criteria" in prompts[1]
    assert "Keep the original acceptance criteria" in prompts[1]


def test_only_unique_exact_quotes_can_recover_a_wrong_line_number():
    proof = Evidence(path="example.py", line=1, quote="verified = False")
    assert locate_evidence(proof, ["class Review:", "    verified = False"]) == 2
    with pytest.raises(ReviewEvidenceError, match="quote_ambiguous"):
        locate_evidence(
            proof, ["class Review:", "verified = False", "verified = False"]
        )
    with pytest.raises(ReviewEvidenceError, match="quote_not_found"):
        locate_evidence(proof, ["class Review:", "verified = True"])


def test_partial_valid_review_authorizes_repair_but_never_clears_blockers():
    a, b, c = (char * 40 for char in "abc")
    agreed = checklist(["Account for every in-scope source."])
    first = _reports(a, agreed, _finding(blocker_key="coverage-gap"))
    ledger = update_blocker_ledger(_decision(a, agreed, first), first)
    blocker = ledger["open"][0]

    partial_reports = _reports(
        b,
        agreed,
        _finding(
            blocker_key="coverage-gap",
            evidence={"path": "planner.py", "line": 8, "quote": "coverage_complete = False"},
        ),
    )
    partial_reports["maintainability"].update(
        status="evidence_failure",
        passed=False,
        findings=[],
        reason="unknown_criterion",
    )
    route = _decision(b, agreed, partial_reports)
    assert route["route"] == "actionable_failure"
    assert route["partial_evidence"] is True
    assert route["review_errors"] == {"maintainability": "unknown_criterion"}
    assert route["valid_reviewers"] == ["acceptance"]

    partial_ledger = update_blocker_ledger(route, partial_reports, ledger)
    assert partial_ledger["partial_reviewers"] == ["maintainability"]
    assert partial_ledger["cleared"] == []
    assert partial_ledger["open"][0]["id"] == blocker["id"]
    assert partial_ledger["open"][0]["review_count"] == 2
    assert partial_ledger["open"][0]["last_seen_sha"] == b

    passing = _reports(c, agreed)
    complete = _decision(c, agreed, passing)
    assert complete["route"] == "pass"
    cleared = update_blocker_ledger(complete, passing, partial_ledger)
    assert cleared["open"] == []
    assert cleared["cleared"][0]["id"] == blocker["id"]
    assert "partial_reviewers" not in cleared


def test_invalid_review_without_a_valid_blocker_does_not_authorize_repair():
    candidate = "a" * 40
    agreed = checklist(["Account for every in-scope source."])
    reports = _reports(candidate, agreed)
    reports["acceptance"].update(
        status="evidence_failure",
        passed=False,
        findings=[],
        reason="quote_ambiguous",
    )
    route = _decision(candidate, agreed, reports)
    assert route["route"] == "evidence_failure"
    assert route["review_errors"] == {"acceptance": "quote_ambiguous"}
