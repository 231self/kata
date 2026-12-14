import json
import shlex
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import api, runner_models, runtime
from sdlc_graph.feature import FeatureActions
from sdlc_graph.graph import load_graph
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
        override._execute(tmp_path, "sample", "none")
    args = captured.read_text().splitlines()
    assert any(args[i : i + len(selector)] == selector for i in range(len(args)))
    default = FeatureActions(
        "test", "root/3:implement", 1, tmp_path, request, {}
    ).runner
    if runner == "codex":
        assert default.model is None
    else:
        assert default.choice is None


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
    monkeypatch.setattr(api, "intake", lambda *_: {})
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
