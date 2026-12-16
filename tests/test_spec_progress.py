from pathlib import Path
from types import SimpleNamespace

from sdlc_graph.feature import FeatureActions
from sdlc_graph.spec_progress import (
    END,
    START,
    record_progress,
    recorded_progress,
)


def _feature() -> dict:
    return {
        "openspec_source": {
            "change": "build-stratus-edge-suite",
            "requirements": [23],
        },
        "spec": {
            "acceptance": [
                "Selection 23 (ADDED): Inbound SMTP ingestion",
            ],
        },
    }


def _tasks(checkout: Path) -> Path:
    path = checkout / "openspec/changes/build-stratus-edge-suite/tasks.md"
    if path.exists():
        return path
    path.parent.mkdir(parents=True)
    path.write_text(
        "## 1. Inbound\n\n"
        "- [ ] Stage and hand off inbound mail [requirement:23]\n"
        "- [x] Keep unrelated delivery work checked [requirement:24]\n"
        "- [ ] Unmapped documentation task\n",
        encoding="utf-8",
    )
    return path


def test_record_progress_checks_explicit_tasks_and_records_requirement(tmp_path):
    tasks = _tasks(tmp_path)
    accepted = {"handoff": "apply", "commit_sha": "e" * 40}
    effect = record_progress(tmp_path, _feature(), "run-1", accepted)
    assert effect["status"] == "updated"
    assert effect["path"] == "openspec/changes/build-stratus-edge-suite/tasks.md"
    assert effect["requirements"] == [{"id": 23, "name": "Inbound SMTP ingestion"}]
    assert [task["requirement"] for task in effect["checked_tasks"]] == [23]
    text = tasks.read_text(encoding="utf-8")
    assert "- [x] Stage and hand off inbound mail [requirement:23]" in text
    assert "- [x] Keep unrelated delivery work checked [requirement:24]" in text
    assert "- [ ] Unmapped documentation task" in text
    assert text.count(START) == 1 and text.count(END) == 1
    assert "\n\n\n" not in text
    assert "Requirement 23 — Inbound SMTP ingestion" in text

    # Re-recording is idempotent and preserves one managed block.
    record_progress(tmp_path, _feature(), "run-1", accepted)
    again = tasks.read_text(encoding="utf-8")
    assert again.count(START) == 1
    assert again.count("Requirement 23 — Inbound SMTP ingestion") == 1
    fallback = recorded_progress(tmp_path, _feature(), "run-1")
    assert fallback is not None
    assert fallback["status"] == "updated"
    assert fallback["requirements"] == [{"id": 23, "name": "Inbound SMTP ingestion"}]


def test_record_progress_skips_without_modifying_patch_handoffs_or_missing_tasks(tmp_path):
    tasks = _tasks(tmp_path)
    before = tasks.read_text(encoding="utf-8")
    skipped = record_progress(
        tmp_path, _feature(), "run-patch", {"handoff": "patch", "commit_sha": "e" * 40}
    )
    assert skipped["status"] == "skipped"
    assert "applied or committed" in skipped["reason"]
    assert tasks.read_text(encoding="utf-8") == before

    other = tmp_path / "other"
    other.mkdir()
    missing = record_progress(
        other, _feature(), "run-missing", {"handoff": "apply", "commit_sha": "e" * 40}
    )
    assert missing["status"] == "skipped"
    assert "tasks.md" in missing["reason"]


def test_feature_spec_progress_action_emits_outcome_artifact(tmp_path, monkeypatch):
    _tasks(tmp_path)
    monkeypatch.setattr(
        FeatureActions,
        "policy",
        property(lambda _self: SimpleNamespace(checkout=tmp_path)),
    )
    actions = FeatureActions(
        "run-1",
        "root/1:spec_progress",
        1,
        tmp_path,
        {**_feature(), "spec": {"title": "Inbound", "brief": "Brief", **_feature()["spec"]}},
        {"accept": {"handoff": "commit", "commit_sha": "f" * 40}},
    )
    result = actions.spec_progress()
    assert result.output["status"] == "updated"
    assert result.output["handoff"] == "commit"
    assert result.artifacts[0].kind == "feature-spec-progress"
    assert "Inbound SMTP ingestion" in _tasks(tmp_path).read_text(encoding="utf-8")
