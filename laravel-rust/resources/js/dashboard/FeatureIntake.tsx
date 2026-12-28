import { useEffect, useState, type FormEvent } from "react";
import { FolderPlus, Play, Send } from "lucide-react";
import { api, type FeatureContractStatus, type FeatureProject, type FeatureRunOptions, type FeatureSpec, type NodeModels, type OpenSpecSelection, type Runner, type RunnerOption, type SpecMessage, type WorkflowGraph } from "./api";
import { OpenSpecImport } from "./OpenSpecImport";
import { WorkspaceBrowser } from "./WorkspaceBrowser";
import { NodeModelConfig } from "./NodeModelConfig";
import { readOpenSpecDraft } from "./openSpecDraft";
import { ProjectOnboarding } from "./ProjectOnboarding";

export function FeatureIntake({ supervisor, projects, runners, runner, nodeModels, onRunner, onNodeModels, roots, flow, error, initialDraft, onProject, onRun }: {
  supervisor: boolean;
  projects: FeatureProject[];
  runners: RunnerOption[];
  runner: Runner;
  nodeModels: NodeModels;
  onRunner: (runner: Runner) => void;
  onNodeModels: (models: NodeModels) => void;
  roots: string[];
  flow: WorkflowGraph;
  error: string | null;
  initialDraft?: { project: string; spec: FeatureSpec; runIn?: string };
  onProject: (project: FeatureProject) => void;
  onRun: (id: string) => void;
}) {
  const [projectId, setProjectId] = useState(initialDraft?.project ?? "");
  const [title, setTitle] = useState(initialDraft?.spec.title ?? "");
  const [brief, setBrief] = useState(initialDraft?.spec.brief ?? "");
  const [criteria, setCriteria] = useState(initialDraft?.spec.acceptance.join("\n") ?? "");
  const [prompt, setPrompt] = useState("");
  const [messages, setMessages] = useState<SpecMessage[]>([]);
  const [busy, setBusy] = useState<"launch" | "draft" | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [godMode, setGodMode] = useState(flow.god_mode ?? false);
  const [superGodMode, setSuperGodMode] = useState(false);
  const [docker, setDocker] = useState(false);
  useEffect(() => { setGodMode(flow.god_mode ?? false); }, [flow.id, flow.version]);
  const [addingWorkspace, setAddingWorkspace] = useState(false);
  const [importing, setImporting] = useState(() => supervisor || (!initialDraft && !!readOpenSpecDraft().markdown));
  const selected = projectId ? projects.find(({ id }) => id === projectId) : projects[0];
  const selectedId = selected?.id;
  const [runSelections, setRunSelections] = useState<Record<string, string>>(() =>
    initialDraft?.runIn ? { [initialDraft.project]: initialDraft.runIn } : {});
  const [loaded, setLoaded] = useState<{ project: string; options?: FeatureRunOptions; error?: string }>();
  const [refresh, setRefresh] = useState(0);
  const [contract, setContract] = useState<{ project: string; status?: FeatureContractStatus; error?: string }>();
  const [contractRefresh, setContractRefresh] = useState(0);
  const [onboarding, setOnboarding] = useState(false);
  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    api.featureRunOptions(selectedId, controller.signal).then(
      (options) => { if (!controller.signal.aborted) setLoaded({ project: selectedId, options }); },
      (error) => {
        if (!controller.signal.aborted) setLoaded({ project: selectedId,
          error: error instanceof Error ? error.message : "Could not load run options." });
      },
    );
    return () => controller.abort();
  }, [selectedId, refresh]);
  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    api.featureContract(selectedId, controller.signal).then(
      (status) => { if (!controller.signal.aborted) setContract({ project: selectedId, status }); },
      (error) => {
        if (!controller.signal.aborted) setContract({ project: selectedId,
          error: error instanceof Error ? error.message : "Could not load the project contract." });
      },
    );
    return () => controller.abort();
  }, [selectedId, contractRefresh]);
  const current = loaded?.project === selectedId ? loaded : undefined;
  const currentContract = contract?.project === selectedId ? contract : undefined;
  const contractReady = currentContract?.status?.valid === true;
  const contractBlocker = !selectedId ? null :
    currentContract?.error ? `Project contract unavailable: ${currentContract.error}` :
      !currentContract || !currentContract.status ? null :
        !contractReady ? (currentContract.status.status === "missing" ? "Complete project onboarding before starting a feature." :
            currentContract.status.status === "uncommitted" ? "Commit .kata/project.json to the project base before starting a feature." :
              "Fix the project contract errors before starting a feature.") : null;
  const runOptions = current?.options;
  const preferred = selectedId ? runSelections[selectedId] : undefined;
  const runOption = runOptions?.options.find(({ id }) => id === (preferred ?? runOptions.default_run_in));
  const canExecute = runner === "pi" && runOption?.id === "managed";
  useEffect(() => setDocker(false), [runner, selectedId, runOption?.id, flow.id, flow.version]);
  const workspaceBlocker = !runOption ? (current?.error ?? (runOptions ? "Choose an available run workspace." : "Loading run options…")) :
    runOption.directory && runner === "codex" ? "Codex needs a Kata-managed worktree. Change Run in or select another runner." : null;
  const runnable = runners.some(({ id, available }) => id === runner && available);
  const acceptance = criteria.split("\n").map((line) => line.trim()).filter(Boolean);
  const validSpec = title.trim() && brief.trim() && acceptance.length > 0 &&
    acceptance.length <= 12 && acceptance.every((line) => line.length <= 500);
  const spec: FeatureSpec = { title: title.trim(), brief: brief.trim(), acceptance };

  async function draft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!prompt.trim() || !runnable || busy) return;
    const next: SpecMessage[] = [...messages.slice(-10), { role: "user", text: prompt.trim() }];
    setBusy("draft");
    setFailure(null);
    try {
      const result = await api.draftSpec(runner, next, validSpec ? spec : null);
      setMessages([...next, { role: "assistant", text: result.reply }]);
      setPrompt("");
      if (result.spec) {
        setTitle(result.spec.title);
        setBrief(result.spec.brief);
        setCriteria(result.spec.acceptance.join("\n"));
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "Could not draft the OpenSpec change.");
    } finally {
      setBusy(null);
    }
  }

  async function launch(source: { spec: FeatureSpec } | { openspec: OpenSpecSelection }, supervise = false) {
    if (!selected || busy || !runnable || !runOptions || !runOption || workspaceBlocker || !contractReady || contractBlocker) return;
    setBusy("launch");
    setFailure(null);
    try {
      const started = supervise && "openspec" in source
        ? await api.startSupervisor(selected.id, source.openspec, runner, flow, nodeModels, runOptions.base_sha)
        : await api.startFeature(selected.id, source, runner, flow, nodeModels,
          runOption.id, runOptions.base_sha, godMode, canExecute && docker, superGodMode);
      setDocker(false);
      onRun(started.id);
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "Could not start the feature.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="feature-intake" aria-labelledby="feature-spec-title">
      <div className="feature-heading">
        <h2 id="feature-spec-title">{supervisor ? "Hand off a complete OpenSpec" : "OpenSpec change"}</h2>
        <div className="openspec-selection-actions">
          {!supervisor && <button className="button quiet-button" type="button" disabled={!!busy} onClick={() => {
            setFailure(null);
            setImporting(!importing);
          }}>{importing ? "Write requirements instead" : "Import OpenSpec change"}</button>}
          <button className="button quiet-button" type="button" disabled={!!busy} aria-expanded={addingWorkspace}
            onClick={() => setAddingWorkspace(!addingWorkspace)}>
            <FolderPlus size={16} />{addingWorkspace ? "Close workspace form" : "Add workspace"}
          </button>
        </div>
      </div>
      {error && <p className="feature-note" role="alert">{error}</p>}
      {addingWorkspace && (roots.length ? <WorkspaceForm roots={roots} onSaved={(project) => {
        onProject(project);
        setProjectId(project.id);
        setAddingWorkspace(false);
        setOnboarding(true);
      }} /> : <section className="workspace-registration" aria-label="Add workspace">
        <button className="button quiet-button" type="button" disabled aria-describedby="workspace-browser-blocker">Browse project folders</button>
        <p id="workspace-browser-blocker" className="feature-note">No folders are approved for browsing. On the API host, set <code>SDLC_FEATURE_WORKSPACE_ROOTS</code> to the allowed parent folder and <code>SDLC_FEATURE_WORKSPACE_POLICY</code> to its verification policy file, then restart the API.</p>
      </section>)}
      {initialDraft && !importing && <p className="feature-note">Editing a copy of the failed run’s requirements. Starting again will use the selected workspace’s current base and checks.</p>}
      {!selected && !error && !addingWorkspace && <p className="feature-note">{projects.length ? "Choose a project before starting." :
        "Open Add workspace to choose a target Git checkout or see why browsing is unavailable."}</p>}
      <div className="feature-config">
        {projects.length > 0 && <label>Project<select aria-label="Project" value={selected?.id ?? ""} disabled={!!busy} onChange={(event) => setProjectId(event.target.value)}>
          {!selected && <option value="" disabled>Choose a project</option>}
          {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select></label>}
        {selected && <div className="project-contract-row">
          <span className={`contract-status contract-status--${currentContract?.status?.status ?? (currentContract?.error ? "invalid" : "loading")}`}
            data-testid="project-contract-status">
            {currentContract?.status?.status === "ready" ? "Contract ready" :
              currentContract?.status?.status === "uncommitted" ? "Contract awaiting commit" :
                currentContract?.status?.status === "invalid" ? "Contract needs fixes" :
                  currentContract?.status?.status === "missing" ? "Setup required" :
                    currentContract?.error ? "Contract unavailable" : "Loading contract…"}
          </span>
          <button type="button" className="button quiet-button" disabled={!!busy}
            onClick={() => setOnboarding(true)}>Open project onboarding</button>
        </div>}
        {contractBlocker && selected && <p className="feature-note contract-blocker" role="status">{contractBlocker}</p>}
        <label>Runner<select aria-label="Runner" value={runner} disabled={!!busy} onChange={(event) => onRunner(event.target.value as Runner)}>
          {runners.length ? runners.map((option) => <option key={option.id} value={option.id}>
            {option.name}{option.available ? "" : " · unavailable"}
          </option>) : <option value="pi">Pi</option>}
        </select></label>
        {selected && <label>Run in<select aria-label="Run in" aria-describedby="run-location-help" value={runOption?.id ?? ""}
          disabled={!!busy || !runOptions} onChange={(event) => {
            const value = event.target.value;
            setRunSelections((choices) => ({ ...choices, [selected.id]: value }));
          }}>
          {!runOption && <option value="">{current?.error ? "Unavailable" : runOptions ? "Choose a workspace" : "Loading…"}</option>}
          {runOptions?.options.map(({ id, name, discovered }) => <option key={id} value={id}>
            {name}{discovered ? ` · ${discovered === "jj" ? "jj workspace" : "Git worktree"}` : ""}
          </option>)}
        </select></label>}
        {selected && <div className="run-location">
          <p id="run-location-help" className="feature-note">Kata finds Git worktrees and jj workspaces attached to this project. Create one in Git or jj, then refresh run options.</p>
          {runOptions && <p className="feature-note">Base: <code>{runOptions.base_ref}</code> · <code title={runOptions.base_sha}>{runOptions.base_sha.slice(0, 12)}</code></p>}
          {runOption?.directory && <p className="feature-note">Directory: <code>{runOption.directory}</code></p>}
          {workspaceBlocker && <p className="feature-note" role={current?.error ? "alert" : "status"}>{workspaceBlocker}</p>}
          {(current?.error || runOptions) && <button className="button quiet-button" type="button" disabled={!!busy}
            onClick={() => { setLoaded(undefined); setFailure(null); setRefresh((value) => value + 1); }}>Refresh run options</button>}
        </div>}
        {runner === "pi" && <label>Pi permissions
          <select disabled={supervisor || !!busy || !canExecute} value={canExecute && docker ? "docker" : "files"}
            onChange={(event) => setDocker(event.target.value === "docker")}>
            <option value="files">Files only</option>
            <option value="docker">Allow all commands in Docker</option>
          </select>
        </label>}
      </div>
      {runner === "pi" && <p className="feature-note">{!canExecute
        ? "Select a Kata-managed worktree to allow Docker commands."
        : docker ? "Implementation and repairs can run any shell command in a disposable container with network access. Project files can be sent over the network. Automatic continuations keep this permission. Reviews stay read-only and checks stay offline."
        : "Pi can read and edit project files. Shell commands are disabled."}</p>}
      {runners.length > 0 && !runnable && <p className="feature-note">Install or select an available runner on the API host.</p>}
      {supervisor ? <p className="feature-note"><strong>Supervisor runs one feature at a time.</strong> It uses bounded repairs and two independent reviews, then approves and commits verified outcomes locally. Earlier commits remain if a later requirement fails. No push or deployment.</p> : <>
      <label className="god-mode-option"><input type="checkbox" checked={godMode} disabled={!!busy}
        onChange={(event) => setGodMode(event.target.checked)} />
        <span><strong>God mode</strong> — automatically diagnose, retry and repair failures within budget. Ordinary feature runs still require your final approval.</span></label>
      <label className="god-mode-option"><input type="checkbox" checked={superGodMode} disabled={!!busy}
        onChange={(event) => setSuperGodMode(event.target.checked)} />
        <span><strong>Super God Mode</strong> — includes God mode and adds a separate supervisor when repairs get stuck. It can change the repair plan within your approved scope.</span></label></>}
      <FeatureRoleModels flow={flow} runner={runner} available={runnable} nodeModels={nodeModels} onChange={onNodeModels} />
      {importing ? <OpenSpecImport project={selected?.id} busy={!!busy} contractReady={contractReady}
        launchBlocker={!selected ? (roots.length ? "Use Add workspace to select the Git checkout to change. Your requirement selection will be kept." :
          "No delivery workspace is configured. Open Add workspace to see how to enable the folder browser.") :
          !runnable ? "Select an available runner to start delivery." :
            supervisor && runOptions?.base_ref === "jj:@" ? "Supervisor requires a commit-capable jj:@- workspace." : workspaceBlocker ?? contractBlocker}
        supervisor={supervisor}
        onLaunch={(openspec, supervise) => void launch({ openspec }, supervise)} /> : <div className="spec-workspace">
        <form className="spec-chat" onSubmit={draft}>
          <h3>Draft with chat</h3>
          {messages.length > 0 && <ol className="spec-messages" aria-live="polite">
            {messages.map(({ role, text }, index) => <li key={index} className={role}>
              <strong>{role === "user" ? "You" : "Assistant"}</strong><p>{text}</p>
            </li>)}
          </ol>}
          <label>What should change?<textarea rows={3} maxLength={4000} value={prompt} disabled={!!busy}
            onChange={(event) => setPrompt(event.target.value)} /></label>
          <button className="button quiet-button" type="submit" disabled={!prompt.trim() || !runnable || !!busy}>
            <Send size={15} />{busy === "draft" ? "Drafting…" : "Send prompt"}
          </button>
        </form>
        <form onSubmit={(event) => {
          event.preventDefault();
          if (validSpec) void launch({ spec });
        }}>
          <h3>Edit requirements</h3>
          <fieldset disabled={!!busy}>
            <label>Title<input required maxLength={120} value={title} onChange={(event) => setTitle(event.target.value)} /></label>
            <label>Feature brief<textarea required rows={3} maxLength={8000} value={brief}
              onChange={(event) => setBrief(event.target.value)} /></label>
            <label>Acceptance criteria <span>One per line · up to 12</span><textarea required rows={4} maxLength={6012}
              value={criteria} onChange={(event) => setCriteria(event.target.value)} /></label>
            <div className="feature-intake-actions">
              {selected && <span>{selected.draft_pr ? "Handoff via draft pull request" : "Handoff via verified patch"}</span>}
              <button className="button primary" type="submit" disabled={!selected || !runnable || !validSpec || !!workspaceBlocker || !contractReady || !!contractBlocker}>
                <Play size={15} fill="currentColor" />{busy === "launch" ? "Starting…" : "Start feature"}
              </button>
            </div>
          </fieldset>
        </form>
      </div>}
      {failure && <p className="feature-note" role="alert">{failure}</p>}
      {onboarding && selected && <ProjectOnboarding project={selected} status={currentContract?.status}
        onClose={() => setOnboarding(false)}
        onRefresh={() => { setContract(undefined); setContractRefresh((value) => value + 1); }} />}
    </section>
  );
}

function FeatureRoleModels({ flow, runner, available, nodeModels, onChange }: {
  flow: WorkflowGraph;
  runner: Runner;
  available: boolean;
  nodeModels: NodeModels;
  onChange: (models: NodeModels) => void;
}) {
  const roles = [
    { name: "Planner", handler: "feature_plan", hint: "Design and task breakdown" },
    { name: "Implementer", handler: "feature_implement", hint: "Primary code changes" },
    { name: "Acceptance reviewer", handler: "feature_review", focus: "acceptance", hint: "Checks requirements and regressions; consider a different model from the implementer." },
    { name: "Maintainability reviewer", handler: "feature_review", focus: "maintainability", hint: "Independent correctness review; consider a different model from the implementer and first reviewer." },
    { name: "Repair agent", handler: "feature_repair", hint: "Fixes verification or review findings" },
  ];
  const configured = roles.flatMap((role) => {
    const node = Object.entries(flow.nodes).find(([, spec]) => spec.handler === role.handler &&
      (!role.focus || spec.params.focus === role.focus));
    return node ? [{ ...role, nodeId: node[0] }] : [];
  });
  return <section className="feature-role-models" aria-labelledby="role-model-heading">
    <h3 id="role-model-heading">Choose models for the workflow</h3>
    <p className="feature-note">Suggested setup: use a capable reasoning model for planning and implementation, a different model for each independent reviewer, and a faster model for repairs. Choose Runner default or assign any available model to each role below.</p>
    <div className="feature-role-model-grid">{configured.map(({ name, hint, nodeId }) =>
      <div className="feature-role-model" key={nodeId}>
        <strong>{name}</strong><span>{hint}</span>
        <NodeModelConfig runner={runner} available={available} choice={nodeModels[nodeId]}
          ariaLabel={`${name} model settings`} hint="Applies to this role for the new run." onChange={(choice) => {
            const next = { ...nodeModels };
            if (choice) next[nodeId] = choice;
            else delete next[nodeId];
            onChange(next);
          }} />
      </div>)}
    </div>
  </section>;
}

function WorkspaceForm({ roots, onSaved }: { roots: string[]; onSaved: (project: FeatureProject) => void }) {
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [browsing, setBrowsing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.addWorkspace(name, path));
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not add this workspace.");
    } finally {
      setBusy(false);
    }
  }

  return <form className="workspace-registration" onSubmit={save}>
    <p className="feature-note">Choose a Git checkout under {roots.join(" or ")} on the API host.</p>
    <label>Workspace name<input value={name} onChange={(event) => setName(event.target.value)} maxLength={100} required /></label>
    <label>Root directory<input value={path} onChange={(event) => setPath(event.target.value)}
      maxLength={1024} placeholder={roots[0] + "/project"} required /></label>
    <button type="button" className="button quiet-button" aria-expanded={browsing} disabled={busy}
      onClick={() => setBrowsing(!browsing)}>{browsing ? "Close folder browser" : "Browse project folders"}</button>
    {browsing && <WorkspaceBrowser roots={roots} disabled={busy} onSelect={(selected) => {
      setPath(selected);
      if (!name.trim()) setName(selected.split("/").at(-1)?.slice(0, 100) || "Workspace");
      setBrowsing(false);
    }} />}
    <button type="submit" className="button primary" disabled={busy || !name.trim() || !path.trim()}>
      {busy ? "Adding…" : "Use workspace"}
    </button>
    {error && <p className="feature-note" role="alert">{error}</p>}
  </form>;
}
