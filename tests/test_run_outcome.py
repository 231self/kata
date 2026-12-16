from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sdlc_graph import api, runtime
from sdlc_graph.feature_review import checklist
from sdlc_graph.harness import WorktreeHarness


def test_outcome_reports_net_changes_and_current_review_evidence(tmp_path, monkeypatch):
    run_id = str(uuid4())
    repo = tmp_path / "features" / run_id / "repository.git"
    repo.mkdir(parents=True)
    git = WorktreeHarness._git
    git(repo, "init")
    for name in ("candidate.txt", "reverted.txt", "old.txt", "delete.txt"):
        (repo / name).write_text(f"Original {name}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Saved base")
    base = git(repo, "rev-parse", "HEAD").strip().decode()
    (repo / "reverted.txt").write_text("Temporary repair\n")
    git(repo, "commit", "-am", "First attempt")
    intermediate = git(repo, "rev-parse", "HEAD").strip().decode()
    (repo / "candidate.txt").write_text("Final candidate\n")
    (repo / "reverted.txt").write_text("Original reverted.txt\n")
    (repo / "old.txt").rename(repo / "new.txt")
    (repo / "delete.txt").unlink()
    (repo / "added[1].txt").write_text("New content\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "Final attempt")
    candidate = git(repo, "rev-parse", "HEAD").strip().decode()
    criteria = ["One verified requirement", "One blocked requirement"]
    review = {
        "commit_sha": candidate,
        "checklist_digest": checklist(criteria)["digest"],
    }
    outputs = {
        "implement": {"commit_sha": intermediate},
        "repair": {"commit_sha": candidate},
        "checks": {"commit_sha": candidate, "status": "pass", "passed": True},
        "acceptance": {
            **review,
            "reviewer": "acceptance",
            "status": "block",
            "passed": False,
            "findings": [
                {
                    "criterion": "AC-02",
                    "requested_outcome": "Retain the expected value",
                    "constraint": None,
                    "evidence": {
                        "path": "candidate.txt",
                        "line": 1,
                        "quote": "Final candidate",
                    },
                }
            ],
        },
        "maintainability": {
            **review,
            "reviewer": "maintainability",
            "status": "pass",
            "passed": True,
            "findings": [],
        },
    }
    source = {
        "excluded_requirements": [
            {"id": 3, "name": "Live trial", "path": "mail/spec.md"}
        ]
    }
    run = {
        "id": run_id,
        "mode": "feature",
        "status": "failed",
        "result": {"outputs": outputs},
        "inputs": {
            "_sdlc_feature": {
                "base_sha": base,
                "spec": {"acceptance": criteria},
                "openspec_source": source,
            }
        },
    }
    artifacts = [
        {
            "id": "checks",
            "node_id": "checks",
            "kind": "feature-checks",
            "name": "Candidate checks",
            "data": outputs["checks"],
        },
        {
            "id": "old",
            "node_id": "checks",
            "kind": "feature-checks",
            "name": "Earlier checks",
            "data": {"commit_sha": intermediate},
        },
    ]
    monkeypatch.setenv("SDLC_WORK_ROOT", str(tmp_path))
    monkeypatch.setattr(
        runtime,
        "get_store",
        lambda: SimpleNamespace(
            get_run=lambda _: run,
            get_artifacts=lambda _: artifacts,
        ),
    )
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        url = f"/api/runs/{run_id}/outcome"
        response = client.get(url)
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert outcome["candidate"] == candidate
        assert [row["status"] for row in outcome["requirements"]] == [
            "verified",
            "blocked",
        ]
        assert outcome["requirements"][1]["findings"][0]["path"] == "candidate.txt"
        assert outcome["out_of_scope"] == source["excluded_requirements"]
        assert outcome["evidence"] == [{"id": "checks", "label": "Candidate checks"}]
        assert outcome["handoff"] is None
        assert outcome["spec_progress"]["status"] == "not_recorded"
        assert outcome["file_count"] == 4
        assert {item["path"]: item["status"] for item in outcome["files"]} == {
            "added[1].txt": "A",
            "candidate.txt": "M",
            "delete.txt": "D",
            "new.txt": "R",
        }
        index = next(
            i
            for i, item in enumerate(outcome["files"])
            if item["path"] == "added[1].txt"
        )
        assert "+New content" in client.get(url, params={"file": index}).json()["text"]
        index = next(
            i for i, item in enumerate(outcome["files"]) if item["path"] == "new.txt"
        )
        assert (
            "rename from old.txt"
            in client.get(url, params={"file": index}).json()["text"]
        )
        assert client.get(url, params={"file": 20}).status_code == 404

        outputs["checks"] = {**outputs["checks"], "commit_sha": intermediate}
        outcome = client.get(url).json()
        assert [item["status"] for item in outcome["requirements"]] == [
            "not_verified",
            "not_verified",
        ]
        assert outcome["evidence"] == []


def test_partial_review_does_not_verify_unreviewed_requirements():
    from sdlc_graph.run_outcome import requirement_outcome

    candidate = "a" * 40
    acceptance = ["First requirement", "Second requirement"]
    agreed = checklist(acceptance)
    outputs = {
        "checks": {"commit_sha": candidate, "status": "pass", "passed": True},
        "acceptance": {
            "reviewer": "acceptance", "commit_sha": candidate,
            "checklist_digest": agreed["digest"], "status": "evidence_failure",
            "passed": False, "findings": [], "reason": "unknown_criterion",
        },
        "maintainability": {
            "reviewer": "maintainability", "commit_sha": candidate,
            "checklist_digest": agreed["digest"], "status": "block", "passed": False,
            "findings": [{
                "criterion": "AC-02", "requested_outcome": "Keep the second requirement",
                "constraint": None,
                "evidence": {"path": "example.py", "line": 1, "quote": "example"},
            }],
        },
    }
    outcome = requirement_outcome(
        {"spec": {"acceptance": acceptance}}, outputs, candidate, []
    )
    assert [row["status"] for row in outcome["requirements"]] == [
        "not_verified", "blocked",
    ]
    assert outcome["requirements"][1]["findings"][0]["reviewer"] == "maintainability"
