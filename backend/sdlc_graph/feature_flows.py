"""Validation for user-authored feature flow revisions."""

from collections.abc import Mapping
from itertools import groupby
from typing import Any

from .feature_review import update_blocker_ledger
from .graph import Edge, Node, WorkflowGraph

FEATURE_GRAPH = "feature-bootstrap"
BUGFIX_GRAPH = "feature-bugfix"
FLOW_PREFIX = "feature-flow-"

_FORWARD = {
    "intake": "baseline",
    "plan": "implement",
    "implement": "checks",
    "acceptance": "review_join",
    "maintainability": "review_join",
    "repair": "checks",
    "review_join": "review_route",
    "resolve_review": "checks",
    "package": "draft",
    "draft": "outcome_review",
}
_GATES = {"baseline", "checks", "review_route", "needs_decision", "outcome_review"}

# Stages a continuation may enter. Joins, terminals and the snapshot stages are
# excluded: a join needs its fork branches, and intake/baseline carry no reusable
# work beyond what every continuation re-runs anyway.
_PROCEEDABLE = frozenset(
    {
        "plan",
        "implement",
        "checks",
        "review",
        "review_route",
        "needs_decision",
        "repair",
        "package",
        "draft",
        "outcome_review",
        "accept",
    }
)
_PROCEED_ALIASES = {
    "acceptance": "review",
    "maintainability": "review",
    "review_join": "review",
    "resolve_review": "needs_decision",
    "declined": "outcome_review",
    "decision_expired": "needs_decision",
}
# Evidence a continuation reuses instead of regenerating. Anything missing here
# would surface later as an opaque KeyError inside an action.
_CONTINUATION_EVIDENCE = {
    "implement": ("plan",),
    "review": ("checks",),
    "review_route": ("checks", "acceptance", "maintainability"),
    "needs_decision": ("checks", "acceptance", "maintainability", "review_route"),
    "repair": ("checks", "acceptance", "maintainability"),
    "package": ("checks", "acceptance", "maintainability"),
    "draft": ("package",),
    "outcome_review": ("draft",),
    "accept": ("draft", "outcome_review"),
}
_CANDIDATE_ENTRIES = frozenset(
    {"checks", "review", "review_route", "needs_decision", "repair", "package"}
)
# Node outputs actions actually read across stages. Snapshot outputs, fork/join
# bookkeeping and terminal outcomes are recreated or irrelevant in the new run.
_SEEDABLE = frozenset(
    {
        "plan",
        "implement",
        "repair",
        "checks",
        "acceptance",
        "maintainability",
        "resolve_review",
        "review_route",
        "needs_decision",
        "package",
        "draft",
        "outcome_review",
    }
)


def validate_feature_flow(candidate: WorkflowGraph, template: WorkflowGraph) -> None:
    if not candidate.id.startswith(FLOW_PREFIX) or candidate.id == FLOW_PREFIX:
        raise ValueError(
            f"A custom flow ID must begin with {FLOW_PREFIX} and include a name"
        )
    if not candidate.name.strip() or len(candidate.name) > 100:
        raise ValueError("Enter a flow name of up to 100 characters")
    if candidate.entry != template.entry:
        raise ValueError("Feature flows must begin at intake")

    required = {
        key for key, node in template.nodes.items() if node.kind != "terminal"
    } - {"repair"}
    if not required <= candidate.nodes.keys():
        raise ValueError(
            f"Missing required feature stages: {', '.join(sorted(required - candidate.nodes.keys()))}"
        )
    for key, node in candidate.nodes.items():
        if key in required or key == "repair":
            original = template.nodes[key]
            if (node.kind, node.handler, node.join) != (
                original.kind,
                original.handler,
                original.join,
            ):
                raise ValueError(f"The {key} stage uses a fixed handler and kind")
            if node.kind == "action" and node.max_attempts != 1:
                raise ValueError("Feature actions use explicit, budgeted repair routes")
            if key in {"outcome_review", "needs_decision"}:
                if (
                    node.params.keys() - {"timeout_seconds"}
                    or not 1 <= node.params.get("timeout_seconds", 86400) <= 2_592_000
                ):
                    raise ValueError("Outcome approval timeout must be at most 30 days")
            elif node.params != original.params:
                raise ValueError(f"The {key} stage uses fixed handler parameters")
        elif node.kind != "terminal":
            raise ValueError("Additional nodes must be terminal outcomes")

    failed = {
        key
        for key, node in candidate.nodes.items()
        if node.kind == "terminal" and node.params.get("status") == "failed"
    }
    succeeded = {
        key
        for key, node in candidate.nodes.items()
        if node.kind == "terminal" and key not in failed
    }
    ordered = sorted(candidate.edges, key=lambda edge: edge.source)
    outgoing = {
        source: list(edges)
        for source, edges in groupby(ordered, key=lambda edge: edge.source)
    }
    for source, target in _FORWARD.items():
        if source in candidate.nodes:
            _require_targets(source, outgoing.get(source, []), {target})
    _require_targets("review", outgoing["review"], {"acceptance", "maintainability"})
    if len(succeeded) != 1:
        raise ValueError("The flow needs a single accepted terminal")
    _require_targets("accept", outgoing["accept"], {"spec_progress"})
    _require_targets("spec_progress", outgoing["spec_progress"], succeeded)
    for source in sorted(_GATES):
        expected = [edge for edge in template.edges if edge.source == source]
        routes = outgoing[source]
        if len(routes) != len(expected):
            raise ValueError(f"The {source} gate must keep all required routes")
        for edge, original in zip(routes, expected, strict=True):
            if original.target == "repair":
                allowed = failed | {"repair"}
            elif template.nodes[original.target].params.get("status") == "failed":
                allowed = failed
            else:
                allowed = {original.target}
            if edge.condition != original.condition or edge.target not in allowed:
                raise ValueError(
                    f"The {source} gate must keep its required conditions and safe routes"
                )


def resume_flow(template: WorkflowGraph) -> WorkflowGraph:
    """A failed immutable run cannot change graph versions. Fork just its gate."""
    omitted = {"intake", "baseline", "plan", "implement", "base_failed"}
    graph = template.model_dump()
    graph.update(entry="resume", name="Feature integration checkpoint")
    graph["nodes"] = {
        key: node for key, node in graph["nodes"].items() if key not in omitted
    }
    graph["nodes"]["resume"] = Node(
        kind="action", label="Restore integration checkpoint", handler="feature_resume"
    ).model_dump()
    graph["edges"] = [
        edge
        for edge in graph["edges"]
        if edge["source"] not in omitted and edge["target"] not in omitted
    ]
    graph["edges"].append(Edge(source="resume", target="checks").model_dump())
    return WorkflowGraph.model_validate(graph)


def proceed_entry(
    *,
    failed_node: str | None,
    terminal: str | None,
    nodes: Mapping[str, Node],
    outputs: Mapping[str, Any],
) -> str | None:
    """Map a failed run onto the first stage its continuation must execute."""
    key = failed_node or terminal
    if key is None:
        return None
    if key == "evidence_failed":
        # Depending on which gate failed, only the checks or the reviewers are stale.
        checks = outputs.get("checks")
        passing = (
            isinstance(checks, dict)
            and checks.get("status") == "pass"
            and checks.get("passed") is True
        )
        key = "review" if passing else "checks"
    else:
        key = _PROCEED_ALIASES.get(key, key)
    if key not in _PROCEEDABLE:
        return None
    node = nodes.get(key)
    if node is None or node.kind in {"join", "terminal"}:
        return None
    return key


def continuation_missing(entry: str, outputs: Mapping[str, Any]) -> list[str]:
    """Completed evidence the continuation at `entry` reads but would not recreate."""
    missing = [
        key
        for key in _CONTINUATION_EVIDENCE.get(entry, ())
        if not isinstance(outputs.get(key), dict)
    ]
    if entry in _CANDIDATE_ENTRIES and not any(
        isinstance(outputs.get(key), dict)
        for key in ("repair", "implement", "resume")
    ):
        missing.append("implementation")
    return missing


def continuation_seed(outputs: Mapping[str, Any]) -> dict[str, Any]:
    """Completed evidence a continuation reads.

    A stage can fail on a visit budget after earlier successful visits (repair,
    checks), so its last output is exactly what the continuation must keep
    working from. Re-running a stage overwrites its seeded value.
    """
    seed = {
        key: value
        for key, value in outputs.items()
        if key in _SEEDABLE and isinstance(value, dict)
    }
    # Older runs have candidate-bound review reports but no materialized ledger.
    route = seed.get("review_route", {})
    if "blocker_ledger" not in route and (ledger := update_blocker_ledger(route, seed)) is not None:
        seed["review_route"] = {**route, "blocker_ledger": ledger}
    return seed


def proceed_flow(template: WorkflowGraph, entry: str) -> WorkflowGraph:
    """Keep the run's graph revision but skip the stages it already completed."""
    if entry not in template.nodes:
        raise ValueError("The continuation stage is missing from this run's graph")
    if entry in {template.entry, "baseline"}:
        raise ValueError("A continuation must start after the baseline stage")
    if template.nodes[entry].kind in {"join", "terminal"}:
        raise ValueError("A continuation cannot start at a join or terminal stage")
    graph = template.model_dump()
    bugfix_review = template.id == BUGFIX_GRAPH and entry == "checks"
    graph.update(name="Bugfix review retry" if bugfix_review else f"Feature continuation from {template.nodes[entry].label}")
    if bugfix_review:
        # Recheck the exact candidate and end on either failed gate; never edit it.
        graph["edges"] = [edge for edge in graph["edges"] if edge["target"] != "repair"]
    rerouted = False
    for edge in graph["edges"]:
        if bugfix_review and edge["source"] == "intake":
            edge["target"] = "checks"
            rerouted = True
        if edge["source"] == "baseline" and edge["target"] != "base_failed":
            edge["target"] = entry
            rerouted = True
    if not rerouted:
        raise ValueError("The baseline stage does not lead to a continuation stage")
    reachable = {graph["entry"]}
    pending = [graph["entry"]]
    while pending:
        source = pending.pop()
        for edge in graph["edges"]:
            if edge["source"] == source and edge["target"] not in reachable:
                reachable.add(edge["target"])
                pending.append(edge["target"])
    graph["nodes"] = {
        key: node for key, node in graph["nodes"].items() if key in reachable
    }
    graph["edges"] = [
        edge
        for edge in graph["edges"]
        if edge["source"] in reachable and edge["target"] in reachable
    ]
    return WorkflowGraph.model_validate(graph)


def _require_targets(source: str, edges: list[Edge], targets: set[str]) -> None:
    if (
        {edge.target for edge in edges} != targets
        or len(edges) != len(targets)
        or any(edge.condition is not None for edge in edges)
    ):
        raise ValueError(
            f"The {source} stage must connect directly to {', '.join(sorted(targets))}"
        )
