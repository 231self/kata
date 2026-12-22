//! Safe repository primitives shared by runner and handoff implementations.
use std::ffi::OsStr;
use std::io::Read;
use std::path::{Component, Path};
use std::process::{Command, Stdio};
use std::thread;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Change {
    pub path: String,
    pub mode: u32,
}

/// Accept only normalized relative paths contained by one of the declared roots.
pub fn allowed_path(path: &str, roots: &[&str]) -> bool {
    let p = Path::new(path);
    if p.as_os_str().is_empty() || p.components().any(|c| !matches!(c, Component::Normal(_))) {
        return false;
    }
    roots.iter().any(|root| p.starts_with(root))
}

/// Candidate diffs must contain regular files only (100644/100755); links and submodules
/// are rejected rather than followed or copied into the private candidate.
pub fn validate_changes(changes: &[Change], roots: &[&str]) -> Result<(), String> {
    for c in changes {
        if !allowed_path(&c.path, roots) {
            return Err(format!("disallowed path: {}", c.path));
        }
        if c.mode != 0o100644 && c.mode != 0o100755 {
            return Err(format!("non-regular change: {}", c.path));
        }
    }
    Ok(())
}

pub fn git_output(repo: &Path, args: &[&str]) -> Result<String, String> {
    let output = Command::new("git")
        .args(args)
        .current_dir(repo)
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_owned());
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
}

/// Checks are launched in an ephemeral, unprivileged, networkless container. No host
/// environment is inherited; the checkout is read-only and scratch output is isolated.
pub fn docker_check(image: &str, checkout: &Path, command: &[&str], max_output: usize) -> Result<String, String> {
    timed_check(image, checkout, command, max_output, 600)
}

pub fn timed_check(
    image: &str,
    checkout: &Path,
    command: &[&str],
    max_output: usize,
    seconds: u64,
) -> Result<String, String> {
    let CheckOutput {
        status,
        stdout: mut bytes,
        stderr: err,
        timed_out,
    } = run_check(image, checkout, command, max_output, seconds, false)?;
    if timed_out {
        return Err("Check timeout".into());
    }
    if !status.success() {
        let stderr = String::from_utf8_lossy(&err);
        let stdout = String::from_utf8_lossy(&bytes);
        let detail = if stderr.trim().is_empty() { stdout } else { stderr };
        let category = match status.code() {
            Some(137) => "Check interrupted",
            Some(125..=127) | None => "Check infrastructure unavailable",
            _ => "Offline check failed",
        };
        return Err(format!("{category} ({status}): {}", detail.trim()));
    }
    let remaining = max_output.saturating_sub(bytes.len());
    bytes.extend_from_slice(&err[..err.len().min(remaining)]);
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

pub(crate) mod diagnostics;

struct CheckOutput {
    status: std::process::ExitStatus,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
    timed_out: bool,
}

fn run_check(
    image: &str,
    checkout: &Path,
    command: &[&str],
    max_output: usize,
    seconds: u64,
    tail: bool,
) -> Result<CheckOutput, String> {
    if command.is_empty() || image.is_empty() || image.starts_with('-') || !(1..=3600).contains(&seconds) {
        return Err("Invalid offline check".into());
    }
    // All worker processes on the host use the same private scratch directory.
    let root = std::env::var_os("KATA_SCRATCH_ROOT")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let slot = root.join(".kata-check-slot");
    std::fs::create_dir(&slot)
        .or_else(|e| {
            if e.kind() == std::io::ErrorKind::AlreadyExists && !slot.is_symlink() && slot.is_dir() {
                Ok(())
            } else {
                Err(e)
            }
        })
        .map_err(|_| "Check admission unavailable")?;
    let lock = std::fs::File::open(slot).map_err(|_| "Check admission unavailable")?;
    lock.lock().map_err(|_| "Check admission unavailable")?;
    let name = format!("kata-check-{}", crate::routes::runs::new_id());
    let mut args = vec![
        "run",
        "--name",
        &name,
        "--pull=never",
        "--rm",
        "--network=none",
        "--read-only",
        "--user",
        "65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=512",
        "--memory=6g",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,size=4g,mode=1777",
        "--tmpfs",
        "/check-output:rw,exec,nosuid,size=4g,mode=0700,uid=65534,gid=65534",
        "--tmpfs",
        "/workspace:rw,exec,nosuid,size=2g,mode=0700,uid=65534,gid=65534",
        "-e",
        "TMPDIR=/tmp",
        "-e",
        "HOME=/check-output/home",
        "-e",
        "XDG_CACHE_HOME=/check-output/cache",
        "-e",
        "XDG_CONFIG_HOME=/check-output/config",
        "-e",
        "CARGO_HOME=/check-output/cargo",
        "-e",
        "CARGO_BUILD_JOBS=1",
        "-e",
        "npm_config_cache=/check-output/npm",
        "-e",
        "PIP_CACHE_DIR=/check-output/pip",
        "-v",
    ];
    let mount = format!(
        "{}:/source:ro",
        checkout.canonicalize().map_err(|e| e.to_string())?.display()
    );
    args.extend([
        &mount,
        "-w",
        "/workspace",
        "--entrypoint",
        "sh",
        image,
        "-ec",
        "mkdir -p \"$HOME\"; cp -R /source/. /workspace/; exec \"$@\"",
        "kata-check",
    ]);
    args.extend_from_slice(command);
    // Resolve the CLI before clearing the inherited environment; this also permits test shims.
    let docker = find_docker(std::env::var_os("PATH").as_deref().unwrap_or_default())
        .ok_or_else(|| "docker executable not found in PATH".to_owned())?;
    let mut child = Command::new(&docker)
        .args(args)
        .env_clear()
        .env("PATH", "/usr/local/bin:/usr/bin:/bin")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    // Failure summaries often follow thousands of successful build lines.
    fn drain<R: Read + Send + 'static>(mut reader: R, limit: usize, tail: bool) -> thread::JoinHandle<Vec<u8>> {
        thread::spawn(move || {
            let mut kept = std::collections::VecDeque::with_capacity(limit.min(8192));
            let mut buf = [0u8; 8192];
            loop {
                match reader.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        if tail {
                            kept.drain(..(kept.len() + n).saturating_sub(limit).min(kept.len()));
                        }
                        let remaining = limit.saturating_sub(kept.len());
                        let start = if tail { n.saturating_sub(limit) } else { 0 };
                        kept.extend(&buf[start..start + n.min(remaining)]);
                    }
                }
            }
            kept.into()
        })
    }
    let stdout = drain(child.stdout.take().expect("piped stdout"), max_output, tail);
    let stderr = drain(child.stderr.take().expect("piped stderr"), max_output, tail);
    let start = std::time::Instant::now();
    let (status, timed_out) = loop {
        if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
            break (status, false);
        }
        if start.elapsed().as_secs() >= seconds {
            let _ = child.kill();
            let status = child.wait();
            let _ = Command::new(&docker)
                .env_clear()
                .env("PATH", "/usr/local/bin:/usr/bin:/bin")
                .args(["rm", "-f", &name])
                .output();
            break (status.map_err(|_| "Check timeout")?, true);
        }
        thread::sleep(std::time::Duration::from_millis(25));
    };
    let bytes = stdout.join().map_err(|_| "stdout reader failed")?;
    let err = stderr.join().map_err(|_| "stderr reader failed")?;
    Ok(CheckOutput {
        status,
        stdout: bytes,
        stderr: err,
        timed_out,
    })
}

pub(crate) fn find_docker(path: &OsStr) -> Option<std::path::PathBuf> {
    std::env::split_paths(path)
        .map(|dir| dir.join("docker"))
        .find(|candidate| is_executable(candidate))
}

#[cfg(unix)]
fn is_executable(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path)
        .map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
        .unwrap_or(false)
}

#[cfg(not(unix))]
fn is_executable(path: &Path) -> bool {
    path.is_file()
}

#[cfg(test)]
mod docker_path_tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn skips_non_executable_docker_and_finds_later_executable() {
        let root = std::env::temp_dir().join(format!(
            "docker-path-{}-{}",
            std::process::id(),
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        let first = root.join("first");
        let second = root.join("second");
        std::fs::create_dir_all(&first).unwrap();
        std::fs::create_dir_all(&second).unwrap();
        let bad = first.join("docker");
        let good = second.join("docker");
        std::fs::write(&bad, "not executable").unwrap();
        std::fs::write(&good, "docker shim").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&bad, std::fs::Permissions::from_mode(0o644)).unwrap();
            std::fs::set_permissions(&good, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        let search = std::env::join_paths([&first, &second]).unwrap();
        assert_eq!(find_docker(&search), Some(good));
        let _ = std::fs::remove_dir_all(root);
    }
}
