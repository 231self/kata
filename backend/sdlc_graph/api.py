"""HTTP surface for workflow discovery, execution, evidence and release approvals."""

import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)
from sqlalchemy.exc import SQLAlchemyError

from . import run_outcome, runtime
from .bugfix_assist import BugfixSuggestion, NoBugfixSuggestion, suggest_fields
from .feature import (
    FEATURE_INPUT,
    FeatureCandidateError,
    FeatureConfigurationError,
    FeatureSpec,
    ProjectId,
    WorkspaceDirectory,
    _project_base,
    add_workspace,
    browse_workspace,
    bugfix_intake,
    intake,
    prepare_resume,
    projects,
    run_options,
    snapshotted_run_in,
    workspace_settings,
)
from .feature_flows import (
    BUGFIX_GRAPH,
    FEATURE_GRAPH,
    FLOW_PREFIX,
    continuation_missing,
    continuation_seed,
    proceed_entry,
    proceed_flow,
    resume_flow,
    validate_feature_flow,
)
from .feature_io import FeatureInfrastructureError, preflight_bugfix_image
from .feature_review import PYTEST_FILE, REVIEW_POLICY, checklist
from .graph import Identifier, WorkflowGraph
from .harness import HarnessError
from .openspec import change_archive
from .openspec_import import (
    Change,
    MarkdownInput,
    OpenSpecError,
    OpenSpecNotFound,
    OpenSpecStale,
    Selection,
    delivery_spec,
    list_changes,
    parse_markdown,
    read_change,
)
from .planner import PLANNER_INPUT, OmlxSettings, PlannerConfigurationError, PlannerName
from .runner_models import (
    MODEL_HANDLERS,
    ModelChoice,
    ModelDiscoveryError,
    ModelOption,
    model_catalog,
)
from .runner_stream import read_events as read_runner_events
from .runners import DEFAULT_RUNNER, RunnerName, available, catalog, runner_for
from .spec_progress import recorded_progress
from .store import TERMINAL_STATUSES
from .telemetry import configure_tracing, tracer

_SPEC_DRAFT_SLOTS = BoundedSemaphore(2)
_MODEL_CATALOG_SLOTS = BoundedSemaphore(3)
_BUGFIX_SUGGEST_SLOTS = BoundedSemaphore(2)
_RUNNER_STREAM_EPOCH = uuid4().hex


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RunRequest(Payload):
    graph_id: str = Field(min_length=1, max_length=80)
    mode: Literal["demo", "codex"] = "demo"
    planner: PlannerName = "deterministic"
    inputs: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("inputs")
    @classmethod
    def validate_inputs(cls, inputs: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if "feedback" in inputs:
            raise ValueError("feedback is supplied by the telemetry store")
        if PLANNER_INPUT in inputs:
            raise ValueError("Select a planner using the planner field")
        if FEATURE_INPUT in inputs:
            raise ValueError("Submit a feature spec through the features endpoint")
        try:
            encoded = json.dumps(inputs, allow_nan=False)
        except ValueError as exc:
            raise ValueError("inputs must contain finite JSON values") from exc
        if len(encoded) > 16_384:
            raise ValueError("inputs must fit in 16 KiB")
        return inputs


class RunDeleteRequest(Payload):
    ids: list[UUID] | None = Field(default=None, min_length=1, max_length=500)
    all: bool = False

    @model_validator(mode="after")
    def one_scope(self):
        if self.all and self.ids:
            raise ValueError("Supply ids or all, not both")
        if not self.all and not self.ids:
            raise ValueError("Supply run ids or set all to true")
        return self


class ApprovalRequest(Payload):
    approved: bool = Field(strict=True)
    actor: str = Field(min_length=1, max_length=100)
    reason: str = Field(default="", max_length=1000)
    handoff: Literal["patch", "apply", "commit", "pr"] | None = None


class FeedbackRequest(Payload):
    metric: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_.-]*$")
    value: float = Field(allow_inf_nan=False)
    detail: str = Field(default="", max_length=2000)


class FeatureRequest(Payload):
    project: ProjectId
    spec: FeatureSpec | None = None
    openspec: Selection | None = None
    runner: RunnerName = DEFAULT_RUNNER
    flow_id: Identifier = FEATURE_GRAPH
    flow_version: int | None = Field(default=None, ge=1)
    run_in: ProjectId | None = None
    expected_base_sha: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    god_mode: bool | None = None
    node_models: dict[Identifier, ModelChoice] = Field(
        default_factory=dict, max_length=32
    )

    @model_validator(mode="after")
    def one_source(self):
        if (self.spec is None) == (self.openspec is None):
            raise ValueError("Supply either a feature spec or an OpenSpec selection")
        return self


class BugfixRequest(Payload):
    request_id: UUID
    spec: FeatureSpec
    test_path: str = Field(max_length=240, pattern=PYTEST_FILE)
    runner: RunnerName = DEFAULT_RUNNER
    run_in: ProjectId | None = None
    timeout_seconds: int | None = Field(default=None, ge=60, le=3600)
    node_models: dict[Identifier, ModelChoice] = Field(default_factory=dict, max_length=32)


class BugfixSuggestRequest(Payload):
    runner: RunnerName = DEFAULT_RUNNER


class FeatureRetryRequest(Payload):
    request_id: UUID
    runner: RunnerName
    timeout_seconds: int | None = Field(default=None, ge=60, le=3600)
    node_models: dict[Identifier, ModelChoice | None] = Field(
        default_factory=dict, max_length=32
    )


class FeatureResumeRequest(Payload):
    candidate: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    checklist_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class FeatureProceedRequest(Payload):
    request_id: UUID
    runner: RunnerName = DEFAULT_RUNNER
    timeout_seconds: int | None = Field(default=None, ge=60, le=3600)
    repair_instructions: str | None = Field(default=None, min_length=1, max_length=3500)
    bugfix_run: UUID | None = None
    run_in: ProjectId | None = None
    node_models: dict[Identifier, ModelChoice | None] = Field(
        default_factory=dict, max_length=32
    )


class WorkspaceRequest(Payload):
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=1024)


class SpecMessage(Payload):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=4000)


class SpecDraftRequest(Payload):
    runner: RunnerName = DEFAULT_RUNNER
    messages: list[SpecMessage] = Field(min_length=1, max_length=12)
    current_spec: FeatureSpec | None = None


class SpecDraft(Payload):
    reply: str = Field(min_length=1, max_length=2000)
    spec: FeatureSpec | None


class FlowRequest(Payload):
    graph: WorkflowGraph
    expected_version: int = Field(ge=0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    tracing = configure_tracing()
    try:
        await asyncio.to_thread(
            runtime.configure,
            database_url=os.getenv("SDLC_DATABASE_URL"),
            graph_dir=Path(os.getenv("SDLC_GRAPH_DIR", "workflows")).resolve(),
            work_root=Path(os.getenv("SDLC_WORK_ROOT", ".sdlc")).resolve(),
        )
        try:
            await asyncio.to_thread(runtime.launch)
            yield
        finally:
            await asyncio.to_thread(runtime.shutdown)
    finally:
        tracing.shutdown()


app = FastAPI(title="Kata 型 - Agentic SDLC Loop", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[
        host.strip()
        for host in os.getenv("SDLC_ALLOWED_HOSTS", "127.0.0.1,localhost,[::1]").split(
            ","
        )
        if host.strip()
    ],
    www_redirect=False,
)


@app.exception_handler(RequestValidationError)
async def invalid_request(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Rejected input may not be JSON-serializable, or may contain private data.
    errors = [
        {key: error[key] for key in ("loc", "type", "msg")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


def require_run(run_id: UUID):
    run = runtime.get_store().get_run(str(run_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run")
    return run


@app.get("/api/health")
def health() -> dict[str, str]:
    try:
        ready = runtime.get_store().ready()
    except SQLAlchemyError:
        ready = False
    if not ready:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ready"}


@app.get("/api/config")
def config() -> dict[str, list[str]]:
    return {
        "modes": ["demo", "codex"]
        if os.getenv("SDLC_ENABLE_CODEX") == "1"
        else ["demo"],
        "planners": ["deterministic", "magenticbrain"]
        if os.getenv("SDLC_OMLX_BASE_URL", "").strip()
        else ["deterministic"],
    }


@app.get("/api/graphs")
def graphs():
    return runtime.list_graphs()


@app.get("/api/graphs/{graph_id}")
def graph(graph_id: str):
    try:
        return runtime.get_graph(graph_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown graph") from exc


@app.get("/api/runs")
def runs(limit: Annotated[int, Query(ge=1, le=100)] = 50):
    return runtime.get_store().list_runs(limit=limit)


def _history_entry(row: dict, names: dict[str, str]) -> dict:
    """Shape a run row into a compact, navigable history entry."""
    inputs = row.get("inputs") if isinstance(row.get("inputs"), dict) else {}
    feature = inputs.get(FEATURE_INPUT)
    feature = feature if isinstance(feature, dict) else {}
    spec = feature.get("spec") if isinstance(feature.get("spec"), dict) else {}
    project_id = feature.get("project") if isinstance(feature.get("project"), str) else None
    planner = inputs.get(PLANNER_INPUT)
    planner_model = (
        planner.get("model") if isinstance(planner, dict) else None
    )
    lineage = None
    proceed = feature.get("proceed")
    if isinstance(proceed, dict) and proceed.get("source_run"):
        lineage = {"kind": "proceed", "source_run": str(proceed["source_run"])}
    elif feature.get("retry_of"):
        lineage = {"kind": "retry", "source_run": str(feature["retry_of"])}
    elif isinstance(feature.get("resume"), dict) and feature["resume"].get("run_id"):
        lineage = {"kind": "resume", "source_run": str(feature["resume"]["run_id"])}
    approvals = row.get("approvals") or []
    handoff = next(
        (item.get("handoff") for item in approvals if item.get("handoff")), None
    )
    openspec = feature.get("openspec_source")
    acceptance = spec.get("acceptance")
    runner = feature.get("runner")
    if not isinstance(runner, str):
        runner = row.get("mode") if row.get("mode") in {"demo", "codex"} else None
    node_models = feature.get("node_models")
    return {
        "id": row["id"],
        "graph_id": row["graph_id"],
        "graph_name": row.get("graph_name"),
        "graph_version": row["graph_version"],
        "mode": row["mode"],
        "status": row["status"],
        "step_count": row.get("step_count", 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "error": row.get("error"),
        "project": (
            {"id": project_id, "name": names.get(project_id, project_id)}
            if project_id
            else None
        ),
        "title": spec.get("title") if isinstance(spec.get("title"), str) else None,
        "runner": runner,
        "planner_model": planner_model if isinstance(planner_model, str) else None,
        "node_models": node_models if isinstance(node_models, dict) else {},
        "base_sha": feature.get("base_sha")
        if isinstance(feature.get("base_sha"), str)
        else None,
        "acceptance_count": len(acceptance) if isinstance(acceptance, list) else 0,
        "openspec_change": openspec.get("change")
        if isinstance(openspec, dict) and isinstance(openspec.get("change"), str)
        else None,
        "lineage": lineage,
        "handoff": handoff,
        "approvals": [
            {
                "id": item["id"],
                "node_id": item["node_id"],
                "status": item["status"],
                "actor": item.get("actor"),
                "reason": item.get("reason"),
                "handoff": item.get("handoff"),
                "created_at": item["created_at"],
                "decided_at": item.get("decided_at"),
            }
            for item in approvals
        ],
        "artifact_count": row.get("artifact_count", 0),
        "god_mode": bool(feature.get("god_mode")),
        "god_attempts": int(feature.get("god_attempts", 0))
        if isinstance(feature.get("god_attempts"), int)
        else 0,
    }


@app.get("/api/runs/history")
def run_history(limit: Annotated[int, Query(ge=1, le=200)] = 100):
    """Compact run history with project, spec, lineage, approval and handoff details."""
    try:
        names = {key: project.name for key, project in projects().items()}
    except FeatureConfigurationError:
        names = {}
    return [
        _history_entry(row, names)
        for row in runtime.get_store().list_run_history(limit=limit)
    ]


@app.get("/api/runs/{run_id}/chain")
def run_chain(run_id: UUID) -> dict:
    target = require_run(run_id)
    try:
        names = {key: project.name for key, project in projects().items()}
    except FeatureConfigurationError:
        names = {}
    store = runtime.get_store()
    by_id = {
        entry["id"]: entry
        for entry in (
            _history_entry(row, names) for row in store.list_run_history(limit=200)
        )
    }
    target_id = str(target["id"])
    if target_id not in by_id:
        raise HTTPException(status_code=404, detail="The run is not in recent history")
    def source(entry: dict) -> str | None:
        lineage = entry.get("lineage")
        return lineage["source_run"] if isinstance(lineage, dict) else None
    root = target_id
    seen = set()
    while root not in seen:
        seen.add(root)
        parent = source(by_id[root])
        if not parent or parent not in by_id:
            break
        root = parent
    children: dict[str, list[str]] = {}
    for rid, entry in by_id.items():
        parent = source(entry)
        if parent in by_id:
            children.setdefault(parent, []).append(rid)
    order = []
    queue = [root]
    visited = set()
    while queue:
        rid = queue.pop(0)
        if rid in visited:
            continue
        visited.add(rid)
        order.append(rid)
        queue.extend(sorted(children.get(rid, []), key=lambda item: by_id[item]["created_at"]))
    runs_out = []
    correction_refs: dict[str, list[dict]] = {}

    def set_correction_status(ids: list[str], status: str) -> None:
        for correction_id in ids:
            for correction in correction_refs.get(correction_id, []):
                correction["status"] = status

    for rid in order:
        entry = by_id[rid]
        events = store.get_events(rid)
        god = next(
            (event for event in reversed(events)
             if event.get("kind") in {"god_mode.recovery", "god_mode.stopped"}),
            None,
        )
        artifacts = getattr(store, "get_artifacts", lambda _run_id: [])(rid)
        repairs = []
        latest_ledger = None
        for artifact in artifacts:
            kind = artifact.get("kind")
            data = artifact.get("data") if isinstance(artifact.get("data"), dict) else {}
            if kind == "feature-repair-progress":
                corrections = []
                for raw in data.get("corrections", [])[:24]:
                    if not isinstance(raw, dict):
                        continue
                    correction = {
                        "id": raw.get("id"),
                        "criterion": raw.get("criterion"),
                        "requested_outcome": raw.get("requested_outcome"),
                        "status": "repair_attempted",
                    }
                    if isinstance(correction["id"], str):
                        correction_refs.setdefault(correction["id"], []).append(correction)
                    corrections.append(correction)
                repairs.append({
                    "attempt": data.get("attempt"),
                    "strategy": data.get("strategy"),
                    "commit_before": data.get("commit_before"),
                    "commit_sha": data.get("commit_sha"),
                    "changed_paths": [
                        path for path in data.get("changed_paths", [])[:40]
                        if isinstance(path, str)
                    ],
                    "corrections": corrections,
                })
            elif kind == "feature-review-route" and isinstance(data.get("blocker_ledger"), dict):
                ledger = data["blocker_ledger"]
                latest_ledger = ledger
                resolved_ids = [
                    item.get("id") for item in ledger.get("cleared", [])
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                ]
                set_correction_status(resolved_ids, "resolved")
                open_ids = {
                    item.get("id") for item in ledger.get("open", [])
                    if isinstance(item, dict)
                }
                for item in ledger.get("open", []):
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        set_correction_status(
                            [item["id"]],
                            "still_failing"
                            if item.get("last_seen_sha") == ledger.get("commit_sha")
                            else "reported",
                        )
                if not ledger.get("partial_reviewers"):
                    for correction_id, refs in correction_refs.items():
                        if correction_id in open_ids:
                            continue
                        for correction in refs:
                            if correction["status"] == "repair_attempted":
                                correction["status"] = "resolved"
        blockers = None
        if latest_ledger is not None:
            open_items = [
                item for item in latest_ledger.get("open", []) if isinstance(item, dict)
            ]
            blockers = {
                "commit_sha": latest_ledger.get("commit_sha"),
                "open": len(open_items),
                "recurring": sum(
                    1 for item in open_items if item.get("review_count", 0) > 1
                ),
                "resolved": len(latest_ledger.get("cleared", [])),
                "partial_reviewers": latest_ledger.get("partial_reviewers", []),
            }
        runs_out.append({
            "id": rid,
            "status": entry["status"],
            "step_count": entry.get("step_count", 0),
            "graph_id": entry["graph_id"],
            "graph_name": entry.get("graph_name"),
            "title": entry.get("title"),
            "created_at": entry["created_at"],
            "updated_at": entry["updated_at"],
            "error": entry.get("error"),
            "lineage": entry.get("lineage"),
            "god_mode": bool(entry.get("god_mode")),
            "god_attempts": entry.get("god_attempts", 0),
            "god_event": None if god is None else {
                "kind": god["kind"],
                "run_id": god["data"].get("run_id"),
                "action": god["data"].get("action"),
                "attempt": god["data"].get("attempt"),
                "reason": god["data"].get("reason"),
            },
            "repairs": repairs,
            "blockers": blockers,
        })
    return {"root": root, "runs": runs_out}


@app.post("/api/runs/delete")
def delete_runs(payload: RunDeleteRequest) -> dict[str, list]:
    """Delete selected finished runs or all finished runs in history."""
    return runtime.get_store().delete_run_history(
        ids=[str(run_id) for run_id in payload.ids] if payload.ids else None,
        all_runs=payload.all,
    )


@app.post("/api/runs", status_code=202)
def start(payload: RunRequest) -> dict[str, str]:
    if payload.graph_id in {FEATURE_GRAPH, BUGFIX_GRAPH} or payload.graph_id.startswith(FLOW_PREFIX):
        raise HTTPException(
            status_code=422, detail="Submit a feature spec through /api/features"
        )
    if payload.mode not in config()["modes"]:
        raise HTTPException(status_code=409, detail="Codex mode is disabled")
    inputs = dict(payload.inputs)
    settings = None
    if payload.planner == "magenticbrain":
        try:
            settings = OmlxSettings.from_env()
        except PlannerConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        if settings is None:
            raise HTTPException(
                status_code=409, detail="MagenticBrain planner is disabled"
            )
    workflow = graph(payload.graph_id)
    if settings is not None:
        if not any(node.handler == "plan" for node in workflow.nodes.values()):
            raise HTTPException(
                status_code=409, detail="This workflow has no compatible planning step"
            )
        inputs[PLANNER_INPUT] = {"model": settings.model}
    with tracer.start_as_current_span(
        "workflow.enqueue",
        attributes={
            "workflow.graph.id": payload.graph_id,
            "workflow.mode": payload.mode,
            "workflow.planner": payload.planner,
        },
    ) as span:
        run_id = runtime.start_run(workflow, mode=payload.mode, inputs=inputs)
        span.set_attribute("workflow.run.id", run_id)
        span.set_attribute("session.id", run_id)
    return {"id": run_id}


@app.get("/api/feature-runners")
def feature_runners():
    return {"default": DEFAULT_RUNNER, "runners": catalog()}


@app.get("/api/feature-workspaces/config")
def feature_workspace_config():
    try:
        settings = workspace_settings()
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"roots": [str(root) for root in settings[0]] if settings else []}


@app.get("/api/feature-workspaces/directories")
def feature_workspace_directories(
    path: Annotated[str, Query(min_length=1, max_length=1024)],
) -> WorkspaceDirectory:
    try:
        settings = workspace_settings()
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not settings:
        raise HTTPException(
            status_code=409, detail="Workspace registration is disabled on the host"
        )
    try:
        return browse_workspace(path, settings[0])
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/api/feature-workspaces", status_code=201)
def register_feature_workspace(payload: WorkspaceRequest):
    try:
        row = add_workspace(payload.name, payload.path)
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"id": row["id"], "name": row["name"], "draft_pr": False}


def _require_runner(name: RunnerName) -> None:
    if not available(name):
        raise HTTPException(
            status_code=409, detail=f"The {name} runner is unavailable on the host"
        )


@app.get("/api/feature-runners/{runner}/models")
def feature_runner_models(runner: RunnerName) -> list[ModelOption]:
    _require_runner(runner)
    if not _MODEL_CATALOG_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=429, detail="Model discovery is busy. Try again shortly."
        )
    try:
        return model_catalog(runner)
    except ModelDiscoveryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    finally:
        _MODEL_CATALOG_SLOTS.release()


def _verify_node_models(workflow: WorkflowGraph, payload: FeatureRequest) -> None:
    if not payload.node_models:
        return
    for node_id in payload.node_models:
        node = workflow.nodes.get(node_id)
        if node is None or node.handler not in MODEL_HANDLERS:
            raise HTTPException(
                status_code=422, detail=f"Node {node_id} does not use a feature model."
            )
    catalog_by_id = {item.id: item for item in feature_runner_models(payload.runner)}
    for node_id, choice in payload.node_models.items():
        option = catalog_by_id.get(choice.model)
        if option is None or (
            choice.effort is not None and choice.effort not in option.efforts
        ):
            raise HTTPException(
                status_code=422,
                detail=f"The selected model or effort is unavailable for node {node_id}.",
            )


@app.post("/api/feature-spec/draft", response_model=SpecDraft)
def draft_feature_spec(payload: SpecDraftRequest) -> SpecDraft:
    _require_runner(payload.runner)
    roles = [message.role for message in payload.messages]
    if (
        roles
        != ["user" if index % 2 == 0 else "assistant" for index in range(len(roles))]
        or roles[-1] != "user"
    ):
        raise HTTPException(
            status_code=422,
            detail="Send alternating chat messages ending with a user prompt",
        )
    prompt = (
        "Help the user author a proposed OpenSpec change. Carry forward their stated requirements. "
        "Ask a focused question when a material decision is missing. Use null for spec until "
        "there is enough information to draft a title, brief, and verifiable acceptance criteria. "
        "Keep implementation decisions out of the requirements unless the user requests them. "
        "The user will edit or submit any draft. You have no repository or other external context.\n\n"
        + payload.model_dump_json(exclude={"runner"})
    )
    if not _SPEC_DRAFT_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=429, detail="Spec drafting is busy. Try again shortly."
        )
    try:
        with tracer.start_as_current_span(
            "feature.spec.draft", attributes={"workflow.runner": payload.runner}
        ):
            return runner_for(payload.runner, Path.cwd(), Path.cwd()).draft(
                prompt, SpecDraft
            )
    except HarnessError:
        raise HTTPException(
            status_code=502,
            detail="The runner could not draft the spec. Try again or edit it directly.",
        ) from None
    finally:
        _SPEC_DRAFT_SLOTS.release()


def _checked_flow(workflow: WorkflowGraph) -> dict:
    try:
        validate_feature_flow(workflow, graph(FEATURE_GRAPH))
        data = workflow.model_dump(mode="json")
        if len(json.dumps(data, allow_nan=False)) > 131_072:
            raise ValueError("A feature flow must fit in 128 KiB")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return data


@app.post("/api/feature-flows/validate", response_model=WorkflowGraph)
def preview_feature_flow(workflow: WorkflowGraph):
    return _checked_flow(workflow)


@app.post("/api/feature-flows", status_code=201, response_model=WorkflowGraph)
def save_feature_flow(payload: FlowRequest):
    workflow = payload.graph
    _checked_flow(workflow)
    existing = runtime.get_store().get_feature_flow(workflow.id)
    if (existing["version"] if existing else 0) != payload.expected_version:
        raise HTTPException(
            status_code=409, detail="This flow changed. Reload it or save a new copy."
        )
    revised = workflow.model_copy(update={"version": payload.expected_version + 1})
    if not runtime.get_store().save_feature_flow(revised.model_dump(mode="json")):
        raise HTTPException(
            status_code=409, detail="This flow changed. Reload it or save a new copy."
        )
    return revised


@app.get("/api/feature-projects")
def feature_projects():
    try:
        return [
            {
                "id": key,
                "name": project.name,
                "draft_pr": project.github_repo is not None,
            }
            for key, project in projects().items()
        ]
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.get("/api/feature-projects/{project}/run-options")
def feature_run_options(project: ProjectId) -> dict:
    try:
        return run_options(project)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown or disabled feature project") from None
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


def _openspec_checkout(project: ProjectId) -> Path:
    try:
        return projects()[project].checkout
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Unknown or disabled feature project"
        ) from None
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.get("/api/feature-projects/{project}/openspec")
def feature_openspec_changes(project: ProjectId) -> dict[str, list[str]]:
    try:
        return {"changes": list_changes(_openspec_checkout(project))}
    except OpenSpecError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _read_openspec(project: ProjectId, change: str) -> Change:
    try:
        return read_change(_openspec_checkout(project), change)
    except OpenSpecNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except OpenSpecError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/api/feature-projects/{project}/openspec/{change}")
def feature_openspec_change(project: ProjectId, change: str) -> Change:
    return _read_openspec(project, change)


@app.post("/api/feature-spec/openspec-preview")
def preview_openspec(payload: MarkdownInput) -> Change:
    try:
        return parse_markdown(payload.markdown)
    except OpenSpecError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/api/features", status_code=202)
def start_feature(payload: FeatureRequest) -> dict[str, str]:
    if payload.flow_id != FEATURE_GRAPH and not payload.flow_id.startswith(FLOW_PREFIX):
        raise HTTPException(status_code=422, detail="Select a feature delivery flow")
    workflow = graph(payload.flow_id)
    if payload.flow_version is not None and payload.flow_version != workflow.version:
        raise HTTPException(
            status_code=409, detail="This flow changed. Reload it before starting."
        )
    if "review_route" not in workflow.nodes:
        raise HTTPException(
            status_code=409,
            detail="Use the revised Feature delivery flow for new runs.",
        )
    _require_runner(payload.runner)
    _verify_node_models(workflow, payload)
    spec = payload.spec
    source = payload.openspec
    if source is not None:
        try:
            change = (
                parse_markdown(source.markdown)
                if source.markdown is not None
                else _read_openspec(payload.project, source.change)
            )
            spec = FeatureSpec.model_validate(delivery_spec(change, source))
        except OpenSpecStale as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except OpenSpecError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    assert spec is not None  # The request requires exactly one source.
    try:
        request = {
            **intake(payload.project, spec, payload.runner, run_in=payload.run_in),
            "review_policy": REVIEW_POLICY,
        }
        if payload.expected_base_sha is not None and payload.expected_base_sha != request["base_sha"]:
            raise HTTPException(
                status_code=409,
                detail="The base commit changed. Refresh the run options and confirm the new base before starting.",
            )
        if payload.node_models:
            request["node_models"] = {
                node: choice.model_dump()
                for node, choice in payload.node_models.items()
            }
        god_mode = payload.god_mode if payload.god_mode is not None else workflow.god_mode
        if god_mode:
            request["god_mode"] = True
            request["god_attempts"] = 0
        if source is not None:
            request["openspec_source"] = source.model_dump(exclude={"markdown"})
            request["openspec_source"]["excluded_requirements"] = run_outcome.excluded_requirements(
                change, source.requirements
            )
            if source.markdown is not None:
                request["openspec_source"]["origin"] = "provided_markdown"
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail="Unknown or disabled feature project"
        ) from exc
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except HarnessError:
        raise HTTPException(
            status_code=503,
            detail="The feature project or its base branch is unavailable",
        ) from None
    with tracer.start_as_current_span(
        "workflow.enqueue",
        attributes={
            "workflow.graph.id": workflow.id,
            "workflow.mode": "feature",
            "workflow.runner": payload.runner,
        },
    ) as span:
        run_id = runtime.start_run(
            workflow, mode="feature", inputs={FEATURE_INPUT: request}
        )
        span.set_attribute("workflow.run.id", run_id)
        span.set_attribute("session.id", run_id)
    return {"id": run_id}


def _sealed_parent_candidate(source: dict) -> str:
    outputs = (source.get("result") or {}).get("outputs") or {}
    candidate = next((
        item["commit_sha"] for key in ("repair", "implement")
        if isinstance(item := outputs.get(key), dict) and isinstance(item.get("commit_sha"), str)
    ), None)
    if candidate and any(
        item["kind"] == "feature-commit" and item["data"].get("commit_sha") == candidate
        for item in runtime.get_store().get_artifacts(source["id"])
    ):
        return candidate
    raise HTTPException(status_code=409, detail="The parent run has no sealed implementation candidate.")


def _bugfix_parent(run_id: UUID) -> tuple[dict, dict]:
    source = require_run(run_id)
    previous = source.get("inputs", {}).get(FEATURE_INPUT)
    if source["mode"] != "feature" or source["status"] != "failed" or not previous or "bugfix" in previous:
        raise HTTPException(status_code=409, detail="Start Bugfix from a failed feature with a saved candidate.")
    return source, previous


def _check_bugfix_image(previous: dict) -> dict[str, str | bool]:
    try:
        project = projects()[previous["project"]]
    except (KeyError, FeatureConfigurationError):
        raise HTTPException(
            status_code=409, detail="The parent project or execution workspace is unavailable."
        ) from None
    try:
        return preflight_bugfix_image(project.check_image)
    except FeatureInfrastructureError as exc:
        raise HTTPException(status_code=409, detail=exc.public_message) from None


@app.post("/api/runs/{run_id}/bugfix/preflight")
def bugfix_preflight(run_id: UUID) -> dict[str, str | bool]:
    _source, previous = _bugfix_parent(run_id)
    return _check_bugfix_image(previous)


@app.post("/api/runs/{run_id}/bugfix/suggest", response_model=BugfixSuggestion)
def bugfix_suggest(run_id: UUID, payload: BugfixSuggestRequest) -> BugfixSuggestion:
    source, _previous = _bugfix_parent(run_id)
    _sealed_parent_candidate(source)
    _require_runner(payload.runner)
    if not _BUGFIX_SUGGEST_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Bugfix suggestions are busy. Try again shortly.")
    try:
        store = runtime.get_store()
        with tracer.start_as_current_span(
            "bugfix.suggest", attributes={"workflow.runner": payload.runner}
        ):
            return suggest_fields(
                payload.runner,
                source,
                store.get_artifacts(source["id"]),
                store.get_events(source["id"]),
            )
    except NoBugfixSuggestion as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except HarnessError:
        raise HTTPException(
            status_code=502,
            detail="The runner could not suggest Bugfix fields. Try again or fill them manually.",
        ) from None
    finally:
        _BUGFIX_SUGGEST_SLOTS.release()


@app.post("/api/runs/{run_id}/bugfix", status_code=202)
def start_bugfix(run_id: UUID, payload: BugfixRequest) -> dict[str, str]:
    source, previous = _bugfix_parent(run_id)
    bugfix_id = str(uuid5(NAMESPACE_URL, f"sdlc/{run_id}/bugfix/{payload.request_id}"))
    if runtime.get_store().get_run(bugfix_id) is not None:
        return {"id": bugfix_id}
    candidate = _sealed_parent_candidate(source)
    _require_runner(payload.runner)
    workflow = graph(BUGFIX_GRAPH)
    _verify_node_models(workflow, FeatureRequest(
        project=previous["project"], spec=payload.spec, runner=payload.runner, node_models=payload.node_models,
    ))
    try:
        request = bugfix_intake(parent_id=str(run_id), previous=previous, candidate=candidate,
                                spec=payload.spec, test_path=payload.test_path, runner=payload.runner,
                                run_in=payload.run_in)
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (KeyError, HarnessError):
        raise HTTPException(status_code=409, detail="The parent project or execution workspace is unavailable.") from None
    _check_bugfix_image(previous)
    if payload.timeout_seconds is not None:
        request["runner_timeout_seconds"] = payload.timeout_seconds
    if payload.node_models:
        request["node_models"] = {node: model.model_dump() for node, model in payload.node_models.items()}
    return {"id": runtime.start_run(workflow, mode="feature", inputs={FEATURE_INPUT: request}, run_id=bugfix_id)}


@app.post("/api/runs/{run_id}/retry-feature", status_code=202)
def retry_feature(run_id: UUID, payload: FeatureRetryRequest) -> dict[str, str]:
    source = require_run(run_id)
    previous = source["inputs"].get(FEATURE_INPUT)
    if (
        source["mode"] != "feature"
        or source["status"] != "failed"
        or not previous
        or "resume" in previous
        or "bugfix" in previous
    ):
        raise HTTPException(
            status_code=409,
            detail="Only a failed feature run with its original input can be retried from the start.",
        )
    workflow = WorkflowGraph.model_validate(source["graph"])
    if "review_route" not in workflow.nodes:
        raise HTTPException(
            status_code=409,
            detail="Edit the requirements and start with the current Feature delivery flow.",
        )
    retry_id = str(uuid5(NAMESPACE_URL, f"sdlc/{run_id}/retry/{payload.request_id}"))
    if runtime.get_store().get_run(retry_id) is not None:
        return {"id": retry_id}
    _require_runner(payload.runner)
    spec = FeatureSpec.model_validate(previous["spec"])
    try:
        request = intake(
            previous["project"], spec, payload.runner, run_in=snapshotted_run_in(previous)
        )
    except (KeyError, HarnessError, FeatureConfigurationError):
        raise HTTPException(
            status_code=409,
            detail="The original workspace or its base branch is unavailable. Edit the requirements to choose a workspace.",
        ) from None
    if any(
        previous.get(key) != request[key] for key in ("base_sha", "project_fingerprint")
    ):
        raise HTTPException(
            status_code=409,
            detail="The base commit or workspace policy changed. Edit the requirements to start from the current baseline.",
        )
    choices = (
        dict(previous.get("node_models", {}))
        if payload.runner == previous.get("runner", "codex")
        else {}
    )
    for node_id, choice in payload.node_models.items():
        node = workflow.nodes.get(node_id)
        if node is None or node.handler not in MODEL_HANDLERS:
            raise HTTPException(
                status_code=422, detail=f"Node {node_id} does not use a feature model."
            )
        if choice is None:
            choices.pop(node_id, None)
        else:
            choices[node_id] = choice.model_dump()
    if choices:
        options = FeatureRequest(
            project=previous["project"],
            spec=spec,
            runner=payload.runner,
            node_models=choices,
        )
        _verify_node_models(workflow, options)
        request["node_models"] = choices
    if "openspec_source" in previous:
        request["openspec_source"] = previous["openspec_source"]
    if payload.timeout_seconds is not None:
        request["runner_timeout_seconds"] = payload.timeout_seconds
    request.update(retry_of=str(run_id), review_policy=REVIEW_POLICY)
    if previous.get("god_mode"):
        request.update(god_mode=True, god_attempts=int(previous.get("god_attempts", 0)))
    return {
        "id": runtime.start_run(
            workflow, mode="feature", inputs={FEATURE_INPUT: request}, run_id=retry_id
        )
    }


def _accepted_bugfix(parent: dict, bugfix_run: UUID) -> str:
    child = require_run(bugfix_run)
    original = parent["inputs"][FEATURE_INPUT]
    fixed = (child.get("inputs") or {}).get(FEATURE_INPUT) or {}
    bugfix = fixed.get("bugfix", {})
    outputs = (child.get("result") or {}).get("outputs") or {}
    package = outputs.get("package", {})
    accepted = outputs.get("accept", {})
    candidate = package.get("commit_sha")
    parent_candidate = _sealed_parent_candidate(parent)
    if (
        child.get("graph_id") != BUGFIX_GRAPH or child.get("status") != "succeeded"
        or bugfix.get("parent_run") != parent["id"] or bugfix.get("candidate") != parent_candidate
        or any(fixed.get(key) != original.get(key) for key in ("project", "base_sha", "project_fingerprint"))
        or not isinstance(candidate, str) or package.get("base_sha") != parent_candidate
        or accepted.get("commit_sha") != candidate or accepted.get("handoff") != "patch"
        or outputs.get("reproduce", {}).get("status") != "reproduced"
        or any(outputs.get(node, {}).get("passed") is not True or outputs[node].get("commit_sha") != candidate
               for node in ("checks", "acceptance", "maintainability"))
    ):
        raise HTTPException(status_code=409, detail="Accept a verified Bugfix for this exact parent candidate first.")
    return candidate


@app.post("/api/runs/{run_id}/proceed", status_code=202)
def proceed_feature(run_id: UUID, payload: FeatureProceedRequest) -> dict[str, str]:
    """Continue a failed run from the stage that stopped it, reusing its outputs."""
    source = require_run(run_id)
    snapshot = source.get("inputs", {}).get(FEATURE_INPUT)
    template = WorkflowGraph.model_validate(source["graph"])
    if template.id == FEATURE_GRAPH:
        # A continuation is a new run and adopts the current built-in budget
        # and routes. Custom flows keep the revision captured by their source.
        try:
            template = graph(FEATURE_GRAPH)
        except HTTPException:
            pass
    bugfix_retry = bool(snapshot and snapshot.get("bugfix") and template.id == BUGFIX_GRAPH)
    if (
        source["mode"] != "feature"
        or source["status"] != "failed"
        or not snapshot
        or "resume" in snapshot
        or ("bugfix" in snapshot and not bugfix_retry)
        or "intake" not in template.nodes
    ):
        raise HTTPException(
            status_code=409,
            detail="Only a failed feature run with its original input can continue from its last step.",
        )
    events = runtime.get_store().get_events(str(run_id))
    failed = next(
        (event for event in reversed(events) if event.get("kind") == "node.failed"),
        None,
    )
    error = source.get("error") or ""
    terminal = (
        error.removeprefix("Workflow reached terminal ").rstrip(".")
        if failed is None and error.startswith("Workflow reached terminal ")
        else None
    )
    outputs = (source.get("result") or {}).get("outputs") or {}
    if bugfix_retry and (
        terminal != "evidence_failed"
        or outputs.get("review_route", {}).get("route") != "evidence_failure"
        or outputs.get("reproduce", {}).get("status") != "reproduced"
        or outputs.get("checks", {}).get("passed") is not True
        or payload.bugfix_run is not None
    ):
        raise HTTPException(status_code=409, detail="Retry review requires a reproduced Bugfix with passing checks and a review evidence error.")
    entry = "checks" if payload.bugfix_run else proceed_entry(
        failed_node=failed.get("node_id") if failed else None,
        terminal=terminal,
        nodes=template.nodes,
        outputs=outputs,
    )
    if bugfix_retry:
        entry = "checks"
    if entry is None:
        raise HTTPException(
            status_code=409,
            detail="This run did not stop at a stage that can be continued. Retry from the start instead.",
        )
    if payload.run_in is not None and payload.bugfix_run is None:
        raise HTTPException(status_code=422, detail="Choose a different workspace only when adopting a Bugfix.")
    if payload.repair_instructions is not None and entry != "repair":
        raise HTTPException(
            status_code=422, detail="Repair instructions require continuing from the repair step."
        )
    proceed_id = str(
        uuid5(NAMESPACE_URL, f"sdlc/{run_id}/proceed/{payload.request_id}")
    )
    if runtime.get_store().get_run(proceed_id) is not None:
        return {"id": proceed_id}
    adopted_candidate = _accepted_bugfix(source, payload.bugfix_run) if payload.bugfix_run else None
    if missing := continuation_missing(entry, outputs):
        raise HTTPException(
            status_code=409,
            detail=(
                "This run is missing the completed "
                f"{', '.join(missing)} evidence needed to continue. "
                "Retry from the start instead."
            ),
        )
    _require_runner(payload.runner)
    spec = FeatureSpec.model_validate(snapshot["spec"])
    try:
        request = intake(
            snapshot["project"], spec, payload.runner, run_in=payload.run_in or snapshotted_run_in(snapshot)
        )
    except (KeyError, HarnessError, FeatureConfigurationError):
        raise HTTPException(
            status_code=409,
            detail="The original workspace or its base branch is unavailable. Edit the requirements to choose a workspace.",
        ) from None
    if any(
        snapshot.get(key) != request[key]
        for key in ("base_sha", "project_fingerprint")
    ):
        raise HTTPException(
            status_code=409,
            detail="The base commit or workspace policy changed. Edit the requirements to start from the current baseline.",
        )
    workflow = proceed_flow(template, entry)
    choices = (
        dict(snapshot.get("node_models", {}))
        if payload.runner == snapshot.get("runner", "codex")
        else {}
    )
    for node_id, choice in payload.node_models.items():
        node = workflow.nodes.get(node_id)
        if node is None or node.handler not in MODEL_HANDLERS:
            raise HTTPException(
                status_code=422, detail=f"Node {node_id} does not use a feature model."
            )
        if choice is None:
            choices.pop(node_id, None)
        else:
            choices[node_id] = choice.model_dump()
    # Stages the continuation skips keep their snapshot choices only when they remain.
    choices = {
        node_id: choice
        for node_id, choice in choices.items()
        if node_id in workflow.nodes
        and workflow.nodes[node_id].handler in MODEL_HANDLERS
    }
    if choices:
        options = FeatureRequest(
            project=snapshot["project"],
            spec=spec,
            runner=payload.runner,
            node_models=choices,
        )
        _verify_node_models(workflow, options)
        request["node_models"] = choices
    if "openspec_source" in snapshot:
        request["openspec_source"] = snapshot["openspec_source"]
    instructions = payload.repair_instructions or snapshot.get("repair_instructions")
    if instructions and "repair" in workflow.nodes:
        request["repair_instructions"] = instructions
    if payload.timeout_seconds is not None:
        request["runner_timeout_seconds"] = payload.timeout_seconds
    candidate = next(
        (
            outputs[key]["commit_sha"]
            for key in ("repair", "implement")
            if isinstance(outputs.get(key), dict)
            and isinstance(outputs[key].get("commit_sha"), str)
        ),
        None,
    )
    request.update(
        review_policy=REVIEW_POLICY,
        proceed={"source_run": str(run_id), "candidate": candidate},
    )
    if snapshot.get("god_mode"):
        request.update(god_mode=True, god_attempts=int(snapshot.get("god_attempts", 0)))
    seed = continuation_seed(outputs)
    if bugfix_retry:
        origin = snapshot["proceed"]["source_run"] if "implement" not in template.nodes else str(run_id)
        original_child = require_run(UUID(origin)) if origin != str(run_id) else source
        if (
            candidate != _sealed_parent_candidate(original_child)
            or outputs["checks"].get("commit_sha") != candidate
            or outputs["review_route"].get("commit_sha") != candidate
        ):
            raise HTTPException(status_code=409, detail="The review error does not match the sealed Bugfix candidate.")
        request["bugfix"] = snapshot["bugfix"]
        request["proceed"]["source_run"] = origin
        seed = {
            "implement": {"commit_sha": candidate},
            "reproduce": outputs["reproduce"],
        }
    if adopted_candidate is not None:
        request["proceed"].update(candidate=adopted_candidate, candidate_source_run=str(payload.bugfix_run))
        # The child proof validates only the narrow bugfix. Re-run the full
        # parent checks and both parent reviews against its new candidate.
        for node in ("checks", "acceptance", "maintainability"):
            seed.pop(node, None)
        seed["repair"] = {"commit_sha": adopted_candidate}
    return {
        "id": runtime.start_run(
            workflow,
            mode="feature",
            inputs={FEATURE_INPUT: request, runtime.SEED_INPUT: seed},
            run_id=proceed_id,
        )
    }


@app.post("/api/runs/{run_id}/resume-integration", status_code=202)
def resume_integration(run_id: UUID, payload: FeatureResumeRequest) -> dict[str, str]:
    source = require_run(run_id)
    if source["mode"] != "feature" or source["status"] != "failed":
        raise HTTPException(
            status_code=409,
            detail="Only a failed feature run can restore its integration checkpoint.",
        )
    snapshot = source["inputs"].get(FEATURE_INPUT)
    if not snapshot:
        raise HTTPException(
            status_code=409, detail="The feature input snapshot is unavailable."
        )
    spec = FeatureSpec.model_validate(snapshot["spec"])
    if checklist(spec.acceptance)["digest"] != payload.checklist_digest:
        raise HTTPException(
            status_code=409,
            detail="Confirm the original acceptance checklist before resuming.",
        )
    _require_runner(snapshot.get("runner", "codex"))
    workflow = resume_flow(graph(FEATURE_GRAPH))
    restored_id = str(
        uuid5(
            NAMESPACE_URL,
            f"sdlc/{run_id}/integration/{payload.candidate}/{payload.checklist_digest}/{workflow.version}",
        )
    )
    if runtime.get_store().get_run(restored_id) is not None:
        return {"id": restored_id}
    try:
        request = prepare_resume(
            snapshot,
            str(run_id),
            payload.candidate,
            runtime.get_store().get_artifacts(str(run_id)),
        )
    except (
        KeyError,
        FeatureCandidateError,
        FeatureConfigurationError,
        FeatureInfrastructureError,
        HarnessError,
    ) as exc:
        detail = (
            str(exc)
            if isinstance(exc, FeatureCandidateError)
            else "The source project or its checkpoint resources are unavailable."
        )
        raise HTTPException(status_code=409, detail=detail) from None
    return {
        "id": runtime.start_run(
            workflow,
            mode="feature",
            inputs={FEATURE_INPUT: request},
            run_id=restored_id,
        )
    }


@app.get("/api/runs/{run_id}/openspec")
def openspec_change(run_id: UUID) -> Response:
    require_run(run_id)
    artifacts = {
        item["kind"]: item["data"]
        for item in runtime.get_store().get_artifacts(str(run_id))
        if item["kind"] in {"feature-spec", "feature-plan"}
        and "openspec" in item["data"]
    }
    if artifacts.keys() != {"feature-spec", "feature-plan"}:
        raise HTTPException(status_code=404, detail="The OpenSpec change is not ready")
    spec = artifacts["feature-spec"]
    slug, content = change_archive(
        str(run_id),
        spec["title"],
        spec["openspec"],
        artifacts["feature-plan"]["openspec"],
    )
    return Response(
        content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'},
    )


@app.get("/api/runs/{run_id}/feature-patch")
def feature_patch(run_id: UUID) -> Response:
    require_run(run_id)
    candidates = [
        item
        for item in runtime.get_store().get_artifacts(str(run_id))
        if item["kind"] == "feature-candidate"
    ]
    if not candidates:
        raise HTTPException(status_code=404, detail="No verified feature patch")
    digest = candidates[-1]["data"]["patch_sha256"]
    file = (
        Path(os.getenv("SDLC_WORK_ROOT", ".sdlc"))
        / "features"
        / str(run_id)
        / f"{digest}.patch"
    )
    try:
        patch = file.read_bytes()
    except OSError:
        raise HTTPException(
            status_code=404, detail="The verified feature patch is unavailable"
        ) from None
    if hashlib.sha256(patch).hexdigest() != digest:
        raise HTTPException(
            status_code=409, detail="The feature patch failed its integrity check"
        )
    return Response(
        patch,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="feature-{run_id}.patch"',
        },
    )


def _out_of_scope(feature: dict) -> list[dict]:
    source = feature.get("openspec_source") or {}
    if "excluded_requirements" in source:
        return source["excluded_requirements"]
    # Older workspace imports did not save the excluded items. Only recover them
    # from the workspace if it still matches the source recorded by this run.
    if source.get("change") and source.get("origin") != "provided_markdown":
        try:
            change = _read_openspec(feature["project"], source["change"])
        except HTTPException:
            return []
        if change.digest == source.get("digest"):
            return run_outcome.excluded_requirements(change, source["requirements"])
    return []


@app.get("/api/runs/{run_id}/outcome")
def feature_run_outcome(
    run_id: UUID,
    file: Annotated[int | None, Query(ge=0, lt=run_outcome.FILE_LIMIT)] = None,
):
    run = require_run(run_id)
    feature = (run.get("inputs") or {}).get(FEATURE_INPUT)
    if run["mode"] != "feature" or not feature or run["status"] not in TERMINAL_STATUSES:
        raise HTTPException(status_code=404, detail="No completed feature outcome is available")
    outputs = (run.get("result") or {}).get("outputs") or {}
    base, candidate = run_outcome.revisions(feature, outputs)
    repo = Path(os.getenv("SDLC_WORK_ROOT", ".sdlc")) / "features" / str(run_id) / "repository.git"
    files = None
    if base and candidate and repo.is_dir():
        try:
            files = run_outcome.changed_files(repo, base, candidate)
        except HarnessError:
            pass
    if file is not None:
        if base is None or candidate is None or files is None or file >= len(files):
            raise HTTPException(status_code=404, detail="This file diff is unavailable")
        _, path, previous = files[file]
        try:
            return run_outcome.file_diff(repo, base, candidate, path, previous)
        except HarnessError:
            raise HTTPException(status_code=404, detail="This file diff is unavailable") from None

    artifacts = runtime.get_store().get_artifacts(str(run_id))
    accepted = next(
        (item["data"] for item in reversed(artifacts)
         if item["kind"] == "feature-outcome" and item["data"].get("commit_sha") == candidate),
        {},
    )
    progress = next(
        (item["data"] for item in reversed(artifacts)
         if item["kind"] == "feature-spec-progress"),
        None,
    )
    if progress is None and "openspec_source" in feature:
        try:
            project = projects().get(feature.get("project"))
            if project is not None:
                progress = recorded_progress(project.checkout, feature, str(run_id))
        except (FeatureConfigurationError, OSError, ValueError):
            progress = None
    if progress is None:
        progress = {
            "status": "not_recorded",
            "requirements": [],
            "checked_tasks": [],
            "reason": "No spec progress was recorded for this run.",
        }
    return {
        **run_outcome.requirement_outcome(feature, outputs, candidate, artifacts),
        "out_of_scope": _out_of_scope(feature),
        "base": base,
        "candidate": candidate,
        "handoff": accepted.get("handoff"),
        "spec_progress": progress,
        "pull_request": accepted.get("url") if accepted.get("handoff") == "pr" else None,
        "files": None if files is None else [
            {"status": status, "path": run_outcome.display_path(path),
             "previous": run_outcome.display_path(previous) if previous is not None else None}
            for status, path, previous in files[:run_outcome.FILE_LIMIT]
        ],
        "file_count": len(files) if files is not None else None,
    }


@app.post("/api/runs/{run_id}/stop", status_code=202)
def stop_run(run_id: UUID) -> dict[str, str]:
    try:
        return {"status": runtime.stop_run(str(run_id))}
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown run") from None
    except runtime.RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.post("/api/runs/{run_id}/discard-changes")
def discard_run_changes(run_id: UUID) -> dict[str, str]:
    try:
        runtime.discard_changes(str(run_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown run") from None
    except runtime.RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            status_code=503,
            detail="Could not remove the run's local changes. Try again.",
        ) from None
    return {"status": "discarded"}


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: UUID) -> dict[str, list[str]]:
    try:
        runtime.get_store().delete_run(str(run_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown run") from None
    except runtime.RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"deleted": [str(run_id)]}


@app.get("/api/runs/{run_id}")
def run_detail(run_id: UUID):
    return require_run(run_id)


@app.get("/api/runs/{run_id}/events")
def events(run_id: UUID, after: Annotated[int, Query(ge=0)] = 0):
    require_run(run_id)
    return [
        event
        for event in runtime.get_store().get_events(str(run_id))
        if event["id"] > after
    ]


@app.get("/api/runs/{run_id}/runner-output")
def runner_output(run_id: UUID, request: Request) -> StreamingResponse:
    run = require_run(run_id)
    terminal = run["status"] in {"succeeded", "failed", "rejected", "stopped"}
    epoch, _, sequence = request.headers.get("last-event-id", "").partition(":")
    after = (
        int(sequence) if epoch == _RUNNER_STREAM_EPOCH and len(sequence) <= 20
        and sequence.isascii() and sequence.isdecimal() else 0
    )

    async def stream():
        cursor = after
        next_ping = time.monotonic() + 10
        yield ": connected\n\n"
        while not await request.is_disconnected():
            batch, finished = read_runner_events(str(run_id), cursor)
            for event in batch:
                cursor = event["id"]
                yield f"id: {_RUNNER_STREAM_EPOCH}:{cursor}\ndata: {json.dumps(event)}\n\n"
            if terminal or finished:
                yield "event: end\ndata: {}\n\n"
                return
            if time.monotonic() >= next_ping:
                yield ": heartbeat\n\n"
                next_ping = time.monotonic() + 10
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
    })


@app.get("/api/runs/{run_id}/artifacts")
def artifacts(run_id: UUID):
    require_run(run_id)
    return runtime.get_store().get_artifacts(str(run_id))


@app.get("/api/runs/{run_id}/approvals")
def approvals(run_id: UUID):
    require_run(run_id)
    return runtime.get_store().list_approvals(str(run_id))


@app.post("/api/runs/{run_id}/approvals/{approval_id}", status_code=202)
def decide(run_id: UUID, approval_id: str, payload: ApprovalRequest) -> dict[str, str]:
    if payload.handoff is not None:
        _validate_handoff(str(run_id), approval_id, payload.handoff)
    try:
        runtime.approve_run(str(run_id), approval_id, **payload.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown approval") from exc
    except runtime.ApprovalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "recorded"}


def _validate_handoff(run_id: str, approval_id: str, handoff: str) -> None:
    """Reject a handoff the feature outcome review cannot honor before recording it."""
    store = runtime.get_store()
    approval = next(
        (
            row
            for row in store.list_approvals(run_id)
            if row["id"] == approval_id
        ),
        None,
    )
    if approval is None:
        raise HTTPException(status_code=404, detail="Unknown approval")
    if approval["node_id"] != "outcome_review":
        raise HTTPException(
            status_code=409,
            detail="A handoff selection applies only to the feature outcome review",
        )
    run = store.get_run(run_id) or {}
    feature_input = (run.get("inputs") or {}).get(FEATURE_INPUT) or {}
    if "bugfix" in feature_input and handoff != "patch":
        raise HTTPException(status_code=409, detail="Bugfix handoff only downloads the verified patch.")
    try:
        project = projects().get(feature_input.get("project"))
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if project is None:
        raise HTTPException(
            status_code=409,
            detail="The source workspace for this run is no longer registered",
        )
    try:
        current_base = _project_base(project)
    except FeatureConfigurationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if (
        current_base != feature_input.get("base_sha")
        or project.fingerprint() != feature_input.get("project_fingerprint")
    ):
        raise HTTPException(
            status_code=409,
            detail="The base commit or workspace policy changed. Edit the requirements to start from the current baseline.",
        )
    if handoff == "pr" and not project.github_repo:
        raise HTTPException(
            status_code=409,
            detail="This project has no configured GitHub repository for a draft pull request",
        )
    if (
        handoff == "commit"
        and project.base_branch.startswith("jj:")
        and project.base_branch != "jj:@-"
    ):
        raise HTTPException(
            status_code=409,
            detail="Apply and commit supports jj:@- or a Git branch as the project base branch",
        )


@app.get("/api/runs/{run_id}/feedback")
def feedback(run_id: UUID):
    require_run(run_id)
    return runtime.get_store().list_feedback(str(run_id))


@app.post("/api/runs/{run_id}/feedback", status_code=201)
def add_feedback(run_id: UUID, payload: FeedbackRequest):
    try:
        return runtime.get_store().add_feedback(str(run_id), **payload.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown run") from exc
