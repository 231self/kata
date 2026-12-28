use super::{Result, base_revision, git, new_id, safe};
use std::{fs, path::Path, process::Command};

fn jj(repo: &Path, args: &[&str]) -> Result<String> {
    let output = Command::new("jj")
        .current_dir(repo)
        .args(["--no-pager", "--color=never"])
        .args(args)
        .output()
        .map_err(|_| "jj unavailable")?;
    if !output.status.success() {
        return Err("jj operation failed");
    }
    String::from_utf8(output.stdout).map_err(|_| "Invalid jj output")
}

pub(crate) fn clean(repo: &Path, base: &str) -> Result<String> {
    let current = jj(
        repo,
        &[
            "log",
            "--no-graph",
            "-r",
            "@ & empty() & ~conflicts() & ~bookmarks() & ~merges()",
            "-T",
            "commit_id ++ description",
        ],
    )?;
    if current.len() != base.len() || base_revision(repo, "jj:@-")? != base {
        return Err("A clean jj checkout at the verified base is required");
    }
    Ok(current)
}

fn tree(repo: &Path, revision: &str) -> Result<String> {
    git(repo, &["rev-parse", "--verify", &format!("{revision}^{{tree}}")], None)
}

// Build and compare the complete tree before changing the operator's workspace.
fn stage(repo: &Path, work: &Path, dir: &Path, base: &str, expected: &str) -> Result<String> {
    let paths = git(
        dir,
        &["diff", "--cached", "--no-renames", "--name-only", "-z", base],
        None,
    )?;
    for path in paths.split_terminator('\0') {
        if !safe(path) {
            return Err("Invalid handoff path");
        }
        let source = dir.join(path);
        let target = work.join(path);
        for ancestor in Path::new(path).ancestors().skip(1) {
            let local = repo.join(ancestor);
            if local.is_symlink() || work.join(ancestor).is_symlink() || (local.exists() && !local.is_dir()) {
                return Err("Unsafe handoff directory");
            }
        }
        if !target.exists() && repo.join(path).symlink_metadata().is_ok() {
            return Err("Untracked file would be overwritten");
        }
        if source.exists() {
            let parent = target.parent().ok_or("Missing directory")?;
            fs::create_dir_all(parent).map_err(|_| "Cannot create handoff directory")?;
            if parent.canonicalize().ok().as_deref() != Some(parent) || target.is_symlink() || source.is_symlink() {
                return Err("Unsafe handoff path");
            }
            fs::copy(source, target).map_err(|_| "Cannot copy handoff file")?;
        } else {
            fs::remove_file(target).map_err(|_| "Cannot remove handoff file")?;
        }
    }
    jj(work, &["status"])?;
    let head = base_revision(work, "jj:@")?;
    if base_revision(work, "jj:@-")? != base || tree(work, &head)? != expected {
        return Err("Staged jj tree differs from approved files");
    }
    Ok(head)
}

pub(super) fn deliver(
    repo: &Path,
    dir: &Path,
    base: &str,
    kind: &str,
    candidate: &str,
    run: &str,
    effect: &mut serde_json::Value,
) -> Result<String> {
    let original = clean(repo, base)?;
    let expected = git(dir, &["write-tree"], None)?;
    let name = format!("kata-{}", new_id());
    let work = dir
        .canonicalize()
        .map_err(|_| "Invalid scratch path")?
        .join(".git/handoff");
    let message = format!("Deliver verified Kata candidate {candidate}\n\nRun: {run}");
    jj(
        repo,
        &[
            "workspace",
            "add",
            "--no-colocate",
            "--name",
            &name,
            "-r",
            base,
            "-m",
            &message,
            work.to_str().ok_or("Invalid workspace path")?,
        ],
    )?;
    let result = (|| {
        let head = stage(repo, &work, dir, base, &expected)?;
        if clean(repo, base)? != original {
            return Err("jj checkout changed during handoff");
        }
        *effect = serde_json::Value::Bool(true);
        if kind == "commit" {
            jj(repo, &["new", &head])?;
            if base_revision(repo, "jj:@-")? != head {
                return Err("Unexpected jj parent");
            }
        } else {
            jj(repo, &["restore", "--from", &head, "--into", &original])?;
        }
        jj(repo, &["status"])?;
        let current = base_revision(repo, "jj:@")?;
        if tree(repo, &current)? != expected {
            return Err("Unexpected jj handoff tree");
        }
        Ok(head)
    })();
    jj(repo, &["workspace", "forget", &name])?;
    result
}

#[cfg(test)]
#[path = "../../../tests/unit/jj.rs"]
mod tests;
