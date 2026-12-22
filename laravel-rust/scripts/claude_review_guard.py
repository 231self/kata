#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Kata's read-only review sessions."""

import json
import sys
from pathlib import Path


def allowed(event):
    if event["tool_name"] != "Read":
        return False
    root = Path.cwd().resolve()
    if Path(event["cwd"]).resolve() != root:
        return False
    target = root / event["tool_input"]["file_path"]
    current = root
    for part in target.relative_to(root).parts:
        name = part.casefold()
        if name in {"..", ".git", ".jj", ".ssh", ".claude"} or name.startswith(".env"):
            return False
        current /= part
        if current.is_symlink():
            return False
    return (
        target.is_file()
        and target.stat().st_nlink == 1
        and target.resolve().is_relative_to(root)
    )


if __name__ == "__main__":
    try:
        permitted = allowed(json.load(sys.stdin))
    except (KeyError, OSError, TypeError, ValueError, RuntimeError):
        permitted = False
    if not permitted:
        print("Only regular project files are available.", file=sys.stderr)
        sys.exit(2)
