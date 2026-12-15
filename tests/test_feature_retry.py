from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sdlc_graph import api, runtime
from sdlc_graph.graph import load_graph
from sdlc_graph.runner_models import ModelOption
from sdlc_graph.runners import runner_for


def test_retry_reuses_the_feature_snapshot_without_reusing_approvals(
    monkeypatch, tmp_path
):
    workflow = load_graph(
        Path(__file__).resolve().parents[1] / "workflows" / "feature.yaml"
    )
    source_id = str(uuid4())
    spec = {
        "title": "Scope",
        "brief": "Selected requirements",
        "acceptance": ["One requirement"],
    }
    base = {"base_sha": "a" * 40, "project_fingerprint": "policy"}
    choice = {"model": "provider/example", "effort": "high"}
    previous = {
        **base,
        "project": "example",
        "spec": spec,
        "runner": "pi",
        "run_in": "approved-alternate",
        "node_models": {"implement": choice},
    }
    source = {
        "id": source_id,
        "status": "failed",
        "mode": "feature",
        "graph": workflow.model_dump(mode="json"),
        "inputs": {"_sdlc_feature": previous},
        "result": {"approval_id": "must-not-reuse"},
    }
    records = {source_id: source}
    captured = []

    def start(graph, *, mode, inputs, run_id):
        assert graph == workflow and mode == "feature"
        captured.append(inputs)
        records[run_id] = {"id": run_id}
        return run_id

    monkeypatch.setattr(
        runtime, "get_store", lambda: SimpleNamespace(get_run=records.get)
    )
    monkeypatch.setattr(runtime, "start_run", start)
    monkeypatch.setattr(api, "available", lambda _: True)
    monkeypatch.setattr(
        api,
        "model_catalog",
        lambda _: [
            ModelOption(id="provider/example", label="Example", efforts=["low", "high"])
        ],
    )
    monkeypatch.setattr(
        api,
        "intake",
        lambda project, spec, runner, *, run_in: {
            **base,
            "project": project,
            "spec": spec.model_dump(),
            "runner": runner,
            "run_in": run_in,
        },
    )
    url = f"/api/runs/{source_id}/retry-feature"
    payload = {"request_id": str(uuid4()), "runner": "pi", "timeout_seconds": 1200}
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.post(url, json=payload)
        assert response.status_code == 202, response.text
        assert response.json()["id"] != source_id
        assert client.post(url, json=payload).json() == response.json()
        assert len(captured) == 1
        request = captured[0]["_sdlc_feature"]
        assert request["spec"] == spec and request["base_sha"] == base["base_sha"]
        assert request["retry_of"] == source_id and request["node_models"] == {
            "implement": choice
        }
        assert request["run_in"] == "approved-alternate"
        assert "approval_id" not in request
        runner = runner_for(
            "pi", tmp_path, tmp_path, timeout_seconds=request["runner_timeout_seconds"]
        )
        assert runner.timeout == 1200
        second = {**payload, "request_id": str(uuid4()), "runner": "opencode"}
        assert client.post(url, json=second).status_code == 202
        assert "node_models" not in captured[-1]["_sdlc_feature"]
        override = {**choice, "effort": "low"}
        for models, expected in (
            ({"implement": override}, {"implement": override}),
            ({"implement": None}, {}),
        ):
            changed = {**payload, "request_id": str(uuid4()), "node_models": models}
            assert client.post(url, json=changed).status_code == 202
            assert captured[-1]["_sdlc_feature"].get("node_models", {}) == expected
        assert (
            client.post(
                url,
                json={
                    **payload,
                    "request_id": str(uuid4()),
                    "node_models": {"baseline": override},
                },
            ).status_code
            == 422
        )
        base["base_sha"] = "b" * 40
        assert (
            client.post(url, json={**payload, "request_id": str(uuid4())}).status_code
            == 409
        )
        assert len(captured) == 4
