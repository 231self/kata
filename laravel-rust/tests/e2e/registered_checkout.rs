use super::*;

#[test]
#[ignore = "runs all registered checks in separate offline Docker containers"]
fn verify_registered_revision() {
    let registry = source("SDLC_FEATURE_PROJECTS").ok().unwrap();
    let project = &registry["kata-self"];
    let repo = Path::new(project["checkout"].as_str().unwrap());
    let revision = std::env::var("KATA_VERIFY_REVISION").unwrap();
    assert_eq!(revision.len(), 40);
    assert!(revision.bytes().all(|b| b.is_ascii_hexdigit()));
    let scratch = Scratch::create(repo, &revision).unwrap();
    let contract = contract(&scratch.0, &revision, project).unwrap();
    let export = scratch.0.join(".git/export");
    fs::create_dir(&export).unwrap();
    git(&scratch.0, &["checkout-index", "--all", "--prefix=.git/export/"], None).unwrap();
    let mut failures = Vec::new();
    for check in array(&project["checks"])
        .unwrap()
        .iter()
        .chain(array(&contract["checks"]["candidate_only"]).unwrap())
    {
        let argv = array(&check["argv"])
            .unwrap()
            .iter()
            .map(|v| text(v).unwrap())
            .collect::<Vec<_>>();
        let result = crate::repository::timed_check(
            text(&project["check_image"]).unwrap(),
            &export,
            &argv,
            131072,
            check["timeout"].as_u64().unwrap_or(600),
        );
        println!(
            "{revision} {}: {}",
            check["name"],
            if result.is_ok() { "pass" } else { "fail" }
        );
        if let Err(error) = result {
            failures.push((
                check["name"].clone(),
                error
                    .chars()
                    .rev()
                    .take(1500)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect::<String>(),
            ));
        }
    }
    assert!(failures.is_empty(), "{failures:?}");
}

#[test]
#[ignore = "requires the configured kata-self jj workspace and local Docker image"]
fn registered_jj_base_can_be_exported_and_checked() {
    let registry = source("SDLC_FEATURE_PROJECTS").ok().unwrap();
    let project = &registry["kata-self"];
    let repo = Path::new(project["checkout"].as_str().unwrap());
    assert_eq!(project["base_branch"], "jj:@-");
    let base = base_revision(repo, "jj:@-").unwrap();
    let policy = contract(repo, &base, project).unwrap();
    let scratch = Scratch::create(repo, &base).unwrap();
    assert_eq!(git(&scratch.0, &["rev-parse", "HEAD"], None).unwrap().trim(), base);
    assert_eq!(contract(&scratch.0, &base, project).unwrap(), policy);
    let export = scratch.0.join(".git/export");
    fs::create_dir(&export).unwrap();
    git(&scratch.0, &["checkout-index", "--all", "--prefix=.git/export/"], None).unwrap();
    assert!(export.join(".kata/project.json").is_file());
    crate::repository::timed_check(
        project["check_image"].as_str().unwrap(),
        &export,
        &[
            "sh",
            "-exc",
            "test -f .kata/project.json && test ! -e .jj && test ! -e .git && ! touch /source/probe && touch ./probe",
        ],
        8192,
        30,
    )
    .unwrap();
    let mut commands = CommandContainer::start(&scratch.0, project["check_image"].as_str().unwrap()).unwrap();
    let name = commands.0.clone();
    let status = Command::new("docker")
        .args([
            "exec",
            &name,
            "sh",
            "-exc",
            "test -f .kata/project.json && test ! -e .git && test ! -e .jj && echo test > probe",
        ])
        .status()
        .unwrap();
    commands.remove().unwrap();
    assert!(status.success());
    assert!(
        !Command::new("docker")
            .args(["inspect", &name])
            .output()
            .unwrap()
            .status
            .success()
    );
    git(&scratch.0, &["--work-tree=.git/kata-command", "add", "-A"], None).unwrap();
    assert_eq!(
        git(&scratch.0, &["diff", "--cached", "--name-only"], None).unwrap(),
        "probe\n"
    );
    assert_eq!(base_revision(repo, "jj:@-").unwrap(), base);
}
