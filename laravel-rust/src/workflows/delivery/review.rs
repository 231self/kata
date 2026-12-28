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
#[path = "../../../tests/unit/review.rs"]
mod tests;
