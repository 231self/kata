"""Opt-in host integration: disposable jj, real offline Docker, fixture runner."""

import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from delivery import BINARY, fixture


def exercise(root, kind):
    env, repo, _, base = fixture(root)
    (root / "docker").unlink()
    env.update(KATA_SCRATCH_ROOT=str(root), SERVER_HOST="127.0.0.1")
    (root / ".jjconfig.toml").write_text(
        '[user]\nname = "Kata"\nemail = "kata@example.invalid"\n'
    )
    subprocess.run(["jj", "git", "init", "--colocate"], env=env, cwd=repo, check=True)
    registry = root / "projects.json"
    projects = json.loads(registry.read_text())
    projects["messages"].update(
        base_branch="jj:@-", check_image="kata-check:laravel-dashboard"
    )
    registry.write_text(json.dumps(projects))
    model = os.environ.get("KATA_TEST_PI_MODEL")
    if model:
        config = Path(env["KATA_DISCOVERY_CONFIG"])
        discovery = json.loads(config.read_text())
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        discovery["runners"][0]["docker"] = True
        discovery["adapters"]["pi"] = {
            "driver": "pi",
            "executable": str(Path.home() / ".local/bin/pi"),
            "agent_directory": str(Path.home() / ".pi/agent"),
            "guard": str(scripts / "pi_guard.ts"),
            "docker_guard": str(scripts / "pi_docker.ts"),
            "command_image": projects["messages"]["check_image"],
            "models": {role: model for role in discovery["adapters"]["pi"]},
        }
        config.write_text(json.dumps(discovery))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        env["SERVER_PORT"] = str(sock.getsockname()[1])
    env["APP_URL"] = "http://127.0.0.1:" + env["SERVER_PORT"]

    def api(path, data=None, status=200):
        req = urllib.request.Request(
            env["APP_URL"] + "/api/" + path,
            data=None if data is None else json.dumps(data).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            response = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = json.load(response)
            assert response.code == status, (path, body)
            return body

    with subprocess.Popen([BINARY], env=env) as server:
        try:
            for _ in range(100):
                assert server.poll() is None
                try:
                    api("health")
                    break
                except urllib.error.URLError:
                    time.sleep(0.05)
            project = "feature-projects/messages/"
            assert api(project + "run-options")["base_sha"] == base
            snapshot = api(project + "openspec/message")
            payload = {
                "project": "messages",
                "runner": "pi",
                "flow_id": "feature-bootstrap",
                "flow_version": 2,
                "expected_base_sha": base,
                "openspec": {
                    "change": "message",
                    "digest": snapshot["digest"],
                    "requirements": [1],
                },
            }
            if model:
                del payload["openspec"]
                payload["execution"] = os.environ.get("KATA_TEST_PI_EXECUTION", "files")
                payload["spec"] = {
                    "title": "Update message",
                    "brief": "Replace before with after in src/message.",
                    "acceptance": [
                        "Only src/message changes. It contains the word after followed by one newline."
                    ],
                }
            path = "runs/" + api("features", payload, 202)["id"]
            subprocess.run(
                [BINARY, "queue:work", "--stop-when-empty"],
                env=env,
                check=True,
                timeout=600 if model else 90,
            )
            run = api(path)
            assert run["status"] == "waiting_approval", (run["error"], run["steps"][-1])
            if model:
                assert set(run["reviews"]) == {"acceptance", "maintainability"}
                assert all(
                    item["candidate"] == run["candidate"] and item["passed"]
                    for item in [*run["checks"], *run["reviews"].values()]
                )
                assert (repo / "src/message").read_text() == "before\n"
                print(
                    "Pi verified on disposable candidate",
                    run["candidate"],
                    payload["execution"],
                )
                return
            decision = path + "/approvals/" + run["approvals"][0]["id"]
            approve = {"actor": "fixture", "approved": True, "handoff": kind}
            message = repo / "src/message"
            message.write_text("local\n")
            api(decision, approve, 409)
            assert message.read_text() == "local\n" and api(path) == run
            message.write_text("before\n")
            api(decision, approve, 202)
            delivered = api(path)
            assert (
                delivered["status"] == "succeeded" and message.read_text() == "after\n"
            )
            assert api(project + "run-options")["base_sha"] == (
                base if kind == "apply" else delivered["commit"]
            )
            assert (
                (repo / "docs/openspec/changes/message/tasks.md").read_text()
                == "- [x] Change [requirement:1]\n- [ ] Other [requirement:2]\n"
            )
            print("Verified jj", kind)
        finally:
            server.terminate()


if __name__ == "__main__":
    os.environ.pop("KATA_TEST_POSTGRES_URL", None)
    for handoff in (
        ("review",) if os.environ.get("KATA_TEST_PI_MODEL") else ("apply", "commit")
    ):
        with tempfile.TemporaryDirectory(dir=os.environ["KATA_SCRATCH_ROOT"]) as tmp:
            exercise(Path(tmp).resolve(), handoff)
