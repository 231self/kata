use super::*;

fn eligible(parent: &Value) -> Result<()> {
    if parent["_legacy"] == true
        || parent["mode"] != "feature"
        || parent["status"] != "failed"
        || parent["inputs"]["_sdlc_feature"]["bugfix"].is_object()
    {
        return Err("Start Bugfix from a failed feature with a saved candidate");
    }
    Ok(())
}

pub(crate) fn suggest(parent: &Value, runner: &str) -> Result<Value> {
    eligible(parent)?;
    let input = &parent["inputs"]["_sdlc_feature"];
    if input["runner"] != runner {
        return Err("Select the parent runner");
    }
    let (project, adapters) = context(parent)?;
    let repo = Path::new(text(&project["checkout"])?);
    let base = text(&input["base_sha"])?;
    let contract = contract(repo, base, &project)?;
    let scratch = Scratch::create(repo, base)?;
    let (sha, _) = candidate(&scratch.0, base, text(&parent["_patch"])?, &project, &contract)?;
    if parent["candidate"] != sha {
        return Err("Parent candidate changed");
    }
    let config = &adapters[runner];
    let request = json!({"node":"suggest","candidate":sha,"spec":input["spec"],"patch":parent["_patch"],
        "failure":parent["_last_failure"],"reviews":parent["reviews"],"allowed_paths":project["allowed_paths"],"execution":"files"});
    let reply = if native(config) {
        run_native(config, &scratch.0, &request, &LiveActivity::none())?
    } else {
        adapter(&config["suggest"], request)?
    };
    if reply["candidate"] != sha {
        return Err("No verified suggestion for this candidate");
    }
    let path = text(&reply["test_path"])?;
    validate_path(path, &project)?;
    if !git(&scratch.0, &["ls-tree", &sha, "--", path], None)?.is_empty() {
        return Err("Suggested test already exists");
    }
    let mut result = json!({"test_path":path});
    for (key, max) in [("title", 160), ("expected_behavior", 2000), ("rationale", 2000)] {
        let field = text(&reply[key])?.trim();
        if field.is_empty() || field.len() > max {
            return Err("Invalid Bugfix suggestion");
        }
        result[key] = json!(field);
    }
    Ok(result)
}

fn command(contract: &Value) -> Result<&Value> {
    let command = contract
        .get("bugfix")
        .filter(|value| value.is_object())
        .ok_or("Project contract does not define a Bugfix command")?;
    if !array(&command["argv"])?
        .iter()
        .any(|arg| text(arg).is_ok_and(|value| value.contains("{test}")))
    {
        return Err("Bugfix command must reference {test}");
    }
    Ok(command)
}

pub(crate) fn preflight(parent: &Value) -> Result<Value> {
    eligible(parent)?;
    revalidate(parent, true)?;
    let (project, _) = context(parent)?;
    let image = text(&project["check_image"])?;
    let repo = Path::new(text(&project["checkout"])?);
    let base = text(&parent["inputs"]["_sdlc_feature"]["base_sha"])?;
    let contract = contract(repo, base, &project)?;
    command(&contract)?;
    super::checks::prepare(&contract, repo, base)?;
    Ok(json!({"ready":true,"image":image,"image_name":image}))
}

pub(crate) fn prepare(parent: &Value, child: &mut Value, payload: &Value) -> Result<()> {
    let spec = &payload["spec"];
    text(&spec["title"])?;
    text(&spec["brief"])?;
    for item in array(&spec["acceptance"])? {
        text(item)?;
    }
    if spec.get("source").is_some() {
        return Err("Bugfix requires a manual specification");
    }
    let path = text(&payload["test_path"])?;
    let (project, _) = context(parent)?;
    validate_path(path, &project)?;
    configure(parent, child, spec, path)
}

fn validate_path(path: &str, project: &Value) -> Result<()> {
    let filename = path.rsplit('/').next().unwrap_or_default().to_ascii_lowercase();
    if !safe(path)
        || path.len() > 240
        || !path.bytes().all(|b| b.is_ascii_alphanumeric() || b"_./-".contains(&b))
        || !filename.contains('.')
        || !(filename.contains("test") || filename.contains("spec"))
        || path.starts_with(".kata/")
        || path.contains("openspec/changes/")
    {
        return Err("Choose a new test file under an allowed path");
    }
    if !array(&project["allowed_paths"])?
        .iter()
        .any(|v| v == "*" || v.as_str().is_some_and(|p| Path::new(path).starts_with(p)))
    {
        return Err("Test path outside project policy");
    }
    Ok(())
}

fn configure(parent: &Value, child: &mut Value, spec: &Value, path: &str) -> Result<()> {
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

fn regression(dir: &Path, project: &Value, contract: &Value, path: &str, red: bool) -> Result<()> {
    let export = dir.join(".git/regression");
    fs::create_dir(&export).map_err(|_| "Cannot export regression")?;
    git(dir, &["checkout-index", "--all", "--prefix=.git/regression/"], None)?;
    let command = command(contract)?;
    let args = array(&command["argv"])?
        .iter()
        .map(text)
        .map(|arg| arg.map(|value| value.replace("{test}", path)))
        .collect::<Result<Vec<_>>>()?;
    let argv = args.iter().map(String::as_str).collect::<Vec<_>>();
    let result = crate::repository::timed_check(
        text(&project["check_image"])?,
        &export,
        &argv,
        32768,
        command["timeout"].as_u64().unwrap_or(120),
    );
    match (red, result) {
        (true, Err(out))
            if out.starts_with("Offline check failed (exit status:")
                && !out.starts_with("Check infrastructure unavailable") =>
        {
            Ok(())
        }
        (false, Ok(_)) => Ok(()),
        (true, _) => Err("Regression did not reproduce an assertion failure"),
        (false, _) => Err("Regression did not pass"),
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
    regression(dir, project, contract, path, true)?;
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

pub(super) fn check(record: &mut Value, dir: &Path, project: &Value, contract: &Value, sha: &str) -> Result<()> {
    regression(
        dir,
        project,
        contract,
        text(&record["inputs"]["_sdlc_feature"]["bugfix"]["test_path"])?,
        false,
    )?;
    record["_regression_passed"] = json!(sha);
    Ok(())
}
