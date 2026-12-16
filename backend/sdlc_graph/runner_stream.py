"""Bounded, read-only live events from headless runner stdout.

The browser receives lifecycle metadata only: never prompts, reasoning, tool
arguments or results, file contents, raw provider errors, or session credentials.
"""

import json
import os
import selectors
import subprocess
import time
from collections import OrderedDict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Any

from .run_stop import POLL_SECONDS, StopRequested, check_stop, wait

MAX_REPLY_BYTES = 65_536
_MAX_LINE_BYTES = 1_048_576
_MAX_RUNS = 32
_MAX_EVENTS = 256
_TOOL_NAMES = frozenset({
    "read", "write", "edit", "glob", "grep", "bash", "shell", "apply_patch", "list",
    "search", "ls", "command_execution", "file_change", "web_search", "mcp_tool_call",
})


@dataclass
class RunnerScope:
    run_id: str
    step_id: str
    node_id: str
    attempt: int
    calls: int = 0


@dataclass
class _Buffer:
    events: deque[dict] = field(default_factory=lambda: deque(maxlen=_MAX_EVENTS))
    finished: bool = False


_scope: ContextVar[RunnerScope | None] = ContextVar("runner_stream_scope", default=None)
_buffers: OrderedDict[str, _Buffer] = OrderedDict()
_lock = Lock()
_last_id = 0


@contextmanager
def runner_scope(run_id: str, step_id: str, node_id: str, attempt: int) -> Iterator[None]:
    token = _scope.set(RunnerScope(run_id, step_id, node_id, attempt))
    try:
        yield
    finally:
        _scope.reset(token)


def stream_enabled() -> bool:
    return _scope.get() is not None


def _buffer(run_id: str) -> _Buffer:
    buffer = _buffers.setdefault(run_id, _Buffer())
    _buffers.move_to_end(run_id)
    if len(_buffers) > _MAX_RUNS:
        _buffers.popitem(last=False)
    return buffer


def _publish(scope: RunnerScope, runner: str, session: int, kind: str, *, tool: str | None = None) -> None:
    global _last_id
    with _lock:
        _last_id += 1
        _buffer(scope.run_id).events.append({
            "id": _last_id,
            "step_id": scope.step_id,
            "node_id": scope.node_id,
            "attempt": scope.attempt,
            "session": session,
            "runner": runner,
            "kind": kind,
            "tool": tool,
            "created_at": datetime.now(UTC).isoformat(),
        })


def read_events(run_id: str, after: int) -> tuple[list[dict], bool]:
    with _lock:
        if run_id not in _buffers:
            return [], False
        buffer = _buffers[run_id]
        return [event for event in buffer.events if event["id"] > after], buffer.finished


def finish_run(run_id: str) -> None:
    with _lock:
        _buffer(run_id).finished = True


class RunnerStream:
    """Convert native JSONL into public metadata and a private bounded final reply."""

    def __init__(self, runner: str, *, collect_reply: bool = False) -> None:
        self.runner = runner
        self.scope = _scope.get()
        if self.scope is not None:
            self.scope.calls += 1
        self.session = self.scope.calls if self.scope else 1
        self.collect_reply = collect_reply
        self.reply = ""
        self._turn_text = ""
        self.reply_oversized = False
        self._turn_oversized = False

    def emit(self, kind: str, native_tool: object = None) -> None:
        if self.scope is None:
            return
        tool = native_tool.casefold() if isinstance(native_tool, str) else ""
        label = (tool if tool in _TOOL_NAMES else "tool") if kind.startswith("tool_") else None
        _publish(self.scope, self.runner, self.session, kind, tool=label)

    def _set_reply(self, text: str) -> None:
        self.reply_oversized = len(text.encode("utf-8")) > MAX_REPLY_BYTES
        self.reply = "" if self.reply_oversized else text

    def oversized_frame(self) -> None:
        # Oversized tool output is not a failure; a later final reply can still be read.
        if self.collect_reply and not self.reply:
            self.reply_oversized = True

    def line(self, raw: bytes) -> None:
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if self.runner == "pi":
            self._pi(kind, event)
        elif self.runner == "opencode":
            self._opencode(kind, event)
        elif self.runner == "claude":
            self._claude(kind, event)
        elif self.runner == "codex":
            self._codex(kind, event)

    def _pi(self, kind: object, event: dict) -> None:
        if kind == "tool_execution_start":
            self.emit("tool_started", event.get("toolName"))
        elif kind == "tool_execution_end":
            self.emit("tool_failed" if event.get("isError") else "tool_finished", event.get("toolName"))
        elif kind in ("message_start", "message_end"):
            message = event.get("message")
            if not isinstance(message, dict) or message.get("role") != "assistant":
                return
            if kind == "message_start":
                self.emit("assistant_turn")
            elif message.get("stopReason") == "error":
                self.emit("provider_error")
            elif self.collect_reply and message.get("stopReason") in ("stop", "length"):
                self._set_reply(_text_blocks(message.get("content")))

    def _opencode(self, kind: object, event: dict) -> None:
        part = event.get("part")
        part = part if isinstance(part, dict) else {}
        if kind == "step_start":
            self._turn_text = ""
            self._turn_oversized = False
            self.emit("assistant_turn")
        elif kind == "text" and self.collect_reply and isinstance(text := part.get("text"), str):
            if self._turn_oversized:
                return
            self._set_reply(self._turn_text + text)
            self._turn_oversized = self.reply_oversized
            self._turn_text = self.reply
        elif kind == "tool_use":
            state = part.get("state")
            status = state.get("status") if isinstance(state, dict) else None
            disposition = "tool_failed" if status == "error" else (
                "tool_started" if status in ("pending", "running") else "tool_finished"
            )
            self.emit(disposition, part.get("tool"))
        elif kind == "error":
            self.emit("provider_error")

    def _claude(self, kind: object, event: dict) -> None:
        if kind == "assistant":
            self.emit("assistant_turn")
            message = event.get("message")
            for block in _blocks(message):
                if block.get("type") == "tool_use" and block.get("name") != "StructuredOutput":
                    self.emit("tool_started", block.get("name"))
        elif kind == "user":
            for block in _blocks(event.get("message")):
                if block.get("type") == "tool_result":
                    self.emit("tool_failed" if block.get("is_error") else "tool_finished")
        elif kind == "result":
            # Keep only fields needed for local schema validation or safe error classification.
            projected = {key: event[key] for key in ("type", "is_error", "structured_output") if key in event}
            if event.get("is_error"):
                self.emit("provider_error")
                if isinstance(result := event.get("result"), str):
                    projected["result"] = result[:4096]
            if self.collect_reply or event.get("is_error"):
                self._set_reply(json.dumps(projected, ensure_ascii=False))

    def _codex(self, kind: object, event: dict) -> None:
        item = event.get("item")
        if kind == "turn.started":
            self.emit("assistant_turn")
        elif kind in ("error", "turn.failed"):
            self.emit("provider_error")
        elif kind in ("item.started", "item.completed") and isinstance(item, dict):
            tool = item.get("type")
            if tool in ("command_execution", "file_change", "web_search", "mcp_tool_call"):
                disposition = "tool_started" if kind == "item.started" else (
                    "tool_failed" if item.get("status") == "failed" else "tool_finished"
                )
                self.emit(disposition, tool)


def _blocks(message: object) -> list[dict]:
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _text_blocks(content: object) -> str:
    return "".join(
        block["text"] for block in _blocks({"content": content})
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def consume_stdout(job: subprocess.Popen[Any], stream: RunnerStream, timeout: float) -> int:
    """Drain stdout while the child runs; keep timeout and Stop run cooperative."""
    assert job.stdout is not None
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    dropping = False
    stream.emit("session_started")
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(job.stdout, selectors.EVENT_READ)
            while True:
                check_stop()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(job.args, timeout)
                if not selector.select(min(POLL_SECONDS, remaining)):
                    continue
                chunk = os.read(job.stdout.fileno(), 65_536)
                if not chunk:
                    if buffer:
                        stream.line(bytes(buffer))
                    break
                lines = chunk.split(b"\n")
                for index, line in enumerate(lines):
                    if not dropping:
                        if len(buffer) + len(line) > _MAX_LINE_BYTES:
                            stream.oversized_frame()
                            buffer.clear()
                            dropping = True
                        else:
                            buffer.extend(line)
                    if index < len(lines) - 1:
                        if buffer:
                            stream.line(bytes(buffer))
                        buffer.clear()
                        dropping = False
        exit_code = wait(job, max(0.0, deadline - time.monotonic()))
    except StopRequested:
        stream.emit("session_stopped")
        raise
    except subprocess.TimeoutExpired:
        stream.emit("session_timed_out")
        raise
    except OSError:
        stream.emit("session_failed")
        raise
    stream.emit("session_failed" if exit_code else "session_finished")
    return exit_code
