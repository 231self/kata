#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Kata's guarded file sessions."""

import json
import sys
from pathlib import Path

EXCLUDED = {"..", ".git", ".jj", ".kata", ".claude", ".ssh"}


def regular(root, target):
    try:
        parts = target.relative_to(root).parts
    except ValueError:
        return False
    current = root
    for part in parts:
        name = part.casefold()
        if name in EXCLUDED or name.startswith(".env"):
            return False
        current /= part
        if current.is_symlink():
            return False
    return target.resolve().is_relative_to(root)


def allowed(event, write):
    tool = event.get("tool_name")
    root = Path.cwd().resolve()
    if Path(event.get("cwd", "")).resolve() != root:
        return False
    path = event.get("tool_input", {}).get("file_path")
    if not isinstance(path, str) or not path:
        return False
    target = root / path
    if not regular(root, target):
        return False
    if tool == "Read":
        return target.is_file() and target.stat().st_nlink == 1
    if not write or tool not in {"Edit", "Write"}:
        return False
    if target.exists():
        return target.is_file() and target.stat().st_nlink == 1
    if tool == "Edit":
        return False
    parent = target.parent
    return parent.is_dir() and regular(root, parent)


if __name__ == "__main__":
    try:
        permitted = allowed(json.load(sys.stdin), "--write" in sys.argv[1:])
    except (KeyError, OSError, TypeError, ValueError, RuntimeError):
        permitted = False
    if not permitted:
        print("Only regular project files are available.", file=sys.stderr)
        sys.exit(2)
