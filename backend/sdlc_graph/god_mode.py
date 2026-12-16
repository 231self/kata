"""Bounded automatic recovery for failed feature runs in God mode."""

import hashlib
import json
from uuid import NAMESPACE_URL, uuid5

from .feature import (
    FeatureConfigurationError,
    FeatureSpec,
    intake,
    snapshotted_run_in,
)
from .feature_flows import continuation_seed, proceed_entry, proceed_flow
from .feature_review import REVIEW_POLICY
from .graph import WorkflowGraph
from .harness import HarnessError

MAX_ATTEMPTS = 3
APPROVAL_ENTRIES = {"needs_decision", "outcome_review", "accept"}


def candidate_sha(outputs: dict) -> str | None:
    return next(
        (
            outputs[key]["commit_sha"]
            for key in ("repair", "implement", "resume")
            if isinstance(outputs.get(key), dict)
            and isinstance(outputs[key].get("commit_sha"), str)
        ),
        None,
    )


def stuck_blockers(outputs: dict) -> list[str]:
    """Return validated blocker IDs that survived at least two repairs."""
    ledger = (outputs.get("review_route") or {}).get("blocker_ledger") or {}
    return sorted(
        item["id"]
        for item in ledger.get("open", [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and item.get("review_count", 0) >= 3
    )


def failure_signature(result: dict, error: str | None, failed_node: str | None, terminal: str | None) -> str | None:
    """Identify a repeatable failure on one sealed candidate without run-specific IDs."""
    outputs = result.get("outputs") or {}
    candidate = candidate_sha(outputs)
    if candidate is None:
        return None
    route = outputs.get("review_route") or {}
    checks = outputs.get("checks") or {}
    report_reasons = {
        reviewer: outputs[reviewer].get("reason")
        for reviewer in ("acceptance", "maintainability")
        if isinstance(outputs.get(reviewer), dict) and outputs[reviewer].get("reason")
    }
    failing_checks = sorted(
        item.get("name", str(index))
        for index, item in enumerate(checks.get("checks", []), start=1)
        if isinstance(item, dict) and item.get("exit_code") != 0
    )
    payload = {
        "candidate": candidate,
        "terminal": terminal or error,
        "failed_node": failed_node,
        "route": route.get("route"),
        "review_errors": route.get("review_errors") or report_reasons,
        "check_status": checks.get("status"),
        "failing_checks": failing_checks,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:24]


def review_feedback(outputs: dict) -> dict:
    route = outputs.get("review_route") or {}
    errors = route.get("review_errors")
    result = dict(errors) if isinstance(errors, dict) else {}
    for reviewer in ("acceptance", "maintainability"):
        report = outputs.get(reviewer)
        if isinstance(report, dict) and report.get("status") == "evidence_failure":
            detail = {"reason": report.get("reason")}
            for key in ("unknown_criterion", "allowed_criteria"):
                if key in report:
                    detail[key] = report[key]
            if not isinstance(result.get(reviewer), dict):
                result[reviewer] = detail
    return result


def build_recovery(
    *,
    parent_id: str,
    template: WorkflowGraph,
    previous: dict,
    result: dict,
    error: str | None,
    failed_node: str | None,
    failure_code: str | None,
) -> dict:
    attempts = int(previous.get("god_attempts", 0))
    if attempts >= MAX_ATTEMPTS:
        return {"stop": "God mode stopped after 3 automatic attempts. Review the remaining findings and continue manually."}
    if failure_code == "runner_auth":
        return {"stop": "Runner authentication needs a human fix before God mode can continue."}
    outputs = result.get("outputs") or {}
    terminal = result.get("terminal")
    if terminal is None and isinstance(error, str) and error.startswith("Workflow reached terminal "):
        terminal = error.removeprefix("Workflow reached terminal ").rstrip(".")
    entry = proceed_entry(
        failed_node=failed_node,
        terminal=terminal,
        nodes=template.nodes,
        outputs=outputs,
    )
    if entry is None or entry in APPROVAL_ENTRIES:
        return {"stop": "This failure cannot continue automatically. Resolve the prerequisite or start a new run."}
    candidate = candidate_sha(outputs)
    if entry in {"checks", "review", "review_route", "repair", "package"} and candidate is None:
        return {"stop": "No sealed candidate is available to continue automatically."}
    signature = failure_signature(result, error, failed_node, terminal)
    if signature is not None and previous.get("god_last_failure") == signature:
        return {
            "stop": "God mode stopped because the previous attempt made no progress on the same candidate and failure. Review the remaining findings and continue manually."
        }
    stuck = stuck_blockers(outputs)
    if stuck and previous.get("god_stuck_blockers") == stuck:
        return {
            "stop": "God mode stopped because the same validated blockers remain after an automatic attempt. Review the remaining findings and continue manually."
        }
    spec = FeatureSpec.model_validate(previous["spec"])
    runner = previous.get("runner", "codex")
    try:
        request = intake(
            previous["project"], spec, runner, run_in=snapshotted_run_in(previous)
        )
    except (KeyError, FeatureConfigurationError, HarnessError) as exc:
        return {"stop": f"The saved workspace is unavailable: {exc}"}
    if any(
        previous.get(key) != request.get(key)
        for key in ("base_sha", "project_fingerprint")
    ):
        return {"stop": "The project base or policy changed. Start a new run on the current baseline."}
    request.update(
        review_policy=REVIEW_POLICY,
        proceed={"source_run": parent_id, "candidate": candidate},
        god_mode=True,
        god_attempts=attempts + 1,
    )
    if signature is not None:
        request["god_last_failure"] = signature
    if stuck:
        request["god_stuck_blockers"] = stuck
    for key in ("node_models", "openspec_source", "runner_timeout_seconds", "repair_instructions"):
        if key in previous:
            request[key] = previous[key]
    if entry == "review":
        feedback = review_feedback(outputs)
        if feedback:
            request["review_feedback"] = feedback
    workflow = proceed_flow(template, entry)
    seed = continuation_seed(outputs)
    if entry == "review":
        for key in (
            "acceptance", "maintainability", "review_route", "needs_decision",
            "resolve_review", "package", "draft", "outcome_review",
        ):
            seed.pop(key, None)
        if candidate is not None:
            seed["implement"] = {"commit_sha": candidate}
            seed.pop("repair", None)
    elif entry == "checks":
        seed.pop("checks", None)
    action = {
        "review": "Review retry",
        "checks": "Recheck candidate",
        "repair": "Continue repair",
    }.get(entry, f"Continue from {entry}")
    reason = error or (f"Node {failed_node} failed" if failed_node else "Runner failure")
    return {
        "run_id": str(uuid5(NAMESPACE_URL, f"sdlc/{parent_id}/god/{attempts + 1}")),
        "workflow": workflow,
        "request": request,
        "seed": seed,
        "entry": entry,
        "action": action,
        "attempt": attempts + 1,
        "reason": reason[:500],
    }
