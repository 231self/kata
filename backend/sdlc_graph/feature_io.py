"""System boundaries for isolated checks and authorized GitHub draft publication."""

import hashlib
import json
import os
import re
import selectors
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from .harness import HarnessError, WorktreeHarness
from .run_stop import StopRequested, check_stop, poll_timeout, wait


class FeatureInfrastructureError(RuntimeError):
    """A configured feature tool could not complete its operation."""

    def __init__(self, message: str) -> None:
        # Fixed operator-facing text; never raw command output or credentials.
        self.public_message = message
        super().__init__(message)


def _inspect_check_image(image: str) -> str | None:
    try:
        result = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        raise FeatureInfrastructureError(
            "The configured Docker check image is unavailable locally"
        ) from None
    if result.returncode != 0:
        return None
    identifier = result.stdout.strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", identifier):
        raise FeatureInfrastructureError(
            "Docker did not report an immutable check image ID"
        )
    return identifier


def _docker_daemon_ready() -> bool:
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _pull_check_image(image: str) -> None:
    if not _docker_daemon_ready():
        raise FeatureInfrastructureError("Docker daemon is not reachable")
    try:
        result = subprocess.run(
            ["docker", "pull", "--quiet", image],
            capture_output=True,
            check=False,
            text=True,
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise FeatureInfrastructureError(
            "Docker timed out pulling the configured check image"
        ) from None
    except (OSError, subprocess.SubprocessError):
        raise FeatureInfrastructureError(
            "Docker could not pull the configured check image"
        ) from None
    if result.returncode != 0:
        raise FeatureInfrastructureError(
            "Docker could not pull the configured check image"
        )


def resolve_check_image(image: str, *, pull_missing: bool = False) -> str:
    identifier = _inspect_check_image(image)
    if identifier is None and pull_missing:
        _pull_check_image(image)
        identifier = _inspect_check_image(image)
    if identifier is None:
        raise FeatureInfrastructureError(
            "The configured Docker check image is unavailable locally"
        )
    return identifier


def preflight_bugfix_image(image: str) -> dict[str, str | bool]:
    """Ensure a Bugfix check image is local and includes pytest."""
    identifier = resolve_check_image(image, pull_missing=True)
    probe = [
        "docker",
        "run",
        "--rm",
        "--pull",
        "never",
        "--network",
        "none",
        "--read-only",
        "--security-opt",
        "no-new-privileges",
        "--cap-drop",
        "ALL",
        "--pids-limit",
        "64",
        "--memory",
        "512m",
        "--cpus",
        "1",
        "--user",
        "65534:65534",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,mode=1777,size=64m",
        "--env",
        "HOME=/tmp",
        "--entrypoint",
        "python",
        identifier,
        "-m",
        "pytest",
        "--version",
    ]
    try:
        result = subprocess.run(probe, capture_output=True, check=False, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        raise FeatureInfrastructureError(
            "Docker timed out checking whether the Bugfix check image includes pytest"
        ) from None
    except (OSError, subprocess.SubprocessError):
        raise FeatureInfrastructureError("Docker is required to run Bugfix checks") from None
    if result.returncode != 0:
        raise FeatureInfrastructureError(
            "The project check image must include pytest before starting a Bugfix"
        )
    return {"ready": True, "image": identifier, "image_name": image}


def isolated_check(
    archive: BinaryIO, *, image: str, argv: list[str], timeout: int, operation: str
) -> tuple[int, str]:
    check_stop()
    name = "sdlc-feature-" + hashlib.sha256(operation.encode()).hexdigest()[:24]
    # Only this per-attempt container can exist after an interrupted worker.
    docker = [
        "docker",
        "run",
        "--rm",
        "--interactive",
        "--name",
        name,
        "--log-driver",
        "none",
        "--pull",
        "never",
        "--network",
        "none",
        "--read-only",
        "--security-opt",
        "no-new-privileges",
        "--cap-drop",
        "ALL",
        "--pids-limit",
        "128",
        "--memory",
        "1g",
        "--cpus",
        "2",
        "--user",
        "65534:65534",
        "--tmpfs",
        "/workspace:rw,exec,nosuid,nodev,mode=0700,uid=65534,gid=65534,size=512m",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,mode=1777,size=256m",
        "--tmpfs",
        "/check-home:rw,exec,nosuid,nodev,mode=0700,uid=65534,gid=65534,size=768m",
        "--env",
        "HOME=/check-home",
        "--entrypoint",
        "/bin/sh",
        image,
        "-c",
        'tar -xf - -C /workspace && cd /workspace && exec "$@"',
        "check",
        *argv,
    ]

    def cleanup() -> None:
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["docker", "rm", "--force", name],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )

    cleanup()
    archive.seek(0)
    try:
        exit_code, tail = _run_check(docker, archive, timeout)
    except StopRequested:
        cleanup()
        raise
    except subprocess.TimeoutExpired:
        cleanup()
        return 124, "The check exceeded its configured time budget."
    except OSError:
        raise FeatureInfrastructureError(
            "Docker is required to run feature checks"
        ) from None
    if exit_code == 125:
        raise FeatureInfrastructureError(
            "Docker could not start the configured check image"
        )
    return exit_code, tail


def _run_check(
    command: list[str], archive: BinaryIO, timeout: float
) -> tuple[int, str]:
    """Drain check output while retaining only the last 6,000 bytes."""
    tail = b""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(
        command, stdin=archive, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as child:
        assert child.stdout is not None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while True:
                    check_stop()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout)
                    if not selector.select(poll_timeout(remaining)):
                        continue
                    chunk = os.read(child.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    tail = (tail + chunk)[-6000:]
            exit_code = wait(child, max(0.0, deadline - time.monotonic()))
        except BaseException:
            with suppress(ProcessLookupError):
                child.kill()
            raise
    return exit_code, tail.decode("utf-8", errors="replace")


def _gh(repo_dir: Path, *args: str) -> bytes:
    check_stop()
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GH_HOST", "GH_REPO"}
    }
    try:
        result = subprocess.run(
            ["gh", *args],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            timeout=90,
            env={**env, "GH_PROMPT_DISABLED": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        raise FeatureInfrastructureError(
            "GitHub CLI could not complete draft publication"
        ) from None
    return result.stdout


def publish_draft(
    repo_dir: Path,
    *,
    repository: str,
    base_branch: str,
    branch: str,
    base_sha: str,
    commit: str,
    title: str,
    body: str,
) -> str:
    github_repository = f"github.com/{repository}"
    destination = f"https://{github_repository}.git"
    ref = f"refs/heads/{branch}"
    git = WorktreeHarness._git
    # The branch is run-scoped. An empty lease permits creation but forbids overwrites.
    credentials = (
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=!gh auth git-credential",
    )

    def find_pr() -> str | None:
        items = json.loads(
            _gh(
                repo_dir,
                "pr",
                "list",
                "--repo",
                github_repository,
                "--head",
                branch,
                "--base",
                base_branch,
                "--state",
                "all",
                "--json",
                "url,headRefOid,isCrossRepository,isDraft,state",
            )
        )
        if not items:
            return None
        item = items[0]
        url = item.get("url", "")
        if (
            len(items) != 1
            or item.get("headRefOid") != commit
            or item.get("isCrossRepository") is not False
            or item.get("isDraft") is not True
            or item.get("state") != "OPEN"
            or not re.fullmatch(
                rf"https://{re.escape(github_repository)}/pull/[1-9][0-9]*",
                url,
                flags=re.IGNORECASE | re.ASCII,
            )
        ):
            raise FeatureInfrastructureError(
                "The GitHub draft pull request does not match the candidate and destination"
            )
        return url

    if url := find_pr():
        return url
    remote_base = git(
        repo_dir,
        *credentials,
        "ls-remote",
        "--refs",
        destination,
        f"refs/heads/{base_branch}",
        github_auth=True,
    ).split()
    if not remote_base or remote_base[0].decode("ascii") != base_sha:
        raise FeatureInfrastructureError(
            "The GitHub base no longer matches the verified base commit"
        )
    current = git(
        repo_dir,
        *credentials,
        "ls-remote",
        "--refs",
        destination,
        ref,
        github_auth=True,
    ).split()
    if current and current[0].decode("ascii") != commit:
        raise FeatureInfrastructureError(
            "The GitHub feature branch points at a different candidate"
        )
    if not current:
        check_stop()
        git(
            repo_dir,
            *credentials,
            "push",
            f"--force-with-lease={ref}:",
            destination,
            f"{commit}:{ref}",
            github_auth=True,
        )
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as body_file:
        body_file.write(body)
        body_file.flush()
        _gh(
            repo_dir,
            "pr",
            "create",
            "--repo",
            github_repository,
            "--draft",
            "--head",
            branch,
            "--base",
            base_branch,
            f"--title={title}",
            "--body-file",
            body_file.name,
        )
    if url := find_pr():
        return url
    raise FeatureInfrastructureError("GitHub did not confirm the draft pull request")


def _verified_patch(checkout: Path, patch: Path, expected_sha: str) -> None:
    """Check that the stored patch still matches its digest and fits the checkout."""
    git = WorktreeHarness._git
    try:
        content = patch.read_bytes()
    except OSError:
        raise FeatureInfrastructureError(
            "The verified patch is no longer stored for this run"
        ) from None
    if not content or hashlib.sha256(content).hexdigest() != expected_sha:
        raise FeatureInfrastructureError(
            "The stored patch does not match the verified candidate"
        )
    try:
        top = git(checkout, "rev-parse", "--show-toplevel")
    except HarnessError:
        raise FeatureInfrastructureError(
            "The source workspace is no longer a Git checkout"
        ) from None
    if Path(os.fsdecode(top.strip())).resolve() != checkout.resolve():
        raise FeatureInfrastructureError(
            "The source workspace must be the root of its Git checkout"
        )


def _patch_files(checkout: Path, patch: Path) -> list[str]:
    try:
        stats = WorktreeHarness._git(
            checkout, "apply", "--numstat", str(patch)
        ).decode("utf-8", "replace")
    except HarnessError:
        return []
    files: list[str] = []
    for line in stats.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            path = parts[2].strip().strip('"')
            if path and path not in files:
                files.append(path)
    return files


def apply_patch(checkout: Path, patch: Path, *, expected_sha: str) -> dict:
    """Apply the verified candidate patch to the source checkout's working tree.

    The stored patch must still hash to the verified digest and every hunk must
    apply cleanly on top of the registered checkout; nothing is committed.
    """
    git = WorktreeHarness._git
    _verified_patch(checkout, patch, expected_sha)
    try:
        git(checkout, "apply", "--check", "--whitespace=nowarn", str(patch))
    except HarnessError:
        raise FeatureInfrastructureError(
            "The verified patch does not apply cleanly to the source workspace; "
            "local edits may conflict with it"
        ) from None
    files = _patch_files(checkout, patch)
    try:
        git(checkout, "apply", "--whitespace=nowarn", str(patch))
    except HarnessError:
        raise FeatureInfrastructureError(
            "The verified patch could not be written into the source workspace"
        ) from None
    return {"files": files, "patch_sha256": expected_sha}


def _jj(checkout: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            [
                "jj",
                "--no-pager",
                "--repository",
                str(checkout),
                "--config",
                "user.name=Kata",
                "--config",
                "user.email=kata@example.invalid",
                *args,
            ],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        raise FeatureInfrastructureError("jj is required for this handoff") from None
    if result.returncode:
        raise FeatureInfrastructureError("jj command failed") from None
    return result.stdout


def _apply_and_commit_jj(
    checkout: Path,
    patch: Path,
    *,
    expected_sha: str,
    branch: str,
    candidate_sha: str,
    title: str,
    run_id: str,
) -> dict:
    if branch != "jj:@-":
        raise FeatureInfrastructureError(
            "Apply and commit supports jj:@- or a Git branch as the project base branch"
        )
    git = WorktreeHarness._git
    _verified_patch(checkout, patch, expected_sha)
    try:
        dirty = _jj(checkout, "diff", "--name-only")
    except FeatureInfrastructureError:
        raise FeatureInfrastructureError(
            "Could not inspect the jj source workspace before applying the patch"
        ) from None
    if dirty.strip():
        raise FeatureInfrastructureError(
            "Apply and commit requires a clean source workspace; commit or restore "
            "the working-copy changes first"
        )
    try:
        git(checkout, "apply", "--check", "--whitespace=nowarn", str(patch))
    except HarnessError:
        raise FeatureInfrastructureError(
            "The verified patch does not apply cleanly to the source workspace"
        ) from None
    files = _patch_files(checkout, patch)
    applied = False
    try:
        git(checkout, "apply", "--whitespace=nowarn", str(patch))
        applied = True
        message = (
            f"{title}\n\n"
            f"Verified candidate: {candidate_sha}\n"
            f"Feature run: {run_id}\n"
        )
        _jj(checkout, "commit", "-m", message)
        commit = _jj(
            checkout, "log", "--no-graph", "-r", "@-", "-T", "commit_id"
        ).decode("ascii").strip()
    except (HarnessError, FeatureInfrastructureError, UnicodeError):
        if applied:
            try:
                git(checkout, "apply", "-R", "--whitespace=nowarn", str(patch))
            except HarnessError:
                pass
        raise FeatureInfrastructureError(
            "Could not commit the verified patch; the source workspace was restored"
        ) from None
    if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
        raise FeatureInfrastructureError(
            "Could not read the committed jj change identity"
        )
    return {"files": files, "patch_sha256": expected_sha, "commit_sha": commit}


def apply_and_commit(
    checkout: Path,
    patch: Path,
    *,
    expected_sha: str,
    branch: str,
    candidate_sha: str,
    title: str,
    run_id: str,
) -> dict:
    """Apply the verified patch and create one local commit on the base branch.

    Git checkouts must be on the base branch with no modified or staged tracked
    files. Colocated jj checkouts using jj:@- commit the verified patch as a jj
    change and leave a new empty working-copy commit. The commit records the
    verified candidate provenance; untracked files are left alone.
    """
    if branch.startswith("jj:"):
        return _apply_and_commit_jj(
            checkout,
            patch,
            expected_sha=expected_sha,
            branch=branch,
            candidate_sha=candidate_sha,
            title=title,
            run_id=run_id,
        )
    git = WorktreeHarness._git
    _verified_patch(checkout, patch, expected_sha)
    try:
        current = git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD")
    except HarnessError:
        raise FeatureInfrastructureError(
            "The source workspace has a detached HEAD; check out the base branch first"
        ) from None
    if os.fsdecode(current.strip()) != branch:
        raise FeatureInfrastructureError(
            f"The source workspace is on a different branch than {branch}; "
            f"check out {branch} before applying and committing"
        )
    try:
        dirty = git(checkout, "status", "--porcelain", "--untracked-files=no")
    except HarnessError:
        raise FeatureInfrastructureError(
            "Could not inspect the source workspace before applying the patch"
        ) from None
    if dirty.strip():
        raise FeatureInfrastructureError(
            "Apply and commit requires a clean source workspace; commit, stash, "
            "or discard tracked local edits first"
        )
    try:
        git(checkout, "apply", "--check", "--whitespace=nowarn", str(patch))
    except HarnessError:
        raise FeatureInfrastructureError(
            "The verified patch does not apply cleanly to the source workspace"
        ) from None
    files = _patch_files(checkout, patch)
    applied = False
    try:
        git(checkout, "apply", "--index", "--whitespace=nowarn", str(patch))
        applied = True
        message = (
            f"{title}\n\n"
            f"Verified candidate: {candidate_sha}\n"
            f"Feature run: {run_id}\n"
        )
        git(checkout, "commit", "-m", message)
        commit = os.fsdecode(git(checkout, "rev-parse", "HEAD").strip())
    except HarnessError:
        if applied:
            try:
                git(checkout, "reset", "--hard", "HEAD")
            except HarnessError:
                pass
        raise FeatureInfrastructureError(
            "Could not commit the verified patch; the source workspace was restored"
        ) from None
    return {
        "files": files,
        "patch_sha256": expected_sha,
        "commit_sha": commit,
    }
