use super::{Result, Scratch, array, candidate, context, contract, git, text};
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

pub(super) fn prepare(contract: &Value, repo: &Path, base: &str) -> Result<()> {
    let Some(recipe) = contract.get("check_image").filter(|value| !value.is_null()) else {
        return Ok(());
    };
    let tag = text(&recipe["name"])?;
    let dockerfile = text(&recipe["dockerfile"])?;
    let docker = crate::repository::find_docker(std::env::var_os("PATH").as_deref().unwrap_or_default())
        .ok_or("Docker unavailable")?;
    let inspect = |docker: &Path| {
        Command::new(docker)
            .args(["image", "inspect", tag])
            .env_clear()
            .env("PATH", "/usr/local/bin:/usr/bin:/bin")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .is_ok_and(|status| status.success())
    };
    if inspect(&docker) {
        return Ok(());
    }
    let root = std::env::var_os("KATA_SCRATCH_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    if !root.is_absolute() || !root.is_dir() {
        return Err("Invalid scratch directory");
    }
    let lock = fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(root.join(".kata-check-image-build"))
        .map_err(|_| "Check image build unavailable")?;
    lock.lock().map_err(|_| "Check image build unavailable")?;
    if inspect(&docker) {
        return Ok(());
    }
    let scratch = Scratch::create(repo, base)?;
    if !scratch.0.join(dockerfile).is_file() {
        return Err("Check image recipe unavailable");
    }
    let status = Command::new(&docker)
        .current_dir(&scratch.0)
        .args(["build", "--tag", tag, "--file", dockerfile, "."])
        .env_clear()
        .env("PATH", "/usr/local/bin:/usr/bin:/bin")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|_| "Check image build unavailable")?;
    if !status.success() || !inspect(&docker) {
        return Err("Check image build failed");
    }
    Ok(())
}

pub(super) fn eligible(record: &Value) -> bool {
    let failure = &record["_last_failure"];
    record["inputs"]["_sdlc_feature"]["super_god_mode"] == true
        && record["_diagnostic_step"].is_null()
        && failure["node"] == "checks"
        && matches!(
            failure["diagnostic"]["category"].as_str(),
            Some("inconclusive" | "unclassified" | "no_output")
        )
        && failure["diagnostic"]["candidate"] == record["candidate"]
}

fn stable_diagnostic(diagnostic: &Value) -> Value {
    let mut diagnostic = diagnostic.clone();
    if let Some(object) = diagnostic.as_object_mut() {
        object.remove("candidate");
    }
    diagnostic
}

pub(super) fn same_blocker(previous: &Value, current: &Value) -> bool {
    // A different candidate or a different line number must not reset the stop budget.
    if previous["node"] != current["node"] || previous["error"] != current["error"] {
        return false;
    }
    if previous["node"] != "checks" {
        return stable_diagnostic(&previous["diagnostic"]) == stable_diagnostic(&current["diagnostic"]);
    }
    if previous["diagnostic"]["check"] != current["diagnostic"]["check"] {
        return false;
    }
    let current_reproduction = current["diagnostic"]["reproduction"].is_object();
    let previous_reproduction = reproduction_signature(&previous["diagnostic"]);
    let current_signature = reproduction_signature(&current["diagnostic"]);
    if current_reproduction {
        // An inconclusive or passing focused rerun does not establish a new actionable failure.
        if current_signature.is_none() {
            return true;
        }
        if let (Some(prior), Some(now)) = (previous_reproduction, current_signature.as_ref()) {
            return &prior == now;
        }
    }
    match (
        failure_signature(&previous["diagnostic"]),
        failure_signature(&current["diagnostic"]),
    ) {
        (Some(prior), Some(now)) => prior == now,
        _ => true,
    }
}

fn failure_signature(diagnostic: &Value) -> Option<Vec<String>> {
    if let Some(keys) = failure_keys(diagnostic["failures"].as_array()?) {
        return Some(keys);
    }
    // Moving an error within a file isn't progress; fixing one rule and hitting another is.
    let mut keys = diagnostic["signals"]
        .as_array()?
        .iter()
        .filter_map(|item| {
            Some(format!(
                "tool\x1f{}\x1f{}\x1f{}",
                item["tool"].as_str()?,
                item["code"].as_str()?,
                item["location"]["path"].as_str()?
            ))
        })
        .collect::<Vec<_>>();
    keys.sort();
    keys.dedup();
    (!keys.is_empty()).then_some(keys)
}

fn reproduction_signature(diagnostic: &Value) -> Option<Vec<String>> {
    failure_keys(diagnostic["reproduction"]["failures"].as_array()?)
}

fn failure_keys(failures: &[Value]) -> Option<Vec<String>> {
    let mut keys = failures
        .iter()
        .filter_map(|failure| {
            let test = failure["test"]
                .as_str()
                .or_else(|| failure["kind"].as_str().filter(|_| failure["error_class"].is_string()))?;
            let file = failure["file"].as_str().unwrap_or("");
            let class = failure["error_class"].as_str().unwrap_or("");
            let location = failure["location"]["path"].as_str().unwrap_or("");
            let assertion = match failure.get("assertion") {
                Some(value) if !value.is_null() => value.to_string(),
                _ => String::new(),
            };
            Some(format!("{file}\x1f{test}\x1f{class}\x1f{location}\x1f{assertion}"))
        })
        .collect::<Vec<_>>();
    keys.sort();
    keys.dedup();
    (!keys.is_empty()).then_some(keys)
}

const TARGETED_REPRODUCTION_BUDGET: u64 = 2;

pub(super) fn targeted(
    record: &mut Value,
    project: &Value,
    check: &Value,
    exported: &Path,
    detail: &Value,
    revision: &str,
) -> Result<Option<Value>> {
    let Some(recipe) = check.get("reproduce").filter(|value| value.is_object()) else {
        return Ok(None);
    };
    let used = record["_targeted_reproductions"].as_u64().unwrap_or(0);
    if used >= TARGETED_REPRODUCTION_BUDGET {
        return Ok(None);
    }
    let roots = array(&recipe["roots"])?.iter().map(text).collect::<Result<Vec<_>>>()?;
    let Some(failures) = detail["failures"].as_array() else {
        return Ok(None);
    };
    let Some(target) = failures
        .iter()
        .filter_map(|failure| failure["file"].as_str())
        .find(|path| valid_target(path, &roots, exported))
    else {
        return Ok(None);
    };
    record["_targeted_reproductions"] = json!(used + 1);
    let args = array(&recipe["argv"])?
        .iter()
        .map(text)
        .map(|arg| arg.map(|value| value.replace("{test}", &target)))
        .collect::<Result<Vec<_>>>()?;
    let argv = args.iter().map(String::as_str).collect::<Vec<_>>();
    let timeout = recipe["timeout"].as_u64().unwrap_or(120);
    let mut reproduction =
        crate::repository::diagnostics::reproduce(text(&project["check_image"])?, exported, &argv, timeout, &target);
    reproduction["check"] = check["name"].clone();
    reproduction["candidate"] = json!(revision);
    reproduction["target"] = json!(target);
    reproduction["budget_used"] = json!(used + 1);
    reproduction["budget"] = json!(TARGETED_REPRODUCTION_BUDGET);
    Ok(Some(reproduction))
}

fn valid_target(path: &str, roots: &[&str], exported: &Path) -> bool {
    if path.is_empty()
        || path.len() > 180
        || path.starts_with('/')
        || !path
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"./_-".contains(&byte))
        || path
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..")
    {
        return false;
    }
    let allowed = roots.iter().any(|root| {
        let root = root.trim_end_matches('/');
        path.strip_prefix(root).is_some_and(|rest| rest.starts_with('/'))
    });
    allowed
        && exported
            .join(path)
            .symlink_metadata()
            .is_ok_and(|metadata| metadata.file_type().is_file())
}

pub(super) fn configured(project: &Value, contract: &Value, stage: &str) -> Result<Vec<Value>> {
    let mut checks = array(&project["checks"])?.clone();
    if stage == "checks" {
        checks.extend(array(&contract["checks"]["candidate_only"])?.clone());
    }
    Ok(checks)
}

pub(super) fn export(dir: &Path) -> Result<PathBuf> {
    let exported = dir.join(".git/kata-check");
    fs::create_dir(&exported).map_err(|_| "Cannot export candidate")?;
    git(dir, &["checkout-index", "--all", "--prefix=.git/kata-check/"], None)?;
    Ok(exported)
}

pub(super) fn run(project: &Value, check: &Value, exported: &Path, files: &Value) -> Result<(bool, Value)> {
    let args = array(&check["argv"])?.iter().map(text).collect::<Result<Vec<_>>>()?;
    let result = crate::repository::diagnostics::check(
        text(&project["check_image"])?,
        exported,
        &args,
        check["timeout"].as_u64().unwrap_or(600),
        files,
    );
    Ok(match result {
        Ok(detail) => (true, detail),
        Err(detail) => (false, detail),
    })
}

pub(super) fn evidence(mut detail: Value, check: &Value, index: usize, stage: &str, revision: &str) -> Value {
    detail["name"] = check["name"].clone();
    detail["passed"] = json!(detail["status"] == "passed");
    detail["check"] = check["name"].clone();
    detail["index"] = json!(index);
    detail["stage"] = json!(stage);
    detail["candidate"] = json!(revision);
    if detail["reproduction"].is_object() {
        detail["reproduction"]["stage"] = json!(stage);
        detail["reproduction"]["index"] = json!(index);
    }
    detail
}

pub(super) fn failure_evidence(detail: Value, error: &str, node: &str, revision: &Value) -> Value {
    let mut detail = if detail.is_object() { detail } else { json!({}) };
    let category = if error.contains("interrupted") {
        "interrupted"
    } else if error.contains("infrastructure") {
        "infrastructure"
    } else if error.contains("timeout") || error.contains("timed out") {
        "timeout"
    } else if error == "Review requested changes" {
        "review"
    } else {
        "runner"
    };
    let defaults = [
        ("status", json!("failed")),
        ("category", json!(category)),
        ("detail", json!(error)),
        ("node", json!(node)),
        ("stage", json!(node)),
        ("candidate", revision.clone()),
        ("exit_code", Value::Null),
        ("timed_out", json!(false)),
        (
            "tests",
            json!({"total":null,"passed":null,"failed":null,"unhandled":null}),
        ),
        ("output", json!({})),
        ("signals", json!([])),
        ("failures", json!([])),
    ];
    for (key, value) in defaults {
        if detail.get(key).is_none() || (detail[key].is_null() && key != "candidate") {
            detail[key] = value;
        }
    }
    detail
}

pub(super) fn replay(record: &Value) -> Result<Value> {
    // Re-read policy after the model call and reconstruct the index in a fresh scratch checkout.
    // No field from the model selects a check, command, checkout, image or timeout.
    let (project, _) = context(record)?;
    let repo = Path::new(text(&project["checkout"])?);
    let base = text(&record["inputs"]["_sdlc_feature"]["base_sha"])?;
    let contract = contract(repo, base, &project)?;
    let prior = &record["_last_failure"]["diagnostic"];
    let index = prior["index"].as_u64().ok_or("Missing failed check")? as usize;
    let checks = configured(&project, &contract, "checks")?;
    let check = checks.get(index).ok_or("Missing failed check")?;
    if prior["stage"] != "checks" || prior["check"] != check["name"] || prior["candidate"] != record["candidate"] {
        return Err("Failed check changed");
    }
    let scratch = Scratch::create(repo, base)?;
    let (sha, files) = candidate(&scratch.0, base, text(&record["_patch"])?, &project, &contract)?;
    if sha != record["candidate"] || json!(files) != record["_files"] {
        return Err("Candidate changed");
    }
    let (_, detail) = run(&project, check, &export(&scratch.0)?, &record["_files"])?;
    Ok(evidence(detail, check, index, "checks", &sha))
}

#[cfg(test)]
#[path = "../../../tests/unit/checks.rs"]
mod tests;
