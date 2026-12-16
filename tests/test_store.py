"""Schema upgrades, projections, and history deletion."""

import pytest
from sdlc_graph.store import RunStore
from sqlalchemy import create_engine, inspect, select


def test_initialize_adds_the_approval_handoff_column(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as conn:
        # An approvals table from before outcome handoff selections existed.
        conn.exec_driver_sql(
            """
            CREATE TABLE sdlc_approvals (
                id VARCHAR NOT NULL,
                run_id VARCHAR NOT NULL,
                node_id VARCHAR NOT NULL,
                step_id VARCHAR NOT NULL,
                workflow_id VARCHAR NOT NULL,
                status VARCHAR NOT NULL,
                artifact_ids JSON NOT NULL,
                actor VARCHAR,
                reason TEXT,
                created_at DATETIME NOT NULL,
                expires_at DATETIME NOT NULL,
                decided_at DATETIME,
                PRIMARY KEY (id)
            )
            """
        )
    engine.dispose()

    store = RunStore(f"sqlite:///{database}")
    try:
        store.initialize()
        store.initialize()
        columns = {
            column["name"]
            for column in inspect(store.engine).get_columns("sdlc_approvals")
        }
        assert "handoff" in columns
    finally:
        store.close()


def test_list_run_history_groups_approvals_and_artifact_counts(tmp_path):
    from sdlc_graph.store import artifacts

    store = RunStore(f"sqlite:///{tmp_path / 'history.sqlite3'}")
    store.initialize()
    try:
        graph = {"id": "feature-bootstrap", "name": "Feature delivery", "version": 2}
        store.create_run("run-1", graph, "feature", {}, lambda conn, inputs: None)
        assert store.request_approval(
            "run-1", "approval-1", "outcome_review", "outcome_review-1", "workflow-1", [], 60
        )
        store.decide_approval(
            "run-1",
            "approval-1",
            {"approved": True, "actor": "Ada", "reason": "Verified", "handoff": "commit"},
            lambda conn, workflow_id, message: None,
        )
        with store.engine.begin() as conn:
            conn.execute(
                artifacts.insert().values(
                    id="artifact-1",
                    run_id="run-1",
                    node_id="package",
                    step_id="package-1",
                    kind="feature-outcome",
                    name="Feature outcome accepted",
                    data={},
                    uri=None,
                    parent_ids=[],
                )
            )

        [entry] = store.list_run_history()
        assert entry["id"] == "run-1"
        assert entry["artifact_count"] == 1
        assert "result" not in entry
        assert "inputs" in entry
        [approval] = entry["approvals"]
        assert approval["status"] == "approved"
        assert approval["actor"] == "Ada"
        assert approval["handoff"] == "commit"
        assert "workflow_id" not in approval
    finally:
        store.close()


def test_delete_run_history_removes_only_finished_runs_and_children(tmp_path):
    from sdlc_graph.store import (
        RunConflict,
        approval_claims,
        approvals,
        artifacts,
        events,
        feedback,
        runs,
    )

    store = RunStore(f"sqlite:///{tmp_path / 'delete-history.sqlite3'}")
    store.initialize()
    try:
        graph = {"id": "feature-bootstrap", "name": "Feature delivery", "version": 2}
        for run_id in ("done-1", "done-2", "active"):
            store.create_run(run_id, graph, "feature", {}, lambda conn, inputs: None)
        assert store.request_approval(
            "done-1",
            "approval-1",
            "outcome_review",
            "outcome_review-1",
            "workflow-1",
            ["artifact-1"],
            60,
        )
        store.decide_approval(
            "done-1",
            "approval-1",
            {"approved": True, "actor": "Ada", "reason": "Verified", "handoff": "patch"},
            lambda conn, workflow_id, message: None,
        )
        assert store.claim_approval(
            "done-1", "approval-1", "outcome_review", "outcome_review-1", ["artifact-1"]
        )
        with store.engine.begin() as conn:
            conn.execute(
                artifacts.insert().values(
                    id="artifact-1",
                    run_id="done-1",
                    node_id="package",
                    step_id="package-1",
                    kind="feature-outcome",
                    name="Feature outcome accepted",
                    data={},
                    uri=None,
                    parent_ids=[],
                )
            )
        store.add_feedback("done-1", metric="queue.max_items", value=64)
        store.finish("done-1", "succeeded", {}, None)
        store.finish("done-2", "failed", {}, "failed")
        store.started("active")

        with pytest.raises(RunConflict):
            store.delete_run("active")

        result = store.delete_run_history(all_runs=True)
        assert set(result["deleted"]) == {"done-1", "done-2"}
        assert result["skipped"] == [{"id": "active", "reason": "Run is still active."}]
        assert [row["id"] for row in store.list_run_history()] == ["active"]
        with store.engine.connect() as conn:
            for table in (approval_claims, approvals, artifacts, feedback):
                assert conn.execute(select(table)).all() == []
            assert conn.execute(
                select(events.c.run_id).where(events.c.run_id.in_(["done-1", "done-2"]))
            ).all() == []
            assert conn.execute(
                select(runs.c.id).where(runs.c.id.in_(["done-1", "done-2"]))
            ).all() == []
    finally:
        store.close()


def test_delete_run_reports_missing_and_selected_ids(tmp_path):
    from sdlc_graph.store import RunConflict

    store = RunStore(f"sqlite:///{tmp_path / 'delete-selected.sqlite3'}")
    store.initialize()
    try:
        graph = {"id": "sdlc-demo", "name": "Demo", "version": 1}
        store.create_run("first", graph, "demo", {}, lambda conn, inputs: None)
        store.create_run("second", graph, "demo", {}, lambda conn, inputs: None)
        store.finish("first", "succeeded", {}, None)
        store.finish("second", "rejected", {}, None)
        result = store.delete_run_history(ids=["first", "missing"])
        assert result["deleted"] == ["first"]
        assert result["skipped"] == [{"id": "missing", "reason": "Unknown run"}]
        assert [row["id"] for row in store.list_run_history()] == ["second"]
        store.delete_run("second")
        assert store.list_run_history() == []
        with pytest.raises(KeyError):
            store.delete_run("second")
        store.create_run("active", graph, "demo", {}, lambda conn, inputs: None)
        with pytest.raises(RunConflict):
            store.delete_run("active")
    finally:
        store.close()
