"""Record applied OpenSpec delivery progress without changing requirement text."""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

from .openspec_import import CHANGE_ROOTS

START = "<!-- kata:spec-progress:start -->"
END = "<!-- kata:spec-progress:end -->"
STATE = re.compile(r"<!-- kata:spec-progress:state (\{.*?\}) -->")
TASK = re.compile(
    r"^(\s*[-*]\s+)\[([ xX])\](.*?)(\s+\[requirement:(\d+)\]\s*)$"
)
SELECTION = re.compile(r"^Selection (\d+) \([^)]+\): (.+)$")


def selected_requirements(feature: dict) -> tuple[str, list[dict]] | None:
    source = feature.get("openspec_source")
    if not isinstance(source, dict) or not isinstance(source.get("change"), str):
        return None
    selected = source.get("requirements")
    if not isinstance(selected, list) or not all(
        isinstance(item, int) and not isinstance(item, bool) for item in selected
    ):
        return None
    names = {}
    spec = feature.get("spec")
    for line in (spec.get("acceptance") if isinstance(spec, dict) else []) or []:
        if isinstance(line, str) and (match := SELECTION.match(line)):
            names[int(match.group(1))] = match.group(2)
    return source["change"], [
        {"id": requirement_id, "name": names.get(requirement_id, f"Requirement {requirement_id}")}
        for requirement_id in selected
    ]


def _tasks_path(checkout: Path, change: str) -> tuple[Path, str] | None:
    root = checkout.resolve()
    for prefix in CHANGE_ROOTS:
        candidate = root / prefix / change / "tasks.md"
        try:
            if candidate.is_symlink():
                continue
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
            if resolved.is_file():
                return resolved, f"{prefix}/{change}/tasks.md"
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _read_text(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("tasks.md is not a regular file")
        with os.fdopen(fd, "r", encoding="utf-8", newline="") as file:
            data = file.read(1_048_577)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    if len(data) > 1_048_576:
        raise ValueError("tasks.md is too large")
    return data


def _write_text(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
        file.write(text)


def _read_state(block: str | None) -> dict[int, dict]:
    if not block or not (match := STATE.search(block)):
        return {}
    try:
        state = json.loads(match.group(1))
    except (TypeError, ValueError):
        return {}
    entries = state.get("entries") if isinstance(state, dict) else None
    if not isinstance(entries, list):
        return {}
    result = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("id"), int):
            result[entry["id"]] = entry
    return result


def _render_block(entries: dict[int, dict]) -> str:
    lines = [
        START,
        "## Kata delivery progress",
        "",
        "_Recorded from accepted, applied Kata runs. Requirement text is unchanged._",
        "",
    ]
    for requirement_id in sorted(entries):
        entry = entries[requirement_id]
        lines.append(
            f"- [x] Requirement {requirement_id} — {entry['name']} — verified and applied; "
            f"run `{entry['run_id']}`, candidate `{entry['candidate'][:8]}`."
        )
    lines.append(f"<!-- kata:spec-progress:state {json.dumps({'entries': list(entries.values())}, sort_keys=True)} -->")
    lines.append(END)
    return "\n".join(lines)


def record_progress(
    checkout: Path, feature: dict, run_id: str, accepted: dict
) -> dict:
    """Update tasks.md after an accepted handoff that modified the checkout."""
    selected = selected_requirements(feature)
    if selected is None:
        return {
            "status": "skipped",
            "reason": "This run is not linked to an OpenSpec change.",
            "requirements": [],
            "checked_tasks": [],
        }
    change, requirements = selected
    handoff = accepted.get("handoff")
    if handoff not in {"apply", "commit"}:
        return {
            "status": "skipped",
            "change": change,
            "requirements": requirements,
            "checked_tasks": [],
            "reason": "Spec progress is written only when the verified candidate is applied or committed to the source checkout.",
        }
    located = _tasks_path(checkout, change)
    if located is None:
        return {
            "status": "skipped",
            "change": change,
            "requirements": requirements,
            "checked_tasks": [],
            "reason": f"No tasks.md was found for OpenSpec change {change}.",
        }
    path, relative = located
    try:
        text = _read_text(path)
    except (OSError, UnicodeError, ValueError):
        return {
            "status": "failed",
            "change": change,
            "path": relative,
            "requirements": requirements,
            "checked_tasks": [],
            "reason": "Could not read the OpenSpec tasks file.",
        }
    block_match = re.search(rf"{re.escape(START)}.*?{re.escape(END)}", text, re.DOTALL)
    entries = _read_state(block_match.group(0) if block_match else None)
    without_block = text
    if block_match:
        without_block = (text[:block_match.start()] + text[block_match.end():])
    without_block = re.sub(r"\n{3,}", "\n\n", without_block).rstrip()
    completed = {item["id"] for item in requirements}
    checked = []
    out_lines = []
    for line in without_block.splitlines(keepends=True):
        match = TASK.match(line.rstrip("\r\n"))
        if match and int(match.group(5)) in completed:
            prefix, mark, body, marker = match.groups()[:4]
            ending = line[len(line.rstrip("\r\n")):]
            out_lines.append(f"{prefix}[x]{body}{marker}{ending}")
            if mark.lower() != "x":
                checked.append({
                    "requirement": int(match.group(5)),
                    "line": f"{prefix}[x]{body}{marker}".strip(),
                })
        else:
            out_lines.append(line)
    updated_at = datetime.now(UTC).isoformat()
    commit_sha = str(accepted.get("commit_sha") or "")
    for item in requirements:
        entries[item["id"]] = {
            "id": item["id"],
            "name": item["name"],
            "run_id": run_id,
            "candidate": commit_sha,
            "handoff": handoff,
            "updated_at": updated_at,
        }
    newline = "\r\n" if "\r\n" in text else "\n"
    new_text = "".join(out_lines).rstrip()
    if new_text:
        new_text += newline + newline
    new_text += _render_block(entries).replace("\n", newline) + newline
    try:
        _write_text(path, new_text)
    except OSError:
        return {
            "status": "failed",
            "change": change,
            "path": relative,
            "requirements": requirements,
            "checked_tasks": [],
            "reason": "Could not write the OpenSpec tasks file.",
        }
    return {
        "status": "updated",
        "change": change,
        "path": relative,
        "run_id": run_id,
        "candidate": commit_sha,
        "handoff": handoff,
        "requirements": requirements,
        "checked_tasks": checked,
        "reason": None if checked else "No explicitly mapped [requirement:N] tasks were checked; added the requirement progress entry.",
        "updated_at": updated_at,
    }


def recorded_progress(checkout: Path, feature: dict, run_id: str) -> dict | None:
    """Read a managed progress entry for an older run from tasks.md."""
    selected = selected_requirements(feature)
    if selected is None:
        return None
    change, _requirements = selected
    located = _tasks_path(checkout, change)
    if located is None:
        return None
    path, relative = located
    try:
        text = _read_text(path)
    except (OSError, UnicodeError, ValueError):
        return None
    block_match = re.search(rf"{re.escape(START)}.*?{re.escape(END)}", text, re.DOTALL)
    if not block_match:
        return None
    entries = _read_state(block_match.group(0))
    matched = [entry for entry in entries.values() if entry.get("run_id") == run_id]
    if not matched:
        return None
    requirements = [
        {"id": entry["id"], "name": entry["name"]}
        for entry in sorted(matched, key=lambda item: item["id"])
    ]
    candidate = matched[0].get("candidate")
    return {
        "status": "updated",
        "change": change,
        "path": relative,
        "run_id": run_id,
        "candidate": candidate,
        "handoff": matched[0].get("handoff"),
        "requirements": requirements,
        "checked_tasks": [],
        "reason": None,
        "updated_at": matched[0].get("updated_at"),
    }
