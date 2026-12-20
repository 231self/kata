"""Check a restored export on an empty disposable database."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from delivery import BINARY, fixture, request, server


def sample(root, base):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import legacy_snapshot

    database = root / "old.sqlite"
    work = root / "work"
    parent, child = str(uuid4()), str(uuid4())
    (work / parent).mkdir(parents=True)
    (work / parent / "evidence").write_text("retained")
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE sdlc_runs(id, graph_name, inputs, status, created_at, updated_at,graph_id,graph_version,mode);
            CREATE TABLE sdlc_events(id, run_id, kind);
            CREATE TABLE sdlc_approvals(id, run_id, artifact_ids, handoff);
            CREATE TABLE sdlc_artifacts(id, run_id, kind, name, data, parent_ids);
            CREATE TABLE sdlc_feedback(id, run_id, metric);
            CREATE TABLE sdlc_feature_flows(id);
            CREATE TABLE sdlc_feature_workspaces(id);
            CREATE TABLE workflow_status(workflow_uuid, name, status, created_at);
        """)
        project = json.loads((root / "projects.json").read_text())["messages"]
        policy = {
            key: project[key]
            for key in (
                "name",
                "checkout",
                "base_branch",
                "allowed_paths",
                "check_image",
                "checks",
                "github_repo",
            )
        }
        policy["checks"][0].update(timeout=90, candidate_only=False)
        fingerprint = hashlib.sha256(
            json.dumps(policy, separators=(",", ":")).encode()
        ).hexdigest()
        inputs = json.dumps(
            {
                "_sdlc_feature": {
                    "retry_of": parent,
                    "project": "messages",
                    "runner": "pi",
                    "base_sha": base,
                    "project_fingerprint": fingerprint,
                    "spec": {
                        "title": "Legacy retry",
                        "brief": "Change message",
                        "acceptance": ["Message changed"],
                    },
                }
            }
        )
        db.execute(
            "INSERT INTO sdlc_runs VALUES (?, 'Feature', ?, 'failed', '2026-01-02 00:00:00', '2026-01-02 00:01:00','feature-bootstrap',2,'feature')",
            (child, inputs),
        )
        db.executemany(
            "INSERT INTO workflow_status VALUES (?, 'sdlc-graph-run', 'SUCCESS', ?)",
            [(parent, 1), (child, 2)],
        )
        db.execute("INSERT INTO sdlc_events VALUES (1, ?, 'node.started')", (child,))
        db.execute(
            "INSERT INTO sdlc_artifacts VALUES ('a', ?, 'plan', 'Plan', '{}', '[]')",
            (child,),
        )
        db.execute(
            "INSERT INTO sdlc_approvals VALUES ('b', ?, '[\"a\"]', NULL)", (child,)
        )
        db.execute("INSERT INTO sdlc_feedback VALUES (1, ?, 'clarity')", (child,))
    snapshot = root / "snapshot"
    legacy_snapshot.backup(database, work, snapshot)
    assert legacy_snapshot.export(snapshot) == 1
    legacy_snapshot.restore(snapshot, root / "restore")
    assert (root / "restore" / "work" / parent / "evidence").read_text() == "retained"
    assert json.loads((snapshot / "report.json").read_text())["issues"] == [
        {"run": child, "missing_parent": parent}
    ]
    return snapshot


def verify(root, snapshot):
    env, _, _, base = fixture(root)
    synthetic = snapshot is None
    if synthetic:
        snapshot = sample(root, base)
    report = json.loads((snapshot / "report.json").read_text())
    rows = map(json.loads, (snapshot / "projections.ndjson").read_text().splitlines())
    runs = {row["id"]: row for table, row in rows if table == "runs"}
    command = [BINARY, "kata:import-history", snapshot]
    if report["issues"]:
        for options in ([], ["--acknowledge-gaps", "incorrect"]):
            rejected = subprocess.run(
                command + options, env=env, capture_output=True, check=False
            )
            assert rejected.returncode and b"production import blocked" in (
                rejected.stdout + rejected.stderr
            ), rejected.stderr
        command.extend(["--acknowledge-gaps", report["sha256"]])
    subprocess.run(command, env=env, check=True)
    assert subprocess.run(command, env=env, capture_output=True, check=False).returncode
    with server(env):
        history = request("/api/runs/history?limit=200")
        assert {r["id"] for r in history} == runs.keys()
        for run_id, original in runs.items():
            path = "/api/runs/" + run_id
            detail = request(path)
            assert request(path + "/outcome") == original["outcome"]
            for index, diff in enumerate(original.get("_diffs", [])):
                assert request(path + f"/outcome?file={index}") == diff
            request(path + f"/outcome?file={len(original.get('_diffs', []))}", 404)
            for key in (
                "events",
                "artifacts",
                "approvals",
                "feedback",
                "steps",
                "lineage",
                "chain",
                "outcome",
            ):
                assert detail[key] == original[key], (run_id, key)
            if original["lineage"]:
                chain = request(path + "/chain")
                assert chain["root"] == original["chain"][0]
                assert any(
                    r["id"] == run_id and r["lineage"] == original["lineage"]
                    for r in chain["runs"]
                )
        for issue in report["issues"]:
            request("/api/runs/" + issue["missing_parent"], 404)
        if synthetic:
            payload = {"request_id": "restored-retry"}
            request(path + "/proceed", 409, method="POST", payload=payload)
            registry = root / "projects.json"
            original_registry = registry.read_text()
            projects = json.loads(original_registry)
            projects["messages"]["allowed_paths"] = ["*"]
            registry.write_text(json.dumps(projects))
            request(path + "/retry-feature", 409, method="POST", payload=payload)
            registry.write_text(original_registry)
            retry = request(
                path + "/retry-feature", 202, method="POST", payload=payload
            )
            assert (
                request(path + "/retry-feature", 202, method="POST", payload=payload)
                == retry
            )
    if synthetic:
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty"], env=env, check=True, timeout=30
        )
        with server(env):
            child = request("/api/runs/" + retry["id"])
            assert child["status"] == "waiting_approval", child.get("error")
            assert child["chain"] == original["chain"] + [retry["id"]]
            assert child["steps"][0]["node_id"] == "intake"
            assert set(child["reviews"]) == {"acceptance", "maintainability"}
            assert request(path) == detail
    print("History verified:", env["DB_CONNECTION"], len(runs), "runs")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        verify(root, Path(sys.argv[2]) if len(sys.argv) > 2 else None)
