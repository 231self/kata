"""Require a configured regression check to fail before a Bugfix can proceed."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from delivery import BINARY, executable, fixture, request, server


def exercise(root, graph):
    env, repo, git, _ = fixture(root)
    contract = repo / ".kata/project.json"
    policy = json.loads(contract.read_text())
    policy["definition_of_done"]["require"].append("Allow a regression file")
    contract.write_text(json.dumps(policy))
    git("commit", "-qam", "Allow a regression file")
    config = Path(env["KATA_DISCOVERY_CONFIG"])
    discovery = json.loads(config.read_text())
    discovery["flows"].append(graph)
    runner = discovery["adapters"]["pi"]
    runner["suggest"] = executable(
        root / "suggest",
        """import json,sys
d=json.load(sys.stdin)
assert d['execution']=='files' and '+after' in d['patch']
print(json.dumps(dict(candidate=d['candidate'],title='Fix message',expected_behavior='Show fixed',
    rationale='The message is incomplete',test_path='src/test_message.py')))""",
    )
    runner["reproduce"] = executable(
        root / "reproduce",
        r'''import json,sys
d=json.load(sys.stdin)
expected='after' if d['spec']['title']=='already' else 'fixed'
test="""diff --git a/src/test_message.py b/src/test_message.py
new file mode 100644
--- /dev/null
+++ b/src/test_message.py
@@ -0,0 +1,3 @@
+from pathlib import Path
+def test_bugfix_regression():
+    assert Path('src/message').read_text().strip() == '%s', 'wrong message'
"""%expected
print(json.dumps({'patch':d['previous_patch']+test}))
''',
    )
    executable(
        root / "implement",
        r"""import sys,json
data=json.load(sys.stdin)
patch='diff --git a/src/message b/src/message\n--- a/src/message\n+++ b/src/message\n@@ -1 +1 @@\n-before\n+after\n'
if data.get('bugfix'):
    patch=data['patch'].replace('+after','+fixed')
    if data['spec']['title']=='tamper': patch=patch.replace('wrong message','other')
print(json.dumps({'patch':patch}))""",
    )
    config.write_text(json.dumps(discovery))

    def post(path, payload, status=202):
        return request(path, status, method="POST", payload=payload)

    def work():
        subprocess.run(
            [BINARY, "queue:work", "--stop-when-empty"], env=env, check=True, timeout=90
        )

    spec = {
        "title": "block",
        "brief": "Update message",
        "acceptance": ["Correct message"],
    }
    with server(env):
        parent = (
            "/api/runs/"
            + post(
                "/api/features",
                {
                    "project": "messages",
                    "runner": "pi",
                    "flow_version": 2,
                    "expected_base_sha": git("rev-parse", "HEAD"),
                    "spec": spec,
                },
            )["id"]
        )
    work()
    with server(env):
        before = request(parent)
        assert before["error"] == "No change after repair", before["error"]
        assert before["status"] == "failed"
        url = parent + "/bugfix"
        assert post(url + "/preflight", {}, 200)["ready"]
        post(url + "/suggest", {"runner": "unknown"}, 409)
        suggestion = post(url + "/suggest", {"runner": "pi"}, 200)
        assert (
            suggestion["test_path"] == "src/test_message.py"
            and suggestion["title"] == "Fix message"
        )
        assert request(parent) == before
        body = {
            "spec": spec,
            "runner": "pi",
            "test_path": "src/test_message.py",
            "request_id": "bad",
        }
        post(url, dict(body, test_path="../test_escape.py"), 422)
        children = {}
        for title in ("already", "tamper", "fix"):
            payload = dict(body, spec=dict(spec, title=title), request_id=title)
            child = post(url, payload)
            assert post(url, payload) == child
            children[title] = "/api/runs/" + child["id"]
    work()
    with server(env):
        already = request(children["already"])
        assert (
            already["error"] == "Regression did not reproduce an assertion failure"
        ), already.get("error")
        assert all(step["node_id"] != "implement" for step in already["steps"])
        tamper = request(children["tamper"])
        assert tamper["error"] == "Regression test changed", tamper.get("error")
        fixed = request(children["fix"])
        assert fixed["status"] == "waiting_approval", fixed.get("error")
        assert fixed["steps"][1]["output"]["status"] == "reproduced"
        assert fixed["candidate"] != before["candidate"]
        assert set(fixed["reviews"]) == {"acceptance", "maintainability"}
        regression = next(
            s["output"]["regression"]
            for s in fixed["steps"]
            if s["node_id"] == "checks"
        )
        assert regression["candidate"] == fixed["candidate"] and regression["passed"]
        resume = {"request_id": "with-fix", "bugfix_run": fixed["id"]}
        post(parent + "/proceed", resume, 409)
        url = children["fix"] + "/approvals/" + fixed["approvals"][0]["id"]
        post(url, {"actor": "Test", "approved": True, "handoff": "apply"}, 409)
        post(url, {"actor": "Test", "approved": True, "handoff": "patch"})
        assert request(parent) == before
        resumed = post(parent + "/proceed", resume)
        assert (
            request("/api/runs/" + resumed["id"])["inputs"]["_sdlc_feature"][
                "bugfix_run"
            ]
            == fixed["id"]
        )
        assert not git("status", "--porcelain")
    print("Bugfix verified:", env["DB_CONNECTION"])


def exercise_claude(root, graph):
    env, repo, git, _ = fixture(root)
    contract = repo / ".kata/project.json"
    policy = json.loads(contract.read_text())
    policy["definition_of_done"]["require"].append("Allow a regression file")
    contract.write_text(json.dumps(policy))
    git("commit", "-qam", "Allow a regression file")
    config = Path(env["KATA_DISCOVERY_CONFIG"])
    discovery = json.loads(config.read_text())
    discovery["flows"].append(graph)
    guard = Path(__file__).resolve().parents[1] / "scripts" / "claude_guard.py"
    log = root / "bugfix.calls"
    cli = executable(
        root / "claude",
        f"""import json,os,pathlib,sys
args=sys.argv[1:]
def arg(name): return args[args.index(name)+1]
assert 'SECRET' not in os.environ and '--restricted' in args
assert arg('--model') == 'opus'
raw=sys.stdin.read()
def record(node,title):
    with pathlib.Path({str(log)!r}).open('a') as f: f.write(node+' '+title+'\\n')
if 'Task:\\n' in raw:
    req=json.loads(raw.split('Task:\\n',1)[1].rsplit('\\nFiles:\\n',1)[0])
    node=req['node']; title=req['spec']['title']
    record(node,title)
    if node=='plan':
        print(json.dumps(dict(subtype='success',is_error=False,result='Plan the change.')))
    elif node=='suggest':
        assert req['execution']=='files' and '+after' in req['patch']
        reply=dict(candidate=req['candidate'],title='Fix message',expected_behavior='Show fixed',rationale='Incomplete message',test_path='src/test_message.py')
        print(json.dumps(dict(subtype='success',is_error=False,result=json.dumps(reply))))
    elif node=='reproduce':
        expected='after' if title=='already' else 'fixed'
        pathlib.Path('src/test_message.py').write_text("from pathlib import Path\\ndef test_bugfix_regression():\\n    assert Path('src/message').read_text().strip() == '%s', 'wrong message'\\n" % expected)
        print(json.dumps(dict(subtype='success',is_error=False,result='done')))
    elif node=='implement':
        pathlib.Path('src/message').write_text('fixed\\n' if req.get('bugfix') else 'after\\n')
        print(json.dumps(dict(subtype='success',is_error=False,result='done')))
    elif node=='repair':
        print(json.dumps(dict(subtype='success',is_error=False,result='done')))
    else:
        raise AssertionError(node)
else:
    req=json.loads(raw.rsplit('\\nRequest:\\n',1)[1])
    role=req['node']; title=req['spec']['title']
    record(role,title)
    passed=not (title=='block' and role=='acceptance')
    reply=dict(candidate=req['candidate'],reviewer=role,passed=passed,findings=[] if passed else ['Message incomplete'])
    print(json.dumps(dict(subtype='success',is_error=False,result='secret-raw-output',structured_output=reply)))
""",
    )
    discovery["adapters"]["claude"] = {
        "driver": "claude",
        "executable": cli,
        "guard": str(guard),
        "models": {role: "opus" for role in ("plan", "implement", "acceptance", "maintainability", "repair", "supervisor", "suggest", "reproduce")},
    }
    discovery["models"]["claude"] = [{"id": "opus", "label": "opus", "efforts": ["low", "medium", "high"]}]
    discovery["runners"].append({"id": "claude", "name": "Claude Code", "available": True})
    config.write_text(json.dumps(discovery))

    def post(path, payload, status=202):
        return request(path, status, method="POST", payload=payload)

    def work():
        subprocess.run([BINARY, "queue:work", "--stop-when-empty"], env=env, check=True, timeout=180)

    spec = {"title": "block", "brief": "Update message", "acceptance": ["Correct message"]}
    with server(env):
        parent = "/api/runs/" + post("/api/features", {
            "project": "messages",
            "runner": "claude",
            "flow_version": 2,
            "expected_base_sha": git("rev-parse", "HEAD"),
            "spec": spec,
        })["id"]
    work()
    with server(env):
        before = request(parent)
        assert before["status"] == "failed" and before["error"] == "No change after repair", before.get("error")
        assert post(parent + "/bugfix/suggest", {"runner": "claude"}, 200)["test_path"] == "src/test_message.py"
        child = "/api/runs/" + post(parent + "/bugfix", {
            "spec": dict(spec, title="fix"),
            "runner": "claude",
            "test_path": "src/test_message.py",
            "request_id": "claude-fix",
        })["id"]
    work()
    with server(env):
        fixed = request(child)
        assert fixed["status"] == "waiting_approval", fixed.get("error")
        assert set(fixed["reviews"]) == {"acceptance", "maintainability"}
        lines = log.read_text().splitlines()
        assert "suggest block" in lines
        assert any(line == "reproduce fix" for line in lines)
        assert any(line == "implement fix" for line in lines)
        assert "acceptance fix" in lines and "maintainability fix" in lines
    print("Claude Bugfix verified:", env["DB_CONNECTION"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), yaml.safe_load(Path(sys.argv[2]).read_text()))
    if "KATA_TEST_POSTGRES_URL" not in os.environ:
        with tempfile.TemporaryDirectory() as tmp:
            exercise_claude(Path(tmp), yaml.safe_load(Path(sys.argv[2]).read_text()))
