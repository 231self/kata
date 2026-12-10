export type Mode = "demo" | "codex";
export type Planner = "deterministic" | "magenticbrain";
export type RunStatus = "queued" | "running" | "waiting_approval" | "succeeded" | "failed" | "rejected";
export type NodeKind = "action" | "fork" | "join" | "approval" | "terminal";

export interface NodeSpec {
  kind: NodeKind;
  label: string;
  handler: string | null;
  join: string | null;
  max_attempts: number;
  max_visits: number | null;
  params: Record<string, unknown>;
}

export interface EdgeSpec {
  source: string;
  target: string;
  label: string;
  condition: unknown;
}

export interface WorkflowGraph {
  id: string;
  name: string;
  version: number;
  entry: string;
  nodes: Record<string, NodeSpec>;
  edges: EdgeSpec[];
}

export interface RunSummary {
  id: string;
  graph_id: string;
  graph_version: number;
  mode: Mode;
  status: RunStatus;
  step_count: number;
  created_at: string;
  updated_at: string;
}

export interface Run extends RunSummary {
  graph: WorkflowGraph;
  inputs?: { _sdlc_planner?: { model: string } };
  error: string | null;
}

export interface RuntimeEvent {
  id: number;
  kind: string;
  node_id: string | null;
  step_id: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export interface Artifact {
  id: string;
  node_id: string;
  step_id: string;
  kind: string;
  name: string;
  data: Record<string, unknown>;
  parent_ids: string[];
  uri: string | null;
  created_at: string;
}

export interface Approval {
  id: string;
  node_id: string;
  status: "pending" | "approved" | "rejected" | "expired";
  artifact_ids: string[];
  actor: string | null;
  reason: string | null;
  created_at: string;
  decided_at: string | null;
  expires_at: string;
}

export interface Snapshot {
  run: Run;
  events: RuntimeEvent[];
  artifacts: Artifact[];
  approvals: Approval[];
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api" + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

function post<T>(path: string, payload: unknown) {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export const api = {
  graphs: (signal: AbortSignal) => request<WorkflowGraph[]>("/graphs", { signal }),
  runs: (signal?: AbortSignal) => request<RunSummary[]>("/runs", { signal }),
  config: (signal: AbortSignal) => request<{ modes: Mode[]; planners?: Planner[] }>("/config", { signal }),
  start: (graph_id: string, mode: Mode, planner: Planner) => post<{ id: string }>("/runs", { graph_id, mode, planner }),
  decide: (run: string, approval: string, approved: boolean, actor: string, reason: string) =>
    post(`/runs/${run}/approvals/${encodeURIComponent(approval)}`, { approved, actor, reason }),
  snapshot: async (id: string, signal: AbortSignal): Promise<Snapshot> => {
    const path = "/runs/" + id;
    const [run, events, artifacts, approvals] = await Promise.all([
      request<Run>(path, { signal }),
      request<RuntimeEvent[]>(path + "/events", { signal }),
      request<Artifact[]>(path + "/artifacts", { signal }),
      request<Approval[]>(path + "/approvals", { signal }),
    ]);
    return { run, events, artifacts, approvals };
  },
};

export const runLabels: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  waiting_approval: "Awaiting approval",
  succeeded: "Converged",
  failed: "Failed",
  rejected: "Declined",
};

export function textValue(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

export function eventRoute(event: RuntimeEvent) {
  return {
    from: textValue(event.data.source) ?? textValue(event.data.from) ?? event.node_id,
    to: textValue(event.data.target) ?? textValue(event.data.to),
  };
}
