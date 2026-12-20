"""Exercise the saved demo graph across worker and server restarts."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from delivery import BINARY, fixture, request, server


def exercise(root, graph):
    env, *_ = fixture(root)
    config = Path(env["KATA_DISCOVERY_CONFIG"])
    discovery = json.loads(config.read_text())
    discovery["flows"].append(graph)
    config.write_text(json.dumps(discovery))

    def work():
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty"], env=env, check=True, timeout=60
        )

    def post(path, payload, status=202):
        return request(path, status, method="POST", payload=payload)

    def decide(path, run, approved):
        pending = run["approvals"][-1]
        assert pending["candidate"] == run["candidate"]
        url = path + "/approvals/" + pending["id"]
        body = {"actor": "Operator", "approved": approved}
        post(url, body)
        post(url, body, 409)

    with server(env):
        launch = {"mode": "demo", "graph_id": graph["id"], "planner": "deterministic"}
        post("/api/runs", dict(launch, graph_id="feature-bootstrap"), 422)
        post("/api/runs", dict(launch, mode="codex"), 409)
        path, decline = [
            "/api/runs/" + post("/api/runs", launch)["id"] for _ in range(2)
        ]
    work()
    with server(env):
        first = request(path)
        assert first["status"] == "waiting_approval", first.get("error")
        outputs = first["result"]["outputs"]
        assert "release" not in outputs
        assert all(
            k in outputs
            for k in ("revise_implementation", "revise_design", "revise_security")
        )
        assert outputs["package"]["manifest"]["policy"]["max_items"] == 20
        decide(path, first, True)
        decide(decline, request(decline), False)
    work()
    with server(env):
        rejected = request(decline)
        assert (
            rejected["status"] == "failed"
            and "release" not in rejected["result"]["outputs"]
        )
        second = request(path)
        assert second["status"] == "waiting_approval" and len(second["approvals"]) == 2
        assert second["candidate"] != first["candidate"]
        assert second["result"]["outputs"]["telemetry"]["follow_up"]
        decide(path, second, True)
    work()
    with server(env):
        final = request(path)
        assert final["status"] == "succeeded"
        assert not final["result"]["outputs"]["telemetry"]["follow_up"]
        releases = [a["data"] for a in final["artifacts"] if a["kind"] == "release"]
        assert [r["approval_id"] for r in releases] == [
            a["id"] for a in final["approvals"]
        ]
        assert [r["manifest"]["manifest"]["policy"]["max_items"] for r in releases] == [
            20,
            40,
        ]
    print("Demo verified:", env["DB_CONNECTION"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), yaml.safe_load(Path(sys.argv[2]).read_text()))
