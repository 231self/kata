use super::*;

fn live(runner: &str) -> LiveActivity {
    LiveActivity::new(
        &json!({"id":"","inputs":{"_sdlc_feature":{"runner":runner}}}),
        "plan",
        "step",
    )
}

#[test]
fn pi_counts_each_assistant_turn_once() {
    let live = live("pi");
    let mut stream = PiStream::new(&live);
    for _ in 0..2 {
        stream.line(br#"{"type":"message_end","message":{"role":"assistant","usage":{"input":2,"output":3,"cacheRead":4,"cacheWrite":1}}}"#).unwrap();
    }
    let usage = stream.finish().unwrap().1.unwrap();
    assert_eq!(usage["total_tokens"], 20);
    assert_eq!(usage["cache_creation_input_tokens"], 2);
}

#[test]
fn check_progress_never_includes_commands_or_logs() {
    let live = LiveActivity::new(&json!({}), "checks", "step");
    let check = json!({"name":"Unit tests","argv":["secret"]});
    live.check(1, 3, &check, None);
    live.check(
        1,
        3,
        &check,
        Some((true, &json!({"exit_code":0,"tests":{"passed":4},"stdout":"secret"}))),
    );
    let rows = live.streamed();
    assert_eq!(rows[0]["kind"], "check_started");
    assert_eq!(
        rows[1]["output"],
        json!({"check":"Unit tests","index":2,"count":3,"exit_code":0,"passed":4})
    );
    assert!(!json!(rows).to_string().contains("secret"));
}

#[test]
fn pi_jsonl_stream_reports_safe_activity_and_extracts_the_final_reply() {
    let live = live("pi");
    let mut stream = PiStream::new(&live);
    for line in [
        r#"{"type":"session","version":3,"id":"x"}"#,
        r#"{"type":"message_start","message":{"role":"assistant","content":[]}}"#,
        r#"{"type":"tool_execution_start","toolName":"Read","args":{"path":"secret"}}"#,
        r#"{"type":"tool_execution_end","toolName":"Read","isError":false,"result":{"content":[{"type":"text","text":"secret file"}]}}"#,
        r#"{"type":"tool_execution_start","toolName":"bad name","args":{}}"#,
        r#"{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"Final plan"}],"usage":{"input":10,"output":4,"cacheRead":1,"cacheWrite":2,"totalTokens":17}}}"#,
    ] {
        stream.line(line.as_bytes()).unwrap();
    }
    let rows = live.streamed();
    assert_eq!(
        rows.iter().map(|row| row["kind"].as_str().unwrap()).collect::<Vec<_>>(),
        ["assistant_turn", "tool_started", "tool_finished", "tool_started"]
    );
    assert_eq!(rows[1]["tool"], "Read");
    assert_eq!(rows[2]["tool"], "Read");
    assert_eq!(rows[2]["output"], json!({"bytes":11,"lines":1}));
    assert_eq!(rows[3]["tool"], Value::Null);
    assert!(!rows.iter().any(|row| row.to_string().contains("secret")));
    let (output, usage) = stream.finish().unwrap();
    assert_eq!(String::from_utf8(output).unwrap(), "Final plan");
    assert_eq!(usage.unwrap()["total_tokens"], 17);
}

#[test]
fn pi_plain_output_remains_supported() {
    let live = live("pi");
    let mut stream = PiStream::new(&live);
    stream
        .line(br#"{"candidate":"abc","reviewer":"plan","passed":true,"findings":[]}"#)
        .unwrap();
    let (output, usage) = stream.finish().unwrap();
    assert!(
        serde_json::from_slice::<Value>(&output).unwrap()["passed"]
            .as_bool()
            .unwrap()
    );
    assert!(usage.is_none());
    assert!(live.streamed().is_empty());
}
