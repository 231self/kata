"""Test the focused contract that distinguishes conflicts from independent blockers."""

import pytest
from sdlc_graph.feature_review import (
    Evidence,
    ReviewEvidenceError,
    checklist,
    locate_evidence,
    route_reviews,
)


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
    assert (
        route_reviews(candidate, agreed, checks, reviewers)["route"]
        == "evidence_failure"
    )


def test_only_unique_exact_quotes_can_recover_a_wrong_line_number():
    proof = Evidence(path="example.py", line=1, quote="verified = False")
    assert locate_evidence(proof, ["class Review:", "    verified = False"]) == 2
    with pytest.raises(ReviewEvidenceError, match="quote_ambiguous"):
        locate_evidence(
            proof, ["class Review:", "verified = False", "verified = False"]
        )
    with pytest.raises(ReviewEvidenceError, match="quote_not_found"):
        locate_evidence(proof, ["class Review:", "verified = True"])
