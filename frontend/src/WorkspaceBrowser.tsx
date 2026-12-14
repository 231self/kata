import { useEffect, useState } from "react";
import { api, type WorkspaceDirectory } from "./api";

export function WorkspaceBrowser({ roots, disabled, onSelect }: {
  roots: string[];
  disabled: boolean;
  onSelect: (path: string) => void;
}) {
  const [root, setRoot] = useState(roots[0]);
  const [path, setPath] = useState(roots[0]);
  const [directory, setDirectory] = useState<WorkspaceDirectory | null>(null);
  const [error, setError] = useState<string | null>(null);

  function navigate(next: string) {
    if (next === path) return;
    setDirectory(null);
    setError(null);
    setPath(next);
  }

  useEffect(() => {
    const controller = new AbortController();
    api.browseWorkspace(path, controller.signal).then((result) => {
      if (!controller.signal.aborted) setDirectory(result);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [path]);

  return <section className="workspace-browser" aria-label="Browse project folders">
    <label>Approved location<select value={root} disabled={disabled} onChange={(event) => {
      setRoot(event.target.value);
      navigate(event.target.value);
    }}>
      {roots.map((location) => <option key={location}>{location}</option>)}
    </select></label>
    <div className="feature-intake-actions">
      <p className="feature-note">Current folder: <code>{path}</code></p>
      <button className="button quiet-button" type="button" disabled={disabled || !directory?.parent}
        onClick={() => { if (directory?.parent) navigate(directory.parent); }}>Up one folder</button>
    </div>
    {error ? <p className="feature-note" role="alert">{error} <button className="button quiet-button" type="button"
      disabled={disabled || path === root} onClick={() => navigate(root)}>Return to approved location</button></p> :
      !directory ? <p className="feature-note" role="status">Loading folders…</p> : <>
        {directory.folders.length > 0 ? <ul>{directory.folders.map((folder) => <li key={folder}>
          <button className="button quiet-button" type="button" disabled={disabled}
            onClick={() => navigate(`${directory.path === "/" ? "" : directory.path}/${folder}`)}>{folder}</button>
        </li>)}</ul> : <p className="feature-note">No visible subfolders.</p>}
        {directory.limited && <p className="feature-note">Only some folders are shown. Enter the full path if your project isn’t listed.</p>}
        <div className="feature-intake-actions">
          <p className="feature-note">{directory.is_checkout ? "Git checkout found." : "Open a folder that is the root of a Git checkout."}</p>
          <button className="button quiet-button" type="button" disabled={disabled || !directory.is_checkout}
            onClick={() => onSelect(directory.path)}>Select this folder</button>
        </div>
      </>}
  </section>;
}
