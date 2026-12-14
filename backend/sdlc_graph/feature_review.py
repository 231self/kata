"""Candidate-bound acceptance criteria, review evidence and deterministic routing."""

import hashlib
import json
from itertools import product
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

REVIEW_POLICY = 2
REVIEWERS = ("acceptance", "maintainability")
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(ReviewModel):
    path: ShortText
    line: int = Field(ge=1)
    quote: ShortText


class Constraint(ReviewModel):
    subject: str = Field(pattern=r"^[a-z][a-z0-9-]{0,79}$")
    when: str = Field(pattern=r"^[a-z][a-z0-9-]{0,79}$")
    direction: Literal["require", "forbid"]


class Finding(ReviewModel):
    criterion: str = Field(pattern=r"^AC-[0-9]{2}$")
    evidence: Evidence
    requested_outcome: ShortText
    constraint: Constraint | None


class CandidateReview(ReviewModel):
    # Chunked reviews scale with the candidate; the bound keeps repair prompts finite.
    findings: list[Finding] = Field(max_length=48)


class ReviewEvidenceError(ValueError):
    """A reviewer could not ground a finding in the agreed checklist or candidate."""


def locate_evidence(proof: Evidence, source: list[str]) -> int:
    if proof.line <= len(source) and proof.quote in source[proof.line - 1]:
        return proof.line
    matches = [number for number, line in enumerate(source, 1) if proof.quote in line]
    if len(matches) != 1:
        raise ReviewEvidenceError("quote_ambiguous" if matches else "quote_not_found")
    return matches[0]


def checklist(acceptance: list[str], decisions: list[dict] | None = None) -> dict:
    decisions = decisions or []
    data = {
        "version": 1 + len(decisions),
        "criteria": {
            f"AC-{i:02}": criterion for i, criterion in enumerate(acceptance, 1)
        },
        "decisions": decisions,
    }
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return {**data, "digest": digest}


def route_reviews(candidate: str, agreed: dict, checks: dict, reviews: dict) -> dict:
    """Route only a complete, current set of deterministic checks and review evidence."""
    result = {"commit_sha": candidate, "checklist_digest": agreed["digest"]}
    if (
        checks.get("commit_sha") != candidate
        or checks.get("status") != "pass"
        or checks.get("passed") is not True
    ):
        return {
            **result,
            "route": "evidence_failure",
            "reason": "Missing passing checks for this candidate",
        }
    failures = {
        reviewer: reviews[reviewer]["reason"]
        for reviewer in REVIEWERS
        if reviews.get(reviewer, {}).get("status") == "evidence_failure"
        and isinstance(reviews[reviewer].get("reason"), str)
    }
    if failures:
        return {
            **result,
            "route": "evidence_failure",
            "reason": "Review evidence failed validation",
            "review_errors": failures,
        }
    findings: dict[str, list[Finding]] = {}
    for reviewer in REVIEWERS:
        report = reviews.get(reviewer, {})
        if (
            report.get("reviewer") != reviewer
            or report.get("commit_sha") != candidate
            or report.get("checklist_digest") != agreed["digest"]
            or report.get("status") not in {"pass", "block"}
        ):
            return {
                **result,
                "route": "evidence_failure",
                "reason": f"Missing current {reviewer} evidence",
            }
        try:
            items = CandidateReview.model_validate(
                {"findings": report["findings"]}
            ).findings
        except (KeyError, ValidationError):
            return {
                **result,
                "route": "evidence_failure",
                "reason": f"Malformed {reviewer} evidence",
            }
        if (
            report.get("passed") is not (not items)
            or (report["status"] == "pass") != (not items)
            or any(item.criterion not in agreed["criteria"] for item in items)
        ):
            return {
                **result,
                "route": "evidence_failure",
                "reason": f"Inconsistent {reviewer} evidence",
            }
        findings[reviewer] = items
    if not any(findings.values()):
        return {**result, "route": "pass"}

    chosen = {
        (item["criterion"], item["subject"], item["when"]): item["direction"]
        for item in agreed["decisions"]
    }
    # Previously adjudicated opposing interpretations are evidence failures.
    # The two reviewers must explicitly pass the revised checklist themselves.
    for item in (*findings["acceptance"], *findings["maintainability"]):
        if item.constraint:
            key = (item.criterion, item.constraint.subject, item.constraint.when)
            if key in chosen and chosen[key] != item.constraint.direction:
                return {
                    **result,
                    "route": "evidence_failure",
                    "reason": "A review disputes the recorded decision",
                }
    for left, right in product(findings["acceptance"], findings["maintainability"]):
        if (
            not left.constraint
            or not right.constraint
            or left.criterion != right.criterion
        ):
            continue
        a, b = left.constraint, right.constraint
        if (a.subject, a.when) == (b.subject, b.when) and a.direction != b.direction:
            return {
                **result,
                "route": "needs_decision",
                "question": f"Which outcome should {left.criterion} require for {a.subject} when {a.when}?",
                "positions": {
                    "acceptance": left.model_dump(),
                    "maintainability": right.model_dump(),
                },
            }
    return {**result, "route": "actionable_failure"}
