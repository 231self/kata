"""God mode automatic recovery planning."""

from pathlib import Path
from types import SimpleNamespace

from sdlc_graph import god_mode, runtime
from sdlc_graph.graph import load_graph

_TEMPLATE = load_graph(Path(__file__).resolve().parents[1] / "workflows/feature.yaml")
_CANDIDATE = "c" * 40


def _previous(attempts: int = 0) -> dict:
    return {
        "project": "example",
        "base_sha": "a" * 40,
        "project_fingerprint": "policy",
        "spec": {"title": "Feature", "brief": "Brief", "acceptance": ["Requirement"]},
        "runner": "pi",
        "run_in": "managed",
        "god_mode": True,
        "god_attempts": attempts,
    }


def _intake(project, spec, runner, *, run_in):
    return {
        "project": project,
        "base_sha": "a" * 40,
        "project_fingerprint": "policy",
        "spec": spec.model_dump(),
        "runner": runner,
        "run_in": run_in,
    }


def _review_evidence_failure() -> dict:
    return {
        "terminal": "evidence_failed",
        "status": "failed",
        "outputs": {
            "implement": {"commit_sha": _CANDIDATE},
            "checks": {"commit_sha": _CANDIDATE, "status": "pass", "passed": True},
            "acceptance": {
                "commit_sha": _CANDIDATE, "status": "evidence_failure", "passed": False,
                "findings": [], "reason": "quote_not_found",
            },
            "maintainability": {
                "commit_sha": _CANDIDATE, "status": "evidence_failure", "passed": False,
                "findings": [], "reason": "unknown_criterion",
                "unknown_criterion": "AC-05", "allowed_criteria": ["AC-01"],
            },
            "review_route": {
                "commit_sha": _CANDIDATE, "route": "evidence_failure",
                "review_errors": {"acceptance": "quote_not_found", "maintainability": "unknown_criterion"},
            },
        },
    }


def test_god_mode_retries_review_evidence_with_feedback(monkeypatch):
    monkeypatch.setattr(god_mode, "intake", _intake)
    plan = god_mode.build_recovery(
        parent_id="parent-run",
        template=_TEMPLATE,
        previous=_previous(),
        result=_review_evidence_failure(),
        error="Workflow reached terminal evidence_failed.",
        failed_node=None,
        failure_code=None,
    )
    assert plan["entry"] == "review"
    assert plan["action"] == "Review retry"
    assert plan["attempt"] == 1
    assert "implement" not in plan["workflow"].nodes
    assert "plan" not in plan["workflow"].nodes
    request = plan["request"]
    assert request["god_mode"] is True
    assert request["god_attempts"] == 1
    assert request["review_feedback"] == {
        "acceptance": {"reason": "quote_not_found"},
        "maintainability": {
            "reason": "unknown_criterion",
            "unknown_criterion": "AC-05",
            "allowed_criteria": ["AC-01"],
        },
    }
    assert plan["seed"]["implement"] == {"commit_sha": _CANDIDATE}
    assert "acceptance" not in plan["seed"] and "review_route" not in plan["seed"]


def test_god_mode_continues_repair_after_visit_budget(monkeypatch):
    monkeypatch.setattr(god_mode, "intake", _intake)
    result = {
        "outputs": {
            "repair": {"commit_sha": _CANDIDATE},
            "checks": {"commit_sha": _CANDIDATE, "status": "pass", "passed": True},
            "acceptance": {"commit_sha": _CANDIDATE, "status": "block", "passed": False, "findings": []},
            "maintainability": {"commit_sha": _CANDIDATE, "status": "block", "passed": False, "findings": []},
            "review_route": {"commit_sha": _CANDIDATE, "route": "actionable_failure"},
        }
    }
    plan = god_mode.build_recovery(
        parent_id="parent-run",
        template=_TEMPLATE,
        previous=_previous(1),
        result=result,
        error="Node repair exhausted its visit budget of 3.",
        failed_node="repair",
        failure_code="repair_visit_budget",
    )
    assert plan["entry"] == "repair"
    assert plan["action"] == "Continue repair"
    assert plan["attempt"] == 2
    assert "implement" not in plan["workflow"].nodes
    assert "repair" in plan["workflow"].nodes
    assert plan["seed"]["repair"] == {"commit_sha": _CANDIDATE}


def test_god_mode_stops_on_auth_and_attempt_limit(monkeypatch):
    monkeypatch.setattr(god_mode, "intake", _intake)
    auth = god_mode.build_recovery(
        parent_id="p", template=_TEMPLATE, previous=_previous(),
        result={"outputs": {}}, error="auth", failed_node="implement", failure_code="runner_auth",
    )
    assert "authentication" in auth["stop"]
    exhausted = god_mode.build_recovery(
        parent_id="p", template=_TEMPLATE, previous=_previous(god_mode.MAX_ATTEMPTS),
        result=_review_evidence_failure(), error="Workflow reached terminal evidence_failed.",
        failed_node=None, failure_code=None,
    )
    assert "3 automatic attempts" in exhausted["stop"]


def test_launch_god_recovery_starts_logged_continuation(monkeypatch, tmp_path):
    monkeypatch.setattr(god_mode, "intake", _intake)
    events = []
    started = []
    parent_run = {"graph": _TEMPLATE.model_dump(mode="json")}
    store = SimpleNamespace(
        get_run=lambda run_id: parent_run if run_id == "parent" else None,
        record_event=lambda *args: events.append(args),
    )
    monkeypatch.setattr(runtime, "get_store", lambda: store)
    monkeypatch.setattr(runtime, "_work_root", tmp_path)
    monkeypatch.setattr(runtime, "start_run", lambda graph, **kwargs: started.append((graph, kwargs)) or kwargs["run_id"])
    result = runtime._launch_god_recovery(
        "parent", _previous(), _review_evidence_failure(),
        "Workflow reached terminal evidence_failed.", None, None,
    )
    child = result["run_id"]
    graph, kwargs = started[0]
    assert kwargs["run_id"] == child and kwargs["mode"] == "feature"
    assert kwargs["inputs"]["_sdlc_feature"]["god_attempts"] == 1
    assert kwargs["inputs"][runtime.SEED_INPUT]["implement"] == {"commit_sha": _CANDIDATE}
    assert "review_route" not in kwargs["inputs"][runtime.SEED_INPUT]
    assert "implement" not in graph.nodes
    kind, data = events[0][2], events[0][5]
    assert kind == "god_mode.recovery" and data["run_id"] == child
    assert data["action"] == "Review retry" and data["attempt"] == 1


def test_god_mode_repairs_invalid_review_evidence_in_step(tmp_path, monkeypatch):
    from sdlc_graph.feature import FeatureActions
    from sdlc_graph.feature_review import REVIEW_POLICY, CandidateReview

    candidate = "b" * 40
    prompts = []

    class Runner:
        def inspect(self, request, schema):
            prompts.append(request.prompt)
            if len(prompts) == 1:
                return CandidateReview.model_validate({"findings": [{
                    "criterion": "AC-24", "requested_outcome": "Reject the bad criterion",
                    "constraint": None, "evidence": {"path": "example.py", "line": 1, "quote": "unique line"},
                }]})
            return CandidateReview.model_validate({"findings": [{
                "criterion": "AC-01", "requested_outcome": "Keep the verified behavior",
                "constraint": None, "evidence": {"path": "example.py", "line": 1, "quote": "unique line"},
            }]})

    def git(_repo, *args, **_kwargs):
        if "--name-only" in args:
            return b"example.py\0"
        return b"diff --git a/example.py b/example.py\n+unique line\n"

    monkeypatch.setattr(FeatureActions, "runner", property(lambda _self: Runner()))
    monkeypatch.setattr(FeatureActions, "policy", property(lambda _self: SimpleNamespace(allowed_paths=["*"])))
    monkeypatch.setattr(FeatureActions, "change_base", property(lambda _self: "a" * 40))
    monkeypatch.setattr("sdlc_graph.feature.WorktreeHarness._git", staticmethod(git))
    monkeypatch.setattr(
        "sdlc_graph.feature.WorktreeHarness.read_file",
        lambda _self, _commit, _path: "first line\nunique line\n",
    )
    actions = FeatureActions(
        "run", "root/2:review", 1, tmp_path,
        {
            "base_sha": "a" * 40, "review_policy": REVIEW_POLICY, "god_mode": True,
            "spec": {"title": "Example", "brief": "Brief", "acceptance": ["Requirement"]},
        },
        {"implement": {"commit_sha": candidate}},
    )
    result = actions._structured_review("acceptance")
    assert len(prompts) == 2
    assert "unknown_criterion" in prompts[1]
    assert "AC-24" in prompts[1] and "AC-01" in prompts[1]
    assert result.output["status"] == "block"
    assert result.output["findings"][0]["evidence"]["line"] == 2


def test_run_chain_follows_god_mode_continuations(monkeypatch):
    from contextlib import closing
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient
    from sdlc_graph import api

    now = datetime(2026, 12, 17, tzinfo=UTC)
    def row(rid, status, attempt, source=None):
        feature = {
            "spec": {"title": "Feature"}, "god_mode": True, "god_attempts": attempt,
            **({"proceed": {"source_run": source, "candidate": "c" * 40}} if source else {}),
        }
        return {
            "id": rid, "graph_id": "feature-bootstrap", "graph_name": "Feature",
            "graph_version": 2, "mode": "feature", "status": status, "step_count": 3,
            "created_at": now, "updated_at": now, "error": "evidence_failed",
            "inputs": {"_sdlc_feature": feature}, "approvals": [], "artifact_count": 1,
        }
    events = {
        "root": [{"kind": "god_mode.recovery", "data": {
            "run_id": "child", "action": "Review retry", "attempt": 1}}],
        "child": [],
    }
    artifacts = {
        "root": [{
            "kind": "feature-repair-progress",
            "data": {
                "attempt": 1, "strategy": "root_cause",
                "commit_before": "a" * 40, "commit_sha": "b" * 40,
                "changed_paths": ["packages/db/mail-transport.ts"],
                "corrections": [{
                    "id": "b-1", "criterion": "AC-01",
                    "requested_outcome": "Recover pending receipts", "status": "reported",
                }],
            },
        }],
        "child": [{
            "kind": "feature-review-route",
            "data": {
                "commit_sha": "d" * 40,
                "blocker_ledger": {
                    "commit_sha": "d" * 40, "open": [],
                    "cleared": [{"id": "b-1"}],
                },
            },
        }],
    }
    store = SimpleNamespace(
        list_run_history=lambda limit: [row("child", "failed", 1, "root"), row("root", "failed", 0)],
        get_events=lambda rid: events.get(rid, []),
        get_artifacts=lambda rid: artifacts.get(rid, []),
    )
    monkeypatch.setattr(api, "projects", dict)
    monkeypatch.setattr(api, "require_run", lambda _: {"id": "child"})
    monkeypatch.setattr("sdlc_graph.runtime.get_store", lambda: store)
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        response = client.get("/api/runs/00000000-0000-4000-8000-000000000001/chain")
    assert response.status_code == 200, response.text
    chain = response.json()
    assert chain["root"] == "root"
    assert [entry["id"] for entry in chain["runs"]] == ["root", "child"]
    assert chain["runs"][0]["god_event"]["action"] == "Review retry"
    assert chain["runs"][1]["lineage"]["source_run"] == "root"
    repair = chain["runs"][0]["repairs"][0]
    assert repair["strategy"] == "root_cause"
    assert repair["changed_paths"] == ["packages/db/mail-transport.ts"]
    assert repair["corrections"][0]["status"] == "resolved"
    assert chain["runs"][1]["blockers"]["resolved"] == 1


def test_partial_review_repair_uses_only_validated_findings_and_escalates(tmp_path, monkeypatch):
    from sdlc_graph.feature import FeatureActions
    from sdlc_graph.feature_review import (
        REVIEW_POLICY,
        checklist,
        route_reviews,
        update_blocker_ledger,
    )
    from sdlc_graph.harness import CodingResult

    a, b, c = (char * 40 for char in "abc")
    acceptance = ["Replay interrupted inbound delivery without duplicates."]
    agreed = checklist(acceptance)
    checks = lambda sha: {"commit_sha": sha, "status": "pass", "passed": True}

    def report(reviewer, sha, status, findings=None, reason=None):
        data = {
            "reviewer": reviewer,
            "commit_sha": sha,
            "checklist_digest": agreed["digest"],
            "status": status,
            "passed": status == "pass",
            "findings": findings or [],
        }
        if reason is not None:
            data["reason"] = reason
        return data

    valid_finding = {
        "criterion": "AC-01",
        "requested_outcome": "Recover pending inbound receipts through the worker entry point.",
        "constraint": None,
        "blocker_key": "inbound-processing-recovery",
        "evidence": {"path": "packages/db/mail-transport.ts", "line": 20, "quote": "if (receipt.status !== 'complete') {"},
    }
    invalid_finding = {
        **valid_finding,
        "criterion": "AC-24",
        "requested_outcome": "DO NOT USE INVALID FINDING",
    }
    first = {
        "acceptance": report("acceptance", a, "block", [valid_finding]),
        "maintainability": report("maintainability", a, "pass"),
    }
    ledger = update_blocker_ledger(route_reviews(a, agreed, checks(a), first), first)
    second_finding = {
        **valid_finding,
        "evidence": {"path": "packages/db/mail-transport.ts", "line": 21, "quote": "if (receipt.status !== 'complete') {"},
    }
    second = {
        "acceptance": report("acceptance", b, "evidence_failure", [invalid_finding], "unknown_criterion"),
        "maintainability": report("maintainability", b, "block", [second_finding]),
    }
    route = route_reviews(b, agreed, checks(b), second)
    partial_ledger = update_blocker_ledger(
        {**route, "blocker_ledger": ledger}, second, ledger
    )
    assert route["route"] == "actionable_failure" and route["partial_evidence"] is True

    prompts = []
    class Runner:
        def run(self, request):
            prompts.append(request.prompt)
            return CodingResult(
                operation_id=request.operation_id,
                base_sha=b,
                commit_sha=c,
                changed_paths=("apps/ingress/src/index.ts", "packages/db/mail-transport.ts"),
            )

    monkeypatch.setattr("sdlc_graph.feature.FeatureActions.runner", property(lambda _self: Runner()))
    monkeypatch.setattr("sdlc_graph.feature.FeatureActions.policy", property(lambda _self: SimpleNamespace(allowed_paths=["*"])))
    monkeypatch.setattr("sdlc_graph.feature.WorktreeHarness._git", staticmethod(lambda *_args, **_kwargs: b""))
    actions = FeatureActions("run", "root/1:repair", 1, tmp_path, {
        "review_policy": REVIEW_POLICY,
        "base_sha": a,
        "spec": {"title": "Inbound recovery", "brief": "Recover interrupted inbound delivery.", "acceptance": acceptance},
    }, {
        "implement": {"commit_sha": b},
        "checks": checks(b),
        **second,
        "review_route": {**route, "blocker_ledger": partial_ledger},
    })
    result = actions.repair()
    prompt = prompts[0]
    assert "Root-cause investigation" in prompt
    assert "validated_findings" in prompt and "incomplete_review_evidence" in prompt
    assert "Recover pending inbound receipts" in prompt
    assert "DO NOT USE INVALID FINDING" not in prompt
    progress = result.output["repair_progress"]
    assert progress["strategy"] == "root_cause"
    assert progress["changed_paths"] == ["apps/ingress/src/index.ts", "packages/db/mail-transport.ts"]
    assert progress["corrections"][0]["status"] == "repair_attempted"
    assert progress["corrections"][0]["id"] == partial_ledger["open"][0]["id"]
    assert [artifact.kind for artifact in result.artifacts] == [
        "feature-commit", "feature-repair-progress",
    ]


def test_god_mode_stops_when_the_same_candidate_fails_identically(monkeypatch):
    monkeypatch.setattr(god_mode, "intake", _intake)
    first = god_mode.build_recovery(
        parent_id="parent-run",
        template=_TEMPLATE,
        previous=_previous(),
        result=_review_evidence_failure(),
        error="Workflow reached terminal evidence_failed.",
        failed_node=None,
        failure_code=None,
    )
    previous = _previous(1)
    previous["god_last_failure"] = first["request"]["god_last_failure"]
    stopped = god_mode.build_recovery(
        parent_id="parent-run-2",
        template=_TEMPLATE,
        previous=previous,
        result=_review_evidence_failure(),
        error="Workflow reached terminal evidence_failed.",
        failed_node=None,
        failure_code=None,
    )
    assert "no progress" in stopped["stop"]

    changed = _review_evidence_failure()
    changed["outputs"]["implement"]["commit_sha"] = "d" * 40
    for key in ("acceptance", "maintainability", "review_route"):
        changed["outputs"][key]["commit_sha"] = "d" * 40
    progressed = god_mode.build_recovery(
        parent_id="parent-run-2",
        template=_TEMPLATE,
        previous=previous,
        result=changed,
        error="Workflow reached terminal evidence_failed.",
        failed_node=None,
        failure_code=None,
    )
    assert progressed["entry"] == "review"
    assert progressed["request"]["god_last_failure"] != previous["god_last_failure"]


def test_builtin_feature_flow_leaves_room_for_six_repair_cycles():
    assert _TEMPLATE.max_steps == 80
    assert _TEMPLATE.nodes["repair"].max_visits == 6


def test_stuck_repair_escalates_with_previous_attempts_and_concrete_requirements(tmp_path, monkeypatch):
    from sdlc_graph.feature import FeatureActions
    from sdlc_graph.feature_review import (
        REVIEW_POLICY,
        CandidateReview,
        blocker_identity,
        checklist,
    )
    from sdlc_graph.harness import CodingResult

    base, candidate, result_sha = (char * 40 for char in "acd")
    acceptance = ["Persist submissions and on-success changes atomically."]
    agreed = checklist(acceptance)
    finding_model = CandidateReview.model_validate({"findings": [{
        "criterion": "AC-01",
        "requested_outcome": "Implement concrete D1 persistence instead of interface-only methods.",
        "constraint": None,
        "blocker_key": "concrete-persistence",
        "evidence": {"path": "packages/mail-transport/index.ts", "line": 10, "quote": "await store.createFrozenSubmission(frozen);"},
    }]}).findings[0]
    finding = finding_model.model_dump()
    blocker_id = blocker_identity(finding_model)
    ledger = {
        "commit_sha": candidate,
        "checklist_digest": agreed["digest"],
        "open": [{
            "id": blocker_id,
            "criterion": "AC-01",
            "requested_outcome": finding["requested_outcome"],
            "evidence": finding["evidence"],
            "constraint": None,
            "reviewers": ["acceptance"],
            "first_seen_sha": base,
            "last_seen_sha": candidate,
            "review_count": 3,
        }],
        "cleared": [],
    }
    # Insert the finding into the ledger shape used by repair feedback. The
    # ledger read comes from review_route, so valid current review reports are
    # still supplied below.
    ledger["open"][0]["criterion"] = "AC-01"
    report = {
        "commit_sha": candidate, "checklist_digest": agreed["digest"],
        "status": "block", "passed": False, "findings": [finding],
    }
    prompts = []
    class Runner:
        def run(self, request):
            prompts.append(request.prompt)
            return CodingResult(
                operation_id=request.operation_id, base_sha=candidate,
                commit_sha=result_sha, changed_paths=("packages/mail-transport/store.ts",),
            )
    monkeypatch.setattr("sdlc_graph.feature.FeatureActions.runner", property(lambda _self: Runner()))
    monkeypatch.setattr("sdlc_graph.feature.FeatureActions.policy", property(lambda _self: SimpleNamespace(allowed_paths=["*"])))
    monkeypatch.setattr("sdlc_graph.feature.WorktreeHarness._git", staticmethod(lambda *_args, **_kwargs: b""))
    actions = FeatureActions("run", "root/1:repair", 1, tmp_path, {
        "review_policy": REVIEW_POLICY, "base_sha": base,
        "spec": {"title": "Mail transport", "brief": "Persist mail", "acceptance": acceptance},
    }, {
        "implement": {"commit_sha": candidate},
        "checks": {"commit_sha": candidate, "status": "pass", "passed": True},
        "acceptance": {"reviewer": "acceptance", **report},
        "maintainability": {
            "reviewer": "maintainability", "commit_sha": candidate,
            "checklist_digest": agreed["digest"], "status": "pass", "passed": True, "findings": [],
        },
        "review_route": {"commit_sha": candidate, "route": "actionable_failure", "blocker_ledger": ledger},
        "repair": {
            "commit_sha": candidate,
            "repair_progress": {
                "attempt": 5, "strategy": "root_cause", "changed_paths": ["packages/mail-transport/index.ts"],
                "corrections": [{"criterion": "AC-01"}],
            },
        },
    })
    repaired = actions.repair()
    prompt = prompts[0]
    assert "Stuck repair escalation" in prompt
    assert "previous_attempts" in prompt and "interfaces" in prompt and "mock" in prompt
    assert repaired.output["repair_progress"]["strategy"] == "stuck_recovery"
    assert repaired.output["repair_progress"]["attempt"] == 6
    history = repaired.output["repair_history"]
    assert [item["attempt"] for item in history] == [5, 6]
    assert history[-1]["changed_paths"] == ["packages/mail-transport/store.ts"]


def test_god_mode_stops_when_the_same_mature_blockers_survive_an_attempt(monkeypatch):
    monkeypatch.setattr(god_mode, "intake", _intake)
    result = _review_evidence_failure()
    result["outputs"]["review_route"]["blocker_ledger"] = {
        "open": [{"id": "b-stuck", "review_count": 3}],
    }
    first = god_mode.build_recovery(
        parent_id="parent-run", template=_TEMPLATE, previous=_previous(),
        result=result, error="Workflow reached terminal evidence_failed.",
        failed_node=None, failure_code=None,
    )
    assert first["request"]["god_stuck_blockers"] == ["b-stuck"]
    previous = _previous(1)
    previous["god_stuck_blockers"] = ["b-stuck"]
    stopped = god_mode.build_recovery(
        parent_id="parent-run-2", template=_TEMPLATE, previous=previous,
        result=result, error="Workflow reached terminal evidence_failed.",
        failed_node=None, failure_code=None,
    )
    assert "same validated blockers remain" in stopped["stop"]
