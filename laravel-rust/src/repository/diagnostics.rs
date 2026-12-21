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
}
