"""Exercise the real demo through the HTTP boundary and durable projections."""

import os
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sdlc_graph.api import app

_DEMO_GRAPH = Path(__file__).resolve().parents[1] / "workflows" / "demo.yaml"


def test_request_validation(monkeypatch):
    monkeypatch.delenv("SDLC_ENABLE_CODEX", raising=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    try:
        assert (
            client.get("/api/config", headers={"Host": "foreign.example"}).status_code
            == 400
        )
        assert client.get("/api/config").json() == {"modes": ["demo"]}
        assert (
            client.post(
                "/api/runs", json={"graph_id": "fixture", "mode": "codex"}
            ).status_code
            == 409
        )
        for payload in (
            {"graph_id": "", "mode": "demo"},
            {"graph_id": "fixture", "mode": "unsupported"},
            {"graph_id": "fixture", "inputs": {"feedback": []}},
            {"graph_id": "fixture", "inputs": {"large": "a" * 16_384}},
        ):
            assert client.post("/api/runs", json=payload).status_code == 422
        assert client.get("/api/runs/malformed").status_code == 422
        assert client.get("/api/runs?limit=0").status_code == 422
        run_id = uuid4()
        assert (
            client.post(
                f"/api/runs/{run_id}/approvals/approval",
                json={"actor": "Reviewer", "approved": "true"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/runs/{run_id}/feedback",
                json={"metric": "invalid metric", "value": 25},
            ).status_code
            == 422
        )
        for path, content, field in (
            ("/api/runs", '{"graph_id":"fixture","inputs":{"value":1e309}}', "inputs"),
            (
                f"/api/runs/{run_id}/feedback",
                '{"metric":"latency","value":1e309}',
                "value",
            ),
        ):
            invalid = client.post(
                path, content=content, headers={"Content-Type": "application/json"}
            )
            assert invalid.status_code == 422
            [error] = invalid.json()["detail"]
            assert error["loc"] == ["body", field]
            assert set(error) == {"loc", "type", "msg"}
    finally:
        client.close()


def _get(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def _start(client, graph_id):
    response = client.post("/api/runs", json={"graph_id": graph_id, "mode": "demo"})
    assert response.status_code == 202, response.text
    return f"/api/runs/{response.json()['id']}"


def _wait_for(client, path, target):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = _get(client, path)
        if run["status"] == target:
            return run
        if run["status"] in {"succeeded", "failed", "rejected"}:
            pytest.fail(f"Expected {target}, ended in {run['status']}: {run['error']}")
        time.sleep(0.1)
    pytest.fail(f"Timed out waiting for {target}: {run['status']}")


def _pending(client, run_path):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        pending = [
            approval
            for approval in _get(client, f"{run_path}/approvals")
            if approval["status"] == "pending"
        ]
        if pending:
            [approval] = pending
            assert _get(client, run_path)["status"] == "waiting_approval"
            return approval
        run = _get(client, run_path)
        if run["status"] in {"succeeded", "failed", "rejected"}:
            pytest.fail(f"Ended before approval with {run['status']}: {run['error']}")
        time.sleep(0.1)
    pytest.fail("Timed out waiting for a pending approval")


def _decision(client, run_path, approval, approved, reason):
    return client.post(
        f"{run_path}/approvals/{approval['id']}",
        json={"approved": approved, "actor": "QA operator", "reason": reason},
    )


@pytest.mark.integration
def test_demo_converges_and_releases_only_when_approved(monkeypatch, tmp_path):
    database = os.getenv("SDLC_TEST_DATABASE_URL")
    if not database:
        pytest.skip("SDLC_TEST_DATABASE_URL is required for HTTP integration tests")
    graph_id = f"qa-{uuid4().hex}"
    graph_dir = tmp_path / "graphs"
    graph_dir.mkdir()
    (graph_dir / "demo.yaml").write_text(
        _DEMO_GRAPH.read_text().replace("id: sdlc-demo", f"id: {graph_id}", 1)
    )
    monkeypatch.setenv("SDLC_DATABASE_URL", database)
    monkeypatch.setenv("SDLC_GRAPH_DIR", str(graph_dir))
    monkeypatch.setenv("SDLC_WORK_ROOT", str(tmp_path / "work"))
    for name in (
        "SDLC_ENABLE_CODEX",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "LANGFUSE_BASE_URL",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert _get(client, "/api/health") == {"status": "ready"}
        [graph] = _get(client, "/api/graphs")
        assert graph["id"] == graph_id
        assert graph["nodes"]["develop"]["kind"] == "fork"
        assert client.get("/api/graphs/missing").status_code == 404
        assert client.get(f"/api/runs/{uuid4()}").status_code == 404

        path = _start(client, graph_id)
        first_gate = _pending(client, path)
        first_stage = _get(client, f"{path}/artifacts")
        assert all(item["kind"] != "release" for item in first_stage)
        [first_candidate] = first_gate["artifact_ids"]
        assert next(item for item in first_stage if item["id"] == first_candidate)[
            "kind"
        ] == ("release-candidate")

        assert (
            _decision(
                client, path, first_gate, True, "Run first production sample"
            ).status_code
            == 202
        )
        second_gate = _pending(client, path)
        assert second_gate["id"] != first_gate["id"]
        [second_candidate] = second_gate["artifact_ids"]
        assert second_candidate != first_candidate
        [first_release] = [
            artifact
            for artifact in _get(client, f"{path}/artifacts")
            if artifact["kind"] == "release"
        ]
        assert first_release["parent_ids"] == [first_candidate]
        assert first_release["data"]["approval_id"] == first_gate["id"]

        assert (
            _decision(
                client, path, second_gate, True, "Verify updated capacity"
            ).status_code
            == 202
        )
        final = _wait_for(client, path, "succeeded")
        assert final["graph"] == graph
        assert final["result"]["terminal"] == "done"
        assert _get(client, "/api/runs?limit=1")[0]["id"] == final["id"]

        event_path = f"{path}/events"
        events = _get(client, event_path)
        edges = {
            (event["data"]["source"], event["data"]["target"])
            for event in events
            if event["kind"] == "edge.selected"
        }
        assert {
            ("test", "revise_implementation"),
            ("review_join", "revise_design"),
            ("review_join", "revise_security"),
            ("telemetry", "requirements"),
            ("telemetry", "done"),
        } <= edges
        assert _get(client, f"{event_path}?after={events[-2]['id']}") == events[-1:]

        items = _get(client, f"{path}/artifacts")
        by_id = {artifact["id"]: artifact for artifact in items}
        assert all(
            parent_id in by_id and parent_id != artifact["id"]
            for artifact in items
            for parent_id in artifact["parent_ids"]
        )
        requirements = [
            item["data"]["max_items"]
            for item in items
            if item["kind"] == "requirements"
        ]
        assert requirements == [20, 40]
        releases = [item for item in items if item["kind"] == "release"]
        assert [item["parent_ids"] for item in releases] == [
            [first_candidate],
            [second_candidate],
        ]
        assert all(
            item["data"]["commit_sha"]
            == by_id[item["parent_ids"][0]]["data"]["commit_sha"]
            for item in releases
        )
        assert (
            _decision(
                client, path, second_gate, False, "Conflicting decision"
            ).status_code
            == 409
        )

        observation = client.post(
            f"{path}/feedback", json={"metric": "queue.max_items", "value": 55}
        )
        assert observation.status_code == 201, observation.text
        observation = observation.json()
        assert _get(client, f"{path}/feedback") == [observation]

        denied_path = _start(client, graph_id)
        denial_gate = _pending(client, denied_path)
        denied_run = _get(client, denied_path)
        assert denied_run["inputs"]["feedback"][0]["id"] == observation["id"]
        [updated_requirements] = [
            artifact["data"]
            for artifact in _get(client, f"{denied_path}/artifacts")
            if artifact["kind"] == "requirements"
        ]
        assert updated_requirements["max_items"] == 55
        assert updated_requirements["feedback_ids"] == [observation["id"]]

        assert (
            _decision(
                client, denied_path, denial_gate, False, "Decline fixture release"
            ).status_code
            == 202
        )
        declined = _wait_for(client, denied_path, "rejected")
        assert declined["result"]["terminal"] == "rejected"
        assert _get(client, f"{denied_path}/approvals")[0]["status"] == "rejected"
        assert all(
            artifact["kind"] != "release"
            for artifact in _get(client, f"{denied_path}/artifacts")
        )
