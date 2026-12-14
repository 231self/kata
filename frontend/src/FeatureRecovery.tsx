import { useRef, useState, type FormEvent } from "react";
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const retry = useRef<{ key: string; id: string } | null>(null);
  const failures = events.filter(({ kind }) => kind === "node.failed").reverse();
  const last = failures.find(({ data }) => data.code === "runner_timeout" || data.code === "runner_failed") ?? failures[0];
  const nodeId = last?.node_id;
  const timedOut = last?.data.code === "runner_timeout";
  const step = nodeId ? run.graph.nodes[nodeId]?.label ?? nodeId : null;
  const canRetry = !!previous?.spec && !previous.resume && "review_route" in run.graph.nodes;
  const available = runners.some((option) => option.id === runner && option.available);
  const modelBackedFailure = nodeId && usesRunner(run.graph.nodes[nodeId]);
  const modelOverride = modelChoices[runner];
  const originalChoice = runner === originalRunner && nodeId ? previous?.node_models?.[nodeId] : undefined;
  const selectedModel = modelOverride === undefined ? originalChoice : modelOverride ?? undefined;
  const timeOptions = [...new Set([600, 1200, 1800, 2700, 3600, ...(timeout ? [timeout] : [])])].sort((a, b) => a - b);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canRetry || !available || busy) return;
    setBusy(true);
    setError(null);
    const overrides = modelBackedFailure && nodeId && modelOverride !== undefined ? { [nodeId]: modelOverride } : {};
    const key = JSON.stringify([runner, timeout, overrides]);
    if (retry.current?.key !== key) retry.current = { key, id: crypto.randomUUID() };
    try {
      const next = await api.retryFeature(run.id, runner, timeout || null, retry.current.id, overrides);
      onRetry(next.id);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not retry the feature.");
    } finally {
      setBusy(false);
    }
  }

  return <section className="feature-recovery" aria-label="Recover failed feature">
    <div>
      <h2>{step ? `${step} didn’t finish` : "Feature run failed"}</h2>
      <p className="feature-note">{timedOut ? `${runnerLabels[originalRunner]} reached its time limit. Allow more time, try another runner, or narrow the requirements.` :
        "Inspect the failed step first. You can retry with more time or a different runner, or edit the saved requirements before starting again."}</p>
      {run.error && <details className="feature-note"><summary>Technical details</summary><p>{run.error}</p></details>}
    </div>
    <div className="openspec-selection-actions">
      {nodeId && <button className="button" type="button" onClick={() => onInspect(nodeId)}>View failed step</button>}
      {onEdit && <button className="button" type="button" disabled={busy} onClick={onEdit}>Edit requirements</button>}
    </div>
    {canRetry && <form onSubmit={submit}>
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
      <button className="button primary" disabled={!available || busy} type="submit">{busy ? "Starting…" : "Retry from start"}</button>
      {modelBackedFailure && <div className="retry-model-panel">
        <button className="button" type="button" aria-expanded={showModelPicker} disabled={busy}
          onClick={() => setShowModelPicker((open) => !open)}>{showModelPicker ? "Hide model settings" : "Change model and effort"}</button>
        {selectedModel && <p className="feature-note">{selectedModel.model}{selectedModel.effort ? ` · ${selectedModel.effort}` : ""}</p>}
        {showModelPicker && <NodeModelConfig key={runner} runner={runner} available={available} disabled={busy}
          choice={selectedModel} hint={`Applies to ${step} in the retry. Other steps keep their original models unless you switch runners.`}
          onChange={(choice) => setModelChoices((current) => ({ ...current, [runner]: choice ?? null }))} />}
      </div>}
      <p className="feature-note">Creates a new run from the same spec and base commit. Baseline checks run again.</p>
    </form>}
    {error && <p className="feature-note" role="alert">{error}</p>}
  </section>;
}
