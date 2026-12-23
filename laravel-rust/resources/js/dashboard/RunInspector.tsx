import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  ArrowDownRight, ArrowRight, ArrowUpRight, Box, Check, Circle, Clock3, FileSearch,
  GitCommitHorizontal, History, LockKeyhole, Play, RotateCcw, X,
} from "lucide-react";

import {
  api, eventRoute, handoffLabels, textValue, type Approval, type Artifact, type BlockerLedger, type FeatureProject,
  type Handoff, type InputRequest, type RuntimeEvent, type Snapshot,
  type WorkflowGraph,
} from "./api";
import { checkFailureLabel } from "./checkFailures";
import { formatTokens, statusLabels, type NodeState } from "./graph-state";
import { ReadableData } from "./ReadableData";
import { LiveOutput } from "./LiveOutput";
import { RunChain } from "./RunChain";
import { RunOutcome } from "./RunOutcome";

function timeLabel(value: string) {
  return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })
    .format(new Date(value));
}

function nodeLabel(graph: WorkflowGraph, id: string | null | undefined) {
  return id ? graph.nodes[id]?.label || id : "Workflow";
}

function artifactLabel(artifact: Artifact | undefined, fallback: string) {
  if (!artifact) return fallback.slice(0, 8);
  if (artifact.node_id === "outcome_review") return "Feature outcome review";
  if (artifact.kind === "feature-review-route") return "Review routing evidence";
  const label = artifact.name.replaceAll("_", " ").trim();
  return label ? label[0].toUpperCase() + label.slice(1) : artifact.id.slice(0, 8);
}

function fieldText(event: RuntimeEvent) {
  const detail = event.data.detail ?? event.data.error ?? event.data.finding ?? event.data.message ?? event.data.summary;
  if (typeof detail === "string") return detail;
  const findings = event.data.findings;
  return Array.isArray(findings) && typeof findings[0] === "string" ? findings[0] : undefined;
}

function describeEvent(event: RuntimeEvent, graph: WorkflowGraph) {
  const label = nodeLabel(graph, event.node_id);
  const detail = fieldText(event);
  const visit = typeof event.data.visit === "number" && event.data.visit > 1 ? ` · visit ${event.data.visit}` : "";
  switch (event.kind) {
    case "run.queued": return { title: "Run queued", icon: Circle };
    case "run.started": return { title: "Run started", icon: Play };
    case "run.stop_requested": return { title: "Stop requested", icon: Clock3 };
    case "run.changes_discarded": return { title: "Local run changes deleted", icon: Check };
    case "run.finished": return { title: "Run finished", detail: textValue(event.data.status) ?? detail, icon: Check };
    case "node.started": return { title: label, detail: `Started${visit}`, icon: Play };
    case "node.completed":
      if (event.data.approved === false) return { title: label, detail: "Gate closed", icon: LockKeyhole, tone: "warn" };
      if (event.data.passed === false) return { title: label, detail: detail ?? "Changes requested", icon: RotateCcw, tone: "warn" };
      return { title: label, detail: detail ?? "Completed", icon: Check, tone: "success" };
    case "node.retry": return { title: `${label} will retry`, detail, icon: RotateCcw, tone: "warn" };
    case "node.failed": {
      const failure = checkFailureLabel(event.data.diagnostic);
      return { title: `${label} failed`, detail: [detail, failure].filter(Boolean).join(" · ") || undefined, icon: X, tone: "failed" };
    }
    case "god_mode.recovery": return { title: "God mode continued", detail: [textValue(event.data.action), textValue(event.data.run_id)?.slice(0, 8)].filter(Boolean).join(" · "), icon: RotateCcw, tone: "success" };
    case "god_mode.stopped": return { title: "God mode stopped", detail, icon: X, tone: "warn" };
    case "super_god_mode.decision": return { title: "Supervisor decision", detail: textValue(event.data.action)?.replaceAll("_", " "), icon: RotateCcw };
    case "super_god_mode.input_requested": return { title: "Human input needed", detail: textValue(event.data.question) ?? detail, icon: LockKeyhole, tone: "warn" };
    case "super_god_mode.input_provided": return { title: "Human input provided", detail: textValue(event.data.actor), icon: Check, tone: "success" };
    case "edge.selected": {
      const { from, to } = eventRoute(event);
      return { title: textValue(event.data.label) ?? `${nodeLabel(graph, from)} → ${nodeLabel(graph, to)}`,
        detail: textValue(event.data.label) ? `To ${nodeLabel(graph, to)}` : undefined, icon: ArrowDownRight };
    }
    case "approval.requested": return { title: event.node_id === "outcome_review" ? "Outcome review requested" : "Release approval requested", detail: "Waiting for a human decision", icon: LockKeyhole, tone: "warn" };
    case "approval.approved": return { title: event.node_id === "needs_decision" ? "Acceptance position selected" : event.node_id === "outcome_review" ? "Outcome accepted" : "Release approved", detail: handoffDetail(event), icon: Check, tone: "success" };
    case "approval.rejected": return { title: event.node_id === "needs_decision" ? "Maintainability position selected" : event.node_id === "outcome_review" ? "Outcome declined" : "Release declined", detail: textValue(event.data.actor), icon: X, tone: "failed" };
    case "approval.cancelled": return { title: "Approval cancelled", icon: X };
    case "approval.expired": return { title: "Approval expired", icon: Clock3, tone: "failed" };
    default: return { title: event.kind.replaceAll(".", " "), detail, icon: Circle };
  }
}

function handoffDetail(event: RuntimeEvent) {
  const actor = textValue(event.data.actor);
  const handoff = textValue(event.data.handoff) as Handoff | undefined;
  const label = handoff && handoff in handoffLabels ? handoffLabels[handoff] : undefined;
  return [actor, label].filter(Boolean).join(" · ") || undefined;
}

function TraceFeed({ graph, events, request }: { graph: WorkflowGraph; events: RuntimeEvent[]; request?: InputRequest | null }) {
  // Undefined follows the latest event; null means the user collapsed it.
  const [selected, setSelected] = useState<number | null>();
  const ordered = [...events].reverse();
  const active = selected === undefined ? ordered[0]?.id : selected;
  if (!events.length) return <Empty icon={History} title="No events yet" detail="Execution events appear here as nodes run." />;
  return <ol className="trace-feed" aria-label="Trace events">
    {ordered.map(event => {
      const { title, detail, icon: Icon, tone } = describeEvent(event, graph);
      const data = Object.fromEntries(Object.entries(event.data).filter(([key, value]) => {
        if (request && ((key === "question" && value === request.question) ||
          (key === "diagnosis" && value === request.diagnosis))) return false;
        return value !== title && value != null;
      }));
      const findings = Array.isArray(data.findings) ? data.findings : [];
      const summary = findings.length ? `${findings.length} review finding${findings.length === 1 ? "" : "s"}` :
        detail === request?.question ? undefined : detail;
      const brief = summary && summary.length <= 90 && !summary.includes("\n") ? summary : undefined;
      const expanded = event.id === active;
      const total = (data.usage as { total_tokens?: number } | undefined)?.total_tokens;
      const hasDetails = Object.keys(data).length > 0;
      return <li key={event.id} className={`trace-${tone ?? "default"}${expanded ? " is-active" : ""}`}>
        <button type="button" className="trace-row" aria-expanded={hasDetails ? expanded : undefined}
          disabled={!hasDetails} onClick={() => setSelected(expanded ? null : event.id)}>
          <span className={`trace-icon tone-${tone ?? "default"}`}><Icon size={13} /></span>
          <span className="trace-text"><strong>{title}</strong>
            {brief && (!expanded || !Object.values(data).includes(brief)) && <small>{brief}</small>}
          </span>
          <span className="trace-meta">
            <time dateTime={event.created_at} title={new Date(event.created_at).toLocaleString()}>{timeLabel(event.created_at)}</time>
            {!!total && !expanded && <span className="trace-usage">{formatTokens(total)} tokens</span>}
          </span>
        </button>
        {expanded && hasDetails && <section className="trace-detail" aria-label="Human-readable trace">
          <ReadableData data={data} />
        </section>}
      </li>;
    })}
  </ol>;
}

function Empty({ icon: Icon, title, detail }: { icon: typeof Box; title: string; detail?: string }) {
  return <div className="empty-state"><Icon size={22} /><strong>{title}</strong>{detail && <p>{detail}</p>}</div>;
}

interface ApprovalFormProps {
  approval: Approval;
  runId: string;
  artifacts: Artifact[];
  prAvailable: boolean;
  patchOnly: boolean;
  onDecided: () => void;
  onDownloadError: () => void;
  onArtifact: (id: string) => void;
}

function verifiedPatchUrl(runId: string) {
  return `/api/runs/${encodeURIComponent(runId)}/feature-patch`;
}

async function downloadVerifiedPatch(runId: string) {
  const response = await fetch(verifiedPatchUrl(runId));
  if (!response.ok) throw new Error("Could not retrieve the verified patch.");
  const href = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = href;
  link.download = `feature-${runId}.patch`;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
}

function InputRequestForm({ request, runId, onSubmitted }: { request: InputRequest; runId: string; onSubmitted: () => void }) {
  const [actor, setActor] = useState("");
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !actor.trim() || !answer.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.provideInput(runId, request.id, actor.trim(), answer.trim());
      onSubmitted();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not send input.");
      setBusy(false);
    }
  }

  return (
    <form className="approval-card approval-card--attention" onSubmit={submit} data-testid="input-request-panel" data-request-id={request.id}>
      <div className="approval-title"><LockKeyhole size={16} /><h3>Human input needed</h3></div>
      <p className="input-question">{request.question}</p>
      {request.diagnosis && request.diagnosis !== request.question && <details className="input-diagnosis">
        <summary>Why this is needed</summary><p>{request.diagnosis}</p>
      </details>}
      <label>Your name<input name="reviewer" value={actor} onChange={(event) => setActor(event.target.value)}
        placeholder="Your name" maxLength={100} required /></label>
      <label>Answer<textarea name="answer" value={answer} onChange={(event) => setAnswer(event.target.value)}
        placeholder="Give the decision, constraint or context the supervisor needs" maxLength={4000} rows={4} required /></label>
      {error && <p className="submit-error" role="alert">{error}</p>}
      <div className="approval-actions">
        <button className="button primary" type="submit" disabled={busy}>{busy ? "Sending…" : "Send input"}</button>
      </div>
    </form>
  );
}

function ApprovalForm({ approval, runId, artifacts, prAvailable, patchOnly, onDecided, onDownloadError, onArtifact }: ApprovalFormProps) {
  const outcome = approval.node_id === "outcome_review";
  const adjudication = approval.node_id === "needs_decision";
  const routing = artifacts.find((artifact) => artifact.kind === "feature-review-route" &&
    approval.artifact_ids.includes(artifact.id))?.data;
  const positions = routing?.positions as Record<string, {
    requested_outcome: string; evidence: { path: string; line: number; quote: string };
  }> | undefined;
  const [actor, setActor] = useState("");
  const [reason, setReason] = useState("");
  const [handoff, setHandoff] = useState<Handoff>("patch");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    if (busy || !button || !actor.trim()) return;
    setBusy(true);
    setError(null);
    const accepting = button.value === "approve";
    try {
      await api.decide(runId, approval.id, accepting, actor.trim(), reason.trim(),
        outcome && accepting ? handoff : undefined);
      onDecided();
      if (outcome && accepting && handoff === "patch") {
        void downloadVerifiedPatch(runId).catch(onDownloadError);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not record the decision.");
      setBusy(false);
    }
  }

  return (
    <form className="approval-card approval-card--attention" onSubmit={submit} data-testid="approval-panel" data-approval-id={approval.id}>
      <div className="approval-title"><LockKeyhole size={16} /><h3>{adjudication ? "Review decision" : outcome ? "Feature outcome review" : "Release approval"}</h3></div>
      <div className="approval-evidence">
        {approval.artifact_ids.map((id) => (
          <button key={id} type="button" onClick={() => onArtifact(id)}>
            <GitCommitHorizontal size={13} /> {artifactLabel(artifacts.find((artifact) => artifact.id === id), id)}
            <ArrowUpRight size={12} />
          </button>
        ))}
      </div>
      {adjudication && positions && <div className="review-positions">
        <strong>{textValue(routing?.question)}</strong>
        {Object.entries(positions).map(([reviewer, position]) => (
          <div key={reviewer}>
            <b>{reviewer}</b>
            <p>{position.requested_outcome}</p>
            <code>{position.evidence.path}:{position.evidence.line} · {position.evidence.quote}</code>
          </div>
        ))}
      </div>}
      {outcome && <fieldset className="handoff-choice">
        <legend>If you accept, hand off the candidate by</legend>
        <label>
          <input type="radio" name={`handoff-${approval.id}`} value="patch" checked={handoff === "patch"}
            onChange={() => setHandoff("patch")} disabled={busy} />
          <span><strong>{handoffLabels.patch}</strong><small>Download after accepting. Leave the source workspace untouched.</small></span>
        </label>
        {!patchOnly && <><label>
          <input type="radio" name={`handoff-${approval.id}`} value="apply" checked={handoff === "apply"}
            onChange={() => setHandoff("apply")} disabled={busy} />
          <span><strong>{handoffLabels.apply}</strong><small>Write the verified diff into your local checkout without committing.</small></span>
        </label>
        <label>
          <input type="radio" name={`handoff-${approval.id}`} value="commit" checked={handoff === "commit"}
            onChange={() => setHandoff("commit")} disabled={busy} />
          <span><strong>{handoffLabels.commit}</strong><small>Create one local commit on the base branch. Requires a clean checkout on that branch.</small></span>
        </label></>}
        {prAvailable && !patchOnly && <label>
          <input type="radio" name={`handoff-${approval.id}`} value="pr" checked={handoff === "pr"}
            onChange={() => setHandoff("pr")} disabled={busy} />
          <span><strong>{handoffLabels.pr}</strong><small>Push the verified branch and open a draft pull request.</small></span>
        </label>}
      </fieldset>}
      <label>Reviewer name<input name="reviewer" value={actor} onChange={(event) => setActor(event.target.value)}
        placeholder="Your name" maxLength={100} required /></label>
      <label>Decision note <span>(optional)</span><input name="reason" value={reason}
        onChange={(event) => setReason(event.target.value)} placeholder="Add context" maxLength={1000} /></label>
      {error && <p className="submit-error" role="alert">{error}</p>}
      <div className="approval-actions">
        <button className="button approve-button" type="submit" value="approve" disabled={busy || (adjudication && !positions)}>{adjudication ? "Choose acceptance" : outcome ? "Accept outcome" : "Approve release"}</button>
        <button className="button decline-button" type="submit" value="decline" disabled={busy || (adjudication && !positions)}>{adjudication ? "Choose maintainability" : outcome ? "Decline outcome" : "Decline release"}</button>
      </div>
    </form>
  );
}

function ArtifactDetails({ artifact, artifacts, discarded, onArtifact }: {
  artifact: Artifact;
  artifacts: Artifact[];
  discarded: boolean;
  onArtifact: (id: string) => void;
}) {
  const patch = artifact.uri && /^\/api\/runs\/[a-f0-9-]{36}\/feature-patch$/.test(artifact.uri);
  const openspec = artifact.uri && /^\/api\/runs\/[a-f0-9-]{36}\/openspec$/.test(artifact.uri);
  const pullRequest = artifact.uri && /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+$/.test(artifact.uri);
  return (
    <div className="artifact-details">
      <div className="evidence-id"><span>Artifact ID</span><code>{artifact.id}</code></div>
      {artifact.uri && <div className="evidence-id"><span>Source</span>{patch && discarded ? <span>Local patch deleted</span> : patch || openspec || pullRequest ?
        <a href={artifact.uri} target={pullRequest ? "_blank" : undefined} rel="noreferrer">
          {patch ? "Download verified patch" : openspec ? "Download OpenSpec change" : "Open draft pull request"} <ArrowUpRight size={12} />
        </a> : <code>{artifact.uri}</code>}</div>}
      <h4>Lineage</h4>
      {artifact.parent_ids.length ? (
        <ul className="lineage">
          {artifact.parent_ids.map((id) => (
            <li key={id}>
              <button type="button" onClick={() => onArtifact(id)}>
                <GitCommitHorizontal size={14} />{artifactLabel(artifacts.find((parent) => parent.id === id), id)}
              </button>
            </li>
          ))}
        </ul>
      ) : <p className="quiet">Root artifact</p>}
      <h4>Trace</h4>
      <ReadableData data={artifact.data} empty="This step published no additional details." />
    </div>
  );
}

function ReviewBlockers({ ledger }: { ledger: BlockerLedger }) {
  const repeated = ledger.open.filter(({ review_count }) => review_count > 1).length;
  return <details className="blocker-ledger">
    <summary>Open review blockers · {ledger.open.length}{repeated > 0 ? ` · ${repeated} recurring` : ""}</summary>
    <p>Last reviewed candidate: <code>{ledger.commit_sha.slice(0, 12)}</code>. A later repair still needs fresh checks and reviews.</p>
    {!!ledger.partial_reviewers?.length && <p>Review evidence is incomplete for {ledger.partial_reviewers.join(" and ")}. Open blockers are preserved until both reviewers return valid reports.</p>}
    {ledger.open.length > 0 && <ul>{ledger.open.map((blocker) => <li key={blocker.id}>
      <strong>{blocker.criterion}</strong> · {blocker.requested_outcome}
      <small><code>{blocker.evidence.path}:{blocker.evidence.line}</code> · {blocker.reviewers.join(" and ")}
        {blocker.review_count > 1 ? ` · Reported on ${blocker.review_count} candidates` : ""}</small>
    </li>)}</ul>}
    {ledger.cleared.length > 0 && <p>{ledger.cleared.length} previously open {ledger.cleared.length === 1 ? "blocker was" : "blockers were"} not reported in the latest reviews.</p>}
  </details>;
}

type Tab = "Trace" | "Artifacts" | "Approvals" | "Live output" | "Outcome" | "Chain";

export function RunInspector({ graph, snapshot, projects, selected, nodeState, nodeControls, inspectionTarget, onClear, onRefresh, onSelectRun }: {
  graph: WorkflowGraph;
  snapshot?: Snapshot;
  projects: FeatureProject[];
  selected: string | null;
  nodeState?: NodeState;
  nodeControls?: ReactNode;
  inspectionTarget?: { node: string } | null;
  onClear: () => void;
  onRefresh: () => void;
  onSelectRun?: (id: string) => void;
}) {
  const [chosenTab, setTab] = useState<Tab>();
  const running = snapshot?.run.status === "running" || snapshot?.run.status === "queued";
  const tab = chosenTab ?? (running && snapshot?.run.mode === "feature" ? "Live output" : "Trace");
  const [activeArtifact, setActiveArtifact] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<string[]>([]);
  const [patchDownloadError, setPatchDownloadError] = useState(false);
  const inspector = useRef<HTMLElement>(null);
  const artifactDetails = useRef<HTMLDivElement>(null);
  const artifacts = snapshot?.artifacts ?? [];
  const approvals = snapshot?.approvals ?? [];
  const halted = snapshot?.run.status === "stopping" || snapshot?.run.status === "stopped";
  const discarded = !!snapshot?.events.some(({ kind }) => kind === "run.changes_discarded");
  const pending = halted ? [] : approvals.filter(({ status, id }) => status === "pending" && !submitted.includes(id));
  const history = approvals.filter(({ status }) => status !== "pending");
  const events = (snapshot?.events ?? []).filter((event) => !selected || event.node_id === selected);
  const selectedVisit = selected ? [...events].reverse().find(({ kind, step_id }) => kind === "node.started" && step_id) : undefined;
  const selectedStep = selectedVisit?.step_id && selectedVisit.node_id ? { id: selectedVisit.step_id, nodeId: selectedVisit.node_id } : undefined;
  const active = artifacts.find(({ id }) => id === activeArtifact);
  const listedArtifacts = [...artifacts].reverse();
  const latestReviewRoute = listedArtifacts.find(({ kind }) => kind === "feature-review-route");
  const blockers = latestReviewRoute ? latestReviewRoute.data.blocker_ledger as BlockerLedger | undefined :
    snapshot?.run.inputs?._sdlc_seed_outputs?.review_route?.blocker_ledger;
  const featureProject = snapshot?.run.inputs?._sdlc_feature?.project;
  const hasOutcome = !!featureProject && !!snapshot &&
    ["succeeded", "failed", "rejected", "stopped"].includes(snapshot.run.status);
  const prAvailable = !!featureProject && projects.some(({ id, draft_pr }) => id === featureProject && draft_pr);

  useEffect(() => {
    if (selected) setTab("Trace");
  }, [selected]);

  useEffect(() => {
    if (!inspectionTarget) return;
    setTab("Trace");
    inspector.current?.focus({ preventScroll: true });
    inspector.current?.scrollIntoView({ block: "nearest" });
  }, [inspectionTarget]);

  useEffect(() => {
    if (tab === "Artifacts" && activeArtifact) {
      artifactDetails.current?.focus({ preventScroll: true });
      artifactDetails.current?.scrollIntoView({ block: "nearest" });
    }
  }, [tab, activeArtifact]);

  function openArtifact(id: string) {
    setActiveArtifact(id);
    setTab("Artifacts");
  }

  return (
    <aside ref={inspector} tabIndex={-1} className="inspector" aria-label="Execution inspector">
      <div className="panel-heading">
        <div className="panel-title"><FileSearch size={17} /><h2>Execution inspector</h2></div>
        {snapshot && <code className="run-short" title={snapshot.run.id}>{snapshot.run.id.slice(0, 8)}</code>}
      </div>
      <div className="tabs" aria-label="Inspector views">
        {(["Trace", ...(hasOutcome ? ["Outcome"] : []), ...(snapshot ? ["Chain"] : []), "Artifacts", "Approvals", ...(snapshot ? ["Live output"] : [])] as Tab[]).map((label) => (
          <button key={label} type="button" aria-pressed={label === tab} onClick={() => setTab(label)}>
            {label}
            {label === "Artifacts" && <span aria-hidden="true">{artifacts.length}</span>}
            {label === "Approvals" && pending.length > 0 && <span aria-hidden="true" className="approval-count">{pending.length}</span>}
          </button>
        ))}
      </div>
      {selected && <div className="node-filter">
        <div><strong>{nodeLabel(graph, selected)}</strong><small>{nodeState ? statusLabels[nodeState.status] : ""}</small></div>
        <button type="button" title="Clear node selection" aria-label="Clear node selection" onClick={onClear}><X size={15} /></button>
      </div>}
      {nodeControls}
      {blockers && tab !== "Outcome" && tab !== "Chain" && <ReviewBlockers ledger={blockers} />}
      <div className="inspector-body" key={tab + (selected ?? "")}>
        {patchDownloadError && snapshot && !discarded && <p className="submit-error" role="alert">
          Approval was recorded, but the download could not start. <a href={verifiedPatchUrl(snapshot.run.id)} download>Try downloading the patch again</a>.
        </p>}
        {!!snapshot?.run.input_request && snapshot.run.status === "needs_human_input" && (tab === "Trace" || tab === "Approvals") && (
          <InputRequestForm key={snapshot.run.input_request.id} request={snapshot.run.input_request}
            runId={snapshot.run.id} onSubmitted={onRefresh} />
        )}
        {!!snapshot && (tab === "Trace" || tab === "Approvals") && pending.map((approval) => (
          <ApprovalForm key={approval.id} approval={approval} runId={snapshot.run.id} artifacts={artifacts}
            prAvailable={prAvailable} patchOnly={!!snapshot.run.inputs?._sdlc_feature?.bugfix}
            onDownloadError={() => setPatchDownloadError(true)}
            onArtifact={openArtifact} onDecided={() => {
              setPatchDownloadError(false);
              setSubmitted((ids) => [...ids, approval.id]);
              onRefresh();
            }} />
        ))}
        {tab === "Trace" && <TraceFeed graph={graph} events={events} request={snapshot?.run.status === "needs_human_input" ? snapshot.run.input_request : null} />}
        {tab === "Outcome" && snapshot && <RunOutcome runId={snapshot.run.id}
          updatedAt={snapshot.run.updated_at} onArtifact={openArtifact} />}
        {tab === "Chain" && snapshot && <RunChain runId={snapshot.run.id}
          updatedAt={snapshot.run.updated_at} onSelect={onSelectRun ?? (() => undefined)} />}
        {tab === "Live output" && snapshot && <LiveOutput run={snapshot.run} graph={graph} selectedStep={selectedStep} />}
        {tab === "Artifacts" && <div data-testid="artifact-panel">
          {selected && <p className="feature-note artifacts-scope">Showing artifacts from all steps in this run.</p>}
          {active && <div className="active-artifact" ref={artifactDetails} tabIndex={-1}>
            <div className="artifact-heading">
              <h3>{artifactLabel(active, active.id)}</h3>
              <button type="button" aria-label="Close artifact details" onClick={() => setActiveArtifact(null)}><X size={15} /></button>
            </div>
            <ArtifactDetails artifact={active} artifacts={artifacts} discarded={discarded} onArtifact={openArtifact} />
          </div>}
          {listedArtifacts.length ? <ul className="artifact-list">
            {listedArtifacts.map((artifact) => (
              <li key={artifact.id}>
                <button type="button" aria-label={artifactLabel(artifact, artifact.id)} aria-pressed={activeArtifact === artifact.id}
                  onClick={() => setActiveArtifact(artifact.id)}>
                  <Box size={15} /><span><strong>{artifactLabel(artifact, artifact.id)}</strong><small>{artifact.kind.replaceAll("_", " ")}</small></span>
                  <ArrowRight size={14} />
                </button>
              </li>
            ))}
          </ul> : <Empty icon={Box} title="No artifacts yet" detail="Completed steps publish their evidence here." />}
        </div>}
        {tab === "Approvals" && (!pending.length && !history.length ?
          <Empty icon={LockKeyhole} title="No approvals yet" detail="A verified candidate prompts a release decision." /> :
          <ul className="approval-history">
            {[...history].reverse().map((decision) => <li key={decision.id}>
              <div className={`trace-icon tone-${decision.status === "approved" ? "success" : "warn"}`}><LockKeyhole size={12} /></div>
              <div><strong>{decision.status === "rejected" ? "Declined" : decision.status}</strong>
                {decision.actor && <small>{decision.actor}{decision.reason ? ` · ${decision.reason}` : ""}</small>}
                {decision.status === "approved" && decision.handoff &&
                  <small>{decision.handoff === "patch" && !discarded && snapshot ? (
                    <a href={verifiedPatchUrl(snapshot.run.id)} download>{handoffLabels.patch}</a>
                  ) : handoffLabels[decision.handoff]}</small>}
              </div>
              {decision.decided_at && <time dateTime={decision.decided_at}>{timeLabel(decision.decided_at)}</time>}
            </li>)}
          </ul>
        )}
      </div>
    </aside>
  );
}
