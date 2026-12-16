"""Candidate-bound acceptance criteria, review evidence and deterministic routing."""

import hashlib
import json
import re
from itertools import product
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

REVIEW_POLICY = 2
REVIEWERS = ("acceptance", "maintainability")
PYTEST_FILE = r"^tests/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py$"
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


class OfflineBugfixHint(ReviewModel):
    test_path: str = Field(max_length=200, pattern=PYTEST_FILE)
    expected_behavior: ShortText


class Finding(ReviewModel):
    criterion: str = Field(pattern=r"^AC-[0-9]{2}$")
    evidence: Evidence
    requested_outcome: ShortText
    constraint: Constraint | None
    blocker_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,79}$", exclude_if=lambda value: value is None)
    offline_bugfix: OfflineBugfixHint | None = Field(default=None, exclude_if=lambda value: value is None)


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


def _parse_review(
    reviewer: str,
    candidate: str,
    digest: str,
    criteria: dict | None,
    report: dict,
) -> tuple[list[Finding] | None, str | None]:
    if not isinstance(report, dict):
        return None, f"Missing current {reviewer} evidence"
    if report.get("status") == "evidence_failure":
        reason = report.get("reason")
        return None, reason if isinstance(reason, str) else "Review evidence failed validation"
    if (
        report.get("reviewer") != reviewer
        or report.get("commit_sha") != candidate
        or report.get("checklist_digest") != digest
        or report.get("status") not in {"pass", "block"}
    ):
        return None, f"Missing current {reviewer} evidence"
    try:
        items = CandidateReview.model_validate({"findings": report["findings"]}).findings
    except (KeyError, ValidationError):
        return None, f"Malformed {reviewer} evidence"
    if (
        report.get("passed") is not (not items)
        or (report["status"] == "pass") != (not items)
        or (
            criteria is not None
            and any(item.criterion not in criteria for item in items)
        )
    ):
        return None, f"Inconsistent {reviewer} evidence"
    return items, None


def parse_review(
    reviewer: str,
    candidate: str,
    agreed: dict,
    report: dict,
) -> tuple[list[Finding] | None, str | None]:
    """Validate one candidate-bound review report and return findings or a reason."""
    return _parse_review(
        reviewer, candidate, agreed["digest"], agreed["criteria"], report
    )


def blocker_identity(item: Finding) -> str:
    constraint = item.constraint.model_dump() if item.constraint else None
    subject = item.blocker_key or [
        item.evidence.path, item.evidence.quote,
        re.sub(r"[^\w]+", " ", item.requested_outcome.casefold()).strip(),
    ]
    data = json.dumps([item.criterion, subject, constraint], sort_keys=True)
    return "b-" + hashlib.sha256(data.encode()).hexdigest()[:16]


def route_reviews(candidate: str, agreed: dict, checks: dict, reviews: dict) -> dict:
    """Route checks and review evidence.

    Both valid passing reviews are required for approval and for clearing prior
    blockers. A valid blocking review can still authorize a bounded repair while
    the other reviewer's evidence is incomplete.
    """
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
    findings: dict[str, list[Finding]] = {}
    invalid: dict[str, str] = {}
    evidence_failures = False
    for reviewer in REVIEWERS:
        report = reviews.get(reviewer, {})
        items, error = parse_review(reviewer, candidate, agreed, report)
        if error is not None:
            invalid[reviewer] = error
            if isinstance(report, dict) and report.get("status") == "evidence_failure":
                evidence_failures = True
            continue
        assert items is not None
        findings[reviewer] = items

    chosen = {
        (item["criterion"], item["subject"], item["when"]): item["direction"]
        for item in agreed["decisions"]
    }
    # Previously adjudicated opposing interpretations are evidence failures.
    # The two reviewers must explicitly pass the revised checklist themselves.
    for items in findings.values():
        for item in items:
            if item.constraint:
                key = (item.criterion, item.constraint.subject, item.constraint.when)
                if key in chosen and chosen[key] != item.constraint.direction:
                    return {
                        **result,
                        "route": "evidence_failure",
                        "reason": "A review disputes the recorded decision",
                    }
    if invalid:
        if not any(findings.values()):
            return {
                **result,
                "route": "evidence_failure",
                **(
                    {
                        "reason": "Review evidence failed validation",
                        "review_errors": invalid,
                    }
                    if evidence_failures
                    else {"reason": next(iter(invalid.values()))}
                ),
            }
        return {
            **result,
            "route": "actionable_failure",
            "partial_evidence": True,
            "review_errors": invalid,
            "valid_reviewers": [reviewer for reviewer in REVIEWERS if reviewer in findings],
        }
    if not any(findings.values()):
        return {**result, "route": "pass"}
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


def _merge_blocker(
    open_items: dict[str, dict],
    prior: dict[str, dict],
    reviewer: str,
    item: Finding,
    candidate: str,
) -> None:
    constraint = item.constraint.model_dump() if item.constraint else None
    blocker_id = blocker_identity(item)
    recalled = prior.get(item.blocker_key or "")
    if recalled and recalled["criterion"] == item.criterion and recalled["constraint"] == constraint:
        blocker_id = recalled["id"]
    if blocker_id in open_items:
        entry = open_items[blocker_id]
        if reviewer not in entry["reviewers"]:
            entry["reviewers"].append(reviewer)
        if entry["last_seen_sha"] != candidate:
            entry.update(
                requested_outcome=item.requested_outcome,
                evidence=item.evidence.model_dump(),
                constraint=constraint,
                last_seen_sha=candidate,
                review_count=entry["review_count"] + 1,
            )
        return
    earlier = prior.get(blocker_id)
    open_items[blocker_id] = {
        "id": blocker_id,
        "criterion": item.criterion,
        "requested_outcome": item.requested_outcome,
        "evidence": item.evidence.model_dump(),
        "constraint": constraint,
        "reviewers": [reviewer],
        "first_seen_sha": earlier["first_seen_sha"] if earlier else candidate,
        "last_seen_sha": candidate,
        "review_count": (earlier["review_count"] + (earlier["last_seen_sha"] != candidate)) if earlier else 1,
    }


def update_blocker_ledger(decision: dict, reports: dict, previous: dict | None = None) -> dict | None:
    """Reconcile advisory blockers from candidate-bound valid review evidence.

    Complete reviews clear resolved blockers. A partial review may add or refresh
    validated findings but never clears a prior blocker.
    """
    candidate, digest = decision.get("commit_sha"), decision.get("checklist_digest")
    if previous is not None and previous.get("checklist_digest") != digest:
        previous = None
    if (
        not isinstance(candidate, str) or not isinstance(digest, str)
        or decision.get("route") not in {"pass", "actionable_failure", "needs_decision"}
    ):
        return previous
    partial = decision.get("partial_evidence") is True
    if partial and decision.get("route") != "actionable_failure":
        return previous
    prior_rows = (previous or {}).get("open", [])
    prior = {
        entry["id"]: {
            **entry,
            "evidence": dict(entry["evidence"]),
            "reviewers": list(entry["reviewers"]),
        }
        for entry in prior_rows
    }
    open_items: dict[str, dict] = (
        {
            key: {
                **entry,
                "evidence": dict(entry["evidence"]),
                "reviewers": list(entry["reviewers"]),
            }
            for key, entry in prior.items()
        }
        if partial
        else {}
    )
    valid_reviewers = []
    invalid_reviewers: dict[str, str] = {}
    for reviewer in REVIEWERS:
        report = reports.get(reviewer, {})
        items, error = _parse_review(reviewer, candidate, digest, None, report)
        if error is not None:
            if not partial:
                return previous
            invalid_reviewers[reviewer] = error
            continue
        assert items is not None
        valid_reviewers.append(reviewer)
        for item in items:
            _merge_blocker(open_items, prior, reviewer, item, candidate)
    if partial:
        return {
            "commit_sha": candidate,
            "checklist_digest": digest,
            "open": sorted(open_items.values(), key=lambda entry: (-entry["review_count"], entry["id"])),
            "cleared": list((previous or {}).get("cleared", [])),
            "partial_reviewers": sorted(invalid_reviewers),
            "valid_reviewers": valid_reviewers,
        }
    return {
        "commit_sha": candidate,
        "checklist_digest": digest,
        "open": sorted(open_items.values(), key=lambda entry: (-entry["review_count"], entry["id"])),
        "cleared": [entry for key, entry in prior.items() if key not in open_items],
    }


def blocker_guidance(ledger: dict, *, limit: int = 16_000) -> dict:
    """Keep prompts bounded without dropping entries from the durable ledger."""
    entries = ledger.get("open", [])
    shown = []
    remaining = limit
    for entry in entries:
        brief = {
            "key": entry["id"], "criterion": entry["criterion"],
            "outcome": entry["requested_outcome"], "path": entry["evidence"]["path"],
            "review_count": entry["review_count"],
        }
        remaining -= len(json.dumps(brief)) + 2
        if remaining < 0:
            break
        shown.append(brief)
    return {"reviewed_commit": ledger.get("commit_sha"), "open_total": len(entries), "items": shown}
