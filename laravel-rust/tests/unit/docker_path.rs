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
