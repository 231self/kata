"""Isolated coding edits and immutable Git artifacts."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from math import isfinite
from pathlib import Path, PurePosixPath
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from .run_stop import StopRequested, check_stop, communicate

_LOG = logging.getLogger(__name__)
_GIT_IDENTITY = "SDLC Graph Lab"
_GIT_EMAIL = "worktrees@example.invalid"
_CODEX_ENV = ("PATH", "HOME", "CODEX_HOME", "LANG", "LC_ALL", "TMPDIR")
_CODEX_AUTH = ("OPENAI_API_KEY", "CODEX_API_KEY")


class HarnessError(RuntimeError):
    """A candidate could not be created or recovered."""


class RunnerTimeout(HarnessError):
    """The runner exhausted its configured time budget."""


class RunnerProcessError(HarnessError):
    """A runner exited unsuccessfully with a safe, bounded diagnostic."""

    def __init__(self, message: str, diagnostic: str | None = None) -> None:
        self.public_message = message + (f"\nRunner stderr:\n{diagnostic}" if diagnostic else "")
        super().__init__(self.public_message)


class OperationConflictError(HarnessError):
    """A completed operation was requested with different inputs."""


class CodingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str = Field(min_length=1, max_length=512)
    prompt: str = Field(min_length=1, max_length=65_536)
    base_ref: str | None = Field(default=None, min_length=1, max_length=1024)


class CodingResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str
    base_sha: str
    commit_sha: str
    changed_paths: tuple[str, ...]


class CodingHarness(Protocol):
    def run(self, request: CodingRequest) -> CodingResult: ...


class WorktreeHarness:
    """Create candidates from a local Git repository without moving its branches."""

    def __init__(self, repo_dir: Path, workspace_dir: Path) -> None:
        self.repo_dir = Path(repo_dir).resolve()
        self.workspace_dir = Path(workspace_dir).resolve()

    def head_sha(self) -> str:
        return self._resolve("HEAD")

    def apply(
        self, request: CodingRequest, edit: Callable[[Path], None]
    ) -> CodingResult:
        """Run a trusted edit function inside a disposable worktree."""
        return self._create(request, edit, kind="edit")

    def merge(
        self, operation_id: str, *, base_ref: str, candidates: Sequence[str]
    ) -> CodingResult:
        """Integrate disjoint, single-commit contributions from the same base."""
        parents = tuple(self._resolve(candidate) for candidate in candidates)
        if len(parents) < 2 or len(set(parents)) != len(parents):
            raise HarnessError("Integration requires at least two distinct candidates")
        request = CodingRequest(
            operation_id=operation_id, base_ref=base_ref, prompt=json.dumps(parents)
        )

        def integrate(checkout: Path) -> None:
            base = self._git(checkout, "rev-parse", "HEAD").strip().decode("ascii")
            for parent in parents:
                expected = f"{parent} {base}".encode("ascii")
                if (
                    self._git(
                        checkout, "rev-list", "--parents", "-n", "1", parent
                    ).strip()
                    != expected
                ):
                    raise HarnessError(
                        "Integration candidates must be directly based on the same commit"
                    )
            self._git(checkout, "cherry-pick", "--no-commit", *parents)

        return self._create(request, integrate, kind="merge", parents=parents)

    def read_file(self, commit_sha: str, path: str) -> str:
        """Read a regular UTF-8 file from an immutable candidate."""
        file = PurePosixPath(path)
        if not file.parts or file.is_absolute() or ".." in file.parts or "\x00" in path:
            raise ValueError("Expected a relative repository path")
        commit = self._resolve(commit_sha)
        entry = self._git(
            self.repo_dir, "ls-tree", "-z", commit, "--", f":(literal){file}"
        )
        metadata = entry.partition(b"\t")[0].split()
        if len(metadata) != 3 or metadata[0] not in {b"100644", b"100755"}:
            raise HarnessError("Candidate path is not a regular file")
        return self._git(
            self.repo_dir, "cat-file", "blob", metadata[2].decode("ascii")
        ).decode("utf-8")

    def _create(
        self,
        request: CodingRequest,
        edit: Callable[[Path], None],
        *,
        kind: str,
        parents: tuple[str, ...] = (),
    ) -> CodingResult:
        key = hashlib.sha256(request.operation_id.encode("utf-8")).hexdigest()
        ref = f"refs/sdlc-graph/coding/{key}"
        fingerprint = hashlib.sha256(
            json.dumps([kind, request.model_dump()], sort_keys=True).encode("utf-8")
        ).hexdigest()
        with self._lock(key):
            saved = self._git(
                self.repo_dir,
                "rev-parse",
                "--verify",
                "--quiet",
                ref,
                allow_missing=True,
            )
            if saved:
                return self._result(request, saved.strip().decode("ascii"), fingerprint)

            base = self._resolve(request.base_ref or "HEAD")
            with self._checkout(base, key, keep_on_stop=True) as checkout:
                edit(checkout)
                check_stop()
                head = self._git(checkout, "rev-parse", "HEAD").strip().decode("ascii")
                if head != base:
                    raise HarnessError("The coding harness moved the worktree HEAD")
                self._git(checkout, "add", "--all")
                tree = self._git(checkout, "write-tree").strip().decode("ascii")
                parent_args = [
                    arg for parent in (base, *parents) for arg in ("-p", parent)
                ]
                message = (
                    f"SDLC Graph Lab candidate\n\nSDLC-Request-SHA256: {fingerprint}\n"
                )
                commit = (
                    self._git(
                        checkout,
                        "commit-tree",
                        tree,
                        *parent_args,
                        stdin=message.encode("ascii"),
                    )
                    .strip()
                    .decode("ascii")
                )
                result = self._result(request, commit, fingerprint)
                self._git(self.repo_dir, "update-ref", ref, commit, "0" * len(commit))

            return result

    def _result(
        self, request: CodingRequest, commit: str, fingerprint: str
    ) -> CodingResult:
        body = self._git(
            self.repo_dir, "show", "-s", "--format=%B", commit
        ).splitlines()
        if f"SDLC-Request-SHA256: {fingerprint}".encode("ascii") not in body:
            raise OperationConflictError(
                "Operation ID was previously used with different inputs"
            )
        base = self._resolve(f"{commit}^1")
        files = self._git(
            self.repo_dir,
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "--no-renames",
            "-r",
            "-z",
            base,
            commit,
        )
        try:
            changed_paths = tuple(
                path.decode("utf-8") for path in files.split(b"\0") if path
            )
        except UnicodeDecodeError:
            raise HarnessError("Candidate filenames must be valid UTF-8") from None
        return CodingResult(
            operation_id=request.operation_id,
            base_sha=base,
            commit_sha=commit,
            changed_paths=changed_paths,
        )

    def _resolve(self, ref: str) -> str:
        return (
            self._git(
                self.repo_dir,
                "rev-parse",
                "--verify",
                "--end-of-options",
                f"{ref}^{{commit}}",
            )
            .strip()
            .decode("ascii")
        )

    @contextmanager
    def _lock(self, key: str) -> Iterator[None]:
        # The lock follows the repository even if workers have different checkout roots.
        git_dir = self._git(
            self.repo_dir, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        lock_dir = Path(os.fsdecode(git_dir.removesuffix(b"\n"))) / "sdlc-graph-locks"
        lock_dir.mkdir(mode=0o700, exist_ok=True)
        with (lock_dir / key).open("ab") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            yield

    @contextmanager
    def _checkout(
        self, base: str, key: str, *, keep_on_stop: bool = False
    ) -> Iterator[Path]:
        self.workspace_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = Path(
            tempfile.mkdtemp(prefix=f"coding-{key[:12]}-", dir=self.workspace_dir)
        )
        checkout = directory / "checkout"
        registered = retained = False
        try:
            self._git(
                self.repo_dir, "worktree", "add", "--detach", "--", str(checkout), base
            )
            registered = True
            yield checkout
        except StopRequested:
            retained = registered and keep_on_stop
            raise
        finally:
            if not retained:
                if registered:
                    try:
                        self._git(
                            self.repo_dir,
                            "worktree",
                            "remove",
                            "--force",
                            "--",
                            str(checkout),
                        )
                    except HarnessError:
                        _LOG.warning("Could not unregister a disposable Git worktree")
                shutil.rmtree(directory, ignore_errors=True)

    @staticmethod
    def _git(
        repo: Path,
        *args: str,
        stdin: bytes | None = None,
        allow_missing: bool = False,
        github_auth: bool = False,
    ) -> bytes:
        command = [
            "git",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "commit.gpgSign=false",
            "-C",
            str(repo),
            *args,
        ]
        env = {
            key: os.environ[key]
            for key in ("PATH", "LANG", "LC_ALL")
            if key in os.environ
        }
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME=_GIT_IDENTITY,
            GIT_AUTHOR_EMAIL=_GIT_EMAIL,
            GIT_COMMITTER_NAME=_GIT_IDENTITY,
            GIT_COMMITTER_EMAIL=_GIT_EMAIL,
        )
        if github_auth:
            env.update(
                {
                    key: os.environ[key]
                    for key in (
                        "HOME",
                        "XDG_CONFIG_HOME",
                        "GH_CONFIG_DIR",
                        "GH_TOKEN",
                        "GITHUB_TOKEN",
                    )
                    if key in os.environ
                }
            )
            env["GH_PROMPT_DISABLED"] = "1"
        try:
            result = subprocess.run(
                command,
                check=False,
                input=stdin,
                capture_output=True,
                env=env,
                timeout=30,
            )
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise HarnessError(f"Could not run git {args[0]}") from exc
        if result.returncode == 1 and allow_missing:
            return b""
        if result.returncode:
            raise HarnessError(f"git {args[0]} failed (exit {result.returncode})")
        return result.stdout


class CodexHarness:
    """Run an opted-in Codex CLI locally and seal its changes as a candidate."""

    def __init__(
        self,
        repo_dir: Path,
        workspace_dir: Path,
        *,
        enabled: bool = False,
        executable: str = "codex",
        timeout_seconds: float = 600,
        model: str | None = None,
        effort: str | None = None,
    ) -> None:
        if not isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Codex timeout must be positive")
        self.worktrees = WorktreeHarness(repo_dir, workspace_dir)
        self.enabled = enabled
        self.executable = executable
        self.timeout_seconds = timeout_seconds
        self.model = model
        self.effort = effort

    def run(self, request: CodingRequest) -> CodingResult:
        if not self.enabled:
            raise HarnessError("The Codex harness requires explicit enablement")
        return self.worktrees._create(
            request, lambda checkout: self._edit(checkout, request), kind="codex"
        )

    def _edit(self, checkout: Path, request: CodingRequest) -> None:
        self._execute(
            checkout,
            "Work in this checkout. Apply the requested local software change. "
            "Leave edits in the working tree and do not commit, push, or deploy.\n\n"
            f"{request.prompt}",
            sandbox="workspace-write",
        )

    def inspect[Result: BaseModel](
        self, request: CodingRequest, schema: type[Result]
    ) -> Result:
        """Run an independent read-only session and validate its structured result."""
        if not self.enabled:
            raise HarnessError("The Codex harness requires explicit enablement")
        base = self.worktrees._resolve(request.base_ref or "HEAD")
        key = hashlib.sha256(request.operation_id.encode()).hexdigest()
        with self.worktrees._checkout(base, key) as checkout:
            return self._structured(checkout, request.prompt, schema)

    def draft[Result: BaseModel](self, prompt: str, schema: type[Result]) -> Result:
        if not self.enabled:
            raise HarnessError("The Codex harness requires explicit enablement")
        with tempfile.TemporaryDirectory(prefix="sdlc-spec-") as directory:
            return self._structured(Path(directory), prompt, schema)

    def _structured[Result: BaseModel](
        self, checkout: Path, prompt: str, schema: type[Result]
    ) -> Result:
        with tempfile.TemporaryDirectory() as temp:
            schema_file = Path(temp) / "schema.json"
            output_file = Path(temp) / "result.json"
            schema_file.write_text(
                json.dumps(schema.model_json_schema()), encoding="utf-8"
            )
            self._execute(
                checkout,
                prompt,
                sandbox="read-only",
                options=(
                    "--output-schema",
                    str(schema_file),
                    "--output-last-message",
                    str(output_file),
                ),
            )
            try:
                with output_file.open("rb") as stream:
                    raw = stream.read(65_537)
                if len(raw) > 65_536:
                    raise ValueError("The structured response exceeded 64 KiB")
                return schema.model_validate_json(raw)
            except (OSError, ValueError):
                raise HarnessError(
                    "Codex did not produce the required structured result"
                ) from None

    def _execute(
        self,
        checkout: Path,
        prompt: str,
        *,
        sandbox: str,
        options: tuple[str, ...] = (),
    ) -> None:
        command = [
            self.executable,
            "--no-daemon",
            "--ask-for-approval",
            "never",
            "exec",
            "--sandbox",
            sandbox,
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--color",
            "never",
            "-c",
            "sandbox_workspace_write.network_access=false",
            "-c",
            "shell_environment_policy.ignore_default_excludes=false",
            *(("--model", self.model) if self.model else ()),
            *(
                ("-c", f"model_reasoning_effort={json.dumps(self.effort)}")
                if self.effort
                else ()
            ),
            *options,
            "-",
        ]
        env = {
            key: os.environ[key]
            for key in (*_CODEX_ENV, *_CODEX_AUTH)
            if key in os.environ
        }
        try:
            with subprocess.Popen(
                command,
                cwd=checkout,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                encoding="utf-8",
            ) as job:
                try:
                    communicate(job, prompt, self.timeout_seconds)
                except BaseException:
                    with suppress(ProcessLookupError):
                        os.killpg(job.pid, signal.SIGKILL)
                    job.wait()
                    raise
                if job.returncode:
                    raise HarnessError(f"Codex exited with status {job.returncode}")
        except subprocess.TimeoutExpired as exc:
            raise RunnerTimeout("Codex exceeded its time budget") from exc
        except (OSError, ValueError) as exc:
            raise HarnessError("Could not start the Codex CLI") from exc
