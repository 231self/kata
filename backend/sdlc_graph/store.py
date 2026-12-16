"""Durable projections and atomic boundaries shared with the DBOS system database."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator):
    """SQLite stores UTC as a datetime without offset metadata."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is not None and dialect.name == "sqlite":
            return value.replace(tzinfo=UTC)
        return value


class DatabaseTimestamp(FunctionElement):
    type = UtcDateTime()
    inherit_cache = True


@compiles(DatabaseTimestamp)
def _timestamp_default(_element, _compiler, **_kwargs):
    return "CURRENT_TIMESTAMP"


@compiles(DatabaseTimestamp, "sqlite")
def _timestamp_sqlite(_element, _compiler, **_kwargs):
    return "STRFTIME('%Y-%m-%d %H:%M:%f', 'now')"


json_column = JSON().with_variant(JSONB(), "postgresql")
metadata = MetaData()
runs = Table(
    "sdlc_runs",
    metadata,
    Column("id", String, primary_key=True),
    Column("graph_id", String, nullable=False),
    Column("graph_name", String, nullable=False),
    Column("graph_version", Integer, nullable=False),
    Column("graph", json_column, nullable=False),
    Column("mode", String, nullable=False),
    Column("status", String, nullable=False),
    Column("inputs", json_column, nullable=False),
    Column("result", json_column),
    Column("error", Text),
    Column("step_count", Integer, nullable=False, server_default="0"),
    Column(
        "created_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
    Column(
        "updated_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
)
events = Table(
    "sdlc_events",
    metadata,
    Column("id", BigInteger().with_variant(Integer(), "sqlite"), primary_key=True),
    Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("event_key", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("node_id", String),
    Column("step_id", String),
    Column("data", json_column, nullable=False),
    Column(
        "created_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
    UniqueConstraint("run_id", "event_key"),
)
artifacts = Table(
    "sdlc_artifacts",
    metadata,
    Column("id", String, primary_key=True),
    Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("node_id", String, nullable=False),
    Column("step_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("name", String, nullable=False),
    Column("data", json_column, nullable=False),
    Column("uri", Text),
    Column("parent_ids", json_column, nullable=False),
    Column(
        "created_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
)
approvals = Table(
    "sdlc_approvals",
    metadata,
    Column("id", String, primary_key=True),
    Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("node_id", String, nullable=False),
    Column("step_id", String, nullable=False),
    Column("workflow_id", String, nullable=False),
    Column("status", String, nullable=False),
    Column("artifact_ids", json_column, nullable=False),
    Column("actor", String),
    Column("reason", Text),
    # Handoff chosen at the feature outcome review: patch, apply or pr.
    Column("handoff", String),
    Column(
        "created_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
    Column("expires_at", UtcDateTime(), nullable=False),
    Column("decided_at", UtcDateTime()),
    UniqueConstraint("run_id", "step_id"),
)
approval_claims = Table(
    "sdlc_approval_claims",
    metadata,
    Column("approval_id", ForeignKey(approvals.c.id), primary_key=True),
    Column("step_id", String, nullable=False),
)
feedback = Table(
    "sdlc_feedback",
    metadata,
    Column("id", String, primary_key=True),
    Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("graph_id", String, nullable=False),
    Column("metric", String, nullable=False),
    Column("value", Float, nullable=False),
    Column("detail", Text, nullable=False),
    Column(
        "created_at", UtcDateTime(), nullable=False, server_default=DatabaseTimestamp()
    ),
)
feature_flows = Table(
    "sdlc_feature_flows",
    metadata,
    Column("id", String, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("graph", json_column, nullable=False),
)
feature_workspaces = Table(
    "sdlc_feature_workspaces",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("checkout", Text, nullable=False, unique=True),
)
Index("sdlc_run_recent", runs.c.created_at.desc(), runs.c.id)
Index("sdlc_event_run_order", events.c.run_id, events.c.id)
Index("sdlc_event_node_count", events.c.run_id, events.c.node_id, events.c.kind)
Index(
    "sdlc_artifact_run_order",
    artifacts.c.run_id,
    artifacts.c.created_at,
    artifacts.c.id,
)
Index("sdlc_approval_run_status", approvals.c.run_id, approvals.c.status)
Index(
    "sdlc_feedback_graph_recent",
    feedback.c.graph_id,
    feedback.c.created_at.desc(),
    feedback.c.id,
)


STOPPING_STATUSES = frozenset({"stopping", "stopped"})
ACTIVE_STATUSES = frozenset({"queued", "running", "needs_decision", "waiting_approval"})
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "rejected", "stopped"})


class RunConflict(Exception):
    """The run is not in a state that allows the requested operation."""


class ApprovalConflict(Exception):
    """The approval is already closed or the submitted decision differs from the stored one."""


def _upsert(conn: Connection, table: Table):
    insert_for_dialect = sqlite_insert if conn.dialect.name == "sqlite" else pg_insert
    return insert_for_dialect(table)


def _clock(conn: Connection) -> datetime:
    if conn.dialect.name == "sqlite":
        return datetime.now(UTC)
    return conn.execute(select(func.clock_timestamp())).scalar_one()


def _configure_sqlite_connection(dbapi_conn, _record) -> None:
    # Match DBOS's transaction mode and allow concurrent readers through WAL.
    dbapi_conn.isolation_level = "IMMEDIATE"
    dbapi_conn.execute("PRAGMA busy_timeout=30000")
    dbapi_conn.execute("PRAGMA foreign_keys=ON")


def _event(
    conn: Connection,
    run_id: str,
    event_key: str,
    kind: str,
    *,
    node_id: str | None = None,
    step_id: str | None = None,
    data: dict | None = None,
) -> None:
    conn.execute(
        _upsert(conn, events)
        .values(
            run_id=run_id,
            event_key=event_key,
            kind=kind,
            node_id=node_id,
            step_id=step_id,
            data=data or {},
        )
        .on_conflict_do_nothing(index_elements=[events.c.run_id, events.c.event_key])
    )


def _touch(conn: Connection, run_id: str, **values: Any) -> None:
    conn.execute(
        update(runs)
        .where(runs.c.id == run_id)
        .values(updated_at=DatabaseTimestamp(), **values)
    )


def _lock_run(conn: Connection, run_id: str) -> Any:
    return conn.execute(
        select(runs.c.step_count, runs.c.status)
        .where(runs.c.id == run_id)
        .with_for_update()
    ).one()


def _delete_run_rows(conn: Connection, run_ids: list[str]) -> None:
    if not run_ids:
        return
    approval_ids = select(approvals.c.id).where(approvals.c.run_id.in_(run_ids))
    conn.execute(
        delete(approval_claims).where(
            approval_claims.c.approval_id.in_(approval_ids)
        )
    )
    for table in (approvals, feedback, artifacts, events):
        conn.execute(delete(table).where(table.c.run_id.in_(run_ids)))
    conn.execute(delete(runs).where(runs.c.id.in_(run_ids)))


def _public_table_columns(table: Table, private: str) -> Iterable[Any]:
    return (column for column in table.c if column.name != private)


def _ensure_column(conn: Connection, table: str, column: str, ddl: str) -> None:
    """Add a column that the current schema defines but an existing database lacks."""
    if conn.dialect.name == "sqlite":
        rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
        existing = {row[1] for row in rows}
    else:
        existing = set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = :table"
                ),
                {"table": table},
            ).scalars()
        )
    if column not in existing:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


class RunStore:
    def __init__(self, database_url: str | URL):
        url = make_url(database_url)
        self.is_sqlite = url.get_backend_name() == "sqlite"
        if self.is_sqlite:
            if (
                not url.database
                or url.database == ":memory:"
                or url.query.get("mode") == "memory"
            ):
                raise ValueError(
                    "The durable runtime requires a file-backed SQLite database."
                )
            self.engine = create_engine(url)
            event.listen(self.engine, "connect", _configure_sqlite_connection)
        elif url.get_backend_name() == "postgresql":
            self.engine = create_engine(
                url.set(drivername="postgresql+psycopg"), pool_pre_ping=True
            )
        else:
            raise ValueError(
                "The graph runtime requires a SQLite or PostgreSQL database URL."
            )

    @contextmanager
    def _write(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            if self.is_sqlite:
                # BEGIN before any reads. SQLite does not implement SELECT FOR UPDATE.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            yield conn

    def initialize(self) -> None:
        if self.is_sqlite:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one()
        with self._write() as conn:
            if not self.is_sqlite:
                conn.execute(text("SELECT pg_advisory_xact_lock(612009834672997908)"))
            metadata.create_all(conn)
            _ensure_column(conn, "sdlc_approvals", "handoff", "TEXT")

    def close(self) -> None:
        self.engine.dispose()

    def ready(self) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT 1")).scalar_one() == 1

    def list_feature_flows(self) -> list[dict]:
        latest = (
            select(
                feature_flows.c.id, func.max(feature_flows.c.version).label("version")
            )
            .group_by(feature_flows.c.id)
            .subquery()
        )
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    select(feature_flows.c.graph)
                    .join(
                        latest,
                        (latest.c.id == feature_flows.c.id)
                        & (latest.c.version == feature_flows.c.version),
                    )
                    .order_by(feature_flows.c.id)
                ).scalars()
            )

    def get_feature_flow(self, flow_id: str) -> dict | None:
        with self.engine.connect() as conn:
            return conn.execute(
                select(feature_flows.c.graph)
                .where(feature_flows.c.id == flow_id)
                .order_by(feature_flows.c.version.desc())
                .limit(1)
            ).scalar_one_or_none()

    def save_feature_flow(self, graph: dict) -> bool:
        with self._write() as conn:
            inserted = conn.execute(
                _upsert(conn, feature_flows)
                .values(id=graph["id"], version=graph["version"], graph=graph)
                .on_conflict_do_nothing()
                .returning(feature_flows.c.id)
            ).scalar_one_or_none()
            return inserted is not None

    def list_feature_workspaces(self) -> list[dict]:
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    select(feature_workspaces).order_by(feature_workspaces.c.name)
                ).mappings()
            ]

    def create_feature_workspace(self, *, name: str, checkout: str) -> dict:
        with self._write() as conn:
            created = (
                conn.execute(
                    _upsert(conn, feature_workspaces)
                    .values(id=f"workspace-{uuid4().hex}", name=name, checkout=checkout)
                    .on_conflict_do_nothing(
                        index_elements=[feature_workspaces.c.checkout]
                    )
                    .returning(feature_workspaces)
                )
                .mappings()
                .one_or_none()
            )
            existing = (
                created
                if created is not None
                else conn.execute(
                    select(feature_workspaces).where(
                        feature_workspaces.c.checkout == checkout
                    )
                )
                .mappings()
                .one()
            )
            return dict(existing)

    def create_run(
        self,
        run_id: str,
        graph: dict,
        mode: str,
        inputs: dict,
        enqueue: Callable[[Connection, dict], None],
    ) -> None:
        with self._write() as conn:
            recent = conn.execute(
                select(feedback)
                .where(feedback.c.graph_id == graph["id"])
                .order_by(feedback.c.created_at.desc(), feedback.c.id)
                .limit(20)
            ).mappings()
            snapshot = [
                {**item, "created_at": item["created_at"].isoformat()}
                for item in recent
            ]
            run_inputs = {**inputs, "feedback": snapshot}
            created = conn.execute(
                _upsert(conn, runs)
                .values(
                    id=run_id,
                    graph_id=graph["id"],
                    graph_name=graph["name"],
                    graph_version=graph["version"],
                    graph=graph,
                    mode=mode,
                    status="queued",
                    inputs=run_inputs,
                )
                .on_conflict_do_nothing(index_elements=[runs.c.id])
                .returning(runs.c.id)
            ).scalar_one_or_none()
            if created is None:
                return
            _event(conn, run_id, "run.queued", "run.queued")
            enqueue(conn, run_inputs)

    def get_run(self, run_id: str) -> dict | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(runs).where(runs.c.id == run_id))
                .mappings()
                .one_or_none()
            )
            return dict(row) if row else None

    def stop_requested(self, run_id: str) -> bool:
        with self.engine.connect() as conn:
            status = conn.execute(
                select(runs.c.status).where(runs.c.id == run_id)
            ).scalar_one()
            return status in STOPPING_STATUSES

    def stop_run(
        self, run_id: str, notify: Callable[[Connection, str, str], None]
    ) -> str:
        with self._write() as conn:
            status = conn.execute(
                select(runs.c.status).where(runs.c.id == run_id).with_for_update()
            ).scalar_one_or_none()
            if status is None:
                raise KeyError(run_id)
            if status in STOPPING_STATUSES:
                return status
            if status not in ACTIVE_STATUSES:
                raise RunConflict("Only an active run can be stopped.")
            _touch(conn, run_id, status="stopping")
            _event(conn, run_id, "run.stop_requested", "run.stop_requested")
            pending = conn.execute(
                update(approvals)
                .where(approvals.c.run_id == run_id, approvals.c.status == "pending")
                .values(
                    status="cancelled",
                    reason="Run stopped by the operator.",
                    decided_at=DatabaseTimestamp(),
                )
                .returning(
                    approvals.c.id,
                    approvals.c.workflow_id,
                    approvals.c.node_id,
                    approvals.c.step_id,
                )
            ).all()
            for approval in pending:
                _event(
                    conn,
                    run_id,
                    f"{approval.step_id}:approval.cancelled",
                    "approval.cancelled",
                    node_id=approval.node_id,
                    step_id=approval.step_id,
                    data={"approval_id": approval.id},
                )
                notify(conn, approval.workflow_id, approval.id)
            return "stopping"

    def discard_changes(self, run_id: str, cleanup: Callable[[str], None]) -> None:
        with self._write() as conn:
            row = conn.execute(
                select(runs.c.status, runs.c.mode)
                .where(runs.c.id == run_id)
                .with_for_update()
            ).one_or_none()
            if row is None:
                raise KeyError(run_id)
            if row.status != "stopped":
                raise RunConflict(
                    "Wait for the run to stop before deleting its changes."
                )
            if (
                conn.execute(
                    select(events.c.id).where(
                        events.c.run_id == run_id,
                        events.c.event_key == "run.changes_discarded",
                    )
                ).scalar_one_or_none()
                is not None
            ):
                return
            cleanup(row.mode)
            _touch(conn, run_id)
            _event(conn, run_id, "run.changes_discarded", "run.changes_discarded")

    def delete_run(self, run_id: str) -> None:
        with self._write() as conn:
            status = conn.execute(
                select(runs.c.status).where(runs.c.id == run_id).with_for_update()
            ).scalar_one_or_none()
            if status is None:
                raise KeyError(run_id)
            if status not in TERMINAL_STATUSES:
                raise RunConflict("Only a finished run can be deleted from history.")
            _delete_run_rows(conn, [run_id])

    def delete_run_history(
        self, *, ids: Iterable[str] | None = None, all_runs: bool = False
    ) -> dict[str, list]:
        """Delete finished runs and their stored history rows.

        Active runs are skipped when deleting all runs, and reported as skipped
        when requested by id. Feature worktrees and external files are untouched.
        """
        with self._write() as conn:
            if all_runs:
                rows = conn.execute(
                    select(runs.c.id, runs.c.status)
                    .order_by(runs.c.created_at)
                    .with_for_update()
                ).all()
                missing: list[str] = []
            else:
                wanted = list(dict.fromkeys(ids or []))
                rows = (
                    conn.execute(
                        select(runs.c.id, runs.c.status)
                        .where(runs.c.id.in_(wanted))
                        .with_for_update()
                    ).all()
                    if wanted
                    else []
                )
                found = {row.id for row in rows}
                missing = [run_id for run_id in wanted if run_id not in found]
            deleted: list[str] = []
            skipped: list[dict[str, str]] = [
                {"id": run_id, "reason": "Unknown run"} for run_id in missing
            ]
            for row in rows:
                if row.status not in TERMINAL_STATUSES:
                    skipped.append(
                        {"id": row.id, "reason": "Run is still active."}
                    )
                else:
                    deleted.append(row.id)
            for start in range(0, len(deleted), 200):
                _delete_run_rows(conn, deleted[start : start + 200])
            return {"deleted": deleted, "skipped": skipped}

    def list_runs(self, limit: int = 50) -> list[dict]:
        columns = _public_table_columns(runs, "graph")
        query = (
            select(*columns).order_by(runs.c.created_at.desc(), runs.c.id).limit(limit)
        )
        return self._list(query)

    def list_run_history(self, limit: int = 100) -> list[dict]:
        """Recent runs with their approvals and artifact counts for history views."""
        columns = _public_table_columns(runs, "graph")
        with self.engine.connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    select(*columns)
                    .order_by(runs.c.created_at.desc(), runs.c.id)
                    .limit(limit)
                ).mappings()
            ]
            if not rows:
                return []
            ids = [row["id"] for row in rows]
            approval_columns = _public_table_columns(approvals, "workflow_id")
            grouped: dict[str, list[dict]] = {}
            for row in conn.execute(
                select(*approval_columns)
                .where(approvals.c.run_id.in_(ids))
                .order_by(approvals.c.created_at, approvals.c.id)
            ).mappings():
                item = dict(row)
                grouped.setdefault(item.pop("run_id"), []).append(item)
            counts = dict(
                conn.execute(
                    select(artifacts.c.run_id, func.count())
                    .where(artifacts.c.run_id.in_(ids))
                    .group_by(artifacts.c.run_id)
                ).all()
            )
        for row in rows:
            row.pop("result", None)
            row["approvals"] = grouped.get(row["id"], [])
            row["artifact_count"] = counts.get(row["id"], 0)
        return rows

    def get_events(self, run_id: str) -> list[dict]:
        columns = _public_table_columns(events, "event_key")
        return self._list(
            select(*columns).where(events.c.run_id == run_id).order_by(events.c.id)
        )

    def get_artifacts(self, run_id: str) -> list[dict]:
        return self._list(
            select(artifacts)
            .where(artifacts.c.run_id == run_id)
            .order_by(artifacts.c.created_at, artifacts.c.id)
        )

    def list_approvals(self, run_id: str) -> list[dict]:
        columns = _public_table_columns(approvals, "workflow_id")
        return self._list(
            select(*columns)
            .where(approvals.c.run_id == run_id)
            .order_by(approvals.c.created_at, approvals.c.id)
        )

    def add_feedback(
        self, run_id: str, *, metric: str, value: float, detail: str = ""
    ) -> dict:
        with self._write() as conn:
            graph_id = conn.execute(
                select(runs.c.graph_id).where(runs.c.id == run_id)
            ).scalar_one_or_none()
            if graph_id is None:
                raise KeyError(run_id)
            return dict(
                conn.execute(
                    insert(feedback)
                    .values(
                        id=str(uuid4()),
                        run_id=run_id,
                        graph_id=graph_id,
                        metric=metric,
                        value=value,
                        detail=detail,
                    )
                    .returning(feedback)
                )
                .mappings()
                .one()
            )

    def list_feedback(self, run_id: str) -> list[dict]:
        return self._list(
            select(feedback)
            .where(feedback.c.run_id == run_id)
            .order_by(feedback.c.created_at.desc(), feedback.c.id)
        )

    def started(self, run_id: str) -> None:
        with self._write() as conn:
            conn.execute(
                update(runs)
                .where(runs.c.id == run_id, runs.c.status == "queued")
                .values(status="running", updated_at=DatabaseTimestamp())
            )
            _event(conn, run_id, "run.started", "run.started")

    def reserve_step(
        self,
        run_id: str,
        node_id: str,
        step_id: str,
        limit: int,
        scope: str,
        max_visits: int | None,
    ) -> str | None:
        with self._write() as conn:
            run = _lock_run(conn, run_id)
            if run.status in STOPPING_STATUSES:
                return "Run stopped by the operator."
            key = f"{step_id}:started"
            already_recorded = conn.execute(
                select(events.c.id).where(
                    events.c.run_id == run_id, events.c.event_key == key
                )
            ).scalar_one_or_none()
            if already_recorded is not None:
                return None
            if run.step_count >= limit:
                return f"Run step budget of {limit} exhausted."
            visits = conn.execute(
                select(func.count())
                .select_from(events)
                .where(
                    events.c.run_id == run_id,
                    events.c.node_id == node_id,
                    events.c.kind == "node.started",
                )
            ).scalar_one()
            if max_visits is not None and visits >= max_visits:
                return f"Node {node_id} exhausted its visit budget of {max_visits}."
            _touch(conn, run_id, step_count=run.step_count + 1)
            _event(
                conn,
                run_id,
                key,
                "node.started",
                node_id=node_id,
                step_id=step_id,
                data={"scope": scope, "visit": visits + 1},
            )
            return None

    def node_result(
        self, run_id: str, node_id: str, step_id: str, output: dict, drafts: list[dict]
    ) -> None:
        with self._write() as conn:
            _touch(conn, run_id)
            if drafts:
                conn.execute(
                    _upsert(conn, artifacts).on_conflict_do_nothing(
                        index_elements=[artifacts.c.id]
                    ),
                    drafts,
                )
            _event(
                conn,
                run_id,
                f"{step_id}:completed",
                "node.completed",
                node_id=node_id,
                step_id=step_id,
                data=output,
            )

    def record_event(
        self,
        run_id: str,
        event_key: str,
        kind: str,
        node_id: str | None,
        step_id: str | None,
        data: dict,
    ) -> None:
        with self._write() as conn:
            _touch(conn, run_id)
            _event(
                conn,
                run_id,
                event_key,
                kind,
                node_id=node_id,
                step_id=step_id,
                data=data,
            )

    def request_approval(
        self,
        run_id: str,
        approval_id: str,
        node_id: str,
        step_id: str,
        workflow_id: str,
        artifact_ids: list[str],
        timeout_seconds: float,
    ) -> bool:
        with self._write() as conn:
            if _lock_run(conn, run_id).status in STOPPING_STATUSES:
                return False
            expires_at = _clock(conn) + timedelta(seconds=timeout_seconds)
            created = conn.execute(
                _upsert(conn, approvals)
                .values(
                    id=approval_id,
                    run_id=run_id,
                    node_id=node_id,
                    step_id=step_id,
                    workflow_id=workflow_id,
                    status="pending",
                    artifact_ids=artifact_ids,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing(index_elements=[approvals.c.id])
                .returning(approvals.c.id)
            ).scalar_one_or_none()
            if created is not None:
                _touch(
                    conn,
                    run_id,
                    status="needs_decision"
                    if node_id == "needs_decision"
                    else "waiting_approval",
                )
                _event(
                    conn,
                    run_id,
                    f"{step_id}:approval.requested",
                    "approval.requested",
                    node_id=node_id,
                    step_id=step_id,
                    data={"approval_id": approval_id, "artifact_ids": artifact_ids},
                )
            return True

    def claim_approval(
        self,
        run_id: str,
        approval_id: str,
        node_id: str,
        step_id: str,
        frontier: list[str],
    ) -> bool:
        with self._write() as conn:
            if _lock_run(conn, run_id).status in STOPPING_STATUSES:
                return False
            approved_frontier = conn.execute(
                select(approvals.c.artifact_ids).where(
                    approvals.c.id == approval_id,
                    approvals.c.run_id == run_id,
                    approvals.c.node_id == node_id,
                    approvals.c.status.in_(
                        ("approved", "rejected")
                        if node_id == "needs_decision"
                        else ("approved",)
                    ),
                )
            ).scalar_one_or_none()
            if not frontier or approved_frontier != frontier:
                return False
            conn.execute(
                _upsert(conn, approval_claims)
                .values(approval_id=approval_id, step_id=step_id)
                .on_conflict_do_nothing(index_elements=[approval_claims.c.approval_id])
            )
            claimant = conn.execute(
                select(approval_claims.c.step_id).where(
                    approval_claims.c.approval_id == approval_id
                )
            ).scalar_one()
            return claimant == step_id

    def approval_seconds_remaining(self, approval_id: str) -> float:
        with self.engine.connect() as conn:
            expires_at = conn.execute(
                select(approvals.c.expires_at).where(approvals.c.id == approval_id)
            ).scalar_one()
            return max(0.0, (expires_at - _clock(conn)).total_seconds())

    def decide_approval(
        self,
        run_id: str,
        approval_id: str,
        message: dict,
        notify: Callable[[Connection, str, dict], None],
    ) -> None:
        with self._write() as conn:
            run_status = conn.execute(
                select(runs.c.status).where(runs.c.id == run_id).with_for_update()
            ).scalar_one_or_none()
            if run_status is None:
                raise KeyError(run_id)
            approval = (
                conn.execute(
                    select(approvals).where(
                        approvals.c.id == approval_id, approvals.c.run_id == run_id
                    )
                )
                .mappings()
                .one_or_none()
            )
            if approval is None:
                raise KeyError(approval_id)
            status = "approved" if message["approved"] else "rejected"
            if (
                approval["status"] == status
                and approval["actor"] == message["actor"]
                and approval["reason"] == message["reason"]
                and approval["handoff"] == message.get("handoff")
            ):
                return
            now = _clock(conn)
            if (
                approval["status"] != "pending"
                or run_status not in {"running", "needs_decision", "waiting_approval"}
                or now >= approval["expires_at"]
            ):
                raise ApprovalConflict("The approval is no longer pending.")
            conn.execute(
                update(approvals)
                .where(approvals.c.id == approval_id)
                .values(
                    status=status,
                    actor=message["actor"],
                    reason=message["reason"],
                    handoff=message.get("handoff"),
                    decided_at=now,
                )
            )
            notify(conn, approval["workflow_id"], message)

    def close_approval(self, run_id: str, approval_id: str) -> dict:
        with self._write() as conn:
            run = _lock_run(conn, run_id)
            approval = (
                conn.execute(select(approvals).where(approvals.c.id == approval_id))
                .mappings()
                .one()
            )
            status = approval["status"]
            if status == "pending":
                status = "expired"
                conn.execute(
                    update(approvals)
                    .where(approvals.c.id == approval_id)
                    .values(status=status, decided_at=DatabaseTimestamp())
                )
            pending = (
                conn.execute(
                    select(approvals.c.node_id).where(
                        approvals.c.run_id == run_id, approvals.c.status == "pending"
                    )
                )
                .scalars()
                .all()
            )
            next_status = (
                "needs_decision"
                if "needs_decision" in pending
                else "waiting_approval"
                if pending
                else "running"
            )
            if run.status not in STOPPING_STATUSES:
                _touch(conn, run_id, status=next_status)
            output = {
                "approval_id": approval_id,
                "approved": status == "approved",
                "status": status,
                "artifact_ids": approval["artifact_ids"],
                "actor": approval["actor"],
                "reason": approval["reason"],
                "handoff": approval["handoff"],
            }
            kind = f"approval.{status}"
            _event(
                conn,
                run_id,
                f"{approval['step_id']}:{kind}",
                kind,
                node_id=approval["node_id"],
                step_id=approval["step_id"],
                data=output,
            )
            return output

    def finish(self, run_id: str, status: str, result: dict, error: str | None) -> str:
        with self._write() as conn:
            run = _lock_run(conn, run_id)
            if run.status == "stopped":
                return "stopped"
            if run.status == "stopping":
                status, error = "stopped", None
                result = {**result, "status": status}
            _touch(conn, run_id, status=status, result=result, error=error)
            pending = conn.execute(
                update(approvals)
                .where(approvals.c.run_id == run_id, approvals.c.status == "pending")
                .values(
                    status="expired",
                    decided_at=DatabaseTimestamp(),
                    reason="Run finished before decision.",
                )
                .returning(approvals.c.id, approvals.c.node_id, approvals.c.step_id)
            )
            for approval in pending:
                _event(
                    conn,
                    run_id,
                    f"{approval.step_id}:approval.expired",
                    "approval.expired",
                    node_id=approval.node_id,
                    step_id=approval.step_id,
                    data={"approval_id": approval.id},
                )
            _event(
                conn,
                run_id,
                "run.finished",
                "run.finished",
                data={"status": status, "error": error},
            )
            return status

    def _list(self, query: Any) -> list[dict]:
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]
