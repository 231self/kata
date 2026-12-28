//! A human delegates one complete, ordered OpenSpec snapshot. Only this workflow
//! may accept its active child, and only through the ordinary verified local handoff.
use super::*;
use crate::routes::openspec;
use std::io::Error;

const GRANT: &str = "verified-local-commits";

pub async fn start(request: Request) -> Response {
    let Ok(mut body) = request.parse::<Value>() else {
        return fail(422, "Invalid supervisor request");
    };
    if body["authorization"] != GRANT
        || !body["openspec"].is_object()
        || body.get("spec").is_some()
        || body.get("handoff").is_some()
        || body.get("execution").is_some_and(|v| v != "files")
        || body["flow_id"] != "feature-bootstrap"
    {
        return fail(
            422,
            "Explicitly authorize verified local commits for a complete OpenSpec and the standard file-only flow",
        );
    }
    body["execution"] = json!("files");
    body["super_god_mode"] = json!(true);
    launch_feature(body, None, true).await
}

fn graph(plan: &[Value]) -> Value {
    let mut nodes = json!({});
    let mut edges = vec![];
    for (i, item) in plan.iter().enumerate() {
        let key = format!("requirement_{}", i + 1);
        nodes[&key] = json!({"id":key,"kind":"action","label":item["name"],"handler":"supervise_requirement",
            "params":{},"join":null,"max_visits":1,"max_attempts":1});
        if i > 0 {
            edges.push(
                json!({"source":format!("requirement_{i}"),"target":key,"label":"Verified commit","condition":null}),
            );
        }
    }
    json!({"name":"Spec Supervisor","id":"spec-supervisor","version":1,"entry":"requirement_1",
           "nodes":nodes,"edges":edges,"max_steps":plan.len(),"max_parallel_depth":1})
}

pub(super) async fn in_use(record: &Value) -> bool {
    let Some(owner) = record["supervisor_id"].as_str() else {
        return false;
    };
    match load(owner).await {
        Err(_) => true,
        Ok(Some(parent)) => parent["status"] == "running",
        _ => false,
    }
}

pub(crate) fn check_git_target(child: &Value, repo: &std::path::Path, expected: &str) -> Result<(), &'static str> {
    if child["_supervisor_target"] != delivery::git(repo, &["symbolic-ref", "--quiet", "HEAD"], None)?.trim()
        || delivery::git(repo, &["rev-parse", "HEAD"], None)?.trim() != expected
        || !delivery::git(repo, &["status", "--porcelain", "--untracked-files=all"], None)?.is_empty()
    {
        return Err("Supervisor destination changed during handoff");
    }
    Ok(())
}

fn destination(child: &Value) -> Result<String, &'static str> {
    let (project, _) = delivery::context(child)?;
    let repo = std::path::Path::new(project["checkout"].as_str().ok_or("Project unavailable")?);
    let branch = project["base_branch"].as_str().ok_or("Missing branch")?;
    if branch == "jj:@-" {
        let base = child["inputs"]["_sdlc_feature"]["base_sha"]
            .as_str()
            .ok_or("Missing verified base")?;
        delivery::jj::clean(repo, base)?;
        return Ok(branch.to_owned());
    }
    if repo.join(".jj").exists() {
        return Err("A jj workspace requires the jj:@- base");
    }
    let actual = delivery::git(repo, &["symbolic-ref", "--quiet", "HEAD"], None)
        .map_err(|_| "Supervisor requires a checked-out local branch")?;
    let actual = actual.trim();
    if !actual.starts_with("refs/heads/")
        || (branch != "HEAD" && branch != actual && Some(branch) != actual.strip_prefix("refs/heads/"))
    {
        return Err("Checkout is not on the registered local branch");
    }
    if !delivery::git(repo, &["status", "--porcelain", "--untracked-files=all"], None)?.is_empty() {
        return Err("Supervisor requires a clean local checkout");
    }
    Ok(actual.to_owned())
}

pub(super) async fn launch(mut template: Value, snapshot: Value) -> Response {
    template["_supervisor_target"] = match destination(&template) {
        Ok(target) => json!(target),
        Err(reason) => return fail(409, reason),
    };
    let _launch_lock = match handoff_lock() {
        Ok(lock) => lock,
        Err(e) => return e,
    };
    let input = &template["inputs"]["_sdlc_feature"];
    let project = &input["project"];
    let existing = match documents().await {
        Ok(v) => v,
        Err(e) => return e,
    };
    if existing.iter().any(|r| {
        r["mode"] == "supervisor"
            && r["inputs"]["_sdlc_feature"]["project"] == *project
            && matches!(r["status"].as_str(), Some("queued" | "running" | "stopping"))
    }) {
        return fail(409, "This project already has an active Supervisor");
    }
    let selection = &input["openspec_source"];
    let change = selection["change"].as_str().unwrap();
    let plan = snapshot["requirements"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| json!({"id":r["id"],"name":r["name"],"status":"queued"}))
        .collect::<Vec<_>>();
    let id = new_id();
    let now = iso_now();
    let mut parent = json!({
        "id":id,"mode":"supervisor","status":"queued","created_at":now,"updated_at":now,
        "run_title":format!("{}/{change}/supervisor/{id}",project.as_str().unwrap()),
        "graph_id":"spec-supervisor","graph_version":1,"graph_name":"Spec Supervisor","graph":graph(&plan),
        "step_count":0,"steps":[],"approvals":[],"feedback":[],"artifacts":[],"error":null,
        "inputs":template["inputs"],"_template":template,"base":input["base_sha"],
        "authorization":GRANT,"destination":template["_supervisor_target"],"plan":plan,"active_child":null,"handoff":null,
        "events":[{"id":1,"kind":"run.started","node_id":null,"step_id":null,"created_at":now,
            "data":{"authorization":GRANT,"digest":selection["digest"],"base":input["base_sha"],"count":plan.len()}}]
    });
    parent["inputs"]["_sdlc_feature"]["spec"] = json!({"title":change,"brief":change,
        "acceptance":snapshot["requirements"].as_array().unwrap().iter().map(|r|&r["markdown"]).collect::<Vec<_>>()});
    if let Err(response) = enqueue(&parent).await {
        return response;
    }
    (StatusCode::ACCEPTED, Json(json!({"id":id}))).into_response()
}

async fn load(id: &str) -> laravel::Result<Option<Value>> {
    document(id)
        .await
        .map_err(|_| Error::other("Supervisor run unavailable").into())
}

fn index(parent: &Value) -> usize {
    parent["steps"].as_array().unwrap().len()
}

fn event(parent: &mut Value, kind: &str, data: Value) {
    let node = format!("requirement_{}", index(parent) + 1);
    let now = iso_now();
    parent["updated_at"] = json!(now);
    let step = parent["active_child"].clone();
    let events = parent["events"].as_array_mut().unwrap();
    events.push(json!({"id":events.len()+1,"kind":kind,"node_id":node,"step_id":step,"created_at":now,"data":data}));
}

async fn persist(before: &Value, after: &Value) -> laravel::Result<()> {
    delivery::replace(before, after)
        .await
        .map_err(|_| Error::other("Supervisor state changed").into())
}

async fn blocked(before: &Value, mut parent: Value, message: &str) -> laravel::Result<()> {
    let i = index(&parent);
    parent["status"] = json!("failed");
    parent["plan"][i]["status"] = json!("failed");
    for item in parent["plan"].as_array_mut().unwrap().iter_mut().skip(i + 1) {
        item["status"] = json!("stopped");
    }
    parent["error"] = json!(message);
    event(&mut parent, "node.failed", json!({"reason":message}));
    parent["active_child"] = Value::Null;
    finish_event(&mut parent);
    persist(before, &parent).await
}

fn prepare(parent: &Value) -> Result<Value, &'static str> {
    let mut child = parent["_template"].clone();
    let i = index(parent);
    child["inputs"]["_sdlc_feature"]["base_sha"] = parent["base"].clone();
    if destination(&child)? != parent["destination"] {
        return Err("Supervisor destination changed");
    }
    let (project, _) = delivery::context(&child)?;
    let path = PathBuf::from(project["checkout"].as_str().ok_or("Project unavailable")?);
    let base = parent["base"].as_str().ok_or("Missing verified base")?;
    let contract = delivery::contract(&path, base, &project)?;
    let input = &mut child["inputs"]["_sdlc_feature"];
    let accepted = &parent["inputs"]["_sdlc_feature"]["spec"]["acceptance"]
        .as_array()
        .unwrap()[..i];
    input["supervision"] = json!({
        "position":i+1,"total":parent["plan"].as_array().unwrap().len(),
        "regression_requirements":accepted,
        "scope":"Only implement the current requirement. Preserve all earlier requirements; reject regressions in review."
    });
    input["openspec_source"]["requirements"] = json!([parent["plan"][i]["id"]]);
    input["spec"] = openspec::selected(
        &path,
        &input["openspec_source"],
        contract["slicing"]["requirements_per_run"].as_u64().unwrap_or_default() as usize,
    )
    .map_err(|_| "OpenSpec changed since handoff")?;
    if input["spec"]["acceptance"][0] != parent["inputs"]["_sdlc_feature"]["spec"]["acceptance"][i] {
        return Err("Requirement changed since handoff");
    }
    let id = new_id();
    let now = iso_now();
    child["id"] = json!(id);
    child["run_title"] = json!(format!(
        "{}/{}/feature/{id}",
        project["name"].as_str().unwrap_or("Project"),
        parent["plan"][i]["name"].as_str().unwrap()
    ));
    child["supervisor_id"] = parent["id"].clone();
    let mut chain = vec![parent["id"].clone()];
    chain.extend(
        parent["plan"]
            .as_array()
            .unwrap()
            .iter()
            .take(i)
            .map(|item| item["run_id"].clone()),
    );
    chain.push(json!(id));
    child["chain"] = json!(chain);
    child["lineage"] = json!({"kind":"supervisor","source_run":parent["id"]});
    child["created_at"] = json!(now);
    child["updated_at"] = json!(now);
    child["events"][0]["created_at"] = json!(now);
    child["events"][0]["data"] = json!({"supervisor":parent["id"],"requirement":parent["plan"][i]["id"]});
    Ok(child)
}

async fn send(before: &Value, mut parent: Value) -> laravel::Result<()> {
    let child = match prepare(&parent) {
        Ok(child) => child,
        Err(reason) => return blocked(before, parent, reason).await,
    };
    let i = index(&parent);
    parent["status"] = json!("running");
    parent["active_child"] = child["id"].clone();
    parent["plan"][i]["run_id"] = child["id"].clone();
    parent["plan"][i]["status"] = json!("running");
    parent["plan"][i]["base"] = parent["base"].clone();
    event(&mut parent, "node.started", json!({"feature":child["id"]}));
    delivery::save_recovery(before, &parent, &child).await
}

pub(crate) async fn dispatch(id: &str) -> laravel::Result<()> {
    if let Some(parent) = load(id).await?
        && parent["mode"] == "supervisor"
        && parent["status"] == "queued"
    {
        send(&parent, parent.clone()).await?;
    }
    Ok(())
}

fn owns(parent: &Value, child: &Value) -> bool {
    parent["mode"] == "supervisor"
        && parent["status"] == "running"
        && parent["authorization"] == GRANT
        && parent["id"] == child["supervisor_id"]
        && parent["active_child"] == child["id"]
        && parent["plan"][index(parent)]["run_id"] == child["id"]
}

// Called inside the same transaction as the bounded recovery child insert.
pub(crate) async fn transfer(old: &Value, next: &Value) -> laravel::Result<()> {
    let Some(parent) = load(old["supervisor_id"].as_str().unwrap()).await? else {
        return Err(Error::other("Missing Supervisor").into());
    };
    if !owns(&parent, old) || next["supervisor_id"] != parent["id"] || next["_recheck"] != old["candidate"] {
        return Err(Error::other("Invalid Supervisor recovery").into());
    }
    let mut updated = parent.clone();
    updated["active_child"] = next["id"].clone();
    updated["plan"][index(&parent)]["run_id"] = next["id"].clone();
    event(
        &mut updated,
        "supervisor.recheck",
        json!({"from":old["id"],"feature":next["id"]}),
    );
    persist(&parent, &updated).await
}

pub(super) async fn authorized(parent: &Value, child: &Value) -> bool {
    if !owns(parent, child)
        || !matches!(load(parent["id"].as_str().unwrap()).await,Ok(Some(current)) if current==*parent)
    {
        return false;
    }
    let Ok(expected) = prepare(parent) else { return false };
    let actual = &child["inputs"]["_sdlc_feature"];
    let wanted = &expected["inputs"]["_sdlc_feature"];
    child["mode"] == "feature"
        && child["_supervisor_target"] == parent["destination"]
        && child["_policy"] == expected["_policy"]
        && child["graph"] == expected["graph"]
        && actual["bugfix"].is_null()
        && [
            "project",
            "runner",
            "run_in",
            "execution",
            "node_models",
            "runner_timeout_seconds",
            "openspec_source",
            "supervision",
            "spec",
            "base_sha",
            "god_mode",
            "super_god_mode",
        ]
        .iter()
        .all(|&key| actual[key] == wanted[key])
}

pub(crate) async fn settle(id: &str) -> laravel::Result<()> {
    let Some(mut child) = load(id).await? else {
        return Ok(());
    };
    let Some(owner) = child["supervisor_id"].as_str().map(str::to_owned) else {
        return Ok(());
    };
    let Some(parent) = load(&owner).await? else {
        return Ok(());
    };
    if !owns(&parent, &child) {
        return Ok(());
    }
    let actor = format!("kata-supervisor:{owner}");
    if child["status"] == "waiting_approval" {
        let approval = child["approvals"].as_array().and_then(|items| {
            items
                .iter()
                .find(|a| a["status"] == "pending" && a["node_id"] == "outcome_review")
        });
        if let Some(key) = approval.and_then(|a| a["id"].as_str()) {
            let decision = json!({"approved":true,"actor":actor,"reason":"Verified candidate under delegated OpenSpec handoff","handoff":"commit"});
            let _ = decide(id.to_owned(), key.to_owned(), decision, Some(&parent)).await;
            child = load(id)
                .await?
                .ok_or_else(|| Error::other("Missing supervised outcome"))?;
        }
    }
    if child["status"] != "succeeded"
        || child["handoff"] != "commit"
        || !child["commit"].is_string()
        || !child["approvals"].as_array().is_some_and(|items| {
            items.iter().any(|a| {
                a["status"] == "approved"
                    && a["node_id"] == "outcome_review"
                    && a["candidate"] == child["candidate"]
                    && a["actor"] == actor
                    && a["handoff"] == "commit"
            })
        })
    {
        let reason = match child["status"].as_str() {
            Some("waiting_approval") => {
                "Verified handoff refused. Check the pinned spec, base, policy and destination."
            }
            Some("needs_decision" | "needs_human_input") => {
                "Unresolved scope or evidence. Inspect the requirement before a new handoff."
            }
            _ => "Feature stopped or failed. Inspect the linked run; no later requirements dispatched.",
        };
        if matches!(
            child["status"].as_str(),
            Some("waiting_approval" | "needs_decision" | "needs_human_input")
        ) {
            let _ = stop_run(id.to_owned()).await;
        }
        return blocked(&parent, parent.clone(), reason).await;
    }
    let mut updated = parent.clone();
    let i = index(&parent);
    let output = json!({"feature":id,"candidate":child["candidate"],"commit":child["commit"],"actor":actor});
    updated["plan"][i]["status"] = json!("succeeded");
    updated["plan"][i]["candidate"] = child["candidate"].clone();
    updated["plan"][i]["commit"] = child["commit"].clone();
    updated["base"] = child["commit"].clone();
    event(&mut updated, "node.completed", output.clone());
    updated["steps"]
        .as_array_mut()
        .unwrap()
        .push(json!({"id":id,"node_id":format!("requirement_{}",i+1),"status":"succeeded","visit":0,"output":output}));
    updated["step_count"] = json!(i + 1);
    updated["active_child"] = Value::Null;
    if i + 1 == parent["plan"].as_array().unwrap().len() {
        updated["status"] = json!("succeeded");
        updated["handoff"] = json!("commit");
        updated["commit"] = child["commit"].clone();
        finish_event(&mut updated);
        persist(&parent, &updated).await
    } else {
        send(&parent, updated).await
    }
}
