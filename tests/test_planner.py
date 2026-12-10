import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from sdlc_graph import planner


def _tool(call_id, name, **arguments):
    return {
        "id": str(call_id),
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def test_omlx_planner_corrects_invalid_assignment_and_requires_submit(monkeypatch):
    received = []
    replies = iter(
        [
            [
                _tool(
                    1,
                    "delegate_application",
                    module="quota_domain.py",
                    paths=["outside.txt"],
                    round_up=True,
                ),
                _tool(
                    2,
                    "delegate_configuration",
                    path="policy.json",
                    max_items=40,
                    audit_payload="metadata-only",
                ),
                _tool(3, "submit"),
            ],
            [
                _tool(
                    4,
                    "delegate_application",
                    module="quota_domain.py",
                    paths=["quota_domain.py", "quota.py"],
                    round_up=True,
                ),
                _tool(5, "submit"),
            ],
        ]
    )

    class ModelEndpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get("Authorization"), payload))
            body = {
                "choices": [{"message": {"content": None, "tool_calls": next(replies)}}]
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), ModelEndpoint) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        monkeypatch.setenv("SDLC_OMLX_API_KEY", "example-local-auth")
        try:
            result = planner.plan_with_magenticbrain(
                planner.OmlxSettings(
                    f"http://127.0.0.1:{server.server_port}/v1", "MagenticBrain-test"
                ),
                module="quota_domain.py",
                paths=["quota.py", "quota_domain.py"],
                policy_path="policy.json",
                ceiling=40,
            )
        finally:
            server.shutdown()
            worker.join()

    assert result["rounds"] == 2
    assert result["rejected_calls"] == 2
    assert result["assignments"]["application"]["round_up"] is True
    assert result["assignments"]["configuration"]["max_items"] == 40
    assert [path for path, _, _ in received] == ["/v1/chat/completions"] * 2
    assert [auth for _, auth, _ in received] == ["Bearer example-local-auth"] * 2
    first, second = [payload for _, _, payload in received]
    assert first["model"] == "MagenticBrain-test"
    assert first["chat_template_kwargs"] == {"enable_thinking": False}
    assert [
        json.loads(msg["content"])["status"]
        for msg in second["messages"]
        if msg["role"] == "tool"
    ] == [
        "rejected",
        "recorded",
        "rejected",
    ]


def test_planner_exhaustion_returns_no_fallback_plan(monkeypatch):
    calls = []

    def no_tools(_settings, payload, timeout):
        calls.append(timeout)
        return planner.ModelMessage(content="Ready")

    monkeypatch.setattr(planner, "_completion", no_tools)
    with pytest.raises(planner.PlannerProtocolError, match="did not submit"):
        planner.plan_with_magenticbrain(
            planner.OmlxSettings("http://127.0.0.1:1234/v1", "MagenticBrain-test"),
            module="quota.py",
            paths=["quota.py"],
            policy_path="policy.json",
            ceiling=20,
        )
    assert len(calls) == planner.MAX_ROUNDS
    assert all(0 < seconds <= planner.PLAN_TIMEOUT_SECONDS for seconds in calls)
