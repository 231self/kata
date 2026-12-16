"""Bugfix image preflight and field suggestions."""

import subprocess

import pytest
from sdlc_graph import bugfix_assist, feature_io
from sdlc_graph.bugfix_assist import BugfixSuggestion, suggest_fields

_SHA = "a" * 40
_IMAGE_ID = "sha256:" + "b" * 64


def _completed(command, code=0, stdout=""):
    return subprocess.CompletedProcess(command, code, stdout=stdout, stderr="")


def test_preflight_accepts_local_image_with_pytest(monkeypatch):
    commands = []

    def run(command, **options):
        commands.append(command)
        assert options["capture_output"] is True
        assert options["text"] is True
        if command[:3] == ["docker", "image", "inspect"]:
            return _completed(command, stdout=_IMAGE_ID + "\n")
        if command[:2] == ["docker", "run"]:
            return _completed(command, stdout="pytest 8.4.0\n")
        raise AssertionError(command)

    monkeypatch.setattr(feature_io.subprocess, "run", run)
    assert feature_io.preflight_bugfix_image("project:check") == {
        "ready": True,
        "image": _IMAGE_ID,
        "image_name": "project:check",
    }
    assert [command[1] for command in commands] == ["image", "run"]
    probe = commands[1]
    assert probe[probe.index("--network") + 1] == "none"
    assert "--read-only" in probe and "--pull" in probe
    assert probe[probe.index("--pull") + 1] == "never"
    assert probe[probe.index("--user") + 1] == "65534:65534"
    assert probe[-4:] == [_IMAGE_ID, "-m", "pytest", "--version"]


def test_preflight_pulls_missing_image_once(monkeypatch):
    inspected = []
    commands = []

    def run(command, **options):
        commands.append(command)
        if command[:3] == ["docker", "image", "inspect"]:
            inspected.append(command[-1])
            return _completed(command, code=0 if len(inspected) > 1 else 1, stdout=_IMAGE_ID + "\n")
        if command[:2] == ["docker", "info"]:
            return _completed(command, stdout="29.0\n")
        if command[:2] == ["docker", "pull"]:
            return _completed(command)
        if command[:2] == ["docker", "run"]:
            return _completed(command)
        raise AssertionError(command)

    monkeypatch.setattr(feature_io.subprocess, "run", run)
    assert feature_io.preflight_bugfix_image("registry.example/project:check")["ready"] is True
    assert ["docker", "pull", "--quiet", "registry.example/project:check"] in commands
    assert len(inspected) == 2


def test_preflight_reports_pull_and_daemon_failures(monkeypatch):
    def pull_failed(command, **options):
        if command[:3] == ["docker", "image", "inspect"]:
            return _completed(command, code=1)
        if command[:2] == ["docker", "info"]:
            return _completed(command, stdout="29.0\n")
        if command[:2] == ["docker", "pull"]:
            return _completed(command, code=1)
        raise AssertionError(command)

    monkeypatch.setattr(feature_io.subprocess, "run", pull_failed)
    with pytest.raises(feature_io.FeatureInfrastructureError, match="could not pull"):
        feature_io.preflight_bugfix_image("missing:check")

    def daemon_down(command, **options):
        if command[:3] == ["docker", "image", "inspect"]:
            return _completed(command, code=1)
        if command[:2] == ["docker", "info"]:
            return _completed(command, code=1)
        raise AssertionError(command)

    monkeypatch.setattr(feature_io.subprocess, "run", daemon_down)
    with pytest.raises(feature_io.FeatureInfrastructureError, match="daemon is not reachable"):
        feature_io.preflight_bugfix_image("missing:check")


def test_preflight_reports_missing_pytest(monkeypatch):
    def run(command, **options):
        if command[:3] == ["docker", "image", "inspect"]:
            return _completed(command, stdout=_IMAGE_ID + "\n")
        if command[:2] == ["docker", "run"]:
            return _completed(command, code=1, stdout="No module named pytest\n")
        raise AssertionError(command)

    monkeypatch.setattr(feature_io.subprocess, "run", run)
    with pytest.raises(feature_io.FeatureInfrastructureError, match="must include pytest"):
        feature_io.preflight_bugfix_image("project:check")


def test_suggest_fields_uses_open_blockers_and_candidate_context(monkeypatch):
    captured = []

    class FakeRunner:
        def draft(self, prompt, schema):
            captured.append((prompt, schema))
            assert schema is bugfix_assist.BugfixDraft
            return schema(suggestion=BugfixSuggestion(
                title="Gate beta on verified trial evidence",
                expected_behavior="Caller-supplied booleans must not enable beta without verifiable trial records.",
                test_path="tests/test_transport_gate.py",
                rationale="Uses the agreed AC-05 blocker.",
            ))

    selected = []

    def fake_runner_for(runner, repo, workspaces):
        selected.append((runner, repo, workspaces))
        return FakeRunner()

    monkeypatch.setattr(bugfix_assist, "runner_for", fake_runner_for)
    run = {
        "error": "Node repair exhausted its visit budget of 3.",
        "inputs": {"_sdlc_feature": {"spec": {
            "title": "Inbound SMTP ingestion", "brief": "Deliver selected requirements.",
            "acceptance": ["AC-05 Live transport feasibility gate"],
        }}},
    }
    artifacts = [
        {
            "kind": "feature-commit",
            "data": {"commit_sha": _SHA, "changed_paths": ["packages/mail-transport/lifecycle.ts"]},
        },
        {
            "kind": "feature-review-route",
            "data": {"commit_sha": _SHA, "blocker_ledger": {"open": [
                {
                    "criterion": "AC-05",
                    "requested_outcome": "Require verifiable trial evidence from an approved test subdomain.",
                    "evidence": {
                        "path": "packages/mail-transport/gate.py",
                        "line": 142,
                        "quote": "return { betaEnabled: missing.length === 0, productionDnsChanges: false, missing };",
                    },
                    "reviewers": ["acceptance", "maintainability"],
                    "review_count": 4,
                },
                {
                    "criterion": "AC-03",
                    "requested_outcome": "Implement durable callbacks.",
                    "evidence": {"path": "packages/mail-transport/lifecycle.ts", "line": 122, "quote": "await store.applyCallback(event);"},
                    "reviewers": ["acceptance"],
                    "review_count": 1,
                },
            ]}},
        },
    ]
    events = [
        {"kind": "node.failed", "node_id": "repair", "data": {"code": "repair_visit_budget", "error": "Node repair exhausted its visit budget of 3."}},
    ]
    suggestion = suggest_fields("pi", run, artifacts, events)
    assert suggestion.title == "Gate beta on verified trial evidence"
    assert suggestion.test_path == "tests/test_transport_gate.py"
    prompt, _ = captured[0]
    assert "Inbound SMTP ingestion" in prompt
    assert "Require verifiable trial evidence" in prompt
    assert "AC-05" in prompt
    assert "packages/mail-transport/lifecycle.ts" in prompt
    assert "repair_visit_budget" in prompt
    assert selected[0][0] == "pi"
    assert "await store.applyCallback" not in prompt
    artifacts[-1]["data"]["blocker_ledger"]["open"].pop(0)
    with pytest.raises(bugfix_assist.NoBugfixSuggestion, match="offline pytest"):
        suggest_fields("pi", run, artifacts, events)
    assert len(selected) == 1
