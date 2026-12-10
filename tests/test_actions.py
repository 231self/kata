from concurrent.futures import ThreadPoolExecutor
from itertools import count

import pytest
from sdlc_graph.actions import (
    FixtureActions,
    FixtureError,
    _arithmetic,
    _formula,
    execute_action,
)
from sdlc_graph.harness import CodexHarness, CodingResult


def test_fixture_routes_by_real_findings_and_releases_two_candidates(tmp_path):
    outputs = {}
    steps = count(1)

    def invoke(handler, *, node=None, attempt=1, step_id=None, **params):
        result = execute_action(
            handler,
            run_id="fixture-test",
            step_id=step_id or f"step-{next(steps)}",
            attempt=attempt,
            mode="demo",
            work_root=tmp_path,
            inputs={},
            outputs=outputs,
            params=params,
            artifact_ids=[],
        )
        assert result.artifacts
        outputs[node or handler] = result.output
        return result.output

    def develop():
        invoke("design")
        invoke("plan")
        with ThreadPoolExecutor(max_workers=2) as pool:
            application = pool.submit(
                invoke, "implement", node="implement_application", track="application"
            )
            configuration = pool.submit(
                invoke,
                "implement",
                node="implement_configuration",
                track="configuration",
            )
            app, config = application.result(), configuration.result()
        assert app["base_sha"] == config["base_sha"]
        assert app["commit_sha"] != config["commit_sha"]
        integration = invoke("integrate")
        assert integration["contributing_commits"] == [
            app["commit_sha"],
            config["commit_sha"],
        ]

    def review():
        return invoke("architecture_review"), invoke("security_review")

    assert invoke("requirements")["max_items"] == 20
    develop()
    first_quality = invoke("test")
    assert not first_quality["passed"]
    assert any(
        check.get("expected") == 1 and check.get("actual") == 0
        for check in first_quality["checks"]
    )

    invoke("revise_implementation")
    assert invoke("test")["passed"]
    architecture, security = review()
    assert not architecture["passed"]
    assert not security["passed"]
    assert architecture["reviewer"] != security["reviewer"]
    invoke("revise_design")
    develop()
    assert invoke("test")["passed"]
    assert not review()[1]["passed"]

    invoke("revise_security")
    with pytest.raises(FixtureError, match="evidence is missing or stale"):
        invoke("package")
    assert invoke("test")["passed"]
    assert all(verdict["passed"] for verdict in review())
    first_package = invoke("package")
    outputs["approve"] = {"approved": False}
    with pytest.raises(FixtureError, match="requires a recorded human approval"):
        invoke("release")
    outputs["approve"] = {
        "approved": True,
        "approval_id": "a-1",
        "artifact_ids": ["candidate-1"],
    }
    first_release = invoke("release", step_id="release-1")
    assert invoke("release", step_id="release-1", attempt=2) == first_release
    assert first_release["manifest_sha256"] == first_package["manifest_sha256"]
    assert invoke("telemetry")["follow_up"] is True

    assert invoke("requirements")["max_items"] == 40
    develop()
    assert invoke("test")["passed"]
    assert all(verdict["passed"] for verdict in review())
    second_package = invoke("package")
    outputs["approve"] = {
        "approved": True,
        "approval_id": "a-2",
        "artifact_ids": ["candidate-2"],
    }
    second_release = invoke("release")
    assert second_release["manifest_sha256"] != first_release["manifest_sha256"]
    assert second_release["commit_sha"] == second_package["commit_sha"]
    assert invoke("telemetry")["follow_up"] is False
    assert len(list(tmp_path.glob("fixture-runs/*/releases/*.json"))) == 2


def test_observations_influence_requirements_without_carrying_prompt_text(tmp_path):
    inputs = {
        "feedback": [
            {
                "id": "metric-1",
                "metric": "queue.max_items",
                "value": 65.0,
                "detail": "free-form",
            },
            {"id": "metric-2", "metric": "queue.max_items", "value": 10001},
            {"id": "metric-3", "metric": "queue.max_items", "value": 99.5},
            {"id": "metric-4", "metric": "unrelated.metric", "value": 100},
        ],
    }
    result = FixtureActions(
        "test", "requirements", "demo", tmp_path, inputs, {}, {}
    ).requirements()
    assert result.output["max_items"] == 65
    assert result.output["feedback_ids"] == ["metric-1"]
    assert "free-form" not in str(result)


def test_verifier_does_not_execute_candidate_python():
    formula = _formula(
        "def batches(items, batch_size):\n    return int(items / batch_size)\n", None
    )
    with pytest.raises(FixtureError, match="unsupported expression"):
        _arithmetic(formula, {"items": 4, "batch_size": 2})
    with pytest.raises(FixtureError, match="single batches"):
        _formula("from other_module import batches\n", None)


def test_codex_retries_rejected_contribution_in_a_new_operation(tmp_path, monkeypatch):
    operations = []

    def codex(_self, request):
        operations.append(request.operation_id)
        path = (
            "outside-track.txt"
            if request.operation_id.endswith("-1")
            else "policy.json"
        )
        return CodingResult(
            operation_id=request.operation_id,
            base_sha="demo-base",
            commit_sha="demo-candidate",
            changed_paths=(path,),
        )

    monkeypatch.setattr(CodexHarness, "run", codex)

    def implement(attempt):
        return execute_action(
            "implement",
            run_id="test",
            step_id="configuration",
            attempt=attempt,
            mode="codex",
            work_root=tmp_path,
            inputs={},
            outputs={
                "plan": {
                    "base_sha": "demo-base",
                    "max_items": 20,
                    "metadata_only": True,
                }
            },
            params={"track": "configuration"},
            artifact_ids=[],
        )

    with pytest.raises(FixtureError, match="outside its assigned development track"):
        implement(1)
    assert implement(2) == implement(2)
    assert operations == [
        "configuration/attempt-1",
        "configuration/attempt-2",
        "configuration/attempt-2",
    ]
