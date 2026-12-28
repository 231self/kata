use super::*;

fn decode(output: &[u8], sha: &str, node: &str, criteria: usize) -> Result<Value> {
    let envelope = review::parse(output, false)?;
    decode_envelope(&envelope, sha, node, criteria)
}

#[test]
fn structured_review_never_falls_back_to_prose_or_accepts_invalid_evidence() {
    let pass = json!({"candidate":"abc","reviewer":"acceptance","findings":[],"passed":true});
    let mut response = json!({"subtype":"success","is_error":false,"result":pass.to_string()});
    let read = |value: &Value| decode(&serde_json::to_vec(value).unwrap(), "abc", "acceptance", 1);
    assert_eq!(read(&response), Err("Missing Claude structured output"));
    for (key, value, reason) in [
        ("candidate", json!("wrong"), "candidate mismatch"),
        ("reviewer", json!("unknown"), "reviewer mismatch"),
        ("findings", Value::Null, "expected findings array"),
        ("findings", json!([" "]), "blank finding"),
        ("passed", json!("true"), "expected boolean passed"),
        ("passed", json!(false), "passed must equal findings.is_empty()"),
        ("position", json!({}), "passing verdict has position"),
        ("secret", json!("untrusted"), "unexpected field"),
    ] {
        response["structured_output"] = pass.clone();
        response["structured_output"][key] = value;
        assert_eq!(read(&response).unwrap_err(), format!("Review evidence: {reason}"));
    }
    response["structured_output"] = pass;
    response["is_error"] = json!(true);
    assert_eq!(read(&response), Err("Claude review execution failed"));
}

#[test]
fn missing_stale_or_failed_evidence_cannot_be_reused() {
    let contract = json!({"checks":{"candidate_only":[{"name":"regression"}]}});
    let project = json!({"checks":[{"name":"lint"}]});
    let mut record = json!({"candidate":"abc","checks":[
        {"candidate":"abc","passed":true,"name":"lint"},
        {"candidate":"abc","passed":true,"name":"regression"}
    ]});
    let check = |record: &Value| verify_checks(record, &contract, &project);
    check(&record).unwrap();
    for (field, value) in [
        ("candidate", json!("old")),
        ("passed", json!(false)),
        ("name", json!("other")),
    ] {
        let mut stale = record.clone();
        stale["checks"][0][field] = value;
        assert_eq!(check(&stale), Err("Missing checks"));
    }
    record["checks"].as_array_mut().unwrap().pop();
    assert_eq!(check(&record), Err("Missing checks"));
}
