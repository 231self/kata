use super::*;

fn diagnose_text(text: &str) -> Value {
    let files = json!([{"path":"src/a.py"},{"path":"ui/a.tsx"},{"path":"ui/a.js"},{"path":"src/lib.rs"}]);
    summary(Some(1), false, [b"", text.as_bytes()], &files)
}

#[test]
fn ruff_text_concise_and_json_provide_the_same_evidence() {
    let text = "\x1b[31mI001\x1b[0m [*] Import block is un-sorted or un-formatted\n --> src/a.py:1:1\n  |\n1 | secret\nF811 Redefinition of unused `secret`\n  --> src/a.py:179:29\n";
    let concise = "src/a.py:1:1: I001 [*] secret\nsrc/a.py:179:29: F811 secret";
    let report = json!([
        {"filename":"/workspace/src/a.py","code":"I001","location":{"row":1,"column":1},"fix":{"edits":[{"content":"secret"}]}},
        {"filename":"src/a.py","code":"F811","location":{"row":179,"column":29},"message":"secret"}
    ]);
    let lines = format!("{}\n{}", report[0], report[1]);
    for log in [text, concise, &report.to_string(), &lines] {
        let d = diagnose_text(log);
        assert_eq!(d["category"], "code");
        assert_eq!(
            d["signals"],
            json!([
                {"tool":"ruff","code":"I001","kind":"unsorted_imports","location":{"path":"src/a.py","line":1,"column":1}},
                {"tool":"ruff","code":"F811","kind":"redefinition","location":{"path":"src/a.py","line":179,"column":29}}
            ])
        );
        assert_eq!(d["failures"], json!([]));
        assert!(!d.to_string().contains("secret"));
    }
}

#[test]
fn typescript_javascript_and_rust_diagnostics_keep_only_allowlisted_fields() {
    for (log, tool, code, path) in [
        (
            "\x1b[96mui/a.tsx\x1b[0m:3:4 - error TS2322: secret",
            "typescript",
            "TS2322",
            "ui/a.tsx",
        ),
        (
            "ui/a.tsx(3,4): error TS6133: secret",
            "typescript",
            "TS6133",
            "ui/a.tsx",
        ),
        (
            "/workspace/ui/a.js\n  3:4  error  secret  no-undef",
            "eslint",
            "no-undef",
            "ui/a.js",
        ),
        (
            r#"[{"filePath":"/workspace/ui/a.tsx","messages":[{"line":3,"column":4,"ruleId":"@typescript-eslint/no-unused-vars","severity":2,"message":"secret"}]}]"#,
            "eslint",
            "@typescript-eslint/no-unused-vars",
            "ui/a.tsx",
        ),
        (
            "ui/a.js:3:4: error eslint(no-unused-vars): secret",
            "oxlint",
            "no-unused-vars",
            "ui/a.js",
        ),
        (
            "error[E0308]: secret\n --> src/lib.rs:3:4",
            "rustc",
            "E0308",
            "src/lib.rs",
        ),
        ("src/lib.rs:3:4: error[E0382]: secret", "rustc", "E0382", "src/lib.rs"),
        (
            r#"{"reason":"compiler-message","message":{"level":"error","code":{"code":"clippy::needless_borrow"},"rendered":"secret","spans":[{"is_primary":false,"file_name":"secret"},{"is_primary":true,"file_name":"src/lib.rs","line_start":3,"column_start":4}]}}"#,
            "clippy",
            "clippy::needless_borrow",
            "src/lib.rs",
        ),
    ] {
        let d = diagnose_text(log);
        assert_eq!(d["category"], "code", "{tool}");
        let item = &d["signals"][0];
        assert_eq!(item["tool"], tool);
        assert_eq!(item["code"], code);
        assert_eq!(item["location"], json!({"path":path,"line":3,"column":4}));
        assert!(!d.to_string().contains("secret"));
    }
}

#[test]
fn formatters_and_pytest_do_not_invent_positions_or_retain_parameters() {
    for (line, tool) in [
        ("Diff in /workspace/src/lib.rs:18:", "rustfmt"),
        ("Would reformat: src/a.py", "ruff"),
        ("would reformat src/a.py", "black"),
        ("[warn] ui/a.js", "prettier"),
    ] {
        let d = diagnose_text(line);
        assert_eq!(d["signals"][0]["tool"], tool);
        assert!(d["signals"][0]["location"]["column"].is_null());
    }
    let d = diagnose_text("FAILED tests/unit/test_a.py::TestPreview::test_submit[secret] - private text");
    assert_eq!(
        d["failures"],
        json!([{"file":"tests/unit/test_a.py","test":"TestPreview::test_submit"}])
    );
}

#[test]
fn tool_output_is_bounded_and_cannot_override_infrastructure_or_success() {
    for raw in [
        "../src/a.py:1:1: F811 secret",
        "src/a.py:0:2: I001 secret",
        "src/a.py:1:10001: F401 secret",
        "unknown.py:1:1: F401 secret",
        "unknown.ts(3,4): error TS2322: secret",
        "not a location - error TS2322: secret",
        "ui/a.tsx:3:0 - error TS2322: secret",
        r#"[{"filename":"src/a.py","code":"F811","location":{"row":1,"column":2}}"#,
        "src/a.py:1:1: X123 secret",
        "I001 secret\nother line\n --> src/a.py:3:4",
        "ui/a.js\n  3:4 error secret arbitrary-rule",
        "error[E9999]: secret\n --> src/lib.rs:3:4",
        r#"[{"filePath":"ui/a.js","messages":[{"line":3,"column":4,"ruleId":"no-undef","severity":1}]}]"#,
        r#"{"level":"warning","code":{"code":"unused_variables"},"spans":[{"is_primary":true,"file_name":"src/lib.rs","line_start":1,"column_start":1}]}"#,
    ] {
        assert_eq!(diagnose_text(raw)["category"], "unclassified", "{raw}");
    }
    let log = (1..=10)
        .map(|i| format!("src/a.py:{i}:1: F401 secret\nsrc/a.py:{i}:1: F401 secret\n"))
        .collect::<String>();
    let d = diagnose_text(&log);
    assert_eq!(d["signals"].as_array().unwrap().len(), 4);
    assert_eq!(d["signals"][3]["location"]["line"], 4);
    let files = json!([{"path":"src/a.py"}]);
    for (code, timeout, category) in [
        (0, false, "passed"),
        (1, true, "timeout"),
        (125, false, "infrastructure"),
        (137, false, "interrupted"),
    ] {
        let result = summary(Some(code), timeout, [log.as_bytes(), b""], &files);
        assert_eq!(result["category"], category);
        assert_eq!(result["signals"], json!([]));
    }
}
