import { useEffect, useRef, useState } from "react";
import {
  Activity, AlertTriangle, Check, CircleDot, Clock3, Pause, Play, Terminal, Wrench, X,
} from "lucide-react";
import { runnerLabels, type Runner, type Usage, type WorkflowGraph } from "./api";

const eventLabels: Record<string, string> = {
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
  created_at: string;
};

function formatTokens(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(count >= 10_000_000 ? 0 : 1)}M`;
  if (count >= 1_000) return `${(count / 1_000).toFixed(count >= 100_000 ? 0 : 1)}K`;
  return count.toLocaleString();
}

function eventTone(kind: string) {
  if (["provider_error", "session_failed", "session_timed_out"].includes(kind)) return "failed";
  if (kind === "tool_failed") return "warn";
  if (kind === "session_started") return "running";
  if (kind === "session_finished") return "success";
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

const runnerNodes = new Set(["plan", "implement", "reproduce", "acceptance", "maintainability", "repair"]);

export function LiveOutput({ runId, graph, selectedStep }: {
  runId: string;
  graph: WorkflowGraph;
  selectedStep?: { id: string; nodeId: string };
}) {
  const [rows, setRows] = useState<RunnerEvent[]>([]);
  const [connection, setConnection] = useState<"Connecting" | "Live" | "Reconnecting" | "Unavailable" | "Ended">("Connecting");
  const [step, setStep] = useState(selectedStep && runnerNodes.has(selectedStep.nodeId) ? selectedStep.id : "");
  const [follow, setFollow] = useState(true);
  const list = useRef<HTMLOListElement>(null);
  const steps = new Map<string, string>();
  if (selectedStep && runnerNodes.has(selectedStep.nodeId)) steps.set(selectedStep.id, selectedStep.nodeId);
  for (const row of rows) steps.set(row.step_id, row.node_id);
  const visible = rows.filter((event) => !step || event.step_id === step);
  const visibleTokens = visible.reduce((total, event) => total + (event.usage?.total_tokens ?? 0), 0);
  const latest = visible.at(-1);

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
    if (follow && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [rows, step, follow]);

  function jumpToLatest() {
    setFollow(true);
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
        <select aria-label="Task" value={step} onChange={(event) => setStep(event.target.value)}>
          <option value="">All tasks</option>
          {[...steps].map(([id, node]) => <option key={id} value={id}>
            {graph.nodes[node]?.label ?? node.replaceAll("_", " ")} · {id.slice(0, 8)}
          </option>)}
        </select>
      </label>
      <button type="button" className={`live-follow-button${follow ? " is-active" : ""}`}
        aria-pressed={follow} onClick={() => setFollow((value) => !value)}>
        {follow ? <Play size={12} /> : <Pause size={12} />}
        {follow ? "Following live" : "Follow paused"}
      </button>
      {!follow && <button type="button" className="live-jump-button" onClick={jumpToLatest}>Jump to latest</button>}
    </div>
    <div className="live-output-note">
      <Activity size={12} />
      <p>Runner activity only. Prompts, command arguments, reasoning, and file contents are not shown.</p>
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
              <span className="live-event-kind">{eventLabels[event.kind] ?? "Runner activity"}</span>
              {event.tool && <code className="live-event-tool">{event.tool}</code>}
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
        step ? "No runner activity for this task. Runner steps report activity here; checks and reviews appear in Trace." :
        "Waiting for runner activity…"}</p>
      {step && <button type="button" className="live-jump-button" onClick={() => setStep("")}>Show all tasks</button>}
    </div>}
  </section>;
}
