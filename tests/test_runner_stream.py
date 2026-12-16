import json
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sdlc_graph import api, runtime
from sdlc_graph.harness import CodexHarness
from sdlc_graph.runner_stream import (
    RunnerStream,
    consume_stdout,
    finish_run,
    read_events,
    runner_scope,
)
from sdlc_graph.runners import NativeHarness


class Answer(BaseModel):
    ok: bool


_SECRET = "private-project-content"


@pytest.mark.parametrize(
    ("runner", "flag", "flag_value", "records", "expected"),
    [
        ("pi", "--mode", "json", [
            {"type": "message_start", "message": {"role": "assistant"}},
            {"type": "tool_execution_start", "toolName": "read", "args": {"path": _SECRET}},
            {"type": "tool_execution_end", "toolName": "read", "result": _SECRET},
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "toolUse", "content": [{"type": "text", "text": _SECRET}]}},
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": '{"ok":true}'}]}},
        ], ["assistant_turn", "tool_started", "tool_finished"]),
        ("opencode", "--format", "json", [
            {"type": "step_start"},
            {"type": "text", "part": {"text": _SECRET}},
            {"type": "tool_use", "part": {"tool": "read", "state": {"status": "completed", "output": _SECRET}}},
            {"type": "step_start"},
            {"type": "text", "part": {"text": '{"ok":'}},
            {"type": "text", "part": {"text": "true}"}},
        ], ["assistant_turn", "tool_finished", "assistant_turn"]),
        ("claude", "--output-format", "stream-json", [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"path": _SECRET}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": _SECRET}]}},
            {"type": "result", "is_error": False, "structured_output": {"ok": True}, "result": _SECRET},
        ], ["assistant_turn", "tool_started", "tool_finished"]),
    ],
)
def test_native_streams_preserve_final_schema_without_exposing_raw_events(
    tmp_path, monkeypatch, runner, flag, flag_value, records, expected,
):
    cli = tmp_path / "fake-runner"
    capture = tmp_path / "args"
    lines = "\n".join(map(json.dumps, records))
    cli.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {shlex.quote(str(capture))}\n"
        f"printf '%s\\n' {shlex.quote(lines)}\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv(f"SDLC_{runner.upper()}_EXECUTABLE", str(cli))
    run = str(uuid4())
    harness = NativeHarness(runner, tmp_path, tmp_path / "worktrees", 5)
    with runner_scope(run, "root/1:plan", "plan", 2):
        answer = harness.draft("Return a valid answer.", Answer)
    assert answer.ok
    args = capture.read_text().splitlines()
    assert args[args.index(flag) + 1] == flag_value
    if runner == "claude":
        assert "--verbose" in args
    rows, _ = read_events(run, 0)
    assert [row["kind"] for row in rows] == ["session_started", *expected, "session_finished"]
    assert {row["step_id"] for row in rows} == {"root/1:plan"}
    assert {row["attempt"] for row in rows} == {2}
    assert _SECRET not in json.dumps(rows)


def test_codex_stream_keeps_output_file_validation(tmp_path):
    cli = tmp_path / "fake-codex"
    program = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "assert '--json' in sys.argv\n"
        "assert sys.stdin.read() == 'Return a valid answer.'\n"
        "print(json.dumps({'type': 'turn.started'}), flush=True)\n"
        f"print(json.dumps({{'type': 'item.completed', 'item': {{'type': 'file_change', 'path': {_SECRET!r}}}}}), flush=True)\n"
        "Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text('{\"ok\":true}')\n"
    )
    cli.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(program)} \"$@\"\n")
    cli.chmod(0o700)
    run = str(uuid4())
    harness = CodexHarness(tmp_path, tmp_path / "worktrees", enabled=True, executable=str(cli), timeout_seconds=5)
    with runner_scope(run, "root/1:plan", "plan", 1):
        assert harness.draft("Return a valid answer.", Answer).ok
    rows, _ = read_events(run, 0)
    assert [row["kind"] for row in rows] == ["session_started", "assistant_turn", "tool_finished", "session_finished"]
    assert _SECRET not in json.dumps(rows)


def test_drain_discards_oversized_frames_and_times_out_silent_children():
    run = str(uuid4())
    with runner_scope(run, "root/1:plan", "plan", 1):
        stream = RunnerStream("pi", collect_reply=True)
        finish = json.dumps({"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                            "content": [{"type": "text", "text": '{"ok":true}'}]}})
        with subprocess.Popen([sys.executable, "-c", f"print('x' * 1_100_000); print({finish!r})"], stdout=subprocess.PIPE) as job:
            assert consume_stdout(job, stream, 5) == 0
        assert stream.reply == '{"ok":true}' and not stream.reply_oversized
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"], stdout=subprocess.PIPE) as job:
            try:
                with pytest.raises(subprocess.TimeoutExpired):
                    consume_stdout(job, RunnerStream("pi"), 0.2)
            finally:
                job.kill()
    events, _ = read_events(run, 0)
    assert events[-1]["kind"] == "session_timed_out"
    assert events[-1]["session"] == 2


def test_tool_event_is_visible_before_the_child_exits(tmp_path):
    run = str(uuid4())
    release = tmp_path / "release"
    code = (
        "import json, pathlib, sys, time\n"
        "print(json.dumps({'type': 'tool_execution_start', 'toolName': 'read'}), flush=True)\n"
        "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)\n"
    )
    with (
        runner_scope(run, "repair-1", "repair", 1),
        ThreadPoolExecutor() as executor,
        subprocess.Popen([sys.executable, "-c", code, str(release)], stdout=subprocess.PIPE) as job,
    ):
        pending = executor.submit(consume_stdout, job, RunnerStream("pi"), 8)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if any(row["kind"] == "tool_started" for row in read_events(run, 0)[0]):
                    break
                time.sleep(0.01)
            else:
                pytest.fail("tool activity was not streamed before the child finished")
            assert job.poll() is None
        finally:
            release.touch()
        assert pending.result(timeout=3) == 0


def test_runner_output_replay_is_bounded_and_isolated(monkeypatch):
    run, other = str(uuid4()), str(uuid4())
    with runner_scope(run, "repair-1", "repair", 1):
        stream = RunnerStream("pi")
        for _ in range(270):
            stream.emit("tool_finished", _SECRET)
    with runner_scope(other, "other-1", "plan", 1):
        RunnerStream("pi").emit("session_started")
    finish_run(run)
    monkeypatch.setattr(runtime, "get_store", lambda: SimpleNamespace(get_run=lambda id: {"status": "succeeded"} if id == run else None))
    path = f"/api/runs/{run}/runner-output"
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["x-accel-buffering"] == "no"
        frames = [line for line in response.text.splitlines() if line.startswith("id: ")]
        assert len(frames) == 256
        assert _SECRET not in response.text and "other-1" not in response.text
        assert "event: end" in response.text
        replay = client.get(path, headers={"Last-Event-ID": frames[-2].removeprefix("id: ")})
        assert [line for line in replay.text.splitlines() if line.startswith("id: ")] == frames[-1:]
        assert client.get(f"/api/runs/{other}/runner-output").status_code == 404
