import { useEffect, useState } from "react";
import { api, runLabels, type RunChainEntry } from "./api";
import { runDisplayTitle, runHeading } from "./runTitle";

const strategyLabels: Record<string, string> = {
  direct: "Direct repair",
  root_cause: "Root-cause investigation",
  stuck_recovery: "Stuck repair escalation",
  fix_checks: "Check failure repair",
  supervisor: "Supervisor-directed repair",
};
const correctionLabels: Record<string, string> = {
  reported: "reported",
  repair_attempted: "repair attempted",
  still_failing: "still failing",
  resolved: "resolved",
};

export function RunChain({ runId, updatedAt, onSelect }: {
  runId: string;
  updatedAt: string;
  onSelect: (id: string) => void;
}) {
  const [runs, setRuns] = useState<RunChainEntry[]>();
  const [error, setError] = useState<string>();

  useEffect(() => {
    const controller = new AbortController();
    api.runChain(runId, controller.signal).then((chain) => {
      if (controller.signal.aborted) return;
      setRuns(chain.runs);
      setError(undefined);
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [runId, updatedAt]);

  if (error) return <p className="run-chain" role="alert">{error}</p>;
  if (!runs) return <p className="run-chain" role="status">Loading run chain…</p>;
  return <section className="run-chain" aria-label="Run chain">
    <h3>Workflow of workflows</h3>
    <p className="feature-note">This chain follows automatic continuations, retries and God mode handoffs from the original run.</p>
    <ol className="run-chain-list">
      {runs.map((entry, index) => <li key={entry.id} className={entry.id === runId ? "is-current" : undefined}>
        <span className="run-chain-index">{index + 1}</span>
        <div className="run-chain-copy">
          <div className="run-chain-title">
            <span className={`run-status status-${entry.status}`}><i />{runLabels[entry.status]}</span>
            <strong title={runDisplayTitle(entry)}>{runHeading(entry)}</strong>
            <code title={entry.id}>{entry.id.slice(0, 8)}</code>
            {entry.id === runId && <em className="history-current">Viewing</em>}
          </div>
          <small>
            {entry.lineage ? `Continued from ${entry.lineage.source_run.slice(0, 8)}` : "Original run"}
            {entry.lineage?.source_unavailable && " (parent history unavailable)"}
            {" · "}{entry.step_count} steps
            {entry.god_mode && ` · ${entry.super_god_mode ? "Super God Mode" : "God mode"}${entry.god_attempts ? ` · attempt ${Math.min(entry.god_attempts + 1, 3)} of 3` : ""}`}
          </small>
          {entry.god_event?.action && <p>{entry.god_event.action} started automatically{entry.god_event.attempt ? ` (attempt ${entry.god_event.attempt} of 3)` : ""}.</p>}
          {entry.god_event?.reason && <p>{entry.god_event.reason}</p>}
          {entry.supervisor && <div className="run-chain-repair">
            <strong>Super God Mode diagnosis</strong>
            <p>{entry.supervisor.diagnosis}</p>
            {entry.supervisor.candidate && <small>Starting candidate {entry.supervisor.candidate.slice(0, 8)}</small>}
            {!!entry.supervisor.steps?.length && <ol>
              {entry.supervisor.steps.map((step, index) => <li key={index}>{step}</li>)}
            </ol>}
            {entry.supervisor.verification && <p>Verification: {entry.supervisor.verification}</p>}
            {entry.supervisor.spec_change && <p>Proposed spec change: {entry.supervisor.spec_change}. Edit the requirements to start a new run.</p>}
          </div>}
          {entry.repairs.map((repair, repairIndex) => <div className="run-chain-repair" key={`${entry.id}-repair-${repairIndex}`}>
            <strong>{strategyLabels[repair.strategy ?? ""] ?? "Repair"} {repair.attempt ?? repairIndex + 1}</strong>
            <small>{repair.changed_paths.length ? `Changed ${repair.changed_paths.join(", ")}` : "No changed files recorded"}</small>
            {repair.corrections.length > 0 && <ul>
              {repair.corrections.slice(0, 6).map((correction, correctionIndex) => <li key={`${correction.id ?? correctionIndex}`}>
                <code>{correction.criterion ?? "finding"}</code> {correction.requested_outcome ?? "Requested correction"}
                <em>{correctionLabels[correction.status] ?? correction.status}</em>
              </li>)}
            </ul>}
          </div>)}
          {entry.blockers && <small className="run-chain-blockers">
            Latest review candidate {entry.blockers.commit_sha?.slice(0, 8) ?? "unknown"}:
            {" "}{entry.blockers.open} open{entry.blockers.recurring ? ` (${entry.blockers.recurring} recurring)` : ""}
            {" "}· {entry.blockers.resolved} resolved
            {entry.blockers.partial_reviewers.length > 0 && ` · waiting for valid ${entry.blockers.partial_reviewers.join(" and ")} evidence`}
          </small>}
          {entry.error && <p className="history-error" title={entry.error}>{entry.error}</p>}
        </div>
        {entry.id !== runId && <button className="button" type="button" onClick={() => onSelect(entry.id)}>Open run</button>}
      </li>)}
    </ol>
  </section>;
}
