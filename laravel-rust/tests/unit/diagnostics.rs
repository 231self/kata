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
