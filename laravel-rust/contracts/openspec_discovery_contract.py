"""Fixed HTTP contract for the OpenSpec discovery slice."""

from __future__ import annotations

import hashlib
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
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "discovery"
EXPECTED = json.loads((FIXTURE / "expected-openspec.json").read_text())


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def equal(actual, expected, label: str) -> None:
    check(actual == expected, f"{label}: expected {expected!r}, got {actual!r}")


def request(path: str, status: int = 200, expected=None, *, method: str = "GET", payload=None, raw: bytes | None = None):
    headers = {"Accept": "application/json"}
    data = raw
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
    check(code == status, f"{method} {path}: expected status {status}, got {code}: {body[:700]!r}")
    parsed = json.loads(body) if body else None
    if status >= 400:
        check(isinstance(parsed, dict) and isinstance(parsed.get("detail"), str) and parsed["detail"],
              f"{method} {path}: error body needs a non-empty detail: {parsed!r}")
    if expected is not None:
        equal(parsed, expected, f"{method} {path}")
    return parsed


@contextmanager
def server(env_overrides: dict[str, str], unset: tuple[str, ...] = ()):
    with tempfile.TemporaryDirectory(prefix="kata-openspec-contract-run-") as tmp:
        database = Path(tmp) / "contract.sqlite"
        database.touch()
        env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ}
        env.update({
            "APP_ENV": "testing",
            "APP_DEBUG": "true",
            "APP_KEY": "base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "APP_URL": "http://127.0.0.1:8000",
            "DB_CONNECTION": "sqlite",
            "DATABASE_URL": f"sqlite:{database}",
            "SESSION_DRIVER": "memory",
            "CACHE_STORE": "memory",
            "QUEUE_CONNECTION": "database",
            "BROADCAST_CONNECTION": "discard",
            "MAIL_MAILER": "log",
            "INERTIA_SSR": "false",
            "OTEL_SDK_DISABLED": "true",
        })
        env.update(env_overrides)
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


def write_registry(path: Path, project_id: str, checkout: Path) -> Path:
    path.write_text(json.dumps({
        project_id: {
            "name": "OpenSpec Fixture",
            "checkout": str(checkout),
            "base_branch": "main",
            "allowed_paths": ["*"],
            "check_image": "fixture-check",
            "github_repo": None,
            "checks": [{"name": "Fixture check", "argv": ["true"], "timeout": 30}],
        }
    }))
    return path


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="kata-openspec-contract-"))
    try:
        checkout = root / "checkout"
        shutil.copytree(FIXTURE / "checkout", checkout)
        subprocess.run(["git", "-C", str(checkout), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(checkout), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "commit", "-m", "fixture"],
            check=True, capture_output=True,
        )
        registry = write_registry(root / "projects.json", "fixture", checkout)
        env = {"SDLC_FEATURE_PROJECTS": str(registry)}
        spec_path = checkout / "docs/openspec/changes/demo-change/specs/demo/spec.md"
        markdown = spec_path.read_text()

        print("valid openspec session")
        with server(env):
            request("/api/feature-projects/fixture/openspec", 200, {"changes": ["demo-change", "second-change"]})
            detail = request("/api/feature-projects/fixture/openspec/demo-change", 200)
            equal(detail, EXPECTED["change"], "change detail")
            check("支払い" in detail["requirements"][0]["markdown"], "non-ASCII must be preserved")
            request("/api/feature-projects/fixture/openspec/missing", 404)
            request("/api/feature-projects/missing/openspec", 404)
            preview = request("/api/feature-spec/openspec-preview", 200, method="POST", payload={"markdown": markdown})
            equal(preview["digest"], EXPECTED["preview"]["digest"], "preview digest")
            equal(preview["requirements"], EXPECTED["preview"]["requirements"], "preview requirements")
            check(preview.get("source") is None, "preview source must be null or omitted")

            request("/api/feature-spec/openspec-preview", 422, method="POST", payload={"markdown": ""})
            request("/api/feature-spec/openspec-preview", 422, method="POST", payload={"markdown": markdown, "extra": 1})
            request("/api/feature-spec/openspec-preview", 422, method="POST", payload={})
            request("/api/feature-spec/openspec-preview", 422, method="POST", raw=b"{not json",
                    payload=None)
            oversized = "### Requirement: Big\n" + ("x" * 32768)
            request("/api/feature-spec/openspec-preview", 422, method="POST", payload={"markdown": oversized})
            too_many = "\n".join(f"### Requirement: R{index}" for index in range(1, 14))
            request("/api/feature-spec/openspec-preview", 422, method="POST", payload={"markdown": too_many})

            source = "docs/openspec/changes/large"
            endpoint = "/api/feature-projects/fixture/openspec/large"
            for capability, first, last in (("a", 1, 22), ("b", 23, 250)):
                spec = checkout / source / "specs" / capability / "spec.md"
                spec.parent.mkdir(parents=True)
                spec.write_text("## ADDED Requirements\n" + "".join(
                    f"### Requirement: R{i}\nBody {i}\n" for i in range(first, last + 1)
                ))
            large = request(endpoint, 200)
            rows = large["requirements"]
            equal([(r["id"], r["name"]) for r in rows], [(i, f"R{i}") for i in range(1, 251)], "global IDs")
            equal(rows[22]["path"], "specs/b/spec.md", "second capability")
            canonical = [{key: row[key] for key in ("id", "path", "operation", "name", "markdown")} for row in rows]
            equal(large["digest"], hashlib.sha256(json.dumps([source, canonical]).encode()).hexdigest(), "large digest")
            spec.write_text(spec.read_text() + "### Requirement: R251\nBody 251\n")
            request(endpoint, 422)

        print("symlink and oversized file session")
        with server(env):
            # File symlink inside a change must be rejected rather than read through.
            second_spec = checkout / "docs/openspec/changes/second-change/specs/demo/spec.md"
            backup = second_spec.read_text()
            second_spec.write_text(backup + ("\n" * 33000))
            request("/api/feature-projects/fixture/openspec/second-change", 422)
            second_spec.unlink()
            second_spec.symlink_to(spec_path)
            request("/api/feature-projects/fixture/openspec/second-change", 422)
            second_spec.unlink()
            second_spec.write_text(backup)
            # Symlinked change directory must be rejected.
            second_dir = checkout / "docs/openspec/changes/second-change"
            shutil.rmtree(second_dir)
            second_dir.symlink_to(checkout / "docs/openspec/changes/demo-change", target_is_directory=True)
            request("/api/feature-projects/fixture/openspec/second-change", 422)
            # Symlinked capability directory must be rejected.
            demo_dir = checkout / "docs/openspec/changes/demo-change"
            capability = demo_dir / "specs/demo"
            shutil.rmtree(capability)
            outside = root / "outside-spec"
            outside.mkdir()
            (outside / "spec.md").write_text(markdown)
            capability.symlink_to(outside, target_is_directory=True)
            request("/api/feature-projects/fixture/openspec/demo-change", 422)

        print("missing configuration session")
        with server({}, unset=("SDLC_FEATURE_PROJECTS",)):
            request("/api/feature-projects/fixture/openspec", 503)
            request("/api/feature-projects/fixture/openspec/demo-change", 503)

        print("PASS: OpenSpec discovery contract")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
