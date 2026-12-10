import { useEffect, useMemo, useState } from "react";
import {
  ArrowUpRight, Box, CircleHelp, GitBranch, Layers2, LockKeyhole, Play, RotateCcw, Workflow,
} from "lucide-react";

import { api, runLabels, type Mode, type Planner, type RunSummary, type Snapshot, type WorkflowGraph } from "./api";
import { summarizeGraph } from "./graph-state";
import { RunInspector } from "./RunInspector";
import { WorkflowCanvas } from "./WorkflowCanvas";

const initialRun = new URLSearchParams(window.location.search).get("run");
const refreshMilliseconds = 850;

function formatRun(run: RunSummary) {
  return `${run.id.slice(0, 8)} · ${runLabels[run.status]}`;
}

export function App() {
  const [graphs, setGraphs] = useState<WorkflowGraph[]>([]);
  const [modes, setModes] = useState<Mode[]>(["demo"]);
  const [mode, setMode] = useState<Mode>("demo");
  const [planners, setPlanners] = useState<Planner[]>(["deterministic"]);
  const [planner, setPlanner] = useState<Planner>("deterministic");
  const [graphId, setGraphId] = useState("");
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runId, setRunId] = useState<string | null>(initialRun);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [selected, setSelected] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [networkError, setNetworkError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    Promise.all([api.graphs(signal), api.runs(signal), api.config(signal)])
      .then(([knownGraphs, recentRuns, configuration]) => {
        setGraphs(knownGraphs);
        setGraphId((id) => id || knownGraphs.find(({ id }) => id === "sdlc-demo")?.id || knownGraphs[0]?.id || "");
        setRuns(recentRuns);
        setModes(configuration.modes);
        setPlanners(configuration.planners ?? ["deterministic"]);
        setRunId((id) => id ?? (reload === 0 ? recentRuns[0]?.id : null) ?? null);
        setNetworkError(null);
      })
      .catch((error: Error) => { if (!signal.aborted) setNetworkError(error.message); })
      .finally(() => { if (!signal.aborted) setLoaded(true); });
    return () => controller.abort();
  }, [reload]);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (runId) url.searchParams.set("run", runId);
    else url.searchParams.delete("run");
    window.history.replaceState(null, "", url);
  }, [runId]);

  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll(id: string) {
      try {
        const next = await api.snapshot(id, controller.signal);
        if (controller.signal.aborted) return;
        setSnapshot(next);
        setRuns((old) => old.some(({ id }) => id === next.run.id) ?
          old.map((row) => row.id === next.run.id ? next.run : row) : [next.run, ...old]);
        setNetworkError(null);
      } catch (error) {
        if (!controller.signal.aborted) {
          setNetworkError(error instanceof Error ? error.message : "Unable to fetch the run.");
        }
      }
      if (!controller.signal.aborted) timer = window.setTimeout(() => poll(id), refreshMilliseconds);
    }

    void poll(runId);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [runId, refresh]);

  const current = snapshot?.run.id === runId ? snapshot : undefined;
  const launchGraph = graphs.find(({ id }) => id === graphId);
  const graph = current?.run.graph ?? launchGraph;
  const plannerAvailable = planners.includes("magenticbrain") &&
    Object.values(launchGraph?.nodes ?? {}).some(({ handler }) => handler === "plan");
  const runModel = current?.run.inputs?._sdlc_planner?.model;
  const state = useMemo(() => graph ? summarizeGraph(graph, current?.events ?? []) : null, [graph, current?.events]);
  const waiting = current?.approvals.filter(({ status }) => status === "pending").length ?? 0;
  const completedApprovals = current?.approvals.filter(({ status }) => status === "approved").length ?? 0;

  function selectRun(id: string | null) {
    setSelected(null);
    setActionError(null);
    setRunId(id);
  }

  async function launch() {
    if (!graphId) return;
    setStarting(true);
    setActionError(null);
    try {
      const next = await api.start(graphId, mode, plannerAvailable ? planner : "deterministic");
      selectRun(next.id);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not start the workflow.");
    } finally {
      setStarting(false);
    }
  }

  const status = current?.run.status;

  return (
    <>
      <header className="app-header">
        <div className="header-inner">
          <a className="brand" href="/" aria-label="SDLC Graph Lab home">
            <span className="brand-mark"><Workflow size={22} /></span><span>SDLC <strong>Graph Lab</strong></span>
          </a>
          <nav aria-label="Resources">
            {loaded && <span className={`connection ${networkError ? "is-offline" : ""}`}><i />{networkError ? "Disconnected" : "Connected"}</span>}
            <a className="docs-link" href="/docs" target="_blank" rel="noreferrer"><CircleHelp size={15} />API docs<ArrowUpRight size={12} /></a>
          </nav>
        </div>
      </header>
      <main>
        <section className="overview" aria-label="Run controls">
          <div className="overview-copy">
            <div className="workflow-meta"><GitBranch size={14} />{graph ? `${graph.id} / v${graph.version}` : "Workflows"}
              {runModel && <span title={runModel}>· MagenticBrain planner</span>}
            </div>
            <div className="overview-title">
              <h1>{graph?.name ?? "Workflow dashboard"}</h1>
              <span className={`run-status status-${status ?? "ready"}`} data-testid="run-status" aria-live="polite">
                <i />{status ? runLabels[status] : runId ? "Loading run" : "Ready"}
              </span>
            </div>
          </div>
          <div className="run-controls">
            {graphs.length > 1 && <label><span>Workflow</span><select value={graphId} onChange={(event) => {
              setGraphId(event.target.value);
              selectRun(null);
            }}>
              {graphs.map((option) => <option key={option.id} value={option.id}>{option.name}</option>)}
            </select></label>}
            {runs.length > 0 && <label><span>Run history</span>
              <select value={runId ?? ""} onChange={(event) => selectRun(event.target.value || null)}>
                <option value="">Graph preview</option>
                {runId && !runs.some(({ id }) => id === runId) && <option value={runId}>{runId.slice(0, 8)} · Loading</option>}
                {runs.map((run) => <option key={run.id} value={run.id}>{formatRun(run)}</option>)}
              </select>
            </label>}
            {modes.length > 1 && <label><span>Harness</span><select value={mode}
              onChange={(event) => setMode(event.target.value as Mode)}>
              {modes.map((option) => <option key={option}>{option}</option>)}
            </select></label>}
            {plannerAvailable && <label><span>Planner</span><select value={planner}
              onChange={(event) => setPlanner(event.target.value as Planner)}>
              <option value="deterministic">Deterministic</option>
              <option value="magenticbrain">MagenticBrain</option>
            </select></label>}
            <button className="button primary" type="button" onClick={() => void launch()}
              disabled={starting || !graphId}><Play size={15} fill="currentColor" />{starting ? "Starting…" : mode === "demo" ? "Run demo" : "Run Codex"}</button>
          </div>
        </section>
        {(networkError || actionError || current?.run.error) && (
          <div className="alert" role="alert">{actionError ?? networkError ?? current?.run.error}
            {networkError && <button type="button" onClick={() => setReload((value) => value + 1)}>Retry connection</button>}
          </div>
        )}
        {graph && state ? <>
          <section className="metrics" aria-label="Run metrics">
            <Metric icon={Layers2} label="Nodes completed" value={`${state.completed} / ${Object.keys(graph.nodes).length}`}
              hint={status === "succeeded" ? "Run complete" : "Completed across all iterations"} />
            <Metric icon={RotateCcw} label="Feedback loops" value={state.feedback} hint="Corrections and follow-ups" />
            <Metric icon={Box} label="Artifacts" value={current?.artifacts.length ?? 0} hint="Traceable workflow evidence" />
            <Metric icon={LockKeyhole} label="Approvals" value={completedApprovals} hint={waiting ? `${waiting} decision pending` : "Release gates approved"} />
          </section>
          <div className="workspace">
            <section className="graph-panel" aria-label="Workflow graph">
              <div className="panel-heading graph-heading">
                <div className="panel-title"><GitBranch size={17} /><h2>Workflow graph</h2></div>
                <div className="legend" aria-label="Edge legend">
                  <span><i className="legend-flow" />Flow</span>
                  <span><i className="legend-correction" />Correction</span>
                  <span><i className="legend-learning" />Learning</span>
                </div>
              </div>
              <WorkflowCanvas key={`${graph.id}-${graph.version}`} graph={graph} states={state.states}
                visitedEdges={state.visitedEdges} selected={selected} onSelect={setSelected} />
              <div className="graph-footer"><span className="graph-hint">Select a node to inspect its execution.</span>
                <label className="mobile-node-picker">Inspect node
                  <select value={selected ?? ""} onChange={(event) => setSelected(event.target.value || null)}>
                    <option value="">All nodes</option>
                    {Object.entries(graph.nodes).map(([id, node]) => <option key={id} value={id}>{node.label || id}</option>)}
                  </select>
                </label>
                {current && <span className="footer-count">{current.run.step_count} durable steps</span>}
              </div>
            </section>
            <RunInspector key={runId ?? "preview"} graph={graph} snapshot={current} selected={selected}
              nodeState={selected ? state.states[selected] : undefined} onClear={() => setSelected(null)}
              onRefresh={() => setRefresh((value) => value + 1)} />
          </div>
        </> : <section className="page-empty"><Workflow size={30} /><h2>{loaded ? "No workflow available" : "Loading workflows…"}</h2></section>}
      </main>
    </>
  );
}

function Metric({ icon: Icon, label, value, hint }: { icon: typeof Box; label: string; value: number | string; hint: string }) {
  return <article className="metric">
    <div className="metric-label"><Icon size={16} /><h2>{label}</h2></div>
    <strong>{value}</strong><small>{hint}</small>
  </article>;
}
