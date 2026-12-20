"""Export legacy SQLite data and the frozen local API's rendered outcomes."""

import argparse
import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID


def checksum(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            files[rel] = {"link": os.readlink(path)}
        elif path.is_file():
            files[rel] = checksum(path)
    return files


def backup(database, work, root):
    if (
        not database.is_file()
        or not work.is_dir()
        or work.is_symlink()
        or root.resolve().is_relative_to(work.resolve())
    ):
        raise ValueError(
            "Expected a database, a work directory and a separate new destination"
        )
    root.mkdir(mode=0o700)
    with (
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as src,
        sqlite3.connect(root / "legacy.sqlite") as target,
    ):
        src.backup(target)
    shutil.copytree(work, root / "work", symlinks=True)
    manifest = inventory(root)
    (root / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))


def restore(root, dest):
    if dest.resolve().is_relative_to(root.resolve()):
        raise ValueError("Restore into a new directory outside the backup")
    expected = json.loads((root / "manifest.json").read_text())
    dest.mkdir(mode=0o700)
    shutil.copy2(root / "legacy.sqlite", dest / "legacy.sqlite")
    shutil.copytree(root / "work", dest / "work", symlinks=True)
    if inventory(dest) != expected:
        raise ValueError("Restored file inventory does not match backup")
    with sqlite3.connect(
        (dest / "legacy.sqlite").resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    ) as db:
        if db.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise ValueError("Restored database failed integrity check")
    print("Restored and verified", len(expected), "files and links")


def archived_parent(db, root, parent, child):
    if str(UUID(parent)) != parent:
        return False
    workspace = root / "work" / parent
    if not workspace.is_dir() or workspace.is_symlink():
        return False
    return (
        db.execute(
            """SELECT 1 FROM workflow_status AS p JOIN workflow_status AS c
           ON c.workflow_uuid = ? AND c.name = p.name
           WHERE p.workflow_uuid = ? AND p.name = 'sdlc-graph-run'
             AND p.status = 'SUCCESS' AND p.created_at <= c.created_at""",
            (child, parent),
        ).fetchone()
        is not None
    )


def capture_outcome(run, port):
    run_id = str(UUID(run["id"]))
    url = "/api/runs/" + run_id

    def read(suffix, limit):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request("GET", url + suffix)
            response = conn.getresponse()
            raw = response.read(limit + 1)
            if response.status != 200 or len(raw) > limit:
                raise ValueError(
                    f"Cannot preserve {run_id}{suffix}: HTTP {response.status} or oversized response"
                )
            return json.loads(raw)
        finally:
            conn.close()

    current = read("", 32 * 1024 * 1024)
    if any(
        current[k] != run[k]
        for k in (
            "id",
            "graph_id",
            "graph_version",
            "status",
            "result",
            "inputs",
            "step_count",
        )
    ) or datetime.fromisoformat(current["updated_at"]) != datetime.fromisoformat(
        run["updated_at"]
    ):
        raise ValueError(f"Legacy API and snapshot disagree for {run_id}")
    run["run_title"] = current["run_title"]
    outcome = read("/outcome", 8 * 1024 * 1024)
    files = outcome["files"] or []
    if len(files) > 500 or not isinstance(files, list):
        raise ValueError("Unexpected file list")
    run["_diffs"] = [read(f"/outcome?file={i}", 1024 * 1024) for i in range(len(files))]
    if (
        read("/outcome", 8 * 1024 * 1024) != outcome
        or read("", 32 * 1024 * 1024) != current
    ):
        raise ValueError(f"Legacy outcome changed for {run_id}")
    run["outcome"] = outcome


def export(root, port=None):
    db = sqlite3.connect(
        (root / "legacy.sqlite").resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    )
    db.row_factory = sqlite3.Row

    def rows(table):
        for row in db.execute(f"SELECT * FROM sdlc_{table} ORDER BY id"):
            data = dict(row)
            for key in (
                "graph",
                "inputs",
                "result",
                "data",
                "parent_ids",
                "artifact_ids",
            ):
                if data.get(key) is not None:
                    data[key] = json.loads(data[key])
            for key in ("created_at", "updated_at", "decided_at", "expires_at"):
                if data.get(key):
                    data[key] = data[key].replace(" ", "T") + "Z"
            yield data

    runs = {r["id"]: r for r in rows("runs")}
    issues = []
    counts = {"runs": len(runs)}
    for table in ("events", "artifacts", "approvals", "feedback"):
        counts[table] = 0
        for r in runs.values():
            r[table] = []
        for item in rows(table):
            counts[table] += 1
            runs[item["run_id"]][table].append(item)
    for run_id, r in runs.items():
        if r["status"] not in ("succeeded", "failed", "stopped", "rejected"):
            raise ValueError(f"Drain active run {run_id} before exporting")
        f = r["inputs"].get("_sdlc_feature") or {}
        spec = f.get("spec") or {}
        r["run_title"] = "/".join(
            [
                f.get("project", "Kata"),
                spec.get("title", r["graph_name"]),
                "feature",
                run_id,
            ]
        )
        r["lineage"] = None
        for kind, parent in (
            ("proceed", (f.get("proceed") or {}).get("source_run")),
            ("retry", f.get("retry_of")),
            ("resume", (f.get("resume") or {}).get("run_id")),
        ):
            if parent:
                r["lineage"] = {"kind": kind, "source_run": parent}
                if parent not in runs:
                    issues.append({"run": run_id, "missing_parent": parent})
                    if archived_parent(db, root, parent, run_id):
                        r["lineage"]["source_unavailable"] = True
                break
        r["steps"] = [e for e in r["events"] if e["kind"] == "node.started"]
        artifacts = {a["id"]: a for a in r["artifacts"]}
        for approval in r["approvals"]:
            if set(approval["artifact_ids"]) - artifacts.keys():
                issues.append({"run": run_id, "broken_approval": approval["id"]})
        for a in artifacts.values():
            if set(a["parent_ids"] or []) - artifacts.keys():
                issues.append({"run": run_id, "broken_artifact": a["id"]})
        r["handoff"] = next(
            (a["handoff"] for a in r["approvals"] if a["handoff"]), None
        )
        by_kind = {a["kind"]: a["data"] for a in artifacts.values()}
        candidate = (
            by_kind.get("feature-outcome")
            or by_kind.get("feature-candidate")
            or by_kind.get("feature-commit")
            or {}
        ).get("commit_sha")
        r["outcome"] = {
            "base": f.get("base_sha"),
            "candidate": candidate,
            "files": None,
            "file_count": None,
            "handoff": r["handoff"],
            "pull_request": None,
            "out_of_scope": [],
            "requirements": [
                {"id": f"R{i}", "name": name, "status": "not_verified", "findings": []}
                for i, name in enumerate(spec.get("acceptance", []), 1)
            ],
            "evidence": [
                {"id": a["id"], "label": a["name"]}
                for a in artifacts.values()
                if candidate and a["data"].get("commit_sha") == candidate
            ],
            "spec_progress": by_kind.get(
                "feature-spec-progress",
                {
                    "status": "not_recorded",
                    "requirements": [],
                    "checked_tasks": [],
                    "reason": "No recorded progress in legacy history.",
                },
            ),
        }
        r["_legacy"] = True
        if port is not None and r.get("mode") == "feature" and f:
            capture_outcome(r, port)
    for r in runs.values():
        chain = [r["id"]]
        while runs[chain[0]]["lineage"]:
            parent = runs[chain[0]]["lineage"]["source_run"]
            if parent in chain:
                raise ValueError("Cyclic run lineage")
            chain.insert(0, parent)
            if parent not in runs:
                break
        r["chain"] = chain
    flows = {}
    for flow in rows("feature_flows"):
        if flow["id"] not in flows or flows[flow["id"]]["version"] < flow["version"]:
            flows[flow["id"]] = flow
    workspaces = list(rows("feature_workspaces"))
    counts.update(
        flows=len(flows),
        workspaces=len(workspaces),
        steps=sum(len(r["steps"]) for r in runs.values()),
    )
    with (root / "projections.ndjson").open("x") as output:
        for table, records in (
            ("runs", runs.values()),
            ("flows", flows.values()),
            ("workspaces", workspaces),
        ):
            for record in records:
                print(json.dumps([table, record], separators=(",", ":")), file=output)
    report = {
        "counts": counts,
        "issues": issues,
        "sha256": checksum(root / "projections.ndjson"),
    }
    (root / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(counts), "broken references:", len(issues))
    return 1 if issues else 0


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument("backup", type=Path)
    cli.add_argument("--database", type=Path)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--restore", type=Path)
    cli.add_argument("--legacy-port", type=int, default=8000)
    args = cli.parse_args()
    if args.restore:
        restore(args.backup, args.restore)
    else:
        backup(args.database, args.work, args.backup)
        sys.exit(export(args.backup, args.legacy_port))
