//! Normalize tool output without copying messages, snippets, fixes or arbitrary rule names.
use super::{add, plain, safe_path};
use serde_json::{Value, json};

fn rule(tool: &str, code: &str) -> Option<&'static str> {
    Some(match (tool, code) {
        ("ruff", "I001") => "unsorted_imports",
        ("ruff", "F811") => "redefinition",
        ("ruff", "F401") | ("rustc", "unused_imports") => "unused_import",
        ("ruff", "F821") | ("eslint" | "oxlint", "no-undef") => "unknown_name",
        ("ruff", "F841")
        | ("rustc", "unused_variables")
        | ("eslint" | "oxlint", "no-unused-vars" | "@typescript-eslint/no-unused-vars") => "unused_variable",
        ("ruff", "invalid-syntax" | "E999") | ("eslint", "parse-error") => "syntax",
        (
            "ruff",
            "E402" | "E501" | "E711" | "E712" | "E722" | "F403" | "F405" | "B006" | "B008" | "B904" | "UP035"
            | "RUF100",
        ) => "lint",
        (
            "eslint" | "oxlint",
            "eqeqeq"
            | "no-console"
            | "no-debugger"
            | "no-redeclare"
            | "no-var"
            | "prefer-const"
            | "react-hooks/rules-of-hooks"
            | "react-hooks/exhaustive-deps"
            | "@typescript-eslint/no-explicit-any"
            | "@typescript-eslint/no-floating-promises"
            | "@typescript-eslint/no-misused-promises"
            | "@typescript-eslint/no-unused-expressions"
            | "@typescript-eslint/consistent-type-imports",
        ) => "lint",
        (
            "clippy",
            "clippy::bool_comparison"
            | "clippy::needless_borrow"
            | "clippy::needless_return"
            | "clippy::collapsible_if"
            | "clippy::redundant_closure"
            | "clippy::unnecessary_map_or"
            | "clippy::unwrap_used"
            | "clippy::too_many_arguments"
            | "clippy::manual_map"
            | "clippy::unused_unit",
        ) => "lint",
        ("rustc", "dead_code" | "unused_mut" | "unreachable_code") => "lint",
        ("rustc", "E0308") => "type_mismatch",
        ("rustc", "E0382" | "E0499" | "E0502" | "E0505" | "E0507" | "E0597" | "E0716") => "ownership",
        ("rustc", "E0425" | "E0432" | "E0433") => "unknown_name",
        ("rustc", "E0277" | "E0282" | "E0599" | "E0609" | "E0061" | "E0063" | "E0106" | "E0283" | "E0412") => {
            "compile_error"
        }
        ("rustc", "error") => "compiler_error",
        _ => return None,
    })
}

fn candidate_path(path: &str, files: &Value) -> Option<String> {
    let path = safe_path(path.strip_prefix("./").unwrap_or(path))?;
    files.as_array()?.iter().any(|f| f["path"] == path).then_some(path)
}

pub(super) fn location(path: &str, row: u64, col: u64, files: &Value) -> Option<Value> {
    let path = candidate_path(path, files)?;
    if !(1..=100_000).contains(&row) || !(1..=10_000).contains(&col) {
        return None;
    }
    Some(json!({"path":path,"line":row,"column":col}))
}

fn coords(raw: &str) -> Option<(&str, u64, u64)> {
    let (rest, col) = raw.rsplit_once(':')?;
    let (path, row) = rest.rsplit_once(':')?;
    Some((path, row.parse().ok()?, col.parse().ok()?))
}

fn signal(tool: &str, code: &str, at: (&str, u64, u64), files: &Value) -> Option<Value> {
    let kind = rule(tool, code)?;
    let (path, row, col) = at;
    let valid_extension = match tool {
        "rustc" | "clippy" => path.ends_with(".rs"),
        "ruff" => path.ends_with(".py") || path.ends_with(".pyi"),
        "eslint" | "oxlint" => js_file(path),
        _ => false,
    };
    if !valid_extension {
        return None;
    }
    let location = location(path, row, col, files)?;
    Some(json!({"tool":tool,"code":code,"kind":kind,"location":location}))
}

fn rust_code(code: &str) -> &'static str {
    if code.starts_with("clippy::") {
        "clippy"
    } else {
        "rustc"
    }
}

fn json_entry(entry: &Value, files: &Value, signals: &mut Vec<Value>) {
    if let (Some(path), Some(messages)) = (entry["filePath"].as_str(), entry["messages"].as_array()) {
        for msg in messages {
            if signals.len() >= 4 {
                break;
            }
            if msg["severity"] != 2 {
                continue;
            }
            let code = if msg["fatal"] == true && msg["ruleId"].is_null() {
                "parse-error"
            } else {
                msg["ruleId"].as_str().unwrap_or("")
            };
            if let Some(item) = signal(
                "eslint",
                code,
                (
                    path,
                    msg["line"].as_u64().unwrap_or(0),
                    msg["column"].as_u64().unwrap_or(0),
                ),
                files,
            ) {
                add(signals, item, 4);
            }
        }
    } else if let (Some(path), Some(code)) = (entry["filename"].as_str(), entry["code"].as_str()) {
        let loc = &entry["location"];
        if let Some(item) = signal(
            "ruff",
            code,
            (
                path,
                loc["row"].as_u64().unwrap_or(0),
                loc["column"].as_u64().unwrap_or(0),
            ),
            files,
        ) {
            add(signals, item, 4);
        }
    } else {
        let msg = if entry["reason"] == "compiler-message" {
            &entry["message"]
        } else {
            entry
        };
        if msg["level"] != "error" {
            return;
        }
        if let Some(span) = msg["spans"]
            .as_array()
            .and_then(|v| v.iter().find(|s| s["is_primary"] == true))
        {
            let code = msg["code"]["code"].as_str().unwrap_or("error");
            let at = (
                span["file_name"].as_str().unwrap_or(""),
                span["line_start"].as_u64().unwrap_or(0),
                span["column_start"].as_u64().unwrap_or(0),
            );
            if let Some(item) = signal(rust_code(code), code, at, files) {
                add(signals, item, 4);
            }
        }
    }
}

fn rust_header(line: &str) -> Option<&str> {
    if line.starts_with("error: ") {
        return Some("error");
    }
    line.strip_prefix("error[")?.split_once("]: ").map(|(code, _)| code)
}

fn js_file(path: &str) -> bool {
    matches!(
        path.rsplit_once('.').map(|(_, ext)| ext),
        Some("js" | "jsx" | "ts" | "tsx" | "mjs" | "cjs" | "mts" | "cts" | "vue" | "svelte")
    )
}

fn single_line(line: &str, files: &Value) -> Option<Value> {
    for (prefix, tool) in [
        ("[warn] ", "prettier"),
        ("Would reformat: ", "ruff"),
        ("would reformat ", "black"),
        ("Diff in ", "rustfmt"),
    ] {
        if let Some(rest) = line.strip_prefix(prefix) {
            let (path, row) = if tool == "rustfmt" {
                let (path, row) = rest.strip_suffix(':')?.rsplit_once(':')?;
                (
                    path,
                    Some(row.parse::<u64>().ok().filter(|v| (1..=100_000).contains(v))?),
                )
            } else {
                (rest, None)
            };
            match tool {
                "prettier" if !js_file(path) => return None,
                "ruff" | "black" if !path.ends_with(".py") && !path.ends_with(".pyi") => return None,
                "rustfmt" if !path.ends_with(".rs") => return None,
                _ => (),
            }
            let mut at = json!({"path":candidate_path(path,files)?});
            if let Some(row) = row {
                at["line"] = json!(row);
            }
            return Some(json!({"tool":tool,"code":"format","kind":"formatting","location":at}));
        }
    }
    let (loc, detail) = line.split_once(": ")?;
    let at = coords(loc)?;
    if at.0.ends_with(".rs") {
        let code = rust_header(detail)?;
        return signal(rust_code(code), code, at, files);
    }
    if js_file(at.0) {
        let detail = detail
            .strip_prefix("error ")
            .or_else(|| detail.strip_prefix("warning "))?;
        let code = detail.strip_prefix("eslint(")?.split_once("): ")?.0;
        return signal("oxlint", code, at, files);
    }
    signal("ruff", detail.split_once(' ')?.0, at, files)
}

pub(super) fn collect(stream: &[u8], files: &Value, signals: &mut Vec<Value>) {
    if files.as_array().is_none_or(Vec::is_empty) {
        return;
    }
    if let Ok(entries) = serde_json::from_slice::<Vec<Value>>(stream) {
        for entry in entries {
            if signals.len() >= 4 {
                break;
            }
            json_entry(&entry, files, signals);
        }
        return;
    }
    let mut pending: Option<(&str, String)> = None;
    let mut eslint_path: Option<String> = None;
    for bytes in stream.split(|b| *b == b'\n') {
        if signals.len() >= 4 {
            break;
        }
        let Ok(raw) = std::str::from_utf8(bytes) else {
            pending = None;
            eslint_path = None;
            continue;
        };
        let cleaned = plain(raw);
        let line = cleaned.trim();
        if let Some((tool, code)) = pending.take()
            && let Some(at) = line.strip_prefix("--> ").and_then(coords)
            && let Some(item) = signal(tool, &code, at, files)
        {
            add(signals, item, 4);
            continue;
        }
        if !line.starts_with(|c: char| c.is_ascii_digit()) {
            eslint_path = None;
        }
        if line.starts_with('{')
            && let Ok(entry) = serde_json::from_str::<Value>(line)
        {
            json_entry(&entry, files, signals);
            continue;
        }
        if let Some(item) = single_line(line, files) {
            add(signals, item, 4);
        } else if let Some(code) = rust_header(line) {
            pending = Some((rust_code(code), code.to_owned()));
        } else if let Some((code, _)) = line.split_once(' ')
            && rule("ruff", code).is_some()
        {
            pending = Some(("ruff", code.to_owned()));
        } else if js_file(line) && !line.contains(char::is_whitespace) {
            eslint_path = Some(line.to_owned());
        } else if let Some(path) = eslint_path.as_deref() {
            let mut words = line.split_whitespace();
            if let Some((row, col)) = words.next().and_then(|v| v.split_once(':'))
                && words.next() == Some("error")
                && let (Ok(row), Ok(col), Some(code)) = (row.parse(), col.parse(), words.next_back())
            {
                if let Some(item) = signal("eslint", code, (path, row, col), files) {
                    add(signals, item, 4);
                }
            } else {
                eslint_path = None;
            }
        }
    }
}
