use app::repository::{Change, allowed_path, validate_changes};
#[test]
fn paths_and_file_types_are_restricted() {
    let roots = ["src", "tests"];
    assert!(allowed_path("src/lib.rs", &roots));
    assert!(!allowed_path("../secret", &roots));
    assert!(!allowed_path("src/../secret", &roots));
    assert!(
        validate_changes(
            &[Change {
                path: "tests/a.rs".into(),
                mode: 0o100644
            }],
            &roots
        )
        .is_ok()
    );
    assert!(
        validate_changes(
            &[Change {
                path: "src/link".into(),
                mode: 0o120000
            }],
            &roots
        )
        .is_err()
    );
    assert!(
        validate_changes(
            &[Change {
                path: "Cargo.toml".into(),
                mode: 0o100644
            }],
            &roots
        )
        .is_err()
    );
}

#[cfg(unix)]
#[test]
fn docker_check_is_bounded_and_redirects_tool_state_to_scratch() {
    use std::{fs, os::unix::fs::PermissionsExt, path::PathBuf};
    let root = std::env::temp_dir().join(format!("repo-check-{}", std::process::id()));
    let bin = root.join("bin");
    fs::create_dir_all(&bin).unwrap();
    let docker = bin.join("docker");
    fs::write(
        &docker,
        r#"#!/bin/sh
set -eu
require_arg() { printf '%s\n' "$@" | grep -Fxq -- "$expected"; }
for expected in 'HOME=/check-output/home' '65534:65534' \
    '/check-output:rw,exec,nosuid,size=4g,mode=0700,uid=65534,gid=65534' \
    '/workspace:rw,exec,nosuid,size=2g,mode=0700,uid=65534,gid=65534'; do
    require_arg "$@"
done
printf '%010000d' 0
printf '%010000d' 0 >&2
"#,
    )
    .unwrap();
    fs::set_permissions(&docker, fs::Permissions::from_mode(0o755)).unwrap();
    let checkout = root.join("checkout");
    fs::create_dir_all(&checkout).unwrap();
    let old = std::env::var_os("PATH");
    unsafe {
        std::env::set_var("PATH", format!("{}:/usr/bin:/bin", bin.display()));
    }
    let result = app::repository::docker_check("image", &checkout, &["check"], 64);
    fs::write(
        &docker,
        r#"#!/bin/sh
if [ "$1" = rm ]; then
    touch "$(dirname "$0")/removed"
    exit 0
fi
exec sleep 15
"#,
    )
    .unwrap();
    let timeout = app::repository::timed_check("image", &checkout, &["check"], 64, 1);
    unsafe {
        if let Some(path) = old {
            std::env::set_var("PATH", path);
        } else {
            std::env::remove_var("PATH");
        }
    }
    assert!(result.unwrap().len() <= 64);
    assert_eq!(timeout.unwrap_err(), "Check timeout");
    assert!(bin.join("removed").is_file());
    let _ = fs::remove_dir_all(PathBuf::from(root));
}
