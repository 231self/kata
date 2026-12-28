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
    route.get("/version", async || {
        Json(json!({ "laravel": laravel::VERSION, "kata": env!("CARGO_PKG_VERSION") }))
    });
    route.get("/health", health);
    route.get("/config", config);
    route.get("/graphs", graphs);
    route.get("/graphs/{graph_id}", graph);
    route.get("/feature-runners", runners);
    route.get("/feature-runners/{runner}/models", models);
    route.get("/feature-projects", projects);
    route.get("/feature-projects/{project}/run-options", options);
    route.get("/feature-projects/{project}/contract", contract_status);
    route.post("/feature-projects/{project}/contract/validate", validate_contract);
    route.post("/feature-projects/{project}/contract", save_contract);
    route.get("/feature-projects/{project}/openspec", openspec::list);
    route.get("/feature-projects/{project}/openspec/{change}", openspec::read);
    route.post("/feature-spec/openspec-preview", openspec::preview);
    route.get("/token-usage", runs::token_usage);
    route.get("/runs", runs::list);
    route.post("/runs", runs::start_demo);
    route.get("/runs/history", runs::history);
    route.get("/runs/{run_id}", runs::show);
    route.get("/runs/{run_id}/chain", runs::chain);
    route.get("/runs/{run_id}/events", runs::events);
    route.get("/runs/{run_id}/runner-output", runs::runner_output);
    route.get("/runs/{run_id}/artifacts", runs::artifacts);
    route.get("/runs/{run_id}/approvals", runs::approvals);
    route.get("/runs/{run_id}/feedback", runs::feedback);
    route.get("/runs/{run_id}/outcome", runs::outcome);
    route.post("/runs/{run_id}/outcome/open", runs::open_outcome_file);
    route.post("/runs/{run_id}/outcome/open-diff", runs::open_outcome_diff);
    route.post("/runs/{run_id}/approvals/{approval_id}", runs::decide_approval);
    route.post("/runs/{run_id}/input", runs::provide_input);
    route.post("/runs/{run_id}/stop", runs::stop);
    route.delete("/runs/{run_id}", runs::delete);
    route.post("/runs/{run_id}/feedback", runs::add_feedback);
    route.post("/runs/{run_id}/proceed", runs::proceed);
    route.post("/runs/{run_id}/bugfix/preflight", runs::bugfix_preflight);
    route.post(
        "/runs/{run_id}/bugfix/suggest",
        crate::http::handlers::bugfix_suggestion::store,
    );
    route.post("/runs/{run_id}/bugfix", runs::bugfix);
    route.post("/runs/{run_id}/retry-feature", runs::retry_feature);
    route.post("/runs/{run_id}/discard-changes", runs::discard_changes);
    route.get("/runs/{run_id}/feature-patch", runs::feature_patch);
    route.post("/runs/delete", runs::bulk_delete);
    route.post("/feature-flows/validate", runs::validate_flow);
    route.post("/feature-flows", runs::save_flow);
    route.post("/features", runs::start_feature);
    route.post("/supervisors", runs::supervisor::start);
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
        if !path.join(".jj").is_dir()
            && !matches!(git,Ok(ref result) if result.status.success() && String::from_utf8_lossy(&result.stdout).trim()=="true")
        {
            return fail(503, "invalid checkout");
        }
        out.push(json!({"id":id,"name":p["name"],"draft_pr":!p["github_repo"].is_null()}));
    }
    if env::var_os("SDLC_FEATURE_WORKSPACE_ROOTS").is_some() {
        if let Err(e) = roots() {
            return e;
        }
        let exists = laravel::db::transaction(async |tx| Ok(tx.schema().has_table("kata_workspaces").await?)).await;
        if exists.is_err() {
            return fail(503, "database unavailable");
        }
        if exists.unwrap() {
            let Ok(rows) = laravel::db::query!("SELECT id,name,checkout FROM kata_workspaces ORDER BY id")
                .select()
                .await
            else {
                return fail(503, "database unavailable");
            };
            for row in rows {
                let (Ok(id), Ok(name), Ok(checkout)) = (
                    row.try_get::<String>("id"),
                    row.try_get::<String>("name"),
                    row.try_get::<String>("checkout"),
                ) else {
                    return fail(503, "Invalid workspace");
                };
                if !obj.contains_key(&id) && workspace_project(&name, &checkout).is_ok() {
                    out.push(json!({"id":id,"name":name,"draft_pr":false}));
                }
            }
        }
    }
    Json(out).into_response()
}
fn trusted_workspace(root: &FsPath, path: &FsPath) -> bool {
    use std::os::unix::fs::MetadataExt;
    let uid = rustix::process::geteuid().as_raw();
    let owned =
        |p: &FsPath| fs::symlink_metadata(p).is_ok_and(|m| m.is_dir() && m.uid() == uid && m.mode() & 0o022 == 0);
    if path == root || !path.starts_with(root) || !path.ancestors().take_while(|p| p.starts_with(root)).all(owned) {
        return false;
    }
    let jj = path.join(".jj");
    let git = path.join(".git");
    if jj.symlink_metadata().is_ok() {
        owned(&jj)
    } else {
        owned(&git)
    }
}

pub(crate) fn workspace_project(name: &str, checkout: &str) -> Result<Value, Response> {
    let path = FsPath::new(checkout);
    if !path.is_dir()
        || path.canonicalize().ok().as_deref() != Some(path)
        || !roots()?.iter().any(|root| trusted_workspace(root, path))
    {
        return Err(fail(409, "Workspace is no longer an approved checkout"));
    }
    let mut policy = if env::var_os("SDLC_FEATURE_WORKSPACE_POLICY").is_some() {
        source("SDLC_FEATURE_WORKSPACE_POLICY")?
    } else {
        discovery()?["workspace_policy"].clone()
    };
    if !policy.as_object().is_some_and(|p| {
        p.keys()
            .all(|k| matches!(k.as_str(), "base_branch" | "allowed_paths" | "check_image" | "checks"))
    }) || !policy["checks"].as_array().is_some_and(|items| !items.is_empty())
        || !policy["allowed_paths"]
            .as_array()
            .is_some_and(|items| !items.is_empty())
        || !policy["check_image"].is_string()
        || !policy["base_branch"].is_string()
    {
        return Err(fail(409, "Configure the host workspace check policy"));
    }
    policy["name"] = json!(name);
    policy["checkout"] = json!(checkout);
    policy["github_repo"] = Value::Null;
    policy["_workspace"] = json!(true);
    Ok(policy)
}

pub(crate) async fn registry_for(id: &str) -> Result<Value, Response> {
    let mut registry = source("SDLC_FEATURE_PROJECTS")?;
    if !registry.is_object() {
        return Err(fail(503, "invalid registry"));
    }
    if registry.get(id).is_some() || !id.starts_with("workspace-") || roots()?.is_empty() {
        return Ok(registry);
    }
    let rows = laravel::db::query!("SELECT name, checkout FROM kata_workspaces WHERE id={id}")
        .select()
        .await
        .map_err(|_| fail(503, "database unavailable"))?;
    if let Some(row) = rows.first() {
        let name: String = row.try_get("name").map_err(|_| fail(503, "Invalid workspace"))?;
        let checkout: String = row.try_get("checkout").map_err(|_| fail(503, "Invalid workspace"))?;
        registry[id] = workspace_project(&name, &checkout)?;
    }
    Ok(registry)
}

async fn validate_contract(Params(id): Params<String>, request: Request) -> Response {
    contract_edit(&id, request, false).await
}

async fn save_contract(Params(id): Params<String>, request: Request) -> Response {
    contract_edit(&id, request, true).await
}

async fn contract_edit(id: &str, request: Request, save: bool) -> Response {
    use crate::workflows::delivery;
    use std::io::Write;
    let Ok(payload) = request.parse::<Value>() else {
        return fail(422, "Invalid JSON");
    };
    let contract = &payload["contract"];
    let registry = match registry_for(id).await {
        Ok(v) => v,
        Err(e) => return e,
    };
    let Some(project) = registry.get(id).filter(|v| valid_project_entry(v)) else {
        return fail(404, "Unknown project");
    };
    let repo = FsPath::new(project["checkout"].as_str().unwrap());
    if !repo.is_absolute() || repo.canonicalize().ok().as_deref() != Some(repo) {
        return fail(409, "Unsafe checkout");
    }
    let Ok(base) = delivery::base_revision(repo, project["base_branch"].as_str().unwrap()) else {
        return fail(409, "Base unavailable");
    };
    let raw = format!("{}\n", serde_json::to_string_pretty(contract).unwrap());
    if raw.len() > 65536 {
        return fail(422, "Contract too large");
    }
    let result = delivery::validate_contract(repo, &base, project, contract);
    if !save {
        return Json(
            json!({"valid":result.is_ok(),"errors":result.err().into_iter().collect::<Vec<_>>(),"contract":contract}),
        )
        .into_response();
    }
    if let Err(error) = result {
        return fail(422, error);
    }
    if payload["expected_base_sha"] != base || !payload["expected_sha256"].is_string() {
        return fail(409, "Refresh the contract and confirm the current base");
    }
    let directory = repo.join(".kata");
    if !directory.exists() && fs::create_dir(&directory).is_err() {
        return fail(409, "Cannot create contract directory");
    }
    if directory.canonicalize().ok() != Some(directory.clone()) || !directory.is_dir() {
        return fail(409, "Unsafe contract directory");
    }
    let path = directory.join("project.json");
    let Ok(lock) = fs::File::open(&directory) else {
        return fail(409, "Cannot lock contract directory");
    };
    if lock.try_lock().is_err() {
        return fail(409, "Another contract edit is in progress");
    }
    if fs::symlink_metadata(&path).is_ok_and(|meta| !meta.is_file()) {
        return fail(409, "Unsafe contract path");
    }
    use rustix::fs::{AtFlags, Mode, OFlags, linkat, openat, renameat, unlinkat};
    use std::io::Read;
    use std::os::unix::fs::MetadataExt;
    let tmp = format!(".{}.tmp", runs::new_id());
    let Ok(fd) = openat(
        &lock,
        tmp.as_str(),
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC,
        Mode::RUSR | Mode::WUSR,
    ) else {
        return fail(409, "Cannot stage project contract");
    };
    let file = fs::File::from(fd);
    let write = || -> std::io::Result<()> {
        let mut file = file;
        file.write_all(raw.as_bytes())?;
        file.sync_all()?;
        let same = |a: fs::Metadata, b: fs::Metadata| a.dev() == b.dev() && a.ino() == b.ino();
        if directory.canonicalize()? != directory
            || delivery::base_revision(repo, project["base_branch"].as_str().unwrap()).as_ref() != Ok(&base)
            || !same(lock.metadata()?, fs::symlink_metadata(&directory)?)
            || !same(file.metadata()?, fs::symlink_metadata(directory.join(&tmp))?)
        {
            return Err(std::io::Error::other("Checkout changed"));
        }
        if payload["expected_sha256"] == "" {
            linkat(&lock, tmp.as_str(), &lock, "project.json", AtFlags::empty())?;
        } else {
            let current = fs::File::from(openat(
                &lock,
                "project.json",
                OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NOFOLLOW | OFlags::NONBLOCK,
                Mode::empty(),
            )?);
            current.try_lock().map_err(|_| std::io::Error::other("Contract busy"))?;
            let meta = current.metadata()?;
            if !meta.is_file() || meta.len() > 65536 {
                return Err(std::io::Error::other("Unsafe contract file"));
            }
            let mut bytes = Vec::new();
            (&current).take(65537).read_to_end(&mut bytes)?;
            if payload["expected_sha256"] != delivery::digest(bytes) || !same(meta, fs::symlink_metadata(&path)?) {
                return Err(std::io::Error::other("Contract changed"));
            }
            renameat(&lock, tmp.as_str(), &lock, "project.json")?;
        }
        Ok(())
    };
    let result = write();
    let _ = unlinkat(&lock, tmp.as_str(), AtFlags::empty());
    if result.is_err() {
        return fail(
            409,
            "Cannot save project contract. Refresh and check for concurrent edits.",
        );
    }
    Json(json!({"path":".kata/project.json","status":"uncommitted","sha256":delivery::digest(raw),"contract":contract}))
        .into_response()
}

async fn contract_status(Params(id): Params<String>) -> Response {
    let registry = match registry_for(&id).await {
        Ok(v) => v,
        Err(e) => return e,
    };
    let Some(project) = registry.get(&id).filter(|p| valid_project_entry(p)) else {
        return fail(404, "Unknown project");
    };
    let repo = FsPath::new(project["checkout"].as_str().unwrap());
    let branch = project["base_branch"].as_str().unwrap();
    let Ok(base) = crate::workflows::delivery::base_revision(repo, branch) else {
        return fail(409, "Base unavailable");
    };
    let path = ".kata/project.json";
    use crate::workflows::delivery;
    let committed = delivery::git(repo, &["show", &format!("{base}:{path}")], None).ok();
    let file = repo.join(path);
    let working = match fs::symlink_metadata(&file) {
        Ok(meta) if meta.is_file() && meta.len() <= 65536 && file.canonicalize().ok().as_ref() == Some(&file) => {
            match fs::read_to_string(&file) {
                Ok(v) => Some(v),
                Err(_) => return fail(409, "Cannot read contract"),
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        _ => return fail(409, "Unsafe or oversized contract"),
    };
    let result = working
        .as_deref()
        .map(|raw| {
            let contract = serde_json::from_str::<Value>(raw).map_err(|_| "Malformed contract")?;
            delivery::validate_contract(repo, &base, project, &contract)?;
            Ok::<_, &str>(contract)
        })
        .transpose();
    let status = match &result {
        Err(_) => "invalid",
        Ok(None) if committed.is_none() => "missing",
        Ok(_) if working != committed => "uncommitted",
        Ok(_) if delivery::contract(repo, &base, project).is_ok() => "ready",
        _ => "invalid",
    };
    let valid = status == "ready";
    let errors = result.as_ref().err().into_iter().collect::<Vec<_>>();
    let contract = result.as_ref().ok().and_then(Option::as_ref);
    let sha = working.as_deref().map(delivery::digest).unwrap_or_default();
    let template = json!({"version":1,"stack":{"name":"","root":"."},"architecture":{"domain":["src"],"tests":["tests"]},
        "definition_of_done":{"require":["Verify every selected requirement with behavior tests"],"forbid":[]},
        "slicing":{"requirements_per_run":1,"max_changed_files":8,"stop_on_no_change":true,"stop_after_repeated_blocker":2},
        "checks":{"candidate_only":[{"name":"Acceptance","argv":[],"timeout":600,"integrity":[{"path":"","sha256":""}]}]}});
    Json(json!({"project":id,"path":path,"base_sha":base,"status":status,"valid":valid,"errors":errors,"contract":contract,"sha256":sha,"template":template})).into_response()
}
async fn options(Params(id): Params<String>) -> Response {
    let v = match registry_for(&id).await {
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
    let Ok(sha) = crate::workflows::delivery::base_revision(checkout_path, branch) else {
        return fail(503, "base unavailable");
    };
    Json(json!({"base_ref":branch,"base_sha":sha,"default_run_in":"managed","options":[{"id":"managed","name":"Kata-managed worktree","directory":null}]})).into_response()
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
    if ready && laravel::db::query!("SELECT 1 AS ready").select().await.is_ok() {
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
