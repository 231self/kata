import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sdlc_graph.feature import (
    FeatureActions,
    FeatureConfigurationError,
    FeatureSpec,
    intake,
    run_options,
    snapshotted_run_in,
)
from sdlc_graph.harness import (
    CodingRequest,
    ExistingWorkspace,
    HarnessError,
    WorktreeHarness,
)
from sdlc_graph.run_stop import StopRequested
from sdlc_graph.runners import NativeHarness


def git(repo: Path, *args: str) -> bytes:
    return WorktreeHarness._git(repo, *args)


@pytest.fixture(params=[None, "kata"])
def workspace(tmp_path, request):
    name = request.param
    if name and not shutil.which("jj"):
        pytest.skip("jj is not installed")
    source, directory, private = (tmp_path / item for item in ("source", "provided", "private.git"))
    source.mkdir()
    git(source, "init", "-b", "main")
    (source / "tracked.txt").write_text("original\n")
    (source / ".gitignore").write_text("ignored.txt\n.venv/\nignored-mixed/\n")
    (source / "ignored-mixed").mkdir()
    (source / "ignored-mixed" / "tracked.txt").write_text("tracked inside ignored directory\n")
    git(source, "add", ".")
    git(source, "add", "-f", "ignored-mixed/tracked.txt")
    git(source, "commit", "-m", "original")
    if name:
        subprocess.run(["jj", "git", "init", "--colocate", str(source)], check=True, capture_output=True)
        subprocess.run(["jj", "-R", str(source), "workspace", "add", "--name", name, "-r", "main", str(directory)], check=True, capture_output=True)
    else:
        git(source, "worktree", "add", "--detach", str(directory), "main")
    (source / "tracked.txt").write_text("workflow base\n")
    git(source, "add", "tracked.txt")
    tree = git(source, "write-tree").strip().decode()
    original = git(source, "rev-parse", "main").strip().decode()
    base = git(source, "commit-tree", tree, "-p", original, "-m", "workflow base").strip().decode()
    git(source, "update-ref", "refs/heads/workflow-base", base)
    git(tmp_path, "clone", "--bare", "--depth=1", "--branch", "workflow-base", source.as_uri(), str(private))
    return ExistingWorkspace(source, directory, name), private, base


def test_existing_workspace_policy_reaches_feature_runner(workspace, tmp_path, monkeypatch):
    existing, _, base = workspace
    settings = tmp_path / "projects.json"
    policy = {
        "name": "Test project",
        "checkout": str(existing.source),
        "base_branch": "workflow-base",
        "allowed_paths": ["*"],
        "check_image": "fixture",
        "checks": [{"name": "Check", "argv": ["true"]}],
        "workspace_dir": str(existing.directory),
        "jj_workspace": existing.jj_name,
        "run_workspaces": {"approved-alternate": {
            "workspace_dir": str(existing.directory), "jj_workspace": existing.jj_name, "name": "Alternate"
        }},
    }
    settings.write_text(json.dumps({"test": policy}))
    monkeypatch.setenv("SDLC_FEATURE_PROJECTS", str(settings))
    spec = FeatureSpec(title="Test feature", brief="Use an existing workspace", acceptance=["No extra checkout"])
    request = intake("test", spec, "pi")
    assert request["base_sha"] == base
    assert request["workspace_dir"] == str(existing.directory)
    assert FeatureActions("run", "plan", 1, tmp_path, request, {}).runner.worktrees.existing == existing
    options = run_options("test")
    assert options["base_sha"] == base
    assert options["base_ref"] == "workflow-base"
    assert options["default_run_in"] == "configured"
    assert [option["id"] for option in options["options"]] == ["managed", "configured", "approved-alternate"]
    alternate = intake("test", spec, "claude", run_in="approved-alternate")
    assert snapshotted_run_in(alternate) == "approved-alternate"
    assert FeatureActions("run", "plan", 1, tmp_path, alternate, {}).runner.worktrees.existing == existing
    managed = intake("test", spec, "codex", run_in="managed")
    assert managed["base_sha"] == base
    assert "workspace_dir" not in managed
    assert snapshotted_run_in(managed) == "managed"
    assert snapshotted_run_in({"workspace_dir": str(existing.directory)}) == "configured"
    with pytest.raises(FeatureConfigurationError, match="no longer available"):
        intake("test", spec, "pi", run_in="unapproved")
    with pytest.raises(FeatureConfigurationError, match="Pi, OpenCode, or Claude Code"):
        intake("test", spec, "codex")
    policy["jj_workspace"] = "different-name"
    settings.write_text(json.dumps({"test": policy}))
    with pytest.raises(FeatureConfigurationError, match="jj workspace"):
        intake("test", spec, "pi")


def test_discovery_lists_linked_workspaces_without_registry_entries(workspace, tmp_path, monkeypatch):
    existing, _, base = workspace
    extra = (tmp_path / "Git worktree with spaces").resolve()
    git(existing.source, "worktree", "add", "--detach", str(extra), base)
    config = tmp_path / "projects.json"
    config.write_text(json.dumps({"test": {
        "name": "Test project", "checkout": str(existing.source), "base_branch": "workflow-base",
        "allowed_paths": ["*"], "check_image": "fixture", "checks": [{"name": "Check", "argv": ["true"]}],
    }}))
    monkeypatch.setenv("SDLC_FEATURE_PROJECTS", str(config))
    options = run_options("test")
    assert options["default_run_in"] == "managed"
    by_dir = {option["directory"]: option for option in options["options"] if option["directory"]}
    assert set(by_dir) == {str(existing.directory), str(extra)}
    discovered = by_dir[str(existing.directory)]
    assert discovered["discovered"] == ("jj" if existing.jj_name else "git")
    assert by_dir[str(extra)]["discovered"] == "git"

    spec = FeatureSpec(title="Test feature", brief="Use an existing workspace", acceptance=["No extra checkout"])
    request = intake("test", spec, "pi", run_in=discovered["id"])
    assert request["base_sha"] == base
    assert request["workspace_dir"] == str(existing.directory)
    assert FeatureActions("run", "plan", 1, tmp_path, request, {}).runner.worktrees.existing == existing

    git(existing.source, "worktree", "remove", str(extra))
    assert by_dir[str(extra)] not in run_options("test")["options"]
    with pytest.raises(FeatureConfigurationError, match="no longer available"):
        intake("test", spec, "pi", run_in=by_dir[str(extra)]["id"])


def test_native_runner_reuses_workspace_and_seals_candidate(workspace, tmp_path, monkeypatch):
    existing, private, base = workspace
    _, original = existing.locate()
    runner = NativeHarness("pi", private, tmp_path / "unused", 30, existing=existing)
    ignored_file = existing.directory / "ignored.txt"
    ignored_file.write_text("keep original artifact\n")
    venv = existing.directory / ".venv"
    venv.mkdir()
    (venv / "symlink").symlink_to(tmp_path / "outside")
    mixed = existing.directory / "ignored-mixed" / "ignored.txt"
    mixed.write_text("keep alongside tracked file\n")
    git_exclude = existing.locate()[0] / "info" / "exclude"
    with git_exclude.open("a") as stream:
        stream.write("/locally-excluded.txt\n")
    locally_excluded = existing.directory / "locally-excluded.txt"
    locally_excluded.write_text("keep locally excluded file\n")

    def execute(directory, prompt, access, **_):
        assert directory == existing.directory
        assert not any(path.exists() for path in (ignored_file, venv, mixed, locally_excluded))
        assert (mixed.parent / "tracked.txt").exists()
        tracked = directory / "tracked.txt"
        if access == "write":
            assert tracked.read_text() == "workflow base\n"
            tracked.unlink()
            (directory / "candidate.txt").write_text("candidate\n")
            (directory / "ignored.txt").write_text("ignored output\n")
        else:
            assert not tracked.exists()
            assert (directory / "candidate.txt").read_text() == "candidate\n"
            assert not (directory / "ignored.txt").exists()
        return '{"operation_id":"review","prompt":"ok"}'

    monkeypatch.setattr(runner, "_execute", execute)
    request = CodingRequest(operation_id="implement", prompt="edit", base_ref=base)
    result = runner.run(request)
    assert result.changed_paths == ("candidate.txt", "tracked.txt")
    assert runner.run(request) == result
    runner.inspect(CodingRequest(operation_id="review", prompt="read", base_ref=result.commit_sha), CodingRequest)
    assert git(private, "show", f"{result.commit_sha}:candidate.txt") == b"candidate\n"
    assert not (tmp_path / "unused").exists()
    assert (existing.directory / "tracked.txt").read_text() == "original\n"
    assert not (existing.directory / "candidate.txt").exists()
    assert ignored_file.read_text() == "keep original artifact\n"
    assert (venv / "symlink").readlink() == tmp_path / "outside"
    assert mixed.read_text() == "keep alongside tracked file\n"
    assert locally_excluded.read_text() == "keep locally excluded file\n"
    assert not list(existing.directory.parent.glob(".kata-ignored-*"))
    assert existing.locate()[1] == original


def test_existing_workspace_preserves_ignored_file_when_candidate_tracks_its_path(workspace, tmp_path):
    existing, private, base = workspace
    local = existing.directory / "ignored.txt"
    local.write_text("local data\n")
    harness = WorktreeHarness(private, tmp_path / "unused", existing=existing)

    def edit(directory):
        (directory / ".gitignore").write_text(".venv/\nignored-mixed/\n")
        assert not local.exists()
        local.write_text("candidate data\n")

    result = harness.apply(CodingRequest(operation_id="edit", prompt="edit", base_ref=base), edit)
    assert local.read_text() == "local data\n"
    with harness._checkout(result.commit_sha, "review") as (directory, _):
        assert directory == existing.directory
        assert local.read_text() == "candidate data\n"
    assert local.read_text() == "local data\n"


@pytest.mark.parametrize("name", ["tracked.txt", "untracked.txt"])
def test_existing_workspace_refuses_uncommitted_files(workspace, tmp_path, name):
    existing, private, base = workspace
    file = existing.directory / name
    file.write_text("keep me\n")
    harness = WorktreeHarness(private, tmp_path / "unused", existing=existing)
    with pytest.raises(HarnessError, match="tracked edits or non-ignored untracked files"):
        harness.apply(CodingRequest(operation_id="edit", prompt="edit", base_ref=base), lambda _: pytest.fail("must not edit"))
    assert file.read_text() == "keep me\n"


def test_existing_workspace_restores_files_on_stop(workspace, tmp_path):
    existing, private, base = workspace
    harness = WorktreeHarness(private, tmp_path / "unused", existing=existing)

    ignored = existing.directory / "ignored.txt"
    ignored.write_text("keep on stop\n")

    def stop(directory):
        assert not ignored.exists()
        (directory / "tracked.txt").write_text("unfinished\n")
        (directory / "new.txt").write_text("unfinished\n")
        raise StopRequested

    with pytest.raises(StopRequested):
        harness.apply(CodingRequest(operation_id="edit", prompt="edit", base_ref=base), stop)
    assert (existing.directory / "tracked.txt").read_text() == "original\n"
    assert not (existing.directory / "new.txt").exists()
    assert ignored.read_text() == "keep on stop\n"
