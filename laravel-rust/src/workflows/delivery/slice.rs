use super::*;
use std::collections::{BTreeMap, BTreeSet};

const MAX_SLICES: usize = 6;

fn path_within(path: &str, root: &str) -> bool {
    path == root || path.strip_prefix(root).is_some_and(|rest| rest.starts_with('/'))
}

fn owns(path: &str, allowed: &[Value]) -> bool {
    allowed
        .iter()
        .filter_map(Value::as_str)
        .any(|root| path_within(path, root))
}

fn string_list(value: &Value, max_items: usize, max_len: usize, allow_empty: bool) -> Result<Vec<String>> {
    let items = value.as_array().ok_or("Invalid slice plan")?;
    if (!allow_empty && items.is_empty()) || items.len() > max_items {
        return Err("Invalid slice plan");
    }
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        let text = item
            .as_str()
            .filter(|text| !text.trim().is_empty() && text.len() <= max_len)
            .ok_or("Invalid slice plan")?;
        out.push(text.trim().to_owned());
    }
    Ok(out)
}

fn normalize_path(text: &str) -> Result<String> {
    let path = text.trim().trim_end_matches('/');
    if path.is_empty()
        || path.len() > 200
        || !safe(path)
        || path.starts_with(".kata")
        || path.contains("openspec/changes")
        || path.contains(['*', '?', '[', ']', '{', '}'])
    {
        return Err("Invalid slice plan");
    }
    Ok(path.to_owned())
}

pub(super) fn order(slices: &[Value]) -> Result<Vec<String>> {
    let ids = slices
        .iter()
        .map(|slice| slice["id"].as_str().ok_or("Invalid slice plan").map(str::to_owned))
        .collect::<Result<Vec<_>>>()?;
    let mut indegree: BTreeMap<String, usize> = ids.iter().map(|id| (id.clone(), 0)).collect();
    let mut dependents: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for slice in slices {
        let id = slice["id"].as_str().unwrap_or_default().to_owned();
        for dependency in slice["depends_on"].as_array().into_iter().flatten() {
            let dependency = dependency.as_str().unwrap_or_default().to_owned();
            if !indegree.contains_key(&dependency) {
                return Err("Invalid slice dependency");
            }
            *indegree.get_mut(&id).unwrap() += 1;
            dependents.entry(dependency).or_default().push(id.clone());
        }
    }
    let mut ready: Vec<String> = ids.iter().filter(|id| indegree[*id] == 0).cloned().collect();
    let mut order = Vec::with_capacity(ids.len());
    while !ready.is_empty() {
        let id = ready.remove(0);
        order.push(id.clone());
        for dependent in dependents.get(&id).cloned().unwrap_or_default() {
            let degree = indegree.get_mut(&dependent).unwrap();
            *degree -= 1;
            if *degree == 0 {
                ready.push(dependent);
            }
        }
    }
    if order.len() != ids.len() {
        return Err("Slice dependency cycle");
    }
    Ok(order)
}

pub(super) fn validate(plan: &Value, project: &Value, spec: &Value) -> Result<Value> {
    let object = plan.as_object().ok_or("Invalid slice plan")?;
    if object
        .keys()
        .any(|key| !matches!(key.as_str(), "split" | "reason" | "slices" | "integration"))
    {
        return Err("Invalid slice plan");
    }
    let split = plan["split"].as_bool().ok_or("Invalid slice plan")?;
    let slices = plan["slices"]
        .as_array()
        .filter(|items| !items.is_empty())
        .ok_or("Invalid slice plan")?;
    if slices.len() > MAX_SLICES || (!split && slices.len() != 1) {
        return Err("Invalid slice plan");
    }
    if let Some(reason) = plan.get("reason").filter(|value| !value.is_null()) {
        if !reason.as_str().is_some_and(|value| value.len() <= 2000) {
            return Err("Invalid slice plan");
        }
    }
    let requirements = spec["acceptance"]
        .as_array()
        .ok_or("Invalid slice plan")?
        .iter()
        .enumerate()
        .map(|(index, _)| format!("R{}", index + 1))
        .collect::<BTreeSet<_>>();
    let project_paths = project["allowed_paths"].as_array().ok_or("Invalid slice plan")?;
    let mut ids = BTreeSet::new();
    let mut owned_paths: Vec<String> = Vec::new();
    let mut covered = BTreeSet::new();
    let mut normalized_slices = Vec::with_capacity(slices.len());
    for slice in slices {
        let object = slice.as_object().ok_or("Invalid slice plan")?;
        if object.keys().any(|key| {
            !matches!(
                key.as_str(),
                "id" | "title" | "goal" | "requirements" | "allowed_paths" | "acceptance" | "depends_on"
            )
        }) {
            return Err("Invalid slice plan");
        }
        let id = slice["id"]
            .as_str()
            .filter(|id| {
                (1..=32).contains(&id.len())
                    && id
                        .bytes()
                        .next()
                        .is_some_and(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit())
                    && id
                        .bytes()
                        .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || matches!(byte, b'-' | b'_'))
            })
            .ok_or("Invalid slice plan")?;
        if !ids.insert(id.to_owned()) {
            return Err("Duplicate slice id");
        }
        if !slice["title"]
            .as_str()
            .is_some_and(|value| !value.trim().is_empty() && value.len() <= 300)
            || !slice["goal"]
                .as_str()
                .is_some_and(|value| !value.trim().is_empty() && value.len() <= 2000)
        {
            return Err("Invalid slice plan");
        }
        let requirements_list = string_list(&slice["requirements"], 32, 16, false)?;
        for requirement in &requirements_list {
            if !requirements.contains(requirement) {
                return Err("Invalid slice plan");
            }
            covered.insert(requirement.clone());
        }
        let acceptance = string_list(&slice["acceptance"], 20, 500, false)?;
        let paths = string_list(&slice["allowed_paths"], 20, 200, false)?
            .iter()
            .map(|path| normalize_path(path))
            .collect::<Result<Vec<_>>>()?;
        for path in &paths {
            if !project_paths.iter().any(|root| {
                root.as_str()
                    .is_some_and(|root| root == "*" || path_within(path, root.trim_end_matches('/')))
            }) {
                return Err("Slice path outside project");
            }
            if owned_paths
                .iter()
                .any(|existing| path_within(path, existing) || path_within(existing, path))
            {
                return Err("Slice paths overlap");
            }
            owned_paths.push(path.clone());
        }
        let depends_on = slice
            .get("depends_on")
            .map_or(Ok(Vec::new()), |value| string_list(value, MAX_SLICES, 32, true))?;
        normalized_slices.push(json!({
            "id": id,
            "title": slice["title"],
            "goal": slice["goal"],
            "requirements": requirements_list,
            "allowed_paths": paths,
            "acceptance": acceptance,
            "depends_on": depends_on,
        }));
    }
    if covered != requirements {
        return Err("Uncovered requirement");
    }
    for slice in &normalized_slices {
        for dependency in slice["depends_on"].as_array().unwrap() {
            let dependency = dependency.as_str().unwrap_or_default();
            if dependency == slice["id"] || !ids.contains(dependency) {
                return Err("Invalid slice dependency");
            }
        }
        let mut unique = BTreeSet::new();
        if !slice["depends_on"]
            .as_array()
            .unwrap()
            .iter()
            .all(|dependency| unique.insert(dependency.as_str().unwrap_or_default().to_owned()))
        {
            return Err("Invalid slice dependency");
        }
    }
    order(&normalized_slices)?;
    if let Some(integration) = plan.get("integration").filter(|value| !value.is_null()) {
        let keys = integration.as_object().ok_or("Invalid slice plan")?;
        if keys
            .keys()
            .any(|key| !matches!(key.as_str(), "acceptance" | "verification"))
        {
            return Err("Invalid slice plan");
        }
        for key in ["acceptance", "verification"] {
            if let Some(value) = integration.get(key).filter(|value| !value.is_null()) {
                string_list(value, 20, 500, false)?;
            }
        }
    }
    Ok(json!({
        "split": split,
        "reason": plan.get("reason").cloned().unwrap_or(Value::Null),
        "slices": normalized_slices,
        "integration": plan.get("integration").cloned().unwrap_or(Value::Null),
    }))
}

fn dependency_set(slice: &Value, by_id: &BTreeMap<String, Value>) -> Result<BTreeSet<String>> {
    let mut seen = BTreeSet::new();
    let mut stack = slice["depends_on"]
        .as_array()
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter_map(|value| value.as_str().map(str::to_owned))
        .collect::<Vec<_>>();
    while let Some(id) = stack.pop() {
        if !seen.insert(id.clone()) {
            continue;
        }
        let dependency = by_id.get(&id).ok_or("Invalid slice dependency")?;
        for next in dependency["depends_on"].as_array().into_iter().flatten() {
            if let Some(next) = next.as_str() {
                stack.push(next.to_owned());
            }
        }
    }
    Ok(seen)
}

fn scratch_with_dependencies(repo: &Path, base: &str, patches: &[String]) -> Result<(Scratch, String)> {
    let scratch = Scratch::create(repo, base)?;
    for patch in patches {
        git(
            &scratch.0,
            &["apply", "--index", "--whitespace=nowarn", "-"],
            Some(patch),
        )?;
    }
    if !patches.is_empty() {
        git(&scratch.0, &["commit", "-qm", "Kata slice base"], None)?;
    }
    let sha = git(&scratch.0, &["rev-parse", "HEAD"], None)?.trim().to_owned();
    Ok((scratch, sha))
}

pub(super) fn execute(
    record: &mut Value,
    project: &Value,
    contract: &Value,
    repo: &Path,
    base: &str,
    runner: &Value,
    request: &Value,
    native: bool,
    live: &LiveActivity,
) -> Result<Value> {
    let plan = record["_slice_plan"].clone();
    let slices = plan["slices"].as_array().cloned().ok_or("Invalid slice plan")?;
    let order = order(&slices)?;
    let by_id = slices
        .iter()
        .map(|slice| {
            slice["id"]
                .as_str()
                .ok_or("Invalid slice plan")
                .map(|id| (id.to_owned(), slice.clone()))
        })
        .collect::<Result<BTreeMap<_, _>>>()?;
    let mut patches: BTreeMap<String, String> = BTreeMap::new();
    let mut results = Vec::new();
    for id in &order {
        let slice = by_id.get(id).ok_or("Invalid slice plan")?;
        let dependencies = dependency_set(slice, &by_id)?;
        let dependency_patches = order
            .iter()
            .filter(|other| dependencies.contains(*other))
            .filter_map(|other| patches.get(other).cloned())
            .collect::<Vec<_>>();
        let mut retry = false;
        let (patch, files) = loop {
            let mut slice_request = request.clone();
            slice_request["slice"] = slice.clone();
            if retry {
                slice_request["retry_reason"] = json!(
                    "The previous slice attempt failed. Stay inside the slice allowed_paths and produce a non-empty patch."
                );
            }
            let (scratch, scratch_base) = scratch_with_dependencies(repo, base, &dependency_patches)?;
            let mut reply = if native {
                run_native(runner, &scratch.0, &slice_request, live)
            } else {
                adapter(&runner["implement"], slice_request.clone())
            };
            if let Ok(reply) = &mut reply {
                note_reply_usage(record, reply);
            }
            let attempt = match reply {
                Ok(reply) => match text(&reply["patch"]) {
                    Ok(patch) if patch.is_empty() => Err("No changes or patch too large"),
                    Ok(patch) => {
                        let (check, check_base) = scratch_with_dependencies(repo, base, &dependency_patches)?;
                        match candidate(&check.0, &check_base, patch, project, contract) {
                            Ok((_sha, files)) => {
                                let allowed = slice["allowed_paths"].as_array().ok_or("Invalid slice plan")?;
                                if files
                                    .iter()
                                    .any(|file| !file["path"].as_str().is_some_and(|path| owns(path, allowed)))
                                {
                                    Err("Slice path violation")
                                } else {
                                    Ok((patch.to_owned(), files))
                                }
                            }
                            Err(error) => Err(error),
                        }
                    }
                    Err(error) => Err(error),
                },
                Err(error) => Err(error),
            };
            match attempt {
                Ok(result) => break result,
                Err(error)
                    if !retry
                        && matches!(
                            error,
                            "Invalid Pi verdict"
                                | "Invalid runner response"
                                | "No changes or patch too large"
                                | "Missing value"
                                | "Slice path violation"
                                | "Empty or oversized change"
                                | "Protected or disallowed change"
                        ) =>
                {
                    retry = true;
                    let _ = scratch_base;
                }
                Err(error) => {
                    results.push(json!({"id":id,"status":"failed","reason":error,"paths":slice["allowed_paths"]}));
                    record["slice_results"] = json!(results);
                    record["_diagnostic"] = json!({"category":"slice","slice":id,"reason":error,"results":results});
                    return Err("Slice failed");
                }
            }
        };
        patches.insert(id.clone(), patch);
        results.push(json!({
            "id": id,
            "status": "succeeded",
            "paths": slice["allowed_paths"],
            "depends_on": slice["depends_on"],
            "files": files,
        }));
    }
    let integration = Scratch::create(repo, base)?;
    let mut combined = String::new();
    for id in &order {
        let patch = patches.get(id).ok_or("Slice failed")?;
        git(
            &integration.0,
            &["apply", "--index", "--whitespace=nowarn", "-"],
            Some(patch),
        )?;
        combined.push_str(patch);
        if !combined.ends_with('\n') {
            combined.push('\n');
        }
    }
    record["_patch"] = json!(combined);
    record["slice_results"] = json!(results);
    Ok(json!(results))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input() -> (Value, Value) {
        (
            json!({"allowed_paths":["src","tests"]}),
            json!({"acceptance":["first","second"]}),
        )
    }

    fn plan(slices: Value) -> Value {
        json!({"split": slices.as_array().is_some_and(|items| items.len() > 1), "reason": "test", "slices": slices})
    }

    fn slice(id: &str, path: &str, requirement: &str, depends_on: Value) -> Value {
        json!({
            "id": id,
            "title": id,
            "goal": "Do the slice",
            "requirements": [requirement],
            "allowed_paths": [path],
            "acceptance": ["Works"],
            "depends_on": depends_on,
        })
    }

    #[test]
    fn slice_plan_validates_ownership_requirements_and_cycles() {
        let (project, spec) = input();
        let valid = plan(json!([
            slice("api", "src/api", "R1", json!([])),
            slice("ui", "src/ui", "R2", json!(["api"])),
        ]));
        assert!(validate(&valid, &project, &spec).is_ok());
        assert_eq!(order(valid["slices"].as_array().unwrap()).unwrap(), ["api", "ui"]);

        let overlap = plan(json!([
            slice("api", "src", "R1", json!([])),
            slice("ui", "src/ui", "R2", json!([])),
        ]));
        assert_eq!(validate(&overlap, &project, &spec), Err("Slice paths overlap"));
        let outside = plan(json!([
            slice("api", "cargo", "R1", json!([])),
            slice("ui", "src/ui", "R2", json!([])),
        ]));
        assert_eq!(validate(&outside, &project, &spec), Err("Slice path outside project"));
        let missing = plan(json!([
            slice("api", "src/api", "R1", json!([])),
            slice("ui", "src/ui", "R1", json!([])),
        ]));
        assert_eq!(validate(&missing, &project, &spec), Err("Uncovered requirement"));
        let cycle = plan(json!([
            slice("api", "src/api", "R1", json!(["ui"])),
            slice("ui", "src/ui", "R2", json!(["api"])),
        ]));
        assert_eq!(validate(&cycle, &project, &spec), Err("Slice dependency cycle"));
        let unknown = plan(json!([
            slice("api", "src/api", "R1", json!(["missing"])),
            slice("ui", "src/ui", "R2", json!([])),
        ]));
        assert_eq!(validate(&unknown, &project, &spec), Err("Invalid slice dependency"));
        let self_dependency = plan(json!([
            slice("api", "src/api", "R1", json!(["api"])),
            slice("ui", "src/ui", "R2", json!([])),
        ]));
        assert_eq!(
            validate(&self_dependency, &project, &spec),
            Err("Invalid slice dependency")
        );
    }

    #[test]
    fn slice_order_is_topological_and_preserves_original_order_when_ready() {
        let slices = vec![
            slice("c", "src/c", "R1", json!(["a"])),
            slice("a", "src/a", "R1", json!([])),
            slice("b", "src/b", "R2", json!([])),
        ];
        assert_eq!(order(&slices).unwrap(), ["a", "b", "c"]);
    }
}
