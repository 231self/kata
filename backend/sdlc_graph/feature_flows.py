"""Validation for user-authored feature flow revisions."""

from itertools import groupby

from .graph import Edge, Node, WorkflowGraph

FEATURE_GRAPH = "feature-bootstrap"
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
    _require_targets("accept", outgoing["accept"], succeeded)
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


def _require_targets(source: str, edges: list[Edge], targets: set[str]) -> None:
    if (
        {edge.target for edge in edges} != targets
        or len(edges) != len(targets)
        or any(edge.condition is not None for edge in edges)
    ):
        raise ValueError(
            f"The {source} stage must connect directly to {', '.join(sorted(targets))}"
        )
