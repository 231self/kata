"""Exercise both choices in the real feature graph across worker restarts."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from delivery import BINARY, executable, fixture, request, server


def exercise(root, graph):
    env, _, _, base = fixture(root)
    config = Path(env["KATA_DISCOVERY_CONFIG"])
    discovery = json.loads(config.read_text())
    discovery["flows"] = [graph]
    for role in ("acceptance", "maintainability"):
        executable(
            root / role,
            """
import json, sys
d=json.load(sys.stdin)
role=d['node']
report=dict(candidate=d['candidate'],reviewer=role,passed=True,findings=[])
if not d['decisions'] or d['spec']['title']=='dispute':
    report.update(passed=False,findings=['Ambiguous suffix'],position=dict(
        criterion='AC-01',requested_outcome='Keep suffix' if role=='acceptance' else 'Remove suffix',
        evidence=dict(path='src/message',line=1,quote='after'),
        constraint=dict(subject='suffix',when='displayed',direction='require' if role=='acceptance' else 'forbid')))
else:
    decision=d['decisions'][0]
    assert decision['position']==d['spec']['title'] and decision['candidate']==d['candidate']
print(json.dumps(report))
""",
        )
    config.write_text(json.dumps(discovery))

    def post(url, body, status=202):
        return request(url, status, method="POST", payload=body)

    def work():
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty"], env=env, check=True, timeout=60
        )

    paths = {}
    with server(env):
        for title in ("acceptance", "maintainability", "dispute"):
            spec = {
                "title": title,
                "brief": "Update message",
                "acceptance": ["Show the new message"],
            }
            paths[title] = (
                "/api/runs/"
                + post(
                    "/api/features",
                    {
                        "project": "messages",
                        "runner": "pi",
                        "flow_version": graph["version"],
                        "expected_base_sha": base,
                        "spec": spec,
                    },
                )["id"]
            )
    work()
    with server(env):
        for title, path in paths.items():
            run = request(path)
            assert run["status"] == "needs_decision", run.get("error")
            approval = run["approvals"][0]
            assert approval["candidate"] == run["candidate"]
            url = path + "/approvals/" + approval["id"]
            choice = {"actor": "Operator", "approved": title != "maintainability"}
            post(url, dict(choice, handoff="apply"), 422)
            post(url, choice)
            post(url, choice, 409)
    work()
    with server(env):
        for title, path in paths.items():
            run = request(path)
            if title == "dispute":
                assert run["error"] == "Review disputes a recorded decision", run.get(
                    "error"
                )
                continue
            assert run["status"] == "waiting_approval", run.get("error")
            for node in ("checks", "acceptance", "maintainability"):
                assert sum(step["node_id"] == node for step in run["steps"]) == 2
            first, last = run["approvals"]
            assert first["candidate"] == last["candidate"] == run["candidate"]
            assert last["node_id"] == "outcome_review" and last["status"] == "pending"
            post(
                path + "/approvals/" + last["id"],
                {"actor": "Operator", "approved": True, "handoff": "patch"},
            )
            assert request(path)["status"] == "succeeded"
    print("Review decisions verified:", env["DB_CONNECTION"])


if __name__ == "__main__":
    graph = yaml.safe_load(Path(sys.argv[2]).read_text())
    assert "split_plan" not in graph["nodes"]
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), graph)
