use super::*;

pub(super) const INSTRUCTION: &str = r#"Independently inspect the actual files and patch for the assigned focus. Check every acceptance criterion and recorded decision. If supervision.regression_requirements are supplied, also inspect the combined result for regressions against those earlier requirements. Do not waive a regression merely because a previous commit passed.
Return one complete JSON object without prose. Copy candidate and reviewer exactly from the task's candidate and node fields respectively. Use a boolean for passed.
On pass return "passed":true, "findings":[] and omit position.
On failure return "passed":false and findings containing 1 to 50 nonblank blocker strings, each at most 4096 UTF-8 bytes.
Only for a failing verdict blocked by an ambiguous requirement include a position object with criterion (e.g. AC-01, one-based), constraint (subject, when, direction), requested_outcome and evidence (repository-relative path, positive integer line, quote). Use lowercase-hyphenated subject and when, and direction "require" or "forbid". Keep subject, when, requested_outcome and quote nonblank and within 500 bytes each."#;

pub(super) fn parse(output: &[u8], allow_fence: bool) -> Result<Value> {
    let raw = std::str::from_utf8(output).map_err(|_| "Malformed review JSON")?.trim();
    let body = if allow_fence && let Some(rest) = raw.strip_prefix("```") {
        rest.strip_prefix("json")
            .unwrap_or(rest)
            .strip_suffix("```")
            .ok_or("Incomplete review JSON")?
            .trim()
    } else {
        raw
    };
    if body.is_empty() {
        return Err("Empty review response");
    }
    serde_json::from_str(body).map_err(|e| {
        if e.is_eof() {
            "Incomplete review JSON"
        } else {
            "Malformed review JSON"
        }
    })
}

// Only fixed application errors can enter the event, artifact or correction prompt.
fn classify(reason: &'static str) -> (&'static str, &'static str) {
    let code = match reason {
        "Missing review findings" => "missing_findings",
        "Review evidence: expected findings array" => "findings_type",
        "Review evidence: candidate mismatch" => "candidate_mismatch",
        "Review evidence: reviewer mismatch" => "reviewer_mismatch",
        "Review evidence: expected boolean passed" => "passed_type",
        "Review evidence: passing verdict has position" => "passing_position",
        "Review evidence: more than 50 findings" => "too_many_findings",
        "Review evidence: expected a finding string" => "finding_type",
        "Review evidence: blank finding" => "blank_finding",
        "Review evidence: finding exceeds 4096 bytes" => "finding_too_long",
        "Review evidence: passed must equal findings.is_empty()" => "inconsistent_verdict",
        "Review evidence: unexpected field" => "unexpected_field",
        "Invalid review position" => "invalid_position",
        "Missing Claude structured output" => "missing_structured_output",
        "Empty review response" => "empty",
        "Incomplete review JSON" => "incomplete_json",
        "Malformed review JSON" => "malformed_json",
        "Runner timeout" => return ("runner", "timeout"),
        "Runner exited unsuccessfully" => return ("runner", "exit"),
        "Runner output limit exceeded" => return ("runner", "output_limit"),
        "Claude review execution failed" => return ("runner", "execution"),
        _ => return ("runner", "unavailable"),
    };
    ("review_evidence", code)
}

pub(super) enum Retries {
    Standard,
    ExtraInStep,
}

pub(super) fn run(
    record: &mut Value,
    node: &str,
    mut request: Value,
    retries: Retries,
    mut invoke: impl FnMut(&mut Value, &Value) -> Result<Value>,
) -> Result<Value> {
    let limit = match retries {
        Retries::Standard => 2,
        Retries::ExtraInStep => 3,
    };
    for attempt in 1..=limit {
        let reason = match invoke(record, &request) {
            Ok(review) => return Ok(review),
            Err(reason) => reason,
        };
        let (category, code) = classify(reason);
        let evidence = category == "review_evidence";
        let retry = evidence && attempt < limit;
        // Claude already spends its extra God Mode attempt in this reserved step.
        let recheck = !retry
            && ((evidence && matches!(retries, Retries::Standard)) || matches!(code, "timeout" | "exit" | "execution"));
        let diagnostic = json!({"candidate":record["candidate"],"reviewer":node,"attempt":attempt,
            "reason":reason,"code":code,"category":category,"timed_out":code=="timeout","retry":retry,"recheck":recheck});
        let step = record["_active_step"]["id"].clone();
        let events = record["events"].as_array_mut().unwrap();
        let kind = if evidence {
            "review.invalid_evidence"
        } else {
            "review.runner_failed"
        };
        events.push(json!({"id":events.len()+1,"kind":kind,"node_id":node,"step_id":step,"data":diagnostic,"created_at":iso_now()}));
        if !retry {
            record["_diagnostic"] = diagnostic;
            return Err(reason);
        }
        request["retry_reason"] = json!(format!("{reason}. {INSTRUCTION}"));
    }
    unreachable!()
}

#[cfg(test)]
mod tests {
    use super::*;

    const NODE: &str = "maintainability";
    fn pass() -> Value {
        json!({"candidate":"abc","reviewer":NODE,"passed":true,"findings":[]})
    }

    fn record() -> Value {
        json!({"id":"parent","candidate":"abc","events":[],"_active_step":{"id":"step"},
            "inputs":{"_sdlc_feature":{"runner":"pi","project":"test","spec":{"title":"test"},"god_mode":true}}})
    }

    #[test]
    fn review_rules_and_boundaries() {
        let validate = |reply: &Value| validated_review(reply, "abc", NODE, 1);
        let mut missing = pass();
        missing.as_object_mut().unwrap().remove("findings");
        assert_eq!(classify(validate(&missing).unwrap_err()).1, "missing_findings");
        for (field, value, code) in [
            ("candidate", json!("secret"), "candidate_mismatch"),
            ("reviewer", json!("acceptance"), "reviewer_mismatch"),
            ("passed", json!("true"), "passed_type"),
            ("position", json!({}), "passing_position"),
            ("findings", json!("secret"), "findings_type"),
            ("findings", json!(vec!["x"; 51]), "too_many_findings"),
            ("findings", json!([{}]), "finding_type"),
            ("findings", json!(["  "]), "blank_finding"),
            ("findings", json!(["é".repeat(2049)]), "finding_too_long"),
            ("findings", json!(["blocker"]), "inconsistent_verdict"),
            ("passed", json!(false), "inconsistent_verdict"),
        ] {
            let mut reply = pass();
            reply[field] = value;
            assert_eq!(classify(validate(&reply).unwrap_err()), ("review_evidence", code));
        }
        let mut blocked = pass();
        blocked["passed"] = json!(false);
        blocked["findings"] = json!(vec!["é".repeat(2048); 50]);
        assert_eq!(validate(&blocked).unwrap()["passed"], false);
        blocked["position"] = json!({"criterion":"AC-99"});
        assert_eq!(classify(validate(&blocked).unwrap_err()).1, "invalid_position");
    }

    #[test]
    fn review_parse_and_process_errors_are_distinct() {
        for (bytes, code) in [
            (b" \n".as_slice(), "empty"),
            (b"{\"passed\":", "incomplete_json"),
            (b"```json\n{}", "incomplete_json"),
            (b"not JSON", "malformed_json"),
            (b"{} {}", "malformed_json"),
            (b"\xff", "malformed_json"),
        ] {
            assert_eq!(classify(parse(bytes, true).unwrap_err()).1, code);
        }
        assert_eq!(parse(b"```json\n{}\n```", true), Ok(json!({})));
        assert!(parse(b"```json\n{}\n```", false).is_err());
        for (status, code) in [(124, "timeout"), (1, "exit")] {
            let mut command = Command::new("sh");
            command.args(["-c", &format!("exit {status}")]);
            let mut record = record();
            let error = bounded(command, vec![]).unwrap_err();
            assert_eq!(
                run(&mut record, NODE, json!({}), Retries::Standard, |_, _| Err(error)),
                Err(error)
            );
            assert_eq!(record["events"].as_array().unwrap().len(), 1);
            assert_eq!(record["_diagnostic"]["code"], code);
            assert_eq!(record["_diagnostic"]["timed_out"], status == 124);
            assert_eq!(record["_diagnostic"]["recheck"], true);
        }
    }

    #[test]
    fn review_retry_is_specific_bounded_and_contains_no_rejected_content() {
        for corrected in [false, true] {
            let mut record = record();
            let mut calls = 0;
            let result = run(
                &mut record,
                NODE,
                json!({"patch":"secret-source"}),
                Retries::Standard,
                |_, req| {
                    calls += 1;
                    if calls == 2 {
                        let reason = req["retry_reason"].as_str().unwrap();
                        assert!(reason.contains("passing verdict has position"));
                        assert!(reason.contains("omit position") && reason.contains("4096"));
                        assert!(!reason.contains("secret"));
                        if corrected {
                            return validated_review(&pass(), "abc", NODE, 1);
                        }
                    }
                    let mut bad = pass();
                    bad["position"] = json!({"quote":"secret-output"});
                    validated_review(&bad, "abc", NODE, 1)
                },
            );
            assert_eq!(calls, 2);
            assert_eq!(result.is_ok(), corrected);
            assert!(!record.to_string().contains("secret"));
            let first = &record["events"][0];
            assert_eq!(first["kind"], "review.invalid_evidence");
            assert_eq!(first["data"]["retry"], true);
            assert_eq!(first["data"]["attempt"], 1);
            assert_eq!(first["step_id"], "step");
            if corrected {
                assert!(record.get("_diagnostic").is_none());
            } else {
                let d = &record["_diagnostic"];
                assert_eq!(d, &record["events"][1]["data"]);
                assert_eq!(d["code"], "passing_position");
                assert_eq!(d["attempt"], 2);
                assert_eq!(d["retry"], false);
                let artifact = checks::failure_evidence(d.clone(), result.unwrap_err(), NODE, &record["candidate"]);
                assert_eq!(artifact["category"], "review_evidence");
                assert_eq!(artifact["reviewer"], NODE);
                assert_eq!(artifact["output"], json!({}));
            }
        }
    }

    #[test]
    fn review_recovery_compares_rule_and_candidate_without_attempt_metadata() {
        let mut parent = record();
        let fail = |run: &mut Value, code: &str| {
            run["_last_failure"] = json!({"node":NODE,"diagnostic":{"reviewer":NODE,"code":code,
                "category":if code=="timeout" {"runner"} else {"review_evidence"},"recheck":true}});
        };
        fail(&mut parent, "passing_position");
        let mut child = recheck_child(&mut parent).unwrap();
        fail(&mut child, "passing_position");
        child["_last_failure"]["diagnostic"]["attempt"] = json!(2);
        assert!(recheck_child(&mut child).is_none());
        let stop = child["events"].as_array().unwrap().last().unwrap();
        assert_eq!(stop["data"]["code"], "passing_position");
        assert_eq!(stop["data"]["reviewer"], NODE);
        let mut changed = child.clone();
        changed["candidate"] = json!("def");
        assert!(recheck_child(&mut changed).is_some());
        fail(&mut child, "timeout");
        let mut next = recheck_child(&mut child).unwrap();
        fail(&mut next, "timeout");
        assert!(recheck_child(&mut next).is_none());
        assert!(
            next["events"][1]["data"]["reason"]
                .as_str()
                .unwrap()
                .contains("execution")
        );
        next["inputs"]["_sdlc_feature"]["god_attempts"] = json!(crate::workflows::MAX_GOD_ATTEMPTS);
        fail(&mut next, "candidate_mismatch");
        assert!(recheck_child(&mut next).is_none());
    }
}
