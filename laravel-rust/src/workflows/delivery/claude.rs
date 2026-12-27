//! Native Claude Code runner for feature planning, implementation and repair.
//! Claude edits only isolated scratch checkouts through a guarded file tool set.
use super::*;
use std::collections::HashMap;

fn command_quote(path: &str) -> String {
    format!("'{}'", path.replace('\'', "'\\''"))
}

pub(super) fn usage_from_envelope(envelope: &Value) -> Option<Value> {
    let usage = envelope.get("usage")?;
    if !usage.is_object() {
        return None;
    }
    let count = |key: &str| usage.get(key).and_then(Value::as_u64).unwrap_or(0);
    let input = count("input_tokens");
    let cache_creation = count("cache_creation_input_tokens");
    let cache_read = count("cache_read_input_tokens");
    let output = count("output_tokens");
    let total = input
        .saturating_add(cache_creation)
        .saturating_add(cache_read)
        .saturating_add(output);
    (total > 0).then(|| {
        json!({
            "input_tokens": input,
            "cache_creation_input_tokens": cache_creation,
            "cache_read_input_tokens": cache_read,
            "output_tokens": output,
            "total_tokens": total
        })
    })
}

fn with_usage(mut reply: Value, usage: Option<Value>, model: &str) -> Value {
    if let Some(usage) = usage {
        reply["usage"] = usage;
    }
    reply["model"] = json!(model);
    reply
}

struct ClaudeStream {
    live: LiveActivity,
    raw: Vec<u8>,
    events: bool,
    envelope: Option<Value>,
    session_id: Option<String>,
    tools: HashMap<String, String>,
}

impl ClaudeStream {
    fn new(live: &LiveActivity) -> Self {
        Self {
            live: live.clone(),
            raw: Vec::new(),
            events: false,
            envelope: None,
            session_id: None,
            tools: HashMap::new(),
        }
    }

    fn line(&mut self, line: &[u8]) -> Result<()> {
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
            "system" | "assistant" | "user" | "result" | "stream_event" | "rate_limit_event"
        ) && let Some(value) = parsed
        {
            self.events = true;
            if let Some(id) = value["session_id"].as_str().filter(|id| {
                !id.is_empty()
                    && id.len() <= 128
                    && id
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b':'))
            }) {
                self.session_id = Some(id.to_owned());
            }
            match kind.as_str() {
                "assistant" => {
                    self.live.emit("assistant_turn", None, None);
                    if let Some(blocks) = value["message"]["content"].as_array() {
                        for block in blocks.iter().filter(|block| block["type"] == "tool_use") {
                            let name = block["name"].as_str().filter(|name| {
                                !name.is_empty()
                                    && name.len() <= 64
                                    && name.bytes().all(|b| {
                                        b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b':' | b'/')
                                    })
                            });
                            if let (Some(id), Some(name)) = (block["id"].as_str(), name) {
                                self.tools.insert(id.to_owned(), name.to_owned());
                                self.live.emit("tool_started", Some(name), None);
                            }
                        }
                    }
                }
                "user" => {
                    if let Some(blocks) = value["message"]["content"].as_array() {
                        for block in blocks.iter().filter(|block| block["type"] == "tool_result") {
                            let name = block["tool_use_id"].as_str().and_then(|id| self.tools.remove(id));
                            let kind = if block["is_error"] == true {
                                "tool_failed"
                            } else {
                                "tool_finished"
                            };
                            self.live.tool_result(kind, name.as_deref(), &block["content"]);
                        }
                    }
                }
                "result" => {
                    self.envelope = Some(json!({
                        "is_error": value["is_error"],
                        "subtype": value["subtype"],
                        "result": value["result"],
                        "structured_output": value["structured_output"],
                        "usage": value["usage"],
                    }));
                }
                "stream_event" if value["event"]["type"] == "error" => {
                    self.live.emit("provider_error", None, None);
                }
                "system" if value["subtype"] == "error" => {
                    self.live.emit("provider_error", None, None);
                }
                _ => {}
            }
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

    fn finish(self) -> Result<Value> {
        if self.events {
            let mut envelope = self.envelope.ok_or("Invalid runner response")?;
            if let Some(id) = self.session_id {
                envelope["session_id"] = json!(id);
            }
            Ok(envelope)
        } else {
            serde_json::from_slice(&self.raw).map_err(|_| "Invalid runner response")
        }
    }
}

pub(super) fn invoke_stream(command: Command, prompt: Vec<u8>, live: &LiveActivity) -> Result<Value> {
    let mut stream = ClaudeStream::new(live);
    stream_lines(command, prompt, |line| stream.line(line))?;
    stream.finish()
}

pub(super) fn run(config: &Value, dir: &Path, request: &Value, live: &LiveActivity) -> Result<Value> {
    let node = text(&request["node"])?;
    if request["execution"] == "docker" {
        return Err("Claude Code does not support Docker command execution");
    }
    let edit = matches!(node, "implement" | "repair" | "reproduce");
    let (model, effort) = pi_model(config, request, node)?;
    use std::os::unix::fs::PermissionsExt;
    let executable = Path::new(text(&config["executable"])?);
    let guard = Path::new(text(&config["guard"])?);
    let executable_file = |path: &Path| {
        path.is_absolute()
            && path
                .metadata()
                .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
    };
    if !executable_file(executable) || !executable_file(guard) {
        return Err("Invalid Claude configuration");
    }
    let guard = guard.to_str().ok_or("Invalid Claude configuration")?;
    let tools = if edit { "Read,Edit,Write" } else { "Read" };
    let matcher = if edit { "^(Read|Edit|Write)$" } else { "^Read$" };
    let guard_command = if edit {
        format!("{} --write", command_quote(guard))
    } else {
        command_quote(guard)
    };
    let settings = json!({"hooks":{"PreToolUse":[{"matcher":matcher,"hooks":[{
        "type":"command","command":guard_command,"timeout":5
    }]}]}});
    let session = request.get("agent_session").filter(|value| value.is_object());
    let mut cmd = Command::new("timeout");
    cmd.current_dir(dir)
        .env_clear()
        .env("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
        .args(["-k", "5", "600"])
        .arg(executable)
        .args([
            "--print",
            "--restricted",
            "--no-chrome",
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            "{\"mcpServers\":{}}",
            "--disable-slash-commands",
            "--permission-mode",
            "dontAsk",
            "--tools",
            tools,
            "--allowedTools",
            tools,
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--verbose",
            "--settings",
            &settings.to_string(),
        ]);
    if let Some(session) = session {
        let id = text(&session["id"])?;
        if session["resume"] == true {
            cmd.args(["--resume", id]);
        } else {
            cmd.args(["--session-id", id]);
        }
    } else {
        cmd.arg("--no-session-persistence");
    }
    // Local Claude Code subscription authentication needs the service account's keychain identity.
    for name in ["HOME", "USER", "LOGNAME"] {
        if let Some(value) = std::env::var_os(name) {
            cmd.env(name, value);
        }
    }
    if let Some(effort) = effort {
        cmd.args(["--effort", effort]);
    }
    let prompt = runner_prompt(dir, request, node)?;
    let envelope = invoke_stream(cmd, prompt.into_bytes(), live)?;
    if envelope["is_error"] != false || envelope["subtype"] != "success" {
        return Err("Claude execution failed");
    }
    let usage = usage_from_envelope(&envelope);
    let mut reply = if node == "plan" {
        with_usage(json!({"plan":text(&envelope["result"])?}), usage.clone(), model)
    } else if edit {
        git(dir, &["add", "-A", "--", "."], None)?;
        let patch = git(dir, &["diff", "--cached", "--binary", "--no-renames", "HEAD"], None)?;
        if patch.len() > 2_000_000 {
            return Err("No changes or patch too large");
        }
        with_usage(json!({"patch":patch}), usage.clone(), model)
    } else {
        parse_pi_json(text(&envelope["result"])?.as_bytes()).map(|reply| with_usage(reply, usage.clone(), model))?
    };
    if session.is_some()
        && let Some(id) = envelope["session_id"].as_str()
    {
        reply["session_id"] = json!(id);
    }
    Ok(reply)
}

#[cfg(test)]
mod tests {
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
}
