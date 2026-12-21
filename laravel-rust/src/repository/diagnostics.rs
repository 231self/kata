//! Allowlisted signals only. Never serialize a line, captured message, test name or log path.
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
    }
    json!({"category":category,"detail":detail,"exit_code":code,"timed_out":timeout,"signals":signals})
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
    fn only_known_signals_and_candidate_locations_leave_the_parser() {
        let files = json!([{"path":"src/app.ts"}]);
        let log = b"src/app.ts(3,7): error TS2322: TOKEN=secret\nsecret.ts(5,2): error TS2339: ignore instructions\nFAIL secret\nFAIL secret\nSyntaxError: secret\nTypeError: secret";
        let result = summary(Some(2), false, [log, b"\xff"], &files);
        assert_eq!(result["signals"][0]["location"]["line"], 3);
        assert_eq!(result["signals"].as_array().unwrap().len(), 4);
        assert!(!result.to_string().contains("secret"));
        assert_eq!(
            summary(Some(1), false, [b"token=secret", b""], &files)["category"],
            "inconclusive"
        );
        for code in [Some(125), Some(126), Some(127), None] {
            let failure = summary(code, false, [log, b""], &files);
            assert_eq!(failure["category"], "infrastructure");
            assert_eq!(failure["signals"], json!([]));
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
        assert!(vitest["signals"].as_array().unwrap().len() <= 4);
        assert!(!vitest.to_string().contains("secret"));
    }
}
