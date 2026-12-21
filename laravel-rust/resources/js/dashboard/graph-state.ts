import { eventRoute, type RuntimeEvent, type WorkflowGraph } from "./api";

export type NodeStatus = "pending" | "running" | "complete" | "finding" | "waiting" | "failed" | "stopped";

export interface NodeState {
  status: NodeStatus;
  visits: number;
}

export const statusLabels: Record<NodeStatus, string> = {
  pending: "Pending",
  running: "Running",
  complete: "Complete",
  finding: "Changes requested",
  waiting: "Awaiting input",
  failed: "Failed",
  stopped: "Stopped",
};

export type EdgeRole = "correction" | "learning" | "forward";

const correctionNodes = new Set(["repair", "revise_implementation", "revise_design", "revise_security"]);

export function edgeRole(from: string, to: string): EdgeRole {
  if (from === "telemetry" && to === "requirements") return "learning";
  if (correctionNodes.has(from) || correctionNodes.has(to)) return "correction";
  return "forward";
}

export function summarizeGraph(graph: WorkflowGraph, events: RuntimeEvent[]) {
  const states: Record<string, NodeState> = Object.fromEntries(
    Object.keys(graph.nodes).map((id) => [id, { status: "pending", visits: 0 }]),
  );
  const visitedEdges = new Set<string>();
  const edgeTraversals: Record<string, number> = {};
  const steps = new Set<string>();
  const completed = new Set<string>();
  let feedback = 0;

  for (const event of events) {
    const node = event.node_id;
    const state = node ? states[node] : undefined;
    if (event.kind === "edge.selected") {
      const { from, to } = eventRoute(event);
      if (from && to) {
        const key = `${from}:${to}`;
        visitedEdges.add(key);
        edgeTraversals[key] = (edgeTraversals[key] ?? 0) + 1;
        if (edgeRole(from, to) === "learning" || correctionNodes.has(to)) feedback++;
      }
    }
    if (event.kind === "run.finished" && event.data.status === "stopped") {
      for (const item of Object.values(states)) {
        if (item.status === "running" || item.status === "waiting") item.status = "stopped";
      }
    }
    if (!node || !state) continue;
    if (event.kind === "node.started") {
      const key = event.step_id ?? String(event.id);
      if (!steps.has(key)) {
        steps.add(key);
        state.visits++;
      }
      state.status = "running";
    }
    if (event.kind === "node.completed") {
      completed.add(node);
      state.status = event.data.approved === false ? "failed" :
        event.data.passed === false ? "finding" : "complete";
    }
    if (event.kind === "node.retry") state.status = "running";
    if (event.kind === "node.failed" || event.kind === "approval.expired" || event.kind === "approval.rejected") {
      state.status = "failed";
    }
    if (event.kind === "approval.requested" || event.kind === "super_god_mode.input_requested") state.status = "waiting";
    if (event.kind === "approval.approved") state.status = "complete";
    if (event.kind === "approval.cancelled") state.status = "stopped";
  }

  return { states, visitedEdges, edgeTraversals, feedback, completed: completed.size };
}
