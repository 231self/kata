import { useEffect, useRef, useState } from "react";
import { Play } from "lucide-react";
import { api, type OpenSpecChange, type OpenSpecSelection } from "./api";
import { maxDocumentBytes, readOpenSpecDraft, writeOpenSpecDraft, type OpenSpecDraft } from "./openSpecDraft";

const maxRequirements = 12;

interface ImportActions {
  busy: boolean;
  launchBlocker: string | null;
  onLaunch: (selection: OpenSpecSelection) => void;
}

export function OpenSpecImport({ project, ...actions }: ImportActions & { project?: string }) {
  const [source, setSource] = useState(() => project && !readOpenSpecDraft().markdown ? "workspace" : "markdown");
  const fromWorkspace = source === "workspace" && !!project;
  return <div className="openspec-import">
    {project && <div className="openspec-selection-actions" role="group" aria-label="OpenSpec source">
      <button type="button" className="button quiet-button" aria-pressed={fromWorkspace} disabled={actions.busy}
        onClick={() => setSource("workspace")}>From workspace</button>
      <button type="button" className="button quiet-button" aria-pressed={!fromWorkspace} disabled={actions.busy}
        onClick={() => setSource("markdown")}>Upload or paste Markdown</button>
    </div>}
    {!project && <p className="feature-note">Preview the spec now. To start delivery, you’ll need a registered Git workspace.</p>}
    {fromWorkspace ? <WorkspaceImport key={project} project={project} {...actions} /> :
      <MarkdownImport {...actions} />}
  </div>;
}

function MarkdownImport({ busy, launchBlocker, onLaunch }: ImportActions) {
  const [draft, setDraft] = useState(readOpenSpecDraft);
  const [restore] = useState(() => draft.digest ? draft : null);
  const [data, setData] = useState<OpenSpecChange | null>(null);
  const [working, setWorking] = useState(!!restore);
  const [error, setError] = useState<string | null>(null);
  const [storageFailed, setStorageFailed] = useState(false);
  const { markdown } = draft;
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  function save(next: OpenSpecDraft) {
    setDraft(next);
    setStorageFailed(!writeOpenSpecDraft(next));
  }

  useEffect(() => {
    if (!restore) return;
    const controller = new AbortController();
    api.previewOpenSpec(restore.markdown, controller.signal).then((preview) => {
      if (controller.signal.aborted) return;
      if (preview.digest !== restore.digest) {
        save({ ...restore, digest: preview.digest, picked: [] });
        setError("The parsed requirements changed. Please select the delivery scope again.");
      }
      setData(preview);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message);
    }).finally(() => {
      if (!controller.signal.aborted) setWorking(false);
    });
    return () => controller.abort();
  }, [restore]);

  function update(value: string) {
    save({ markdown: value, digest: null, picked: [] });
    setData(null);
    setError(null);
  }

  async function readFile(file: File) {
    setWorking(true);
    setError(null);
    try {
      if (file.size > maxDocumentBytes) throw new Error("Choose a Markdown file of up to 32 KiB.");
      const value = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      if (mounted.current) update(value);
    } catch (error) {
      if (mounted.current) setError(error instanceof Error ? error.message : "Could not read the Markdown file.");
    } finally {
      if (mounted.current) setWorking(false);
    }
  }

  async function preview() {
    setWorking(true);
    setData(null);
    setError(null);
    try {
      if (new TextEncoder().encode(markdown).length > maxDocumentBytes) throw new Error("Use up to 32 KiB of Markdown.");
      const parsed = await api.previewOpenSpec(markdown);
      if (!mounted.current) return;
      save({ ...draft, digest: parsed.digest, picked: parsed.digest === draft.digest ? draft.picked : [] });
      setData(parsed);
    } catch (error) {
      if (mounted.current) setError(error instanceof Error ? error.message : "Could not preview the OpenSpec requirements.");
    } finally {
      if (mounted.current) setWorking(false);
    }
  }

  return <>
    <form onSubmit={(event) => {
      event.preventDefault();
      if (markdown.trim() && !working && !busy) void preview();
    }}>
      <fieldset disabled={busy || working}>
        <div id="openspec-markdown-help" className="feature-note">
          <strong>Use only the capability’s <code>spec.md</code>.</strong> For an existing change, find it at{" "}
          <code>openspec/changes/&lt;change&gt;/specs/&lt;capability&gt;/spec.md</code>.
          Don’t upload or paste <code>proposal.md</code>, <code>design.md</code>, or <code>tasks.md</code>.
        </div>
        <label>Choose spec.md<input type="file" accept=".md,.markdown,text/markdown" aria-describedby="openspec-markdown-help" onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) void readFile(file);
        }} /></label>
        <label>Paste spec.md contents<textarea rows={7} maxLength={maxDocumentBytes} value={markdown} aria-describedby="openspec-markdown-help" onChange={(event) => update(event.target.value)}
          placeholder={"## ADDED Requirements\n\n### Requirement: Export invoices\nThe system SHALL export selected invoices as CSV."} /></label>
        <div className="openspec-selection-actions">
          <button type="submit" className="button quiet-button" disabled={!markdown.trim()}>
            {working ? "Reading…" : "Preview requirements"}
          </button>
          {markdown && <button type="button" className="button quiet-button" onClick={() => update("")}>Clear saved draft</button>}
        </div>
        {markdown && <p className="feature-note" role="status">{storageFailed ? "Browser storage is unavailable. This draft may not survive a reload." :
          "Draft and requirement selection are saved in this browser."}</p>}
      </fieldset>
    </form>
    {error && <p className="feature-note" role="alert">{error}</p>}
    {data && <RequirementPicker key={data.digest} data={data} busy={busy} launchBlocker={launchBlocker}
      initialPicked={draft.picked} onSelectionChange={(picked) => save({ ...draft, picked })}
      onPick={(requirements) => onLaunch({ change: "imported-spec", digest: data.digest, requirements, markdown })} />}
  </>;
}

function WorkspaceImport({ project, ...actions }: ImportActions & { project: string }) {
  const [changes, setChanges] = useState<string[] | null>(null);
  const [change, setChange] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.openSpecChanges(project, controller.signal).then(({ changes }) => {
      if (!controller.signal.aborted) setChanges(changes);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [project, reload]);

  return <>
    <p className="feature-note">Choose a change from this checkout’s <code>openspec/changes/</code> or <code>docs/openspec/changes/</code> directory. Only selected requirements and their scenarios will be delivered.</p>
    <div className="feature-intake-actions">
      <label>Existing OpenSpec change<select value={change} disabled={actions.busy || !changes?.length}
        onChange={(event) => setChange(event.target.value)}>
        <option value="">{changes?.length === 0 ? "No active changes found" : changes ? "Choose a change" : "Loading changes…"}</option>
        {changes?.map((name) => <option key={name}>{name}</option>)}
      </select></label>
      <button className="button quiet-button" type="button" disabled={actions.busy} onClick={() => {
        setChanges(null);
        setChange("");
        setError(null);
        setReload((value) => value + 1);
      }}>Reload changes</button>
    </div>
    {error ? <p className="feature-note" role="alert">{error}</p> : !changes ? <p className="feature-note" role="status">Loading OpenSpec changes…</p> :
      !changes.length && <p className="feature-note">No active OpenSpec changes found in this checkout.</p>}
    {change && <WorkspaceRequirements key={change} project={project} change={change} {...actions} />}
  </>;
}

function WorkspaceRequirements({ project, change, busy, launchBlocker, onLaunch }: ImportActions & {
  project: string;
  change: string;
}) {
  const [data, setData] = useState<OpenSpecChange | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.openSpecChange(project, change, controller.signal).then((data) => {
      if (!controller.signal.aborted) setData(data);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [project, change]);

  if (error) return <p className="feature-note" role="alert">{error}</p>;
  if (!data) return <p className="feature-note" role="status">Loading requirements…</p>;
  return <RequirementPicker data={data} busy={busy} launchBlocker={launchBlocker}
    onPick={(requirements) => onLaunch({ change, digest: data.digest, requirements })} />;
}

function RequirementPicker({ data, busy, launchBlocker, initialPicked = [], onSelectionChange, onPick }: Pick<ImportActions, "busy" | "launchBlocker"> & {
  data: OpenSpecChange;
  initialPicked?: number[];
  onSelectionChange?: (ids: number[]) => void;
  onPick: (ids: number[]) => void;
}) {
  const [picked, setPicked] = useState(() => initialPicked.filter((id) => data.requirements.some((item) => item.id === id)));
  function select(ids: number[]) {
    setPicked(ids);
    onSelectionChange?.(ids);
  }
  return <form onSubmit={(event) => {
    event.preventDefault();
    if (picked.length && !busy && !launchBlocker) onPick(picked);
  }}>
    <fieldset disabled={busy} className="openspec-requirements">
      <legend>Requirements to deliver</legend>
      <div className="feature-intake-actions">
        <span className="feature-note" role="status">{picked.length} of {data.requirements.length} selected · Up to {maxRequirements} per run</span>
        <div className="openspec-selection-actions">
          {data.requirements.length <= maxRequirements && <button type="button" className="button quiet-button"
            disabled={picked.length === data.requirements.length} onClick={() => select(data.requirements.map(({ id }) => id))}>
            Select all
          </button>}
          <button type="button" className="button quiet-button" disabled={!picked.length} onClick={() => select([])}>Clear selection</button>
        </div>
      </div>
      <ul>
        {data.requirements.map(({ id, name, path, operation, markdown }) => {
          const checked = picked.includes(id);
          return <li key={id}>
            <label><input type="checkbox" checked={checked} disabled={!checked && picked.length >= maxRequirements}
              onChange={() => select(checked ? picked.filter((value) => value !== id) : [...picked, id])} />
              {name} <span>{operation} · {path}</span>
            </label>
            <details><summary>View requirement</summary><pre>{markdown}</pre></details>
          </li>;
        })}
      </ul>
      <div className="feature-intake-actions">
        <button className="button primary" type="submit" disabled={!picked.length || !!launchBlocker || busy}
          aria-describedby={launchBlocker ? "openspec-launch-blocker" : undefined}>
          <Play size={15} fill="currentColor" />{busy ? "Starting…" : "Start feature"}
        </button>
        {launchBlocker && <span id="openspec-launch-blocker" className="feature-note" role="status">{launchBlocker}</span>}
      </div>
    </fieldset>
  </form>;
}
