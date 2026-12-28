use super::*;
use crate::workflows::delivery::Scratch;

#[test]
#[ignore = "requires jj"]
fn local_handoff_preserves_dirty_files_and_installs_verified_tree() {
    for kind in ["apply", "commit"] {
        let workspace = Scratch(std::env::temp_dir().join(new_id()), true);
        let repo = &workspace.0;
        fs::create_dir(repo).unwrap();
        jj(repo, &["git", "init", "--no-colocate"]).unwrap();
        fs::write(repo.join("message"), "before\n").unwrap();
        jj(repo, &["commit", "-m", "Test base"]).unwrap();
        let base = base_revision(repo, "jj:@-").unwrap();
        let scratch = Scratch::create(repo, &base).unwrap();
        fs::write(scratch.0.join("message"), "after\n").unwrap();
        git(&scratch.0, &["add", "message"], None).unwrap();
        let send = || {
            deliver(
                repo,
                &scratch.0,
                &base,
                kind,
                "verified",
                "fixture",
                &mut serde_json::Value::Null,
            )
        };
        fs::write(repo.join("message"), "local\n").unwrap();
        assert!(send().is_err());
        assert_eq!(fs::read_to_string(repo.join("message")).unwrap(), "local\n");
        fs::write(repo.join("message"), "before\n").unwrap();
        let work = scratch.0.canonicalize().unwrap().join(".git/test-stage");
        jj(
            repo,
            &[
                "workspace",
                "add",
                "--no-colocate",
                "--name",
                "test-stage",
                "-r",
                &base,
                work.to_str().unwrap(),
            ],
        )
        .unwrap();
        assert_eq!(
            stage(repo, &work, &scratch.0, &base, "incorrect tree"),
            Err("Staged jj tree differs from approved files")
        );
        assert_eq!(fs::read_to_string(work.join("message")).unwrap(), "after\n");
        assert_eq!(fs::read_to_string(repo.join("message")).unwrap(), "before\n");
        jj(repo, &["workspace", "forget", "test-stage"]).unwrap();
        let head = send().unwrap();
        assert_eq!(fs::read_to_string(repo.join("message")).unwrap(), "after\n");
        assert_eq!(
            base_revision(repo, "jj:@-").unwrap(),
            if kind == "commit" { head } else { base }
        );
        assert_eq!(jj(repo, &["workspace", "list"]).unwrap().lines().count(), 1);
    }
}
