"""Replayable graph orchestration using DBOS workflows and checkpointed effects."""

import asyncio
import hashlib
import json
import os
import shutil
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from dbos import (
    DBOS,
    DBOSClient,
    EnqueueOptions,
    SetWorkflowID,
    WorkflowSerializationFormat,
)
from sqlalchemy.engine import URL, Connection

from . import auto_bugfix, god_mode
from .feature import FEATURE_INPUT, FeatureConfigurationError
from .feature_flows import BUGFIX_GRAPH, FEATURE_GRAPH, FLOW_PREFIX
from .graph import Edge, Node, WorkflowGraph, load_graph
from .harness import HarnessError
from .models import ActionResult
from .run_stop import StopRequested, stop_checks
from .runner_stream import finish_run, runner_scope
from .store import ApprovalConflict, RunConflict, RunStore
from .telemetry import tracer

__all__ = [
    "ApprovalConflict",
    "RunConflict",
    "approve_run",
    "configure",
    "discard_changes",
    "get_graph",
    "get_store",
    "launch",
    "list_graphs",
    "shutdown",
    "start_run",
    "stop_run",
]

_QUEUE_NAME = "sdlc-graph-runs"
_WORKFLOW_NAME = "sdlc-graph-run"
_SERIALIZATION = WorkflowSerializationFormat.PORTABLE
# Reserved input key: completed node outputs carried into a continuation run.
SEED_INPUT = "_sdlc_seed_outputs"
_store: RunStore | None = None
_client: DBOSClient | None = None
_work_root: Path | None = None
_graphs: dict[str, WorkflowGraph] = {}


def configure(
    *, work_root: Path, graph_dir: Path, database_url: str | None = None
) -> None:
    global _store, _client, _work_root, _graphs
    if _store is not None:
        raise RuntimeError("The graph runtime is already configured.")
    graphs = {}
    for path in sorted(graph_dir.glob("*.y*ml")):
        graph = load_graph(path)
        if graph.id.startswith(FLOW_PREFIX):
            raise ValueError(
                f"Graph ID {graph.id} uses the prefix reserved for saved feature flows"
            )
        if graph.id in graphs:
            raise ValueError(f"Duplicate graph ID: {graph.id}")
        graphs[graph.id] = graph
    if not graphs:
        raise ValueError(f"No workflow graphs found in {graph_dir}")
    work_root.mkdir(parents=True, exist_ok=True)
    store = RunStore(
        database_url
        or URL.create("sqlite", database=str(work_root.resolve() / "graphlab.sqlite3"))
    )
    dbos_settings = (
        {"system_database_engine": store.engine}
        if store.is_sqlite
        else {"system_database_url": database_url}
    )
    try:
        store.initialize()
        DBOS(
            config={
                "name": "sdlc-graph-lab",
                "enable_otlp": False,
                **dbos_settings,
            }
        )
        client = DBOSClient(**dbos_settings, lazy=True, retry_connection_errors=False)
    except BaseException:
        store.close()
        raise
    _store, _client, _work_root, _graphs = store, client, work_root.resolve(), graphs


def launch() -> None:
    DBOS.launch()
    DBOS.register_queue(_QUEUE_NAME, polling_interval_sec=0.25)


def shutdown() -> None:
    global _store, _client, _work_root, _graphs
    try:
        DBOS.destroy()
    finally:
        if _client is not None:
            _client.destroy()
        if _store is not None:
            _store.close()
        _store, _client, _work_root, _graphs = None, None, None, {}


def get_store() -> RunStore:
    if _store is None:
        raise RuntimeError("The graph runtime is not configured.")
    return _store


def list_graphs() -> list[WorkflowGraph]:
    templates = [graph.model_copy(deep=True) for graph in _graphs.values()]
    if FEATURE_GRAPH in _graphs:
        templates.extend(
            WorkflowGraph.model_validate(value)
            for value in get_store().list_feature_flows()
        )
    return templates


def get_graph(graph_id: str) -> WorkflowGraph:
    if graph_id in _graphs:
        return _graphs[graph_id].model_copy(deep=True)
    if (
        FEATURE_GRAPH in _graphs
        and graph_id.startswith(FLOW_PREFIX)
        and (saved := get_store().get_feature_flow(graph_id))
    ):
        return WorkflowGraph.model_validate(saved)
    raise KeyError(graph_id)


def start_run(
    graph: WorkflowGraph,
    *,
    mode: str,
    inputs: dict | None = None,
    run_id: str | None = None,
) -> str:
    assert _client is not None
    run_id = run_id or str(uuid4())
    graph_data = graph.model_dump(mode="json")
    options: EnqueueOptions = {
        "queue_name": _QUEUE_NAME,
        "workflow_name": _WORKFLOW_NAME,
        "workflow_id": run_id,
        "serialization_type": _SERIALIZATION,
    }
    client = _client

    def enqueue(conn: Connection, run_inputs: dict) -> None:
        client.enqueue_in_transaction(
            conn, options, run_id, graph_data, mode, run_inputs
        )

    run_inputs = inputs or {}
    if mode == "feature" and graph.auto_bugfix and FEATURE_INPUT in run_inputs:
        run_inputs = {**run_inputs, FEATURE_INPUT: {**run_inputs[FEATURE_INPUT], "auto_bugfix": True}}
    get_store().create_run(run_id, graph_data, mode, run_inputs, enqueue)
    return run_id


def approve_run(
    run_id: str,
    approval_id: str,
    *,
    approved: bool,
    actor: str,
    reason: str = "",
    handoff: str | None = None,
) -> None:
    assert _client is not None
    client = _client

    def notify(conn: Connection, workflow_id: str, message: dict) -> None:
        client.send_in_transaction(
            conn,
            workflow_id,
            message,
            topic=approval_id,
            idempotency_key=approval_id,
            serialization_type=_SERIALIZATION,
        )

    get_store().decide_approval(
        run_id,
        approval_id,
        {"approved": approved, "actor": actor, "reason": reason, "handoff": handoff},
        notify,
    )


def stop_run(run_id: str) -> str:
    assert _client is not None
    client = _client

    def wake(conn: Connection, workflow_id: str, approval_id: str) -> None:
        client.send_in_transaction(
            conn,
            workflow_id,
            {"stop": True},
            topic=approval_id,
            idempotency_key=f"stop:{approval_id}",
            serialization_type=_SERIALIZATION,
        )

    return get_store().stop_run(run_id, wake)


def discard_changes(run_id: str) -> None:
    assert _work_root is not None
    if str(UUID(run_id)) != run_id:
        raise ValueError("Expected a canonical run ID")
    root = _work_root

    def cleanup(mode: str) -> None:
        parent = root / ("features" if mode == "feature" else "fixture-runs")
        name = (
            run_id if mode == "feature" else hashlib.sha256(run_id.encode()).hexdigest()
        )
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            parent_fd = os.open(parent, flags)
        except FileNotFoundError:
            return
        try:
            try:
                shutil.rmtree(name, dir_fd=parent_fd)
            except FileNotFoundError:
                try:
                    os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    return
                raise
        finally:
            os.close(parent_fd)

    get_store().discard_changes(run_id, cleanup)


async def _check_stop(run_id: str) -> None:
    if await asyncio.to_thread(get_store().stop_requested, run_id):
        raise StopRequested


class ExecutionFailure(Exception):
    """A graph stopped safely at a known execution boundary."""

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.code = code
        self.node_id: str | None = None


@dataclass
class WalkState:
    outputs: dict[str, dict]
    artifact_ids: list[str]
    frontier: list[str]
    changes: dict[str, dict] = field(default_factory=dict)
    new_artifacts: list[str] = field(default_factory=list)

    def record(self, node_id: str, output: dict, new_ids: list[str]) -> None:
        self.outputs[node_id] = output
        self.changes[node_id] = output
        if new_ids:
            self.artifact_ids.extend(new_ids)
            self.new_artifacts.extend(new_ids)
            self.frontier = new_ids

    def merge(self, branches: list[dict]) -> None:
        joined_frontier = []
        for branch in branches:
            self.outputs.update(branch["changes"])
            self.changes.update(branch["changes"])
            self.artifact_ids.extend(branch["new_artifacts"])
            self.new_artifacts.extend(branch["new_artifacts"])
            joined_frontier.extend(branch["frontier"])
        self.frontier = list(dict.fromkeys(joined_frontier))


def _initial_state(inputs: dict) -> WalkState:
    """Start a continuation run with the source run's completed node outputs."""
    seeded = inputs.get(SEED_INPUT)
    return WalkState(deepcopy(seeded) if isinstance(seeded, dict) else {}, [], [])


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _started(run_id: str) -> None:
    await asyncio.to_thread(get_store().started, run_id)


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _reserve(
    run_id: str,
    node_id: str,
    step_id: str,
    limit: int,
    scope: str,
    max_visits: int | None,
) -> str | None:
    return await asyncio.to_thread(
        get_store().reserve_step, run_id, node_id, step_id, limit, scope, max_visits
    )


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _event(
    run_id: str, key: str, kind: str, node_id: str, step_id: str, data: dict
) -> None:
    await asyncio.to_thread(
        get_store().record_event, run_id, key, kind, node_id, step_id, data
    )


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _complete(
    run_id: str, node_id: str, step_id: str, output: dict, drafts: list[dict]
) -> None:
    await asyncio.to_thread(
        get_store().node_result, run_id, node_id, step_id, output, drafts
    )


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _request_approval(
    run_id: str,
    approval_id: str,
    node_id: str,
    step_id: str,
    workflow_id: str,
    frontier: list[str],
    timeout_seconds: float,
) -> bool:
    return await asyncio.to_thread(
        get_store().request_approval,
        run_id,
        approval_id,
        node_id,
        step_id,
        workflow_id,
        frontier,
        timeout_seconds,
    )


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _claim_approval(
    run_id: str, approval_id: str, node_id: str, step_id: str, frontier: list[str]
) -> bool:
    return await asyncio.to_thread(
        get_store().claim_approval, run_id, approval_id, node_id, step_id, frontier
    )


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _close_approval(run_id: str, approval_id: str) -> dict:
    return await asyncio.to_thread(get_store().close_approval, run_id, approval_id)


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _finish(run_id: str, status: str, result: dict, error: str | None) -> str:
    stored = await asyncio.to_thread(get_store().finish, run_id, status, result, error)
    finish_run(run_id)
    return stored


def _launch_bugfix(parent: str, previous: dict, proposal: auto_bugfix.BugfixProposal) -> None:
    assert _work_root is not None
    store = get_store()
    child = str(uuid5(NAMESPACE_URL, f"sdlc/{parent}/auto-bugfix"))
    if store.get_run(child) is None:
        if not any(row["kind"] == "feature-commit" and row["data"].get("commit_sha") == proposal.candidate
                   for row in store.get_artifacts(parent)):
            return
        repo = _work_root / "features" / parent / "repository.git"
        try:
            request = auto_bugfix.prepare(parent, previous, proposal, repo)
            workflow = get_graph(BUGFIX_GRAPH)
        except (FeatureConfigurationError, HarnessError, KeyError):
            request = None
        if request is None:
            store.record_event(parent, "bugfix.auto_skipped", "bugfix.auto_skipped", None, None,
                               {"reason": "The retained candidate or offline Bugfix prerequisites are unavailable."})
            return
        start_run(workflow, mode="feature", inputs={FEATURE_INPUT: request}, run_id=child)
    store.record_event(parent, "bugfix.auto_launched", "bugfix.auto_launched", None, None,
                       {"run_id": child, "candidate": proposal.candidate, "source": proposal.source})


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=0.25)
async def _enqueue_bugfix(parent: str, previous: dict, proposal: dict) -> None:
    await asyncio.to_thread(_launch_bugfix, parent, previous, auto_bugfix.BugfixProposal(**proposal))


def _launch_god_recovery(
    parent: str,
    previous: dict,
    result: dict,
    error: str | None,
    failed_node: str | None,
    failure_code: str | None,
) -> dict:
    assert _work_root is not None
    store = get_store()
    parent_run = store.get_run(parent)
    if parent_run is None:
        return {"stopped": True}
    template = WorkflowGraph.model_validate(parent_run["graph"])
    if template.id == FEATURE_GRAPH and FEATURE_GRAPH in _graphs:
        template = _graphs[FEATURE_GRAPH].model_copy(deep=True)
    plan = god_mode.build_recovery(
        parent_id=parent,
        template=template,
        previous=previous,
        result=result,
        error=error,
        failed_node=failed_node,
        failure_code=failure_code,
    )
    if "stop" in plan:
        store.record_event(
            parent, "god_mode.stopped", "god_mode.stopped", None, None,
            {"reason": plan["stop"]},
        )
        return {"stopped": True}
    child = plan["run_id"]
    if store.get_run(child) is None:
        start_run(
            plan["workflow"], mode="feature",
            inputs={FEATURE_INPUT: plan["request"], SEED_INPUT: plan["seed"]},
            run_id=child,
        )
    store.record_event(
        parent, f"god_mode.recovery:{plan['attempt']}", "god_mode.recovery", None, None,
        {"run_id": child, "action": plan["action"], "entry": plan["entry"],
         "attempt": plan["attempt"], "reason": plan["reason"]},
    )
    return {"run_id": child}


@DBOS.step()
async def _enqueue_god_recovery(
    parent: str,
    previous: dict,
    result: dict,
    error: str | None,
    failed_node: str | None,
    failure_code: str | None,
) -> dict:
    return await asyncio.to_thread(
        _launch_god_recovery, parent, previous, result, error, failed_node, failure_code
    )


@DBOS.step()
async def _action_attempt(
    handler: str,
    run_id: str,
    node_id: str,
    step_id: str,
    attempt: int,
    mode: str,
    inputs: dict,
    outputs: dict,
    params: dict,
    artifact_ids: list[str],
) -> dict:
    # Import after DBOS registration so standalone tests can substitute the action registry.
    from .actions import execute_action

    assert _work_root is not None
    with tracer.start_as_current_span(
        "workflow.node",
        attributes={
            "workflow.node.id": node_id,
            "workflow.run.id": run_id,
            "session.id": run_id,
            "workflow.step.id": step_id,
            "workflow.node.attempt": attempt,
        },
    ) as span:

        def run_action() -> ActionResult:
            with (
                stop_checks(lambda: get_store().stop_requested(run_id)),
                runner_scope(run_id, step_id, node_id, attempt),
            ):
                return execute_action(
                    handler,
                    run_id=run_id,
                    step_id=step_id,
                    attempt=attempt,
                    mode=mode,
                    work_root=_work_root,
                    inputs=deepcopy(inputs),
                    outputs=deepcopy(outputs),
                    params=deepcopy(params),
                    artifact_ids=artifact_ids.copy(),
                )

        try:
            result = await asyncio.to_thread(run_action)
            payload = ActionResult.model_validate(result).model_dump(mode="json")
            json.dumps(payload, allow_nan=False)
        except StopRequested:
            span.set_attribute("workflow.node.status", "stopped")
            return {"stopped": True}
        except Exception as exc:  # noqa: BLE001 - action plug-in boundary
            # Only exceptions that explicitly mark a bounded, redacted message as public
            # may expose diagnostic detail through the run event.
            span.set_attribute("workflow.node.status", "failed")
            result = {"error": type(exc).__name__}
            if diagnostic := getattr(exc, "public_message", None):
                result["detail"] = str(diagnostic)[:10_000]
            return result
        span.set_attribute("workflow.node.status", "succeeded")
        return payload


async def _run_action(
    run_id: str,
    node_id: str,
    step_id: str,
    node: Node,
    mode: str,
    inputs: dict,
    state: WalkState,
) -> tuple[dict, list[dict]]:
    assert node.handler is not None
    if (
        node.handler == "release"
        or "requires_approval" in node.params
        or "requires_decision" in node.params
    ):
        approval_node = node.params.get(
            "requires_decision", node.params.get("requires_approval", "approve")
        )
        decision = (
            state.outputs.get(approval_node, {})
            if isinstance(approval_node, str)
            else {}
        )
        approval_id = decision.get("approval_id")
        if not isinstance(approval_id, str) or not await _claim_approval(
            run_id, approval_id, approval_node, step_id, state.frontier
        ):
            raise ExecutionFailure(
                f"Node {node_id} requires approval of the current artifact lineage."
            )
    for attempt in range(1, node.max_attempts + 1):
        result = await _action_attempt(
            node.handler,
            run_id,
            node_id,
            step_id,
            attempt,
            mode,
            inputs,
            state.outputs,
            node.params,
            state.artifact_ids,
        )
        if result.get("stopped"):
            raise StopRequested
        await _check_stop(run_id)
        if "error" not in result:
            break
        if result["error"] == "RunnerAuthenticationError":
            raise ExecutionFailure(
                result.get("detail") or "The runner could not authenticate on the Kata host.",
                code="runner_auth",
            )
        if attempt == node.max_attempts:
            if result["error"] == "RunnerTimeout":
                raise ExecutionFailure(
                    f"{node.label} reached the runner’s time limit.",
                    code="runner_timeout",
                )
            if result["error"] in {"HarnessError", "RunnerProcessError"}:
                detail = result.get("detail")
                message = (
                    f"{node.label} coding runner failed: {detail}"
                    if detail
                    else f"{node.label} coding runner failed."
                )
                raise ExecutionFailure(message, code="runner_failed")
            detail = result.get("detail")
            suffix = f": {detail}" if detail else ""
            raise ExecutionFailure(
                f"Node {node_id} failed after {attempt} attempt(s) ({result['error']}){suffix}."
            )
        await _event(
            run_id,
            f"{step_id}:retry:{attempt}",
            "node.retry",
            node_id,
            step_id,
            {"attempt": attempt, "error": result["error"]},
        )
        await DBOS.sleep_async(min(0.25 * (2 ** (attempt - 1)), 4))
    drafts = []
    known = set(state.artifact_ids)
    for index, draft in enumerate(result["artifacts"]):
        parents = (
            draft["parent_ids"] if draft["parent_ids"] is not None else state.frontier
        )
        if not known.issuperset(parents):
            raise ExecutionFailure(
                f"Node {node_id} declared an unknown artifact parent."
            )
        drafts.append(
            {
                **draft,
                "id": str(uuid5(NAMESPACE_URL, f"{run_id}/{step_id}/artifact/{index}")),
                "run_id": run_id,
                "node_id": node_id,
                "step_id": step_id,
                "parent_ids": list(dict.fromkeys(parents)),
            }
        )
    return result["output"], drafts


async def _select_edge(run_id: str, step_id: str, edge: Edge) -> None:
    await _event(
        run_id,
        f"{step_id}:edge:{edge.target}",
        "edge.selected",
        edge.source,
        step_id,
        {"source": edge.source, "target": edge.target, "label": edge.label},
    )


@DBOS.workflow(name="sdlc-graph-branch", serialization_type=_SERIALIZATION)
async def _branch(
    run_id: str,
    graph_data: dict,
    mode: str,
    inputs: dict,
    start: str,
    join: str,
    scope: str,
    depth: int,
    outputs: dict,
    artifact_ids: list[str],
    frontier: list[str],
) -> dict:
    graph = WorkflowGraph.model_validate(graph_data)
    state = WalkState(outputs, artifact_ids, frontier)
    try:
        result = await _walk(
            run_id, graph, graph_data, mode, inputs, start, join, scope, depth, state
        )
    except StopRequested:
        return {"error": "Run stopped by the operator."}
    except ExecutionFailure as exc:
        return {"error": str(exc)}
    return {
        "result": result,
        "changes": state.changes,
        "new_artifacts": state.new_artifacts,
        "frontier": state.frontier,
    }


async def _fork(
    run_id: str,
    graph: WorkflowGraph,
    graph_data: dict,
    mode: str,
    inputs: dict,
    node: Node,
    node_id: str,
    step_id: str,
    depth: int,
    state: WalkState,
) -> dict:
    if depth >= graph.max_parallel_depth:
        raise ExecutionFailure(
            f"Node {node_id} exceeded the parallel depth limit of {graph.max_parallel_depth}."
        )
    handles = []
    launch_error = None
    for index, edge in enumerate(graph.transitions(node_id, {})):
        try:
            await _select_edge(run_id, step_id, edge)
            branch_scope = f"{step_id}/branch-{index + 1}"
            with SetWorkflowID(f"{run_id}/{branch_scope}"):
                handle = await DBOS.start_workflow_async(
                    _branch,
                    run_id,
                    graph_data,
                    mode,
                    inputs,
                    edge.target,
                    node.join,
                    branch_scope,
                    depth + 1,
                    state.outputs.copy(),
                    state.artifact_ids.copy(),
                    state.frontier.copy(),
                )
            handles.append((edge.target, handle))
        except Exception as exc:  # noqa: BLE001 - drain branches already started
            launch_error = exc
            break
    results = []
    for name, handle in handles:
        try:
            result = await handle.get_result()
        except Exception as exc:  # noqa: BLE001 - failed child must not skip its siblings
            result = {"error": f"Branch {name} interrupted by {type(exc).__name__}."}
        results.append((name, result))
    await _check_stop(run_id)
    if launch_error is not None:
        raise launch_error
    errors = [branch["error"] for _, branch in results if "error" in branch]
    if errors:
        raise ExecutionFailure(
            f"Parallel branches did not converge: {' '.join(errors)}"
        )
    state.merge([branch for _, branch in results])
    return {"branches": {name: branch["result"] for name, branch in results}}


async def _walk(
    run_id: str,
    graph: WorkflowGraph,
    graph_data: dict,
    mode: str,
    inputs: dict,
    node_id: str,
    stop: str | None,
    scope: str,
    depth: int,
    state: WalkState,
) -> dict:
    ordinal = 0
    entered_from: str | None = None
    output: dict[str, Any] = {}
    join_output: dict | None = None
    while node_id != stop:
        await _check_stop(run_id)
        ordinal += 1
        step_id = f"{scope}/{ordinal}:{node_id}"
        node = graph.nodes[node_id]
        try:
            error = await _reserve(
                run_id, node_id, step_id, graph.max_steps, scope, node.max_visits
            )
            if error:
                await _check_stop(run_id)
                repair_budget = node_id == "repair" and error == (
                    f"Node repair exhausted its visit budget of {node.max_visits}."
                )
                raise ExecutionFailure(error, code="repair_visit_budget" if repair_budget else None)
            drafts = []
            if node.kind == "action":
                output, drafts = await _run_action(
                    run_id, node_id, step_id, node, mode, inputs, state
                )
            elif node.kind == "fork":
                join_output = await _fork(
                    run_id,
                    graph,
                    graph_data,
                    mode,
                    inputs,
                    node,
                    node_id,
                    step_id,
                    depth,
                    state,
                )
                output = join_output
            elif node.kind == "join":
                if join_output is None:
                    raise ExecutionFailure(
                        f"Node {node_id} requires completed fork branches."
                    )
                output, join_output = join_output, None
            elif node.kind == "approval":
                approval_id = str(uuid5(NAMESPACE_URL, f"{run_id}/{step_id}/approval"))
                timeout = float(node.params.get("timeout_seconds", 86_400))
                workflow_id = DBOS.workflow_id
                assert workflow_id is not None
                requested = await _request_approval(
                    run_id,
                    approval_id,
                    node_id,
                    step_id,
                    workflow_id,
                    state.frontier,
                    timeout,
                )
                if requested is False:
                    raise StopRequested
                # DBOS records the receive once it starts. Read the database
                # clock again when replaying the gap before the receive starts.
                remaining = await asyncio.to_thread(
                    get_store().approval_seconds_remaining, approval_id
                )
                await DBOS.recv_async(topic=approval_id, timeout_seconds=remaining)
                await _check_stop(run_id)
                output = await _close_approval(run_id, approval_id)
            else:
                if stop is not None:
                    raise ExecutionFailure(
                        f"Branch hit terminal {node_id} before reaching {stop}."
                    )
                output = {
                    "terminal": node_id,
                    "status": node.params.get("status", "succeeded"),
                }
            await _complete(run_id, node_id, step_id, output, drafts)
            state.record(node_id, output, [draft["id"] for draft in drafts])
            if node.kind == "terminal":
                return {**output, "terminal_from": entered_from} if graph.auto_bugfix else output
            if node.kind == "fork":
                assert node.join is not None
                node_id = node.join
                continue
            transitions = graph.transitions(
                node_id, {"output": output, "nodes": state.outputs, "input": inputs}
            )
            if not transitions:
                raise ExecutionFailure(f"No edge matched at node {node_id}.")
            edge = transitions[0]
            await _select_edge(run_id, step_id, edge)
            entered_from, node_id = node_id, edge.target
        except ExecutionFailure as exc:
            exc.node_id = node_id
            await _event(
                run_id,
                f"{step_id}:failed",
                "node.failed",
                node_id,
                step_id,
                {"error": str(exc), **({"code": exc.code} if exc.code else {})},
            )
            raise
    return output


@DBOS.workflow(name=_WORKFLOW_NAME, serialization_type=_SERIALIZATION)
async def _run(run_id: str, graph_data: dict, mode: str, inputs: dict) -> dict:
    graph = WorkflowGraph.model_validate(graph_data)
    state = _initial_state(inputs)
    repair_budget = False
    failed_node: str | None = None
    failure_code: str | None = None
    await _started(run_id)
    try:
        result = await _walk(
            run_id, graph, graph_data, mode, inputs, graph.entry, None, "root", 0, state
        )
        status = result["status"]
        error = None
        if status == "failed":
            error = f"Workflow reached terminal {result['terminal']}."
            if any(
                state.outputs.get(node_id, {}).get("status") == "rejected"
                for node_id, node in graph.nodes.items()
                if node.kind == "approval" and node_id != "needs_decision"
            ):
                status = "rejected"
                error = "The release approval was declined."
    except StopRequested:
        result = {
            "status": "stopped",
            "outputs": state.outputs,
            "artifact_ids": state.artifact_ids,
        }
        # A live stop can interrupt replay before an already-recorded DBOS step.
        # Finish this projection idempotently without consuming its step index.
        await asyncio.to_thread(get_store().finish, run_id, "stopped", result, None)
        return result
    except ExecutionFailure as exc:
        status, result, error = "failed", {}, str(exc)
        repair_budget = exc.code == "repair_visit_budget"
        failure_code = exc.code
        failed_node = exc.node_id
    except Exception as exc:  # noqa: BLE001 - top-level operational failure
        # DBOS workflow-control exceptions inherit BaseException and propagate.
        status, result, error = (
            "failed",
            {},
            f"Workflow interrupted by {type(exc).__name__}.",
        )
    result = {
        **result,
        "status": status,
        "outputs": state.outputs,
        "artifact_ids": state.artifact_ids,
    }
    stored_status = await _finish(run_id, status, result, error)
    previous = inputs.get(FEATURE_INPUT, {})
    if (
        stored_status == "failed"
        and mode == "feature"
        and previous
        and "bugfix" not in previous
        and previous.get("god_mode")
    ):
        await _enqueue_god_recovery(
            run_id, previous, result, error, failed_node, failure_code
        )
    if (
        stored_status == "failed"
        and mode == "feature"
        and previous
        and "bugfix" not in previous
        and not previous.get("god_mode")
    ):
        proposal = auto_bugfix.propose(graph, result, repair_budget=repair_budget, fresh=set(state.changes))
        if proposal is not None:
            await _enqueue_bugfix(run_id, previous, asdict(proposal))
    return {**result, "status": stored_status or status}
