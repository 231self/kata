use laravel::prelude::*;
use laravel::routing::Params;
use serde::Serialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
};

use super::api::{fail, registry_for, valid_project_entry};

const MAX_ENTRIES: usize = 250;
const MAX_FILE_BYTES: u64 = 32_768;
const MAX_CHANGE_BYTES: usize = 131_072;
const MAX_CHANGE_REQUIREMENTS: usize = 250;
const MAX_PREVIEW_REQUIREMENTS: usize = 12;

#[derive(Clone, Serialize)]
struct Requirement {
    id: usize,
    path: String,
    operation: String,
    name: String,
    markdown: String,
}

fn slug(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 120
        && value
            .as_bytes()
            .first()
            .is_some_and(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

fn no_symlink_path(path: &Path) -> bool {
    let mut current = PathBuf::new();
    for component in path.components() {
        current.push(component);
        match fs::symlink_metadata(&current) {
            Ok(meta) if !meta.file_type().is_symlink() => {}
            _ => return false,
        }
    }
    true
}

async fn project_checkout(id: &str) -> Result<PathBuf, Response> {
    let registry = registry_for(id).await?;
    let Some(entry) = registry.get(id) else {
        return Err(fail(404, "project not found"));
    };
    if !valid_project_entry(entry) {
        return Err(fail(503, "invalid project"));
    }
    let checkout = PathBuf::from(entry["checkout"].as_str().unwrap_or_default());
    if !checkout.is_absolute()
        || !no_symlink_path(&checkout)
        || !fs::metadata(&checkout).map(|m| m.is_dir()).unwrap_or(false)
    {
        return Err(fail(503, "invalid checkout"));
    }
    Ok(checkout)
}

fn change_roots(checkout: &Path) -> Vec<(&'static str, PathBuf)> {
    ["openspec/changes", "docs/openspec/changes"]
        .into_iter()
        .map(|prefix| (prefix, checkout.join(prefix)))
        .collect()
}

pub async fn list(Params(id): Params<String>) -> Response {
    let checkout = match project_checkout(&id).await {
        Ok(value) => value,
        Err(response) => return response,
    };
    let mut names = BTreeSet::new();
    for (_, root) in change_roots(&checkout) {
        if !root.exists() {
            continue;
        }
        if !no_symlink_path(&root) || !fs::metadata(&root).map(|m| m.is_dir()).unwrap_or(false) {
            return fail(422, "invalid OpenSpec directory");
        }
        let Ok(entries) = fs::read_dir(&root) else {
            return fail(422, "could not read OpenSpec directory");
        };
        for (index, entry) in entries.enumerate() {
            if index >= MAX_ENTRIES {
                return fail(422, "too many OpenSpec entries");
            }
            let Ok(entry) = entry else {
                return fail(422, "could not read OpenSpec directory");
            };
            let name = entry.file_name().to_string_lossy().to_string();
            if name == "archive" || !slug(&name) {
                continue;
            }
            let Ok(meta) = fs::symlink_metadata(entry.path()) else {
                return fail(422, "invalid OpenSpec entry");
            };
            if meta.file_type().is_symlink() {
                return fail(422, "invalid OpenSpec entry");
            }
            if meta.is_dir() {
                names.insert(name);
            }
        }
    }
    Json(json!({"changes": names})).into_response()
}

fn heading(line: &str) -> Option<(usize, String)> {
    let bytes = line.as_bytes();
    let mut index = 0;
    while index < 3 && bytes.get(index) == Some(&b' ') {
        index += 1;
    }
    let start = index;
    while bytes.get(index) == Some(&b'#') {
        index += 1;
    }
    let level = index - start;
    if level == 0 || level > 6 || !matches!(bytes.get(index), Some(b' ' | b'\t')) {
        return None;
    }
    while matches!(bytes.get(index), Some(b' ' | b'\t')) {
        index += 1;
    }
    let mut title = line[index..].trim().to_string();
    loop {
        let trimmed = title.trim_end_matches('#');
        if trimmed.len() < title.len() && trimmed.chars().last().is_some_and(char::is_whitespace) {
            title = trimmed.trim_end().to_string();
        } else {
            break;
        }
    }
    Some((level, title))
}

fn fence_marker(line: &str) -> Option<(char, usize, String)> {
    let trimmed = line.trim_start_matches(' ');
    if line.len() - trimmed.len() > 3 {
        return None;
    }
    let marker = trimmed.chars().next()?;
    if marker != '`' && marker != '~' {
        return None;
    }
    let run = trimmed.chars().take_while(|c| *c == marker).count();
    if run < 3 {
        return None;
    }
    Some((marker, run, trimmed[run..].to_string()))
}

fn rename_line(line: &str) -> Option<(&'static str, String)> {
    let trimmed = line.trim();
    let rest = trimmed.strip_prefix("- ")?;
    let (direction, value) = if let Some(value) = rest.strip_prefix("FROM:") {
        ("FROM", value)
    } else if let Some(value) = rest.strip_prefix("TO:") {
        ("TO", value)
    } else {
        return None;
    };
    let value = value.trim().trim_matches('`').trim();
    let name = value.strip_prefix("### Requirement:")?.trim().to_string();
    Some((direction, name))
}

fn parse_requirements(text: &str, path: &str, standalone: bool) -> Vec<Requirement> {
    let fallback = if standalone { "EXISTING" } else { "" };
    let mut operation = fallback.to_string();
    let mut start: Option<usize> = None;
    let mut name = String::new();
    let mut fence: Option<(char, usize)> = None;
    let mut requirements = Vec::new();
    let lines: Vec<&str> = text.lines().collect();

    let push_block = |requirements: &mut Vec<Requirement>, operation: &str, name: &str, markdown: &str| {
        if !operation.is_empty() && operation != "RENAMED" && !name.is_empty() {
            requirements.push(Requirement {
                id: requirements.len() + 1,
                path: path.to_string(),
                operation: operation.to_string(),
                name: name.to_string(),
                markdown: markdown.trim().to_string(),
            });
        }
    };

    for (index, line) in lines.iter().enumerate() {
        if let Some((marker, run, suffix)) = fence_marker(line) {
            match fence {
                None => fence = Some((marker, run)),
                Some((open, open_run)) if open == marker && run >= open_run && suffix.trim().is_empty() => {
                    fence = None;
                }
                _ => {}
            }
            continue;
        }
        if fence.is_some() {
            continue;
        }
        if let Some((level, title)) = heading(line) {
            if level > 3 {
                continue;
            }
            if let Some(block_start) = start.take() {
                if operation != "RENAMED" {
                    push_block(
                        &mut requirements,
                        &operation,
                        &name,
                        &lines[block_start..index].join("\n"),
                    );
                }
            }
            if level <= 2 {
                let mut parts = title.splitn(2, ' ');
                let category = parts.next().unwrap_or_default().to_uppercase();
                let suffix = parts.next().unwrap_or_default();
                operation = if level == 2
                    && suffix.eq_ignore_ascii_case("requirements")
                    && matches!(category.as_str(), "ADDED" | "MODIFIED" | "REMOVED" | "RENAMED")
                {
                    category
                } else if level == 1 || title.eq_ignore_ascii_case("requirements") {
                    fallback.to_string()
                } else {
                    String::new()
                };
            } else if level == 3
                && !operation.is_empty()
                && operation != "RENAMED"
                && title.to_ascii_lowercase().starts_with("requirement:")
            {
                let extracted = title.split_once(':').map(|(_, value)| value.trim()).unwrap_or("");
                if !extracted.is_empty() {
                    name = extracted.to_string();
                    start = Some(index);
                }
            }
        } else if operation == "RENAMED" {
            if let Some((direction, value)) = rename_line(line) {
                if direction == "FROM" {
                    start = Some(index);
                    name = value;
                } else if let Some(block_start) = start.take() {
                    let combined = format!("{name} → {value}");
                    push_block(
                        &mut requirements,
                        "RENAMED",
                        &combined,
                        &lines[block_start..=index].join("\n"),
                    );
                }
            }
        }
    }
    if let Some(block_start) = start {
        if operation != "RENAMED" {
            push_block(&mut requirements, &operation, &name, &lines[block_start..].join("\n"));
        }
    }
    requirements
}

fn python_json_string(value: &str) -> String {
    let mut out = String::from("\"");
    for character in value.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if (c as u32) <= 0x7e => out.push(c),
            c => {
                let code = c as u32;
                if code <= 0xffff {
                    out.push_str(&format!("\\u{:04x}", code));
                } else {
                    let adjusted = code - 0x10000;
                    let high = 0xd800 + (adjusted >> 10);
                    let low = 0xdc00 + (adjusted & 0x3ff);
                    out.push_str(&format!("\\u{:04x}\\u{:04x}", high, low));
                }
            }
        }
    }
    out.push('"');
    out
}

fn requirement_json(requirement: &Requirement) -> String {
    format!(
        "{{\"id\": {}, \"path\": {}, \"operation\": {}, \"name\": {}, \"markdown\": {}}}",
        requirement.id,
        python_json_string(&requirement.path),
        python_json_string(&requirement.operation),
        python_json_string(&requirement.name),
        python_json_string(&requirement.markdown),
    )
}

fn digest(requirements: &[Requirement], source: Option<&str>) -> String {
    let list = format!(
        "[{}]",
        requirements.iter().map(requirement_json).collect::<Vec<_>>().join(", ")
    );
    let canonical = match source {
        Some(value) => format!("[{}, {}]", python_json_string(value), list),
        None => list,
    };
    let hash = Sha256::digest(canonical.as_bytes());
    let mut output = String::with_capacity(64);
    for byte in hash {
        output.push_str(&format!("{:02x}", byte));
    }
    output
}

fn read_change_under(root: &Path, change: &str) -> Result<Option<Vec<Requirement>>, Response> {
    if !root.exists() {
        return Ok(None);
    }
    if !no_symlink_path(root) || !fs::metadata(root).map(|m| m.is_dir()).unwrap_or(false) {
        return Err(fail(422, "invalid OpenSpec directory"));
    }
    let change_dir = root.join(change);
    let metadata = match fs::symlink_metadata(&change_dir) {
        Ok(meta) => meta,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(fail(422, "invalid change")),
    };
    if metadata.file_type().is_symlink() || !metadata.is_dir() || !no_symlink_path(&change_dir) {
        return Err(fail(422, "invalid change"));
    }
    let specs = change_dir.join("specs");
    let specs_meta = match fs::symlink_metadata(&specs) {
        Ok(meta) => meta,
        Err(_) => return Err(fail(422, "invalid specs")),
    };
    if specs_meta.file_type().is_symlink() || !specs_meta.is_dir() {
        return Err(fail(422, "invalid specs"));
    }
    let entries = fs::read_dir(&specs).map_err(|_| fail(422, "invalid specs"))?;
    let mut capability_names = Vec::new();
    for (index, entry) in entries.enumerate() {
        if index >= MAX_ENTRIES {
            return Err(fail(422, "too many OpenSpec entries"));
        }
        let entry = entry.map_err(|_| fail(422, "invalid specs"))?;
        let name = entry.file_name().to_string_lossy().to_string();
        if !slug(&name) {
            continue;
        }
        let meta = fs::symlink_metadata(entry.path()).map_err(|_| fail(422, "invalid specs"))?;
        if meta.file_type().is_symlink() || !meta.is_dir() {
            return Err(fail(422, "invalid specs"));
        }
        capability_names.push(name);
    }
    capability_names.sort();
    let mut requirements = Vec::new();
    let mut total_bytes = 0usize;
    for capability in capability_names {
        let directory = specs.join(&capability);
        let spec = directory.join("spec.md");
        let metadata = match fs::symlink_metadata(&spec) {
            Ok(meta) => meta,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
            Err(_) => return Err(fail(422, "invalid spec")),
        };
        if metadata.file_type().is_symlink() || !metadata.is_file() || metadata.len() > MAX_FILE_BYTES {
            return Err(fail(422, "invalid spec"));
        }
        let content = fs::read_to_string(&spec).map_err(|_| fail(422, "invalid spec"))?;
        total_bytes += content.len();
        if total_bytes > MAX_CHANGE_BYTES {
            return Err(fail(422, "OpenSpec change is too large"));
        }
        let parsed = parse_requirements(&content, &format!("specs/{capability}/spec.md"), false);
        for mut requirement in parsed {
            requirement.id = requirements.len() + 1;
            requirements.push(requirement);
        }
        if requirements.len() > MAX_CHANGE_REQUIREMENTS {
            return Err(fail(422, "too many requirements"));
        }
    }
    if requirements.is_empty() {
        return Err(fail(422, "no requirements found"));
    }
    Ok(Some(requirements))
}

fn snapshot(checkout: &Path, change: &str) -> Result<Value, Response> {
    if !slug(&change) || change == "archive" {
        return Err(fail(404, "change not found"));
    }
    if !checkout.is_absolute() || !no_symlink_path(checkout) || !checkout.is_dir() {
        return Err(fail(503, "invalid checkout"));
    }
    for prefix in ["openspec/changes", "docs/openspec/changes"] {
        let root = checkout.join(prefix);
        match read_change_under(&root, &change) {
            Ok(Some(requirements)) => {
                let source = format!("{prefix}/{change}");
                let digest = digest(&requirements, Some(&source));
                return Ok(json!({
                    "digest": digest,
                    "requirements": requirements,
                    "source": source,
                }));
            }
            Ok(None) => {}
            Err(response) => return Err(response),
        }
    }
    Err(fail(404, "change not found"))
}

pub async fn read(Params((id, change)): Params<(String, String)>) -> Response {
    project_checkout(&id)
        .await
        .and_then(|checkout| snapshot(&checkout, &change))
        .map(Json)
        .into_response()
}

fn selection_source(project: &Path, selection: &Value) -> Result<Value, Response> {
    let invalid = || fail(422, "Invalid OpenSpec selection");
    let change = selection["change"].as_str().ok_or_else(invalid)?;
    let data = if let Some(markdown) = selection["markdown"].as_str() {
        if change != "imported-spec" || markdown.len() > MAX_FILE_BYTES as usize {
            return Err(invalid());
        }
        let requirements = parse_requirements(markdown, "provided Markdown", true);
        if requirements.len() > MAX_PREVIEW_REQUIREMENTS {
            return Err(invalid());
        }
        json!({"digest":digest(&requirements,None),"requirements":requirements})
    } else {
        snapshot(project, change)?
    };
    if selection["digest"] != data["digest"] {
        return Err(fail(409, "OpenSpec changed. Refresh selection."));
    }
    Ok(data)
}

pub(crate) fn entire(project: &Path, selection: &Value) -> Result<Value, Response> {
    let data = selection_source(project, selection)?;
    let ids = data["requirements"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["id"].clone())
        .collect::<Vec<_>>();
    if ids.is_empty() || selection["requirements"] != json!(ids) {
        return Err(fail(422, "Supervisor requires every requirement in preview order"));
    }
    Ok(data)
}

pub(crate) fn selected(project: &Path, selection: &Value, limit: usize) -> Result<Value, Response> {
    let invalid = || fail(422, "Invalid OpenSpec selection");
    let data = selection_source(project, selection)?;
    let ids = selection["requirements"].as_array().ok_or_else(invalid)?;
    if ids.is_empty() || ids.len() > limit {
        return Err(invalid());
    }
    let mut seen = BTreeSet::new();
    let mut acceptance = vec![];
    let mut names = vec![];
    for id in ids {
        if !seen.insert(id.as_u64().ok_or_else(invalid)?) {
            return Err(invalid());
        }
        let item = data["requirements"]
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["id"] == *id)
            .ok_or_else(invalid)?;
        names.push(item["name"].as_str().ok_or_else(invalid)?);
        acceptance.push(&item["markdown"]);
    }
    Ok(json!({"title":names.join(", "), "brief":selection["change"], "acceptance":acceptance, "source":data["source"]}))
}

pub async fn preview(request: Request) -> Response {
    let Ok(value) = request.parse::<Value>() else {
        return fail(422, "invalid JSON");
    };
    let Some(object) = value.as_object() else {
        return fail(422, "invalid input");
    };
    if object.len() != 1 {
        return fail(422, "invalid input");
    }
    let Some(markdown) = object.get("markdown").and_then(Value::as_str) else {
        return fail(422, "invalid input");
    };
    if markdown.is_empty() || markdown.len() > MAX_FILE_BYTES as usize {
        return fail(422, "invalid markdown");
    }
    let requirements = parse_requirements(markdown, "provided Markdown", true);
    if requirements.is_empty() || requirements.len() > MAX_PREVIEW_REQUIREMENTS {
        return fail(422, "invalid requirements");
    }
    let digest = digest(&requirements, None);
    Json(json!({
        "digest": digest,
        "requirements": requirements,
        "source": Value::Null,
    }))
    .into_response()
}
