"""Declarative workflow structure and deterministic edge selection."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
NodeKind = Literal["action", "fork", "join", "approval", "terminal"]
Operator = Literal["eq", "ne", "lt", "lte", "gt", "gte", "exists"]


class GraphModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Condition(GraphModel):
    path: Annotated[
        str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]+(\.[a-zA-Z0-9_-]+)*$")
    ]
    op: Operator
    value: JsonValue = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if self.op == "exists":
            if self.value is not None and not isinstance(self.value, bool):
                raise ValueError("exists expects a boolean or no value")
        elif "value" not in self.model_fields_set:
            raise ValueError(f"{self.op} requires an explicit value")
        elif self.op in {"lt", "lte", "gt", "gte"} and type(self.value) not in (
            int,
            float,
        ):
            raise ValueError(f"{self.op} expects a number")
        return self

    def matches(self, context: Mapping[str, Any]) -> bool:
        actual: Any = context
        for key in self.path.split("."):
            if not isinstance(actual, Mapping) or key not in actual:
                return self.op == "exists" and self.value is False
            actual = actual[key]
        if self.op == "exists":
            return self.value is not False
        if self.op in {"eq", "ne"}:
            same = self._equal(actual, self.value)
            return same if self.op == "eq" else not same
        if type(actual) not in (int, float):
            return False
        if self.op == "lt":
            return actual < self.value
        if self.op == "lte":
            return actual <= self.value
        if self.op == "gt":
            return actual > self.value
        return actual >= self.value

    @classmethod
    def _equal(cls, left: Any, right: Any) -> bool:
        if type(left) in (int, float) and type(right) in (int, float):
            return left == right
        if type(left) is not type(right):
            return False
        if isinstance(left, list):
            return len(left) == len(right) and all(
                cls._equal(a, b) for a, b in zip(left, right)
            )
        if isinstance(left, dict):
            return left.keys() == right.keys() and all(
                cls._equal(left[k], right[k]) for k in left
            )
        return left == right


class ConditionGroup(GraphModel):
    op: Literal["all", "any"]
    conditions: list[Condition | ConditionGroup] = Field(min_length=1, max_length=10)

    def matches(self, context: Mapping[str, Any]) -> bool:
        matched = (condition.matches(context) for condition in self.conditions)
        return all(matched) if self.op == "all" else any(matched)


class Edge(GraphModel):
    source: Identifier
    target: Identifier
    label: str = ""
    condition: Condition | ConditionGroup | None = None


class Node(GraphModel):
    kind: NodeKind
    label: str = ""
    handler: Identifier | None = None
    join: Identifier | None = None
    max_attempts: int = Field(default=1, ge=1, le=10)
    max_visits: int | None = Field(default=None, ge=1, le=1000)
    params: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if (self.kind == "action") != (self.handler is not None):
            raise ValueError(
                "action nodes require a handler and other nodes cannot specify one"
            )
        if (self.kind == "fork") != (self.join is not None):
            raise ValueError(
                "fork nodes require a join and other nodes cannot specify one"
            )
        if self.kind == "approval" and "timeout_seconds" in self.params:
            timeout = self.params["timeout_seconds"]
            if type(timeout) is not int or timeout < 1:
                raise ValueError("approval timeout_seconds must be a positive integer")
        if self.kind == "terminal" and self.params.get("status", "succeeded") not in (
            "succeeded",
            "failed",
        ):
            raise ValueError("terminal status must be succeeded or failed")
        return self


class WorkflowGraph(GraphModel):
    id: Identifier
    name: str
    version: int = Field(default=1, ge=1)
    entry: Identifier
    max_steps: int = Field(default=100, ge=1, le=1000)
    max_parallel_depth: int = Field(default=4, ge=1, le=8)
    auto_bugfix: bool = Field(default=False, strict=True)
    god_mode: bool = Field(default=False, strict=True)
    nodes: dict[Identifier, Node] = Field(min_length=1, max_length=250)
    edges: list[Edge] = Field(default_factory=list, max_length=1000)

    def transitions(self, node_id: str, context: Mapping[str, Any]) -> list[Edge]:
        edges = [edge for edge in self.edges if edge.source == node_id]
        if self.nodes[node_id].kind == "fork":
            return edges
        for edge in edges:
            if edge.condition is None or edge.condition.matches(context):
                return [edge]
        return []

    @model_validator(mode="after")
    def check_topology(self) -> Self:
        if self.entry not in self.nodes:
            raise ValueError(f"entry node {self.entry!r} is undefined")
        if self.nodes[self.entry].kind == "join":
            raise ValueError("entry cannot be a join")

        outbound: dict[str, list[Edge]] = defaultdict(list)
        inbound: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            if edge.source not in self.nodes or edge.target not in self.nodes:
                raise ValueError(
                    f"edge {edge.source!r} -> {edge.target!r} uses an undefined node"
                )
            outbound[edge.source].append(edge)
            inbound[edge.target].append(edge)

        reachable = self._reachable([self.entry], outbound, reverse=False)
        if missing := self.nodes.keys() - reachable:
            raise ValueError(f"unreachable nodes: {', '.join(sorted(missing))}")
        terminals = [key for key, node in self.nodes.items() if node.kind == "terminal"]
        terminating = self._reachable(terminals, inbound, reverse=True)
        if missing := self.nodes.keys() - terminating:
            raise ValueError(f"no path to a terminal: {', '.join(sorted(missing))}")

        owned_joins: set[str] = set()
        for node_id, node in self.nodes.items():
            outgoing = outbound[node_id]
            if node.kind == "terminal":
                if outgoing:
                    raise ValueError(f"terminal {node_id!r} cannot have outgoing edges")
            elif node.kind == "fork":
                if len(outgoing) < 2 or any(
                    edge.condition is not None for edge in outgoing
                ):
                    raise ValueError(
                        f"fork {node_id!r} needs at least two unconditional branches"
                    )
                if node.join in owned_joins:
                    raise ValueError(f"join {node.join!r} belongs to multiple forks")
                self._check_fork(node_id, node.join, outbound, inbound)
                owned_joins.add(node.join)
            elif not outgoing or [e.condition is None for e in outgoing] != (
                [False] * (len(outgoing) - 1) + [True]
            ):
                raise ValueError(f"node {node_id!r} needs one final unconditional edge")

        joins = {key for key, node in self.nodes.items() if node.kind == "join"}
        if orphaned := joins - owned_joins:
            raise ValueError(f"joins without a fork: {', '.join(sorted(orphaned))}")
        return self

    @staticmethod
    def _reachable(
        seeds: list[str],
        adjacency: dict[str, list[Edge]],
        *,
        reverse: bool,
        stop: str | None = None,
    ) -> set[str]:
        pending = deque(seeds)
        visited: set[str] = set()
        while pending:
            node = pending.popleft()
            if node in visited:
                continue
            visited.add(node)
            if node != stop:
                pending.extend(
                    edge.source if reverse else edge.target for edge in adjacency[node]
                )
        return visited

    def _check_fork(
        self,
        fork_id: str,
        join_id: str | None,
        outbound: dict[str, list[Edge]],
        inbound: dict[str, list[Edge]],
    ) -> None:
        if (
            join_id is None
            or join_id not in self.nodes
            or self.nodes[join_id].kind != "join"
        ):
            raise ValueError(f"fork {fork_id!r} must identify a join node")
        can_join = self._reachable([join_id], inbound, reverse=True, stop=fork_id)
        branches: set[str] = set()
        for edge in outbound[fork_id]:
            reached = self._reachable(
                [edge.target], outbound, reverse=False, stop=join_id
            )
            members = reached - {join_id}
            if (
                not members
                or join_id not in reached
                or fork_id in members
                or not members <= can_join
                or any(self.nodes[key].kind == "terminal" for key in members)
            ):
                raise ValueError(
                    f"fork {fork_id!r} branch {edge.target!r} must flow to {join_id!r}"
                )
            if members & branches:
                raise ValueError(
                    f"fork {fork_id!r} branches overlap before {join_id!r}"
                )
            for member in members:
                if any(
                    item.source not in members | {fork_id} for item in inbound[member]
                ):
                    raise ValueError(
                        f"external edge enters fork {fork_id!r} branch at {member!r}"
                    )
            branches.update(members)
        if any(edge.source not in branches for edge in inbound[join_id]):
            raise ValueError(f"external edge enters join {join_id!r}")


def load_graph(path: str | Path) -> WorkflowGraph:
    with Path(path).open(encoding="utf-8") as graph_file:
        return WorkflowGraph.model_validate(yaml.safe_load(graph_file))
