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
