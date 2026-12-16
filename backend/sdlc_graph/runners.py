"""Headless feature runners. The selected runner is part of the run snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import uuid
from contextlib import nullcontext, suppress
from math import isfinite
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from .harness import (
    CodexHarness,
    CodingRequest,
    CodingResult,
    ExistingWorkspace,
    HarnessError,
    RunnerAuthenticationError,
    RunnerProcessError,
    RunnerTimeout,
    WorktreeHarness,
)
from .run_stop import wait
from .runner_models import ModelChoice
from .runner_stream import RunnerStream, consume_stdout, stream_enabled

RunnerName = Literal["pi", "opencode", "codex", "claude"]
NativeRunner = Literal["pi", "opencode", "claude"]
Access = Literal["none", "read", "write"]
RUNNER_NAMES: tuple[RunnerName, ...] = ("pi", "opencode", "codex", "claude")
DEFAULT_RUNNER: RunnerName = "pi"
_LABELS = {"pi": "Pi", "opencode": "OpenCode", "codex": "Codex", "claude": "Claude Code"}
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
_CLAUDE_ENV = (
    # Claude's local credential lookup uses USER in addition to HOME.
    "PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "XDG_CACHE_HOME", "XDG_STATE_HOME", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR",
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
    existing: ExistingWorkspace | None = None,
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
        if existing is not None:
            raise HarnessError("Use Pi, OpenCode, or Claude Code for an existing workspace")
        return CodexHarness(
            repo,
            workspaces,
            enabled=os.getenv("SDLC_ENABLE_CODEX") == "1",
            executable=executable(name),
            timeout_seconds=timeout,
            model=choice.model if choice else os.getenv("SDLC_CODEX_MODEL"),
            effort=choice.effort if choice else None,
        )
    return NativeHarness(name, repo, workspaces, timeout, choice=choice, existing=existing)


def _stderr_diagnostic(path: Path) -> str | None:
    try:
        text = path.read_bytes()[-8192:].decode("utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    text = re.sub(r"(?i)Bearer\s+[^\s,;]+", "Bearer [REDACTED]", text)
    text = re.sub(
        r"(?i)(api[-_ ]?key|access[-_ ]?token|secret|password)(\s*[:=]\s*)[^\s,;]+",
        r"\1\2[REDACTED]",
        text,
    )
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{16,}\b", "[REDACTED KEY]", text)
    return text


class NativeHarness:
    def __init__(
        self,
        name: NativeRunner,
        repo: Path,
        workspaces: Path,
        timeout: float,
        *,
        choice: ModelChoice | None = None,
        existing: ExistingWorkspace | None = None,
    ):
        self.name = name
        self.worktrees = WorktreeHarness(repo, workspaces, existing=existing)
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
                operation_id=request.operation_id,
            ),
            kind=self.name,
        )

    def inspect[Result: BaseModel](
        self, request: CodingRequest, schema: type[Result]
    ) -> Result:
        base = self.worktrees._resolve(request.base_ref or "HEAD")
        key = hashlib.sha256(request.operation_id.encode()).hexdigest()
        with self.worktrees._checkout(base, key) as (checkout, _):
            return self._structured(
                checkout, request.prompt, schema, "read", operation_id=request.operation_id
            )

    def draft[Result: BaseModel](self, prompt: str, schema: type[Result]) -> Result:
        with tempfile.TemporaryDirectory(prefix="sdlc-spec-") as temp:
            return self._structured(
                Path(temp), prompt, schema, "none", operation_id=f"draft/{uuid.uuid4()}"
            )

    def _structured[Result: BaseModel](
        self, cwd: Path, prompt: str, schema: type[Result], access: Access,
        *, operation_id: str,
    ) -> Result:
        structure = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        # Structured output is model-generated; retry a malformed reply once.
        feedback = ""
        for attempt in (1, 2):
            operation = operation_id if attempt == 1 else f"{operation_id}/attempt-{attempt}"
            attempt_prompt = prompt + feedback
            if self.name == "claude":
                reply = self._execute(cwd, attempt_prompt, access, operation_id=operation, schema=structure)
            else:
                reply = self._execute(
                    cwd,
                    f"{attempt_prompt}\n\nReturn one JSON object matching this schema, with no prose "
                    f"outside the object:\n{structure}",
                    access,
                    operation_id=operation,
                ).strip()
            if reply.startswith("```") and reply.endswith("```"):
                reply = reply.partition("\n")[2].removesuffix("```").strip()
            try:
                if len(reply.encode()) > 65_536:
                    raise ValueError
                return schema.model_validate_json(reply)
            except ValueError as exc:
                # Field names from the schema are safe to surface; model values aren't.
                fields = sorted({
                    loc[0] for error in exc.errors(include_input=False, include_context=False, include_url=False)
                    if (loc := error["loc"]) and loc[0] in schema.model_fields
                }) if isinstance(exc, ValidationError) else []
                constraint = f" (check {', '.join(fields)})" if fields else ""
                if attempt == 2:
                    raise RunnerProcessError(
                        f"{_LABELS[self.name]} returned an invalid {schema.__name__} response after two attempts{constraint}."
                    ) from None
                feedback = (
                    f"\n\nThe previous response did not match the required schema{constraint}. "
                    "Check the item counts and length limits before answering again."
                )
        raise AssertionError("structured runner exhausted its attempts without a result")

    def _execute(
        self, cwd: Path, prompt: str, access: Access, *, operation_id: str | None = None,
        schema: str | None = None,
    ) -> str:
        keys = _CLAUDE_ENV if self.name == "claude" else _BASE_ENV
        env = {key: os.environ[key] for key in keys if key in os.environ}
        choice = self.choice
        model = choice.model if choice else os.getenv(f"SDLC_{self.name.upper()}_MODEL")
        run_root = self.worktrees.workspace_dir.parent
        session_root = (
            run_root / "runner-sessions"
            if operation_id
            else Path.cwd() / ".sdlc" / "runner-sessions"
        )
        if self.name != "claude":
            session_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        operation_key = operation_id or str(uuid.uuid4())
        if self.name == "opencode":
            opencode_data = session_root / "opencode-data"
            opencode_data.mkdir(parents=True, exist_ok=True, mode=0o700)
            env["XDG_DATA_HOME"] = str(opencode_data)
        # Providers and structured output fail transiently. Retry once in a fresh
        # session; a time-budget exhaustion is never retried.
        for attempt in (1, 2):
            live = RunnerStream(self.name, collect_reply=access != "write") if stream_enabled() else None
            session_key = hashlib.sha256(
                f"{operation_key}/attempt-{attempt}".encode()
            ).hexdigest()
            if self.name == "pi":
                runner_session = session_root / "pi" / f"{session_key}.jsonl"
                runner_session.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            else:
                runner_session = f"ses_{session_key[:24]}"
            try:
                with tempfile.TemporaryDirectory(prefix="sdlc-runner-") as temp:
                    config = Path(temp)
                    if self.name == "pi":
                        command = self._pi(access, runner_session, session_root / "pi", streaming=live is not None)
                    else:
                        if access != "none":
                            self._check_worktree_links(cwd)
                        command = (
                            self._claude(access, schema, streaming=live is not None) if self.name == "claude"
                            else self._opencode(access, config, env, runner_session, streaming=live is not None)
                        )
                    if choice and choice.effort:
                        if self.name == "pi":
                            command.extend(("--thinking", choice.effort))
                        elif self.name == "claude":
                            command.extend(("--effort", choice.effort))
                        else:
                            model = f"{choice.model}#{choice.effort}"
                    if model:
                        command.extend(("--model", model))
                    command.extend(("--", prompt))
                    output = config / "response.txt"
                    stderr_path = config / "stderr.log"
                    error = f"{_LABELS[self.name]} did not complete the request"
                    try:
                        stdout = (
                            nullcontext(subprocess.PIPE) if live is not None else
                            output.open("wb") if access != "write" or self.name == "claude" else
                            nullcontext(subprocess.DEVNULL)
                        )
                        with (
                            stdout as stream,
                            stderr_path.open("wb") as stderr_stream,
                            subprocess.Popen(
                                command,
                                cwd=cwd,
                                env=env,
                                stdin=subprocess.DEVNULL,
                                stdout=stream,
                                stderr=stderr_stream,
                                start_new_session=True,
                            ) as job,
                        ):
                            try:
                                exit_code = consume_stdout(job, live, self.timeout) if live is not None else wait(job, self.timeout)
                            except BaseException:
                                with suppress(ProcessLookupError):
                                    os.killpg(job.pid, signal.SIGKILL)
                                job.wait()
                                raise
                        if exit_code:
                            if self.name == "claude":
                                # Claude reports CLI errors in the final stdout JSON, not stderr.
                                if live is not None:
                                    self._claude_result(live.reply)
                                else:
                                    with output.open("rb") as stream:
                                        self._claude_result(stream.read(65_537).decode("utf-8", errors="replace"))
                            raise RunnerProcessError(
                                f"{_LABELS[self.name]} exited with status {exit_code}",
                                _stderr_diagnostic(stderr_path),
                            )
                        if access == "write":
                            if live is not None and self.name == "claude" and live.reply:
                                self._claude_result(live.reply)
                            return ""
                        if live is not None and live.reply_oversized:
                            raise RunnerProcessError(
                                f"{_LABELS[self.name]} exceeded the 64 KiB structured-response limit"
                            )
                        reply = live.reply if live is not None else self._reply(output, error)
                        return self._claude_result(reply) if schema is not None else reply
                    except subprocess.TimeoutExpired:
                        raise RunnerTimeout(
                            f"{_LABELS[self.name]} exceeded its time budget"
                        ) from None
                    except (OSError, ValueError):
                        raise HarnessError(error) from None
            except (RunnerAuthenticationError, RunnerTimeout):
                raise
            except HarnessError:
                if attempt == 2:
                    raise
        raise HarnessError(f"{_LABELS[self.name]} did not complete the request")

    @staticmethod
    def _pi(access: Access, session_file: Path, session_dir: Path, *, streaming: bool = False) -> list[str]:
        command = [
            executable("pi"),
            "--print",
            "--mode",
            "json" if streaming else "text",
            "--session-dir",
            str(session_dir),
            "--session",
            str(session_file),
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
    def _claude(access: Access, schema: str | None, *, streaming: bool = False) -> list[str]:
        tools = {
            "none": (),
            "read": ("Read", "Glob", "Grep"),
            "write": ("Read", "Glob", "Grep", "Edit", "Write"),
        }[access]
        # Restricted mode scopes file tools to the checkout. Safe mode also
        # disables hooks, plugins, and auto-discovered project instructions.
        command = [
            executable("claude"), "--print", "--restricted", "--safe-mode",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--no-session-persistence", "--disable-slash-commands", "--permission-mode", "dontAsk",
            "--permission-prompts", "none", "--tools", ",".join(tools),
            "--output-format", "stream-json" if streaming else "json",
        ]
        if streaming:
            command.append("--verbose")
        if tools:
            # Read rules also cover Glob and Grep; Edit rules cover writes.
            file_actions = ("Read", "Edit") if access == "write" else ("Read",)
            deny = [
                f"{tool}({path})"
                for tool in file_actions
                for name in (".git", ".jj", ".[gG][iI][tT]", ".[jJ][jJ]")
                for path in (f"./{name}", f"./{name}/**", f"./**/{name}", f"./**/{name}/**")
            ]
            command.extend(("--allowedTools", ",".join(tools), "--settings", json.dumps({
                "permissions": {"deny": deny},
            })))
        if schema is not None:
            command.extend(("--json-schema", schema))
        return command

    @staticmethod
    def _claude_result(reply: str) -> str:
        try:
            envelope = json.loads(reply)
        except ValueError:
            return ""
        if not isinstance(envelope, dict) or envelope.get("type") != "result":
            return ""
        if envelope.get("is_error") is True:
            # The envelope can also contain model output and project data. Expose
            # fixed messages rather than returning the provider's raw stdout.
            result = envelope.get("result")
            if isinstance(result, str) and re.search(
                r"not logged in|invalid api key|authentication_error|authentication failed|oauth token has expired",
                result, re.IGNORECASE,
            ):
                raise RunnerAuthenticationError(
                    "Claude Code could not authenticate on the Kata host. Run `claude auth login` "
                    "as the account running Kata, then continue the run."
                )
            raise RunnerProcessError("Claude Code reported an error without a recognized diagnostic")
        result = envelope.get("structured_output")
        return json.dumps(result) if isinstance(result, dict) else ""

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
                            "The runner checkout contains an unreadable link"
                        ) from None
                    if not resolved.is_relative_to(root) or {".git", ".jj"}.intersection(
                        item.lower() for item in resolved.relative_to(root).parts
                    ):
                        raise HarnessError(
                            "The runner checkout contains a link outside project files"
                        )

    @staticmethod
    def _opencode(
        access: Access, config: Path, env: dict[str, str], session_id: str, *, streaming: bool = False,
    ) -> list[str]:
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
                for metadata in (".[gG][iI][tT]", ".[jJ][jJ]")
                for resource in (metadata, f"{metadata}/**", f"**/{metadata}", f"**/{metadata}/**")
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
            "--session",
            session_id,
            "--agent",
            "sdlc-runner",
            *(("--format", "json") if streaming else ()),
        ]

    def _reply(self, output: Path, error: str) -> str:
        try:
            response = output.read_bytes()
        except OSError:
            raise HarnessError(error) from None
        if len(response) > 65_536:
            raise RunnerProcessError(
                f"{_LABELS[self.name]} exceeded the 64 KiB structured-response limit"
            )
        try:
            return response.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise HarnessError(error) from None
