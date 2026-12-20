use super::*;

pub(crate) fn preflight(parent: &Value) -> Result<Value> {
    if parent["mode"] != "feature"
        || parent["status"] != "failed"
        || parent["inputs"]["_sdlc_feature"]["bugfix"].is_object()
    {
        return Err("Start Bugfix from a failed feature with a saved candidate");
    }
    revalidate(parent, true)?;
    let (project, _) = context(parent)?;
    let image = text(&project["check_image"])?;
    let repo = Path::new(text(&project["checkout"])?);
    let scratch = Scratch::create(repo, text(&parent["inputs"]["_sdlc_feature"]["base_sha"])?)?;
    let empty = scratch.0.join(".git/preflight");
    fs::create_dir(&empty).map_err(|_| "Cannot prepare preflight")?;
    crate::repository::timed_check(image, &empty, &["python", "-m", "pytest", "--version"], 1024, 30)
        .map_err(|_| "The offline image requires Python and pytest")?;
    Ok(json!({"ready":true,"image":image,"image_name":image}))
}

pub(crate) fn prepare(parent: &Value, child: &mut Value, payload: &Value) -> Result<()> {
    let spec = &payload["spec"];
    text(&spec["title"])?;
    text(&spec["brief"])?;
    for item in array(&spec["acceptance"])? {
        text(item)?;
    }
    let path = text(&payload["test_path"])?;
    let filename = path.rsplit('/').next().unwrap_or_default();
    if !safe(path)
        || path.len() > 240
        || !path.bytes().all(|b| b.is_ascii_alphanumeric() || b"_./-".contains(&b))
        || !filename.starts_with("test_")
        || !filename.ends_with(".py")
        || spec.get("source").is_some()
    {
        return Err("Choose a new test_*.py file under an allowed path");
    }
    let (project, _) = context(parent)?;
    if !array(&project["allowed_paths"])?
        .iter()
        .any(|v| v == "*" || v.as_str().is_some_and(|p| Path::new(path).starts_with(p)))
    {
        return Err("Test path outside project policy");
    }
    let config = source("KATA_DISCOVERY_CONFIG").map_err(|_| "Missing discovery")?;
    let flow = array(&config["flows"])?
        .iter()
        .find(|g| g["id"] == "feature-bugfix" && graph::valid(g))
        .ok_or("Bugfix workflow unavailable")?;
    child["graph"] = flow.clone();
    child["graph_id"] = flow["id"].clone();
    child["graph_name"] = flow["name"].clone();
    child["graph_version"] = flow["version"].clone();
    child["_previous_patch"] = parent["_patch"].clone();
    let input = &mut child["inputs"]["_sdlc_feature"];
    input["spec"] = spec.clone();
    input["openspec_source"] = Value::Null;
    input["execution"] = json!("files");
    input["god_mode"] = json!(false);
    input["super_god_mode"] = json!(false);
    input["bugfix"] = json!({"parent_run":parent["id"],"candidate":parent["candidate"],"test_path":path});
    Ok(())
}

fn regression(dir: &Path, project: &Value, path: &str, red: bool) -> Result<()> {
    let export = dir.join(".git/regression");
    fs::create_dir(&export).map_err(|_| "Cannot export regression")?;
    git(dir, &["checkout-index", "--all", "--prefix=.git/regression/"], None)?;
    let target = format!("{path}::test_bugfix_regression");
    let result = crate::repository::timed_check(
        text(&project["check_image"])?,
        &export,
        &[
            "python",
            "-m",
            "pytest",
            "-q",
            "-rA",
            "--tb=short",
            "--color=no",
            &target,
        ],
        32768,
        120,
    );
    let matches = |output: &str, verdict: &str| {
        output
            .lines()
            .any(|line| line.split_whitespace().take(2).eq([verdict, &target]))
    };
    match result {
        Err(out)
            if red
                && out.starts_with("Offline check failed (exit status: 1):")
                && matches(&out, "FAILED")
                && (out.contains("AssertionError") || out.contains("DID NOT RAISE")) =>
        {
            Ok(())
        }
        Ok(out) if !red && matches(&out, "PASSED") => Ok(()),
        _ if red => Err("Regression did not reproduce an assertion failure"),
        _ => Err("Regression did not pass"),
    }
}

pub(super) fn reproduce(record: &mut Value, dir: &Path, project: &Value, contract: &Value, sha: &str) -> Result<Value> {
    let input = &record["inputs"]["_sdlc_feature"];
    let path = text(&input["bugfix"]["test_path"])?;
    let base = text(&input["base_sha"])?;
    let parent = Scratch::create(Path::new(text(&project["checkout"])?), base)?;
    let (original, _) = candidate(&parent.0, base, text(&record["_previous_patch"])?, project, contract)?;
    if original != input["bugfix"]["candidate"]
        || !git(&parent.0, &["ls-tree", &original, "--", path], None)?.is_empty()
    {
        return Err("Invalid parent or existing test");
    }
    let entry = git(dir, &["ls-files", "-s", "--", path], None)?;
    if !entry.starts_with("100644 ") {
        return Err("Expected a regular regression test");
    }
    let test = fs::read(dir.join(path)).map_err(|_| "Missing regression")?;
    let delta = git(dir, &["diff", "--cached", "--binary", base, "--", path], None)?;
    git(&parent.0, &["apply", "--index", "-"], Some(&delta))?;
    if git(&parent.0, &["write-tree"], None)? != git(dir, &["write-tree"], None)? {
        return Err("Reproduction may only add the test");
    }
    regression(dir, project, path, true)?;
    let evidence = json!({"status":"reproduced","candidate":sha,"test_path":path,"sha256":digest(test)});
    record["_regression"] = json!(entry);
    record["candidate"] = json!(sha);
    Ok(evidence)
}

pub(super) fn sealed(record: &Value, dir: &Path) -> Result<()> {
    let path = text(&record["inputs"]["_sdlc_feature"]["bugfix"]["test_path"])?;
    if git(dir, &["ls-files", "-s", "--", path], None)? != text(&record["_regression"])? {
        return Err("Regression test changed");
    }
    Ok(())
}

pub(super) fn check(record: &mut Value, dir: &Path, project: &Value, sha: &str) -> Result<()> {
    regression(
        dir,
        project,
        text(&record["inputs"]["_sdlc_feature"]["bugfix"]["test_path"])?,
        false,
    )?;
    record["_regression_passed"] = json!(sha);
    Ok(())
}
