import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, History as HistoryIcon, RefreshCw, Search, Trash2, X } from "lucide-react";

import {
  api, handoffLabels, runnerLabels, runLabels,
  type RunHistoryEntry, type RunStatus,
} from "./api";
import { runDisplayTitle, runHeading } from "./runTitle";

const deletableStatuses = new Set<RunStatus>(["succeeded", "failed", "rejected", "stopped"]);

const statusFilters: Array<{ id: string; label: string; statuses: RunStatus[] }> = [
  { id: "all", label: "All statuses", statuses: [] },
  { id: "active", label: "Active or awaiting", statuses: ["queued", "running", "needs_decision", "needs_human_input", "waiting_approval", "stopping"] },
  { id: "succeeded", label: "Converged", statuses: ["succeeded"] },
  { id: "failed", label: "Failed or declined", statuses: ["failed", "rejected"] },
  { id: "stopped", label: "Stopped", statuses: ["stopped"] },
];

const lineageLabels: Record<string, string> = {
  proceed: "Continued from",
  retry: "Retried from",
  resume: "Checkpoint from",
};

function parseDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatTime(value: string) {
  const date = parseDate(value);
  return date ? date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : value;
}

function formatDateTime(value: string) {
  const date = parseDate(value);
  return date ? date.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  }) : value;
}

function formatDuration(start: string, end: string) {
  const from = parseDate(start);
  const to = parseDate(end);
  if (!from || !to) return "";
  const seconds = Math.max(0, Math.round((to.getTime() - from.getTime()) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  if (minutes < 60) return remainder ? `${minutes}m ${remainder}s` : `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours}h ${rest}m` : `${hours}h`;
}

function dayKey(value: string) {
  const date = parseDate(value);
  if (!date) return "Unknown date";
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function dayHeading(key: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(key)) return key;
  const [year, month, day] = key.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  const same = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (same(date, today)) return `Today · ${date.toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;
  if (same(date, yesterday)) return `Yesterday · ${date.toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;
  return date.toLocaleDateString(undefined, { weekday: "short", year: "numeric", month: "short", day: "numeric" });
}

function truncate(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

export function RunHistory({ entries, loading, currentRunId, onSelect, onClose, onRefresh, onDeleted }: {
  entries: RunHistoryEntry[];
  loading: boolean;
  currentRunId: string | null;
  onSelect: (id: string) => void;
  onClose: () => void;
  onRefresh: () => void;
  onDeleted: (ids: string[]) => void;
}) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [project, setProject] = useState("all");
  const [workflow, setWorkflow] = useState("all");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmDelete, setConfirmDelete] = useState<{ ids: string[]; all: boolean } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const finishedCount = useMemo(() => entries.filter(({ status: value }) => deletableStatuses.has(value)).length, [entries]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        if (confirmDelete && !deleting) setConfirmDelete(null);
        else onClose();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, confirmDelete, deleting]);

  useEffect(() => {
    const valid = new Set(entries.filter(({ status: value }) => deletableStatuses.has(value)).map(({ id }) => id));
    setSelected((current) => {
      const next = new Set([...current].filter((id) => valid.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [entries]);

  function toggleSelected(id: string) {
    setNotice(null);
    setDeleteError(null);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function performDelete() {
    if (!confirmDelete || deleting) return;
    setDeleting(true);
    setDeleteError(null);
    setNotice(null);
    try {
      const result = confirmDelete.all
        ? await api.deleteRuns({ all: true })
        : await api.deleteRuns({ ids: confirmDelete.ids });
      const removed = new Set(result.deleted);
      setSelected((current) => new Set([...current].filter((id) => !removed.has(id))));
      setExpanded((current) => new Set([...current].filter((id) => !removed.has(id))));
      setConfirmDelete(null);
      if (removed.size) onDeleted(result.deleted);
      if (result.skipped.length) {
        setNotice(`Deleted ${removed.size} run${removed.size === 1 ? "" : "s"}. Kept ${result.skipped.length} active or unavailable run${result.skipped.length === 1 ? "" : "s"}.`);
      } else if (removed.size) {
        setNotice(`Deleted ${removed.size} run${removed.size === 1 ? "" : "s"}.`);
      } else {
        setNotice("There are no finished runs to delete.");
      }
    } catch (failure) {
      setDeleteError(failure instanceof Error ? failure.message : "Could not delete run history.");
    } finally {
      setDeleting(false);
    }
  }

  const projects = useMemo(() => {
    const known = new Map<string, string>();
    for (const entry of entries) if (entry.project) known.set(entry.project.id, entry.project.name);
    return [...known.entries()];
  }, [entries]);

  const workflows = useMemo(() => {
    const known = new Map<string, string>();
    for (const entry of entries) known.set(entry.graph_id, entry.graph_name ?? entry.graph_id);
    return [...known.entries()];
  }, [entries]);

  const visible = useMemo(() => entries.filter((entry) => {
    const group = statusFilters.find(({ id }) => id === status);
    if (group?.statuses.length && !group.statuses.includes(entry.status)) return false;
    if (project !== "all" && entry.project?.id !== project) return false;
    if (workflow !== "all" && entry.graph_id !== workflow) return false;
    const needle = query.trim().toLowerCase();
    if (!needle) return true;
    const haystack = [
      entry.id, entry.title, entry.run_title, entry.graph_id, entry.graph_name, entry.project?.name, entry.project?.id,
      entry.error, entry.openspec_change, entry.runner,
      ...entry.approvals.flatMap((approval) => [approval.node_id, approval.actor, approval.reason, approval.status]),
    ].filter(Boolean).join(" ").toLowerCase();
    return haystack.includes(needle);
  }), [entries, status, project, workflow, query]);

  const groups = useMemo(() => {
    const buckets = new Map<string, RunHistoryEntry[]>();
    for (const entry of visible) {
      const key = dayKey(entry.created_at);
      buckets.set(key, [...(buckets.get(key) ?? []), entry]);
    }
    return [...buckets.entries()];
  }, [visible]);

  function toggle(id: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="history-backdrop" onClick={onClose}>
      <aside className="history-panel" role="dialog" aria-modal="true" aria-label="Run history"
        onClick={(event) => event.stopPropagation()}>
        <header className="history-header">
          <div className="history-title">
            <HistoryIcon size={17} /><h2>Run history</h2>
            <span className="history-total" data-testid="history-total">{entries.length}</span>
          </div>
          <div className="history-actions">
            <button className="history-icon-button" type="button" aria-label="Refresh history"
              onClick={onRefresh} disabled={loading}>
              <RefreshCw size={15} className={loading ? "is-spinning" : undefined} />
            </button>
            <button className="history-icon-button" type="button" aria-label="Close run history" onClick={onClose}>
              <X size={17} />
            </button>
          </div>
        </header>
        <div className="history-filters">
          <label className="history-search">
            <Search size={14} />
            <input value={query} onChange={(event) => setQuery(event.target.value)} autoFocus
              aria-label="Search run history" placeholder="Search id, feature, project, reviewer, error…" />
          </label>
          <div className="history-filter-row">
            <select aria-label="Filter by status" value={status} onChange={(event) => setStatus(event.target.value)}>
              {statusFilters.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
            </select>
            <select aria-label="Filter by project" value={project} onChange={(event) => setProject(event.target.value)}>
              <option value="all">All projects</option>
              {projects.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
            <select aria-label="Filter by workflow" value={workflow} onChange={(event) => setWorkflow(event.target.value)}>
              <option value="all">All workflows</option>
              {workflows.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </div>
        </div>
        <div className="history-toolbar">
          <span className="history-selection">
            {selected.size ? `${selected.size} selected` : `${finishedCount} finished run${finishedCount === 1 ? "" : "s"}`}
          </span>
          <div className="history-toolbar-actions">
            {selected.size > 0 && <button type="button" className="history-link-button" onClick={() => { setSelected(new Set()); setNotice(null); }}>
              Clear
            </button>}
            <button type="button" className="history-action-button" disabled={!selected.size || deleting}
              onClick={() => { setConfirmDelete({ ids: [...selected], all: false }); setNotice(null); setDeleteError(null); }}>
              <Trash2 size={13} />Delete selected
            </button>
            <button type="button" className="history-action-button history-action-danger" disabled={!finishedCount || deleting}
              onClick={() => { setConfirmDelete({ ids: [], all: true }); setNotice(null); setDeleteError(null); }}>
              <Trash2 size={13} />Delete all
            </button>
          </div>
        </div>
        {confirmDelete && <div className="history-confirm" role="alertdialog" aria-label="Confirm deleting run history">
          <AlertTriangle size={17} />
          <div>
            <strong>{confirmDelete.all ? "Delete all finished runs?" : `Delete ${confirmDelete.ids.length} selected run${confirmDelete.ids.length === 1 ? "" : "s"}?`}</strong>
            <p>This removes stored events, artifacts, approvals, and lineage records. Worktrees, local patches, and pull requests are not touched.</p>
          </div>
          <div className="history-confirm-actions">
            <button type="button" className="button" disabled={deleting} onClick={() => setConfirmDelete(null)}>Cancel</button>
            <button type="button" className="button history-danger" disabled={deleting} onClick={() => void performDelete()}>
              {deleting ? "Deleting…" : "Delete"}
            </button>
          </div>
        </div>}
        {(deleteError || notice) && <p className={deleteError ? "history-delete-error" : "history-delete-notice"} role={deleteError ? "alert" : "status"}>
          {deleteError ?? notice}
        </p>}
        <div className="history-body">
          {loading && !entries.length ? <p className="history-empty">Loading runs…</p> :
            !visible.length ? <p className="history-empty">{entries.length ? "No runs match these filters." : "No runs recorded yet."}</p> :
            groups.map(([day, items]) => (
              <section key={day} className="history-group" aria-label={dayHeading(day)}>
                <h3>{dayHeading(day)} <span>{items.length}</span></h3>
                <ol className="history-list">
                  {items.map((entry) => {
                    const open = expanded.has(entry.id);
                    const pending = entry.approvals.filter(({ status: value }) => value === "pending").length;
                    const approved = entry.approvals.filter(({ status: value }) => value === "approved").length;
                    const rejected = entry.approvals.filter(({ status: value }) => ["rejected", "expired"].includes(value)).length;
                    const duration = formatDuration(entry.created_at, entry.updated_at);
                    const deletable = deletableStatuses.has(entry.status);
                    return (
                      <li key={entry.id} className={`history-item${entry.id === currentRunId ? " is-current" : ""}`}
                        data-run-id={entry.id}>
                        <div className="history-row">
                          <label className="history-select" title={deletable ? `Select run ${entry.id.slice(0, 8)}` : "Active runs cannot be deleted"}>
                            <input type="checkbox" checked={selected.has(entry.id)} disabled={!deletable}
                              aria-label={`Select run ${entry.id.slice(0, 8)}`} onChange={() => toggleSelected(entry.id)} />
                          </label>
                          <button type="button" className="history-open" onClick={() => onSelect(entry.id)}
                            aria-label={`Open run ${entry.id.slice(0, 8)}`}>
                            <span className="history-topline">
                              <span className={`run-status status-${entry.status}`}><i />{runLabels[entry.status]}</span>
                              <strong title={runDisplayTitle(entry)}>{runHeading(entry)}</strong>
                              <code>{entry.id.slice(0, 8)}</code>
                              {entry.id === currentRunId && <em className="history-current">Viewing</em>}
                            </span>
                            <span className="history-subline">
                              {entry.project && <span className="history-tag">{entry.project.name}</span>}
                              <span>{entry.graph_id} v{entry.graph_version}</span>
                              {entry.runner && <span>{runnerLabels[entry.runner]}</span>}
                              <time dateTime={entry.created_at}>{formatTime(entry.created_at)}</time>
                              {duration && <span>{duration}</span>}
                            </span>
                            <span className="history-badges">
                              <span>{entry.step_count} steps</span>
                              <span>{entry.artifact_count} artifacts</span>
                              {entry.god_mode && <span className="history-god-mode">
                                {entry.super_god_mode ? "Super God Mode" : "God mode"}{entry.god_attempts ? ` · attempt ${Math.min(entry.god_attempts + 1, 3)} of 3` : ""}
                              </span>}
                              {pending > 0 && <span className="history-pending">{pending} pending</span>}
                              {approved > 0 && <span>{approved} approved</span>}
                              {rejected > 0 && <span className="history-rejected">{rejected} declined</span>}
                              {entry.handoff && <span>{handoffLabels[entry.handoff]}</span>}
                              {entry.lineage && <span>{lineageLabels[entry.lineage.kind]} {entry.lineage.source_run.slice(0, 8)}</span>}
                            </span>
                            {entry.error && <p className="history-error" title={entry.error}>{truncate(entry.error, 200)}</p>}
                          </button>
                          <button type="button" className="history-toggle" aria-expanded={open}
                            aria-label={`${open ? "Hide" : "Show"} details for run ${entry.id.slice(0, 8)}`}
                            onClick={() => toggle(entry.id)}>
                            {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}<span>Details</span>
                          </button>
                        </div>
                        {open && (
                          <div className="history-details">
                            <dl className="history-meta">
                              <div><dt>Run</dt><dd><code>{entry.id}</code></dd></div>
                              <div><dt>Workflow</dt><dd>{entry.graph_id} · v{entry.graph_version}{entry.graph_name ? ` · ${entry.graph_name}` : ""}</dd></div>
                              <div><dt>Mode</dt><dd>{entry.mode}</dd></div>
                              <div><dt>Created</dt><dd><time dateTime={entry.created_at}>{formatDateTime(entry.created_at)}</time></dd></div>
                              <div><dt>Last update</dt><dd><time dateTime={entry.updated_at}>{formatDateTime(entry.updated_at)}</time>{duration ? ` · ${duration}` : ""}</dd></div>
                              <div><dt>Evidence</dt><dd>{entry.step_count} durable steps · {entry.artifact_count} artifacts</dd></div>
                              {entry.project && <div><dt>Project</dt><dd>{entry.project.name} <code>{entry.project.id}</code></dd></div>}
                              {entry.runner && <div><dt>Runner</dt><dd>{runnerLabels[entry.runner]}</dd></div>}
                              {entry.planner_model && <div><dt>Planner model</dt><dd>{entry.planner_model}</dd></div>}
                              {entry.base_sha && <div><dt>Base commit</dt><dd><code title={entry.base_sha}>{entry.base_sha.slice(0, 12)}</code></dd></div>}
                              {entry.openspec_change && <div><dt>OpenSpec change</dt><dd>{entry.openspec_change}</dd></div>}
                              {entry.acceptance_count > 0 && <div><dt>Acceptance criteria</dt><dd>{entry.acceptance_count}</dd></div>}
                            </dl>
                            {Object.keys(entry.node_models).length > 0 && (
                              <div className="history-models">
                                <h4>Step models</h4>
                                <ul>
                                  {Object.entries(entry.node_models).map(([node, choice]) => (
                                    <li key={node}><code>{node}</code><span>{choice.model}{choice.effort ? ` · ${choice.effort}` : ""}</span></li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            {entry.lineage && (
                              <p className="history-lineage">
                                {lineageLabels[entry.lineage.kind]}{" "}
                                <button type="button" disabled={entry.lineage.source_unavailable} onClick={() => onSelect(entry.lineage!.source_run)}>
                                  <code>{entry.lineage.source_run.slice(0, 8)}</code>
                                  {entry.lineage.source_unavailable && " (history unavailable)"}
                                </button>
                              </p>
                            )}
                            {entry.error && (
                              <div className="history-error-full">
                                <h4>Error</h4>
                                <pre>{entry.error}</pre>
                              </div>
                            )}
                            {entry.approvals.length > 0 && (
                              <div className="history-approvals">
                                <h4>Approvals</h4>
                                <ul>
                                  {entry.approvals.map((approval) => (
                                    <li key={approval.id}>
                                      <span className={`decision-status decision-${approval.status}`}>{approval.status}</span>
                                      <div>
                                        <strong>{approval.node_id}</strong>
                                        {approval.actor && <small>{approval.actor}{approval.reason ? ` — ${approval.reason}` : ""}</small>}
                                        {approval.handoff && <small>{handoffLabels[approval.handoff]}</small>}
                                        <small>
                                          Requested {formatDateTime(approval.created_at)}
                                          {approval.decided_at ? ` · decided ${formatDateTime(approval.decided_at)}` : ""}
                                        </small>
                                      </div>
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            <div className="history-detail-actions">
                              <button type="button" className="button" onClick={() => onSelect(entry.id)}>Open in dashboard</button>
                            </div>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </section>
            ))}
        </div>
      </aside>
    </div>
  );
}
