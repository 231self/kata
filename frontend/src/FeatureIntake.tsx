import { useState, type FormEvent } from "react";
import { FolderPlus, Play, Send } from "lucide-react";
import { api, type FeatureProject, type FeatureSpec, type Runner, type RunnerOption, type SpecMessage, type WorkflowGraph } from "./api";

export function FeatureIntake({ projects, runners, roots, flow, error, onProject, onRun }: {
  projects: FeatureProject[];
  runners: RunnerOption[];
  roots: string[];
  flow: WorkflowGraph;
  error: string | null;
  onProject: (project: FeatureProject) => void;
  onRun: (id: string) => void;
}) {
  const [projectId, setProjectId] = useState("");
  const [runner, setRunner] = useState<Runner>("pi");
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const [criteria, setCriteria] = useState("");
  const [prompt, setPrompt] = useState("");
  const [messages, setMessages] = useState<SpecMessage[]>([]);
  const [busy, setBusy] = useState<"launch" | "draft" | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [addingWorkspace, setAddingWorkspace] = useState(false);
  const selected = projects.find(({ id }) => id === projectId) ?? projects[0];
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

  async function launch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || busy || !runnable || !validSpec) return;
    setBusy("launch");
    setFailure(null);
    try {
      onRun((await api.startFeature(selected.id, spec, runner, flow)).id);
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "Could not start the feature.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="feature-intake" aria-labelledby="feature-spec-title">
      <div className="feature-heading">
        <h2 id="feature-spec-title">OpenSpec change</h2>
        {roots.length > 0 && <button className="button quiet-button" type="button" onClick={() => setAddingWorkspace(!addingWorkspace)}>
          <FolderPlus size={16} />{addingWorkspace ? "Close workspace form" : "Add workspace"}
        </button>}
      </div>
      {error && <p role="alert">{error}</p>}
      {addingWorkspace && <WorkspaceForm roots={roots} onSaved={(project) => {
        onProject(project);
        setProjectId(project.id);
        setAddingWorkspace(false);
      }} />}
      {!selected && !error && <p>{roots.length ? "Add the root directory of a local Git checkout." : "Register a project or enable browser workspace registration on the API host."}</p>}
      <div className="feature-config">
        {selected && <label>Project<select value={selected.id} disabled={!!busy} onChange={(event) => setProjectId(event.target.value)}>
          {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select></label>}
        <label>Runner<select aria-label="Runner" value={runner} disabled={!!busy} onChange={(event) => setRunner(event.target.value as Runner)}>
          {runners.length ? runners.map((option) => <option key={option.id} value={option.id}>
            {option.name}{option.available ? "" : " · unavailable"}
          </option>) : <option value="pi">Pi</option>}
        </select></label>
      </div>
      {runners.length > 0 && !runnable && <p className="quiet">Install or select an available runner on the API host.</p>}
      <div className="spec-workspace">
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
        <form onSubmit={launch}>
          <h3>Edit requirements</h3>
          <fieldset disabled={!!busy}>
            <label>Title<input required maxLength={120} value={title} onChange={(event) => setTitle(event.target.value)} /></label>
            <label>Feature brief<textarea required rows={3} maxLength={8000} value={brief}
              onChange={(event) => setBrief(event.target.value)} /></label>
            <label>Acceptance criteria <span>One per line · up to 12</span><textarea required rows={4} maxLength={6012}
              value={criteria} onChange={(event) => setCriteria(event.target.value)} /></label>
            <div className="feature-intake-actions">
              {selected && <span>{selected.draft_pr ? "Handoff via draft pull request" : "Handoff via verified patch"}</span>}
              <button className="button primary" type="submit" disabled={!selected || !runnable || !validSpec}>
                <Play size={15} fill="currentColor" />{busy === "launch" ? "Starting…" : "Start feature"}
              </button>
            </div>
          </fieldset>
        </form>
      </div>
      {failure && <p role="alert">{failure}</p>}
    </section>
  );
}

function WorkspaceForm({ roots, onSaved }: { roots: string[]; onSaved: (project: FeatureProject) => void }) {
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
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
    <p>Choose a Git checkout under {roots.join(" or ")} on the API host.</p>
    <label>Workspace name<input value={name} onChange={(event) => setName(event.target.value)} maxLength={100} required /></label>
    <label>Root directory<input value={path} onChange={(event) => setPath(event.target.value)}
      maxLength={1024} placeholder={roots[0] + "/project"} required /></label>
    <button type="submit" className="button primary" disabled={busy || !name.trim() || !path.trim()}>
      {busy ? "Adding…" : "Use workspace"}
    </button>
    {error && <p role="alert">{error}</p>}
  </form>;
}
