"""Create portable OpenSpec change documents from the human spec and automated plan."""

import io
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def _line(value: str) -> str:
    return " ".join(value.split()).strip()


def spec_documents(title: str, brief: str, acceptance: list[str]) -> dict[str, str]:
    scenarios = "\n\n".join(
        f"#### Scenario: Acceptance criterion {index}\n"
        "- **WHEN** the feature is exercised under the conditions of this criterion\n"
        f"- **THEN** the implementation satisfies: {_line(item)}"
        for index, item in enumerate(acceptance, start=1)
    )
    return {
        "proposal.md": (
            f"# {_line(title)}\n\n## Why\n\n"
            + "\n".join(f"> {line}" for line in brief.splitlines())
            + "\n\n## What Changes\n\nThe feature implements the accepted scope below.\n\n"
            "## Capabilities\n\n### New Capabilities\n\n"
            "- `feature`: The behavior described by the submitted feature spec.\n\n"
            "### Modified Capabilities\n\n## Impact\n\n"
            "The implementation plan identifies the code and verification affected by this change.\n"
        ),
        "specs/feature/spec.md": (
            "## ADDED Requirements\n\n"
            f"### Requirement: {_line(title)}\n"
            "The implementation SHALL satisfy each acceptance criterion below.\n\n"
            f"{scenarios}\n"
        ),
    }


def design_documents(
    summary: str, tasks: list[str], verification: list[str]
) -> dict[str, str]:
    return {
        "design.md": (
            "## Design\n\n"
            + "\n".join(f"> {line}" for line in summary.splitlines())
            + "\n\n## Verification\n\n"
            + "".join(f"- {_line(item)}\n" for item in verification)
        ),
        "tasks.md": "## 1. Implementation\n\n"
        + "".join(
            f"- [ ] 1.{index} {_line(item)}\n"
            for index, item in enumerate(tasks, start=1)
        ),
    }


def change_archive(
    run_id: str, title: str, spec: dict, plan: dict
) -> tuple[str, bytes]:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower())[:45].strip("-") or "feature"
    change = f"{slug}-{run_id[:8]}"
    root = f"openspec/changes/{change}"
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        # Known paths and fixed metadata make this a repeatable artifact.
        documents = {
            ".openspec.yaml": "schema: spec-driven\n",
            "proposal.md": spec["proposal.md"],
            "specs/feature/spec.md": spec["specs/feature/spec.md"],
            "design.md": plan["design.md"],
            "tasks.md": plan["tasks.md"],
        }
        for path, content in documents.items():
            archive.writestr(
                ZipInfo(f"{root}/{path}"), content, compress_type=ZIP_DEFLATED
            )
    return change, data.getvalue()
