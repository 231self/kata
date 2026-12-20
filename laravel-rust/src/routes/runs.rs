use laravel::db;
use laravel::prelude::*;
use laravel::routing::Params;
use serde_json::{Value, json};
use std::time::{SystemTime, UNIX_EPOCH};

use super::api::fail;

#[laravel::query]
pub struct LimitQuery {
    limit: Option<i64>,
}

#[allow(dead_code)]
fn iso_now() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0);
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

async fn documents() -> Result<Vec<Value>, Response> {
    let rows = db::query!("SELECT payload FROM kata_runs ORDER BY created_at DESC")
        .select()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    let mut documents = Vec::new();
    for row in rows {
        let raw: String = row
            .try_get("payload")
            .map_err(|_| fail(503, "database unavailable"))?;
        let document: Value =
            serde_json::from_str(&raw).map_err(|_| fail(503, "stored run is invalid"))?;
        if document.get("status").and_then(Value::as_str) == Some("deleted") {
            continue;
        }
        documents.push(document);
    }
    Ok(documents)
}

async fn document(run_id: &str) -> Result<Option<Value>, Response> {
    let rows = db::query!("SELECT payload FROM kata_runs WHERE id = {run_id}")
        .select()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    let Some(row) = rows.into_iter().next() else {
        return Ok(None);
    };
    let raw: String = row
        .try_get("payload")
        .map_err(|_| fail(503, "database unavailable"))?;
    let document: Value =
        serde_json::from_str(&raw).map_err(|_| fail(503, "stored run is invalid"))?;
    if document.get("status").and_then(Value::as_str) == Some("deleted") {
        return Ok(None);
    }
    Ok(Some(document))
}

#[allow(dead_code)]
pub(crate) async fn save_document(document: &Value, create: bool) -> Result<(), Response> {
    let id = document["id"].as_str().ok_or_else(|| fail(422, "run id is required"))?;
    let payload =
        serde_json::to_string(document).map_err(|_| fail(500, "could not encode run"))?;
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
    if create {
        db::query!(
            "INSERT INTO kata_runs (id, created_at, updated_at, payload) VALUES ({id}, {created}, {updated}, {payload})"
        )
        .insert()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    } else {
        db::query!(
            "UPDATE kata_runs SET updated_at = {updated}, payload = {payload} WHERE id = {id}"
        )
        .update()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    }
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
        object.insert("error".to_string(), document.get("error").cloned().unwrap_or(Value::Null));
        object.entry("steps".to_string()).or_insert_with(|| json!([]));
        object.entry("approvals".to_string()).or_insert_with(|| json!([]));
        object.entry("artifacts".to_string()).or_insert_with(|| json!([]));
        object.entry("events".to_string()).or_insert_with(|| json!([]));
    }
    detail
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
            if let (Some(target), Some(title)) = (row.as_object_mut(), document.get("run_title").and_then(Value::as_str)) {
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
            let ids = record
                .get("chain")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_else(|| vec![json!(run_id)]);
            let mut runs = Vec::new();
            for id in ids {
                if let Some(value) = id.as_str() {
                    if let Ok(Some(item)) = document(value).await {
                        runs.push(summary(&item));
                    }
                }
            }
            Json(json!({"root": run_id, "runs": runs})).into_response()
        }
    }
}

pub async fn events(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => Json(document["events"].clone()).into_response(),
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
        Ok(Some(document)) => {
            Json(document.get("feedback").cloned().unwrap_or_else(|| json!([]))).into_response()
        }
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn outcome(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(document)) => match document.get("outcome").and_then(Value::as_object) {
            Some(_) => Json(document["outcome"].clone()).into_response(),
            None => fail(404, "No completed feature outcome is available"),
        },
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}

pub async fn runner_output(Params(run_id): Params<String>) -> Response {
    match document(&run_id).await {
        Ok(Some(_)) => (
            StatusCode::OK,
            [("content-type", "text/event-stream")],
            "event: end\ndata: {}\n\n",
        )
            .into_response(),
        Ok(None) => fail(404, "Unknown run"),
        Err(response) => response,
    }
}
