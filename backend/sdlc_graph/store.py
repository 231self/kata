"""PostgreSQL projections and atomic boundaries shared with the DBOS system database."""

from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import (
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
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, make_url

metadata = MetaData()
runs = Table(
    "sdlc_runs",
    metadata,
    Column("id", String, primary_key=True),
    Column("graph_id", String, nullable=False),
    Column("graph_name", String, nullable=False),
    Column("graph_version", Integer, nullable=False),
    Column("graph", JSONB, nullable=False),
    Column("mode", String, nullable=False),
    Column("status", String, nullable=False),
    Column("inputs", JSONB, nullable=False),
    Column("result", JSONB),
    Column("error", Text),
    Column("step_count", Integer, nullable=False, server_default="0"),
    Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
    Column(
        "updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
)
events = Table(
    "sdlc_events",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("run_id", ForeignKey(runs.c.id), nullable=False),
    Column("event_key", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("node_id", String),
    Column("step_id", String),
    Column("data", JSONB, nullable=False),
    Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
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
    Column("data", JSONB, nullable=False),
    Column("uri", Text),
    Column("parent_ids", JSONB, nullable=False),
    Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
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
    Column("artifact_ids", JSONB, nullable=False),
    Column("actor", String),
    Column("reason", Text),
    Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("decided_at", DateTime(timezone=True)),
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
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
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


class ApprovalConflict(Exception):
    """The approval is already closed or the submitted decision differs from the stored one."""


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
        pg_insert(events)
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
        update(runs).where(runs.c.id == run_id).values(updated_at=func.now(), **values)
    )


def _lock_run(conn: Connection, run_id: str) -> Any:
    return conn.execute(
        select(runs.c.step_count, runs.c.status)
        .where(runs.c.id == run_id)
        .with_for_update()
    ).one()


def _public_table_columns(table: Table, private: str) -> Iterable[Any]:
    return (column for column in table.c if column.name != private)


class RunStore:
    def __init__(self, database_url: str):
        url = make_url(database_url)
        if url.get_backend_name() != "postgresql":
            raise ValueError("The graph runtime requires a PostgreSQL database URL.")
        self.engine = create_engine(
            url.set(drivername="postgresql+psycopg"), pool_pre_ping=True
        )

    def initialize(self) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(612009834672997908)"))
            metadata.create_all(conn)

    def close(self) -> None:
        self.engine.dispose()

    def ready(self) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT 1")).scalar_one() == 1

    def create_run(
        self,
        run_id: str,
        graph: dict,
        mode: str,
        inputs: dict,
        enqueue: Callable[[Connection, dict], None],
    ) -> None:
        with self.engine.begin() as conn:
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
            conn.execute(
                insert(runs).values(
                    id=run_id,
                    graph_id=graph["id"],
                    graph_name=graph["name"],
                    graph_version=graph["version"],
                    graph=graph,
                    mode=mode,
                    status="queued",
                    inputs=run_inputs,
                )
            )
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

    def list_runs(self, limit: int = 50) -> list[dict]:
        columns = _public_table_columns(runs, "graph")
        query = (
            select(*columns).order_by(runs.c.created_at.desc(), runs.c.id).limit(limit)
        )
        return self._list(query)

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
        with self.engine.begin() as conn:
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
        with self.engine.begin() as conn:
            conn.execute(
                update(runs)
                .where(runs.c.id == run_id, runs.c.status == "queued")
                .values(status="running", updated_at=func.now())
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
        with self.engine.begin() as conn:
            run = _lock_run(conn, run_id)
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
        with self.engine.begin() as conn:
            _touch(conn, run_id)
            if drafts:
                conn.execute(
                    pg_insert(artifacts).on_conflict_do_nothing(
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
        node_id: str,
        step_id: str,
        data: dict,
    ) -> None:
        with self.engine.begin() as conn:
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
    ) -> None:
        with self.engine.begin() as conn:
            _lock_run(conn, run_id)
            expires_at = conn.execute(
                select(func.clock_timestamp())
            ).scalar_one() + timedelta(seconds=timeout_seconds)
            created = conn.execute(
                pg_insert(approvals)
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
                _touch(conn, run_id, status="waiting_approval")
                _event(
                    conn,
                    run_id,
                    f"{step_id}:approval.requested",
                    "approval.requested",
                    node_id=node_id,
                    step_id=step_id,
                    data={"approval_id": approval_id, "artifact_ids": artifact_ids},
                )

    def claim_approval(
        self,
        run_id: str,
        approval_id: str,
        node_id: str,
        step_id: str,
        frontier: list[str],
    ) -> bool:
        with self.engine.begin() as conn:
            approved_frontier = conn.execute(
                select(approvals.c.artifact_ids).where(
                    approvals.c.id == approval_id,
                    approvals.c.run_id == run_id,
                    approvals.c.node_id == node_id,
                    approvals.c.status == "approved",
                )
            ).scalar_one_or_none()
            if not frontier or approved_frontier != frontier:
                return False
            conn.execute(
                pg_insert(approval_claims)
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
            seconds = func.extract(
                "epoch", approvals.c.expires_at - func.clock_timestamp()
            )
            return float(
                conn.execute(
                    select(func.greatest(0, seconds)).where(
                        approvals.c.id == approval_id
                    )
                ).scalar_one()
            )

    def decide_approval(
        self,
        run_id: str,
        approval_id: str,
        message: dict,
        notify: Callable[[Connection, str, dict], None],
    ) -> None:
        with self.engine.begin() as conn:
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
            ):
                return
            now = conn.execute(select(func.clock_timestamp())).scalar_one()
            if (
                approval["status"] != "pending"
                or run_status not in {"running", "waiting_approval"}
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
                    decided_at=now,
                )
            )
            notify(conn, approval["workflow_id"], message)

    def close_approval(self, run_id: str, approval_id: str) -> dict:
        with self.engine.begin() as conn:
            _lock_run(conn, run_id)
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
                    .values(status=status, decided_at=func.now())
                )
            pending = conn.execute(
                select(approvals.c.id)
                .where(approvals.c.run_id == run_id, approvals.c.status == "pending")
                .limit(1)
            ).first()
            _touch(conn, run_id, status="waiting_approval" if pending else "running")
            output = {
                "approval_id": approval_id,
                "approved": status == "approved",
                "status": status,
                "artifact_ids": approval["artifact_ids"],
                "actor": approval["actor"],
                "reason": approval["reason"],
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

    def finish(self, run_id: str, status: str, result: dict, error: str | None) -> None:
        with self.engine.begin() as conn:
            _touch(conn, run_id, status=status, result=result, error=error)
            pending = conn.execute(
                update(approvals)
                .where(approvals.c.run_id == run_id, approvals.c.status == "pending")
                .values(
                    status="expired",
                    decided_at=func.now(),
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

    def _list(self, query: Any) -> list[dict]:
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]
