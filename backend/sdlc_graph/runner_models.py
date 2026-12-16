"""Discover selectable runner models without starting a coding session."""

import base64
import json
import os
import re
import secrets
import selectors
import signal
import subprocess
import tempfile
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager, suppress
from http.client import HTTPConnection
from pathlib import Path
from threading import Lock
from typing import Any

from pydantic import BaseModel, Field

MODEL = r"^[A-Za-z0-9][A-Za-z0-9._:/@+~\-]{0,199}$"
EFFORT = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,39}$"
MODEL_HANDLERS = frozenset(
    {"feature_plan", "feature_implement", "feature_review", "feature_repair", "bugfix_reproduce"}
)
PI_EFFORTS = ["off", "minimal", "low", "medium", "high"]
CLAUDE_EFFORTS = ["low", "medium", "high"]
MAX_OUTPUT = 2 * 1024 * 1024
TTL_SECONDS = 60


class ModelChoice(BaseModel, extra="forbid", frozen=True):
    model: str = Field(pattern=MODEL)
    effort: str | None = Field(default=None, pattern=EFFORT)


class ModelOption(BaseModel, frozen=True):
    id: str
    label: str
    efforts: list[str]


class ModelDiscoveryError(RuntimeError):
    pass


_cache: dict[str, tuple[float, list[ModelOption]]] = {}
_lock = Lock()


@contextmanager
def _service(
    command: list[str], cwd: Path, env: dict[str, str]
) -> Generator[subprocess.Popen[bytes]]:
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as job:
        try:
            yield job
        finally:
            with suppress(ProcessLookupError):
                os.killpg(job.pid, signal.SIGKILL)
            job.wait()


def _lines(job: subprocess.Popen[bytes], deadline: float) -> Iterator[bytes]:
    assert job.stdout is not None
    buffer = b""
    size = 0
    with selectors.DefaultSelector() as selector:
        selector.register(job.stdout, selectors.EVENT_READ)
        while (remaining := deadline - time.monotonic()) > 0 and selector.select(
            remaining
        ):
            data = os.read(job.stdout.fileno(), 65536)
            size += len(data)
            if not data or size > MAX_OUTPUT:
                break
            buffer += data
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                yield line


def _option(
    identifier: object, label: object, efforts: list[Any]
) -> ModelOption | None:
    if not isinstance(identifier, str) or not re.fullmatch(MODEL, identifier):
        return None
    return ModelOption(
        id=identifier,
        label=label[:160] if isinstance(label, str) and label else identifier,
        efforts=list(
            dict.fromkeys(
                item
                for item in efforts
                if isinstance(item, str) and re.fullmatch(EFFORT, item)
            )
        ),
    )


def _pi(command: str, cwd: Path, env: dict[str, str]) -> list[ModelOption]:
    output = subprocess.run(
        [command, "--no-extensions", "--no-skills", "--list-models"],
        cwd=cwd,
        env=env,
        capture_output=True,
        timeout=12,
        check=True,
    ).stdout
    lines = output[:MAX_OUTPUT].decode("utf-8").splitlines()
    result = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 6 and fields[4] in {"yes", "no"}:
            identifier = f"{fields[0]}/{fields[1]}"
            if item := _option(
                identifier, identifier, PI_EFFORTS if fields[4] == "yes" else []
            ):
                result.append(item)
    return result


def _opencode(command: str, cwd: Path, env: dict[str, str]) -> list[ModelOption]:
    password = secrets.token_hex(24)
    env = {
        **env,
        "OPENCODE_SERVER_USERNAME": "opencode",
        "OPENCODE_SERVER_PASSWORD": password,
    }
    auth = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
    settings = json.loads(env.get("OPENCODE_CONFIG_CONTENT", "{}"))
    expected = {
        f"{provider}/{model}"
        for provider, config in settings.get("providers", {}).items()
        for model in config.get("models", {})
    }
    deadline = time.monotonic() + 12
    best: list[ModelOption] = []
    settled_by: float | None = None
    with _service(
        [command, "serve", "--hostname", "127.0.0.1", "--port", "0"], cwd, env
    ) as job:
        port = next(
            (
                int(match[1])
                for line in _lines(job, deadline)
                if (
                    match := re.search(rb"listening on http://127\.0\.0\.1:(\d+)", line)
                )
            ),
            None,
        )
        if port is None:
            return []
        while time.monotonic() < deadline:
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("GET", "/api/model", headers={"Authorization": auth})
                response = conn.getresponse()
                if response.status != 200:
                    return []
                models = json.loads(response.read(MAX_OUTPUT))["data"]
            finally:
                conn.close()
            result = []
            for model in models:
                provider, local = model.get("providerID"), model.get("modelID")
                if (
                    model.get("enabled") is not False
                    and isinstance(provider, str)
                    and isinstance(local, str)
                ):
                    identifier = f"{provider}/{local}"
                    if item := _option(
                        identifier,
                        model.get("name"),
                        [v.get("id") for v in model.get("variants", [])],
                    ):
                        result.append(item)
            if result:
                best = result
                if expected.issubset({option.id for option in result}):
                    return result
                # The built-in catalog can appear before the configured providers settle.
                if settled_by is None:
                    settled_by = time.monotonic() + 2
                elif time.monotonic() >= settled_by:
                    break
            time.sleep(0.2)
    return best


def _codex(command: str, cwd: Path, env: dict[str, str]) -> list[ModelOption]:
    deadline = time.monotonic() + 12
    with _service([command, "app-server", "--listen", "stdio://"], cwd, env) as job:

        def send(data: dict[str, Any]) -> None:
            assert job.stdin is not None
            job.stdin.write(json.dumps(data).encode() + b"\n")
            job.stdin.flush()

        send(
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "sdlc-graph-lab", "version": "0.1.0"}
                },
            }
        )
        cursor = None
        options = []
        for line in _lines(job, deadline):
            message = json.loads(line)
            if message.get("id") == 1 and "result" in message:
                send({"method": "initialized"})
                send({"id": 2, "method": "model/list", "params": {"limit": 100}})
            elif message.get("id") == 2:
                page = message["result"]
                for model in page["data"]:
                    if item := _option(
                        model.get("model"),
                        model.get("displayName"),
                        [
                            v.get("reasoningEffort")
                            for v in model.get("supportedReasoningEfforts", [])
                        ],
                    ):
                        options.append(item)
                next_cursor = page.get("nextCursor")
                if not next_cursor or next_cursor == cursor or len(options) >= 500:
                    return options
                cursor = next_cursor
                send(
                    {
                        "id": 2,
                        "method": "model/list",
                        "params": {"limit": 100, "cursor": cursor},
                    }
                )
    return []


def _claude() -> list[ModelOption]:
    # Claude Code resolves aliases at runtime and does not expose a model-list CLI.
    options = [
        ModelOption(id="sonnet", label="Sonnet", efforts=CLAUDE_EFFORTS),
        ModelOption(id="opus", label="Opus", efforts=CLAUDE_EFFORTS),
        ModelOption(id="haiku", label="Haiku", efforts=[]),
    ]
    configured = os.getenv("SDLC_CLAUDE_MODEL")
    if configured not in {item.id for item in options} and (option := _option(configured, configured, [])):
        options.append(option)
    return options


def model_catalog(runner: str) -> list[ModelOption]:
    from .runners import _BASE_ENV, NativeHarness, executable

    if runner == "claude":
        return _claude()

    with _lock:
        cached = _cache.get(runner)
    if cached is not None and time.monotonic() - cached[0] < TTL_SECONDS:
        return cached[1]
    try:
        with tempfile.TemporaryDirectory(prefix="sdlc-model-catalog-") as directory:
            cwd = Path(directory)
            env = {key: os.environ[key] for key in _BASE_ENV if key in os.environ}
            if runner == "opencode":
                # Match the standalone execution environment, including operator-supplied providers.
                NativeHarness._opencode("none", cwd, env, "ses_sdlcmodelcatalog0000000000")
            elif runner == "codex":
                from .harness import _CODEX_AUTH, _CODEX_ENV

                env = {
                    key: os.environ[key]
                    for key in (*_CODEX_ENV, *_CODEX_AUTH)
                    if key in os.environ
                }
            models = {"pi": _pi, "opencode": _opencode, "codex": _codex}[runner](
                executable(runner), cwd, env
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        raise ModelDiscoveryError(
            "Could not read the runner's model catalog."
        ) from None
    if not models:
        raise ModelDiscoveryError(
            "The runner did not report any models. Check its provider configuration."
        )
    result = sorted(
        {model.id: model for model in models}.values(), key=lambda item: item.id
    )[:500]
    with _lock:
        _cache[runner] = (time.monotonic(), result)
    return result
