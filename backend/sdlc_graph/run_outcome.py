"""Build a feature outcome from sealed commits and candidate-bound evidence."""

import os
import re
from pathlib import Path

from .feature_review import REVIEWERS, checklist, parse_review, route_reviews
from .harness import WorktreeHarness
from .openspec_import import Change

_DIFF_LIMIT = 96 * 1024
FILE_LIMIT = 500


def excluded_requirements(change: Change, selected_ids: list[int]) -> list[dict]:
    """Keep excluded requirements in the same capabilities as the selection."""
    selected = set(selected_ids)
    paths = {item.path for item in change.requirements if item.id in selected}
    return [
        {"id": item.id, "name": item.name, "path": item.path}
        for item in change.requirements
        if item.path in paths and item.id not in selected
    ]


def revisions(feature: dict, outputs: dict) -> tuple[str | None, str | None]:
    base = (feature.get("bugfix") or {}).get("candidate") or feature.get("base_sha")
    candidate = next(
        (
            outputs[key]["commit_sha"]
            for key in ("repair", "implement", "resume")
            if (outputs.get(key) or {}).get("commit_sha")
        ),
        None,
    )
    return tuple(
        value
        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value)
        else None
        for value in (base, candidate)
    )


def requirement_outcome(
    feature: dict, outputs: dict, candidate: str | None, artifacts: list[dict]
) -> dict:
    agreed = (outputs.get("resolve_review") or {}).get("checklist")
    if not agreed:
        agreed = checklist((feature.get("spec") or {}).get("acceptance") or [])
    checks = outputs.get("checks") or {}
    route_info = (
        route_reviews(candidate, agreed, checks, outputs)
        if candidate
        else {}
    )
    route = route_info.get("route")
    route_valid = route in {"pass", "actionable_failure", "needs_decision"}
    # Partial evidence may mark reported requirements as blocked, but it never
    # counts as independent verification of the remaining requirements.
    reviewed = route_valid and route_info.get("partial_evidence") is not True
    evidence = {}
    for row in artifacts:
        node = row["node_id"]
        if node not in ("checks", *REVIEWERS):
            continue
        report = row["data"]
        if report.get("commit_sha") == candidate and report == outputs.get(node):
            evidence[node] = {"id": row["id"], "label": row["name"]}
    findings: dict[str, list[dict]] = {}
    if route_valid and candidate:
        for reviewer in REVIEWERS:
            items, error = parse_review(
                reviewer, candidate, agreed, outputs.get(reviewer, {})
            )
            if error is not None:
                continue
            assert items is not None
            for finding in items:
                proof = finding.evidence
                findings.setdefault(finding.criterion, []).append(
                    {
                        "reviewer": reviewer,
                        "message": finding.requested_outcome,
                        "path": proof.path,
                        "line": proof.line,
                    }
                )
    return {
        "requirements": [
            {
                "id": key,
                "name": name,
                "status": "blocked"
                if key in findings
                else "verified"
                if reviewed
                else "not_verified",
                "findings": findings.get(key, []),
            }
            for key, name in agreed["criteria"].items()
        ],
        "evidence": list(evidence.values()),
    }


def changed_files(
    repo: Path, base: str, candidate: str
) -> list[tuple[str, str, str | None]]:
    # Kata stores sealed Git commits even when the source revision is selected with jj.
    fields = iter(
        WorktreeHarness._git(
            repo,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--name-status",
            "-z",
            "--find-renames",
            base,
            candidate,
            "--",
        )
        .rstrip(b"\0")
        .split(b"\0")
    )
    files = []
    for status in fields:
        if not status:
            break
        first = os.fsdecode(next(fields))
        if status.startswith((b"R", b"C")):
            files.append((chr(status[0]), os.fsdecode(next(fields)), first))
        else:
            files.append((chr(status[0]), first, None))
    return files


def display_path(path: str) -> str:
    return os.fsencode(path).decode("utf-8", errors="replace")


def file_diff(
    repo: Path, base: str, candidate: str, path: str, previous: str | None
) -> dict:
    paths = [path] if previous is None else [previous, path]
    diff = WorktreeHarness._git(
        repo,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--find-renames",
        base,
        candidate,
        "--",
        *(f":(literal){item}" for item in paths),
    )
    return {
        "text": diff[:_DIFF_LIMIT].decode("utf-8", errors="replace"),
        "truncated": len(diff) > _DIFF_LIMIT,
    }
