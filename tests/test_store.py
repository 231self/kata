"""Schema upgrades for databases created by an earlier release."""

from sdlc_graph.store import RunStore
from sqlalchemy import create_engine, inspect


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
