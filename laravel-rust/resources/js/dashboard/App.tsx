import { useEffect, useMemo, useState } from "react";
import {
  ArrowUpRight, Box, CircleHelp, GitBranch, History as HistoryIcon, Layers2, LockKeyhole, Play, RotateCcw, Sparkles, Square, Workflow,
} from "lucide-react";

import { api, isFeatureFlow, runnerLabels, runLabels, type FeatureProject, type FeatureSpec, type Mode, type NodeModels, type Planner, type Runner, type RunnerOption, type RunHistoryEntry, type RunSummary, type Snapshot, type WorkflowGraph } from "./api";
import { FeatureIntake } from "./FeatureIntake";
import { FeatureRecovery } from "./FeatureRecovery";
import { FlowEditor } from "./FlowEditor";
import { summarizeGraph } from "./graph-state";
import { RunHistory } from "./RunHistory";
import { runDisplayTitle, runHeading, runProjectName } from "./runTitle";
import { RunInspector } from "./RunInspector";
import { NodeModelConfig, usesRunner } from "./NodeModelConfig";
import { TokenUsage } from "./TokenUsage";
import { WorkflowCanvas } from "./WorkflowCanvas";

const initialRun = new URLSearchParams(window.location.search).get("run");
const refreshMilliseconds = 850;

export function App() {
  const [graphs, setGraphs] = useState<WorkflowGraph[]>([]);
  const [modes, setModes] = useState<Mode[]>(["demo"]);
  const [mode, setMode] = useState<Mode>("demo");
  const [planners, setPlanners] = useState<Planner[]>(["deterministic"]);
  const [planner, setPlanner] = useState<Planner>("deterministic");
  const [featureProjects, setFeatureProjects] = useState<FeatureProject[]>([]);
  const [runners, setRunners] = useState<RunnerOption[]>([]);
  const [featureRunner, setFeatureRunner] = useState<Runner>("pi");
  const [modelDrafts, setModelDrafts] = useState<Record<string, NodeModels>>({});
  const [runAction, setRunAction] = useState<"stop" | "discard" | "resume-parent" | null>(null);
  const [keptRun, setKeptRun] = useState<string | null>(null);
  const [recoveryDraft, setRecoveryDraft] = useState<{ project: string; spec: FeatureSpec; runIn?: string }>();
  const [workspaceRoots, setWorkspaceRoots] = useState<string[]>([]);
  const [editingFlow, setEditingFlow] = useState(false);
  const [flowPreview, setFlowPreview] = useState<WorkflowGraph>();
  const [featureError, setFeatureError] = useState<string | null>(null);
  const [graphId, setGraphId] = useState("");
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<RunHistoryEntry[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [runId, setRunId] = useState<string | null>(initialRun);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [selected, setSelected] = useState<string | null>(null);
  const [inspectionTarget, setInspectionTarget] = useState<{ node: string } | null>(null);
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
        if (knownGraphs.some(isFeatureFlow)) {
          void Promise.allSettled([api.featureProjects(signal), api.featureRunners(signal), api.workspaceConfig(signal)]).then(([projects, options, workspace]) => {
            if (signal.aborted) return;
            if (projects.status === "fulfilled") setFeatureProjects(projects.value);
            if (options.status === "fulfilled") {
              setRunners(options.value.runners);
              if (options.value.runners.some(({ id, available }) => id === options.value.default && available)) {
                setFeatureRunner((current) => current === "pi" ? options.value.default : current);
              }
            }
            if (workspace.status === "fulfilled") setWorkspaceRoots(workspace.value.roots);
            const failure = [projects, options, workspace].find((item) => item.status === "rejected");
            setFeatureError(failure?.reason instanceof Error ? failure.reason.message : null);
          });
        }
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
    if (!historyOpen) return;
    const controller = new AbortController();
    setHistoryLoading(true);
    api.runHistory(controller.signal)
      .then((entries) => {
        if (controller.signal.aborted) return;
        setHistory(entries);
        setNetworkError(null);
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) setNetworkError(error.message);
      })
      .finally(() => { if (!controller.signal.aborted) setHistoryLoading(false); });
    return () => controller.abort();
  }, [historyOpen, reload, refresh, snapshot?.run.updated_at]);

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
  const supervisor = graphId === "spec-supervisor";
  const hasSupervisor = graphs.some(({ id }) => id === "feature-bootstrap");
  const launchGraph = graphs.find(({ id }) => id === (supervisor ? "feature-bootstrap" : graphId));
  const graph = current?.run.graph ?? flowPreview ?? launchGraph;
  const featureWorkflow = isFeatureFlow(launchGraph);
  const bugfixFlow = launchGraph?.id === "feature-bugfix";
  const bugfix = current?.run.inputs?._sdlc_feature?.bugfix;
  const modelKey = `${launchGraph?.id}:${launchGraph?.version}:${featureRunner}`;
  const nodeModels = modelDrafts[modelKey] ?? {};
  const displayedFeature = isFeatureFlow(graph);
  const runRunner = current?.run.inputs?._sdlc_feature?.runner ?? (displayedFeature && current?.run.mode === "codex" ? "codex" : undefined);
  const plannerAvailable = planners.includes("magenticbrain") &&
    Object.values(launchGraph?.nodes ?? {}).some(({ handler }) => handler === "plan");
  const runModel = current?.run.inputs?._sdlc_planner?.model;
  const godMode = !current?.run.supervisor_id && current?.run.mode !== "supervisor" && !!current?.run.inputs?._sdlc_feature?.god_mode;
  const godModeLabel = current?.run.inputs?._sdlc_feature?.super_god_mode ? "Super God Mode" : "God mode";
  const godAttempts = current?.run.inputs?._sdlc_feature?.god_attempts ?? 0;
  const godRecovery = [...(current?.events ?? [])].reverse().find(({ kind }) => kind === "god_mode.recovery")?.data;
  const godContinuation = typeof godRecovery?.run_id === "string" ? godRecovery.run_id : null;
  const state = useMemo(() => graph ? summarizeGraph(graph, current?.events ?? []) : null, [graph, current?.events]);
  const waiting = current?.approvals.filter(({ status }) => status === "pending").length ?? 0;
  const completedApprovals = current?.approvals.filter(({ status }) => status === "approved").length ?? 0;
  const viewedGraph = current?.run.graph.id;

  useEffect(() => {
    if (viewedGraph) setGraphId(viewedGraph);
  }, [viewedGraph]);

  function selectRun(id: string | null) {
    setEditingFlow(false);
    setFlowPreview(undefined);
    pickNode(null);
    setActionError(null);
    setRecoveryDraft(undefined);
    setHistoryOpen(false);
    setRunId(id);
  }

  function pickNode(node: string | null) {
    setSelected(node);
    setInspectionTarget(null);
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

  async function controlRun(action: "stop" | "discard") {
    if (!runId || runAction) return;
    setRunAction(action);
    setActionError(null);
    try {
      if (action === "stop") await api.stopRun(runId);
      else await api.discardChanges(runId);
      setRefresh((value) => value + 1);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not update the run.");
    } finally {
      setRunAction(null);
    }
  }

  async function resumeBugfixParent() {
    if (!runId || !bugfix || runAction) return;
    setRunAction("resume-parent");
    setActionError(null);
    try {
      const next = await api.proceedRun(bugfix.parent_run, runRunner ?? "pi", null, crypto.randomUUID(), {}, undefined, runId,
        current?.run.inputs?._sdlc_feature?.run_in);
      selectRun(next.id);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not resume the parent feature.");
    } finally {
      setRunAction(null);
    }
  }

  const status = current?.run.status;
  const failedFeature = current?.run.mode === "feature" && !current.run.supervisor_id && status === "failed" ? current : undefined;
  const failedInput = failedFeature?.run.inputs?._sdlc_feature;
  const canStop = !!status && ["queued", "running", "needs_decision", "needs_human_input", "waiting_approval"].includes(status);
  const discarded = current?.events.some(({ kind }) => kind === "run.changes_discarded");
  const activeSteps = graph && state ? Object.entries(state.states)
    .flatMap(([id, nodeState]) => nodeState.status === "running" && graph.nodes[id].kind === "action" ? [graph.nodes[id].label] : []) : [];
  const runNodeModel = selected ? current?.run.inputs?._sdlc_feature?.node_models?.[selected] : undefined;

  return (
    <>
      <header className="app-header">
        <div className="header-inner">
          <a className="brand" href="/" aria-label="Kata 型 - Agentic SDLC Loop home">
            <span className="brand-mark"><Workflow size={22} /></span>
            <span className="brand-text"><strong>Kata <span lang="ja">型</span></strong><small>Agentic SDLC Loop</small></span>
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
              {current && <span>· {runProjectName(current.run)}</span>}
              {current && <span className="run-meta-id" title={current.run.id}>· {current.run.id.slice(0, 8)}</span>}
              {runModel && <span title={runModel}>· MagenticBrain planner</span>}
              {runRunner && <span>· {runnerLabels[runRunner]} runner</span>}
              {flowPreview && <span>· Unsaved preview</span>}
            </div>
            <div className="overview-title">
              <h1 title={current ? runDisplayTitle(current.run) : undefined}>{current ? runHeading(current.run) : graph?.name ?? "Workflow dashboard"}</h1>
              <span className={`run-status status-${status ?? "ready"}`} data-testid="run-status" aria-live="polite">
                <i />{status ? runLabels[status] : runId ? "Loading run" : "Ready"}
              </span>
              {godMode && (godContinuation ?
                <button type="button" className="god-mode-pill is-clickable" data-testid="god-mode-pill"
                  title={`Open the next ${godModeLabel} continuation run`}
                  onClick={() => selectRun(godContinuation)}>
                  <Sparkles size={13} /><strong>{godModeLabel}</strong>
                  <small>continuing in a new run</small><ArrowUpRight size={12} />
                </button> :
                <span className="god-mode-pill" data-testid="god-mode-pill"
                  title="God mode automatically diagnoses, retries and repairs failures within budget. Final approval and handoff remain manual.">
                  <Sparkles size={13} /><strong>{godModeLabel}</strong>
                  <small>attempt {Math.min(godAttempts + 1, 3)} of 3</small>
                </span>)}
            </div>
          </div>
          <div className="run-controls">
            {(graphs.length > 1 || hasSupervisor) && <label><span>Workflow</span><select value={graphId} onChange={(event) => {
              setGraphId(event.target.value);
              selectRun(null);
            }}>
              {graphs.map((option) => <option key={option.id} value={option.id}>{option.name}</option>)}
              {hasSupervisor && <option value="spec-supervisor">Supervisor · entire OpenSpec</option>}
            </select></label>}
            {runs.length > 0 && <button className="button history-button" type="button"
              aria-haspopup="dialog" onClick={() => setHistoryOpen(true)}>
              <HistoryIcon size={15} />Run history <span className="history-count">{runs.length}</span>
            </button>}
            {!featureWorkflow && modes.length > 1 && <label><span>Harness</span><select value={mode}
              onChange={(event) => setMode(event.target.value as Mode)}>
              {modes.map((option) => <option key={option}>{option}</option>)}
            </select></label>}
            {plannerAvailable && <label><span>Planner</span><select value={planner}
              onChange={(event) => setPlanner(event.target.value as Planner)}>
              <option value="deterministic">Deterministic</option>
              <option value="magenticbrain">MagenticBrain</option>
            </select></label>}
            {(canStop || status === "stopping") && <button className="button stop-run-button" type="button"
              disabled={!!runAction || status === "stopping"} onClick={() => void controlRun("stop")}>
              <Square size={14} />{runAction === "stop" || status === "stopping" ? "Stopping…" : "Stop run"}
            </button>}
            {bugfix && <button className="button quiet-button" type="button" onClick={() => selectRun(bugfix.parent_run)}>View parent run</button>}
            {bugfix && status === "succeeded" && <button className="button primary" type="button" disabled={!!runAction}
              onClick={() => void resumeBugfixParent()}>{runAction === "resume-parent" ? "Resuming…" : "Resume parent with this fix"}</button>}
            {featureWorkflow ? (runId ?
              <button className="button primary" type="button" onClick={() => selectRun(null)}>{supervisor ? "New Supervisor" : "New feature"}</button> :
              !bugfixFlow && !supervisor && <button className="button quiet-button" type="button" disabled={editingFlow}
                onClick={() => setEditingFlow(true)}><GitBranch size={15} />{launchGraph?.id === "feature-bootstrap" ? "Create flow" : "Edit flow"}</button>) :
              <button className="button primary" type="button" onClick={() => void launch()}
                disabled={starting || !graphId}><Play size={15} fill="currentColor" />{starting ? "Starting…" : mode === "demo" ? "Run demo" : "Run Codex"}</button>}
          </div>
        </section>
        {(networkError || actionError || (!failedFeature && current?.run.error)) && (
          <div className="alert" role="alert">{actionError ?? networkError ?? current?.run.error}
            {networkError && <button type="button" onClick={() => setReload((value) => value + 1)}>Retry connection</button>}
          </div>
        )}
        {current?.run.supervisor_id && <button type="button" className="button quiet-button"
          onClick={() => selectRun(current.run.supervisor_id!)}>View Supervisor · automatic local handoff</button>}
        {current?.run.mode === "supervisor" && current.run.plan && <section className="feature-intake" aria-label="Supervisor progress">
          <h2>Supervisor · {current.run.step_count} of {current.run.plan.length} committed</h2>
          <p className="feature-note">Open a requirement to inspect its checks, reviews, repairs and decision. Stopping does not undo commits.</p>
          <ol className="supervisor-plan">{current.run.plan.map((item) => <li key={item.id}>
            {item.run_id ? <button className="button quiet-button" type="button" onClick={() => selectRun(item.run_id!)}>
              {item.name}<ArrowUpRight size={14} /></button> : <span>{item.name}</span>}
            <span>{item.commit ? <code>{item.commit.slice(0, 12)}</code> : runLabels[item.status]}</span>
          </li>)}</ol>
        </section>}
        {failedFeature && <FeatureRecovery key={failedFeature.run.id} snapshot={failedFeature} runners={runners}
          onRetry={(id) => { selectRun(id); setRefresh((value) => value + 1); }} onInspect={(node) => {
            setSelected(node);
            setInspectionTarget({ node });
          }} onEdit={failedInput?.project && failedInput.spec && !failedInput.bugfix ? () => {
            const retryRunner = failedInput.runner ?? "codex";
            const editableFlow = isFeatureFlow(launchGraph) ? launchGraph : graphs.find((item) => item.id === "feature-bootstrap");
            if (!editableFlow || !failedInput.project || !failedInput.spec) return;
            setGraphId(editableFlow.id);
            setFeatureRunner(retryRunner);
            setModelDrafts((drafts) => ({ ...drafts,
              [`${editableFlow.id}:${editableFlow.version}:${retryRunner}`]: Object.fromEntries(
                Object.entries(failedInput.node_models ?? {}).filter(([node]) => usesRunner(editableFlow.nodes[node])),
              ),
            }));
            selectRun(null);
            setRecoveryDraft({ project: failedInput.project, spec: failedInput.spec,
              runIn: failedInput.run_in ?? (failedInput.workspace_dir ? "configured" : "managed") });
          } : undefined} />}
        {status === "stopped" && current?.run.mode !== "supervisor" && <section className="stop-run-panel" aria-label="Stopped run changes">
          {discarded ? <p role="status">This run’s local changes were deleted. Run history was kept.</p> : keptRun === runId ?
            <><p role="status">This run’s local changes were kept.</p>
              <button className="button" type="button" onClick={() => setKeptRun(null)}>Review cleanup options</button></> :
            <><div><strong>Delete this run’s local changes?</strong>
              <p>This deletes the private worktree and any local patch. It won’t touch your checkout, run history, or published pull requests.</p></div>
              <div className="openspec-selection-actions">
                <button className="button" type="button" disabled={!!runAction} onClick={() => setKeptRun(runId)}>Keep changes</button>
                <button className="button stop-run-button" type="button" disabled={!!runAction} onClick={() => void controlRun("discard")}>
                  {runAction === "discard" ? "Deleting…" : "Delete local changes"}
                </button>
              </div></>}
        </section>}
        {featureWorkflow && launchGraph && !runId && editingFlow && <FlowEditor key={launchGraph.id}
          source={launchGraph} onPreview={(preview) => { setFlowPreview(preview); setSelected(null); }}
          onClose={() => { setEditingFlow(false); setFlowPreview(undefined); }}
          onSave={(saved) => {
            setGraphs((items) => [...items.filter(({ id }) => id !== saved.id), saved]);
            setGraphId(saved.id);
            selectRun(null);
          }} />}
        {bugfixFlow && !runId && <p className="feature-note">To launch Bugfix, open a failed feature run with a saved candidate and choose <strong>Start a focused Bugfix</strong> in recovery.</p>}
        {featureWorkflow && !bugfixFlow && launchGraph && !runId && <div hidden={editingFlow}>
          <FeatureIntake key={graphId} supervisor={supervisor} projects={featureProjects} runners={runners} runner={featureRunner} onRunner={setFeatureRunner}
            nodeModels={nodeModels} onNodeModels={(models) => setModelDrafts((current) => ({ ...current, [modelKey]: models }))}
            roots={workspaceRoots} initialDraft={recoveryDraft}
            flow={launchGraph} error={featureError} onProject={(project) => {
              setFeatureProjects((items) => [...items.filter(({ id }) => id !== project.id), project]);
            }} onRun={selectRun} />
        </div>}
        {graph && state ? <>
          <section className="metrics" aria-label="Run metrics">
            <Metric icon={Layers2} label="Nodes completed" value={state.visited ? `${state.completed} / ${state.visited}` : "0"}
              hint={status === "succeeded" ? "Run complete · nodes visited" : "Completed among nodes visited so far"} />
            <Metric icon={RotateCcw} label="Feedback loops" value={state.feedback} hint="Corrections and follow-ups" />
            <Metric icon={Box} label="Artifacts" value={current?.artifacts.length ?? 0} hint="Traceable workflow evidence" />
            <Metric icon={LockKeyhole} label="Approvals" value={current?.run.mode === "supervisor" ? current.run.step_count : completedApprovals} hint={waiting ? `${waiting} decision pending` : current?.run.mode === "supervisor" ? "Verified local commits" : displayedFeature ? "Outcomes accepted" : "Release gates approved"} />
            <TokenUsage run={current?.run} refresh={refresh} />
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
                visitedEdges={state.visitedEdges} edgeTraversals={state.edgeTraversals}
                selected={selected} inspectionTarget={inspectionTarget} onSelect={pickNode} />
              <div className="graph-footer"><span className="graph-hint" role="status">{activeSteps.length ? `Executing: ${activeSteps.join(", ")}` :
                featureWorkflow && !runId && !editingFlow ? "Select a model-backed node to set its model and effort." : "Select a node to inspect its execution."}</span>
                <label className="mobile-node-picker">Inspect node
                  <select value={selected ?? ""} onChange={(event) => pickNode(event.target.value || null)}>
                    <option value="">All nodes</option>
                    {Object.entries(graph.nodes).map(([id, node]) => <option key={id} value={id}>{node.label || id}</option>)}
                  </select>
                </label>
                {current && <span className="footer-count">{current.run.step_count} durable steps</span>}
              </div>
            </section>
            <RunInspector key={runId ?? "preview"} graph={graph} snapshot={current} projects={featureProjects} selected={selected}
              nodeState={selected ? state.states[selected] : undefined} inspectionTarget={inspectionTarget} onClear={() => pickNode(null)}
              nodeControls={selected && usesRunner(graph.nodes[selected]) ? (runId ?
                current && <p className="node-model-readout">{runNodeModel ? `${runNodeModel.model}${runNodeModel.effort ? ` · ${runNodeModel.effort}` : ""}` : "Runner default model"}</p> :
                featureWorkflow && !editingFlow && <NodeModelConfig key={`${modelKey}:${selected}`} runner={featureRunner}
                  available={runners.some(({ id, available }) => id === featureRunner && available)} choice={nodeModels[selected]}
                  onChange={(choice) => setModelDrafts((drafts) => {
                    const next = { ...drafts[modelKey] };
                    if (choice) next[selected] = choice;
                    else delete next[selected];
                    return { ...drafts, [modelKey]: next };
                  })} />) : undefined}
              onRefresh={() => setRefresh((value) => value + 1)} onSelectRun={(id) => selectRun(id)} />
          </div>
        </> : <section className="page-empty"><Workflow size={30} /><h2>{loaded ? "No workflow available" : "Loading workflows…"}</h2></section>}
      </main>
      {historyOpen && <RunHistory entries={history} loading={historyLoading} currentRunId={runId}
        onSelect={selectRun} onClose={() => setHistoryOpen(false)}
        onRefresh={() => setRefresh((value) => value + 1)}
        onDeleted={(deleted) => {
          setRefresh((value) => value + 1);
          const removed = new Set(deleted);
          setHistory((items) => items.filter(({ id }) => !removed.has(id)));
          setRuns((items) => items.filter(({ id }) => !removed.has(id)));
          if (runId && removed.has(runId)) {
            setRunId(null);
            setSnapshot(undefined);
            setSelected(null);
            setInspectionTarget(null);
            setRecoveryDraft(undefined);
          }
        }} />}
    </>
  );
}

function Metric({ icon: Icon, label, value, hint }: { icon: typeof Box; label: string; value: number | string; hint: string }) {
  return <article className="metric">
    <div className="metric-label"><Icon size={16} /><h2>{label}</h2></div>
    <strong>{value}</strong><small>{hint}</small>
  </article>;
}
