use super::delivery::{digest, replace};
use crate::routes::runs::{document, iso_now, new_id};
use laravel::{
    queue::Queueable,
    workflow::{Run, workflow},
};
use serde_json::{Value, json};
use std::io::Error;

#[derive(Queueable)]
pub struct Demo {
    pub id: String,
    pub start: usize,
}

#[workflow]
impl Demo {
    async fn handle(self, run: &Run) -> laravel::Result<()> {
        for index in self.start..=1000 {
            if !run.step(format!("demo-{index}"), advance(&self.id, index)).await? {
                break;
            }
        }
        Ok(())
    }
}

type Result<T> = std::result::Result<T, &'static str>;

pub(super) fn matches_condition(condition: &Value, outputs: &Value, output: &Value, depth: u8) -> Result<bool> {
    if depth > 8 {
        return Err("Condition nesting limit exceeded");
    }
    match condition["op"].as_str() {
        Some("eq") => {
            let path = condition["path"].as_str().ok_or("Missing path")?;
            let mut keys = path.split('.');
            let mut value = match keys.next() {
                Some("output") => output,
                Some("nodes") => outputs,
                _ => return Err("Unknown condition root"),
            };
            for key in keys {
                value = value.get(key).ok_or("Missing condition evidence")?;
            }
            Ok(value == condition.get("value").ok_or("Missing condition value")?)
        }
        Some("all" | "any") => {
            let all = condition["op"] == "all";
            let items = condition["conditions"]
                .as_array()
                .filter(|v| !v.is_empty())
                .ok_or("Missing conditions")?;
            for item in items {
                if matches_condition(item, outputs, output, depth + 1)? != all {
                    return Ok(!all);
                }
            }
            Ok(all)
        }
        _ => Err("Unsupported condition"),
    }
}

fn route(record: &mut Value, node: &str, output: &Value) -> Result<String> {
    let graph = &record["graph"];
    let edges = graph["edges"]
        .as_array()
        .ok_or("Missing edges")?
        .iter()
        .filter(|e| e["source"] == node);
    if graph["nodes"][node]["kind"] == "fork" {
        let branches = edges
            .map(|e| e["target"].as_str().ok_or("Invalid branch"))
            .collect::<Result<Vec<_>>>()?;
        if branches.len() != 2 || branches[0] == branches[1] || !record["_fork"].is_null() {
            return Err("Invalid fork");
        }
        let first = branches[0].to_owned();
        record["_fork"] = json!({"source":node,"next":branches[1],"join":graph["nodes"][node]["join"]});
        return Ok(first);
    }
    let mut fallback = None;
    let mut selected = None;
    for edge in edges {
        if edge["condition"].is_null() {
            if fallback.replace(edge).is_some() {
                return Err("Ambiguous fallback");
            }
        } else if matches_condition(&edge["condition"], &record["result"]["outputs"], output, 0)? {
            selected = Some(edge);
            break;
        }
    }
    let next = selected
        .or(fallback)
        .and_then(|e| e["target"].as_str())
        .ok_or("No matching edge")?
        .to_owned();
    if !record["_fork"].is_null() {
        if record["_fork"]["join"] != next {
            return Err("Branch did not reach its join");
        }
        if let Some(branch) = record["_fork"]["next"].as_str() {
            let branch = branch.to_owned();
            record["_fork"]["next"] = Value::Null;
            return Ok(branch);
        }
        record["_fork"] = Value::Null;
    }
    Ok(next)
}

fn action(r: &mut Value, node: &str) -> Result<Value> {
    let o = &r["result"]["outputs"];
    let candidate = &r["_demo"];
    let sha = digest(candidate.to_string());
    let output = match node {
        "requirements" => {
            json!({"iteration":o["telemetry"]["iteration"].as_u64().unwrap_or(0)+1,"max_items":o["telemetry"]["observed_max_items"].as_u64().unwrap_or(20)})
        }
        "design" => json!({"domain":o["revise_design"].is_object()}),
        "plan" => {
            json!({"domain":o["design"]["domain"],"round_up":o["revise_implementation"].is_object(),"metadata_only":o["revise_security"].is_object(),"max_items":o["requirements"]["max_items"]})
        }
        "develop" | "review" => json!({"join":r["graph"]["nodes"][node]["join"]}),
        "implement_application" => json!({"domain":o["plan"]["domain"],"round_up":o["plan"]["round_up"]}),
        "implement_configuration" => {
            json!({"max_items":o["plan"]["max_items"],"metadata_only":o["plan"]["metadata_only"]})
        }
        "develop_join" => json!({"application":o["implement_application"],"policy":o["implement_configuration"]}),
        "integrate" | "revise_implementation" | "revise_security" => {
            match node {
                "integrate" => r["_demo"] = o["develop_join"].clone(),
                "revise_implementation" => r["_demo"]["application"]["round_up"] = json!(true),
                _ => r["_demo"]["policy"]["metadata_only"] = json!(true),
            }
            r["candidate"] = json!(digest(r["_demo"].to_string()));
            json!({"commit_sha":r["candidate"]})
        }
        "test" => {
            let limit = o["requirements"]["max_items"].as_u64().ok_or("Missing requirement")?;
            let round = candidate["application"]["round_up"]
                .as_bool()
                .ok_or("Missing implementation")?;
            let passed = candidate["policy"]["max_items"] == limit
                && (1..=7).all(|size| {
                    (0..=limit).all(|items| {
                        let batches = items / size + u64::from(round && items % size != 0);
                        batches == items.div_ceil(size)
                    })
                });
            json!({"passed":passed,"commit_sha":sha,"max_items":limit})
        }
        "architecture_review" => json!({"commit_sha":sha,"passed":candidate["application"]["domain"]==true}),
        "security_review" => json!({"commit_sha":sha,"passed":candidate["policy"]["metadata_only"]==true}),
        "review_join" => json!({"architecture":o["architecture_review"],"security":o["security_review"]}),
        "revise_design" => json!({"replaces":sha,"layout":"domain-boundary"}),
        "package" => {
            for gate in ["test", "architecture_review", "security_review"] {
                if o[gate]["passed"] != true || o[gate]["commit_sha"] != sha {
                    return Err("Missing or stale demo evidence");
                }
            }
            json!({"commit_sha":sha,"iteration":o["requirements"]["iteration"],"manifest":candidate})
        }
        "approve" => json!({"candidate":sha}),
        "release" => {
            let approval = r["approvals"]
                .as_array()
                .and_then(|v| v.last())
                .ok_or("Missing approval")?;
            if approval["status"] != "approved"
                || approval["candidate"] != sha
                || o["package"]["commit_sha"] != sha
                || o["package"]["manifest"] != *candidate
            {
                return Err("Unapproved release");
            }
            json!({"approval_id":approval["id"],"manifest":o["package"],"commit_sha":sha})
        }
        "telemetry" => {
            let limit = candidate["policy"]["max_items"].as_u64().ok_or("Missing policy")?;
            let samples = [4, 11, 20, 40, 12];
            let above = samples.iter().filter(|&&n| n > limit).count();
            json!({"iteration":o["requirements"]["iteration"],"metric":"queue.max_items","observed_max_items":samples.iter().max(),"configured_max_items":limit,"above_limit_count":above,"follow_up":above>0,"source":"local-simulator"})
        }
        _ => return Err("Unknown demo action"),
    };
    Ok(output)
}

fn event(r: &mut Value, node: &str, kind: &str, data: Value) {
    let events = r["events"].as_array_mut().unwrap();
    events.push(json!({"id":events.len()+1,"node_id":node,"kind":kind,"data":data,"created_at":iso_now()}))
}

fn select(r: &mut Value, node: &str, next: &str) {
    let source = r["_fork"]["source"].as_str().unwrap_or(node).to_owned();
    if source != node && r["_fork"]["next"].is_null() {
        let join = r["_fork"]["join"].clone();
        event(r, node, "edge.selected", json!({"source":node,"target":join}));
    }
    event(r, &source, "edge.selected", json!({"source":source,"target":next}));
    r["_next"] = json!(next);
}

fn execute(r: &mut Value, node: &str, index: usize) -> Result<()> {
    let spec = r["graph"]["nodes"][node].clone();
    let visits = r["steps"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|s| s["node_id"] == node)
        .count();
    if index >= r["graph"]["max_steps"].as_u64().unwrap_or(0).min(1000) as usize
        || visits >= spec["max_visits"].as_u64().unwrap_or(1000) as usize
    {
        return Err("Demo budget exhausted");
    }
    let step = new_id();
    let artifact = new_id();
    r["status"] = json!("running");
    let output = if spec["kind"] == "terminal" {
        r["status"] = json!(if node == "done" && r["result"]["outputs"]["release"].is_object() {
            "succeeded"
        } else {
            "failed"
        });
        json!({"status":r["status"]})
    } else {
        action(r, node)?
    };
    r["result"]["outputs"][node] = output.clone();
    r["steps"]
        .as_array_mut()
        .unwrap()
        .push(json!({"id":step,"node_id":node,"status":"succeeded","output":output,"visit":visits}));
    r["step_count"] = json!(index + 1);
    r["artifacts"].as_array_mut().unwrap().push(json!({"id":artifact,"node_id":node,"step_id":step,"kind":node,"name":spec["label"],"data":output,"parent_ids":[],"created_at":iso_now()}));
    event(r, node, "node.completed", output.clone());
    if node == "approve" {
        let candidate = r["candidate"].clone();
        let package = r["artifacts"]
            .as_array()
            .unwrap()
            .iter()
            .rev()
            .find(|a| a["node_id"] == "package" && a["data"]["commit_sha"] == candidate)
            .ok_or("Missing package")?["id"]
            .clone();
        let deadline = crate::routes::runs::approval_deadline(&spec);
        r["approvals"].as_array_mut().unwrap().push(json!({"id":new_id(),"step_id":step,"node_id":node,"status":"pending","candidate":candidate,"artifact_ids":[package],"created_at":iso_now(),"expires_at":deadline}));
        r["status"] = json!("waiting_approval");
        event(r, node, "approval.requested", json!({}));
    } else if spec["kind"] != "terminal" {
        let next = route(r, node, &output)?;
        select(r, node, &next);
    }
    Ok(())
}

async fn advance(id: &str, index: usize) -> laravel::Result<bool> {
    let Some(before) = document(id).await.map_err(|_| Error::other("Cannot read demo"))? else {
        return Ok(false);
    };
    if !matches!(before["status"].as_str(), Some("queued" | "running")) {
        return Ok(false);
    }
    if before["step_count"].as_u64() != Some(index as u64) {
        return Ok(before["step_count"].as_u64().is_some_and(|n| n > index as u64));
    }
    let node = before["_next"].as_str().unwrap_or_default();
    let mut r = before.clone();
    event(&mut r, node, "node.started", json!({}));
    if let Err(error) = execute(&mut r, node, index) {
        r["status"] = json!("failed");
        r["error"] = json!(error);
        event(&mut r, node, "node.failed", json!({"error":error}));
    }
    if matches!(r["status"].as_str(), Some("failed" | "succeeded")) {
        let status = r["status"].clone();
        event(&mut r, node, "run.finished", json!({"status":status}));
    }
    r["updated_at"] = json!(iso_now());
    replace(&before, &r)
        .await
        .map_err(|_| Error::other("Demo write conflict"))?;
    Ok(r["status"] == "running")
}

pub fn resume(r: &mut Value, approved: bool) -> Result<()> {
    let output = json!({"approved":approved});
    let next = route(r, "approve", &output)?;
    if next != if approved { "release" } else { "rejected" } {
        return Err("Unsafe approval route");
    }
    r["result"]["outputs"]["approve"] = output.clone();
    select(r, "approve", &next);
    r["status"] = json!("queued");
    event(
        r,
        "approve",
        if approved {
            "approval.approved"
        } else {
            "approval.rejected"
        },
        output,
    );
    Ok(())
}
