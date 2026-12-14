"""Headless feature runners. The selected runner is part of the run snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
from contextlib import suppress
from math import isfinite
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .harness import (
    CodexHarness,
    CodingRequest,
    CodingResult,
    HarnessError,
    RunnerTimeout,
    WorktreeHarness,
)
from .run_stop import wait
from .runner_models import ModelChoice

RunnerName = Literal["pi", "opencode", "codex"]
NativeRunner = Literal["pi", "opencode"]
Access = Literal["none", "read", "write"]
RUNNER_NAMES: tuple[RunnerName, ...] = ("pi", "opencode", "codex")
DEFAULT_RUNNER: RunnerName = "pi"
_LABELS = {"pi": "Pi", "opencode": "OpenCode", "codex": "Codex"}
_BASE_ENV = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_GENERATIVE_AI_API_KEY",
    "OPENROUTER_API_KEY",
    "CODEX_API_KEY",
    "OPENCODE_API_KEY",
    "PI_CODING_AGENT_DIR",
)


def executable(name: RunnerName) -> str:
    return os.getenv(f"SDLC_{name.upper()}_EXECUTABLE", name)


def available(name: RunnerName) -> bool:
    return (name != "codex" or os.getenv("SDLC_ENABLE_CODEX") == "1") and shutil.which(
        executable(name)
    ) is not None


def catalog() -> list[dict]:
    return [
        {"id": name, "name": _LABELS[name], "available": available(name)}
        for name in RUNNER_NAMES
    ]


def runner_for(
    name: RunnerName,
    repo: Path,
    workspaces: Path,
    *,
    choice: ModelChoice | None = None,
    timeout_seconds: int | None = None,
) -> CodexHarness | NativeHarness:
    try:
        timeout = float(
            timeout_seconds
            if timeout_seconds is not None
            else os.getenv(f"SDLC_{name.upper()}_TIMEOUT_SECONDS", "600")
        )
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        raise HarnessError(f"Invalid {_LABELS[name]} timeout configuration") from None
    if name == "codex":
        return CodexHarness(
            repo,
            workspaces,
            enabled=os.getenv("SDLC_ENABLE_CODEX") == "1",
            executable=executable(name),
            timeout_seconds=timeout,
            model=choice.model if choice else os.getenv("SDLC_CODEX_MODEL"),
            effort=choice.effort if choice else None,
        )
    return NativeHarness(name, repo, workspaces, timeout, choice=choice)


class NativeHarness:
    def __init__(
        self,
        name: NativeRunner,
        repo: Path,
        workspaces: Path,
        timeout: float,
        *,
        choice: ModelChoice | None = None,
    ):
        self.name = name
        self.worktrees = WorktreeHarness(repo, workspaces)
        self.timeout = timeout
        self.choice = choice

    def run(self, request: CodingRequest) -> CodingResult:
        return self.worktrees._create(
            request,
            lambda checkout: self._execute(
                checkout,
                "Apply the software change with the available file tools. Leave edits in "
                "the checkout. The orchestrator runs checks and records the commit.\n\n"
                + request.prompt,
                "write",
            ),
            kind=self.name,
        )

    def inspect[Result: BaseModel](
        self, request: CodingRequest, schema: type[Result]
    ) -> Result:
        base = self.worktrees._resolve(request.base_ref or "HEAD")
        key = hashlib.sha256(request.operation_id.encode()).hexdigest()
        with self.worktrees._checkout(base, key) as checkout:
            return self._structured(checkout, request.prompt, schema, "read")

    def draft[Result: BaseModel](self, prompt: str, schema: type[Result]) -> Result:
        with tempfile.TemporaryDirectory(prefix="sdlc-spec-") as temp:
            return self._structured(Path(temp), prompt, schema, "none")

    def _structured[Result: BaseModel](
        self, cwd: Path, prompt: str, schema: type[Result], access: Access
    ) -> Result:
        structure = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        reply = self._execute(
            cwd,
            f"{prompt}\n\nReturn one JSON object matching this schema, with no prose "
            f"outside the object:\n{structure}",
            access,
        ).strip()
        if reply.startswith("```") and reply.endswith("```"):
            reply = reply.partition("\n")[2].removesuffix("```").strip()
        try:
            if len(reply.encode()) > 65_536:
                raise ValueError
            return schema.model_validate_json(reply)
        except ValueError:
            raise HarnessError(
                f"{_LABELS[self.name]} returned an invalid structured result"
            ) from None

    def _execute(self, cwd: Path, prompt: str, access: Access) -> str:
        env = {key: os.environ[key] for key in _BASE_ENV if key in os.environ}
        choice = self.choice
        model = choice.model if choice else os.getenv(f"SDLC_{self.name.upper()}_MODEL")
        with tempfile.TemporaryDirectory(prefix="sdlc-runner-") as temp:
            config = Path(temp)
            if self.name == "pi":
                command = self._pi(access)
            else:
                if access != "none":
                    self._check_worktree_links(cwd)
                command = self._opencode(access, config, env)
            if choice and choice.effort:
                if self.name == "pi":
                    command.extend(("--thinking", choice.effort))
                else:
                    model = f"{choice.model}#{choice.effort}"
            if model:
                command.extend(("--model", model))
            command.extend(("--", prompt))
            output = config / "events.jsonl"
            error = f"{_LABELS[self.name]} did not complete the request"
            try:
                with (
                    output.open("wb") as stream,
                    subprocess.Popen(
                        command,
                        cwd=cwd,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=stream,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    ) as job,
                ):
                    try:
                        exit_code = wait(job, self.timeout)
                    except BaseException:
                        with suppress(ProcessLookupError):
                            os.killpg(job.pid, signal.SIGKILL)
                        job.wait()
                        raise
                if exit_code or output.stat().st_size > 8 * 1024 * 1024:
                    raise HarnessError(error)
                return self._reply(output, error)
            except subprocess.TimeoutExpired:
                raise RunnerTimeout(
                    f"{_LABELS[self.name]} exceeded its time budget"
                ) from None
            except (OSError, ValueError):
                raise HarnessError(error) from None

    @staticmethod
    def _pi(access: Access) -> list[str]:
        command = [
            executable("pi"),
            "--print",
            "--mode",
            "json",
            "--no-session",
            "--no-extensions",
            "--no-skills",
            "--no-prompt-templates",
            "--no-context-files",
            "--offline",
            "--no-mcp",
            "--no-approve",
        ]
        if access == "none":
            return [*command, "--no-tools"]
        guard = Path(__file__).with_name("pi_worktree_guard.ts").resolve()
        if not guard.is_file():
            raise HarnessError("The Pi worktree guard is missing")
        return [
            *command,
            "-e",
            str(guard),
            "--tools",
            "read,edit,write" if access == "write" else "read",
        ]

    @staticmethod
    def _check_worktree_links(root: Path) -> None:
        for directory, folders, files in os.walk(root, followlinks=False):
            for name in (*folders, *files):
                path = Path(directory) / name
                if path.is_symlink():
                    try:
                        resolved = path.resolve()
                    except (OSError, RuntimeError):
                        raise HarnessError(
                            "OpenCode checkout contains an unreadable link"
                        ) from None
                    if not resolved.is_relative_to(root) or ".git" in {
                        item.lower() for item in resolved.relative_to(root).parts
                    }:
                        raise HarnessError(
                            "OpenCode checkout contains a link outside project files"
                        )

    @staticmethod
    def _opencode(access: Access, config: Path, env: dict[str, str]) -> list[str]:
        allowed = {
            "none": (),
            "read": ("read", "glob", "grep"),
            "write": ("read", "glob", "grep", "edit"),
        }[access]
        permissions = [
            {"action": "*", "resource": "*", "effect": "deny"},
            *({"action": tool, "resource": "*", "effect": "allow"} for tool in allowed),
            {"action": "external_directory", "resource": "*", "effect": "deny"},
            *(
                {"action": tool, "resource": resource, "effect": "deny"}
                for tool in allowed
                for resource in (".git", ".git/**", "**/.git", "**/.git/**")
            ),
        ]
        settings: dict = {}
        if source := os.getenv("SDLC_OPENCODE_CONFIG"):
            try:
                raw = json.loads(Path(source).read_text())
                settings = {
                    key: value
                    for key, value in raw.items()
                    if key in {"model", "providers", "small_model"}
                }
            except (OSError, ValueError, AttributeError):
                raise HarnessError(
                    "The OpenCode provider config is unreadable or invalid"
                ) from None
        settings.update(
            permissions=permissions,
            agents={
                "sdlc-runner": {
                    "description": "SDLC feature runner",
                    "mode": "primary",
                    "permissions": permissions,
                    "steps": 35,
                },
                "title": {"disabled": True},
                "summary": {"disabled": True},
            },
            lsp=False,
            snapshot=False,
        )
        env.update(
            OPENCODE_CONFIG_DIR=str(config),
            OPENCODE_DISABLE_PROJECT_CONFIG="true",
            OPENCODE_CONFIG_CONTENT=json.dumps(settings),
        )
        return [
            executable("opencode"),
            "run",
            "--standalone",
            "--archived",
            "--format",
            "json",
            "--agent",
            "sdlc-runner",
        ]

    def _reply(self, output: Path, error: str) -> str:
        messages: list[str] = []
        completed = False
        for line in output.read_text().splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict):
                raise HarnessError(error)
            kind = event.get("type")
            if kind in {"error", "extension_error"}:
                raise HarnessError(error)
            if self.name == "pi":
                message = event.get("message", {})
                if kind == "message_end" and message.get("role") == "assistant":
                    completed = message.get("stopReason") == "stop"
                    messages = [
                        part["text"]
                        for part in message.get("content", [])
                        if part.get("type") == "text"
                    ]
            else:
                if kind == "step_start":
                    messages = []
                if kind == "text":
                    messages.append(event.get("part", {}).get("text", ""))
                if kind == "step_finish":
                    completed = event.get("part", {}).get("reason") == "stop"
        if not completed:
            raise HarnessError(error)
        return "\n".join(messages)
