import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sdlc_graph import api, runtime
from sdlc_graph.feature import FEATURE_INPUT, FeatureProject
from sdlc_graph.graph import load_graph
from sdlc_graph.harness import WorktreeHarness
from sdlc_graph.openspec_import import OpenSpecError, list_changes, read_change

CHANGE = "export-invoices"
DELTA = """## ADDED Requirements

### Requirement: Export selected invoices
The system SHALL export selected invoices as CSV.

#### Scenario: Selection is empty
- **WHEN** the selection is empty
- **THEN** the CSV contains only a header

```markdown
### Requirement: Not a real requirement
```

## MODIFIED Requirements

### Requirement: Include payment totals
The CSV SHALL include totals in cents.

## REMOVED Requirements

### Requirement: Export XML
**Reason**: CSV replaces XML.

## RENAMED Requirements

- FROM: `### Requirement: Legacy export`
- TO: `### Requirement: Invoice export`
"""


def _delta(checkout):
    return checkout / "openspec" / "changes" / CHANGE / "specs" / "invoices" / "spec.md"


@pytest.fixture
def checkout(tmp_path):
    git = WorktreeHarness._git
    git(tmp_path, "init", "-b", "main")
    git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "Base",
    )
    delta = _delta(tmp_path)
    delta.parent.mkdir(parents=True)
    delta.write_text(DELTA)
    return tmp_path


def test_imports_delta_blocks_and_ignores_archive_and_links(checkout):
    changes = checkout / "openspec" / "changes"
    (changes / "archive").mkdir()
    (changes / "linked-change").symlink_to(changes / CHANGE, target_is_directory=True)
    assert list_changes(checkout) == [CHANGE]
    change = read_change(checkout, CHANGE)
    assert [item.operation for item in change.requirements] == [
        "ADDED",
        "MODIFIED",
        "REMOVED",
        "RENAMED",
    ]
    assert change.requirements[-1].name == "Legacy export → Invoice export"
    assert "#### Scenario: Selection is empty" in change.requirements[0].markdown
    assert change.requirements[0].path == "specs/invoices/spec.md"
    delta = _delta(checkout)
    outside = checkout / "outside.md"
    outside.write_text(DELTA)
    delta.unlink()
    delta.symlink_to(outside)
    with pytest.raises(OpenSpecError, match="regular UTF-8 files"):
        read_change(checkout, CHANGE)
    with pytest.raises(OpenSpecError):
        read_change(checkout, "../outside")


def test_discovers_changes_under_docs_and_prefers_the_repo_root_for_duplicates(
    checkout,
):
    original = _delta(checkout)
    under_docs = checkout / "docs" / original.relative_to(checkout)
    under_docs.parent.mkdir(parents=True)
    under_docs.write_text(
        DELTA.replace("Export selected invoices", "Export open invoices")
    )
    assert list_changes(checkout) == [CHANGE]
    assert read_change(checkout, CHANGE).source == f"openspec/changes/{CHANGE}"
    original.unlink()
    (checkout / "openspec" / "changes" / CHANGE).rename(checkout / "original-change")
    assert list_changes(checkout) == [CHANGE]
    change = read_change(checkout, CHANGE)
    assert change.source == f"docs/openspec/changes/{CHANGE}"
    assert change.requirements[0].name == "Export open invoices"


def test_feature_launch_snapshots_only_selected_requirements(checkout, monkeypatch):
    project = FeatureProject(
        checkout=checkout,
        name="Invoices",
        allowed_paths=["src"],
        check_image="fixture:local",
        checks=[{"name": "Tests", "argv": ["true"]}],
    )
    monkeypatch.setattr(api, "projects", lambda: {"invoices": project})
    monkeypatch.setattr("sdlc_graph.feature.projects", lambda: {"invoices": project})
    monkeypatch.setenv("SDLC_PI_EXECUTABLE", "true")
    queued = []

    def capture(workflow, *, mode, inputs):
        queued.append(inputs[FEATURE_INPUT])
        return "00000000-0000-0000-0000-000000000001"

    monkeypatch.setattr(runtime, "start_run", capture)
    workflow = load_graph(
        Path(__file__).resolve().parents[1] / "workflows/feature.yaml"
    )
    monkeypatch.setattr(runtime, "get_graph", lambda _: workflow)
    base = "/api/feature-projects/invoices/openspec"
    with closing(TestClient(api.app, base_url="http://127.0.0.1")) as client:
        assert client.get(base).json() == {"changes": [CHANGE]}
        assert client.get(base.replace("invoices", "unknown")).status_code == 404
        detail = client.get(f"{base}/{CHANGE}").json()
        assert len(detail["requirements"]) == 4
        source = {"change": CHANGE, "digest": detail["digest"], "requirements": [1]}
        payload = {"project": "invoices", "openspec": source}
        assert client.post("/api/features", json=payload).status_code == 202
        spec = queued[0]["spec"]
        assert "CSV contains only a header" in spec["brief"]
        assert "totals in cents" not in spec["brief"]
        assert "Export XML" not in spec["brief"]
        assert len(spec["acceptance"]) == 1
        excluded = queued[0]["openspec_source"]["excluded_requirements"]
        assert [item["id"] for item in excluded] == [
            item["id"] for item in detail["requirements"]
            if item["id"] != 1 and item["path"] == detail["requirements"][0]["path"]
        ]
        assert {**source, "excluded_requirements": excluded} == queued[0]["openspec_source"]
        assert (
            client.post("/api/features", json={**payload, "spec": spec}).status_code
            == 422
        )
        assert (
            client.post(
                "/api/features",
                json={**payload, "openspec": {**source, "requirements": [1, 1]}},
            ).status_code
            == 422
        )
        _delta(checkout).write_text(
            DELTA.replace("only a header", "a header and footer")
        )
        response = client.post("/api/features", json=payload)
        assert response.status_code == 409
        assert len(queued) == 1

        markdown = "## Requirements\n### Requirement: Provide CSV\nReturn CSV.\n### Requirement: Provide PDF\nReturn PDF."
        preview = client.post(
            "/api/feature-spec/openspec-preview", json={"markdown": markdown}
        )
        assert preview.status_code == 200
        assert [item["operation"] for item in preview.json()["requirements"]] == [
            "EXISTING",
            "EXISTING",
        ]
        provided = {
            "change": "imported-spec",
            "digest": preview.json()["digest"],
            "requirements": [1],
            "markdown": markdown,
        }
        assert (
            client.post(
                "/api/features", json={"project": "unknown", "openspec": provided}
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/features", json={"project": "invoices", "openspec": provided}
            ).status_code
            == 202
        )
        assert queued[1]["spec"]["title"] == "Provide CSV"
        assert "Return CSV." in queued[1]["spec"]["brief"]
        assert "Return PDF." not in json.dumps(queued[1])
        assert "markdown" not in queued[1]["openspec_source"]
        assert queued[1]["openspec_source"]["origin"] == "provided_markdown"
        assert queued[1]["openspec_source"]["excluded_requirements"][0]["name"] == "Provide PDF"
