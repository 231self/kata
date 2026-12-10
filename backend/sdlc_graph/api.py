"""HTTP surface for workflow discovery, execution, evidence and release approvals."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from sqlalchemy.exc import SQLAlchemyError

from . import runtime
from .planner import PLANNER_INPUT, OmlxSettings, PlannerConfigurationError, PlannerName
from .telemetry import configure_tracing, tracer

DEFAULT_DATABASE = "postgresql://graphlab@127.0.0.1:5432/graphlab"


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
        try:
            encoded = json.dumps(inputs, allow_nan=False)
        except ValueError as exc:
            raise ValueError("inputs must contain finite JSON values") from exc
        if len(encoded) > 16_384:
            raise ValueError("inputs must fit in 16 KiB")
        return inputs


class ApprovalRequest(Payload):
    approved: bool = Field(strict=True)
    actor: str = Field(min_length=1, max_length=100)
    reason: str = Field(default="", max_length=1000)


class FeedbackRequest(Payload):
    metric: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_.-]*$")
    value: float = Field(allow_inf_nan=False)
    detail: str = Field(default="", max_length=2000)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    tracing = configure_tracing()
    try:
        await asyncio.to_thread(
            runtime.configure,
            database_url=os.getenv("SDLC_DATABASE_URL", DEFAULT_DATABASE),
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


app = FastAPI(title="SDLC Graph Lab", version="0.1.0", lifespan=lifespan)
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


@app.post("/api/runs", status_code=202)
def start(payload: RunRequest) -> dict[str, str]:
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
    try:
        runtime.approve_run(str(run_id), approval_id, **payload.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown approval") from exc
    except runtime.ApprovalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "recorded"}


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
