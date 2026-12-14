import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from sdlc_graph.harness import (
    CodexHarness,
    CodingRequest,
    CodingResult,
    HarnessError,
    OperationConflictError,
    WorktreeHarness,
)
from sdlc_graph.run_stop import StopRequested


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test Author",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()


@pytest.fixture
def harness(tmp_path: Path) -> WorktreeHarness:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--initial-branch=main")
    (repo / "seed.txt").write_text("seed\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "seed")
    return WorktreeHarness(repo, tmp_path / "worktrees")


def test_stopping_an_edit_retains_unverified_files_only_in_private_worktree(harness):
    def edit(checkout):
        (checkout / "unfinished.txt").write_text("partial work")
        raise StopRequested

    with pytest.raises(StopRequested):
        harness.apply(CodingRequest(operation_id="interrupted", prompt="Test"), edit)
    [retained] = harness.workspace_dir.glob("coding-*/checkout/unfinished.txt")
    assert retained.read_text() == "partial work"
    assert not (harness.repo_dir / "unfinished.txt").exists()
    assert not git(harness.repo_dir, "for-each-ref", "refs/sdlc-graph/coding")


def test_candidate_rejects_filenames_that_cannot_round_trip(harness, monkeypatch):
    git_original = harness._git

    def git_with_invalid_path(repo, *args, **kwargs):
        if args[0] == "diff-tree":
            return b"invalid-\xff.txt\0"
        return git_original(repo, *args, **kwargs)

    monkeypatch.setattr(harness, "_git", git_with_invalid_path)
    with pytest.raises(HarnessError, match="filenames must be valid UTF-8"):
        harness.apply(
            CodingRequest(operation_id="invalid-path", prompt="Test"), lambda _: None
        )
    assert not git(harness.repo_dir, "for-each-ref", "refs/sdlc-graph/coding")


def test_parallel_candidates_merge_without_moving_source(
    harness: WorktreeHarness,
) -> None:
    base = harness.head_sha()
    started = Barrier(2, timeout=10)

    def candidate(name: str) -> CodingResult:
        request = CodingRequest(
            operation_id=name, prompt=f"create {name}", base_ref=base
        )

        def edit(checkout: Path) -> None:
            (checkout / name).write_text(name)
            started.wait()
            assert {file.name for file in checkout.glob("*.txt")} == {"seed.txt", name}

        return harness.apply(request, edit)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(candidate, ["left.txt", "right.txt"])

    merged = harness.merge(
        "merge", base_ref=base, candidates=[left.commit_sha, right.commit_sha]
    )
    assert merged.changed_paths == ("left.txt", "right.txt")
    assert harness.read_file(merged.commit_sha, "left.txt") == "left.txt"
    assert harness.read_file(merged.commit_sha, "right.txt") == "right.txt"
    assert git(
        harness.repo_dir, "show", "-s", "--format=%P", merged.commit_sha
    ).split() == [
        base,
        left.commit_sha,
        right.commit_sha,
    ]
    assert harness.head_sha() == base
    assert git(harness.repo_dir, "status", "--porcelain") == ""
    assert (
        git(harness.repo_dir, "worktree", "list", "--porcelain").count("worktree ") == 1
    )


def test_concurrent_retry_reuses_sealed_git_artifact(harness: WorktreeHarness) -> None:
    request = CodingRequest(operation_id="same", prompt="create file")
    start = Barrier(2, timeout=10)
    calls = []
    other = WorktreeHarness(
        harness.repo_dir, harness.workspace_dir.parent / "other-worker"
    )

    def attempt(worker: WorktreeHarness) -> CodingResult:
        start.wait()

        def edit(checkout: Path) -> None:
            calls.append(checkout)
            (checkout / "file").write_text("artifact")

        return worker.apply(request, edit)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(attempt, [harness, other])

    assert left == right
    assert len(calls) == 1
    with pytest.raises(OperationConflictError, match="different inputs"):
        harness.apply(
            request.model_copy(update={"prompt": "different edit"}),
            lambda _: pytest.fail(),
        )


def test_conflicting_integration_does_not_seal(harness: WorktreeHarness) -> None:
    left = harness.apply(
        CodingRequest(operation_id="left", prompt="replace seed"),
        lambda checkout: (checkout / "seed.txt").write_text("left\n"),
    )
    right = harness.apply(
        CodingRequest(operation_id="right", prompt="replace seed"),
        lambda checkout: (checkout / "seed.txt").write_text("right\n"),
    )
    with pytest.raises(HarnessError, match="cherry-pick"):
        harness.merge(
            "merge",
            base_ref=left.base_sha,
            candidates=[left.commit_sha, right.commit_sha],
        )

    clean = harness.apply(
        CodingRequest(operation_id="right alternative", prompt="add comment"),
        lambda checkout: (checkout / "comment.txt").write_text("comment\n"),
    )
    merged = harness.merge(
        "merge", base_ref=left.base_sha, candidates=[left.commit_sha, clean.commit_sha]
    )
    assert harness.read_file(merged.commit_sha, "seed.txt") == "left\n"
    assert harness.read_file(merged.commit_sha, "comment.txt") == "comment\n"
    assert harness.head_sha() == left.base_sha


def write_fake_codex(path: Path, script: str) -> str:
    path.write_text(f"#!{sys.executable}\n{script}")
    path.chmod(0o700)
    return str(path)


def test_codex_requires_opt_in_and_uses_stdin(
    harness: WorktreeHarness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = CodingRequest(operation_id="cli", prompt="literal $(command) text")
    executable = write_fake_codex(
        tmp_path / "fake-codex",
        """
import os
import sys
from pathlib import Path

assert "--sandbox" in sys.argv and "workspace-write" in sys.argv
assert "--ask-for-approval" in sys.argv and "never" in sys.argv
assert "sandbox_workspace_write.network_access=false" in sys.argv
assert sys.argv[-1] == "-"
assert "UNRELATED_PRIVATE_VALUE" not in os.environ
prompt = sys.stdin.read()
assert prompt.endswith("literal $(command) text")
assert Path(".git").is_file()
Path("agent.txt").write_text("edited")
""",
    )
    monkeypatch.setenv("UNRELATED_PRIVATE_VALUE", "unrelated")
    with pytest.raises(HarnessError, match="explicit enablement"):
        CodexHarness(
            harness.repo_dir, harness.workspace_dir, executable=executable
        ).run(request)

    codex = CodexHarness(
        harness.repo_dir, harness.workspace_dir, enabled=True, executable=executable
    )
    result = codex.run(request)
    Path(executable).unlink()
    assert codex.run(request) == result
    assert result.changed_paths == ("agent.txt",)
    assert harness.read_file(result.commit_sha, "agent.txt") == "edited"


def test_timed_out_codex_can_retry_in_clean_worktree(
    harness: WorktreeHarness, tmp_path: Path
) -> None:
    executable = write_fake_codex(
        tmp_path / "fake-codex",
        """
import time
from pathlib import Path

Path("partial").write_text("not a sealed artifact")
time.sleep(30)
""",
    )
    request = CodingRequest(operation_id="timeout", prompt="test retry")
    codex = CodexHarness(
        harness.repo_dir,
        harness.workspace_dir,
        enabled=True,
        executable=executable,
        timeout_seconds=0.4,
    )
    with pytest.raises(HarnessError, match="time budget"):
        codex.run(request)

    write_fake_codex(
        Path(executable),
        """
from pathlib import Path

assert not Path("partial").exists()
Path("fixed").write_text("clean candidate")
""",
    )
    assert codex.run(request).changed_paths == ("fixed",)


def test_immutable_read_accepts_regular_file_and_rejects_symlink(
    harness: WorktreeHarness,
):
    request = CodingRequest(
        operation_id="file-modes", prompt="add benign example files"
    )

    def edit(checkout: Path) -> None:
        (checkout / "text[1].txt").write_text("example content")
        (checkout / "linked.txt").symlink_to("text[1].txt")

    candidate = harness.apply(request, edit)
    assert harness.read_file(candidate.commit_sha, "text[1].txt") == "example content"
    with pytest.raises(HarnessError, match="not a regular file"):
        harness.read_file(candidate.commit_sha, "linked.txt")
