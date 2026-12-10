"""Kill a DBOS worker at the human gate, then resume its persisted work."""

import os
import subprocess
import sys
import time

import pytest
from dbos import DBOSClient
from sdlc_graph.store import RunStore
from sqlalchemy import text

pytestmark = pytest.mark.integration

_WORKER = """
import asyncio
import sys
from pathlib import Path

from dbos import DBOS
from sdlc_graph import runtime

database, directory, mode = sys.argv[1:]
root = Path(directory)
if mode == "before-receive":
    async def pause_receive(cls, *args, **kwargs):
        (root / "paused").touch()
        await asyncio.Event().wait()

    DBOS.recv_async = classmethod(pause_receive)

runtime.configure(database_url=database, work_root=root / "work", graph_dir=root)
runtime.launch()
run_id_file = root / "run_id"
if not run_id_file.exists():
    run_id = runtime.start_run(runtime.get_graph("recovery"), mode="demo")
    run_id_file.write_text(run_id)
try:
    asyncio.run(asyncio.Event().wait())
finally:
    runtime.shutdown()
"""


def wait_until(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := predicate():
            return value
        time.sleep(0.05)
    pytest.fail("Timed out waiting for the recovery projection")


@pytest.mark.parametrize("interruption", ["before-receive", "waiting-for-approval"])
def test_recovers_after_worker_kill(tmp_path, interruption):
    url = os.getenv("SDLC_TEST_DATABASE_URL")
    if not url:
        pytest.skip("SDLC_TEST_DATABASE_URL is required for DBOS integration tests")
    gate_timeout = 6 if interruption == "before-receive" else 30
    (tmp_path / "recovery.yaml").write_text(
        f"""
id: recovery
name: Recovery test
entry: approve
nodes:
  approve: {{kind: approval, params: {{timeout_seconds: {gate_timeout}}}}}
  done: {{kind: terminal}}
  declined: {{kind: terminal, params: {{status: failed}}}}
edges:
  - {{source: approve, target: done, condition: {{path: output.approved, op: eq, value: true}}}}
  - {{source: approve, target: declined}}
"""
    )
    store = RunStore(url)
    client = DBOSClient(system_database_url=url, lazy=True)
    workers = []

    def worker(mode):
        process = subprocess.Popen(
            [sys.executable, "-c", _WORKER, url, str(tmp_path), mode]
        )
        workers.append(process)
        return process

    run_id_file = tmp_path / "run_id"
    try:
        first = worker(interruption)
        run_id = wait_until(
            lambda: run_id_file.read_text() if run_id_file.is_file() else None
        )
        gate = wait_until(lambda: next(iter(store.list_approvals(run_id)), None))
        if interruption == "before-receive":
            wait_until((tmp_path / "paused").is_file)
        else:

            def receive_checkpoint():
                with store.engine.connect() as conn:
                    return conn.execute(
                        text(
                            "SELECT 1 FROM dbos.operation_outputs WHERE workflow_uuid = :id AND function_name = 'DBOS.sleep'"
                        ),
                        {"id": run_id},
                    ).first()

            wait_until(receive_checkpoint)
        first.kill()
        first.wait(timeout=5)

        expected_status = "failed"
        if interruption == "before-receive":
            time.sleep(store.approval_seconds_remaining(gate["id"]) + 0.1)
        else:

            def notify(conn, workflow_id, message):
                client.send_in_transaction(
                    conn,
                    workflow_id,
                    message,
                    topic=gate["id"],
                    idempotency_key=gate["id"],
                )

            store.decide_approval(
                run_id,
                gate["id"],
                {"approved": True, "actor": "Reviewer", "reason": ""},
                notify,
            )
            expected_status = "succeeded"

        worker("resume")
        wait_until(
            lambda: store.get_run(run_id)["status"] == expected_status, timeout=4.5
        )
        event_rows = store.get_events(run_id)
        assert sum(event["kind"] == "approval.requested" for event in event_rows) == 1
        assert sum(event["kind"] == "run.started" for event in event_rows) == 1
        assert sum(event["kind"] == "run.finished" for event in event_rows) == 1
        expected_decision = (
            "expired" if interruption == "before-receive" else "approved"
        )
        assert store.list_approvals(run_id)[0]["status"] == expected_decision
    finally:
        for process in workers:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        client.destroy()
        store.close()
