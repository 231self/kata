#!/usr/bin/env python3
"""Drive the fixture through its two approval gates and print the observed route."""

import argparse
import json
import time
from urllib.request import Request, urlopen


def api(base_url, path, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(
        f"{base_url.rstrip('/')}/api{path}",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def run_demo(base_url, timeout, planner="deterministic"):
    run_id = api(
        base_url, "/runs", {"graph_id": "sdlc-demo", "mode": "demo", "planner": planner}
    )["id"]
    path = f"/runs/{run_id}"
    print(f"Run {run_id}", flush=True)
    deadline = time.monotonic() + timeout
    cursor = 0
    decisions = set()
    route = set()

    while time.monotonic() < deadline:
        run = api(base_url, path)
        for event in api(base_url, f"{path}/events?after={cursor}"):
            cursor = event["id"]
            if event["kind"] == "edge.selected":
                data = event["data"]
                source = data.get("source", event["node_id"])
                target = data["target"]
                route.add((source, target))
                print(f"  {source} → {target}", flush=True)
        for gate in api(base_url, f"{path}/approvals"):
            if gate["status"] == "pending" and gate["id"] not in decisions:
                api(
                    base_url,
                    f"{path}/approvals/{gate['id']}",
                    {
                        "approved": True,
                        "actor": "Local demo operator",
                        "reason": "Scripted demo approval",
                    },
                )
                decisions.add(gate["id"])

        if run["status"] in {"failed", "rejected"}:
            raise RuntimeError(f"Demo ended in {run['status']}: {run['error']}")
        if run["status"] == "succeeded":
            expected = {("telemetry", "requirements"), ("telemetry", "done")}
            if planner == "deterministic":
                expected.update(
                    {
                        ("test", "revise_implementation"),
                        ("review_join", "revise_design"),
                        ("review_join", "revise_security"),
                    }
                )
            artifacts = api(base_url, f"{path}/artifacts")
            plans = [
                artifact["data"] for artifact in artifacts if artifact["kind"] == "plan"
            ]
            if (
                not expected <= route
                or len(decisions) != 2
                or not any(a["parent_ids"] for a in artifacts)
                or not plans
                or any(
                    plan.get("planner", "deterministic") != planner for plan in plans
                )
            ):
                raise RuntimeError(
                    "Demo did not produce the expected routes, approvals, planner evidence and lineage"
                )
            print(
                f"Converged after {len(decisions)} approvals with {len(artifacts)} artifacts."
            )
            return
        time.sleep(0.25)

    raise TimeoutError(f"Run {run_id} did not converge within {timeout}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument(
        "--planner", choices=("deterministic", "magenticbrain"), default="deterministic"
    )
    args = parser.parse_args()
    run_demo(args.url, args.timeout, args.planner)
