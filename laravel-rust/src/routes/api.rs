use super::{openspec, runs};
use laravel::prelude::*;
use laravel::routing::Params;
use serde_json::{Value, json};
use std::{
    env, fs,
    path::{Path as FsPath, PathBuf},
    process::Command,
};

pub fn routes(route: &mut Router) {
    route.get("/version", async || Json(json!({ "laravel": laravel::VERSION })));
    route.get("/health", health);
    route.get("/config", config);
    route.get("/graphs", graphs);
    route.get("/graphs/{graph_id}", graph);
    route.get("/feature-runners", runners);
    route.get("/feature-runners/{runner}/models", models);
    route.get("/feature-projects", projects);
    route.get("/feature-projects/{project}/run-options", options);
    route.get("/feature-projects/{project}/openspec", openspec::list);
    route.get("/feature-projects/{project}/openspec/{change}", openspec::read);
    route.post("/feature-spec/openspec-preview", openspec::preview);
    route.get("/runs", runs::list);
    route.get("/runs/history", runs::history);
    route.get("/runs/{run_id}", runs::show);
    route.get("/runs/{run_id}/chain", runs::chain);
    route.get("/runs/{run_id}/events", runs::events);
    route.get("/runs/{run_id}/runner-output", runs::runner_output);
    route.get("/runs/{run_id}/artifacts", runs::artifacts);
    route.get("/runs/{run_id}/approvals", runs::approvals);
    route.get("/runs/{run_id}/feedback", runs::feedback);
    route.get("/runs/{run_id}/outcome", runs::outcome);
    route.post("/runs/{run_id}/approvals/{approval_id}", runs::decide_approval);
    route.post("/runs/{run_id}/stop", runs::stop);
    route.delete("/runs/{run_id}", runs::delete);
    route.post("/runs/{run_id}/feedback", runs::add_feedback);
    route.post("/runs/{run_id}/proceed", runs::proceed);
    route.post("/runs/{run_id}/retry-feature", runs::retry_feature);
    route.post("/runs/{run_id}/discard-changes", runs::discard_changes);
    route.get("/runs/{run_id}/feature-patch", runs::feature_patch);
    route.post("/runs/delete", runs::bulk_delete);
    route.post("/feature-flows/validate", runs::validate_flow);
    route.post("/feature-flows", runs::save_flow);
    route.post("/features", runs::start_feature);
    route.get("/feature-workspaces/config", workspace_config);
    route.get("/feature-workspaces/directories", directories);
    route.post("/feature-workspaces", runs::register_workspace);
}
pub(crate) fn fail(code: u16, message: &str) -> Response {
    (StatusCode::from_u16(code).unwrap(), Json(json!({"detail":message}))).into_response()
}
pub(crate) fn source(name: &str) -> Result<Value, Response> {
    let p = env::var(name).map_err(|_| fail(503, "configuration unavailable"))?;
    if !FsPath::new(&p).is_absolute() {
        return Err(fail(503, "configuration path must be absolute"));
    }
    let s = fs::read_to_string(p).map_err(|_| fail(503, "configuration unavailable"))?;
    serde_json::from_str(&s).map_err(|_| fail(503, "malformed configuration"))
}
fn discovery() -> Result<Value, Response> {
    source("KATA_DISCOVERY_CONFIG")
}
async fn config() -> Response {
    match discovery() {
        Ok(v) => Json(json!({"modes":v["modes"],"planners":v["planners"]})).into_response(),
        Err(e) => e,
    }
}
async fn graphs() -> Response {
    let mut flows = match discovery() {
        Ok(v) => v["flows"].as_array().cloned().unwrap_or_default(),
        Err(e) => return e,
    };
    match runs::stored_flows().await {
        Ok(stored) => {
            for flow in stored {
                if let Some(id) = flow["id"].as_str() {
                    flows.retain(|item| item["id"].as_str() != Some(id));
                }
                flows.push(flow);
            }
            Json(Value::Array(flows)).into_response()
        }
        Err(e) => e,
    }
}
async fn graph(Params(id): Params<String>) -> Response {
    match discovery() {
        Ok(v) => {
            if let Ok(stored) = runs::stored_flows().await {
                if let Some(flow) = stored.into_iter().find(|item| item["id"].as_str() == Some(id.as_str())) {
                    return Json(flow).into_response();
                }
            }
            match v["flows"].as_array().and_then(|a| a.iter().find(|x| x["id"] == id)) {
                Some(x) => Json(x.clone()).into_response(),
                None => fail(404, "graph not found"),
            }
        }
        Err(e) => e,
    }
}
async fn runners() -> Response {
    match discovery() {
        Ok(v) => Json(json!({"default":v["default_runner"],"runners":v["runners"]})).into_response(),
        Err(e) => e,
    }
}
async fn models(Params(id): Params<String>) -> Response {
    match discovery() {
        Ok(v) => match v["runners"].as_array().and_then(|a| a.iter().find(|x| x["id"] == id)) {
            None => fail(404, "runner not found"),
            Some(r) if r["available"] != true => fail(409, "runner unavailable"),
            Some(_) => match v["models"].get(&id) {
                Some(x) => Json(x.clone()).into_response(),
                None => fail(503, "models unavailable"),
            },
        },
        Err(e) => e,
    }
}
async fn projects() -> Response {
    let v = match source("SDLC_FEATURE_PROJECTS") {
        Ok(v) => v,
        Err(e) => return e,
    };
    let Some(obj) = v.as_object() else {
        return fail(503, "invalid registry");
    };
    let mut out = vec![];
    for (id, p) in obj {
        if !valid_project_entry(p) {
            return fail(503, "invalid registry entry");
        }
        let path = FsPath::new(p["checkout"].as_str().unwrap());
        if !path.is_absolute() || !path.is_dir() {
            return fail(503, "invalid checkout");
        }
        let git = Command::new("git")
            .args(["-C", path.to_str().unwrap_or(""), "rev-parse", "--is-inside-work-tree"])
            .output();
        if !matches!(git,Ok(ref result) if result.status.success() && String::from_utf8_lossy(&result.stdout).trim()=="true")
        {
            return fail(503, "invalid checkout");
        }
        out.push(json!({"id":id,"name":p["name"],"draft_pr":!p["github_repo"].is_null()}));
    }
    Json(out).into_response()
}
async fn options(Params(id): Params<String>) -> Response {
    let v = match source("SDLC_FEATURE_PROJECTS") {
        Ok(v) => v,
        Err(e) => return e,
    };
    let Some(p) = v.get(&id) else {
        return fail(404, "project not found");
    };
    if !valid_project_entry(p) {
        return fail(503, "invalid project");
    }
    let checkout = p["checkout"].as_str().unwrap();
    let branch = p["base_branch"].as_str().unwrap();
    let checkout_path = FsPath::new(checkout);
    if !checkout_path.is_absolute() || !checkout_path.is_dir() {
        return fail(503, "invalid checkout");
    }
    let sha = Command::new("git")
        .args(["-C", checkout, "rev-parse", "--verify", &format!("{branch}^{{commit}}")])
        .output();
    let Ok(o) = sha else {
        return fail(503, "base unavailable");
    };
    if !o.status.success() {
        return fail(503, "base unavailable");
    }
    Json(json!({"base_ref":branch,"base_sha":String::from_utf8_lossy(&o.stdout).trim(),"default_run_in":"managed","options":[{"id":"managed","name":"Kata-managed worktree","directory":null}]})).into_response()
}
pub(crate) fn valid_project_entry(p: &Value) -> bool {
    p.is_object()
        && p["name"].as_str().is_some()
        && p["checkout"].as_str().is_some()
        && p["base_branch"].as_str().filter(|s| !s.is_empty()).is_some()
        && p.as_object()
            .map(|o| {
                o.contains_key("github_repo") && (p["github_repo"].is_null() || p["github_repo"].as_str().is_some())
            })
            .unwrap_or(false)
}
fn roots() -> Result<Vec<PathBuf>, Response> {
    let Ok(raw) = env::var("SDLC_FEATURE_WORKSPACE_ROOTS") else {
        return Ok(vec![]);
    };
    if raw.is_empty() {
        return Err(fail(503, "invalid roots"));
    }
    let mut r = vec![];
    for x in raw.split(':') {
        let p = PathBuf::from(x);
        if !p.is_absolute()
            || !p.is_dir()
            || fs::symlink_metadata(&p)
                .map(|m| m.file_type().is_symlink())
                .unwrap_or(true)
        {
            return Err(fail(503, "invalid roots"));
        }
        r.push(p)
    }
    Ok(r)
}
async fn workspace_config() -> Response {
    match roots() {
        Ok(r) => Json(json!({"roots":r})).into_response(),
        Err(e) => e,
    }
}
#[laravel::query]
struct DirQuery {
    path: String,
}
async fn directories(Query(q): Query<DirQuery>) -> Response {
    let rs = match roots() {
        Ok(x) => x,
        Err(e) => return e,
    };
    if rs.is_empty() {
        return fail(409, "workspace roots not configured");
    }
    let p = PathBuf::from(&q.path);
    if !p.is_absolute()
        || p.components().any(|c| c.as_os_str().to_string_lossy().starts_with('.'))
        || !rs.iter().any(|r| p.starts_with(r))
    {
        return fail(422, "invalid directory");
    }
    let Ok(meta) = fs::symlink_metadata(&p) else {
        return fail(422, "invalid directory");
    };
    if !meta.is_dir() || meta.file_type().is_symlink() {
        return fail(422, "invalid directory");
    }
    let mut folders = vec![];
    let Ok(entries) = fs::read_dir(&p) else {
        return fail(422, "invalid directory");
    };
    for e in entries.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name.starts_with('.') || e.file_type().map(|t| t.is_symlink() || !t.is_dir()).unwrap_or(true) {
            continue;
        }
        folders.push(name)
    }
    folders.sort();
    let limited = folders.len() > 200;
    folders.truncate(200);
    let parent = p.parent().filter(|x| rs.iter().any(|r| x.starts_with(r)));
    Json(json!({"path":p,"parent":parent,"folders":folders,"is_checkout":p.join(".git").exists(),"limited":limited}))
        .into_response()
}
async fn health() -> Response {
    let Ok(url) = env::var("DATABASE_URL") else {
        return fail(503, "database unavailable");
    };
    let ready = if let Some(path) = url.strip_prefix("sqlite:") {
        let p = FsPath::new(path);
        if !p.is_absolute() {
            false
        } else {
            // SQLite readiness requires an existing usable database, not merely a configured URL.
            fs::OpenOptions::new().read(true).write(true).open(p).is_ok()
        }
    } else {
        !url.trim().is_empty()
    };
    if ready {
        Json(json!({"status":"ready"})).into_response()
    } else {
        fail(503, "database unavailable")
    }
}

#[cfg(test)]
mod registry_validation_tests {
    use serde_json::json;
    #[test]
    fn project_registry_requires_nullable_or_string_github_repo() {
        let valid = json!({"name":"n","checkout":"/tmp","base_branch":"main","github_repo":null});
        let missing = json!({"name":"n","checkout":"/tmp","base_branch":"main"});
        let invalid = json!({"name":"n","checkout":"/tmp","base_branch":"main","github_repo":false});
        assert!(super::valid_project_entry(&valid));
        assert!(!super::valid_project_entry(&missing));
        assert!(!super::valid_project_entry(&invalid));
        assert!(
            valid.as_object().unwrap().contains_key("github_repo")
                && (valid["github_repo"].is_null() || valid["github_repo"].as_str().is_some())
        );
        assert!(!missing.as_object().unwrap().contains_key("github_repo"));
        assert!(!(invalid["github_repo"].is_null() || invalid["github_repo"].as_str().is_some()));
    }
}
