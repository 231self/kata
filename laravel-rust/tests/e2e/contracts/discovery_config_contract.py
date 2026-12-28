#!/usr/bin/env python3
"""Fixed HTTP contract for the configured discovery slice."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

BINARY = Path(sys.argv[1]).resolve()
FLOW = {
    "id": "fixture-flow",
    "name": "Fixture Flow",
    "version": 1,
    "entry": "start",
    "max_steps": 10,
    "max_parallel_depth": 1,
    "auto_bugfix": False,
    "god_mode": False,
    "nodes": {
        "start": {
            "kind": "action",
            "label": "Start",
            "handler": "fixture",
            "join": None,
            "max_attempts": 1,
            "max_visits": None,
            "params": {},
        },
        "done": {
            "kind": "terminal",
            "label": "Done",
            "handler": None,
            "join": None,
            "max_attempts": 1,
            "max_visits": None,
            "params": {},
        },
    },
    "edges": [{"source": "start", "target": "done", "label": "Finish", "condition": None}],
}
DISCOVERY = {
    "default_runner": "pi",
    "modes": ["demo"],
    "planners": ["deterministic"],
    "runners": [
        {"id": "pi", "name": "Pi", "available": True},
        {"id": "opencode", "name": "OpenCode", "available": False},
    ],
    "models": {
        "pi": [{"id": "fixture/model", "label": "Fixture Model", "efforts": ["low", "high"]}],
        "opencode": [],
    },
    "flows": [FLOW],
}
MANAGED = [{"id": "managed", "name": "Kata-managed worktree", "directory": None}]


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def equal(actual, expected, label: str) -> None:
    check(actual == expected, f"{label}: expected {expected!r}, got {actual!r}")


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def request(
    path: str,
    status: int = 200,
    expected=None,
    *,
    method: str = "GET",
    payload=None,
):
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path, data=data, headers=headers, method=method
    )
    try:
        response = urllib.request.urlopen(req, timeout=8)
        code = response.status
        body = response.read()
    except urllib.error.HTTPError as error:
        code = error.code
        body = error.read()
    check(code == status, f"{method} {path}: expected status {status}, got {code}: {body[:500]!r}")
    parsed = json.loads(body) if body else None
    if status >= 400:
        check(isinstance(parsed, dict) and isinstance(parsed.get("detail"), str) and parsed["detail"],
              f"{method} {path}: error body needs a non-empty detail: {parsed!r}")
    if expected is not None:
        equal(parsed, expected, f"{method} {path}")
    return parsed


@contextmanager
def server(overrides: dict[str, str], unset: tuple[str, ...] = ()):
    with tempfile.TemporaryDirectory(prefix="kata-contract-run-") as tmp:
        (Path(tmp) / "contract.sqlite").touch()
        env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ}
        env.update(
            {
                "APP_ENV": "testing",
                "APP_DEBUG": "true",
                "APP_KEY": "base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                "APP_URL": "http://127.0.0.1:8000",
                "DB_CONNECTION": "sqlite",
                "DATABASE_URL": f"sqlite:{tmp}/contract.sqlite",
                "SESSION_DRIVER": "memory",
                "CACHE_STORE": "memory",
                "QUEUE_CONNECTION": "database",
                "BROADCAST_CONNECTION": "discard",
                "MAIL_MAILER": "log",
                "INERTIA_SSR": "false",
                "OTEL_SDK_DISABLED": "true",
            }
        )
        env.update(overrides)
        for key in unset:
            env.pop(key, None)
        log_path = Path(tmp) / "server.log"
        with log_path.open("wb") as log:
            proc = subprocess.Popen([str(BINARY)], env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 20
                ready = False
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise AssertionError(f"server exited {proc.returncode}: {log_path.read_text(errors='replace')[-2000:]}")
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:8000/api/version", timeout=1) as response:
                            if response.status == 200:
                                ready = True
                                break
                    except OSError:
                        time.sleep(0.05)
                if not ready:
                    raise AssertionError(f"server did not become ready: {log_path.read_text(errors='replace')[-2000:]}")
                yield
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        for _ in range(100):
            try:
                urllib.request.urlopen("http://127.0.0.1:8000/api/version", timeout=0.2)
            except OSError:
                break
            time.sleep(0.05)


def project(name: str, checkout: Path, branch: str, *, repo="owner/fixture"):
    return {
        "name": name,
        "checkout": str(checkout),
        "base_branch": branch,
        "allowed_paths": ["*"],
        "check_image": "fixture-check",
        "github_repo": repo,
        "checks": [{"name": "Fixture check", "argv": ["true"], "timeout": 30}],
    }


def write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value))
    return path


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="kata-discovery-contract-"))
    try:
        checkout = root / "checkout"
        checkout.mkdir()
        git("-C", str(checkout), "init", "-b", "main")
        (checkout / "README.md").write_text("fixture\n")
        git("-C", str(checkout), "add", "README.md")
        git("-C", str(checkout), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        git("-C", str(checkout), "branch", "linkedbranch")
        linked = root / "linked-checkout"
        git("-C", str(checkout), "worktree", "add", str(linked), "linkedbranch")
        gitdir = checkout / ".git" / "worktrees" / "linked-checkout"
        relative_gitdir = os.path.relpath(gitdir, linked)
        (linked / ".git").write_text(f"gitdir: {relative_gitdir}\n")
        git("-C", str(checkout), "pack-refs", "--all")
        sha = git("-C", str(checkout), "rev-parse", "main")
        equal(git("-C", str(linked), "rev-parse", "linkedbranch"), sha, "fixture git setup")
        check(not (checkout / ".git" / "refs" / "heads" / "main").exists(), "main must be packed")

        wsroot = root / "workspaces"
        wsroot.mkdir()
        for index in range(205):
            (wsroot / f"dir-{index:03}").mkdir()
        (wsroot / ".hidden").mkdir()
        (wsroot / "note.txt").write_text("file\n")
        (wsroot / "linked").symlink_to("dir-000", target_is_directory=True)
        repo_dir = wsroot / "repo"
        repo_dir.mkdir()
        (repo_dir / ".git").write_text("gitdir: elsewhere\n")

        registry = write_json(
            root / "projects.json",
            {
                "fixture": project("Fixture Project", checkout, "main"),
                "linked": project("Linked Project", linked, "linkedbranch", repo=None),
            },
        )
        config = write_json(root / "discovery-config.json", DISCOVERY)
        base_env = {
            "SDLC_FEATURE_PROJECTS": str(registry),
            "KATA_DISCOVERY_CONFIG": str(config),
            "SDLC_FEATURE_WORKSPACE_ROOTS": str(wsroot),
        }

        print("configured discovery session")
        with server(base_env):
            version = request("/api/version")
            check(isinstance(version.get("laravel"), str), "version must report laravel")
            request("/api/health", 200, {"status": "ready"})
            request("/api/config", 200, {"modes": ["demo"], "planners": ["deterministic"]})
            request("/api/graphs", 200, [FLOW])
            request("/api/graphs/fixture-flow", 200, FLOW)
            request("/api/graphs/missing", 404)
            request("/api/feature-runners", 200, {"default": "pi", "runners": DISCOVERY["runners"]})
            request("/api/feature-runners/pi/models", 200, DISCOVERY["models"]["pi"])
            request("/api/feature-runners/opencode/models", 409)
            request("/api/feature-runners/missing/models", 404)
            listed = request("/api/feature-projects", 200)
            by_id = {item["id"]: item for item in listed}
            equal(by_id.get("fixture"), {"id": "fixture", "name": "Fixture Project", "draft_pr": True}, "fixture project")
            equal(by_id.get("linked"), {"id": "linked", "name": "Linked Project", "draft_pr": False}, "linked project")
            request("/api/feature-projects/fixture/run-options", 200, {
                "base_ref": "main", "base_sha": sha, "default_run_in": "managed", "options": MANAGED,
            })
            request("/api/feature-projects/linked/run-options", 200, {
                "base_ref": "linkedbranch", "base_sha": sha, "default_run_in": "managed", "options": MANAGED,
            })
            request("/api/feature-projects/missing/run-options", 404)
            request("/api/feature-workspaces/config", 200, {"roots": [str(wsroot)]})
            root_listing = request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(str(wsroot), safe=""), 200)
            equal(root_listing["folders"], [f"dir-{index:03}" for index in range(200)], "bounded sorted folders")
            equal(root_listing["limited"], True, "root limited")
            equal(root_listing["is_checkout"], False, "root is_checkout")
            equal(root_listing["parent"], None, "root parent")
            repo_listing = request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(str(repo_dir), safe=""), 200)
            equal(repo_listing["folders"], [], "repo folders")
            equal(repo_listing["limited"], False, "repo limited")
            equal(repo_listing["is_checkout"], True, "repo is_checkout")
            equal(repo_listing["parent"], str(wsroot), "repo parent")
            for invalid in (
                str(wsroot / "linked"),
                str(wsroot / "note.txt"),
                str(wsroot / ".hidden"),
                str(wsroot / ".." / "escape"),
                str(root),
            ):
                request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(invalid, safe=""), 422)

        print("missing configuration session")
        with server({"KATA_DISCOVERY_CONFIG": str(config), "SDLC_FEATURE_WORKSPACE_ROOTS": str(wsroot)},
                    unset=("SDLC_FEATURE_PROJECTS",)):
            request("/api/health", 200, {"status": "ready"})
            request("/api/feature-projects", 503)
            request("/api/feature-projects/fixture/run-options", 503)
            request("/api/feature-workspaces/config", 200, {"roots": [str(wsroot)]})
        with server({"SDLC_FEATURE_PROJECTS": str(registry), "SDLC_FEATURE_WORKSPACE_ROOTS": str(wsroot)},
                    unset=("KATA_DISCOVERY_CONFIG",)):
            for path in ("/api/config", "/api/graphs", "/api/feature-runners", "/api/feature-runners/pi/models"):
                request(path, 503)
            request("/api/feature-projects", 200)
            request("/api/feature-projects/fixture/run-options", 200, {
                "base_ref": "main", "base_sha": sha, "default_run_in": "managed", "options": MANAGED,
            })
        malformed = root / "malformed.json"
        malformed.write_text("{not json")
        with server({**base_env, "KATA_DISCOVERY_CONFIG": str(malformed)}):
            request("/api/config", 503)
            request("/api/graphs", 503)

        print("workspace invalid configuration sessions")
        with server({"SDLC_FEATURE_PROJECTS": str(registry), "KATA_DISCOVERY_CONFIG": str(config)},
                    unset=("SDLC_FEATURE_WORKSPACE_ROOTS",)):
            request("/api/feature-workspaces/config", 200, {"roots": []})
            request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(str(wsroot), safe=""), 409)
        for raw_roots in ("", f"{wsroot}:"):
            with server({**base_env, "SDLC_FEATURE_WORKSPACE_ROOTS": raw_roots}):
                request("/api/feature-workspaces/config", 503)
                request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(str(wsroot), safe=""), 503)
        symlink_root = root / "symlink-root"
        symlink_root.symlink_to(wsroot, target_is_directory=True)
        with server({**base_env, "SDLC_FEATURE_WORKSPACE_ROOTS": str(symlink_root)}):
            request("/api/feature-workspaces/config", 503)
            request("/api/feature-workspaces/directories?path=" + urllib.parse.quote(str(symlink_root), safe=""), 503)

        print("registry and base validation sessions")
        non_git = root / "not-git"
        non_git.mkdir()
        invalid_registries = [
            {"bad": project("Not Git", non_git, "main")},
            {"bad": project("Missing", root / "missing-checkout", "main")},
            {"bad": {**project("Relative", checkout, "main"), "checkout": "relative/checkout"}},
            {"bad": {**project("Bad Repo", checkout, "main"), "github_repo": 42}},
        ]
        for index, registry_value in enumerate(invalid_registries):
            path = write_json(root / f"invalid-projects-{index}.json", registry_value)
            with server({**base_env, "SDLC_FEATURE_PROJECTS": str(path)}):
                request("/api/feature-projects", 503)
                request("/api/feature-projects/bad/run-options", 503)
        bad_branch_registry = write_json(root / "bad-branch.json",
                                         {"branch": project("Missing Branch", checkout, "missing-branch")})
        with server({**base_env, "SDLC_FEATURE_PROJECTS": str(bad_branch_registry)}):
            listed = request("/api/feature-projects", 200)
            equal([item["id"] for item in listed], ["branch"], "bad branch projects")
            request("/api/feature-projects/branch/run-options", 503)

        print("health and runner model sessions")
        bad_db = {**base_env, "DATABASE_URL": "sqlite:/nonexistent-kata-contract-dir/contract.sqlite"}
        with server(bad_db):
            request("/api/health", 503)
        missing_models = json.loads(json.dumps(DISCOVERY))
        missing_models["runners"].append({"id": "codex", "name": "Codex", "available": True})
        missing_config = write_json(root / "missing-model-config.json", missing_models)
        with server({**base_env, "KATA_DISCOVERY_CONFIG": str(missing_config)}):
            request("/api/feature-runners/codex/models", 503)

        print("PASS: configured discovery contract")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
