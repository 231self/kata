import { useEffect, useState, type MouseEvent } from "react";
import { ExternalLink, FileDiff } from "lucide-react";
import { api, type FeatureOutcome } from "./api";
import { ReadableText } from "./ReadableText";

const requirementLabels = { verified: "Verified", blocked: "Blocked", not_verified: "Not verified" };
const fileLabels: Record<string, string> = { A: "Added", M: "Modified", D: "Deleted", R: "Renamed", C: "Copied", T: "Type changed" };
const handoffLabels = {
  patch: "Verified patch made available for download",
  apply: "Applied to the source checkout",
  commit: "Applied and committed to the source checkout",
  pr: "Published as a draft pull request",
};
const specProgressLabels = {
  updated: "Updated",
  skipped: "Skipped",
  failed: "Failed",
  not_recorded: "Not recorded",
};

export function RunOutcome({ runId, updatedAt, onArtifact }: {
  runId: string;
  updatedAt: string;
  onArtifact: (id: string) => void;
}) {
  const [outcome, setOutcome] = useState<FeatureOutcome>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    api.featureOutcome(runId, controller.signal).then((summary) => {
      if (controller.signal.aborted) return;
      setOutcome(summary);
      setError(undefined);
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [runId, updatedAt]);

  if (error) return <p className="run-outcome" role="alert">{error}</p>;
  if (!outcome) return <p className="run-outcome" role="status">Loading outcome…</p>;
  const { requirements, evidence, out_of_scope: excluded, handoff, spec_progress: specProgress,
    files, file_count: fileCount, base, candidate } = outcome;
  return <section className="run-outcome" aria-label="Run outcome">
    <div>
      <h3>Requirements</h3>
      <p className="feature-note">Verification uses passing checks and both reviews on the final candidate.</p>
      {!requirements.length && <p className="feature-note">No requirements were saved for this run.</p>}
      <ul className="outcome-requirements">
        {requirements.map(({ id, name, status, findings }) => <li key={id}>
          <div className="outcome-requirement-meta">
            <code>{id}</code>
            <span className={`outcome-status outcome-${status}`}>{requirementLabels[status]}</span>
          </div>
          <ReadableText text={name} className="outcome-requirement-copy" />
          {findings.length > 0 && <details>
            <summary>{findings.length} review {findings.length === 1 ? "finding" : "findings"}</summary>
            <ul>{findings.map(({ reviewer, path, line, message }, index) => <li key={index}>
              <p>{message}</p><small>{reviewer} · <code>{path}:{line}</code></small>
            </li>)}</ul>
          </details>}
        </li>)}
      </ul>
      {evidence.length > 0 && <div className="outcome-evidence" aria-label="Verification evidence">
        {evidence.map(({ id, label }) => <button className="button" type="button" key={id} onClick={() => onArtifact(id)}>{label}</button>)}
      </div>}
      {excluded.length > 0 && <details className="outcome-excluded" open>
        <summary>Out of scope · {excluded.length}</summary>
        <ul>{excluded.map(({ id, name, path }) => <li key={id}>{name} <small>{path}</small></li>)}</ul>
      </details>}
    </div>
    <div>
      <h3>Changed files{fileCount !== null ? ` · ${fileCount}` : ""}</h3>
      {base && candidate && <p className="feature-note">Saved base <code title={base}>{base.slice(0, 8)}</code> → candidate <code title={candidate}>{candidate.slice(0, 8)}</code></p>}
      {files === null ? <p className="feature-note">{candidate ? "The saved comparison is unavailable." : "No candidate was saved."}</p> :
        files.length === 0 ? <p className="feature-note">No file changes between the saved commits.</p> :
          <ul className="outcome-files">{files.map((entry, index) =>
            <OutcomeFile key={index} runId={runId} index={index} entry={entry} />)}</ul>}
      {files && fileCount !== null && files.length < fileCount && <p className="feature-note">Showing the first {files.length} files.</p>}
    </div>
    <div>
      <h3>Handoff</h3>
      <p className="feature-note">{handoff ? handoffLabels[handoff] : candidate ? "Saved candidate only. No completed handoff." : "No completed handoff."}</p>
      {handoff === "pr" && outcome.pull_request && <a href={outcome.pull_request} target="_blank" rel="noreferrer">View draft pull request</a>}
    </div>
    <div>
      <h3>Spec progress</h3>
      <p className="feature-note">
        <span className={`outcome-spec-status outcome-spec-${specProgress.status}`}>
          {specProgressLabels[specProgress.status]}
        </span>
        {specProgress.path && <> · <code>{specProgress.path}</code></>}
      </p>
      {specProgress.reason && <p className="feature-note">{specProgress.reason}</p>}
      {specProgress.requirements.length > 0 && <ul className="outcome-spec-list">
        {specProgress.requirements.map((requirement) => <li key={requirement.id}>
          Requirement {requirement.id} — {requirement.name}
        </li>)}
      </ul>}
      {specProgress.checked_tasks.length > 0 && <details className="outcome-excluded">
        <summary>Checked tasks · {specProgress.checked_tasks.length}</summary>
        <ul>{specProgress.checked_tasks.map((task, index) => <li key={index}>{task.line}</li>)}</ul>
      </details>}
    </div>
  </section>;
}

function OutcomeFile({ runId, index, entry }: {
  runId: string; index: number; entry: NonNullable<FeatureOutcome["files"]>[number];
}) {
  const [open, setOpen] = useState(false);
  const [opening, setOpening] = useState<"editor" | "diff" | null>(null);
  const [note, setNote] = useState<string>();
  const [openError, setOpenError] = useState<string>();
  async function openInEditor(event: MouseEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (opening) return;
    setOpening("editor");
    setOpenError(undefined);
    setNote(undefined);
    try {
      const result = await api.openOutcomeFile(runId, index);
      setNote(`Opened ${result.opened} in your default editor.`);
    } catch (failure) {
      setOpenError(failure instanceof Error ? failure.message : "Could not open the file.");
    } finally {
      setOpening(null);
    }
  }
  async function openDiff(event: MouseEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (opening) return;
    setOpening("diff");
    setOpenError(undefined);
    setNote(undefined);
    try {
      const result = await api.openOutcomeDiff(runId, index);
      setNote(`Opened diff for ${result.opened} in the default diff viewer.`);
    } catch (failure) {
      setOpenError(failure instanceof Error ? failure.message : "Could not open the diff.");
    } finally {
      setOpening(null);
    }
  }
  return <li><details onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>
      <span className="outcome-file-summary">
        <span className="outcome-file-status">{fileLabels[entry.status] ?? "Changed"}</span>
        {" "}<code>{entry.previous && `${entry.previous} → `}{entry.path}</code>
        {entry.status !== "D" && <button type="button" className="outcome-open-button" disabled={opening !== null}
          aria-label={`Open ${entry.path} in default editor`} title={opening === "editor" ? "Opening…" : "Open in default editor"}
          onClick={openInEditor}>
          <ExternalLink size={13} aria-hidden="true" />
        </button>}
        <button type="button" className="outcome-open-button" disabled={opening !== null}
          aria-label={`Open diff for ${entry.path} in default diff viewer`}
          title={opening === "diff" ? "Opening…" : "Open diff in default diff viewer"} onClick={openDiff}>
          <FileDiff size={13} aria-hidden="true" />
        </button>
      </span>
    </summary>
    {note && <p className="feature-note outcome-open-note" role="status">{note}</p>}
    {openError && <p className="feature-note outcome-open-error" role="alert">{openError}</p>}
    {open && <OutcomeDiff runId={runId} index={index} onOpenDiff={openDiff} opening={opening === "diff"} />}
  </details></li>;
}

function OutcomeDiff({ runId, index, onOpenDiff, opening }: {
  runId: string;
  index: number;
  onOpenDiff: (event: MouseEvent<HTMLButtonElement>) => void;
  opening: boolean;
}) {
  const [state, setState] = useState<{ text: string; truncated: boolean }>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    api.featureOutcomeDiff(runId, index, controller.signal).then((diff) => {
      if (!controller.signal.aborted) setState(diff);
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [runId, index]);
  return <div className="outcome-diff">
    <div className="outcome-diff-toolbar">
      <span>Diff preview</span>
      <button type="button" className="outcome-diff-open" disabled={opening} onClick={onOpenDiff}>
        <FileDiff size={12} aria-hidden="true" /> {opening ? "Opening…" : "Open in default diff viewer"}
      </button>
    </div>
    {error ? <p role="alert">{error}</p> : state ? <>
      {state.truncated && <p className="feature-note">Diff preview truncated.</p>}
      <pre>{state.text || "No text diff available."}</pre>
    </> : <p role="status">Loading diff…</p>}
  </div>;
}
