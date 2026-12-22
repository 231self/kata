use super::*;

pub(super) fn position(item: &Value, criteria: usize) -> Result<()> {
    let criterion = text(&item["criterion"])?;
    if !(1..=criteria).any(|i| criterion == format!("AC-{i:02}"))
        || !item["evidence"]["line"].as_u64().is_some_and(|n| n > 0)
        || !safe(text(&item["evidence"]["path"])?)
        || !matches!(item["constraint"]["direction"].as_str(), Some("require" | "forbid"))
    {
        return Err("Invalid review position");
    }
    for v in [
        &item["constraint"]["subject"],
        &item["constraint"]["when"],
        &item["requested_outcome"],
        &item["evidence"]["quote"],
    ] {
        if text(v)?.trim().is_empty() || text(v)?.len() > 500 {
            return Err("Invalid review position");
        }
    }
    Ok(())
}

fn opposite(a: &Value, b: &Value) -> bool {
    a["criterion"] == b["criterion"]
        && a["constraint"]["subject"] == b["constraint"]["subject"]
        && a["constraint"]["when"] == b["constraint"]["when"]
        && a["constraint"]["direction"] != b["constraint"]["direction"]
}

pub(super) fn conflict(record: &Value) -> Result<Option<Value>> {
    let left = &record["reviews"]["acceptance"]["position"];
    let right = &record["reviews"]["maintainability"]["position"];
    for item in [left, right].into_iter().filter(|p| !p.is_null()) {
        position(
            item,
            array(&record["inputs"]["_sdlc_feature"]["spec"]["acceptance"])?.len(),
        )?;
        if record["_decisions"]
            .as_array()
            .into_iter()
            .flatten()
            .any(|d| opposite(&d["chosen"], item))
        {
            return Err("Review disputes a recorded decision");
        }
    }
    if left.is_null() || right.is_null() || !opposite(left, right) {
        return Ok(None);
    }
    if graph::target(&record["graph"], "review_route", "needs_decision") != Some("needs_decision") {
        return Err("Workflow cannot resolve incompatible requirements");
    }
    Ok(Some(json!({"route":"needs_decision","commit_sha":record["candidate"],
        "question":format!("Which outcome should {} require for {} when {}?",text(&left["criterion"])?,text(&left["constraint"]["subject"])?,text(&left["constraint"]["when"])?),
        "positions":{"acceptance":left,"maintainability":right}})))
}

pub(super) fn resolve(record: &mut Value) -> Result<Value> {
    let approval = array(&record["approvals"])?.last().ok_or("Missing decision")?;
    if approval["node_id"] != "needs_decision"
        || approval["candidate"] != record["candidate"]
        || text(&approval["actor"])?.trim().is_empty()
    {
        return Err("Decision does not match the current candidate");
    }
    let role = match approval["status"].as_str() {
        Some("approved") => "acceptance",
        Some("rejected") => "maintainability",
        _ => return Err("Unresolved review"),
    };
    let route = conflict(record)?.ok_or("Missing conflict")?;
    let decision = json!({"candidate":record["candidate"],"approval_id":approval["id"],"position":role,"chosen":route["positions"][role]});
    record
        .as_object_mut()
        .unwrap()
        .entry("_decisions")
        .or_insert(json!([]))
        .as_array_mut()
        .unwrap()
        .push(decision.clone());
    record["checks"] = json!([]);
    record["reviews"] = json!({});
    Ok(decision)
}
