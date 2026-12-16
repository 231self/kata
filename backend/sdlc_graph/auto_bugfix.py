"""Conservative selection of one offline Bugfix from a failed feature."""

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from .feature import FeatureSpec, bugfix_intake, projects
from .feature_flows import FLOW_PREFIX
from .feature_review import PYTEST_FILE, REVIEWERS, CandidateReview
from .graph import WorkflowGraph
from .harness import HarnessError, WorktreeHarness
from .runners import available

_TEST_CASE = re.compile(
    rf"^FAILED (?P<path>{PYTEST_FILE.removeprefix('^').removesuffix('$')})"
    r"::(?P<name>test_[A-Za-z0-9_]+)(?P<param>\[[^\r\n]*?\])?(?:\s|$)"
)


@dataclass(frozen=True)
class BugfixProposal:
    candidate: str
    test_reference: str
    expected_behavior: str
    source: str
    failed_checks: tuple[str, ...] = ()

    def regression_path(self, parent: str) -> str:
        reference = PurePosixPath(self.test_reference.split("::", 1)[0])
        return str(reference.with_name(f"test_kata_auto_{UUID(parent).hex[:16]}.py"))


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _check_proposal(candidate: str, checks: dict[str, Any]) -> BugfixProposal | None:
    failing = [item for item in checks.get("checks", []) if item.get("exit_code") != 0]
    cases: set[tuple[str, str | None]] = set()
    for item in failing:
        output = item.get("output")
        if (item.get("exit_code") != 1 or not isinstance(output, str)
                or not re.search(r"(?m)^E\s+(?:AssertionError\b|assert\s|Failed: DID NOT RAISE\b)", output)
                or re.search(r"(?m)^ERROR\b", output)):
            return None
        lines = [line for line in output.splitlines() if line.startswith("FAILED ")]
        if not lines:
            return None
        for line in lines:
            case = _TEST_CASE.match(line)
            if not case:
                return None
            cases.add((f"{case['path']}::{case['name']}", case['param']))
    if len(cases) != 1:
        return None
    case, _ = cases.pop()
    return BugfixProposal(candidate, case, f"The behavior asserted by {case} passes without weakening the existing check.",
                          "pytest", tuple(item["name"] for item in failing))


def _review_proposal(candidate: str, outputs: dict[str, Any]) -> BugfixProposal | None:
    route = outputs.get("review_route", {})
    if route.get("route") != "actionable_failure" or route.get("commit_sha") != candidate:
        return None
    hints = []
    for reviewer in REVIEWERS:
        report = outputs.get(reviewer, {})
        if (report.get("status") != "block" or report.get("reviewer") != reviewer
                or report.get("commit_sha") != candidate or report.get("checklist_digest") != route.get("checklist_digest")):
            return None
        try:
            findings = CandidateReview.model_validate({"findings": report["findings"]}).findings
        except (KeyError, ValidationError):
            return None
        hints.append({
            (item.criterion, item.evidence.path, item.offline_bugfix.test_path,
             _normalized(item.offline_bugfix.expected_behavior)): item.offline_bugfix.expected_behavior
            for item in findings
            if item.offline_bugfix is not None and item.constraint is None
            and not item.evidence.path.startswith(("/", "tests/", "docs/"))
            and ".." not in PurePosixPath(item.evidence.path).parts
            and re.fullmatch(r"[A-Za-z0-9_./-]+\.py", item.evidence.path)
        })
    agreement = hints[0].keys() & hints[1].keys()
    if len(agreement) != 1:
        return None
    agreed = agreement.pop()
    return BugfixProposal(candidate, agreed[2], hints[0][agreed], "independent_reviews")


def propose(graph: WorkflowGraph, result: dict[str, Any], *, repair_budget: bool,
            fresh: set[str]) -> BugfixProposal | None:
    if not graph.auto_bugfix or not graph.id.startswith(FLOW_PREFIX):
        return None
    outputs = result.get("outputs", {})
    candidate = next((outputs[node].get("commit_sha") for node in ("repair", "implement")
                      if outputs.get(node, {}).get("commit_sha")), None)
    if not isinstance(candidate, str) or not re.fullmatch(r"[a-f0-9]{40}", candidate):
        return None
    checks = outputs.get("checks", {})
    if checks.get("commit_sha") != candidate:
        return None
    gate = "checks" if checks.get("status") == "actionable_failure" else "review_route"
    if gate not in fresh:
        return None
    edges = graph.transitions(gate, {"output": outputs.get(gate, {})}) if gate in graph.nodes else []
    if repair_budget:
        if not edges or edges[0].target != "repair":
            return None
    else:
        # Only a deliberate edge from the actionable gate can opt in a terminal
        # outcome. Other failures can leave stale (but seemingly actionable) evidence.
        terminal = result.get("terminal")
        if not terminal or result.get("terminal_from") != gate or not edges or edges[0].target != terminal:
            return None
    if gate == "checks":
        return _check_proposal(candidate, checks)
    if checks.get("status") != "pass" or checks.get("passed") is not True:
        return None
    return _review_proposal(candidate, outputs)


def _direct_pytest(argv: list[str]) -> bool:
    executable = PurePosixPath(argv[0]).name
    return executable == "pytest" or (re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable) is not None
                                      and argv[1:3] == ["-m", "pytest"])


def prepare(parent: str, previous: dict[str, Any], proposal: BugfixProposal, repo: Path) -> dict[str, Any] | None:
    runner = previous["runner"]
    if "bugfix" in previous or not available(runner) or not repo.is_dir():
        return None
    project = projects()[previous["project"]]
    for name in proposal.failed_checks:
        matches = [check for check in project.checks if check.name == name]
        if len(matches) != 1 or not _direct_pytest(matches[0].argv):
            return None
    path = proposal.regression_path(parent)
    reference = proposal.test_reference.split("::", 1)[0]
    git = WorktreeHarness._git
    try:
        # Require a regular existing reference file and a fresh target in the sealed candidate.
        if not git(repo, "ls-tree", proposal.candidate, "--", reference).startswith((b"100644 blob ", b"100755 blob ")):
            return None
        if git(repo, "ls-tree", proposal.candidate, "--", path):
            return None
    except HarnessError:
        return None
    spec = FeatureSpec(
        title=f"Bugfix: {PurePosixPath(reference).name}"[:120],
        brief=f"Fix only the reproducible defect associated with {proposal.test_reference}. "
              "Use an offline synthetic regression; do not act on unrelated parent findings or external systems.",
        acceptance=[proposal.expected_behavior],
    )
    request = bugfix_intake(parent_id=parent, previous=previous, candidate=proposal.candidate,
                            spec=spec, test_path=path, runner=runner, run_in="managed")
    request["bugfix"]["automatic"] = True
    request["runner_timeout_seconds"] = min(previous.get("runner_timeout_seconds") or 600, 600)
    return request
