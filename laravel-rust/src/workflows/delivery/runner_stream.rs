use super::*;
use std::io::{BufRead, BufReader, Seek};
use std::sync::{Arc, Mutex};

#[derive(Clone)]
pub(super) struct LiveActivity {
    run_id: String,
    metadata: Value,
    streamed: Arc<Mutex<Vec<Value>>>,
    enabled: bool,
}

impl LiveActivity {
    pub(super) fn new(record: &Value, node: &str, step: &str) -> Self {
        let enabled = matches!(
            node,
            "plan" | "implement" | "reproduce" | "acceptance" | "maintainability" | "repair" | "baseline" | "checks"
        );
        Self {
            run_id: record["id"].as_str().unwrap_or_default().to_owned(),
            metadata: json!({
                "node_id": node,
                "step_id": step,
                "runner": record["inputs"]["_sdlc_feature"]["runner"],
                "attempt": 1,
                "session": 1,
            }),
            streamed: Arc::new(Mutex::new(Vec::new())),
            enabled,
        }
    }

    pub(super) fn none() -> Self {
        Self {
            run_id: String::new(),
            metadata: Value::Null,
            streamed: Arc::new(Mutex::new(Vec::new())),
            enabled: false,
        }
    }

    pub(super) fn check(&self, index: usize, count: usize, check: &Value, result: Option<(bool, &Value)>) {
        let mut output = json!({"check":check["name"],"index":index+1,"count":count});
        let kind = if let Some((passed, detail)) = result {
            output["exit_code"] = detail["exit_code"].clone();
            for key in ["passed", "failed", "total"] {
                if let Some(value) = detail["tests"][key].as_u64() {
                    output[key] = json!(value);
                }
            }
            if passed { "check_passed" } else { "check_failed" }
        } else {
            "check_started"
        };
        self.emit(kind, None, Some(&output));
    }

    // Count text locally; never persist tool arguments, file contents or raw output.
    pub(super) fn tool_result(&self, kind: &str, tool: Option<&str>, content: &Value) {
        let mut bytes = 0;
        let mut lines = 0;
        let mut count = |text: &str| {
            bytes += text.len();
            lines += text.lines().count();
        };
        if let Some(text) = content.as_str() {
            count(text);
        } else if let Some(blocks) = content.as_array() {
            for text in blocks.iter().filter_map(|block| block["text"].as_str()) {
                count(text);
            }
        }
        let output = (bytes > 0).then(|| json!({"bytes":bytes,"lines":lines}));
        self.emit(kind, tool, output.as_ref());
    }

    pub(super) fn emit(&self, kind: &str, tool: Option<&str>, output: Option<&Value>) {
        if !self.enabled {
            return;
        }
        let mut row = self.metadata.clone();
        row["kind"] = json!(kind);
        row["tool"] = json!(tool.filter(|name| {
            !name.is_empty()
                && name.len() <= 64
                && name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b':' | b'/'))
        }));
        row["created_at"] = json!(iso_now());
        if let Some(output) = output {
            row["output"] = output.clone();
        }
        self.streamed.lock().unwrap().push(row.clone());
        persist(&self.run_id, row);
    }

    pub(super) fn streamed(&self) -> Vec<Value> {
        self.streamed.lock().unwrap().clone()
    }
}

fn persist(run_id: &str, row: Value) {
    if run_id.is_empty() {
        return;
    }
    let Ok(handle) = tokio::runtime::Handle::try_current() else {
        return;
    };
    let _ = handle.block_on(async {
        for _ in 0..8 {
            let Ok(Some(current)) = document(run_id).await else {
                break;
            };
            if current["status"].as_str() != Some("running") {
                break;
            }
            let mut next = current.clone();
            let mut output = next["_output"].as_array().cloned().unwrap_or_default();
            output.push(row.clone());
            next["_output"] = json!(output);
            if replace(&current, &next).await.is_ok() {
                break;
            }
        }
    });
}

pub(super) fn stream_lines(
    mut command: Command,
    input: Vec<u8>,
    mut on_line: impl FnMut(&[u8]) -> Result<()>,
) -> Result<()> {
    let mut stdin = tempfile::tempfile().map_err(|_| "Runner input unavailable")?;
    stdin
        .write_all(&input)
        .and_then(|_| stdin.rewind())
        .map_err(|_| "Cannot prepare runner input")?;
    let mut child = command
        .stdin(stdin)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Adapter unavailable")?;
    let stdout = child.stdout.take().ok_or("Adapter unavailable")?;
    let mut reader = BufReader::new(stdout);
    let mut line = Vec::new();
    let mut failure = None;
    loop {
        line.clear();
        match reader.read_until(b'\n', &mut line) {
            Ok(0) => break,
            Ok(_) if line.len() > 8_000_000 => {
                failure = Some("Runner output limit exceeded");
                break;
            }
            Ok(_) => {
                if line.ends_with(b"\n") {
                    line.pop();
                    if line.ends_with(b"\r") {
                        line.pop();
                    }
                }
                if let Err(error) = on_line(&line) {
                    failure = Some(error);
                    break;
                }
            }
            Err(_) => {
                failure = Some("Runner failed or exceeded limits");
                break;
            }
        }
    }
    if let Some(error) = failure {
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    match child.wait().map_err(|_| "Runner wait failed")?.code() {
        Some(0) => Ok(()),
        Some(124) => Err("Runner timeout"),
        _ => Err("Runner exited unsuccessfully"),
    }
}

pub(super) struct PiStream {
    live: LiveActivity,
    raw: Vec<u8>,
    events: bool,
    final_text: Option<String>,
    usage: Option<Value>,
}

impl PiStream {
    pub(super) fn new(live: &LiveActivity) -> Self {
        Self {
            live: live.clone(),
            raw: Vec::new(),
            events: false,
            final_text: None,
            usage: None,
        }
    }

    pub(super) fn line(&mut self, line: &[u8]) -> Result<()> {
        if line.is_empty() {
            return Ok(());
        }
        let parsed = serde_json::from_slice::<Value>(line).ok();
        let kind = parsed
            .as_ref()
            .and_then(|value| value["type"].as_str())
            .map(str::to_owned)
            .unwrap_or_default();
        if matches!(
            kind.as_str(),
            "session"
                | "agent_start"
                | "agent_end"
                | "agent_settled"
                | "turn_start"
                | "turn_end"
                | "message_start"
                | "message_update"
                | "message_end"
                | "tool_execution_start"
                | "tool_execution_update"
                | "tool_execution_end"
                | "auto_retry_start"
                | "auto_retry_end"
                | "compaction_start"
                | "compaction_end"
                | "entry_appended"
                | "queue_update"
                | "session_info_changed"
                | "thinking_level_changed"
        ) && let Some(value) = parsed
        {
            self.events = true;
            self.event(&kind, &value);
            return Ok(());
        }
        if !self.events {
            self.raw.extend_from_slice(line);
            self.raw.push(b'\n');
            if self.raw.len() > 2_000_000 {
                return Err("Runner output limit exceeded");
            }
        }
        Ok(())
    }

    fn event(&mut self, kind: &str, value: &Value) {
        match kind {
            "message_start" if value["message"]["role"] == "assistant" => {
                self.live.emit("assistant_turn", None, None);
            }
            "message_end" if value["message"]["role"] == "assistant" => {
                if let Some(text) = assistant_text(&value["message"]) {
                    if !text.trim().is_empty() {
                        self.final_text = Some(text);
                    }
                }
                if let Some(usage) = pi_usage(&value["message"]["usage"]) {
                    let total = self.usage.get_or_insert_with(|| json!({}));
                    for (key, count) in usage.as_object().unwrap() {
                        total[key] = json!(
                            total[key]
                                .as_u64()
                                .unwrap_or(0)
                                .saturating_add(count.as_u64().unwrap_or(0))
                        );
                    }
                }
            }
            "tool_execution_start" => {
                self.live.emit("tool_started", value["toolName"].as_str(), None);
            }
            "tool_execution_end" => {
                let kind = if value["isError"] == true {
                    "tool_failed"
                } else {
                    "tool_finished"
                };
                self.live
                    .tool_result(kind, value["toolName"].as_str(), &value["result"]["content"]);
            }
            "auto_retry_start" => self.live.emit("provider_error", None, None),
            "message_update" if value["assistantMessageEvent"]["type"] == "error" => {
                self.live.emit("provider_error", None, None);
            }
            _ => {}
        }
    }

    pub(super) fn finish(self) -> Result<(Vec<u8>, Option<Value>)> {
        if self.events {
            Ok((self.final_text.unwrap_or_default().into_bytes(), self.usage))
        } else {
            Ok((self.raw, None))
        }
    }
}

fn assistant_text(message: &Value) -> Option<String> {
    let content = &message["content"];
    if let Some(text) = content.as_str() {
        return Some(text.to_owned());
    }
    let mut parts = Vec::new();
    for block in content.as_array()? {
        if block["type"] == "text" {
            if let Some(text) = block["text"].as_str() {
                parts.push(text);
            }
        }
    }
    Some(parts.join(""))
}

fn pi_usage(usage: &Value) -> Option<Value> {
    let input = usage["input"].as_u64().unwrap_or(0);
    let output = usage["output"].as_u64().unwrap_or(0);
    let cache_read = usage["cacheRead"].as_u64().unwrap_or(0);
    let cache_write = usage["cacheWrite"].as_u64().unwrap_or(0);
    let total = usage["totalTokens"].as_u64().unwrap_or_else(|| {
        input
            .saturating_add(output)
            .saturating_add(cache_read)
            .saturating_add(cache_write)
    });
    (total > 0).then(|| {
        json!({
            "input_tokens": input,
            "cache_creation_input_tokens": cache_write,
            "cache_read_input_tokens": cache_read,
            "output_tokens": output,
            "total_tokens": total
        })
    })
}

#[cfg(test)]
mod tests {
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
}
