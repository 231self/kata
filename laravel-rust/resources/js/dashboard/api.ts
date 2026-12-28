export type Mode = "demo" | "codex";
export type Planner = "deterministic" | "magenticbrain";
export type Handoff = "patch" | "apply" | "commit" | "pr";
export type RunStatus = "queued" | "running" | "needs_decision" | "needs_human_input" | "waiting_approval" | "stopping" | "stopped" | "succeeded" | "failed" | "rejected";
export type NodeKind = "action" | "fork" | "join" | "approval" | "terminal";

export interface FeatureProject { id: string; name: string; draft_pr: boolean }
export interface FeatureContractStatus {
  project: string;
  path: string;
  base_sha: string;
  status: "ready" | "uncommitted" | "invalid" | "missing";
  valid: boolean;
  errors: string[];
  sha256: string;
  contract: Record<string, unknown> | null;
  template: Record<string, unknown>;
}
export interface FeatureRunOptions {
  base_ref: string;
  base_sha: string;
  default_run_in: string;
  options: { id: string; name: string; directory: string | null; discovered?: "git" | "jj" }[];
}
export interface WorkspaceDirectory { path: string; parent: string | null; folders: string[]; is_checkout: boolean; limited: boolean }
export type Runner = "pi" | "opencode" | "codex" | "claude";
export interface RunnerOption { id: Runner; name: string; available: boolean }
export interface ModelOption { id: string; label: string; efforts: string[] }
export interface ModelChoice { model: string; effort: string | null }
export interface ReviewBlocker {
  id: string;
  criterion: string;
  requested_outcome: string;
  review_count: number;
  reviewers: string[];
  evidence: { path: string; line: number };
}
export interface BlockerLedger {
  commit_sha: string;
  open: ReviewBlocker[];
  cleared: ReviewBlocker[];
  partial_reviewers?: string[];
}
export type NodeModels = Record<string, ModelChoice>;
export interface SpecMessage { role: "user" | "assistant"; text: string }
export interface FeatureSpec { title: string; brief: string; acceptance: string[] }
export interface FeatureInput {
  super_god_mode?: boolean;
  runner?: Runner;
  node_models?: NodeModels;
  project?: string;
  run_in?: string;
  workspace_dir?: string;
  spec?: FeatureSpec;
  runner_timeout_seconds?: number;
  repair_instructions?: string;
  god_mode?: boolean;
  god_attempts?: number;
  review_feedback?: Record<string, unknown>;
  bugfix?: { parent_run: string; candidate: string; test_path: string };
  resume?: unknown;
  proceed?: unknown;
  retry_of?: string;
  openspec_source?: { change?: string };
}
export interface OpenSpecRequirement { id: number; path: string; operation: string; name: string; markdown: string }
export interface OpenSpecChange { digest: string; requirements: OpenSpecRequirement[] }
export interface OpenSpecSelection { change: string; digest: string; requirements: number[]; markdown?: string }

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
  max_steps: number;
  max_parallel_depth: number;
  auto_bugfix?: boolean;
  god_mode?: boolean;
  nodes: Record<string, NodeSpec>;
  edges: EdgeSpec[];
}

export interface RunSummary {
  id: string;
  graph_id: string;
  graph_version: number;
  mode: Mode | "feature" | "supervisor";
  status: RunStatus;
  step_count: number;
  created_at: string;
  updated_at: string;
  run_title?: string;
}

export interface InputRequest {
  id: string;
  question: string;
  diagnosis: string;
  candidate: string;
  created_at: string;
}

export interface HumanInput {
  id: string;
  request_id: string;
  question: string;
  diagnosis: string;
  candidate: string;
  actor: string;
  answer: string;
  created_at: string;
}

export interface Usage {
  input_tokens: number;
  cache_creation_input_tokens: number;
  cache_read_input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  calls?: number;
}

export interface RunStep {
  id: string;
  node_id: string;
  status: string;
  visit?: number;
  route?: string;
  usage?: Usage;
  output?: Record<string, unknown>;
}

export interface Run extends RunSummary {
  supervisor_id?: string;
  plan?: { id: number; name: string; status: RunStatus; run_id?: string; commit?: string }[];
  graph: WorkflowGraph;
  steps?: RunStep[];
  usage_by_model?: Record<string, Usage>;
  input_request?: InputRequest | null;
  human_inputs?: HumanInput[];
  inputs?: {
    _sdlc_planner?: { model: string };
    _sdlc_feature?: FeatureInput;
    _sdlc_seed_outputs?: { review_route?: { blocker_ledger?: BlockerLedger } };
  };
  error: string | null;
}

export interface HistoryApproval {
  id: string;
  node_id: string;
  status: Approval["status"];
  actor: string | null;
  reason: string | null;
  handoff?: Handoff | null;
  created_at: string;
  decided_at: string | null;
}

export interface RunLineage {
  kind: "proceed" | "retry" | "resume";
  source_run: string;
  source_unavailable?: boolean;
}

export interface RunDeleteResult {
  deleted: string[];
  skipped: { id: string; reason: string }[];
}

export interface BugfixPreflight {
  ready: boolean;
  image: string;
  image_name: string;
}

export interface BugfixSuggestion {
  title: string;
  expected_behavior: string;
  test_path: string;
  rationale: string;
}

export interface RunHistoryEntry {
  super_god_mode?: boolean;
  id: string;
  graph_id: string;
  graph_name: string | null;
  graph_version: number;
  mode: Mode | "feature" | "supervisor";
  status: RunStatus;
  step_count: number;
  created_at: string;
  updated_at: string;
  error: string | null;
  project: { id: string; name: string } | null;
  title: string | null;
  run_title?: string;
  runner: Runner | null;
  planner_model: string | null;
  node_models: NodeModels;
  base_sha: string | null;
  acceptance_count: number;
  openspec_change: string | null;
  lineage: RunLineage | null;
  handoff: Handoff | null;
  approvals: HistoryApproval[];
  artifact_count: number;
  god_mode?: boolean;
  god_attempts?: number;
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
  status: "pending" | "approved" | "rejected" | "expired" | "cancelled";
  artifact_ids: string[];
  actor: string | null;
  reason: string | null;
  handoff?: Handoff | null;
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

export interface RunChainRepair {
  attempt: number | null;
  strategy: string | null;
  commit_before: string | null;
  commit_sha: string | null;
  changed_paths: string[];
  corrections: {
    id: string | null;
    criterion: string | null;
    requested_outcome: string | null;
    status: string;
  }[];
}

export interface RunChainEntry {
  super_god_mode?: boolean;
  id: string;
  status: RunStatus;
  step_count: number;
  graph_id: string;
  graph_name: string | null;
  title: string | null;
  run_title?: string;
  created_at: string;
  updated_at: string;
  error: string | null;
  lineage: RunLineage | null;
  god_mode: boolean;
  god_attempts: number;
  supervisor?: { action: string; diagnosis: string; candidate?: string; steps?: string[];
    verification?: string; spec_change?: string } | null;
  god_event: { kind: string; run_id: string | null; action: string | null; attempt: number | null; reason: string | null } | null;
  repairs: RunChainRepair[];
  blockers: { commit_sha: string | null; open: number; recurring: number; resolved: number; partial_reviewers: string[] } | null;
}

export interface SpecProgress {
  status: "updated" | "skipped" | "failed" | "not_recorded";
  change?: string;
  path?: string;
  run_id?: string;
  candidate?: string;
  handoff?: string;
  requirements: { id: number; name: string }[];
  checked_tasks: { requirement: number; line: string }[];
  reason: string | null;
  updated_at?: string;
}

export interface FeatureOutcome {
  requirements: {
    id: string;
    name: string;
    status: "verified" | "blocked" | "not_verified";
    findings: { reviewer: string; message: string; path: string; line: number }[];
  }[];
  evidence: { id: string; label: string }[];
  out_of_scope: { id: number; name: string; path: string }[];
  base: string | null;
  candidate: string | null;
  files: { path: string; previous: string | null; status: string }[] | null;
  file_count: number | null;
  handoff: Handoff | null;
  spec_progress: SpecProgress;
  pull_request: string | null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api" + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail :
      Array.isArray(body?.detail) ? body.detail.map((error: { loc: string[]; msg: string }) =>
        `${error.loc.slice(1).join(".")} ${error.msg}`.trim()).join(" · ") : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

function post<T>(path: string, payload: unknown, signal?: AbortSignal) {
  return request<T>(path, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export const api = {
  featureOutcome: (id: string, signal: AbortSignal) =>
    request<FeatureOutcome>(`/runs/${id}/outcome`, { signal }),
  featureOutcomeDiff: (id: string, file: number, signal: AbortSignal) =>
    request<{ text: string; truncated: boolean }>(`/runs/${id}/outcome?file=${file}`, { signal }),
  openOutcomeFile: (id: string, file: number) =>
    post<{ opened: string }>(`/runs/${id}/outcome/open`, { file }),
  openOutcomeDiff: (id: string, file: number) =>
    post<{ opened: string }>(`/runs/${id}/outcome/open-diff`, { file }),
  runChain: (id: string, signal: AbortSignal) =>
    request<{ root: string; runs: RunChainEntry[] }>(`/runs/${id}/chain`, { signal }),
  graphs: (signal: AbortSignal) => request<WorkflowGraph[]>("/graphs", { signal }),
  tokenUsage: (signal: AbortSignal) => request<Usage>("/token-usage", { signal }),
  runs: (signal?: AbortSignal) => request<RunSummary[]>("/runs", { signal }),
  runHistory: (signal?: AbortSignal, limit = 200) =>
    request<RunHistoryEntry[]>(`/runs/history?limit=${limit}`, { signal }),
  deleteRun: (id: string) =>
    request<{ deleted: string[] }>(`/runs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  deleteRuns: (payload: { ids: string[] } | { all: true }) =>
    post<RunDeleteResult>("/runs/delete", payload),
  config: (signal: AbortSignal) => request<{ modes: Mode[]; planners?: Planner[] }>("/config", { signal }),
  start: (graph_id: string, mode: Mode, planner: Planner) => post<{ id: string }>("/runs", { graph_id, mode, planner }),
  featureProjects: (signal: AbortSignal) => request<FeatureProject[]>("/feature-projects", { signal }),
  featureRunOptions: (project: string, signal: AbortSignal) =>
    request<FeatureRunOptions>(`/feature-projects/${encodeURIComponent(project)}/run-options`, { signal }),
  featureContract: (project: string, signal?: AbortSignal) =>
    request<FeatureContractStatus>(`/feature-projects/${encodeURIComponent(project)}/contract`, { signal }),
  validateFeatureContract: (project: string, contract: unknown) =>
    post<{ valid: boolean; errors: string[]; contract: Record<string, unknown> | null }>(
      `/feature-projects/${encodeURIComponent(project)}/contract/validate`, { contract }),
  saveFeatureContract: (project: string, contract: unknown, status: FeatureContractStatus) =>
    post<{ path: string; status: string; sha256: string; contract: Record<string, unknown> }>(
      `/feature-projects/${encodeURIComponent(project)}/contract`, { contract, expected_base_sha: status.base_sha, expected_sha256: status.sha256 }),
  featureRunners: (signal: AbortSignal) => request<{ default: Runner; runners: RunnerOption[] }>("/feature-runners", { signal }),
  runnerModels: (runner: Runner, signal: AbortSignal) => request<ModelOption[]>(`/feature-runners/${runner}/models`, { signal }),
  workspaceConfig: (signal: AbortSignal) => request<{ roots: string[] }>("/feature-workspaces/config", { signal }),
  addWorkspace: (name: string, path: string) => post<FeatureProject>("/feature-workspaces", { name, path }),
  browseWorkspace: (path: string, signal: AbortSignal) =>
    request<WorkspaceDirectory>("/feature-workspaces/directories?" + new URLSearchParams({ path }), { signal }),
  draftSpec: (runner: Runner, messages: SpecMessage[], current_spec: FeatureSpec | null) =>
    post<{ reply: string; spec: FeatureSpec | null }>("/feature-spec/draft", { runner, messages, current_spec }),
  previewOpenSpec: (markdown: string, signal?: AbortSignal) => post<OpenSpecChange>("/feature-spec/openspec-preview", { markdown }, signal),
  openSpecChanges: (project: string, signal: AbortSignal) =>
    request<{ changes: string[] }>(`/feature-projects/${encodeURIComponent(project)}/openspec`, { signal }),
  openSpecChange: (project: string, change: string, signal: AbortSignal) =>
    request<OpenSpecChange>(`/feature-projects/${encodeURIComponent(project)}/openspec/${encodeURIComponent(change)}`, { signal }),
  startSupervisor: (project: string, openspec: OpenSpecSelection, runner: Runner, flow: WorkflowGraph,
    nodeModels: NodeModels, expectedBaseSha: string) =>
    post<{ id: string }>("/supervisors", { project, openspec, runner, flow_id: flow.id, flow_version: flow.version,
      expected_base_sha: expectedBaseSha, node_models: nodeModels, authorization: "verified-local-commits" }),
  startFeature: (project: string, source: { spec: FeatureSpec } | { openspec: OpenSpecSelection }, runner: Runner, flow: WorkflowGraph,
    nodeModels: NodeModels, runIn: string, expectedBaseSha: string, godMode = false, docker = false, superGodMode = false) =>
    post<{ id: string }>("/features", { project, ...source, runner, flow_id: flow.id, flow_version: flow.version,
      run_in: runIn, expected_base_sha: expectedBaseSha,
      ...(docker ? { execution: "docker" } : {}),
      ...(superGodMode ? { super_god_mode: true } : {}),
      ...(godMode ? { god_mode: true } : {}),
      ...(Object.keys(nodeModels).length ? { node_models: nodeModels } : {}) }),
  retryInterrupted: (run: string, interrupted_step: string) =>
    post<{ id: string }>(`/runs/${run}/retry-feature`, { interrupted_step }),
  retryFeature: (run: string, runner: Runner, timeout_seconds: number | null, request_id: string, node_models: Record<string, ModelChoice | null>) =>
    post<{ id: string }>(`/runs/${run}/retry-feature`, { runner, timeout_seconds, request_id, node_models }),
  proceedRun: (run: string, runner: Runner, timeout_seconds: number | null, request_id: string,
    node_models: Record<string, ModelChoice | null>, repair_instructions?: string, bugfix_run?: string, run_in?: string) =>
    post<{ id: string }>(`/runs/${run}/proceed`, { runner, timeout_seconds, request_id, node_models, repair_instructions, bugfix_run, run_in }),
  startBugfix: (parent: string, spec: FeatureSpec, test_path: string, runner: Runner, timeout_seconds: number | null, request_id: string) =>
    post<{ id: string }>(`/runs/${parent}/bugfix`, { spec, test_path, runner, timeout_seconds, request_id }),
  bugfixPreflight: (parent: string, signal?: AbortSignal) =>
    post<BugfixPreflight>(`/runs/${parent}/bugfix/preflight`, {}, signal),
  suggestBugfix: (parent: string, runner: Runner) =>
    post<BugfixSuggestion>(`/runs/${parent}/bugfix/suggest`, { runner }),
  stopRun: (run: string) => post<{ status: "stopping" | "stopped" }>(`/runs/${run}/stop`, {}),
  discardChanges: (run: string) => post<{ status: "discarded" }>(`/runs/${run}/discard-changes`, {}),
  previewFlow: (graph: unknown) => post<WorkflowGraph>("/feature-flows/validate", graph),
  saveFlow: (graph: unknown, expected_version: number) =>
    post<WorkflowGraph>("/feature-flows", { graph, expected_version }),
  decide: (run: string, approval: string, approved: boolean, actor: string, reason: string, handoff?: Handoff) =>
    post(`/runs/${run}/approvals/${encodeURIComponent(approval)}`,
      { approved, actor, reason, ...(handoff ? { handoff } : {}) }),
  provideInput: (run: string, requestId: string, actor: string, answer: string) =>
    post(`/runs/${run}/input`, { request_id: requestId, actor, answer }),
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

export const isFeatureFlow = (graph: WorkflowGraph | undefined) =>
  graph?.id === "feature-bootstrap" || graph?.id === "feature-bugfix" || !!graph?.id.startsWith("feature-flow-");

export const runnerLabels: Record<Runner, string> = { pi: "Pi", opencode: "OpenCode", codex: "Codex", claude: "Claude Code" };

export const handoffLabels: Record<Handoff, string> = {
  patch: "Download verified patch",
  apply: "Apply patch to source workspace",
  commit: "Apply patch and commit to base branch",
  pr: "Open draft pull request",
};

export const runLabels: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  waiting_approval: "Awaiting approval",
  stopping: "Stopping…",
  stopped: "Stopped",
  needs_decision: "Needs decision",
  needs_human_input: "Needs human input",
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
