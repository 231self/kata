import { useRef, useState } from "react";
import { api, runnerLabels, type ModelChoice, type Runner, type RunnerOption, type Snapshot } from "./api";
import { NodeModelConfig, usesRunner } from "./NodeModelConfig";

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
  const retry = useRef<{ key: string; id: string } | null>(null);
  const failures = events.filter(({ kind }) => kind === "node.failed").reverse();
  const last = failures.find(({ data }) => ["runner_timeout", "runner_failed", "runner_auth"].includes(String(data.code))) ?? failures[0];
  const nodeId = last?.node_id;
  const timedOut = last?.data.code === "runner_timeout";
  const authenticationFailed = last?.data.code === "runner_auth";
  const reason = typeof last?.data.error === "string" ? last.data.error : run.error;
  const step = nodeId ? run.graph.nodes[nodeId]?.label ?? nodeId : null;
  const canRetry = !!previous?.spec && !previous.resume && "review_route" in run.graph.nodes;
  const terminal = run.error?.match(/^Workflow reached terminal ([a-z_]+)\.$/)?.[1];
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

  return <section className="feature-recovery" aria-label="Recover failed feature">
    <div>
      <h2>{step ? `${step} didn’t finish` : "Feature run failed"}</h2>
      {reason && <p className="feature-note"><strong>Reason:</strong> {reason}</p>}
      <p className="feature-note">{timedOut ? `${runnerLabels[originalRunner]} reached its time limit. Allow more time, try another runner, or narrow the requirements.` :
        authenticationFailed ? "Fix the runner’s sign-in on the host, or select a different runner before continuing." :
        "You can inspect the failed step, retry with another runner, or edit the saved requirements."}</p>
      {run.error && run.error !== reason && <details className="feature-note"><summary>Technical details</summary><p>{run.error}</p></details>}
    </div>
    <div className="openspec-selection-actions">
      {nodeId && <button className="button" type="button" onClick={() => onInspect(nodeId)}>View failed step</button>}
      {onEdit && <button className="button" type="button" disabled={busy} onClick={onEdit}>Edit requirements</button>}
    </div>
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
    {error && <p className="feature-note" role="alert">{error}</p>}
  </section>;
}
