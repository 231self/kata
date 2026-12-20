import { useEffect, useState } from "react";
import { FileCheck2, RefreshCw, X } from "lucide-react";
import { api, type FeatureContractStatus, type FeatureProject } from "./api";

export function ProjectOnboarding({ project, status, onClose, onRefresh }: {
  project: FeatureProject;
  status?: FeatureContractStatus;
  onClose: () => void;
  onRefresh: () => void;
}) {
  const [text, setText] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"validate" | "save" | null>(null);

  useEffect(() => {
    if (!status) return;
    setText(JSON.stringify(status.contract ?? status.template, null, 2));
    setErrors(status.errors);
    setNotice(null);
  }, [project.id, status?.status, status?.sha256]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  function parsed(): unknown | null {
    try {
      const value = JSON.parse(text);
      if (!value || typeof value !== "object" || Array.isArray(value)) {
        setErrors(["Contract must be a JSON object."]);
        return null;
      }
      return value;
    } catch (error) {
      setErrors([error instanceof Error ? `Invalid JSON: ${error.message}` : "Invalid JSON."]);
      return null;
    }
  }

  async function validate(): Promise<unknown | null> {
    const contract = parsed();
    if (!contract) return null;
    setBusy("validate");
    setErrors([]);
    setNotice(null);
    try {
      const result = await api.validateFeatureContract(project.id, contract);
      setErrors(result.errors);
      if (result.valid) setNotice("Contract is valid. Save it to the checkout, then commit it to the project base.");
      return result.valid ? contract : null;
    } catch (error) {
      setErrors([error instanceof Error ? error.message : "Could not validate the contract."]);
      return null;
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    if (!status || status.project !== project.id) {
      setErrors(["Refresh the project contract before saving."]);
      return;
    }
    const contract = await validate();
    if (!contract) return;
    setBusy("save");
    try {
      const saved = await api.saveFeatureContract(project.id, contract, status);
      setNotice(`Saved ${saved.path}. Commit this file to the project base branch before starting a run.`);
      onRefresh();
    } catch (error) {
      setErrors([error instanceof Error ? error.message : "Could not save the contract."]);
    } finally {
      setBusy(null);
    }
  }

  const label = status?.status === "ready" ? "Contract ready" :
    status?.status === "uncommitted" ? "Awaiting commit" :
      status?.status === "invalid" ? "Contract invalid" : "Setup required";

  return (
    <div className="bugfix-modal-backdrop" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget && !busy) onClose();
    }}>
      <div className="bugfix-modal onboarding-modal" role="dialog" aria-modal="true" aria-labelledby="onboarding-title">
        <div className="bugfix-modal-header">
          <div className="bugfix-modal-title">
            <FileCheck2 size={20} aria-hidden="true" />
            <div>
              <h2 id="onboarding-title">Project onboarding · {project.name}</h2>
              <p>{project.id} · {label} · <code>.kata/project.json</code></p>
            </div>
          </div>
          <button type="button" className="bugfix-modal-close" aria-label="Close project onboarding" disabled={!!busy} onClick={onClose}>
            <X size={17} />
          </button>
        </div>
        <div className="onboarding-body">
          <p className="feature-note">Review the stack, architecture, slicing limits, definition of done, and fixed candidate checks. The contract must be committed to the project base before a feature run can start.</p>
          {status?.status === "ready" && status.sha256 && <p className="feature-note">Pinned base contract: <code>{status.sha256.slice(0, 16)}…</code></p>}
          {status?.status === "uncommitted" && <p className="feature-note" role="status">A contract file exists in the checkout but is not committed on the configured base branch.</p>}
          <label>Project contract JSON
            <textarea aria-label="Project contract JSON" rows={20} spellCheck={false} value={text} disabled={!!busy}
              onChange={(event) => { setText(event.target.value); setNotice(null); }} />
          </label>
          {errors.length > 0 && <ul className="feature-note onboarding-errors" role="alert">
            {errors.map((error, index) => <li key={index}>{error}</li>)}
          </ul>}
          {notice && <p className="feature-note" role="status">{notice}</p>}
          <div className="bugfix-modal-actions">
            <button type="button" className="button quiet-button" disabled={!!busy}
              onClick={() => { if (status) { setText(JSON.stringify(status.template, null, 2)); setErrors([]); setNotice("Template restored. Review it and validate before saving."); } }}>
              Use detected template
            </button>
            <button type="button" className="button quiet-button" disabled={!!busy} onClick={() => { onRefresh(); }}>
              <RefreshCw size={14} /> Refresh status
            </button>
            <button type="button" className="button quiet-button" disabled={!!busy} onClick={() => void validate()}>
              {busy === "validate" ? "Validating…" : "Validate contract"}
            </button>
            <button type="button" className="button primary" disabled={!!busy} onClick={() => void save()}>
              {busy === "save" ? "Saving…" : "Save contract to checkout"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
