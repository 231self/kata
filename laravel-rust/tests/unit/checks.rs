use super::*;

#[test]
fn lint_blockers_follow_rule_and_file_not_line() {
    let failure = |code: &str, row: u64| {
        json!({"node":"checks","error":"Offline check failed",
            "diagnostic":{"check":"lint","failures":[],"signals":[{"tool":"ruff","code":code,
                "location":{"path":"src/a.py","line":row}}]}})
    };
    let prior = failure("I001", 1);
    assert!(same_blocker(&prior, &failure("I001", 12)));
    assert!(!same_blocker(&prior, &failure("F811", 1)));
}

#[test]
fn retrying_an_interrupted_repair_cannot_refresh_the_replay_budget() {
    let mut record = json!({
        "inputs":{"_sdlc_feature":{"super_god_mode":true}}, "candidate":"a",
        "_last_failure":{"node":"checks","diagnostic":{"category":"inconclusive","candidate":"a"}}
    });
    assert!(eligible(&record));
    record["_diagnostic_step"] = json!("interrupted");
    record["_active_step"] = json!({"id":"retry"});
    assert!(!eligible(&record));
    record["_diagnostic_step"] = Value::Null;
    record["candidate"] = json!("b");
    assert!(!eligible(&record));
    record["candidate"] = json!("a");
    record["_last_failure"]["node"] = json!("baseline");
    assert!(!eligible(&record));
}

#[test]
fn every_runner_failure_and_success_has_a_filled_evidence_shape() {
    let diagnostic = failure_evidence(
        Value::Null,
        "Runner failed or exceeded limits",
        "implement",
        &json!("abc"),
    );
    assert_eq!(diagnostic["status"], "failed");
    assert_eq!(diagnostic["category"], "runner");
    assert_eq!(diagnostic["candidate"], "abc");
    assert_eq!(
        diagnostic["tests"],
        json!({"total":null,"passed":null,"failed":null,"unhandled":null})
    );
    assert_eq!(diagnostic["output"], json!({}));
    assert_eq!(diagnostic["signals"], json!([]));
    assert_eq!(diagnostic["failures"], json!([]));
    let passed = evidence(
        json!({"status":"passed","category":"passed","tests":{"total":2,"passed":2,"failed":0,"unhandled":0},"output":{"stderr":"empty","stdout":"empty"},"signals":[],"failures":[]}),
        &json!({"name":"unit"}),
        0,
        "checks",
        "abc",
    );
    assert_eq!(passed["passed"], true);
    assert_eq!(passed["status"], "passed");
    assert_eq!(passed["category"], "passed");
    assert_eq!(passed["tests"]["passed"], 2);
}

#[test]
fn structured_failure_changes_reset_blockers_but_inconclusive_does_not() {
    let failure = |failures: Value| {
        json!({
            "node": "checks",
            "error": "Offline check failed",
            "diagnostic": {
                "check": "candidate",
                "failures": failures,
            }
        })
    };
    let reproduced = |failures: Value| {
        let mut value = failure(failures.clone());
        value["diagnostic"]["reproduction"] = json!({"status": "failed", "failures": failures});
        value
    };
    let assertion = |expected: &str, received: &str| {
        json!([{
            "test": "native recording > uses recording.wav",
            "file": "tests/structure.test.tsx",
            "error_class": "AssertionError",
            "assertion": {
                "kind": "value_mismatch",
                "expected": {"type": "string", "value": expected},
                "received": {"type": "string", "value": received}
            }
        }])
    };
    let first = reproduced(assertion("recording.wav", "blob"));
    assert!(same_blocker(&first, &first.clone()));
    assert!(!same_blocker(
        &first,
        &reproduced(assertion("recording.wav", "recording.wav"))
    ));
    let mut inconclusive = failure(json!([]));
    inconclusive["diagnostic"]["reproduction"] = json!({"status": "inconclusive", "failures": []});
    assert!(same_blocker(&first, &inconclusive));
    assert!(same_blocker(&first, &reproduced(assertion("recording.wav", "blob"))));
    let review = |candidate: &str| {
        json!({
            "node": "review_route",
            "error": "Review requested changes",
            "diagnostic": {"findings": ["Message incomplete"], "candidate": candidate, "status": "failed"}
        })
    };
    assert!(same_blocker(&review("one"), &review("two")));
    let mut changed = review("two");
    changed["diagnostic"]["findings"] = json!(["Different finding"]);
    assert!(!same_blocker(&review("one"), &changed));
}
