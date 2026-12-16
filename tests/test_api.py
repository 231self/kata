"""Exercise the real demo through the HTTP boundary and durable projections."""

import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sdlc_graph.api import app
from sdlc_graph.planner import PLANNER_INPUT

_DEMO_GRAPH = Path(__file__).resolve().parents[1] / "workflows" / "demo.yaml"


def test_request_validation(monkeypatch):
    monkeypatch.delenv("SDLC_ENABLE_CODEX", raising=False)
    monkeypatch.delenv("SDLC_OMLX_BASE_URL", raising=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    try:
        assert (
            client.get("/api/config", headers={"Host": "foreign.example"}).status_code
            == 400
        )
        assert client.get("/api/config").json() == {
            "modes": ["demo"],
            "planners": ["deterministic"],
        }
        assert (
            client.post(
                "/api/runs", json={"graph_id": "fixture", "planner": "magenticbrain"}
            ).status_code
            == 409
        )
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
            {"graph_id": "fixture", "inputs": {PLANNER_INPUT: {"model": "foreign"}}},
            {"graph_id": "fixture", "planner": "unknown"},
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


def test_planner_selection_uses_operator_model_only(monkeypatch):
    from sdlc_graph import runtime
    from sdlc_graph.graph import load_graph

    graph = load_graph(_DEMO_GRAPH)
    captured = []

    def start_run(_graph, *, mode, inputs):
        captured.append((mode, inputs))
        return "fake-run"

    monkeypatch.setattr(runtime, "get_graph", lambda _id: graph)
    monkeypatch.setattr(runtime, "start_run", start_run)
    monkeypatch.setenv("SDLC_OMLX_BASE_URL", "http://127.0.0.1:1234/v1")
    monkeypatch.setenv("SDLC_OMLX_MODEL", "MagenticBrain-test")
    monkeypatch.setenv("SDLC_OMLX_API_KEY", "example-local-auth")
    with closing(TestClient(app, base_url="http://127.0.0.1")) as client:
        assert client.get("/api/config").json()["planners"] == [
            "deterministic",
            "magenticbrain",
        ]
        assert client.post("/api/runs", json={"graph_id": graph.id}).status_code == 202
        assert (
            client.post(
                "/api/runs", json={"graph_id": graph.id, "planner": "magenticbrain"}
            ).status_code
            == 202
        )
        monkeypatch.setenv("SDLC_OMLX_BASE_URL", "file:///example/v1")
        assert (
            client.post(
                "/api/runs", json={"graph_id": graph.id, "planner": "magenticbrain"}
            ).status_code
            == 503
        )
    assert captured == [
        ("demo", {}),
        ("demo", {PLANNER_INPUT: {"model": "MagenticBrain-test"}}),
    ]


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
def test_demo_converges_and_releases_only_when_approved(
    monkeypatch, tmp_path, database_url
):
    graph_id = f"qa-{uuid4().hex}"
    graph_dir = tmp_path / "graphs"
    graph_dir.mkdir()
    (graph_dir / "demo.yaml").write_text(
        _DEMO_GRAPH.read_text().replace("id: sdlc-demo", f"id: {graph_id}", 1)
    )
    monkeypatch.setenv("SDLC_DATABASE_URL", database_url)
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


def test_run_history_reports_feature_context_and_lineage(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from sdlc_graph import api as api_module
    from sdlc_graph import runtime

    created = datetime(2026, 12, 14, 22, 24, tzinfo=UTC)
    row = {
        "id": "d56cf3d9-4262-5b6a-bd17-f36f4a41a66f",
        "graph_id": "feature-bootstrap",
        "graph_name": "Feature continuation from Independent review",
        "graph_version": 2,
        "mode": "feature",
        "status": "succeeded",
        "step_count": 12,
        "created_at": created,
        "updated_at": created,
        "error": None,
        "inputs": {
            "_sdlc_feature": {
                "project": "workspace-stratus",
                "spec": {
                    "title": "build-stratus-edge-suite",
                    "brief": "Deliver the selected requirements.",
                    "acceptance": ["AC-01", "AC-02"],
                },
                "runner": "pi",
                "base_sha": "56191bbf" + "0" * 32,
                "node_models": {"repair": {"model": "provider/model", "effort": None}},
                "openspec_source": {
                    "change": "build-stratus-edge-suite",
                    "digest": "abc",
                    "requirements": [1],
                },
                "proceed": {
                    "source_run": "cc77df83-cf21-5d91-b37c-1e7e25e70013",
                    "candidate": "3e737efe",
                },
            }
        },
        "approvals": [
            {
                "id": "approval-1",
                "node_id": "outcome_review",
                "status": "approved",
                "actor": "Ada",
                "reason": "Green",
                "handoff": "apply",
                "created_at": created,
                "decided_at": created,
            }
        ],
        "artifact_count": 39,
    }

    class Store:
        def list_run_history(self, limit: int):
            assert limit == 5
            return [row]

    monkeypatch.setattr(runtime, "get_store", lambda: Store())
    monkeypatch.setattr(
        api_module,
        "projects",
        lambda: {"workspace-stratus": SimpleNamespace(name="Stratus")},
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    try:
        assert client.get("/api/runs/history?limit=0").status_code == 422
        response = client.get("/api/runs/history?limit=5")
    finally:
        client.close()
    assert response.status_code == 200
    [entry] = response.json()
    assert entry["id"] == row["id"]
    assert entry["project"] == {"id": "workspace-stratus", "name": "Stratus"}
    assert entry["title"] == "build-stratus-edge-suite"
    assert entry["runner"] == "pi"
    assert entry["node_models"] == {"repair": {"model": "provider/model", "effort": None}}
    assert entry["base_sha"].startswith("56191bbf")
    assert entry["acceptance_count"] == 2
    assert entry["openspec_change"] == "build-stratus-edge-suite"
    assert entry["lineage"] == {
        "kind": "proceed",
        "source_run": "cc77df83-cf21-5d91-b37c-1e7e25e70013",
    }
    assert entry["handoff"] == "apply"
    assert entry["artifact_count"] == 39
    assert entry["approvals"][0]["actor"] == "Ada"
    assert entry["approvals"][0]["handoff"] == "apply"
    assert "inputs" not in entry


def test_delete_run_history_endpoints(monkeypatch):
    from sdlc_graph import api as api_module
    from sdlc_graph import runtime

    missing = "00000000-0000-4000-8000-000000000001"
    active = "00000000-0000-4000-8000-000000000002"
    finished = "00000000-0000-4000-8000-000000000003"
    selected = "00000000-0000-4000-8000-000000000004"
    calls = []

    class Store:
        def delete_run(self, run_id):
            calls.append(("single", run_id))
            if run_id == missing:
                raise KeyError(run_id)
            if run_id == active:
                raise runtime.RunConflict(
                    "Only a finished run can be deleted from history."
                )

        def delete_run_history(self, *, ids, all_runs):
            calls.append(("bulk", ids, all_runs))
            if all_runs:
                return {"deleted": [finished], "skipped": [{"id": active, "reason": "Run is still active."}]}
            return {"deleted": ids, "skipped": []}

    monkeypatch.setattr(runtime, "get_store", lambda: Store())
    client = TestClient(api_module.app, base_url="http://127.0.0.1")
    try:
        assert client.delete(f"/api/runs/{missing}").status_code == 404
        assert client.delete(f"/api/runs/{active}").status_code == 409
        assert client.delete(f"/api/runs/{finished}").json() == {"deleted": [finished]}
        assert client.post("/api/runs/delete", json={"all": True}).json() == {
            "deleted": [finished],
            "skipped": [{"id": active, "reason": "Run is still active."}],
        }
        assert client.post("/api/runs/delete", json={"ids": [selected]}).json() == {
            "deleted": [selected],
            "skipped": [],
        }
        assert client.post("/api/runs/delete", json={}).status_code == 422
        assert client.post("/api/runs/delete", json={"all": True, "ids": [finished]}).status_code == 422
    finally:
        client.close()
    assert calls == [
        ("single", missing),
        ("single", active),
        ("single", finished),
        ("bulk", None, True),
        ("bulk", [selected], False),
    ]
