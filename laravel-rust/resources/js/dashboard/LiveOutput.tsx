import { useEffect, useRef, useState } from "react";
import { runnerLabels, type Runner, type WorkflowGraph } from "./api";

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
  created_at: string;
};

export function LiveOutput({ runId, graph, selectedStep }: {
  runId: string;
  graph: WorkflowGraph;
  selectedStep?: { id: string; nodeId: string };
}) {
  const [rows, setRows] = useState<RunnerEvent[]>([]);
  const [connection, setConnection] = useState<"Connecting" | "Live" | "Reconnecting" | "Unavailable" | "Ended">("Connecting");
  const [step, setStep] = useState(selectedStep?.id ?? "");
  const [follow, setFollow] = useState(true);
  const list = useRef<HTMLOListElement>(null);
  const steps = new Map<string, string>();
  if (selectedStep) steps.set(selectedStep.id, selectedStep.nodeId);
  for (const row of rows) steps.set(row.step_id, row.node_id);
  const visible = rows.filter((event) => !step || event.step_id === step);

  useEffect(() => {
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/runner-output`);
    source.onopen = () => setConnection("Live");
    source.onerror = () => setConnection(source.readyState === EventSource.CLOSED ? "Unavailable" : "Reconnecting");
    source.onmessage = (message) => {
      try {
        const event: RunnerEvent = { ...JSON.parse(message.data), cursor: message.lastEventId };
        setRows((current) => current.some(({ cursor }) => cursor === event.cursor) ? current : [...current, event].slice(-256));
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

  return <section className="live-output" aria-label="Live runner output">
    <div className="live-output-controls">
      <label>Task <select aria-label="Task" value={step} onChange={(event) => setStep(event.target.value)}>
        <option value="">All tasks</option>
        {[...steps].map(([id, node]) => <option key={id} value={id}>
          {graph.nodes[node]?.label ?? node.replaceAll("_", " ")} · {id.slice(0, 8)}
        </option>)}
      </select></label>
      <label><input type="checkbox" checked={follow} onChange={(event) => setFollow(event.target.checked)} /> Follow</label>
      <span role="status">{connection}</span>
    </div>
    <p className="quiet">Runner activity only. Prompts, command arguments, reasoning, and file contents are not shown.</p>
    {visible.length ? <ol ref={list} className="live-output-events" aria-label="Recent runner activity">
      {visible.map((event) => <li key={event.cursor}>
        <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleTimeString()}</time>
        <strong>{graph.nodes[event.node_id]?.label ?? event.node_id.replaceAll("_", " ")}</strong>
        <span>{eventLabels[event.kind] ?? "Runner activity"}{event.tool ? ` · ${event.tool}` : ""}</span>
        <small>{runnerLabels[event.runner] ?? event.runner} · attempt {event.attempt} · call {event.session}</small>
      </li>)}
    </ol> : <p className="quiet">{connection === "Ended" ? "No retained runner events for this view." :
      connection === "Unavailable" ? "The API did not provide a live runner stream." : "Waiting for headless runner activity."}</p>}
  </section>;
}
