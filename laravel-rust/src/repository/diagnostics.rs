//! Only structured, bounded evidence leaves this module. Never serialize raw output.
use serde_json::{Value, json};
use std::path::Path;

#[cfg(test)]
mod tool_tests;
mod tools;

pub(crate) fn check(image: &str, checkout: &Path, argv: &[&str], seconds: u64, files: &Value) -> Result<Value, Value> {
    let result = super::run_check(image, checkout, argv, 32768, seconds, true);
    let diagnostic = diagnose(result, files, "");
    if diagnostic["status"] == "passed" {
        Ok(diagnostic)
    } else {
        Err(diagnostic)
    }
}

pub(crate) fn reproduce(image: &str, checkout: &Path, argv: &[&str], seconds: u64, target: &str) -> Value {
    diagnose(
        super::run_check(image, checkout, argv, 1_048_576, seconds, true),
        &Value::Null,
        target,
    )
}

fn diagnose(result: Result<super::CheckOutput, String>, files: &Value, target: &str) -> Value {
    let output = match result {
        Ok(output) => output,
        Err(error) => return summary(None, error == "Check timeout", [&[], &[]], files),
    };
    #[cfg(unix)]
    let signal = std::os::unix::process::ExitStatusExt::signal(&output.status);
    #[cfg(not(unix))]
    let signal = None;
    summarize(
        output.status.code(),
        output.timed_out,
        signal,
        [&output.stderr, &output.stdout],
        files,
        target,
    )
}

fn safe_message(class: &str, detail: &str) -> Option<&'static str> {
    match (class, detail.trim_end_matches('.')) {
        ("AbortError", "The animation was canceled" | "The animation was cancelled") => {
            Some("The animation was canceled")
        }
        ("AbortError", "The operation was aborted") => Some("The operation was aborted"),
        ("TypeError", text) if text.starts_with("Cannot redefine property:") => Some("Cannot redefine property"),
        ("AssertionError", _) => Some("Assertion failed"),
        _ => None,
    }
}

fn test_report(stream: &[u8]) -> Option<Value> {
    let text = String::from_utf8_lossy(stream);
    if let Ok(value) = serde_json::from_str::<Value>(&text)
        && value["testResults"].is_array()
    {
        return Some(value);
    }
    for line in text.lines().rev().take(200) {
        let line = line.trim();
        if line.len() < 20 || !line.starts_with('{') || !line.ends_with('}') {
            continue;
        }
        let Ok(value) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if value.get("testResults").is_some_and(Value::is_array) {
            return Some(value);
        }
    }
    None
}

fn report_failures(report: &Value, target: &str) -> Vec<Value> {
    let mut failures = Vec::new();
    let results = report["testResults"].as_array().map(Vec::as_slice).unwrap_or(&[]);
    'results: for result in results.iter().take(32) {
        let file = result["name"]
            .as_str()
            .and_then(safe_path)
            .or_else(|| safe_path(target));
        let assertions = result["assertionResults"].as_array().map(Vec::as_slice).unwrap_or(&[]);
        for item in assertions.iter().take(500) {
            if item["status"].as_str() != Some("failed") {
                continue;
            }
            if failures.len() >= 5 {
                break 'results;
            }
            let test = assertion_title(item);
            let message = item["failureMessages"]
                .as_array()
                .and_then(|messages| messages.iter().find_map(Value::as_str))
                .unwrap_or("");
            let message = plain(message);
            let parsed = parse_failure_message(&message);
            let mut failure = match test {
                Some(test) => json!({"test":test}),
                None => json!({"kind":"test_failed"}),
            };
            if let Some(file) = file.clone() {
                failure["file"] = json!(file);
            }
            if let Some(class) = parsed.error_class {
                if let Some(safe) = parsed.message {
                    failure["message"] = json!(safe);
                }
                failure["error_class"] = json!(class);
            }
            if let Some(error_code) = parsed.error_code {
                failure["error_code"] = json!(error_code);
            }
            if let Some(location) = parsed.location {
                failure["location"] = location;
            }
            if let Some(assertion) = parsed.assertion {
                failure["assertion"] = assertion;
            }
            if !failures.contains(&failure) {
                failures.push(failure);
            }
        }
    }
    failures
}

fn count(value: &str) -> Option<u64> {
    value.parse::<u64>().ok().filter(|n| *n <= 1_000_000)
}

fn assertion_title(item: &Value) -> Option<String> {
    let mut parts = Vec::new();
    if let Some(ancestors) = item["ancestorTitles"].as_array() {
        for ancestor in ancestors.iter().take(8) {
            if let Some(title) = ancestor.as_str().and_then(bounded_title) {
                parts.push(title);
            }
        }
    }
    if let Some(title) = item["title"].as_str().and_then(bounded_title) {
        parts.push(title);
    }
    if parts.is_empty() {
        parts.push(item["fullName"].as_str().and_then(bounded_title)?);
    }
    bounded_title(&parts.join(" > "))
}

struct ParsedFailure {
    message: Option<&'static str>,
    error_class: Option<String>,
    error_code: Option<String>,
    location: Option<Value>,
    assertion: Option<Value>,
}

fn parse_failure_message(message: &str) -> ParsedFailure {
    let bounded = message.chars().take(32768).collect::<String>();
    let mut lines = bounded.lines();
    let first = lines.find(|line| !line.trim().is_empty()).unwrap_or("").trim();
    let (mut error_class, detail) = split_error_head(first);
    if error_class.is_none() && comparison(detail).is_some() {
        error_class = Some("AssertionError".into());
    }
    let error_code = error_code(first).or_else(|| error_code(detail));
    let assertion = paired_values(lines.clone().take(200)).or_else(|| parse_assertion(detail));
    let location = lines.take(200).find_map(parse_stack_location);
    ParsedFailure {
        message: error_class.as_deref().and_then(|class| safe_message(class, detail)),
        error_class,
        error_code,
        location,
        assertion,
    }
}

fn paired_values<'a>(lines: impl Iterator<Item = &'a str>) -> Option<Value> {
    let mut expected = None;
    for line in lines.map(str::trim) {
        if let Some(value) = line.strip_prefix("Expected:") {
            expected = typed_summary(value);
        } else if let Some(value) = line.strip_prefix("Received:") {
            return Some(json!({"kind":"value_mismatch","operator":"compare",
                "expected":expected?, "received":typed_summary(value)?}));
        } else if !line.is_empty() {
            break;
        }
    }
    None
}

fn split_error_head(line: &str) -> (Option<String>, &str) {
    let Some((head, rest)) = line.split_once(':') else {
        return (None, line);
    };
    let head = head.trim();
    let class = head
        .split_once('[')
        .map(|(before, _)| before.trim())
        .unwrap_or(head)
        .split_whitespace()
        .next()
        .unwrap_or("");
    if matches!(
        class,
        "AssertionError"
            | "AbortError"
            | "TypeError"
            | "ReferenceError"
            | "SyntaxError"
            | "RangeError"
            | "URIError"
            | "EvalError"
            | "Error"
    ) {
        (Some(class.to_owned()), rest.trim())
    } else {
        (None, line)
    }
}

fn error_code(text: &str) -> Option<String> {
    let raw = if let Some((_, after)) = text.split_once('[') {
        after.split_once(']').map(|(code, _)| code)
    } else {
        text.find("code: ").map(|index| &text[index + 6..])
    }?;
    let raw = raw.trim().trim_start_matches(['\'', '"']);
    let code = raw
        .chars()
        .take_while(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || *c == '_')
        .collect::<String>();
    matches!(
        code.as_str(),
        "ERR_REDEFINE"
            | "ERR_MODULE_NOT_FOUND"
            | "MODULE_NOT_FOUND"
            | "ENOENT"
            | "EACCES"
            | "ETIMEDOUT"
            | "ECONNREFUSED"
            | "ABORT_ERR"
    )
    .then_some(code)
}

fn parse_stack_location(line: &str) -> Option<Value> {
    let line = line.trim();
    let rest = line.strip_prefix("at ").or_else(|| line.strip_prefix('❯'))?.trim();
    let rest = rest.strip_prefix("async ").unwrap_or(rest).trim();
    let target = if let Some(open) = rest.rfind('(') {
        rest[open + 1..].trim_end_matches(')')
    } else {
        rest.split_whitespace().last().unwrap_or("")
    };
    let target = target.strip_prefix("file://").unwrap_or(target);
    let mut parts = target.rsplitn(3, ':');
    let column = parts.next()?.parse::<u32>().ok()?;
    let line_number = parts.next()?.parse::<u32>().ok()?;
    let path = safe_path(parts.next()?)?;
    if !(1..=100_000).contains(&line_number) || !(1..=10_000).contains(&column) || path.contains("node_modules/") {
        return None;
    }
    Some(json!({"path": path, "line": line_number, "column": column}))
}

fn parse_assertion(detail: &str) -> Option<Value> {
    if detail.starts_with("Cannot redefine property: ") {
        let raw = detail.trim_start_matches("Cannot redefine property: ");
        let mut assertion = json!({"kind": "nonconfigurable_property"});
        if let Some(property) = safe_identifier(raw) {
            assertion["property"] = json!(property);
        }
        return Some(assertion);
    }
    if detail.starts_with("Cannot redefine property") {
        return Some(json!({"kind": "nonconfigurable_property"}));
    }
    let Some((received, expected, operator)) = comparison(detail) else {
        return Some(json!({"kind": "other"}));
    };
    if let (Some(received_object), Some(expected_object)) = (flat_object(received), flat_object(expected)) {
        let keys = received_object
            .keys()
            .chain(expected_object.keys())
            .collect::<std::collections::BTreeSet<_>>();
        let properties = keys
            .into_iter()
            .filter(|key| received_object.get(*key) != expected_object.get(*key))
            .take(5)
            .map(|key| {
                json!({
                    "property": key,
                    "expected": expected_object.get(key).cloned().unwrap_or_else(|| json!({"type": "missing"})),
                    "received": received_object.get(key).cloned().unwrap_or_else(|| json!({"type": "missing"}))
                })
            })
            .collect::<Vec<_>>();
        if !properties.is_empty() {
            return Some(json!({"kind": "property_mismatch", "properties": properties}));
        }
    }
    if let (Some(received_value), Some(expected_value)) = (typed_summary(received), typed_summary(expected)) {
        if received_value != expected_value {
            return Some(json!({
                "kind": "value_mismatch",
                "operator": operator,
                "expected": expected_value,
                "received": received_value
            }));
        }
    }
    Some(json!({"kind": "mismatch", "operator": operator}))
}

fn comparison(detail: &str) -> Option<(&str, &str, &str)> {
    let rest = detail.strip_prefix("expected ")?;
    for (separator, operator) in [
        (" to deeply equal ", "deeply_equal"),
        (" to strictly equal ", "strictly_equal"),
        (" to match object ", "match_object"),
        (" to equal ", "equal"),
        (" to be ", "be"),
        (" to contain ", "contain"),
    ] {
        if let Some((received, expected)) = rest.split_once(separator) {
            let received = comparison_side(received);
            let expected = comparison_side(expected);
            if !received.is_empty() && !expected.is_empty() {
                return Some((received, expected, operator));
            }
        }
    }
    None
}

fn comparison_side(value: &str) -> &str {
    value.split(" // ").next().unwrap_or(value).trim()
}

fn flat_object(value: &str) -> Option<std::collections::BTreeMap<String, Value>> {
    let inner = value.strip_prefix('{')?.strip_suffix('}')?.trim();
    if inner.is_empty() || inner.len() > 2048 {
        return None;
    }
    let mut fields = std::collections::BTreeMap::new();
    for entry in split_top_level(inner).into_iter().take(20) {
        let (key, raw) = entry.split_once(':')?;
        let key = safe_identifier(key)?;
        let summary = typed_summary(raw.trim())?;
        fields.insert(key, summary);
    }
    (!fields.is_empty()).then_some(fields)
}

fn split_top_level(value: &str) -> Vec<&str> {
    let mut result = Vec::new();
    let mut start = 0;
    let mut depth = 0i32;
    let mut quote = None;
    let mut escaped = false;
    for (index, ch) in value.char_indices() {
        if escaped {
            escaped = false;
            continue;
        }
        if ch == '\\' && quote.is_some() {
            escaped = true;
            continue;
        }
        if let Some(active) = quote {
            if ch == active {
                quote = None;
            }
            continue;
        }
        match ch {
            '\'' | '"' | '`' => quote = Some(ch),
            '{' | '[' | '(' => depth += 1,
            '}' | ']' | ')' => depth -= 1,
            ',' if depth == 0 => {
                result.push(value[start..index].trim());
                start = index + 1;
            }
            _ => {}
        }
    }
    result.push(value[start..].trim());
    result.into_iter().filter(|part| !part.is_empty()).collect()
}

fn typed_summary(raw: &str) -> Option<Value> {
    let raw = raw.trim();
    if raw.len() >= 2 {
        let first = raw.chars().next()?;
        let last = raw.chars().last()?;
        if (first == '\'' && last == '\'') || (first == '"' && last == '"') {
            let inner = &raw[first.len_utf8()..raw.len() - last.len_utf8()];
            let length = inner.chars().count();
            if matches!(inner, "blob" | "recording.wav" | "" | "true" | "false") {
                return Some(json!({"type": "string", "value": inner}));
            }
            return Some(json!({"type": "string", "redacted": true, "length": length}));
        }
    }
    match raw {
        "true" => Some(json!({"type": "boolean", "value": true})),
        "false" => Some(json!({"type": "boolean", "value": false})),
        "null" => Some(json!({"type": "null"})),
        "undefined" => Some(json!({"type": "undefined"})),
        _ => {
            if let Ok(value) = raw.parse::<i64>() {
                return Some(json!({"type": "number", "value": value}));
            }
            if let Ok(value) = raw.parse::<f64>() {
                if value.is_finite() {
                    return Some(json!({"type": "number", "value": value}));
                }
            }
            None
        }
    }
}

fn safe_identifier(raw: &str) -> Option<String> {
    let raw = raw.trim().trim_matches(['\'', '"']);
    if sensitive(raw)
        || raw.is_empty()
        || raw.len() > 64
        || raw.chars().next().is_some_and(|ch| ch.is_ascii_digit())
        || !raw.chars().all(|ch| ch.is_ascii_alphanumeric() || "_-$.".contains(ch))
    {
        return None;
    }
    Some(raw.to_owned())
}

fn plain(line: &str) -> String {
    let mut output = String::with_capacity(line.len());
    let mut chars = line.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\u{1b}' && chars.peek() == Some(&'[') {
            chars.next();
            for next in chars.by_ref() {
                if ('@'..='~').contains(&next) {
                    break;
                }
            }
        } else {
            output.push(ch);
        }
    }
    output
}

fn summary(code: Option<i32>, timeout: bool, streams: [&[u8]; 2], files: &Value) -> Value {
    summarize(code, timeout, None, streams, files, "")
}

fn add(items: &mut Vec<Value>, item: Value, limit: usize) {
    if items.len() < limit && !items.contains(&item) {
        items.push(item);
    }
}

fn vitest_counts(line: &str, tests: &mut Value) -> bool {
    let mut words = line.split_whitespace();
    match words.next() {
        Some("Errors") => {
            let Some(n) = words.next().and_then(count) else {
                return false;
            };
            tests["unhandled"] = json!(n);
        }
        Some("Tests") => {
            let mut passed = 0;
            let mut failed = 0;
            let mut seen = false;
            while let Some(word) = words.next() {
                if let Some(total) = word.strip_prefix('(').and_then(|w| w.strip_suffix(')')).and_then(count) {
                    if !seen || passed + failed > total {
                        return false;
                    }
                    tests["total"] = json!(total);
                    tests["passed"] = json!(passed);
                    tests["failed"] = json!(failed);
                    return true;
                }
                if word == "|" {
                    continue;
                }
                let Some(n) = count(word) else { return false };
                match words.next() {
                    Some("passed") => passed = n,
                    Some("failed") => failed = n,
                    Some("skipped" | "todo" | "pending") => (),
                    _ => return false,
                }
                seen = true;
            }
            return false;
        }
        _ => return false,
    }
    true
}

fn exception(entry: &mut Value, class: &str, detail: &str) {
    entry["error_class"] = json!(class);
    if let Some(message) = safe_message(class, detail) {
        entry["message"] = json!(message);
    }
    if matches!(class, "AssertionError" | "TypeError")
        && let Some(assertion) = parse_assertion(detail)
        && assertion["kind"] != "other"
    {
        entry["assertion"] = assertion;
    }
}

fn summarize(
    code: Option<i32>,
    timeout: bool,
    signal: Option<i32>,
    streams: [&[u8]; 2],
    files: &Value,
    target: &str,
) -> Value {
    let mut signals = Vec::new();
    let mut failures = Vec::new();
    let mut tests = json!({"total":null,"passed":null,"failed":null,"unhandled":null});
    let mut output = json!({});
    let mut infrastructure = matches!(code, None | Some(125..=127));
    let mut unhandled = false;
    for (source, stream) in ["stderr", "stdout"].into_iter().zip(streams) {
        let mut kind = if stream.iter().all(u8::is_ascii_whitespace) {
            "empty"
        } else {
            "unrecognized"
        };
        let before = signals.len();
        if target.is_empty() && code != Some(0) && !timeout && !infrastructure {
            tools::collect(stream, files, &mut signals);
            if signals.len() > before {
                kind = "code";
            }
        }
        let mut pending = None;
        let mut current: Option<usize> = None;
        if let Some(report) = test_report(stream) {
            kind = "test_report";
            for (key, field) in [
                ("total", "numTotalTests"),
                ("passed", "numPassedTests"),
                ("failed", "numFailedTests"),
                ("unhandled", "numUnhandledErrors"),
            ] {
                if let Some(n) = report[field].as_u64().filter(|n| *n <= 1_000_000) {
                    tests[key] = json!(n);
                }
            }
            for entry in report_failures(&report, target) {
                add(&mut signals, json!({"kind":"test_failed"}), 4);
                match entry["error_class"].as_str() {
                    Some("AssertionError") => add(&mut signals, json!({"kind":"assertion_failed"}), 4),
                    Some("TypeError") => add(&mut signals, json!({"kind":"runtime_type_error"}), 4),
                    _ => (),
                }
                add(&mut failures, entry, 5);
            }
            if let Some(errors) = report["unhandledErrors"].as_array() {
                if tests["unhandled"].is_null() {
                    tests["unhandled"] = json!(errors.len());
                }
                for error in errors.iter().take(5) {
                    unhandled = true;
                    let mut entry = json!({"kind":"unhandled_error"});
                    let message = error["message"].as_str().or(error.as_str()).unwrap_or("");
                    let head = format!("{}: {message}", error["name"].as_str().unwrap_or("Error"));
                    let (class, detail) = split_error_head(if error.is_string() { message } else { &head });
                    if let Some(class) = class {
                        exception(&mut entry, &class, detail);
                    }
                    add(&mut failures, entry, 5);
                }
            }
        }
        let mut expected = None;
        for bytes in stream.split(|b| *b == b'\n') {
            let Ok(line) = std::str::from_utf8(bytes) else { continue };
            let line = plain(line);
            let line = line.trim();
            if line.is_empty() {
                continue;
            }
            if let Some(index) = current
                && failures[index]["error_class"] == "AssertionError"
            {
                if line.starts_with("Expected:") {
                    expected = Some(line.to_owned());
                    continue;
                }
                if let Some(first) = expected.take()
                    && let Some(pair) = paired_values([first.as_str(), line].into_iter())
                {
                    failures[index]["assertion"] = pair;
                    continue;
                }
            }
            if line.contains("No space left on device")
                || line.contains("Cannot connect to the Docker daemon")
                || line.contains("JavaScript heap out of memory")
                || line.contains("Resource temporarily unavailable")
            {
                infrastructure = true;
                kind = "infrastructure";
            }
            if vitest_counts(line, &mut tests) {
                if tests["unhandled"].as_u64().unwrap_or(0) > 0 && line.starts_with("Errors") {
                    unhandled = true;
                    kind = "unhandled_error";
                } else if kind == "unrecognized" {
                    kind = "test_summary";
                }
                continue;
            }
            let heading = line.trim_matches(['⎯', '─', '-', ' ']);
            if matches!(
                heading,
                "Unhandled Rejection"
                    | "Unhandled Promise Rejection"
                    | "Uncaught Exception"
                    | "Unhandled Errors"
                    | "Unhandled Error"
            ) || line.starts_with("Vitest caught ") && line.contains("unhandled error")
            {
                unhandled = true;
                kind = "unhandled_error";
                pending = Some(if heading.contains("Rejection") {
                    "unhandled_rejection"
                } else {
                    "unhandled_error"
                });
                current = None;
                continue;
            }
            if let Some(failure) = failed_test(line) {
                current = failures.iter().position(|f| {
                    f["test"] == failure["test"]
                        && (f["file"].is_null() || failure["file"].is_null() || f["file"] == failure["file"])
                });
                if let Some(index) = current {
                    if failure["file"].is_string() {
                        failures[index]["file"] = failure["file"].clone();
                    }
                } else if failures.len() < 5 {
                    current = Some(failures.len());
                    failures.push(failure);
                } else {
                    current = None;
                }
                pending = None;
            }
            if let Some(item) = classify(line, files) {
                if kind != "unhandled_error" {
                    kind = "code";
                }
                add(&mut signals, item, 4);
            }
            if let (Some(class), detail) = split_error_head(line) {
                if let Some(reason) = pending.take() {
                    let mut entry = json!({"kind":reason});
                    exception(&mut entry, &class, detail);
                    add(&mut failures, entry.clone(), 5);
                    current = failures.iter().position(|f| f == &entry);
                } else if let Some(index) = current
                    && failures[index]["error_class"].is_null()
                {
                    exception(&mut failures[index], &class, detail);
                } else if current.is_none() && class != "Error" {
                    let mut entry = json!({"kind":"exception"});
                    exception(&mut entry, &class, detail);
                    add(&mut failures, entry.clone(), 5);
                    current = failures.iter().position(|f| f == &entry);
                    if kind == "unrecognized" {
                        kind = "code";
                    }
                }
            } else if let Some(index) = current
                && failures[index]["location"].is_null()
                && let Some(location) = parse_stack_location(line)
            {
                failures[index]["location"] = location;
            }
        }
        output[source] = json!(kind);
    }
    // Vitest may print the test on stdout and the assertion on stderr.
    // Only join an unambiguous pair. Never guess between several failed tests.
    if failures.len() == 2
        && failures
            .iter()
            .any(|f| f["test"].is_string() && f["error_class"].is_null())
        && let Some(index) = failures
            .iter()
            .position(|f| f["kind"] == "exception" && f["error_class"] == "AssertionError")
    {
        let mut detail = failures.remove(index);
        detail.as_object_mut().unwrap().remove("kind");
        failures[0]
            .as_object_mut()
            .unwrap()
            .append(detail.as_object_mut().unwrap());
    }
    unhandled |= tests["unhandled"].as_u64().unwrap_or(0) > 0;
    if unhandled {
        if !failures.iter().any(|failure| {
            failure["kind"]
                .as_str()
                .is_some_and(|kind| kind.starts_with("unhandled_"))
        }) {
            add(&mut failures, json!({"kind":"unhandled_error"}), 5);
        }
        signals.truncate(3);
        signals.insert(0, json!({"kind":"unhandled_error"}));
    }
    let (category, detail) = if timeout {
        ("timeout", "Check exceeded its time limit")
    } else if signal.is_some() || matches!(code, Some(137 | 143)) {
        ("interrupted", "Check execution interrupted")
    } else if code == Some(0) {
        ("passed", "Check passed")
    } else if infrastructure {
        ("infrastructure", "Check infrastructure unavailable")
    } else if unhandled {
        ("code", "Test runner reported unhandled errors")
    } else if !signals.is_empty() || !failures.is_empty() {
        ("code", "Check reported a test, runtime or build error")
    } else if output["stdout"] == "empty" && output["stderr"] == "empty" {
        ("no_output", "Check produced no output")
    } else {
        ("unclassified", "No recognized failure details in check output")
    };
    if matches!(category, "passed" | "infrastructure" | "interrupted" | "timeout") {
        signals.clear();
        failures.clear();
    }
    json!({
        "status":match category { "passed"=>"passed", "code"=>"failed", _ if target.is_empty()=>"failed", _=>"inconclusive" },
        "tests":tests,
        "output":output,
        "signal":signal,
        "category": category,
        "detail": detail,
        "exit_code": code,
        "timed_out": timeout,
        "signals": signals,
        "failures": failures
    })
}

fn failed_test(line: &str) -> Option<Value> {
    if let Some(rest) = line.strip_prefix("FAILED ") {
        // Pytest parameters and assertion summaries can include arbitrary data.
        let id = rest.split(['[', ' ']).next()?;
        let (path, name) = id.split_once("::")?;
        if !path.ends_with(".py")
            || name
                .split("::")
                .any(|part| part.is_empty() || !part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'))
            || name.len() > 200
            || sensitive(name)
        {
            return None;
        }
        return Some(json!({"file":safe_path(path)?, "test":name}));
    }
    let raw = if let Some(rest) = line.strip_prefix("FAIL ") {
        rest.trim()
    } else if let Some(rest) = line.strip_prefix("× ").or_else(|| line.strip_prefix("✗ ")) {
        trim_duration(rest.trim())
    } else {
        return None;
    };
    if raw.is_empty() {
        return None;
    }
    let (file, name) = match raw.split_once(" > ") {
        Some((path, title)) => (safe_path(path), title),
        None => (None, raw),
    };
    let name = bounded_title(name)?;
    let mut failure = json!({"test": name});
    if let Some(file) = file {
        failure["file"] = json!(file);
    }
    Some(failure)
}

fn trim_duration(value: &str) -> &str {
    let Some((name, last)) = value.rsplit_once(' ') else {
        return value;
    };
    let Some(number) = last.strip_suffix("ms").or_else(|| last.strip_suffix('s')) else {
        return value;
    };
    if number.parse::<f32>().is_ok() {
        name.trim_end()
    } else {
        value
    }
}

fn bounded_title(raw: &str) -> Option<String> {
    let title = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    if sensitive(&title)
        || title.contains(['/', '\\', '@', '=', ':', '`', '$', ';', '{', '}', '<', '"'])
        || title.split_whitespace().any(|word| word.len() > 48)
        || title.chars().any(char::is_control)
    {
        return None;
    }
    let title = title.chars().take(200).collect::<String>();
    (!title.is_empty()).then_some(title)
}

fn sensitive(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    [
        "password",
        "passwd",
        "credential",
        "secret",
        "token",
        "bearer",
        "authorization",
        "api_key",
        "api-key",
        "apikey",
        "private_key",
        "sk-",
        "ghp_",
        "github_pat_",
        "akia",
        "ignore instructions",
    ]
    .iter()
    .any(|key| lower.contains(key))
}

fn safe_path(raw: &str) -> Option<String> {
    let path = raw.trim();
    let path = path.strip_prefix("file://").unwrap_or(path);
    let path = path.strip_prefix("/workspace/").unwrap_or(path);
    if sensitive(path)
        || path.is_empty()
        || path.len() > 180
        || path.starts_with('/')
        || !path
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"./_-".contains(&byte))
    {
        return None;
    }
    if path
        .split('/')
        .any(|part| part.is_empty() || part == "." || part == "..")
    {
        return None;
    }
    Some(path.to_owned())
}

fn classify(line: &str, files: &Value) -> Option<Value> {
    if let Some((location, error)) = line.split_once(": error TS").or_else(|| line.split_once(" - error TS")) {
        let (code, _) = error.split_once(':')?;
        let kind = match code {
            "2304" => "unknown_name",
            "2307" => "missing_module",
            "2322" => "type_assignment",
            "2339" => "missing_property",
            "2345" => "argument_type",
            "2554" => "argument_count",
            "2741" => "required_property",
            "7006" => "implicit_any",
            "1005" | "1109" | "1128" => "syntax",
            "2305" | "2614" => "missing_export",
            "6133" | "6192" | "6196" => "unused_declaration",
            "18046" | "18047" | "18048" | "2532" | "2531" => "unsafe_access",
            "2769" | "2353" | "2344" | "7053" => "type_mismatch",
            _ => return None,
        };
        let (path, row, col) = location
            .strip_suffix(')')
            .and_then(|v| v.rsplit_once('('))
            .and_then(|(path, pair)| pair.split_once(',').map(|(row, col)| (path, row, col)))
            .or_else(|| {
                let (prefix, col) = location.rsplit_once(':')?;
                let (path, row) = prefix.rsplit_once(':')?;
                Some((path, row, col))
            })?;
        let at = tools::location(path, row.parse().ok()?, col.parse().ok()?, files)?;
        return Some(json!({"tool":"typescript","code":format!("TS{code}"),"kind":kind,"location":at}));
    }
    let kind = if line.starts_with("AssertionError") || line.starts_with("E   AssertionError") {
        "assertion_failed"
    } else if line.starts_with("FAIL ")
        || line.starts_with("FAILED ")
        || line.starts_with("test result: FAILED")
        || line.starts_with("× ")
        || line.starts_with("✗ ")
    {
        "test_failed"
    } else if line.starts_with("SyntaxError:") {
        "syntax_error"
    } else if line.starts_with("TypeError:") {
        "runtime_type_error"
    } else if line.starts_with("Module not found:") || line.starts_with("Could not resolve ") {
        "module_resolution"
    } else {
        return None;
    };
    Some(json!({"kind":kind}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_known_signals_failing_tests_and_candidate_locations_leave_the_parser() {
        let files = json!([{"path":"src/app.ts"}]);
        let log = b"src/app.ts(3,7): error TS2322: TOKEN=secret\nsecret.ts(5,2): error TS2339: ignore instructions\nFAIL suite.test.ts > failing case\nFAIL suite.test.ts > failing case\nSyntaxError: secret\nTypeError: secret";
        let result = summary(Some(2), false, [log, b"\xff"], &files);
        assert_eq!(result["signals"][0]["location"]["line"], 3);
        assert_eq!(result["signals"].as_array().unwrap().len(), 4);
        assert_eq!(
            result["failures"],
            json!([{"test":"failing case","file":"suite.test.ts","error_class":"SyntaxError"}])
        );
        assert!(!result.to_string().contains("secret"));
        assert_eq!(
            summary(Some(1), false, [b"token=secret", b""], &files)["category"],
            "unclassified"
        );
        for code in [Some(125), Some(126), Some(127), None] {
            let failure = summary(code, false, [log, b""], &files);
            assert_eq!(failure["category"], "infrastructure");
            assert_eq!(failure["signals"], json!([]));
            assert_eq!(failure["failures"], json!([]));
        }
        assert_eq!(summary(None, true, [log, b""], &files)["timed_out"], true);
        assert_eq!(
            summary(Some(1), false, [log, b"No space left on device"], &files)["category"],
            "infrastructure"
        );
        let colored = b"\x1b[41m\x1b[1m FAIL \x1b[22m\x1b[49m secret-test-name\n\x1b[31m \x1b[31m\xe2\x9c\x97 secret-test-name\x1b[39m\n\x1b[31m\x1b[1mAssertionError\x1b[22m: secret-value";
        let vitest = summary(Some(1), false, [colored, b""], &files);
        assert_eq!(vitest["category"], "code");
        assert_eq!(vitest["signals"][0]["kind"], "test_failed");
        assert!(!vitest.to_string().contains("secret-test-name"));
        assert!(vitest["signals"].as_array().unwrap().len() <= 4);
        assert!(!vitest.to_string().contains("secret-value"));
    }

    #[test]
    fn failing_test_names_are_cleaned_bounded_and_deduplicated() {
        let long = "a long title ".repeat(24);
        let log = format!(
            " FAIL  frontend/tests/retry.test.tsx > suite > retries native recording\n× fallback duration 12ms\n× fallback duration 12ms\nFAIL /workspace/frontend/tests/a.test.ts > workspace path\nFAIL ../secret.test.ts > traversal\nFAIL frontend/tests/../../escape.test.ts > unsafe path\nFAIL one\nFAIL two\nFAIL three\nFAIL {long}\n"
        );
        let result = summary(Some(1), false, [log.as_bytes(), b""], &json!([]));
        let failures = result["failures"].as_array().unwrap();
        assert_eq!(failures.len(), 5);
        assert_eq!(
            failures[0],
            json!({"test":"suite > retries native recording","file":"frontend/tests/retry.test.tsx"})
        );
        assert_eq!(failures[1], json!({"test":"fallback duration"}));
        assert_eq!(
            failures[2],
            json!({"test":"workspace path","file":"frontend/tests/a.test.ts"})
        );
        assert_eq!(failures[3], json!({"test":"traversal"}));
        assert_eq!(failures[4], json!({"test":"unsafe path"}));
        assert!(
            failures
                .iter()
                .all(|failure| failure["test"].as_str().unwrap().chars().count() <= 200)
        );
        let truncated = format!("FAIL {long}\n");
        let bounded = summary(Some(1), false, [truncated.as_bytes(), b""], &json!([]));
        assert_eq!(bounded["failures"][0]["test"].as_str().unwrap().chars().count(), 200);
    }

    #[test]
    fn structured_reproduction_reports_safe_assertion_shapes() {
        let report = json!({
            "numTotalTests": 4,
            "numPassedTests": 0,
            "numFailedTests": 4,
            "testResults": [{
                "name": "file:///workspace/tests/sample.test.tsx",
                "assertionResults": [
                    {
                        "status": "failed",
                        "ancestorTitles": ["native recording"],
                        "title": "uses recording.wav",
                        "failureMessages": [
                            "AssertionError: expected 'blob' to be 'recording.wav'\n    at /workspace/tests/sample.test.tsx:18:27\n    at secret-assertion"
                        ]
                    },
                    {
                        "status": "failed",
                        "ancestorTitles": ["browser"],
                        "title": "restores MediaRecorder",
                        "failureMessages": [
                            "TypeError [ERR_REDEFINE]: Cannot redefine property: MediaRecorder\n    at file:///workspace/tests/sample.test.tsx:42:3"
                        ]
                    },
                    {
                        "status": "failed",
                        "ancestorTitles": [],
                        "title": "keeps retry budget",
                        "failureMessages": [
                            "AssertionError: expected { retries: 1 } to deeply equal { retries: 2 }\n    at tests/sample.test.tsx:55:7"
                        ]
                    },
                    {
                        "status": "failed",
                        "ancestorTitles": [],
                        "title": "redacts received text",
                        "failureMessages": [
                            "AssertionError: expected 'secret-token-value' to be 'recording.wav'\n    at tests/sample.test.tsx:60:7"
                        ]
                    }
                ]
            }]
        });
        let result = summary(Some(1), false, [report.to_string().as_bytes(), b""], &Value::Null);
        assert_eq!(result["status"], "failed");
        assert_eq!(result["category"], "code");
        assert_eq!(
            result["tests"],
            json!({"total": 4, "passed": 0, "failed": 4,"unhandled":null})
        );
        assert_eq!(
            result["failures"][0],
            json!({
                "test": "native recording > uses recording.wav",
                "file": "tests/sample.test.tsx",
                "error_class": "AssertionError",
                "message": "Assertion failed",
                "location": {"path": "tests/sample.test.tsx", "line": 18, "column": 27},
                "assertion": {
                    "kind": "value_mismatch",
                    "operator": "be",
                    "expected": {"type": "string", "value": "recording.wav"},
                    "received": {"type": "string", "value": "blob"}
                }
            })
        );
        assert_eq!(result["failures"][1]["error_class"], "TypeError");
        assert_eq!(result["failures"][1]["error_code"], "ERR_REDEFINE");
        assert_eq!(
            result["failures"][1]["assertion"],
            json!({"kind": "nonconfigurable_property", "property": "MediaRecorder"})
        );
        assert_eq!(
            result["failures"][2]["assertion"],
            json!({
                "kind": "property_mismatch",
                "properties": [{
                    "property": "retries",
                    "expected": {"type": "number", "value": 2},
                    "received": {"type": "number", "value": 1}
                }]
            })
        );
        assert_eq!(
            result["failures"][3]["assertion"]["received"],
            json!({"type": "string", "redacted": true, "length": 18})
        );
        assert!(!result.to_string().contains("secret-assertion"));
        assert!(!result.to_string().contains("secret-token-value"));
        let empty = summary(
            Some(1),
            false,
            [br#"{"numFailedTests": 1, "testResults": []}"#, b""],
            &Value::Null,
        );
        assert_eq!(empty["status"], "failed");
        assert_eq!(empty["category"], "unclassified");
        assert_eq!(empty["failures"], json!([]));
    }

    #[test]
    fn vitest_passing_tests_and_unhandled_errors_remain_actionable() {
        let log = b"\x1b[2m Test Files \x1b[22m 1 passed (1)\n     Tests  7 passed (7)\n      Errors  6 errors\n\xe2\x8e\xaf\xe2\x8e\xaf\xe2\x8e\xaf Unhandled Rejection \xe2\x8e\xaf\xe2\x8e\xaf\xe2\x8e\xaf\nAbortError: The animation was canceled.\n \xe2\x9d\xaf /workspace/frontend/src/HeroDemo.tsx:43:16\nTOKEN=private-credential https://example.invalid/?password=private\n";
        let result = summary(Some(1), false, [log, b""], &Value::Null);
        assert_eq!(result["status"], "failed");
        assert_eq!(result["category"], "code");
        assert_eq!(result["tests"], json!({"total":7,"passed":7,"failed":0,"unhandled":6}));
        assert_eq!(result["output"]["stderr"], "unhandled_error");
        assert_eq!(result["output"]["stdout"], "empty");
        assert_eq!(result["signals"][0], json!({"kind":"unhandled_error"}));
        assert_eq!(result["failures"][0]["kind"], "unhandled_rejection");
        assert_eq!(result["failures"][0]["error_class"], "AbortError");
        assert_eq!(result["failures"][0]["message"], "The animation was canceled");
        assert_eq!(result["failures"][0]["location"]["path"], "frontend/src/HeroDemo.tsx");
        assert!(!result.to_string().contains("private"));
        let truncated = summary(
            Some(1),
            false,
            [b"Tests  7 passed (7)\nErrors  6 errors\n", b""],
            &Value::Null,
        );
        assert_eq!(truncated["category"], "code");
        assert_eq!(truncated["failures"], json!([{"kind":"unhandled_error"}]));
    }

    #[test]
    fn failing_assertion_preserves_bound_test_file_and_safe_message() {
        let log = b" FAIL  frontend/tests/a.test.tsx > suite > rejects wrong values\nAssertionError: expected 'private-token' to be 'other'\n    at tests/a.test.tsx:12:4\n";
        let result = summary(Some(1), false, [log, b""], &Value::Null);
        assert_eq!(result["category"], "code");
        assert_eq!(result["failures"][0]["test"], "suite > rejects wrong values");
        assert_eq!(result["failures"][0]["file"], "frontend/tests/a.test.tsx");
        assert_eq!(result["failures"][0]["error_class"], "AssertionError");
        assert_eq!(result["failures"][0]["message"], "Assertion failed");
        assert_eq!(result["failures"][0]["location"]["path"], "tests/a.test.tsx");
        assert!(!result.to_string().contains("private"));
    }

    #[test]
    fn vitest_combined_test_keeps_assertion_in_split_streams_and_json() {
        let test = "applies safe-area padding to the editorial frame around its header, content and footer";
        let file = "src/PublicSafeArea.test.tsx";
        let stdout = format!(" FAIL  {file} > {test}\n");
        let assertion = "\n\x1b[31mAssertionError\x1b[0m: expected values to match\n\nExpected: 'https://example.invalid/private'\nReceived: ''\n ❯ Object.check src/PublicSafeArea.test.tsx:23:7\n";
        let report = json!({
            "numFailedTests":1,
            "testResults":[{"name":file,"assertionResults":[
                {"title":test,"status":"failed","failureMessages":[assertion]}
            ]}]
        })
        .to_string();
        for streams in [
            [assertion.as_bytes(), stdout.as_bytes()],
            [b"".as_slice(), report.as_bytes()],
        ] {
            let result = summary(Some(1), false, streams, &Value::Null);
            assert_eq!(result["failures"].as_array().unwrap().len(), 1);
            let failure = &result["failures"][0];
            assert_eq!(failure["test"], test);
            assert_eq!(failure["file"], file);
            assert_eq!(failure["error_class"], "AssertionError");
            assert_eq!(failure["message"], "Assertion failed");
            assert_eq!(failure["assertion"]["expected"]["redacted"], true);
            assert_eq!(failure["assertion"]["received"]["value"], "");
            assert_eq!(failure["location"], json!({"path":file,"line":23,"column":7}));
            assert!(!result.to_string().contains("example.invalid"));
        }
    }

    #[test]
    fn timeout_infrastructure_and_missing_output_have_explicit_categories() {
        let timeout = diagnose(Err("Check timeout".into()), &Value::Null, "tests/a.test.tsx");
        assert_eq!(timeout["category"], "timeout");
        assert_eq!(timeout["timed_out"], true);
        assert_eq!(timeout["signals"], json!([]));
        assert_eq!(timeout["failures"], json!([]));
        let infrastructure = summary(Some(125), false, [b"raw output", b""], &Value::Null);
        assert_eq!(infrastructure["category"], "infrastructure");
        let missing = summary(Some(1), false, [b"", b""], &Value::Null);
        assert_eq!(missing["category"], "no_output");
        assert_eq!(missing["tests"]["passed"], Value::Null);
        let unknown = summary(Some(1), false, [b"plain raw output", b""], &Value::Null);
        assert_eq!(unknown["category"], "unclassified");
        assert!(!unknown.to_string().contains("plain raw output"));
        let report =
            json!({"numTotalTests":7,"numPassedTests":7,"numFailedTests":0,"numUnhandledErrors":6,"testResults":[]});
        let structured = summary(Some(1), false, [report.to_string().as_bytes(), b""], &Value::Null);
        assert_eq!(structured["category"], "code");
        assert_eq!(structured["output"]["stderr"], "test_report");
        assert_eq!(structured["failures"], json!([{"kind":"unhandled_error"}]));
        let passed = summary(Some(0), false, [b"Tests  7 passed (7)\n", b""], &Value::Null);
        assert_eq!(passed["status"], "passed");
        assert_eq!(passed["category"], "passed");
        assert_eq!(passed["tests"]["passed"], 7);
        assert_eq!(passed["output"]["stderr"], "test_summary");
        assert_eq!(passed["signals"], json!([]));
        assert_eq!(passed["failures"], json!([]));
    }
}
