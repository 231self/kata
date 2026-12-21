//! Allowlisted signals and bounded failing-test names only. Never serialize raw lines, assertion values or stack traces.
use serde_json::{Value, json};
use std::path::Path;

pub(crate) fn check(image: &str, checkout: &Path, argv: &[&str], seconds: u64, files: &Value) -> Result<(), Value> {
    match super::run_check(image, checkout, argv, 32768, seconds, true) {
        Ok((status, _, _)) if status.success() => Ok(()),
        Ok((status, stdout, stderr)) => Err(summary(status.code(), false, [&stderr, &stdout], files)),
        Err(error) => Err(summary(None, error == "Check timeout", [&[], &[]], files)),
    }
}

pub(crate) fn reproduce(image: &str, checkout: &Path, argv: &[&str], seconds: u64, target: &str) -> Value {
    match super::run_check(image, checkout, argv, 1_048_576, seconds, true) {
        Ok((status, stdout, stderr)) => {
            if let Some(report) = test_report(&stdout).or_else(|| test_report(&stderr)) {
                report_summary(&report, status.code(), status.success(), target)
            } else {
                json!({
                    "status": "inconclusive",
                    "category": "inconclusive",
                    "detail": "Structured test report unavailable",
                    "exit_code": status.code(),
                    "timed_out": false,
                    "signals": [],
                    "failures": [],
                    "tests": null
                })
            }
        }
        Err(error) => {
            let timeout = error == "Check timeout";
            json!({
                "status": "inconclusive",
                "category": if timeout { "interrupted" } else { "infrastructure" },
                "detail": if timeout { "Reproduction execution interrupted" } else { "Reproduction infrastructure unavailable" },
                "exit_code": null,
                "timed_out": timeout,
                "signals": [],
                "failures": [],
                "tests": null
            })
        }
    }
}

fn test_report(stream: &[u8]) -> Option<Value> {
    let text = std::str::from_utf8(stream).ok()?;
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

fn report_summary(report: &Value, code: Option<i32>, success: bool, target: &str) -> Value {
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
            let Some(test) = assertion_title(item) else {
                continue;
            };
            let message = item["failureMessages"]
                .as_array()
                .and_then(|messages| messages.iter().find_map(Value::as_str))
                .unwrap_or("");
            let parsed = parse_failure_message(message);
            let mut failure = json!({"test": test});
            if let Some(file) = file.clone() {
                failure["file"] = json!(file);
            }
            if let Some(class) = parsed.error_class {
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
    let failed_count = report_count(report, "numFailedTests");
    let failed = !success || failed_count > 0 || !failures.is_empty();
    let status = if !failed {
        "passed"
    } else if failures.is_empty() {
        "inconclusive"
    } else {
        "failed"
    };
    let category = if status == "passed" {
        "passed"
    } else if status == "failed" {
        "code"
    } else {
        "inconclusive"
    };
    let mut signals = Vec::new();
    if status == "failed" {
        signals.push(json!({"kind": "test_failed"}));
        if failures
            .iter()
            .any(|failure| failure["error_class"] == "AssertionError")
        {
            signals.push(json!({"kind": "assertion_failed"}));
        }
        if failures.iter().any(|failure| failure["error_class"] == "TypeError") {
            signals.push(json!({"kind": "runtime_type_error"}));
        }
    }
    json!({
        "status": status,
        "category": category,
        "detail": match status {
            "passed" => "Targeted tests passed",
            "failed" => "Targeted tests failed",
            _ => "Structured test report had no usable failures",
        },
        "exit_code": code,
        "timed_out": false,
        "signals": signals,
        "failures": failures,
        "tests": {
            "total": report_count(report, "numTotalTests"),
            "passed": report_count(report, "numPassedTests"),
            "failed": failed_count
        }
    })
}

fn report_count(report: &Value, key: &str) -> u64 {
    report.get(key).and_then(Value::as_u64).unwrap_or(0).min(1_000_000)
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
    error_class: Option<String>,
    error_code: Option<String>,
    location: Option<Value>,
    assertion: Option<Value>,
}

fn parse_failure_message(message: &str) -> ParsedFailure {
    let bounded = message.chars().take(32768).collect::<String>();
    let mut lines = bounded.lines();
    let first = lines.next().unwrap_or("").trim();
    let (error_class, detail) = split_error_head(first);
    let error_code = error_code(first).or_else(|| error_code(detail));
    let assertion = parse_assertion(detail);
    let location = lines.take(200).find_map(parse_stack_location);
    ParsedFailure {
        error_class,
        error_code,
        location,
        assertion,
    }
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
    ((3..=40).contains(&code.len())).then_some(code)
}

fn parse_stack_location(line: &str) -> Option<Value> {
    let line = line.trim();
    let rest = line.strip_prefix("at ")?.trim();
    let rest = rest.strip_prefix("async ").unwrap_or(rest).trim();
    let target = if let Some(open) = rest.rfind('(') {
        rest[open + 1..].trim_end_matches(')')
    } else {
        rest.split_whitespace().next().unwrap_or("")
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
            let lower = inner.to_ascii_lowercase();
            let sensitive = [
                "secret",
                "token",
                "password",
                "passwd",
                "credential",
                "authorization",
                "bearer",
                "api_key",
                "apikey",
                "private_key",
            ]
            .iter()
            .any(|word| lower.contains(word));
            if !sensitive && length <= 64 && inner.chars().all(|ch| ch.is_ascii_graphic() || ch == ' ') {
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
    if raw.is_empty()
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
            output.push(' ');
        } else {
            output.push(ch);
        }
    }
    output
}

fn summary(code: Option<i32>, timeout: bool, streams: [&[u8]; 2], files: &Value) -> Value {
    let mut signals = Vec::new();
    let mut failures = Vec::new();
    let mut infrastructure = matches!(code, None | Some(125..=127 | 137 | 143));
    for stream in streams {
        for bytes in stream.split(|b| *b == b'\n') {
            let Ok(line) = std::str::from_utf8(bytes) else { continue };
            let line = plain(line);
            let line = line.trim();
            if line.contains("No space left on device")
                || line.contains("Cannot connect to the Docker daemon")
                || line.contains("JavaScript heap out of memory")
                || line.contains("Resource temporarily unavailable")
            {
                infrastructure = true;
            }
            if failures.len() < 5
                && let Some(failure) = failed_test(line)
                && !failures.contains(&failure)
            {
                failures.push(failure);
            }
            if signals.len() < 4
                && let Some(signal) = classify(line, files)
                && !signals.contains(&signal)
            {
                signals.push(signal);
            }
        }
    }
    let (category, detail) = if timeout || matches!(code, Some(137 | 143)) {
        ("interrupted", "Check execution interrupted")
    } else if infrastructure {
        ("infrastructure", "Check infrastructure unavailable")
    } else if signals.is_empty() {
        ("inconclusive", "Offline check failed")
    } else {
        ("code", "Offline check failed")
    };
    if infrastructure {
        signals.clear();
        failures.clear();
    }
    json!({
        "category": category,
        "detail": detail,
        "exit_code": code,
        "timed_out": timeout,
        "signals": signals,
        "failures": failures
    })
}

fn failed_test(line: &str) -> Option<Value> {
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
    let title = title.chars().take(200).collect::<String>();
    (!title.is_empty()).then_some(title)
}

fn safe_path(raw: &str) -> Option<String> {
    let path = raw.trim();
    let path = path.strip_prefix("file://").unwrap_or(path);
    let path = path.strip_prefix("/workspace/").unwrap_or(path);
    if path.is_empty()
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
    if let Some((location, error)) = line.split_once(": error TS") {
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
            "1005" => "syntax",
            _ => return None,
        };
        let mut signal = json!({"tool":"typescript","code":format!("TS{code}"),"kind":kind});
        if let Some((path, coords)) = location.strip_suffix(')')?.rsplit_once('(') {
            let path = path.strip_prefix("/workspace/").unwrap_or(path);
            if let Some(file) = files.as_array().into_iter().flatten().find(|f| f["path"] == path)
                && path.len() <= 180
                && path.bytes().all(|c| c.is_ascii_alphanumeric() || b"./_-".contains(&c))
                && let Some((row, col)) = coords.split_once(',')
                && let (Ok(row), Ok(col)) = (row.parse::<u32>(), col.parse::<u32>())
                && (1..=100000).contains(&row)
                && (1..=10000).contains(&col)
            {
                signal["location"] = json!({"path":file["path"],"line":row,"column":col});
            }
        }
        return Some(signal);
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
            json!([{"test":"failing case","file":"suite.test.ts"}])
        );
        assert!(!result.to_string().contains("secret"));
        assert_eq!(
            summary(Some(1), false, [b"token=secret", b""], &files)["category"],
            "inconclusive"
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
        assert_eq!(vitest["failures"], json!([{"test":"secret-test-name"}]));
        assert!(vitest["signals"].as_array().unwrap().len() <= 4);
        assert!(!vitest.to_string().contains("secret-value"));
    }

    #[test]
    fn failing_test_names_are_cleaned_bounded_and_deduplicated() {
        let long = "x".repeat(240);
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
        let result = report_summary(&report, Some(1), false, "tests/sample.test.tsx");
        assert_eq!(result["status"], "failed");
        assert_eq!(result["category"], "code");
        assert_eq!(result["tests"], json!({"total": 4, "passed": 0, "failed": 4}));
        assert_eq!(
            result["failures"][0],
            json!({
                "test": "native recording > uses recording.wav",
                "file": "tests/sample.test.tsx",
                "error_class": "AssertionError",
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
        let empty = report_summary(
            &json!({"numFailedTests": 1, "testResults": []}),
            Some(1),
            false,
            "tests/sample.test.tsx",
        );
        assert_eq!(empty["status"], "inconclusive");
        assert_eq!(empty["category"], "inconclusive");
        assert_eq!(empty["failures"], json!([]));
    }
}
