use super::*;

#[test]
fn claude_stream_reports_tools_and_builds_the_final_envelope() {
    let live = LiveActivity::new(
        &json!({"id":"","inputs":{"_sdlc_feature":{"runner":"claude"}}}),
        "plan",
        "step",
    );
    let mut stream = ClaudeStream::new(&live);
    for line in [
        json!({"type":"system","subtype":"init"}),
        json!({"type":"assistant","message":{"role":"assistant","content":[{"type":"tool_use","id":"tool-1","name":"Read","input":{"file_path":"secret"}}]}}),
        json!({"type":"user","message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"tool-1","is_error":false,"content":"secret file"}]}}),
        json!({"type":"result","subtype":"success","is_error":false,"result":"Final reply","usage":{"input_tokens":10,"output_tokens":4,"cache_creation_input_tokens":2,"cache_read_input_tokens":1}}),
    ] {
        stream.line(line.to_string().as_bytes()).unwrap();
    }
    let rows = live.streamed();
    assert_eq!(
        rows.iter().map(|row| row["kind"].as_str().unwrap()).collect::<Vec<_>>(),
        ["assistant_turn", "tool_started", "tool_finished"]
    );
    assert_eq!(rows[1]["tool"], "Read");
    assert_eq!(rows[2]["output"], json!({"bytes":11,"lines":1}));
    assert!(!rows.iter().any(|row| row.to_string().contains("secret")));
    let envelope = stream.finish().unwrap();
    assert_eq!(envelope["result"], "Final reply");
    assert_eq!(usage_from_envelope(&envelope).unwrap()["total_tokens"], 17);
}

#[test]
fn claude_legacy_json_envelope_remains_supported() {
    let live = LiveActivity::none();
    let mut stream = ClaudeStream::new(&live);
    stream
            .line(br#"{"subtype":"success","is_error":false,"result":"{\"ok\":true}","usage":{"input_tokens":2,"output_tokens":3}}"#)
            .unwrap();
    let envelope = stream.finish().unwrap();
    assert_eq!(envelope["result"], "{\"ok\":true}");
    assert_eq!(usage_from_envelope(&envelope).unwrap()["total_tokens"], 5);
}

#[test]
fn claude_requires_a_selected_or_configured_model_and_rejects_docker() {
    let config = json!({"executable":"/missing/claude","guard":"/missing/guard.py","models":{"plan":"opus"}});
    let dir = Path::new("/tmp");
    let live = LiveActivity::none();
    assert_eq!(
        run(&config, dir, &json!({"node":"plan","execution":"docker"}), &live),
        Err("Claude Code does not support Docker command execution")
    );
    assert_eq!(
        run(&config, dir, &json!({"node":"plan"}), &live),
        Err("Invalid Claude configuration")
    );
    assert_eq!(
        run(&config, dir, &json!({"node":"repair"}), &live),
        Err("Missing runner model")
    );
}
