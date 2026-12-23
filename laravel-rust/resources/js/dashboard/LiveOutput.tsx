import { useEffect, useRef, useState } from "react";
import {
  Activity, AlertTriangle, Check, CircleDot, Clock3, Pause, Play, Terminal, Wrench, X,
} from "lucide-react";
import { formatTokens } from "./graph-state";
import { checkFailureLabel, toolIssues } from "./checkFailures";
import { runnerLabels, type Run, type RunStep, type Runner, type Usage, type WorkflowGraph } from "./api";

const eventLabels: Record<string, string> = {
  check_started: "Running check",
  check_passed: "Check passed",
  check_failed: "Check failed",
  session_started: "Runner started",
  assistant_turn: "Model responding",
  tool_started: "Tool started",
  tool_finished: "Tool finished",
  tool_failed: "Tool failed",
  provider_error: "Runner reported an error",
  session_finished: "Runner finished",
  session_failed: "Runner exited unsuccessfully",
  session_timed_out: "Runner timed out",
  session_stopped: "Runner stopped",
};

type RunnerEvent = {
  cursor: string;
  step_id: string;
  node_id: string;
  attempt: number;
  session: number;
  runner: Runner;
  kind: string;
  tool: string | null;
  usage?: Usage;
  output?: {
    check?: string; index?: number; count?: number; exit_code?: number;
    passed?: number; failed?: number; lines?: number; bytes?: number;
  };
  created_at: string;
};

function resultLine(event: RunnerEvent) {
  const data = event.output;
  const label = eventLabels[event.kind] ?? "Runner activity";
  if (data?.check) {
    return [`[${data.index}/${data.count}] ${data.check}`, label,
      data.exit_code != null && `exit ${data.exit_code}`,
      data.passed != null && `${data.passed} passed`,
      data.failed != null && `${data.failed} failed`].filter(Boolean).join(" · ");
  }
  return [event.tool, label, data?.bytes && `${data.lines} lines · ${data.bytes.toLocaleString()} bytes`,
    event.usage && `${event.usage.total_tokens.toLocaleString()} tokens`].filter(Boolean).join(" · ");
}

function taskResult(step?: RunStep) {
  const result = step?.output;
  if (!result) return;
  if (result.diagnostic) {
    const issues = toolIssues(result.diagnostic);
    return issues.length ? issues.join("\n") : checkFailureLabel(result.diagnostic) ?? step?.status;
  }
  if (typeof result.passed === "boolean") {
    const findings = Array.isArray(result.findings) ? result.findings.length : 0;
    return `${result.passed ? "Passed" : "Changes requested"} · ${findings} findings`;
  }
  if (Array.isArray(result.files)) {
    return result.files.map(file => typeof file?.path === "string" ? file.path : "").filter(Boolean).join("\n");
  }
  if (Array.isArray(result.checks)) {
    return result.checks.map(check => `${check?.passed ? "Passed" : "Failed"} · ${check?.name ?? "Check"}`).join("\n");
  }
  if (typeof result.status === "string") return result.status;
  return step?.status;
}

function eventTone(kind: string) {
  if (["provider_error", "session_failed", "session_timed_out"].includes(kind)) return "failed";
  if (kind === "check_failed") return "failed";
  if (kind === "tool_failed") return "warn";
  if (kind === "session_started" || kind === "check_started") return "running";
  if (kind === "session_finished" || kind === "check_passed") return "success";
  return "neutral";
}

function EventIcon({ kind }: { kind: string }) {
  if (["provider_error", "session_failed", "session_timed_out"].includes(kind)) return <X size={13} />;
  if (kind === "tool_failed") return <AlertTriangle size={13} />;
  if (kind === "tool_started" || kind === "tool_finished") return <Wrench size={13} />;
  if (kind === "session_started") return <Play size={13} />;
  if (kind === "session_finished") return <Check size={13} />;
  if (kind === "session_stopped") return <Pause size={13} />;
  if (kind === "assistant_turn") return <Terminal size={13} />;
  return <CircleDot size={13} />;
}

const runnerNodes = new Set(["baseline", "checks", "plan", "implement", "reproduce", "acceptance", "maintainability", "repair"]);

export function LiveOutput({ run, graph, selectedStep }: {
  run: Run;
  graph: WorkflowGraph;
  selectedStep?: { id: string; nodeId: string };
}) {
  const runId = run.id;
  const [rows, setRows] = useState<RunnerEvent[]>([]);
  const [connection, setConnection] = useState<"Connecting" | "Live" | "Reconnecting" | "Unavailable" | "Ended">("Connecting");
  const [step, setStep] = useState(selectedStep && runnerNodes.has(selectedStep.nodeId) ? selectedStep.id : "latest");
  const [paused, setPaused] = useState<{ rows: RunnerEvent[]; steps?: RunStep[] }>();
  const follow = !paused && step === "latest";
  const list = useRef<HTMLOListElement>(null);
  const steps = new Map<string, string>();
  for (const item of run.steps ?? []) if (runnerNodes.has(item.node_id)) steps.set(item.id, item.node_id);
  if (selectedStep && runnerNodes.has(selectedStep.nodeId)) steps.set(selectedStep.id, selectedStep.nodeId);
  const frames = paused?.rows ?? rows;
  for (const row of frames) steps.set(row.step_id, row.node_id);
  const activeId = step === "latest" ? frames.at(-1)?.step_id : step;
  const visible = frames.filter(event => !activeId || event.step_id === activeId);
  const latest = visible.at(-1);
  const taskId = latest?.step_id ?? activeId;
  const task = (paused ? paused.steps : run.steps)?.find(item => item.id === taskId);
  const node = latest?.node_id ?? task?.node_id;
  const result = taskResult(task);
  const output = visible.filter(event => event.step_id === taskId && event.output).slice(-3);
  if (latest && latest !== output.at(-1)) output.push(latest);
  const visibleTokens = visible.reduce((total, event) => total + (event.usage?.total_tokens ?? 0), 0);

  useEffect(() => {
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/runner-output`);
    source.onopen = () => setConnection("Live");
    source.onerror = () => setConnection(source.readyState === EventSource.CLOSED ? "Unavailable" : "Reconnecting");
    source.onmessage = (message) => {
      try {
        const event: RunnerEvent = { ...JSON.parse(message.data), cursor: message.lastEventId };
        setRows((current) => current.some(({ cursor }) => cursor === event.cursor) ? current : [...current, event].slice(-500));
      } catch {
        // A malformed frame does not stop the tail.
      }
    };
    source.addEventListener("end", () => {
      setConnection("Ended");
      source.close();
    });
    return () => source.close();
  }, [runId]);

  useEffect(() => {
    if (!paused && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [frames, step, paused]);

  function jumpToLatest() {
    setStep("latest");
    setPaused(undefined);
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  }

  const live = connection === "Live";

  return <section className="live-output" aria-label="Live runner output">
    <div className="live-output-header">
      <div className="live-output-title">
        <Activity size={14} />
        <strong>Live output</strong>
        <span className={`live-connection live-connection--${connection.toLowerCase()}`} role="status">
          <i aria-hidden="true" />{connection}
        </span>
      </div>
      <div className="live-output-summary">
        <span><strong>{visible.length}</strong> {visible.length === 1 ? "event" : "events"}</span>
        {visibleTokens > 0 && <span><strong>{formatTokens(visibleTokens)}</strong> tokens</span>}
        {latest && <span><Clock3 size={11} /> {new Date(latest.created_at).toLocaleTimeString()}</span>}
      </div>
    </div>
    <div className="live-output-controls">
      <label className="live-task-filter">Task
        <select aria-label="Task" value={step} onChange={(event) => { setPaused(undefined); setStep(event.target.value); }}>
          <option value="latest">Latest task{step === "latest" && node ? ` · ${graph.nodes[node]?.label ?? node}` : ""}</option>
          <option value="">All tasks</option>
          {[...steps].map(([id, node]) => <option key={id} value={id}>
            {graph.nodes[node]?.label ?? node.replaceAll("_", " ")} · {id.slice(0, 8)}
          </option>)}
        </select>
      </label>
      <button type="button" className={`live-follow-button${follow ? " is-active" : ""}`}
        aria-pressed={follow} onClick={() => follow ? setPaused({ rows, steps: run.steps }) : jumpToLatest()}>
        {follow ? <Play size={12} /> : <Pause size={12} />}
        {follow ? "Following live" : "Follow live"}
      </button>
      {paused && <span role="status">Paused</span>}
    </div>
    {node && <section className="live-result" aria-label="Task output" aria-live="polite">
      <small>{follow ? "Latest task" : "Task output"} · {graph.nodes[node]?.label ?? node}</small>
      <pre>{[...output.map(resultLine), result].filter(Boolean).join("\n")}</pre>
    </section>}
    <div className="live-output-note">
      <Activity size={12} />
      <p>Live results omit prompts, command arguments, reasoning and file contents.</p>
      {live && <span className="live-pulse" aria-hidden="true" />}
    </div>
    {visible.length ? <ol ref={list} className="live-output-events" aria-label="Recent runner activity">
      {visible.map((event, index) => {
        const tone = eventTone(event.kind);
        const previous = index > 0 ? new Date(visible[index - 1].created_at).getTime() : 0;
        const current = new Date(event.created_at).getTime();
        const elapsed = previous && Number.isFinite(current - previous) ? Math.max(0, current - previous) : undefined;
        return <li key={event.cursor} className={`live-event live-event--${tone}`}>
          <div className={`live-event-marker tone-${tone}`}><EventIcon kind={event.kind} /></div>
          <div className="live-event-main">
            <div className="live-event-heading">
              <strong>{graph.nodes[event.node_id]?.label ?? event.node_id.replaceAll("_", " ")}</strong>
              <time dateTime={event.created_at} title={new Date(event.created_at).toLocaleString()}>
                {new Date(event.created_at).toLocaleTimeString()}
                {elapsed !== undefined && elapsed > 0.5 ? ` · +${elapsed < 1000 ? `${elapsed}ms` : `${(elapsed / 1000).toFixed(1)}s`}` : ""}
              </time>
            </div>
            <div className="live-event-body">
              <span className="live-event-kind">{event.output ? resultLine(event) : eventLabels[event.kind] ?? "Runner activity"}</span>
              {event.tool && !event.output && <code className="live-event-tool">{event.tool}</code>}
              {event.usage && event.usage.total_tokens > 0 && <span className="live-event-usage">
                {formatTokens(event.usage.total_tokens)} tokens
              </span>}
            </div>
            <small>{runnerLabels[event.runner] ?? event.runner} · attempt {event.attempt} · call {event.session}</small>
          </div>
        </li>;
      })}
    </ol> : <div className="live-output-empty">
      <Activity size={22} />
      <p>{connection === "Ended" ? "No retained runner events for this view." :
        connection === "Unavailable" ? "The API did not provide a live runner stream." :
        step && step !== "latest" ? "No retained activity for this task." :
        "Waiting for runner activity…"}</p>
      {!follow && <button type="button" className="live-jump-button" onClick={jumpToLatest}>Jump to latest</button>}
    </div>}
  </section>;
}
