"""Bounded MagenticBrain planning through an operator-configured oMLX endpoint."""

import json
import os
from dataclasses import dataclass
from time import monotonic
from typing import Literal
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError

from .telemetry import tracer

PlannerName = Literal["deterministic", "magenticbrain"]
PLANNER_INPUT = "_sdlc_planner"
MAX_ROUNDS = 6
PLAN_TIMEOUT_SECONDS = 90
MAX_RESPONSE_BYTES = 256 * 1024


class PlannerConfigurationError(RuntimeError):
    """oMLX is disabled or its server settings are invalid."""


class PlannerUnavailable(RuntimeError):
    """The configured oMLX endpoint did not respond within the planning budget."""


class PlannerProtocolError(RuntimeError):
    """The model did not submit a valid plan within the planning budget."""


@dataclass(frozen=True)
class OmlxSettings:
    base_url: str
    model: str

    @classmethod
    def from_env(cls) -> "OmlxSettings | None":
        raw_url = os.getenv("SDLC_OMLX_BASE_URL", "").strip()
        if not raw_url:
            return None
        try:
            url = HttpUrl(raw_url)
        except ValidationError:
            raise PlannerConfigurationError(
                "SDLC_OMLX_BASE_URL must be an HTTP(S) URL"
            ) from None
        model = os.getenv("SDLC_OMLX_MODEL", "MagenticBrain-4bit").strip()
        if url.username or url.password or url.query or url.fragment:
            raise PlannerConfigurationError(
                "Use an oMLX base URL without credentials, a query, or a fragment"
            )
        if not model or len(model) > 200:
            raise PlannerConfigurationError(
                "SDLC_OMLX_MODEL must be a model ID of 1–200 characters"
            )
        return cls(str(url).rstrip("/"), model)


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ApplicationAssignment(ToolArguments):
    module: str
    paths: list[str] = Field(min_length=1, max_length=2)
    round_up: bool


class ConfigurationAssignment(ToolArguments):
    path: str
    max_items: int = Field(ge=1, le=10_000)
    audit_payload: Literal["metadata-only", "full"]


class Submit(ToolArguments):
    pass


class FunctionCall(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    arguments: str = Field(max_length=4096)


class ToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    type: Literal["function"]
    function: FunctionCall


class ModelMessage(BaseModel):
    content: str | None = Field(default=None, max_length=4096)
    tool_calls: list[ToolCall] | None = Field(default=None, max_length=12)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _completion(settings: OmlxSettings, payload: dict, timeout: float) -> ModelMessage:
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("SDLC_OMLX_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    request = Request(
        f"{settings.base_url}/chat/completions",
        data=json.dumps(payload).encode(),
        headers=headers,
    )
    # Use only the configured endpoint. Ambient proxies and redirects must not receive its key.
    opener = build_opener(ProxyHandler({}), NoRedirects())
    with tracer.start_as_current_span(
        "planner.omlx",
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": settings.model,
        },
    ):
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, URLError):
            raise PlannerUnavailable(
                "The configured oMLX chat endpoint is unavailable"
            ) from None
        if len(body) > MAX_RESPONSE_BYTES:
            raise PlannerProtocolError(
                "The oMLX reply exceeded the response size limit"
            )
        try:
            return ModelMessage.model_validate(
                json.loads(body)["choices"][0]["message"]
            )
        except (KeyError, TypeError, ValueError, IndexError):
            raise PlannerProtocolError(
                "Expected an OpenAI-compatible tool-call response from oMLX"
            ) from None


def plan_with_magenticbrain(
    settings: OmlxSettings,
    *,
    module: str,
    paths: list[str],
    policy_path: str,
    ceiling: int,
) -> dict:
    functions = (
        (
            "delegate_application",
            f"Assign the application worktree. Module must be {module}; paths must include every file in {paths}.",
            ApplicationAssignment,
        ),
        (
            "delegate_configuration",
            f"Assign the configuration worktree for {policy_path}.",
            ConfigurationAssignment,
        ),
        ("submit", "Finish once both worktree assignments have been accepted.", Submit),
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": schema.model_json_schema(),
            },
        }
        for name, description, schema in functions
    ]
    messages = [
        {
            "role": "system",
            "content": (
                "You plan the SDLC Graph Lab batch estimator. The tools record worktree assignments "
                "for the workflow to execute later. Submit only once both assignments are accepted."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Assign one application worktree with approved formula module {module} and every "
                f"path in {paths}. Count partial batches as one additional batch. "
                f"Assign a separate configuration worktree with {policy_path}, a ceiling of "
                f"{ceiling} items, and metadata-only audit logging. After both are accepted, call submit with {{}}."
            ),
        },
    ]
    application = configuration = None
    rejected = 0
    deadline = monotonic() + PLAN_TIMEOUT_SECONDS
    for round_number in range(1, MAX_ROUNDS + 1):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise PlannerUnavailable("The oMLX planner reached its deadline")
        message = _completion(
            settings,
            {
                "model": settings.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "temperature": 0.55,
                "top_p": 0.8,
                "top_k": 20,
                "presence_penalty": 1,
                "max_tokens": 320,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            timeout=remaining,
        )
        if not message.tool_calls:
            messages.extend(
                [
                    {"role": "assistant", "content": message.content or ""},
                    {"role": "user", "content": "Continue by calling a declared tool."},
                ]
            )
            continue
        messages.append(
            {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [call.model_dump() for call in message.tool_calls],
            }
        )
        for call in message.tool_calls:
            feedback = {"status": "recorded"}
            name = call.function.name
            try:
                arguments = call.function.arguments
                if name == "delegate_application":
                    candidate = ApplicationAssignment.model_validate_json(arguments)
                    if candidate.module != module or sorted(candidate.paths) != sorted(
                        paths
                    ):
                        raise ValueError(
                            f"The module must be {module} and paths must include exactly {paths}"
                        )
                    application = candidate
                elif name == "delegate_configuration":
                    candidate = ConfigurationAssignment.model_validate_json(arguments)
                    if candidate.path != policy_path or candidate.max_items != ceiling:
                        raise ValueError(
                            f"The policy path must be {policy_path} and max_items must be {ceiling}"
                        )
                    configuration = candidate
                elif name == "submit":
                    Submit.model_validate_json(arguments)
                    if application is None or configuration is None:
                        raise ValueError(
                            "Both worktree assignments must be accepted before submit"
                        )
                    return {
                        "assignments": {
                            "application": application.model_dump(),
                            "configuration": configuration.model_dump(),
                        },
                        "model": settings.model,
                        "rounds": round_number,
                        "rejected_calls": rejected,
                    }
                else:
                    raise ValueError("Use a declared tool")
            except ValidationError:
                feedback = {
                    "status": "rejected",
                    "reason": "Provide arguments matching the tool schema",
                }
            except ValueError as error:
                feedback = {"status": "rejected", "reason": str(error)}
            rejected += feedback["status"] == "rejected"
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(feedback),
                }
            )
    raise PlannerProtocolError(
        "MagenticBrain did not submit both assignments within six requests"
    )
