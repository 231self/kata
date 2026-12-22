import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Bug, Check, ChevronRight, RefreshCw, Sparkles, X } from "lucide-react";
import { api, runnerLabels, type ModelChoice, type Runner, type RunnerOption, type Snapshot } from "./api";
import { checkFailures, toolIssues } from "./checkFailures";
import { NodeModelConfig, usesRunner } from "./NodeModelConfig";

type BugfixPreflightState =
  | { status: "checking"; message: string }
  | { status: "ready"; message: string; image: string }
  | { status: "error"; message: string };

export function FeatureRecovery({ snapshot, runners, onRetry, onEdit, onInspect }: {
  snapshot: Snapshot;
  runners: RunnerOption[];
  onRetry: (id: string) => void;
  onEdit?: () => void;
  onInspect: (node: string) => void;
}) {
  const { run, events } = snapshot;
  const previous = run.inputs?._sdlc_feature;
  const originalRunner = previous?.runner ?? "codex";
  const [runner, setRunner] = useState(originalRunner);
  const [modelChoices, setModelChoices] = useState<Partial<Record<Runner, ModelChoice | null>>>({});
  const [showModelPicker, setShowModelPicker] = useState(false);
  const [timeout, setTimeout] = useState(previous?.runner_timeout_seconds ?? 0);
  const [repairInstructions, setRepairInstructions] = useState(previous?.repair_instructions ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bugTitle, setBugTitle] = useState("");
  const [bugBehavior, setBugBehavior] = useState("");
  const [bugTest, setBugTest] = useState("tests/unit/test_kata_bugfix.py");
  const [showBugfix, setShowBugfix] = useState(false);
  const [preflight, setPreflight] = useState<BugfixPreflightState>({ status: "checking", message: "Checking Bugfix prerequisites…" });
  const [preflightAttempt, setPreflightAttempt] = useState(0);
  const [suggesting, setSuggesting] = useState(false);
  const [suggestionNote, setSuggestionNote] = useState<string | null>(null);
  const retry = useRef<{ key: string; id: string } | null>(null);

  useEffect(() => {
    if (!showBugfix) return;
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) setShowBugfix(false);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showBugfix, busy]);

  useEffect(() => {
    if (!showBugfix) return;
    const controller = new AbortController();
    setPreflight({ status: "checking", message: "Checking Bugfix prerequisites…" });
    api.bugfixPreflight(run.id, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setPreflight({
          status: "ready",
          message: `Check image ready (${result.image_name}).`,
          image: result.image,
        });
      })
      .catch((failure: Error) => {
        if (controller.signal.aborted) return;
        setPreflight({
          status: "error",
          message: failure.message || "Could not check Bugfix prerequisites.",
        });
      });
    return () => controller.abort();
  }, [showBugfix, run.id, preflightAttempt]);
  const failures = events.filter(({ kind }) => kind === "node.failed").reverse();
  const interruption = events.at(-2)?.kind === "runner.interrupted" ? events.at(-2) : undefined;
  const last = failures.find(({ data }) => ["runner_timeout", "runner_failed", "runner_auth"].includes(String(data.code))) ?? failures[0];
  const nodeId = last?.node_id;
  const timedOut = last?.data.code === "runner_timeout";
  const authenticationFailed = last?.data.code === "runner_auth";
  const reason = typeof last?.data.error === "string" ? last.data.error : run.error;
  const failedTests = checkFailures(last?.data.diagnostic);
  const issues = toolIssues(last?.data.diagnostic);
  const step = nodeId ? run.graph.nodes[nodeId]?.label ?? nodeId : null;
  const canRetry = !!previous?.spec && !previous.resume && !previous.bugfix && "review_route" in run.graph.nodes;
  const autoChild = events.find(({ kind }) => kind === "bugfix.auto_launched")?.data.run_id;
  const autoSkipped = events.find(({ kind }) => kind === "bugfix.auto_skipped")?.data.reason;
  const godChild = [...events].reverse().find(({ kind }) => kind === "god_mode.recovery")?.data;
  const godStopped = [...events].reverse().find(({ kind }) => kind === "god_mode.stopped")?.data.reason;
  const canStartBugfix = !previous?.bugfix && snapshot.artifacts.some(({ kind }) => kind === "feature-commit");
  const terminal = run.error?.match(/^Workflow reached terminal ([a-z_]+)\.$/)?.[1];
  const latestRoute = snapshot.artifacts.filter(({ kind }) => kind === "feature-review-route").at(-1)?.data;
  const canRetryReview = !!previous?.bugfix && terminal === "evidence_failed" &&
    latestRoute?.route === "evidence_failure";
  const invalidReviews = canRetryReview ? snapshot.artifacts.filter(({ kind, data }) =>
    kind === "feature-review" && data.commit_sha === latestRoute?.commit_sha &&
    data.reason === "unknown_criterion") : [];
  // Mirrors the server's continuation rules: snapshot stages carry no reusable work,
  // and a terminal only continues when the stage before it still has evidence to reuse.
  const canProceed = !!previous?.spec && !previous.resume && "intake" in run.graph.nodes &&
    (nodeId ? !["intake", "baseline"].includes(nodeId) :
      !!terminal && ["evidence_failed", "decision_expired", "declined"].includes(terminal));
  const available = runners.some((option) => option.id === runner && option.available);
  const modelBackedFailure = nodeId && usesRunner(run.graph.nodes[nodeId]);
  const modelOverride = modelChoices[runner];
  const originalChoice = runner === originalRunner && nodeId ? previous?.node_models?.[nodeId] : undefined;
  const selectedModel = modelOverride === undefined ? originalChoice : modelOverride ?? undefined;
  const timeOptions = [...new Set([600, 1200, 1800, 2700, 3600, ...(timeout ? [timeout] : [])])].sort((a, b) => a - b);

  async function submit(mode: "proceed" | "retry") {
    if (!canRetry || !available || busy) return;
    setBusy(true);
    setError(null);
    const overrides = modelBackedFailure && nodeId && modelOverride !== undefined ? { [nodeId]: modelOverride } : {};
    const instructions = mode === "proceed" && nodeId === "repair" ? repairInstructions.trim() || undefined : undefined;
    const key = JSON.stringify([mode, runner, timeout, overrides, instructions]);
    if (retry.current?.key !== key) retry.current = { key, id: crypto.randomUUID() };
    try {
      const next = mode === "proceed"
        ? await api.proceedRun(run.id, runner, timeout || null, retry.current.id, overrides, instructions)
        : await api.retryFeature(run.id, runner, timeout || null, retry.current.id, overrides);
      onRetry(next.id);
    } catch (error) {
      setError(error instanceof Error ? error.message :
        mode === "proceed" ? "Could not continue the feature." : "Could not retry the feature.");
    } finally {
      setBusy(false);
    }
  }

  async function startBugfix() {
    const title = bugTitle.trim(), behavior = bugBehavior.trim(), testPath = bugTest.trim();
    if (!title || !behavior || !testPath || !available || busy || preflight.status !== "ready") return;
    setBusy(true);
    setError(null);
    const key = JSON.stringify(["bugfix", title, behavior, testPath, runner, timeout]);
    if (retry.current?.key !== key) retry.current = { key, id: crypto.randomUUID() };
    try {
      const next = await api.startBugfix(run.id, { title, brief: behavior, acceptance: [behavior] },
        testPath, runner, timeout || null, retry.current.id);
      setShowBugfix(false);
      onRetry(next.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not start Bugfix.");
    } finally {
      setBusy(false);
    }
  }

  async function suggestBugfixFields() {
    if (!available || suggesting || busy) return;
    setSuggesting(true);
    setError(null);
    setSuggestionNote(null);
    try {
      const suggestion = await api.suggestBugfix(run.id, runner);
      setBugTitle(suggestion.title);
      setBugBehavior(suggestion.expected_behavior);
      setBugTest(suggestion.test_path);
      setSuggestionNote(suggestion.rationale);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not suggest Bugfix fields.");
    } finally {
      setSuggesting(false);
    }
  }

  async function retryBugfixReview() {
    if (!canRetryReview || !available || busy) return;
    setBusy(true);
    setError(null);
    const key = JSON.stringify(["retry-review", runner, timeout]);
    if (retry.current?.key !== key) retry.current = { key, id: crypto.randomUUID() };
    try {
      const next = await api.proceedRun(run.id, runner, timeout || null, retry.current.id, {});
      onRetry(next.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not retry the Bugfix review.");
    } finally {
      setBusy(false);
    }
  }

  return <section className="feature-recovery" aria-label="Recover failed feature">
    <div>
      <h2>{step ? `${step} didn’t finish` : "Feature run failed"}</h2>
      {reason && <p className="feature-note"><strong>Reason:</strong> {reason}</p>}
      {issues.length > 0 && <div className="feature-note check-failures">
        <strong>Tool diagnostics:</strong>
        <ul>{issues.map((issue, index) => <li key={index}><code>{issue}</code></li>)}</ul>
      </div>}
      {failedTests.length > 0 && <div className="feature-note check-failures">
        <strong>{failedTests.length === 1 ? "Failing test" : "Failing tests"}:</strong>
        <ul>
          {failedTests.map((failure, index) => <li key={`${failure.test}-${index}`}>
            {failure.test}{failure.file && <code>{failure.file}</code>}
            {failure.summary && <small>{failure.errorClass ? `${failure.errorClass}: ` : ""}{failure.summary}</small>}
          </li>)}
        </ul>
      </div>}
      <p className="feature-note">{timedOut ? `${runnerLabels[originalRunner]} reached its time limit. Allow more time, try another runner, or narrow the requirements.` :
        authenticationFailed ? "Fix the runner’s sign-in on the host, or select a different runner before continuing." :
        "You can inspect the failed step, retry with another runner, or edit the saved requirements."}</p>
      {run.error && run.error !== reason && <details className="feature-note"><summary>Technical details</summary><p>{run.error}</p></details>}
    </div>
    <div className="openspec-selection-actions">
      {interruption?.step_id && <button className="button" type="button" disabled={busy} onClick={async () => {
        if (!interruption.step_id || !window.confirm("Confirm you inspected the interrupted attempt. Retry this step in a new isolated checkout and keep completed steps?")) return;
        setBusy(true);
        try {
          const next = await api.retryInterrupted(run.id, interruption.step_id);
          onRetry(next.id);
        } catch (failure) {
          setError(failure instanceof Error ? failure.message : "Could not retry the interrupted step.");
        } finally { setBusy(false); }
      }}>Retry interrupted step: {interruption.node_id}</button>}
      {nodeId && <button className="button" type="button" onClick={() => onInspect(nodeId)}>View failed step</button>}
      {onEdit && <button className="button" type="button" disabled={busy} onClick={onEdit}>Edit requirements</button>}
    </div>
    {canRetryReview && <div>
      {invalidReviews.map(({ id, node_id, data }) => <p key={id} className="feature-note">
        {run.graph.nodes[node_id]?.label ?? node_id} returned an unknown criterion
        {typeof data.unknown_criterion === "string" ? ` (${data.unknown_criterion})` : ""}.
        {Array.isArray(data.allowed_criteria) ? ` Valid IDs: ${data.allowed_criteria.join(", ")}.` : ""}
      </p>)}
      <button type="button" className="button" disabled={busy || !available}
        onClick={() => void retryBugfixReview()}>{busy ? "Starting…" : "Retry review"}</button>
      <p className="feature-note">Rerun checks and both reviews on the saved candidate.</p>
    </div>}
    {typeof autoChild === "string" && <div className="openspec-selection-actions">
      <p className="feature-note">Kata started a focused Bugfix. The parent remains failed until you choose to continue it.</p>
      <button className="button" type="button" onClick={() => onRetry(autoChild)}>View automatic Bugfix</button>
    </div>}
    {typeof autoSkipped === "string" && <p className="feature-note">Automatic Bugfix skipped: {autoSkipped}</p>}
    {typeof godChild?.run_id === "string" && <div className="god-mode-banner" role="status" data-testid="god-mode-continuing">
      <span className="god-mode-banner-icon"><Sparkles size={17} /></span>
      <div>
        <strong>God mode is continuing this failed run</strong>
        <p>{typeof godChild.action === "string" ? godChild.action : "Automatic recovery"} started automatically
          {typeof godChild.attempt === "number" ? ` (attempt ${godChild.attempt} of 3)` : ""}. The original run stays failed; follow the continuation for progress.</p>
      </div>
      <button className="button primary" type="button" onClick={() => onRetry(godChild.run_id as string)}>Open continuation</button>
    </div>}
    {typeof godStopped === "string" && <div className="recovery-notice" role="status">
      <AlertTriangle size={16} />
      <span><strong>God mode stopped:</strong> {godStopped}</span>
    </div>}
    {canStartBugfix && <>
      <button type="button" className="bugfix-launcher" onClick={() => {
        setError(null);
        setSuggestionNote(null);
        setPreflight({ status: "checking", message: "Checking Bugfix prerequisites…" });
        setShowBugfix(true);
      }}>
        <span className="bugfix-launcher-icon"><Bug size={18} /></span>
        <span className="bugfix-launcher-copy">
          <strong>Start a focused Bugfix</strong>
          <small>Use the saved candidate to fix one defect. The original run and its blockers stay open.</small>
        </span>
        <ChevronRight size={18} />
      </button>
      {showBugfix && <div className="bugfix-modal-backdrop" onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) setShowBugfix(false);
      }}>
        <div className="bugfix-modal" role="dialog" aria-modal="true" aria-labelledby="bugfix-dialog-title">
          <div className="bugfix-modal-header">
            <div className="bugfix-modal-title">
              <span className="bugfix-launcher-icon"><Bug size={18} /></span>
              <div>
                <h2 id="bugfix-dialog-title">Start a focused Bugfix</h2>
                <p>Fix one defect from the saved candidate. The original run and its blockers stay open.</p>
              </div>
            </div>
            <button type="button" className="bugfix-modal-close" aria-label="Close Bugfix dialog" disabled={busy}
              onClick={() => setShowBugfix(false)}><X size={17} /></button>
          </div>
          <form className="bugfix-form" onSubmit={(event) => { event.preventDefault(); void startBugfix(); }}>
            <div className={`bugfix-preflight is-${preflight.status}`} role={preflight.status === "error" ? "alert" : "status"}>
              {preflight.status === "checking" ? <RefreshCw size={15} className="is-spinning" /> :
                preflight.status === "ready" ? <Check size={16} /> : <AlertTriangle size={16} />}
              <span>{preflight.message}</span>
              {preflight.status === "error" && <button type="button" className="bugfix-retry-button"
                onClick={() => setPreflightAttempt((value) => value + 1)}>Retry check</button>}
            </div>
            <div className="bugfix-suggest-row">
              <div>
                <strong>Not sure what to write?</strong>
                <small>Let {runnerLabels[runner]} choose one defect from the latest open blockers and fill these fields.</small>
              </div>
              <button type="button" className="button" disabled={suggesting || busy || !available}
                onClick={() => void suggestBugfixFields()}>
                <Sparkles size={14} />{suggesting ? "Suggesting…" : `Suggest with ${runnerLabels[runner]}`}
              </button>
            </div>
            {suggestionNote && <p className="bugfix-suggest-note" role="status">
              Suggested from open blockers: {suggestionNote} Edit any field before starting.
            </p>}
            <label>Bugfix title<input value={bugTitle} maxLength={120} required autoFocus
              onChange={(event) => setBugTitle(event.target.value)} /></label>
            <label>Expected behavior<textarea value={bugBehavior} maxLength={500} rows={4} required
              onChange={(event) => setBugBehavior(event.target.value)} /></label>
            <label>New regression test file<input value={bugTest} maxLength={240} required
              onChange={(event) => setBugTest(event.target.value)} /></label>
            <p className="bugfix-form-note">Kata creates a regression test at this path and runs the project checks against the fix.</p>
            {error && <p className="bugfix-form-error" role="alert">{error}</p>}
            {!available && <p className="bugfix-form-error" role="alert">{runnerLabels[runner]} is unavailable on this host.</p>}
            <div className="bugfix-modal-actions">
              <button className="button" type="button" disabled={busy} onClick={() => setShowBugfix(false)}>Cancel</button>
              <button className="button primary" type="submit" disabled={busy || !available || preflight.status !== "ready"}>
                <Bug size={15} />{busy ? "Starting…" : `Start Bugfix with ${runnerLabels[runner]}`}
              </button>
            </div>
          </form>
        </div>
      </div>}
    </>}
    {canRetry && <form onSubmit={(event) => {
      event.preventDefault();
      void submit(canProceed ? "proceed" : "retry");
    }}>
      <label>Retry runner<select value={runner} disabled={busy} onChange={(event) => setRunner(event.target.value as Runner)}>
        {!runners.some(({ id }) => id === originalRunner) && <option value={originalRunner}>{runnerLabels[originalRunner]} · unavailable</option>}
        {runners.map((option) => <option key={option.id} value={option.id} disabled={!option.available}>
          {option.name}{option.available ? "" : " · unavailable"}
        </option>)}
      </select></label>
      <label>Time limit per runner call<select value={timeout} disabled={busy} onChange={(event) => setTimeout(Number(event.target.value))}>
        <option value={0}>Host default</option>
        {timeOptions.map((seconds) => <option key={seconds} value={seconds}>{seconds % 60 === 0 ? `${seconds / 60} minutes` : `${seconds} seconds`}</option>)}
      </select></label>
      {canProceed && nodeId === "repair" && <label className="repair-instructions">Repair instructions <span>(optional; Proceed only)</span>
        <textarea value={repairInstructions} onChange={(event) => setRepairInstructions(event.target.value)}
          maxLength={3500} rows={4} disabled={busy} placeholder="Give the next repair an order and focused regression tests." />
        <small>These instructions guide repairs without changing the pinned requirements.</small>
      </label>}
      <div className="openspec-selection-actions">
        <button className={canProceed ? "button primary" : "button"} disabled={!canProceed || !available || busy} type="button"
          onClick={() => void submit("proceed")}>
          {busy ? "Starting…" : `Proceed from ${step ?? "last step"}`}
        </button>
        <button className={canProceed ? "button" : "button primary"} disabled={!available || busy} type="button"
          onClick={() => void submit("retry")}>
          {busy ? "Starting…" : "Retry from start"}
        </button>
      </div>
      {!canProceed && <p className="feature-note">This failure can’t be continued from its last step; retry from the start instead.</p>}
      {modelBackedFailure && <div className="retry-model-panel">
        <button className="button" type="button" aria-expanded={showModelPicker} disabled={busy}
          onClick={() => setShowModelPicker((open) => !open)}>{showModelPicker ? "Hide model settings" : "Change model and effort"}</button>
        {selectedModel && <p className="feature-note">{selectedModel.model}{selectedModel.effort ? ` · ${selectedModel.effort}` : ""}</p>}
        {showModelPicker && <NodeModelConfig key={runner} runner={runner} available={available} disabled={busy}
          choice={selectedModel} hint={`Applies to ${step} in the new run. Other steps keep their original models unless you switch runners.`}
          onChange={(choice) => setModelChoices((current) => ({ ...current, [runner]: choice ?? null }))} />}
      </div>}
      <p className="feature-note">Proceed continues at {step ?? "the last step"} and reuses this run’s completed design, code and checks. Retry starts over from the requirements. Both re-verify the base commit and baseline checks.</p>
    </form>}
    {error && !showBugfix && <p className="feature-note" role="alert">{error}</p>}
  </section>;
}
