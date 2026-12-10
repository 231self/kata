"""Validation for user-authored feature flow revisions."""

from itertools import groupby

from .graph import Edge, WorkflowGraph

FEATURE_GRAPH = "feature-bootstrap"
FLOW_PREFIX = "feature-flow-"

_FORWARD = {
    "intake": "baseline",
    "plan": "implement",
    "implement": "checks",
    "acceptance": "review_join",
    "maintainability": "review_join",
    "repair": "checks",
    "package": "draft",
    "draft": "outcome_review",
}
_GATES = {
    "baseline": "plan",
    "checks": "review",
    "review_join": "package",
    "outcome_review": "accept",
}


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
            if key == "outcome_review":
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
    _require_targets("accept", outgoing["accept"], succeeded)
    for source, target in _GATES.items():
        original = next(
            edge
            for edge in template.edges
            if edge.source == source and edge.target == target
        )
        first, *fallback = outgoing[source]
        if (
            first.target != target
            or first.condition != original.condition
            or not fallback
        ):
            raise ValueError(
                f"The {source} gate must keep its required success condition"
            )
        allowed = failed | (
            {"repair"} if source in {"checks", "review_join"} else set()
        )
        if any(edge.target not in allowed for edge in fallback):
            raise ValueError(
                f"The {source} failure route must go to an allowed repair or failed outcome"
            )


def _require_targets(source: str, edges: list[Edge], targets: set[str]) -> None:
    if (
        {edge.target for edge in edges} != targets
        or len(edges) != len(targets)
        or any(edge.condition is not None for edge in edges)
    ):
        raise ValueError(
            f"The {source} stage must connect directly to {', '.join(sorted(targets))}"
        )
