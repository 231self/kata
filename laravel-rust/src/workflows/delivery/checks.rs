use super::{Result, Scratch, array, candidate, context, contract, git, text};
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
};

pub(super) fn eligible(record: &Value) -> bool {
    let failure = &record["_last_failure"];
    record["inputs"]["_sdlc_feature"]["super_god_mode"] == true
        && record["_diagnostic_step"].is_null()
        && failure["node"] == "checks"
        && failure["diagnostic"]["category"] == "inconclusive"
        && failure["diagnostic"]["candidate"] == record["candidate"]
}

pub(super) fn same_blocker(previous: &Value, current: &Value) -> bool {
    // A different candidate or a different line number must not reset the stop budget.
    if previous["node"] == "checks" && current["node"] == "checks" {
        previous["error"] == current["error"] && previous["diagnostic"]["check"] == current["diagnostic"]["check"]
    } else {
        previous == current
    }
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

pub(super) fn run(project: &Value, check: &Value, exported: &Path, files: &Value) -> Result<Option<Value>> {
    let args = array(&check["argv"])?.iter().map(text).collect::<Result<Vec<_>>>()?;
    Ok(crate::repository::diagnostics::check(
        text(&project["check_image"])?,
        exported,
        &args,
        check["timeout"].as_u64().unwrap_or(600),
        files,
    )
    .err())
}

pub(super) fn evidence(mut detail: Value, check: &Value, index: usize, stage: &str, revision: &str) -> Value {
    detail["check"] = check["name"].clone();
    detail["index"] = json!(index);
    detail["stage"] = json!(stage);
    detail["candidate"] = json!(revision);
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
    let detail = run(&project, check, &export(&scratch.0)?, &record["_files"])?
        .unwrap_or_else(|| json!({"category":"passed","exit_code":0,"timed_out":false,"signals":[]}));
    Ok(evidence(detail, check, index, "checks", &sha))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retrying_an_interrupted_repair_cannot_refresh_the_replay_budget() {
        let mut record = json!({
            "inputs":{"_sdlc_feature":{"super_god_mode":true}}, "candidate":"a",
            "_last_failure":{"node":"checks","diagnostic":{"category":"inconclusive","candidate":"a"}}
        });
        assert!(eligible(&record));
        record["_diagnostic_step"] = json!("interrupted");
        record["_active_step"] = json!({"id":"retry"});
        assert!(!eligible(&record));
        record["_diagnostic_step"] = Value::Null;
        record["candidate"] = json!("b");
        assert!(!eligible(&record));
        record["candidate"] = json!("a");
        record["_last_failure"]["node"] = json!("baseline");
        assert!(!eligible(&record));
    }
}
