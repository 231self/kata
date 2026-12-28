use laravel::db;
use laravel::prelude::*;
use laravel::routing::Params;
use serde_json::{Value, json};
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use super::api::{fail, source, valid_project_entry};
use crate::workflows::delivery;
use crate::workflows::demo;

pub(crate) mod supervisor;

#[laravel::query]
pub struct LimitQuery {
    limit: Option<i64>,
}

#[laravel::query]
pub struct EventQuery {
    after: Option<u64>,
}

#[laravel::query]
pub struct OutcomeQuery {
    file: Option<usize>,
}

pub(crate) fn iso_now() -> String {
    iso_after(0)
}

pub(crate) fn approval_deadline(node: &Value) -> String {
    let seconds = match &node["params"]["timeout_seconds"] {
        Value::Null => 604800,
        value => value.as_u64().filter(|s| *s <= 31536000).unwrap_or(0),
    };
    iso_after(seconds as i64)
}

fn iso_after(offset: i64) -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0)
        + offset;
    let days = seconds.div_euclid(86_400);
    let rem = seconds.rem_euclid(86_400);
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = mp + if mp < 10 { 3 } else { -9 };
    let y = y + if m <= 2 { 1 } else { 0 };
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        y,
        m,
        d,
        rem / 3_600,
        (rem % 3_600) / 60,
        rem % 60
    )
}

async fn expire_pending(mut run: Value, persist: bool) -> Result<Value, Response> {
    if run["_legacy"] == true || !matches!(run["status"].as_str(), Some("waiting_approval" | "needs_decision")) {
        return Ok(run);
    }
    let now = iso_now();
    let Some(pending) = run["approvals"].as_array().and_then(|items| {
        items
            .iter()
            .position(|a| a["status"] == "pending" && a["expires_at"].as_str().is_some_and(|end| end <= now.as_str()))
    }) else {
        return Ok(run);
    };
    let before = persist.then(|| run.clone());
    let approval = &mut run["approvals"][pending];
    approval["status"] = json!("expired");
    approval["decided_at"] = json!(now);
    let mut event = json!({"kind":"approval.expired","step_id":approval["step_id"],"node_id":approval["node_id"],
        "data":{"approval_id":approval["id"]},"created_at":now});
    let events = run["events"]
        .as_array_mut()
        .ok_or_else(|| fail(503, "Invalid event history"))?;
    event["id"] = json!(events.len() + 1);
    events.push(event);
    run["status"] = json!("failed");
    run["error"] = json!("Approval expired");
    run["updated_at"] = json!(now);
    finish_event(&mut run);
    if let Some(before) = before {
        delivery::replace(&before, &run).await?;
    }
    Ok(run)
}

async fn documents() -> Result<Vec<Value>, Response> {
    let rows = db::query!("SELECT payload FROM kata_runs ORDER BY created_at DESC, id DESC")
        .select()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    let mut documents = Vec::new();
    for row in rows {
        let raw: String = row.try_get("payload").map_err(|_| fail(503, "database unavailable"))?;
        let document: Value = serde_json::from_str(&raw).map_err(|_| fail(503, "stored run is invalid"))?;
        if document.get("status").and_then(Value::as_str) == Some("deleted") {
            continue;
        }
        documents.push(expire_pending(document, false).await?);
    }
    Ok(documents)
}

fn handoff_lock() -> Result<std::fs::File, Response> {
    let root = std::env::var_os("KATA_SCRATCH_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let lock = std::fs::File::open(root).map_err(|_| fail(503, "Handoff directory unavailable"))?;
    lock.try_lock()
        .map_err(|_| fail(409, "Another handoff is in progress"))?;
    Ok(lock)
}

fn interrupted_handoff(record: &mut Value) {
    record["status"] = json!("failed");
    record["updated_at"] = json!(iso_now());
    record["error"] = json!("Handoff interrupted. Inspect the destination before starting a new run.");
    record["_uncertain_handoff"] = json!(true);
    finish_event(record);
}

pub(crate) async fn document(run_id: &str) -> Result<Option<Value>, Response> {
    let row = crate::models::KataRun::find(run_id.to_owned())
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    let Some(row) = row else {
        return Ok(None);
    };
    let raw = row.payload;
    let document: Value = serde_json::from_str(&raw).map_err(|_| fail(503, "stored run is invalid"))?;
    if document.get("status").and_then(Value::as_str) == Some("deleted") {
        return Ok(None);
    }
    if document["status"] == "delivering" && document["_legacy"] != true {
        if let Ok(_lock) = handoff_lock() {
            let mut failed = document.clone();
            interrupted_handoff(&mut failed);
            delivery::replace(&document, &failed).await?;
            return Ok(Some(failed));
        }
    }
    Ok(Some(expire_pending(document, true).await?))
}

pub(crate) fn new_id() -> String {
    use std::io::Read;
    let mut bytes = [0u8; 16];
    if let Ok(mut file) = std::fs::File::open("/dev/urandom") {
        let _ = file.read_exact(&mut bytes);
    }
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    for (index, byte) in bytes.iter_mut().enumerate().skip(8) {
        *byte ^= (nanos >> ((index - 8) * 8)) as u8;
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    format!(
        "{:02x}{:02x}{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}{:02x}{:02x}{:02x}{:02x}",
        bytes[0],
        bytes[1],
        bytes[2],
        bytes[3],
        bytes[4],
        bytes[5],
        bytes[6],
        bytes[7],
        bytes[8],
        bytes[9],
        bytes[10],
        bytes[11],
        bytes[12],
        bytes[13],
        bytes[14],
        bytes[15]
    )
}

pub async fn start_demo(request: Request) -> Response {
    let Ok(body) = request.parse::<Value>() else {
        return fail(422, "Invalid JSON");
    };
    if body["graph_id"] != "sdlc-demo" {
        return fail(422, "Select the demo graph");
    }
    let config = match source("KATA_DISCOVERY_CONFIG") {
        Ok(v) => v,
        Err(e) => return e,
    };
    if body["mode"] != "demo"
        || body.get("planner").is_some_and(|p| p != "deterministic")
        || !config["modes"].as_array().is_some_and(|a| a.contains(&json!("demo")))
        || !config["planners"]
            .as_array()
            .is_some_and(|a| a.contains(&json!("deterministic")))
    {
        return fail(409, "Deterministic demo unavailable");
    }
    let Some(graph) = config["flows"]
        .as_array()
        .into_iter()
        .flatten()
        .find(|g| g["id"] == "sdlc-demo")
    else {
        return fail(404, "Demo unavailable");
    };
    if graph["entry"] != "requirements"
        || graph["nodes"]["approve"]["kind"] != "approval"
        || !graph["max_steps"].as_u64().is_some_and(|n| (1..=1000).contains(&n))
    {
        return fail(422, "Invalid demo graph");
    }
    let id = new_id();
    let now = iso_now();
    let record = json!({"id":id,"mode":"demo","graph":graph,"graph_id":graph["id"],"graph_name":graph["name"],"graph_version":graph["version"],
        "run_title":format!("Batch capacity/demo/{id}"),"status":"queued","created_at":now,"updated_at":now,
        "_next":graph["entry"],"inputs":{},"step_count":0,"steps":[],"approvals":[],"feedback":[],"artifacts":[],
        "events":[{"id":1,"kind":"run.started","created_at":now,"data":{}}]});
    if let Err(response) = enqueue(&record).await {
        return response;
    }
    (StatusCode::ACCEPTED, Json(json!({"id":id}))).into_response()
}

pub async fn start_feature(request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    launch_feature(payload, None, false).await
}

fn legacy_policy_matches(project: &Value, input: &Value) -> bool {
    // Preserve the legacy serializer's field order and defaults.
    #[derive(serde::Serialize)]
    struct Check<'a> {
        name: &'a Value,
        argv: &'a Value,
        timeout: u64,
        candidate_only: bool,
    }
    #[derive(serde::Serialize)]
    struct Project<'a> {
        name: &'a Value,
        checkout: &'a Value,
        base_branch: &'a Value,
        allowed_paths: &'a Value,
        check_image: &'a Value,
        checks: Vec<Check<'a>>,
        github_repo: &'a Value,
    }
    if input["run_in"].as_str().is_some_and(|s| s != "managed")
        || !input["workspace_dir"].is_null()
        || !project["workspace_dir"].is_null()
        || project["run_workspaces"].as_object().is_some_and(|v| !v.is_empty())
    {
        return false;
    }
    let policy = Project {
        name: &project["name"],
        checkout: &project["checkout"],
        base_branch: &project["base_branch"],
        allowed_paths: &project["allowed_paths"],
        check_image: &project["check_image"],
        github_repo: &project["github_repo"],
        checks: project["checks"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|c| Check {
                name: &c["name"],
                argv: &c["argv"],
                timeout: c["timeout"].as_u64().unwrap_or(90),
                candidate_only: c["candidate_only"].as_bool().unwrap_or(false),
            })
            .collect(),
    };
    serde_json::to_vec(&policy).is_ok_and(|bytes| input["project_fingerprint"] == delivery::digest(bytes))
}

async fn launch_feature(payload: Value, retry: Option<(&Value, &str, &str)>, supervised: bool) -> Response {
    let Some(project_id) = payload.get("project").and_then(Value::as_str) else {
        return fail(422, "project is required");
    };
    let registry = match super::api::registry_for(project_id).await {
        Ok(value) => value,
        Err(response) => return response,
    };
    let Some(project) = registry.get(project_id) else {
        return fail(404, "Unknown or disabled feature project");
    };
    if !valid_project_entry(project) {
        return fail(503, "invalid project");
    }
    if retry.is_some_and(|(parent, _, _)| !legacy_policy_matches(project, &parent["inputs"]["_sdlc_feature"])) {
        return fail(409, "Legacy workspace policy changed. Start a new run.");
    }
    let checkout = PathBuf::from(project["checkout"].as_str().unwrap_or_default());
    if !checkout.is_absolute() || !checkout.is_dir() {
        return fail(503, "invalid checkout");
    }
    let branch = project["base_branch"].as_str().unwrap_or_default();
    let Ok(base_sha) = delivery::base_revision(&checkout, branch) else {
        return fail(503, "base unavailable");
    };
    if payload["expected_base_sha"].as_str() != Some(base_sha.as_str()) {
        return fail(
            409,
            "The base commit changed. Refresh the run options and confirm the new base before starting.",
        );
    }
    if delivery::git(
        &checkout,
        &["cat-file", "-e", &format!("{base_sha}:.kata/project.json")],
        None,
    )
    .is_err()
    {
        return fail(
            409,
            "Project contract: Project contract .kata/project.json is missing from the base commit. Complete project onboarding and commit it before starting a feature run.",
        );
    }
    let Ok(contract) = delivery::contract(&checkout, &base_sha, project) else {
        return fail(409, "Invalid project contract or protected check files");
    };
    let runner = payload.get("runner").and_then(Value::as_str).unwrap_or("pi");
    let discovery = match source("KATA_DISCOVERY_CONFIG") {
        Ok(value) => value,
        Err(response) => return response,
    };
    let Some(runner_entry) = discovery["runners"]
        .as_array()
        .and_then(|items| items.iter().find(|item| item["id"].as_str() == Some(runner)))
    else {
        return fail(404, "runner not found");
    };
    if runner_entry["available"] != true {
        return fail(409, "runner unavailable");
    }
    if let Err(error) = delivery::runner_timeout(&discovery["adapters"][runner]["implementation_timeout_seconds"]) {
        return fail(422, error);
    }
    if let Err(error) = delivery::runner_timeout(&payload["timeout_seconds"]) {
        return fail(422, error);
    }
    let flow_id = payload
        .get("flow_id")
        .and_then(Value::as_str)
        .unwrap_or("feature-bootstrap");
    if flow_id != "feature-bootstrap" && !flow_id.starts_with("feature-flow-") {
        return fail(422, "Select a feature delivery flow");
    }
    let stored = match stored_flows().await {
        Ok(flows) => flows,
        Err(e) => return e,
    };
    let Some(graph) = stored
        .iter()
        .chain(discovery["flows"].as_array().into_iter().flatten())
        .find(|g| g["id"] == flow_id)
    else {
        return fail(404, "Unknown feature flow");
    };
    if !graph["version"].is_u64() || payload["flow_version"] != graph["version"] {
        return fail(409, "Flow changed. Reload before starting.");
    }
    if !delivery::graph::valid(graph) {
        return fail(422, "Invalid delivery graph");
    }
    if payload.get("run_in").is_some_and(|v| v != "managed")
        || payload
            .get("execution")
            .is_some_and(|v| v != "files" && (v != "docker" || runner != "pi" || runner_entry["docker"] != true))
    {
        return fail(422, "Unsupported execution mode");
    }
    if let Some(models) = payload.get("node_models") {
        let Some(choices) = models.as_object() else {
            return fail(422, "Invalid node models");
        };
        for (node, choice) in choices {
            if graph["nodes"].get(node).is_none()
                || !discovery["models"][runner].as_array().is_some_and(|items| {
                    items.iter().any(|m| {
                        m["id"].is_string()
                            && m["id"] == choice["model"]
                            && (choice["effort"].is_null()
                                || m["efforts"].as_array().is_some_and(|a| a.contains(&choice["effort"])))
                    })
                })
            {
                return fail(422, "Invalid node model");
            }
        }
    }
    let scope = if supervised {
        if branch == "jj:@" || project["_workspace"] == true || project["checks"].as_array().is_none_or(Vec::is_empty) {
            return fail(
                422,
                "Select a registered project with baseline checks and a commit-capable base",
            );
        }
        let snapshot = match super::openspec::entire(&checkout, &payload["openspec"]) {
            Ok(data) => data,
            Err(response) => return response,
        };
        Some(snapshot)
    } else {
        None
    };
    let mut selection = payload["openspec"].clone();
    if supervised {
        selection["requirements"] = json!([selection["requirements"][0]]);
    }
    let spec = match (payload.get("spec"), payload.get("openspec")) {
        (Some(s), None) if s.is_object() && s.get("source").is_none() => s.clone(),
        (None, Some(_)) => match super::openspec::selected(
            &checkout,
            &selection,
            contract["slicing"]["requirements_per_run"].as_u64().unwrap_or_default() as usize,
        ) {
            Ok(s) => s,
            Err(e) => return e,
        },
        _ => return fail(422, "Supply exactly one feature spec or OpenSpec selection"),
    };
    let Some(title) = spec
        .get("title")
        .and_then(Value::as_str)
        .filter(|value| !value.trim().is_empty())
    else {
        return fail(422, "spec.title is required");
    };
    let Some(acceptance) = spec.get("acceptance").and_then(Value::as_array) else {
        return fail(422, "spec.acceptance is required");
    };
    if acceptance.is_empty()
        || acceptance
            .iter()
            .any(|v| !v.as_str().is_some_and(|s| !s.trim().is_empty()))
    {
        return fail(422, "spec.acceptance must not be empty");
    }
    let id = retry.map(|(_, id, _)| id.to_owned()).unwrap_or_else(new_id);
    let now = iso_now();
    let flow_version = payload.get("flow_version").and_then(Value::as_i64).unwrap_or(2);
    let run_in = payload.get("run_in").and_then(Value::as_str).unwrap_or("managed");
    let checkout_name = checkout
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or(project_id);
    let run_title = format!("{checkout_name}/{title}/feature/{id}");
    let mut document = json!({
        "id": id,
        "graph_id": flow_id,
        "graph_name": graph["name"],
        "graph":graph,
        "_policy":delivery::policy(project, &discovery),
        "_workspace":if project["_workspace"]==true {json!({"checkout":checkout,"name":project["name"]})}else{Value::Null},
        "graph_version": flow_version,
        "mode": "feature",
        "status": "queued",
        "step_count": 0,
        "created_at": now,
        "updated_at": now,
        "run_title": run_title,
        "error": null,
        "inputs": {"_sdlc_feature": {
            "project": project_id,
            "runner": runner,
            "runner_timeout_seconds": payload["timeout_seconds"],
            "base_sha": base_sha,
            "run_in": run_in,
            "spec": spec,
            "execution": payload.get("execution"),
            "god_mode": payload["super_god_mode"] == true || payload.get("god_mode").and_then(Value::as_bool).unwrap_or(graph["god_mode"] == true),
            "super_god_mode": payload.get("super_god_mode").and_then(Value::as_bool).unwrap_or(false),
            "god_attempts": 0,
            "node_models": payload.get("node_models").cloned().unwrap_or_else(|| json!({})),
            "openspec_source": payload.get("openspec"),
        }},
        "steps": [],
        "events": [{"id": 1, "kind": "run.started", "node_id": null, "step_id": null, "data": {}, "created_at": now}],
        "artifacts": [],
        "approvals": [],
        "human_inputs": [],
        "input_request": null,
        "feedback": [],
        "lineage": null,
        "handoff": null
    });
    if let Some((parent, _, fingerprint)) = retry {
        let Some(mut chain) = parent["chain"].as_array().cloned() else {
            return fail(409, "Invalid legacy chain");
        };
        chain.push(json!(id));
        document["chain"] = json!(chain);
        document["_request"] = json!(fingerprint);
        document["lineage"] = json!({"kind":"retry","source_run":parent["id"]});
        document["events"][0]["data"] = json!({"continuation":"retry","source_run":parent["id"]});
    }
    if let Some(snapshot) = scope {
        return supervisor::launch(document, snapshot).await;
    }
    if let Err(response) = enqueue(&document).await {
        return response;
    }
    (StatusCode::ACCEPTED, Json(json!({"id": id}))).into_response()
}

async fn enqueue(document: &Value) -> Result<(), Response> {
    let id = document["id"].as_str().ok_or_else(|| fail(422, "run id is required"))?;
    let payload = serde_json::to_string(document).map_err(|_| fail(500, "could not encode run"))?;
    let now = iso_now();
    let created = document
        .get("created_at")
        .and_then(Value::as_str)
        .unwrap_or(&now)
        .to_string();
    let updated = document
        .get("updated_at")
        .and_then(Value::as_str)
        .unwrap_or(&now)
        .to_string();
    db::transaction(async |tx| {
        db::query!(
            tx,
            "INSERT INTO kata_runs (id, created_at, updated_at, payload) VALUES ({id}, {created}, {updated}, {payload})"
        )
        .insert()
        .await?;
        if document["mode"] == "demo" {
            demo::Demo {
                id: id.to_owned(),
                start: 0,
            }
            .start()
            .await?;
        } else if document["mode"] == "supervisor" {
            delivery::Supervise { id: id.to_owned() }.start().await?;
        } else {
            delivery::Deliver { id: id.to_owned() }.start().await?;
        }
        Ok(())
    })
    .await
    .map_err(|_| fail(503, "database unavailable"))?;
    Ok(())
}

pub(crate) fn summary(document: &Value) -> Value {
    json!({
        "id": document["id"],
        "graph_id": document["graph_id"],
        "graph_name": document["graph_name"],
        "graph_version": document["graph_version"],
        "mode": document["mode"],
        "status": document["status"],
        "step_count": document.get("step_count").and_then(Value::as_i64).unwrap_or(0),
        "created_at": document["created_at"],
        "updated_at": document["updated_at"],
    })
}

pub(crate) fn history_entry(document: &Value) -> Value {
    let inputs = &document["inputs"];
    let feature = &inputs["_sdlc_feature"];
    let spec = &feature["spec"];
    let acceptance_count = spec["acceptance"].as_array().map(Vec::len).unwrap_or(0);
    json!({
        "id": document["id"],
        "graph_id": document["graph_id"],
        "graph_name": document["graph_name"],
        "graph_version": document["graph_version"],
        "mode": document["mode"],
        "status": document["status"],
        "step_count": document.get("step_count").and_then(Value::as_i64).unwrap_or(0),
        "created_at": document["created_at"],
        "updated_at": document["updated_at"],
        "error": document.get("error").cloned().unwrap_or(Value::Null),
        "project": feature.get("project").and_then(Value::as_str).map(|id| json!({"id": id, "name": id})),
        "title": spec.get("title").and_then(Value::as_str),
        "run_title": document.get("run_title").cloned().unwrap_or(Value::Null),
        "runner": feature.get("runner").cloned().unwrap_or(Value::Null),
        "planner_model": inputs["_sdlc_planner"]["model"].clone(),
        "node_models": feature.get("node_models").cloned().unwrap_or_else(|| json!({})),
        "base_sha": feature.get("base_sha").cloned().unwrap_or(Value::Null),
        "acceptance_count": acceptance_count,
        "openspec_change": feature["openspec_source"]["change"].clone(),
        "lineage": document.get("lineage").cloned().unwrap_or(Value::Null),
        "handoff": document.get("handoff").cloned().unwrap_or(Value::Null),
        "approvals": document["approvals"],
        "artifact_count": document["artifacts"].as_array().map(Vec::len).unwrap_or(0),
        "god_mode": feature.get("god_mode").and_then(Value::as_bool).unwrap_or(false),
        "god_attempts": feature.get("god_attempts").and_then(Value::as_i64).unwrap_or(0),
    })
}

pub(crate) fn detail(document: &Value) -> Value {
    let mut detail = document.clone();
    if let Some(object) = detail.as_object_mut() {
        object.retain(|k, _| !k.starts_with('_') && k != "patch");
        object.insert(
            "error".to_string(),
            document.get("error").cloned().unwrap_or(Value::Null),
        );
        object.entry("steps".to_string()).or_insert_with(|| json!([]));
        object.entry("approvals".to_string()).or_insert_with(|| json!([]));
        object.entry("artifacts".to_string()).or_insert_with(|| json!([]));
        object.entry("events".to_string()).or_insert_with(|| json!([]));
    }
    detail
}

// One durable entry per step. Trace events and SSE repeat the same counters.
pub async fn token_usage() -> Response {
    // Skip large artifacts and avoid applying approval expiry during a metrics read.
    #[derive(serde::Deserialize)]
    struct UsageRun {
        status: String,
        steps: Option<Vec<UsageStep>>,
    }
    #[derive(serde::Deserialize)]
    struct UsageStep {
        usage: Option<Value>,
    }
    let Ok(rows) = db::query!("SELECT payload FROM kata_runs").select().await else {
        return fail(503, "database unavailable");
    };
    let mut totals = json!({"input_tokens":0,"output_tokens":0,"cache_read_input_tokens":0,
        "cache_creation_input_tokens":0,"total_tokens":0,"calls":0});
    for row in rows {
        let Ok(raw) = row.try_get::<String>("payload") else {
            return fail(503, "database unavailable");
        };
        let Ok(run) = serde_json::from_str::<UsageRun>(&raw) else {
            return fail(503, "stored run is invalid");
        };
        if run.status == "deleted" {
            continue;
        }
        for step in run.steps.into_iter().flatten() {
            let Some(Value::Object(counts)) = step.usage else {
                continue;
            };
            for (key, total) in totals.as_object_mut().unwrap() {
                let count = counts.get(key).and_then(Value::as_u64).unwrap_or(0);
                *total = json!(total.as_u64().unwrap().saturating_add(count));
            }
        }
    }
    Json(totals).into_response()
}

pub async fn list(Query(query): Query<LimitQuery>) -> Response {
    let limit = query.limit.unwrap_or(50);
    if !(1..=100).contains(&limit) {
        return fail(422, "limit must be between 1 and 100");
    }
    let documents = match documents().await {
        Ok(value) => value,
        Err(response) => return response,
    };
    let rows: Vec<Value> = documents
        .iter()
        .take(limit as usize)
        .map(|document| {
            let mut row = summary(document);
            if let (Some(target), Some(title)) =
                (row.as_object_mut(), document.get("run_title").and_then(Value::as_str))
            {
                target.insert("run_title".to_string(), json!(title));
            }
            row
        })
        .collect();
    Json(rows).into_response()
}

pub async fn history(Query(query): Query<LimitQuery>) -> Response {
    let limit = query.limit.unwrap_or(200);
    if !(1..=200).contains(&limit) {
        return fail(422, "limit must be between 1 and 200");
    }
    let documents = match documents().await {
        Ok(value) => value,
        Err(response) => return response,
    };
    Json(
        documents
            .iter()
            .take(limit as usize)
            .map(history_entry)
            .collect::<Vec<_>>(),
    )
    .into_response()
}

pub async fn show(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(detail(&document)).into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn chain(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Err(response) => response,
        Ok(None) => fail(404, "Unknown run"),
        Ok(Some(record)) => {
            let root = record["chain"][0].as_str().unwrap_or(&run_id);
            let mut all = match documents().await {
                Ok(v) => v,
                Err(e) => return e,
            };
            all.sort_by_key(|r| r["chain"].as_array().map(Vec::len).unwrap_or(1));
            let mut runs = Vec::new();
            for item in all.iter().filter(|r| r["id"] == root || r["chain"][0] == root) {
                let mut entry = history_entry(item);
                entry["repairs"] = item.get("repairs").cloned().unwrap_or(json!([]));
                entry["blockers"] = item["blockers"].clone();
                entry["super_god_mode"] = item["inputs"]["_sdlc_feature"]["super_god_mode"].clone();
                entry["god_event"] = item["god_event"].clone();
                entry["supervisor"] = item["events"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .rev()
                    .find(|e| e["kind"] == "super_god_mode.decision")
                    .map(|e| e["data"].clone())
                    .unwrap_or(Value::Null);
                runs.push(entry);
            }
            Json(json!({"root": root, "runs": runs})).into_response()
        }
    }
}

pub async fn events(Params(run_id): Params<String>, Query(query): Query<EventQuery>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(
            document["events"]
                .as_array()
                .into_iter()
                .flatten()
                .filter(|e| e["id"].as_u64().unwrap_or_default() > query.after.unwrap_or_default())
                .cloned()
                .collect::<Vec<_>>(),
        )
        .into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn artifacts(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(document["artifacts"].clone()).into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn approvals(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(document["approvals"].clone()).into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn feedback(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(document.get("feedback").cloned().unwrap_or_else(|| json!([]))).into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn outcome(Params(run_id): Params<String>, Query(query): Query<OutcomeQuery>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => match document.get("outcome").and_then(Value::as_object) {
            Some(_) if query.file.is_some() => match document["_diffs"].get(query.file.unwrap()) {
                Some(diff) => Json(diff.clone()).into_response(),
                None => fail(404, "File diff unavailable"),
            },
            Some(_) => Json(document["outcome"].clone()).into_response(),
            None => fail(404, "No completed feature outcome is available"),
        },
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn open_outcome_file(Params(run_id): Params<String>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(index) = payload.get("file").and_then(Value::as_u64) else {
        return fail(422, "file must be a valid outcome index");
    };
    let document = match document(&run_id).await {
        Ok(Some(document)) => document,
        Ok(None) => return fail(404, "Unknown run"),
        Err(response) => return response,
    };
    if document.get("outcome").and_then(Value::as_object).is_none() {
        return fail(404, "No completed feature outcome is available");
    }
    let Some(entry) = document["outcome"]["files"]
        .as_array()
        .and_then(|files| files.get(index as usize))
    else {
        return fail(404, "File diff unavailable");
    };
    let Some(path) = entry["path"].as_str().filter(|path| {
        !path.is_empty()
            && !path.starts_with('/')
            && !path.contains(['\\', ':', '\n', '\r', '\t'])
            && path.split('/').all(|part| {
                !matches!(part, "" | "." | "..")
                    && !part.eq_ignore_ascii_case(".git")
                    && !part.eq_ignore_ascii_case(".jj")
            })
    }) else {
        return fail(422, "Unsafe file path");
    };
    let checkout = if document["_workspace"]["checkout"].is_string() {
        PathBuf::from(document["_workspace"]["checkout"].as_str().unwrap())
    } else {
        let registry = match super::api::source("SDLC_FEATURE_PROJECTS") {
            Ok(value) => value,
            Err(response) => return response,
        };
        let project = document["inputs"]["_sdlc_feature"]["project"]
            .as_str()
            .unwrap_or_default();
        let Some(checkout) = registry[project]["checkout"].as_str() else {
            return fail(404, "Workspace checkout unavailable");
        };
        PathBuf::from(checkout)
    };
    let Ok(root) = checkout.canonicalize() else {
        return fail(404, "Workspace checkout unavailable");
    };
    let Ok(target) = (root.join(path)).canonicalize() else {
        return fail(
            409,
            "File is not present in the workspace. Apply the verified patch first.",
        );
    };
    if !target.starts_with(&root) || !target.is_file() {
        return fail(
            409,
            "File is not present in the workspace. Apply the verified patch first.",
        );
    }
    let mut command = if let Ok(editor) = std::env::var("KATA_OPEN_EDITOR") {
        let editor = PathBuf::from(editor);
        if editor.components().count() == 1 {
            Command::new(editor)
        } else {
            Command::new(&editor)
        }
    } else if cfg!(target_os = "macos") {
        let mut command = Command::new("open");
        command.arg("-t");
        command
    } else if cfg!(target_os = "linux") {
        Command::new("xdg-open")
    } else {
        return fail(422, "Opening files is not supported on this platform");
    };
    match command.arg(&target).status() {
        Ok(status) if status.success() => Json(json!({"opened":path})).into_response(),
        _ => fail(503, "Could not open the file in the default editor"),
    }
}

pub async fn open_outcome_diff(Params(run_id): Params<String>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(index) = payload.get("file").and_then(Value::as_u64) else {
        return fail(422, "file must be a valid outcome index");
    };
    let document = match document(&run_id).await {
        Ok(Some(document)) => document,
        Ok(None) => return fail(404, "Unknown run"),
        Err(response) => return response,
    };
    if document.get("outcome").and_then(Value::as_object).is_none() {
        return fail(404, "No completed feature outcome is available");
    }
    let Some(text) = document["_diffs"]
        .as_array()
        .and_then(|diffs| diffs.get(index as usize))
        .and_then(|diff| diff["text"].as_str())
    else {
        return fail(404, "File diff unavailable");
    };
    let source = document["outcome"]["files"]
        .as_array()
        .and_then(|files| files.get(index as usize))
        .and_then(|file| file["path"].as_str())
        .unwrap_or("changed file");
    let digest = crate::workflows::delivery::digest(&run_id);
    let directory = std::env::temp_dir().join("kata-diffs");
    if std::fs::create_dir_all(&directory).is_err() {
        return fail(503, "Could not prepare the diff viewer");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&directory, std::fs::Permissions::from_mode(0o700));
    }
    let path = directory.join(format!("{}-{index}.diff", &digest[..24]));
    if std::fs::write(&path, text).is_err() {
        return fail(503, "Could not prepare the diff viewer");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600));
    }
    let mut command = if let Ok(viewer) = std::env::var("KATA_OPEN_DIFF") {
        let viewer = PathBuf::from(viewer);
        if viewer.components().count() == 1 {
            Command::new(viewer)
        } else {
            Command::new(&viewer)
        }
    } else if cfg!(target_os = "macos") {
        Command::new("open")
    } else if cfg!(target_os = "linux") {
        Command::new("xdg-open")
    } else {
        return fail(422, "Opening diffs is not supported on this platform");
    };
    match command.arg(&path).status() {
        Ok(status) if status.success() => Json(json!({"opened":source})).into_response(),
        _ => fail(503, "Could not open the diff in the default diff viewer"),
    }
}

pub async fn decide_approval(Params((run_id, approval_id)): Params<(String, String)>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    decide(run_id, approval_id, payload, None).await
}

async fn decide(run_id: String, approval_id: String, payload: Value, owner: Option<&Value>) -> Response {
    let Some(approved) = payload.get("approved").and_then(Value::as_bool) else {
        return fail(422, "approved must be a boolean");
    };
    let Some(actor) = payload
        .get("actor")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
    else {
        return fail(422, "actor is required");
    };
    let reason = payload.get("reason").and_then(Value::as_str).unwrap_or_default();
    let handoff = payload.get("handoff").and_then(Value::as_str);
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    let now = iso_now();
    let original = record.clone();
    let mut expected = original.clone();
    if owner.is_none() && (actor.starts_with("kata-supervisor:") || original["supervisor_id"].is_string()) {
        return fail(409, "Supervisor decisions belong to the active Supervisor only");
    }
    let is_demo = original["mode"] == "demo";
    let decision = !is_demo && original["status"] == "needs_decision";
    if original["_legacy"] == true {
        return fail(409, "Imported approvals are historical");
    }
    if !is_demo && !decision && approved && !matches!(handoff, Some("patch" | "apply" | "commit" | "pr")) {
        return fail(409, "Select a supported handoff");
    }
    let (node_id, step_id) = {
        let Some(approvals) = record.get_mut("approvals").and_then(Value::as_array_mut) else {
            return fail(409, "No approval exists for this run");
        };
        let Some(approval) = approvals
            .iter_mut()
            .find(|item| item["id"].as_str() == Some(approval_id.as_str()))
        else {
            return fail(404, "Unknown approval");
        };
        if (!decision && original["status"] != "waiting_approval")
            || approval["node_id"]
                != if is_demo {
                    "approve"
                } else if decision {
                    "needs_decision"
                } else {
                    "outcome_review"
                }
            || !approval["expires_at"].as_str().is_some_and(|end| end > now.as_str())
            || approval["candidate"] != original["candidate"]
            || approval["status"].as_str() != Some("pending")
        {
            return fail(409, "This approval was already decided");
        }
        approval["status"] = json!(if approved { "approved" } else { "rejected" });
        approval["actor"] = json!(actor);
        approval["reason"] = json!(reason);
        approval["handoff"] = handoff.map(|value| json!(value)).unwrap_or(Value::Null);
        approval["decided_at"] = json!(now);
        (approval["node_id"].clone(), approval["step_id"].clone())
    };
    record["updated_at"] = json!(now);
    if is_demo || decision {
        if handoff.is_some() {
            return fail(422, "This decision cannot authorize a handoff");
        }
        if decision {
            record["status"] = json!("queued");
            let events = record["events"].as_array_mut().unwrap();
            events.push(
                json!({"id":events.len()+1,"kind":if approved{"approval.approved"}else{"approval.rejected"},
                "node_id":node_id,"step_id":step_id,"data":{"actor":actor,"approval_id":approval_id},"created_at":now}),
            );
        } else if let Err(e) = demo::resume(&mut record, approved) {
            return fail(409, e);
        }
        let old = original.to_string();
        let payload = record.to_string();
        let start = record["step_count"].as_u64().unwrap_or_default() as usize;
        let result = db::transaction(async |tx| {
            let count = db::query!(
                tx,
                "UPDATE kata_runs SET updated_at={now},payload={payload} WHERE id={run_id} AND payload={old}"
            )
            .update()
            .await?;
            if count != 1 {
                return Err(std::io::Error::other("Decision conflict").into());
            }
            if decision {
                delivery::ResumeReview {
                    id: run_id.clone(),
                    start,
                }
                .start()
                .await?;
            } else {
                demo::Demo {
                    id: run_id.clone(),
                    start,
                }
                .start()
                .await?;
            }
            Ok(())
        })
        .await;
        if result.is_err() {
            return fail(409, "Decision conflict");
        }
        return (StatusCode::ACCEPTED, Json(json!({"status":"recorded"}))).into_response();
    }
    let Some(ending) = delivery::graph::endings(&original["graph"], approved) else {
        return fail(409, "Invalid outcome route");
    };
    if original["step_count"].as_u64().unwrap_or(0) + ending.len() as u64
        > original["graph"]["max_steps"].as_u64().unwrap_or(0)
    {
        return fail(409, "Step budget exhausted before handoff");
    }
    let _handoff_guard;
    if approved {
        let lock = match handoff_lock() {
            Ok(lock) => lock,
            Err(e) => return e,
        };
        if let Some(parent) = owner
            && (handoff != Some("commit") || !supervisor::authorized(parent, &original).await)
        {
            return fail(409, "Supervisor no longer owns this candidate");
        }
        let Ok(worker_lock) = lock.try_clone() else {
            return fail(503, "Cannot secure handoff");
        };
        _handoff_guard = lock;
        expected = record.clone();
        expected["status"] = json!("delivering");
        if let Err(e) = delivery::replace(&original, &expected).await {
            return e;
        }
        let kind = handoff.unwrap().to_owned();
        let Ok((delivered, result)) = tokio::task::spawn_blocking(move || {
            let _guard = worker_lock;
            let result = delivery::handoff(&mut record, &kind);
            (record, result)
        })
        .await
        else {
            return fail(503, "Handoff interrupted. Check the destination before recovery.");
        };
        record = delivered;
        if let Err(error) = result {
            let rollback = if record["_effect_started"] == true {
                interrupted_handoff(&mut record);
                &record
            } else {
                &original
            };
            if let Err(e) = delivery::replace(&expected, rollback).await {
                return e;
            }
            return fail(409, error);
        }
        record["status"] = json!("succeeded");
    } else {
        record["status"] = json!("failed");
        record["error"] = json!("Outcome declined by operator");
    }
    if let Some(events) = record.get_mut("events").and_then(Value::as_array_mut) {
        let id = events.iter().filter_map(|e| e["id"].as_i64()).max().unwrap_or(0) + 1;
        events.push(json!({
            "id": id,
            "kind": if approved { "approval.approved" } else { "approval.rejected" },
            "node_id": node_id,
            "step_id": step_id,
            "data": {"approval_id": approval_id,"actor":actor,"handoff":handoff},
            "created_at": now
        }));
    }
    record_ending(&mut record, &ending);
    finish_event(&mut record);
    if let Err(response) = delivery::replace(&expected, &record).await {
        return response;
    }
    (StatusCode::ACCEPTED, Json(json!({"status": "recorded"}))).into_response()
}

pub async fn provide_input(Params(run_id): Params<String>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(actor) = payload
        .get("actor")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty() && value.len() <= 100)
    else {
        return fail(422, "actor is required");
    };
    let Some(answer) = payload
        .get("answer")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty() && value.len() <= 4000)
    else {
        return fail(422, "answer is required");
    };
    let Some(request_id) = payload
        .get("request_id")
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty())
    else {
        return fail(422, "request_id is required");
    };
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    if record["supervisor_id"].is_string() {
        return fail(409, "A new spec handoff is required for changed scope");
    }
    let pending = record.get("input_request").filter(|v| v.is_object()).cloned();
    if record["_legacy"] == true
        || record["status"] != "needs_human_input"
        || pending.is_none()
        || pending
            .as_ref()
            .is_some_and(|p| p["id"] != request_id || p["candidate"] != record["candidate"])
    {
        return fail(409, "This input request is no longer pending");
    }
    let pending = pending.unwrap();
    let before = record.clone();
    let now = iso_now();
    let item = json!({"id":new_id(),"request_id":request_id,"question":pending["question"],"diagnosis":pending["diagnosis"],
        "candidate":pending["candidate"],"node":pending["node"],"step_id":pending["step_id"],
        "actor":actor,"answer":answer,"created_at":now});
    record
        .as_object_mut()
        .unwrap()
        .entry("human_inputs".to_string())
        .or_insert_with(|| json!([]))
        .as_array_mut()
        .unwrap()
        .push(item.clone());
    record["input_request"] = Value::Null;
    record["status"] = json!("queued");
    record["error"] = Value::Null;
    record["updated_at"] = json!(now);
    let events = record["events"].as_array_mut().unwrap();
    events.push(
        json!({"id":events.len()+1,"kind":"super_god_mode.input_provided","node_id":item["node"],
        "step_id":item["step_id"],"data":{"request_id":request_id,"actor":actor},"created_at":now}),
    );
    let start = item["index"].as_u64().unwrap_or_else(|| {
        pending["index"]
            .as_u64()
            .unwrap_or(record["steps"].as_array().map_or(0, Vec::len) as u64)
    }) as usize;
    let node = item["node"].as_str().unwrap_or("repair").to_owned();
    let old = before.to_string();
    let payload = record.to_string();
    let result = db::transaction(async |tx| {
        let count = db::query!(
            tx,
            "UPDATE kata_runs SET updated_at={now},payload={payload} WHERE id={run_id} AND payload={old}"
        )
        .update()
        .await?;
        if count != 1 {
            return Err(std::io::Error::other("Input conflict").into());
        }
        delivery::ResumeRunner {
            id: run_id.clone(),
            start,
            node,
        }
        .start()
        .await?;
        Ok(())
    })
    .await;
    if result.is_err() {
        return fail(409, "Input conflict");
    }
    (StatusCode::ACCEPTED, Json(json!({"status":"recorded"}))).into_response()
}

fn record_ending(record: &mut Value, ending: &[&str]) {
    let mut source = "outcome_review";
    for &node in ending {
        let step = new_id();
        let output = match node {
            "accept" => json!({"candidate":record["candidate"],"handoff":record["handoff"]}),
            "spec_progress" => record["outcome"]["spec_progress"].clone(),
            _ => json!({"status":record["status"]}),
        };
        let now = iso_now();
        let events = record["events"].as_array_mut().unwrap();
        events.push(json!({"id":events.len()+1,"kind":"edge.selected","node_id":source,"step_id":step,"data":{"source":source,"target":node},"created_at":now}));
        for kind in ["node.started", "node.completed"] {
            events.push(json!({"id":events.len()+1,"kind":kind,"node_id":node,"step_id":step,"data":if kind=="node.completed"{output.clone()}else{json!({})},"created_at":now}));
        }
        let steps = record["steps"].as_array_mut().unwrap();
        steps.push(json!({"id":step,"node_id":node,"status":"succeeded","output":output,"visit":0}));
        record["step_count"] = json!(steps.len());
        source = node;
    }
}

fn finish_event(record: &mut Value) {
    let status = record["status"].clone();
    if let Some(events) = record["events"].as_array_mut() {
        events.push(json!({"id":events.len()+1,"node_id":null,"step_id":null,"kind":"run.finished","data":{"status":status},"created_at":iso_now()}));
    }
}

pub async fn stop(Params(run_id): Params<String>) -> Response {
    stop_run(run_id).await
}

async fn stop_run(run_id: String) -> Response {
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    let _lock = if record["mode"] == "supervisor" {
        match handoff_lock() {
            Ok(lock) => Some(lock),
            Err(e) => return e,
        }
    } else {
        None
    };
    let before = record.clone();
    let status = record["status"].as_str().unwrap_or_default();
    if !matches!(
        status,
        "queued" | "running" | "waiting_approval" | "needs_decision" | "needs_human_input"
    ) {
        return fail(409, "Only an active run can be stopped");
    }
    let now = iso_now();
    if status == "running" && before["_active_step"].is_object() {
        record["status"] = json!("stopping");
        record["updated_at"] = json!(now);
        let events = record["events"].as_array_mut().unwrap();
        events.push(json!({"id":events.len()+1,"kind":"run.stop_requested","node_id":before["_active_step"]["node"],"step_id":before["_active_step"]["id"],"data":{},"created_at":now}));
        if let Err(e) = delivery::replace(&before, &record).await {
            return e;
        }
        return (StatusCode::ACCEPTED, Json(json!({"status":"stopping"}))).into_response();
    }
    if record["mode"] == "supervisor" {
        if let Some(items) = record["plan"].as_array_mut() {
            for item in items.iter_mut().filter(|row| row["status"] != "succeeded") {
                item["status"] = json!("stopped");
            }
        }
        record["active_child"] = Value::Null;
    }
    record["status"] = json!("stopped");
    record["updated_at"] = json!(now);
    record["input_request"] = Value::Null;
    if let Some(approvals) = record.get_mut("approvals").and_then(Value::as_array_mut) {
        for approval in approvals {
            if approval["status"].as_str() == Some("pending") {
                approval["status"] = json!("cancelled");
                approval["reason"] = json!("Run stopped by the operator.");
                approval["decided_at"] = json!(now);
            }
        }
    }
    finish_event(&mut record);
    if let Err(response) = delivery::replace(&before, &record).await {
        return response;
    }
    if record["mode"] == "supervisor"
        && let Some(id) = before["active_child"].as_str()
    {
        let _ = Box::pin(stop_run(id.to_owned())).await;
    }
    (StatusCode::ACCEPTED, Json(json!({"status": "stopped"}))).into_response()
}

pub async fn delete(Params(run_id): Params<String>) -> Response {
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    let status = record["status"].as_str().unwrap_or_default();
    if !matches!(status, "succeeded" | "failed" | "stopped" | "rejected" | "completed") {
        return fail(409, "Only a finished run can be deleted from history");
    }
    if supervisor::in_use(&record).await {
        return fail(409, "This run is evidence for an active Supervisor");
    }
    let before = record.clone();
    record["status"] = json!("deleted");
    record["updated_at"] = json!(iso_now());
    if let Err(response) = delivery::replace(&before, &record).await {
        return response;
    }
    Json(json!({"deleted": [run_id]})).into_response()
}

pub async fn add_feedback(Params(run_id): Params<String>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(metric) = payload
        .get("metric")
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty())
    else {
        return fail(422, "metric is required");
    };
    let Some(value) = payload.get("value").and_then(Value::as_f64) else {
        return fail(422, "value is required");
    };
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    let now = iso_now();
    if matches!(
        record["status"].as_str(),
        Some("queued" | "running" | "stopping" | "delivering")
    ) {
        return fail(409, "Run is active");
    }
    let before = record.clone();
    let feedback = record
        .as_object_mut()
        .unwrap()
        .entry("feedback".to_string())
        .or_insert_with(|| json!([]));
    let item = json!({"id": new_id(), "metric": metric, "value": value, "detail": payload.get("detail").and_then(Value::as_str).unwrap_or_default()});
    feedback.as_array_mut().unwrap().push(item.clone());
    record["updated_at"] = json!(now);
    if let Err(response) = delivery::replace(&before, &record).await {
        return response;
    }
    (StatusCode::CREATED, Json(item)).into_response()
}

async fn preflight(parent: Value) -> Response {
    match tokio::task::spawn_blocking(move || delivery::bugfix::preflight(&parent)).await {
        Ok(Ok(v)) => Json(v).into_response(),
        Ok(Err(e)) => fail(409, e),
        Err(_) => fail(503, "Preflight unavailable"),
    }
}

pub async fn bugfix_preflight(Params(id): Params<String>) -> Response {
    match document(&id).await {
        Ok(Some(run)) => preflight(run).await,
        Ok(None) => fail(404, "Unknown run"),
        Err(e) => e,
    }
}

pub async fn bugfix(Params(id): Params<String>, request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "Invalid JSON");
    };
    continuation(&id, &payload, "bugfix").await
}

async fn continuation(run_id: &str, payload: &Value, kind: &str) -> Response {
    let Some(source) = (match document(run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    if source["supervisor_id"].is_string() {
        return fail(
            409,
            "Start a new spec handoff, not an independent continuation of a supervised requirement",
        );
    }
    if source["_uncertain_handoff"] == true {
        return fail(409, "Inspect the destination and start a new run");
    }
    let status = source["status"].as_str().unwrap_or_default();
    if source["mode"] != "feature"
        || source["inputs"]["_sdlc_feature"]["bugfix"].is_object()
        || !matches!(status, "failed" | "stopped")
    {
        return fail(409, "Only a failed or stopped feature run can be continued");
    }
    let Some(key) = payload["request_id"]
        .as_str()
        .filter(|s| !s.is_empty() && s.len() <= 128)
    else {
        return fail(422, "request_id is required");
    };
    let hash = delivery::digest(json!([run_id, kind, key]).to_string());
    let id = format!(
        "{}-{}-4{}-8{}-{}",
        &hash[..8],
        &hash[8..12],
        &hash[13..16],
        &hash[17..20],
        &hash[20..32]
    );
    let fingerprint = delivery::digest(payload.to_string());
    if let Ok(Some(existing)) = document(&id).await {
        if existing["_request"] != fingerprint {
            return fail(409, "Recovery request changed");
        }
        return (StatusCode::ACCEPTED, Json(json!({"id":id}))).into_response();
    }
    if payload.get("run_in").is_some_and(|v| v != "managed")
        || payload
            .get("runner")
            .is_some_and(|v| *v != source["inputs"]["_sdlc_feature"]["runner"])
        || payload.get("node_models").is_some_and(|v| !v.is_object())
    {
        return fail(422, "Invalid recovery settings");
    }
    let timeout = payload
        .get("timeout_seconds")
        .unwrap_or(&source["inputs"]["_sdlc_feature"]["runner_timeout_seconds"]);
    if let Err(error) = delivery::runner_timeout(timeout) {
        return fail(422, error);
    }
    if source["_legacy"] == true {
        if kind != "retry" {
            return fail(409, "Legacy candidates require a fresh retry and verification");
        }
        let input = &source["inputs"]["_sdlc_feature"];
        let mut launch = json!({"project":input["project"],"runner":input["runner"],"expected_base_sha":input["base_sha"],
            "flow_id":source["graph_id"],"flow_version":source["graph_version"],"execution":"files","timeout_seconds":timeout,
            "god_mode":false,"node_models":payload.get("node_models").cloned().unwrap_or(json!({}))});
        if input["openspec_source"].is_object() {
            launch["openspec"] = input["openspec_source"].clone();
        } else {
            launch["spec"] = input["spec"].clone();
        }
        return launch_feature(launch, Some((&source, &id, &fingerprint)), false).await;
    }
    if let Err(e) = delivery::revalidate(&source, kind == "proceed") {
        return fail(409, e);
    }
    let now = iso_now();
    let mut child = source.clone();
    child["_request"] = json!(fingerprint);
    child["inputs"]["_sdlc_feature"]["runner_timeout_seconds"] = timeout.clone();
    if kind == "proceed" {
        child["_previous_patch"] = source["_patch"].clone();
        if !payload["bugfix_run"].is_null() {
            let Some(fix_id) = payload["bugfix_run"].as_str() else {
                return fail(422, "Invalid Bugfix run");
            };
            let fix = match document(fix_id).await {
                Ok(Some(fix)) => fix,
                Ok(None) => return fail(404, "Unknown Bugfix run"),
                Err(e) => return e,
            };
            let link = &fix["inputs"]["_sdlc_feature"]["bugfix"];
            if fix["graph_id"] != "feature-bugfix"
                || fix["status"] != "succeeded"
                || fix["handoff"] != "patch"
                || link["parent_run"] != run_id
                || link["candidate"] != source["candidate"]
                || fix["_policy"] != source["_policy"]
                || !fix["approvals"].as_array().is_some_and(|items| {
                    items
                        .iter()
                        .any(|a| a["status"] == "approved" && a["candidate"] == fix["candidate"])
                })
                || delivery::revalidate(&fix, true).is_err()
            {
                return fail(409, "Select an approved Bugfix for this candidate");
            }
            child["_previous_patch"] = fix["_patch"].clone();
            child["inputs"]["_sdlc_feature"]["bugfix_run"] = json!(fix_id);
        }
        child["inputs"]["_sdlc_feature"]["repair_instructions"] = payload["repair_instructions"].clone();
    } else {
        child.as_object_mut().unwrap().remove("_previous_patch");
    }
    for key in [
        "candidate",
        "checks",
        "reviews",
        "patch",
        "_patch",
        "_files",
        "_plan",
        "_agent_session",
        "commit",
        "_diffs",
        "_output",
        "_patch_digest",
        "_last_failure",
        "_diagnostic_step",
        "_active_step",
        "_interrupted_runner",
        "_decisions",
        "_blocker_count",
        "blockers",
        "_blockers",
        "_effect_started",
        "_blocker_limit",
        "_recheck",
        "god_event",
        "repairs",
        "discarded",
    ] {
        child.as_object_mut().unwrap().remove(key);
    }
    for key in ["steps", "artifacts", "approvals", "feedback"] {
        child[key] = json!([]);
    }
    child["id"] = json!(id);
    child["status"] = json!("queued");
    child["step_count"] = json!(0);
    child["created_at"] = json!(now);
    child["updated_at"] = json!(now);
    child["error"] = Value::Null;
    child["handoff"] = Value::Null;
    child["outcome"] = Value::Null;
    child["lineage"] = json!({"kind": kind, "source_run": run_id});
    if kind == "bugfix" {
        if let Err(e) = delivery::bugfix::prepare(&source, &mut child, payload) {
            return fail(422, e);
        }
        let response = preflight(source.clone()).await;
        if !response.status().is_success() {
            return response;
        }
    }
    let mut chain = source
        .get("chain")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_else(|| vec![json!(run_id)]);
    chain.push(json!(id));
    child["chain"] = json!(chain);
    if let Some(run_in) = payload.get("run_in").and_then(Value::as_str) {
        child["inputs"]["_sdlc_feature"]["run_in"] = json!(run_in);
    }
    if let Some(models) = payload.get("node_models").filter(|value| value.is_object()) {
        let config = match super::api::source("KATA_DISCOVERY_CONFIG") {
            Ok(c) => c,
            Err(e) => return e,
        };
        let runner = source["inputs"]["_sdlc_feature"]["runner"].as_str().unwrap_or_default();
        for (node, choice) in models.as_object().unwrap() {
            if source["graph"]["nodes"].get(node).is_none() {
                return fail(422, "Invalid recovery node");
            }
            if choice.is_null() {
                child["inputs"]["_sdlc_feature"]["node_models"]
                    .as_object_mut()
                    .unwrap()
                    .remove(node);
                continue;
            }
            if !config["models"][runner].as_array().is_some_and(|items| {
                items.iter().any(|m| {
                    m["id"].is_string()
                        && m["id"] == choice["model"]
                        && (choice["effort"].is_null()
                            || m["efforts"].as_array().is_some_and(|a| a.contains(&choice["effort"])))
                })
            }) {
                return fail(422, "Invalid recovery model");
            }
            child["inputs"]["_sdlc_feature"]["node_models"][node] = choice.clone();
        }
    }
    if let Some(title) = child["inputs"]["_sdlc_feature"]["spec"]["title"]
        .as_str()
        .map(str::to_owned)
    {
        let project = child["inputs"]["_sdlc_feature"]["project"]
            .as_str()
            .unwrap_or("project");
        child["run_title"] = json!(format!("{project}/{title}/feature/{id}"));
    }
    child["events"] = json!([{"id": 1, "kind": "run.started", "node_id": null, "step_id": null, "data": {"continuation": kind, "source_run": run_id}, "created_at": now}]);
    if let Err(response) = enqueue(&child).await {
        if let Ok(Some(existing)) = document(&id).await {
            if existing["_request"] == fingerprint {
                return (StatusCode::ACCEPTED, Json(json!({"id":id}))).into_response();
            }
        }
        return response;
    }
    (StatusCode::ACCEPTED, Json(json!({"id": id}))).into_response()
}

pub async fn proceed(Params(run_id): Params<String>, request: Request) -> Response {
    let payload = request.parse::<Value>().unwrap_or_else(|_| json!({}));
    continuation(&run_id, &payload, "proceed").await
}

pub async fn retry_feature(Params(run_id): Params<String>, request: Request) -> Response {
    let payload = request.parse::<Value>().unwrap_or_else(|_| json!({}));
    if let Some(step) = payload.get("interrupted_step") {
        return retry_interrupted(&run_id, step).await;
    }
    continuation(&run_id, &payload, "retry").await
}

async fn retry_interrupted(run_id: &str, step: &Value) -> Response {
    let mut record = match document(run_id).await {
        Ok(Some(r)) => r,
        Ok(None) => return fail(404, "Unknown run"),
        Err(e) => return e,
    };
    if record["supervisor_id"].is_string() {
        return fail(409, "A supervised step cannot be replayed independently");
    }
    let active = &record["_interrupted_runner"];
    let node = active["node"].as_str().unwrap_or_default().to_owned();
    let start = record["steps"].as_array().map_or(0, Vec::len);
    if record["_legacy"] == true
        || record["status"] != "failed"
        || record["mode"] != "feature"
        || !step.is_string()
        || active["id"] != *step
        || active != &record["_active_step"]
        || active["index"] != start
        || record["step_count"] != start
        || !matches!(
            node.as_str(),
            "plan" | "implement" | "repair" | "reproduce" | "acceptance" | "maintainability"
        )
        || record["_uncertain_handoff"] == true
    {
        return fail(409, "Interrupted step changed or already retried");
    }
    if let Err(e) = delivery::revalidate(&record, record["candidate"].is_string()) {
        return fail(409, e);
    }
    let old = record.to_string();
    let now = iso_now();
    record.as_object_mut().unwrap().remove("_active_step");
    record.as_object_mut().unwrap().remove("_interrupted_runner");
    record["updated_at"] = json!(now);
    record["status"] = json!("queued");
    record["error"] = Value::Null;
    let events = record["events"].as_array_mut().unwrap();
    events.push(json!({"id":events.len()+1,"kind":"runner.retry_requested","node_id":node,"step_id":step,"data":{},"created_at":now}));
    let payload = record.to_string();
    let result = db::transaction(async |tx| {
        let count = db::query!(
            tx,
            "UPDATE kata_runs SET updated_at={now},payload={payload} WHERE id={run_id} AND payload={old}"
        )
        .update()
        .await?;
        if count != 1 {
            return Err(std::io::Error::other("Retry conflict").into());
        }
        delivery::ResumeRunner {
            id: run_id.to_owned(),
            start,
            node,
        }
        .start()
        .await?;
        Ok(())
    })
    .await;
    if result.is_err() {
        return fail(409, "Retry conflict");
    }
    (StatusCode::ACCEPTED, Json(json!({"id":run_id}))).into_response()
}

pub async fn discard_changes(Params(run_id): Params<String>) -> Response {
    let Some(mut record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    if record["status"].as_str() != Some("stopped") {
        return fail(409, "Only a stopped run can discard local changes");
    }
    let before = record.clone();
    for key in ["_patch", "_previous_patch", "_diffs", "patch", "_patch_digest"] {
        record.as_object_mut().unwrap().remove(key);
    }
    record["discarded"] = json!(true);
    let now = iso_now();
    record["updated_at"] = json!(now);
    if let Some(events) = record.get_mut("events").and_then(Value::as_array_mut) {
        let id = events
            .iter()
            .filter_map(|event| event["id"].as_i64())
            .max()
            .unwrap_or(0)
            + 1;
        events.push(json!({"id": id, "kind": "run.changes_discarded", "node_id": null, "step_id": null, "data": {}, "created_at": now}));
    }
    if let Err(response) = delivery::replace(&before, &record).await {
        return response;
    }
    Json(json!({"status": "discarded"})).into_response()
}

pub async fn bulk_delete(request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let all = payload.get("all").and_then(Value::as_bool).unwrap_or(false);
    let ids: Vec<String> = payload
        .get("ids")
        .and_then(Value::as_array)
        .map(|items| items.iter().filter_map(Value::as_str).map(str::to_owned).collect())
        .unwrap_or_default();
    if !all && ids.is_empty() {
        return fail(422, "Provide ids or all=true");
    }
    let documents = match documents().await {
        Ok(value) => value,
        Err(response) => return response,
    };
    let mut deleted = Vec::new();
    let mut skipped = Vec::new();
    for record in documents {
        let id = record["id"].as_str().unwrap_or_default().to_string();
        if !all && !ids.contains(&id) {
            continue;
        }
        let Ok(Some(mut record)) = document(&id).await else {
            skipped.push(json!({"id":id,"reason":"Run changed or database unavailable"}));
            continue;
        };
        let status = record["status"].as_str().unwrap_or_default();
        if matches!(status, "succeeded" | "failed" | "stopped" | "rejected" | "completed")
            && !supervisor::in_use(&record).await
        {
            let before = record.clone();
            record["status"] = json!("deleted");
            record["updated_at"] = json!(iso_now());
            if delivery::replace(&before, &record).await.is_ok() {
                deleted.push(id);
            } else {
                skipped.push(json!({"id":id,"reason":"Run changed or database unavailable"}));
            }
        } else {
            skipped.push(json!({"id": id, "reason": "Run is still active"}));
        }
    }
    Json(json!({"deleted": deleted, "skipped": skipped})).into_response()
}

pub async fn feature_patch(Params(run_id): Params<String>) -> Response {
    let Some(record) = (match document(&run_id).await {
        Ok(value) => value,
        Err(response) => return response,
    }) else {
        return fail(404, "Unknown run");
    };
    match record.get("patch").and_then(Value::as_str) {
        Some(patch) if !patch.is_empty() => {
            if record["status"] != "succeeded"
                || record["handoff"] != "patch"
                || !record["candidate"].is_string()
                || record["outcome"]["candidate"] != record["candidate"]
                || patch.len() > 2_000_000
                || record["_patch_digest"] != delivery::digest(json!([record["candidate"], patch]).to_string())
            {
                return fail(409, "Patch evidence is inconsistent");
            }
            (StatusCode::OK, [("content-type", "text/x-diff")], patch.to_string()).into_response()
        }
        _ => fail(404, "No verified feature patch is available"),
    }
}

fn valid_flow(graph: &Value) -> bool {
    let Some(nodes) = graph["nodes"].as_object() else {
        return false;
    };
    let Some(edges) = graph["edges"].as_array() else {
        return false;
    };
    let Some(id) = graph["id"].as_str() else { return false };
    id.starts_with("feature-flow-")
        && delivery::graph::valid(graph)
        && id.len() > 13
        && id.len() <= 100
        && id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        && graph.to_string().len() <= 262144
        && graph["name"].as_str().is_some_and(|s| !s.trim().is_empty())
        && graph["entry"] == "intake"
        && graph["max_steps"].as_u64().is_some_and(|n| (8..=1000).contains(&n))
        && [
            "intake",
            "baseline",
            "plan",
            "implement",
            "checks",
            "acceptance",
            "maintainability",
            "outcome_review",
        ]
        .iter()
        .all(|k| nodes.contains_key(*k))
        && nodes.values().all(|n| {
            matches!(
                n["kind"].as_str(),
                Some("action" | "approval" | "terminal" | "fork" | "join")
            )
        })
        && !edges.is_empty()
        && edges.iter().all(|e| {
            ["source", "target"]
                .iter()
                .all(|k| e[*k].as_str().is_some_and(|name| nodes.contains_key(name)))
        })
}

pub async fn validate_flow(request: Request) -> Response {
    let Ok(graph) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    match graph.as_object() {
        Some(_) if valid_flow(&graph) => Json(graph).into_response(),
        _ => fail(422, "invalid feature flow"),
    }
}

pub(crate) async fn stored_flows() -> Result<Vec<Value>, Response> {
    if !db::transaction(async |tx| Ok(tx.schema().has_table("kata_feature_flows").await?))
        .await
        .map_err(|_| fail(503, "database unavailable"))?
    {
        return Ok(vec![]);
    }
    let rows = db::query!("SELECT graph FROM kata_feature_flows ORDER BY id")
        .select()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    let mut flows = Vec::new();
    for row in rows {
        let raw: String = row.try_get("graph").map_err(|_| fail(503, "database unavailable"))?;
        flows.push(serde_json::from_str(&raw).map_err(|_| fail(503, "stored flow is invalid"))?);
    }
    Ok(flows)
}

pub async fn save_flow(request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(mut graph) = payload.get("graph").cloned() else {
        return fail(422, "graph is required");
    };
    let Some(id) = graph.get("id").and_then(Value::as_str).map(str::to_owned) else {
        return fail(422, "invalid feature flow");
    };
    if !valid_flow(&graph) {
        return fail(422, "invalid feature flow");
    }
    let existing = match db::query!("SELECT graph FROM kata_feature_flows WHERE id = {id}")
        .select()
        .await
    {
        Ok(rows) => rows.first().and_then(|row| row.try_get::<String>("graph").ok()),
        Err(_) => return fail(503, "database unavailable"),
    };
    let Some(expected) = payload["expected_version"]
        .as_i64()
        .filter(|v| (0..i64::MAX).contains(v))
    else {
        return fail(422, "Invalid expected version");
    };
    let version = existing
        .as_ref()
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|g| g["version"].as_i64())
        .unwrap_or(0);
    if version != expected {
        return fail(409, "This flow changed. Reload it or save a new copy.");
    }
    graph["version"] = json!(expected + 1);
    let raw = graph.to_string();
    let now = iso_now();
    if let Some(old) = existing {
        match db::query!("UPDATE kata_feature_flows SET updated_at={now},graph={raw} WHERE id={id} AND graph={old}")
            .update()
            .await
        {
            Ok(1) => (),
            Ok(_) => return fail(409, "Flow changed"),
            Err(_) => return fail(503, "database unavailable"),
        }
    } else if db::query!("INSERT INTO kata_feature_flows (id, updated_at, graph) VALUES ({id}, {now}, {raw})")
        .insert()
        .await
        .is_err()
    {
        return fail(503, "database unavailable");
    }
    (StatusCode::CREATED, Json(graph)).into_response()
}

pub async fn register_workspace(request: Request) -> Response {
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(name) = payload
        .get("name")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
    else {
        return fail(422, "name is required");
    };
    let Some(location) = payload
        .get("path")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
    else {
        return fail(422, "path is required");
    };
    let raw_roots = std::env::var("SDLC_FEATURE_WORKSPACE_ROOTS").unwrap_or_default();
    let roots: Vec<PathBuf> = raw_roots
        .split(':')
        .filter(|item| !item.is_empty())
        .map(PathBuf::from)
        .collect();
    if roots.is_empty() {
        return fail(409, "Workspace registration is disabled on the host");
    }
    let requested = PathBuf::from(location);
    if !requested.is_absolute()
        || !requested.is_dir()
        || requested
            .components()
            .any(|c| c.as_os_str().to_string_lossy().starts_with('.'))
    {
        return fail(
            422,
            "Choose an existing directory inside an approved host workspace root",
        );
    }
    let mut cursor = PathBuf::new();
    for component in requested.components() {
        cursor.push(component);
        if std::fs::symlink_metadata(&cursor)
            .map(|meta| meta.file_type().is_symlink())
            .unwrap_or(true)
        {
            return fail(422, "Folder links are not allowed");
        }
    }
    let canonical = std::fs::canonicalize(&requested).unwrap_or(requested);
    if !roots.iter().any(|root| canonical.starts_with(root)) {
        return fail(
            422,
            "Choose an existing directory inside an approved host workspace root",
        );
    }
    let slug: String = name
        .to_ascii_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
        .collect::<String>()
        .trim_matches('-')
        .to_string();
    if slug.is_empty() {
        return fail(422, "name must contain letters or digits");
    }
    let id = format!("workspace-{slug}");
    let checkout = canonical.to_string_lossy().to_string();
    if super::api::workspace_project(name, &checkout).is_err() {
        return fail(
            422,
            "Select an operator-owned repository within an approved root with a configured workspace policy",
        );
    }
    let existing = match db::query!("SELECT id FROM kata_workspaces WHERE id = {id} OR checkout = {checkout}")
        .select()
        .await
    {
        Ok(rows) => rows,
        Err(_) => return fail(503, "database unavailable"),
    };
    if !existing.is_empty() {
        return fail(422, "This workspace is already registered");
    }
    let now = iso_now();
    if db::query!(
        "INSERT INTO kata_workspaces (id, name, checkout, created_at) VALUES ({id}, {name}, {checkout}, {now})"
    )
    .insert()
    .await
    .is_err()
    {
        return fail(503, "database unavailable");
    }
    (
        StatusCode::CREATED,
        Json(json!({"id": id, "name": name, "draft_pr": false})),
    )
        .into_response()
}

pub async fn runner_output(Params(run_id): Params<String>, request: Request) -> Response {
    use laravel::http::sse::{Event, EventStream};
    use laravel::time::ToSpan;
    let Ok(mut cursor) = request.header("last-event-id").unwrap_or("0").parse::<usize>() else {
        return fail(422, "Invalid cursor");
    };
    let mut record = match document(&run_id).await {
        Ok(Some(r)) => r,
        Ok(None) => return fail(404, "Unknown run"),
        Err(e) => return e,
    };
    EventStream::channel(async move |sender| {
        loop {
            if let Some(rows) = record["_output"].as_array() {
                for row in rows.iter().skip(cursor) {
                    cursor += 1;
                    sender
                        .send(Event::new("message", Json(row.clone())).id(cursor.to_string()))
                        .await?;
                }
            }
            if !matches!(record["status"].as_str(), Some("queued" | "running")) {
                break;
            }
            laravel::task::sleep(1.seconds()).await;
            let Ok(Some(next)) = document(&run_id).await else { break };
            record = next;
        }
        sender.send(Event::new("end", "{}")).await?;
        Ok(())
    })
    .into_response()
}
