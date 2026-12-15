import json
import shlex
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import api, runner_models, runtime
from sdlc_graph.feature import FeatureActions, Plan
from sdlc_graph.feature_review import CandidateReview
from sdlc_graph.graph import load_graph
from sdlc_graph.harness import RunnerAuthenticationError, RunnerProcessError
from sdlc_graph.runner_models import ModelOption
from sdlc_graph.runners import NativeHarness


@pytest.mark.parametrize(
    ("runner", "model", "effort", "selector"),
    [
        (
            "pi",
            "provider/example",
            "high",
            ["--thinking", "high", "--model", "provider/example"],
        ),
        (
            "opencode",
            "provider/example",
            "medium",
            ["--model", "provider/example#medium"],
        ),
        (
            "claude",
            "sonnet",
            "high",
            ["--effort", "high", "--model", "sonnet"],
        ),
        (
            "codex",
            "example",
            "high",
            ["--model", "example", "-c", 'model_reasoning_effort="high"'],
        ),
    ],
)
def test_model_and_effort_reach_selected_nodes_cli(
    tmp_path, monkeypatch, runner, model, effort, selector
):
    captured = tmp_path / "arguments"
    cli = tmp_path / "runner"
    cli.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {shlex.quote(str(captured))}\n")
    # Codex sends a prompt on stdin rather than appending it to argv.
    if runner == "codex":
        with cli.open("a") as script:
            script.write("cat > /dev/null\n")
    cli.chmod(0o700)
    monkeypatch.setenv(f"SDLC_{runner.upper()}_EXECUTABLE", str(cli))
    monkeypatch.setenv("SDLC_ENABLE_CODEX", "1")
    monkeypatch.setattr(NativeHarness, "_reply", lambda *_: "result")
    request = {
        "runner": runner,
        "node_models": {"plan": {"model": model, "effort": effort}},
    }
    override = FeatureActions("test", "root/2:plan", 1, tmp_path, request, {}).runner
    if runner == "codex":
        override._execute(tmp_path, "sample", sandbox="read-only")
    else:
        override._execute(tmp_path, "sample", "none", operation_id="run/plan/attempt-1")
    args = captured.read_text().splitlines()
    assert any(args[i : i + len(selector)] == selector for i in range(len(args)))
    if runner == "claude":
        assert "--no-session-persistence" in args
    elif runner != "codex":
        assert "--session" in args
        if runner == "pi":
            assert "--session-dir" in args
            assert args[args.index("--mode") + 1] == "text"
            assert "--no-session" not in args
    default = FeatureActions(
        "test", "root/3:implement", 1, tmp_path, request, {}
    ).runner
    if runner == "codex":
        assert default.model is None
    else:
        assert default.choice is None


@pytest.mark.parametrize(
    ("access", "tools"),
    [("none", ""), ("read", "Read,Glob,Grep"), ("write", "Read,Glob,Grep,Edit,Write")],
)
def test_claude_limits_tools_and_disables_external_context(access, tools):
    args = NativeHarness._claude(access, None)
    for flag in ("--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in args
    assert "--dangerously-skip-permissions" not in args
    assert "--worktree" not in args
    assert args[args.index("--tools") + 1] == tools
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert json.loads(args[args.index("--mcp-config") + 1]) == {"mcpServers": {}}
    if tools:
        settings = json.loads(args[args.index("--settings") + 1])
        for tool in (("Read", "Edit") if access == "write" else ("Read",)):
            assert f"{tool}(./.git/**)" in settings["permissions"]["deny"]
            assert f"{tool}(./.jj/**)" in settings["permissions"]["deny"]


def test_claude_parses_and_validates_the_structured_result(tmp_path, monkeypatch):
    cli = tmp_path / "fake-claude"
    captured = tmp_path / "arguments"
    envelope = {"type": "result", "is_error": False, "structured_output": {"findings": []}}
    cli.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {shlex.quote(str(captured))}\n"
        f"printf '%s\\n' {shlex.quote(json.dumps(envelope))}\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_CLAUDE_EXECUTABLE", str(cli))
    runner = NativeHarness("claude", tmp_path, tmp_path / "worktrees", 10)
    assert runner.draft("Test draft", CandidateReview).findings == []
    args = captured.read_text().splitlines()
    assert args[args.index("--output-format") + 1] == "json"
    assert json.loads(args[args.index("--json-schema") + 1]) == CandidateReview.model_json_schema()
    assert args[-2:] == ["--", "Test draft"]
    assert not (tmp_path / "runner-sessions").exists()
    assert NativeHarness._claude_result('{"type":"result","result":"{}"}') == ""
    with pytest.raises(RunnerProcessError):
        NativeHarness._claude_result('{"type":"result","is_error":true}')


@pytest.mark.parametrize("access", ["read", "write"])
def test_claude_login_error_is_actionable_and_does_not_expose_raw_output(tmp_path, monkeypatch, access):
    cli = tmp_path / "fake-claude"
    trace = tmp_path / "calls"
    cli.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$USER\" >> {shlex.quote(str(trace))}\n"
        "printf '%s\\n' '{\"type\":\"result\",\"is_error\":true,"
        "\"result\":\"Not logged in; private provider payload\"}'\nexit 1\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_CLAUDE_EXECUTABLE", str(cli))
    monkeypatch.setenv("USER", "test-operator")
    runner = NativeHarness("claude", tmp_path, tmp_path / "worktrees", 10)
    with pytest.raises(RunnerAuthenticationError, match="claude auth login") as failed:
        runner._execute(tmp_path, "Example", access)
    assert "private provider payload" not in failed.value.public_message
    assert trace.read_text().splitlines() == ["test-operator"]


def test_claude_model_catalog_lists_aliases_and_configured_model(monkeypatch):
    monkeypatch.setenv("SDLC_CLAUDE_MODEL", "claude-configured-model")
    options = {option.id: option for option in runner_models.model_catalog("claude")}
    assert set(options) == {"sonnet", "opus", "haiku", "claude-configured-model"}
    assert options["sonnet"].efforts == ["low", "medium", "high"]
    assert options["haiku"].efforts == []


def test_native_runner_discards_write_mode_event_output(tmp_path, monkeypatch):
    cli = tmp_path / "runner-chatty"
    cli.write_text("#!/bin/sh\nhead -c 9000000 /dev/zero\n")
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", str(cli))
    harness = NativeHarness("pi", tmp_path, tmp_path, 10)
    assert harness._execute(
        tmp_path, "sample", "write", operation_id="run/implement/attempt-1"
    ) == ""


def test_native_runner_retries_a_transient_failure_once(tmp_path, monkeypatch):
    counter = tmp_path / "attempts"
    cli = tmp_path / "runner-flaky"
    cli.write_text(
        "#!/bin/sh\n"
        f"n=$(cat {shlex.quote(str(counter))} 2>/dev/null || echo 0)\n"
        f"echo $((n+1)) > {shlex.quote(str(counter))}\n"
        "if [ \"$n\" -eq 0 ]; then echo 'provider hiccup' >&2; exit 7; fi\n"
        "echo recovered\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", str(cli))
    harness = NativeHarness("pi", tmp_path, tmp_path, 10)
    reply = harness._execute(
        tmp_path, "sample", "none", operation_id="run/x/attempt-1"
    )
    assert reply == "recovered"
    assert counter.read_text().strip() == "2"


def test_structured_runner_retries_malformed_output(tmp_path, monkeypatch):
    counter = tmp_path / "structured-attempts"
    cli = tmp_path / "runner-malformed"
    cli.write_text(
        "#!/bin/sh\n"
        f"n=$(cat {shlex.quote(str(counter))} 2>/dev/null || echo 0)\n"
        f"echo $((n+1)) > {shlex.quote(str(counter))}\n"
        "if [ \"$n\" -eq 0 ]; then echo 'not json'; else echo '{\"findings\":[]}'; fi\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", str(cli))
    harness = NativeHarness("pi", tmp_path, tmp_path, 10)
    review = harness._structured(
        tmp_path,
        "Review the candidate",
        CandidateReview,
        "none",
        operation_id="run/review/attempt-1",
    )
    assert review.findings == []
    assert counter.read_text().strip() == "2"


@pytest.mark.parametrize(("field", "invalid"), [("tasks", " " * 4), ("verification", "x" * 501)])
def test_claude_retries_invalid_plan_items_with_schema_feedback(tmp_path, monkeypatch, field, invalid):
    captured = []
    valid = {"summary": "Small plan", "tasks": ["Implement one change"], "verification": ["Test the change"]}

    def execute(_cwd, prompt, _access, *, operation_id, schema):
        captured.append((prompt, operation_id))
        items = json.loads(schema)["properties"][field]["items"]
        assert items["minLength"] == 1 and items["maxLength"] == 500
        return json.dumps({**valid, field: [invalid]} if len(captured) == 1 else valid)

    runner = NativeHarness("claude", tmp_path, tmp_path, 10)
    monkeypatch.setattr(runner, "_execute", execute)
    assert runner._structured(tmp_path, "Plan this change", Plan, "read", operation_id="plan").model_dump() == valid
    assert captured[0] == ("Plan this change", "plan")
    assert f"check {field}" in captured[1][0]
    assert captured[1][1] == "plan/attempt-2"


def test_native_runner_surfaces_bounded_redacted_stderr(tmp_path, monkeypatch):
    cli = tmp_path / "runner-fails"
    cli.write_text(
        "#!/bin/sh\nprintf '%s\\n' 'provider unavailable; Bearer secret-token' >&2\nexit 7\n"
    )
    cli.chmod(0o700)
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", str(cli))
    harness = NativeHarness("pi", tmp_path, tmp_path, 10)
    with pytest.raises(RunnerProcessError) as failure:
        harness._execute(tmp_path, "sample", "none", operation_id="run/implement/attempt-1")
    assert "status 7" in failure.value.public_message
    assert "provider unavailable" in failure.value.public_message
    assert "Bearer [REDACTED]" in failure.value.public_message
    assert "secret-token" not in failure.value.public_message


def test_opencode_waits_for_configured_provider_after_builtin_models(
    tmp_path, monkeypatch
):
    @contextmanager
    def service(*_):
        yield None

    builtin = {"providerID": "default", "modelID": "existing"}
    local = {"providerID": "omlx", "modelID": "local", "variants": [{"id": "quick"}]}
    snapshots = iter([[builtin], [builtin, local]])

    class Connection:
        def __init__(self, host, port, *, timeout):
            assert (host, port) == ("127.0.0.1", 43210)

        def request(self, *args, **kwargs):
            assert args == ("GET", "/api/model")

        def getresponse(self):
            class Response:
                status = 200

                def read(self, _):
                    return json.dumps({"data": next(snapshots)}).encode()

            return Response()

        def close(self):
            pass

    monkeypatch.setattr(runner_models, "_service", service)
    monkeypatch.setattr(
        runner_models,
        "_lines",
        lambda *_: iter([b"listening on http://127.0.0.1:43210"]),
    )
    monkeypatch.setattr(runner_models, "HTTPConnection", Connection)
    settings = {"providers": {"omlx": {"models": {"local": {}}}}}
    models = runner_models._opencode(
        "opencode", tmp_path, {"OPENCODE_CONFIG_CONTENT": json.dumps(settings)}
    )
    assert [(m.id, m.efforts) for m in models] == [
        ("default/existing", []),
        ("omlx/local", ["quick"]),
    ]


def test_feature_only_accepts_model_backed_steps_and_advertised_efforts(monkeypatch):
    graph = load_graph(
        Path(__file__).resolve().parents[1] / "workflows" / "feature.yaml"
    )
    queued = []
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", "true")
    monkeypatch.setattr(
        api,
        "model_catalog",
        lambda _: [
            ModelOption(id="provider/example", label="Example", efforts=["high"])
        ],
    )
    monkeypatch.setattr(runtime, "get_graph", lambda _: graph)
    monkeypatch.setattr(api, "intake", lambda *_, **_options: {})
    monkeypatch.setattr(
        runtime,
        "start_run",
        lambda _graph, **kwargs: queued.append(kwargs["inputs"]) or "fixture",
    )
    payload = {
        "project": "example",
        "spec": {"title": "Example", "brief": "Example", "acceptance": ["Example"]},
    }
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        assert client.get("/api/feature-runners/pi/models").json() == [
            {"id": "provider/example", "label": "Example", "efforts": ["high"]}
        ]
        path = "/api/features"
        assert (
            client.post(
                path,
                json={
                    **payload,
                    "node_models": {"checks": {"model": "provider/example"}},
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                path,
                json={
                    **payload,
                    "node_models": {
                        "plan": {"model": "provider/example", "effort": "ultra"}
                    },
                },
            ).status_code
            == 422
        )
        choice = {"model": "provider/example", "effort": "high"}
        assert (
            client.post(
                path, json={**payload, "node_models": {"plan": choice}}
            ).status_code
            == 202
        )
        assert queued == [
            {
                "_sdlc_feature": {
                    "review_policy": api.REVIEW_POLICY,
                    "node_models": {"plan": choice},
                }
            }
        ]
