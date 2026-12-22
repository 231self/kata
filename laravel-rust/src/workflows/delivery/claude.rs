//! Native Claude Code runner for feature planning, implementation and repair.
//! Claude edits only isolated scratch checkouts through a guarded file tool set.
use super::*;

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

pub(super) fn usage_from_bytes(output: &[u8]) -> Option<Value> {
    let envelope: Value = serde_json::from_slice(output).ok()?;
    usage_from_envelope(&envelope)
}

fn with_usage(mut reply: Value, usage: Option<Value>) -> Value {
    if let Some(usage) = usage {
        reply["usage"] = usage;
    }
    reply
}

pub(super) fn run(config: &Value, dir: &Path, request: &Value) -> Result<Value> {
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
            "--no-session-persistence",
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
            "json",
            "--settings",
            &settings.to_string(),
        ]);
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
    let output = bounded(cmd, prompt.into_bytes())?;
    let envelope: Value = serde_json::from_slice(&output).map_err(|_| "Invalid runner response")?;
    if envelope["is_error"] != false || envelope["subtype"] != "success" {
        return Err("Claude execution failed");
    }
    let usage = usage_from_envelope(&envelope);
    if node == "plan" {
        return Ok(with_usage(json!({"plan":text(&envelope["result"])?}), usage));
    }
    if edit {
        git(dir, &["add", "-A", "--", "."], None)?;
        let patch = git(dir, &["diff", "--cached", "--binary", "--no-renames", "HEAD"], None)?;
        if patch.is_empty() || patch.len() > 2_000_000 {
            return Err("No changes or patch too large");
        }
        return Ok(with_usage(json!({"patch":patch}), usage));
    }
    parse_pi_json(text(&envelope["result"])?.as_bytes()).map(|reply| with_usage(reply, usage))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn claude_requires_a_selected_or_configured_model_and_rejects_docker() {
        let config = json!({"executable":"/missing/claude","guard":"/missing/guard.py","models":{"plan":"opus"}});
        let dir = Path::new("/tmp");
        assert_eq!(
            run(&config, dir, &json!({"node":"plan","execution":"docker"})),
            Err("Claude Code does not support Docker command execution")
        );
        assert_eq!(
            run(&config, dir, &json!({"node":"plan"})),
            Err("Invalid Claude configuration")
        );
        assert_eq!(
            run(&config, dir, &json!({"node":"repair"})),
            Err("Missing runner model")
        );
    }
}
