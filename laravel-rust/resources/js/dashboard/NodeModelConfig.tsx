import { useEffect, useState } from "react";
import { api, runnerLabels, type ModelChoice, type ModelOption, type NodeSpec, type Runner } from "./api";

export function usesRunner(node?: NodeSpec): boolean {
  return node?.kind === "action" && ["feature_plan", "feature_split_plan", "feature_implement", "feature_review", "feature_repair"].includes(node.handler ?? "");
}

export function NodeModelConfig({ runner, available, choice, onChange, disabled = false, hint = "Applies to this step when you start the feature. An active run can’t be changed.", ariaLabel = "Node model settings" }: {
  runner: Runner;
  ariaLabel?: string;
  available: boolean;
  choice?: ModelChoice;
  disabled?: boolean;
  hint?: string;
  onChange: (choice: ModelChoice | undefined) => void;
}) {
  const [models, setModels] = useState<ModelOption[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!available) return;
    const controller = new AbortController();
    api.runnerModels(runner, controller.signal).then((items) => {
      if (!controller.signal.aborted) setModels(items);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [runner, available, reload]);

  const selected = models?.find((item) => item.id === choice?.model);
  return <section className="node-model-config" aria-label={ariaLabel}>
    <p>Model for this step · {runnerLabels[runner]}</p>
    {!available ? <p className="feature-note">Select an available runner in Feature delivery.</p> :
      error ? <><p className="feature-note" role="alert">{error}</p><button className="button" type="button" onClick={() => {
        setError(null);
        setReload((value) => value + 1);
      }}>Retry model discovery</button></> :
      !models ? <p className="feature-note" role="status">Loading models…</p> : <>
        <label>Model<select value={choice?.model ?? ""} disabled={disabled} onChange={(event) =>
          onChange(event.target.value ? { model: event.target.value, effort: null } : undefined)}>
          <option value="">Runner default</option>
          {choice && !selected && <option value={choice.model} disabled>{choice.model} (not available)</option>}
          {models.map(({ id }) => <option key={id}>{id}</option>)}
        </select></label>
        {selected && selected.efforts.length > 0 && <label>{runner === "opencode" ? "Effort / variant" : "Reasoning effort"}
          <select value={choice?.effort ?? ""} disabled={disabled} onChange={(event) =>
            onChange({ model: selected.id, effort: event.target.value || null })}>
            <option value="">Model default</option>
            {selected.efforts.map((effort) => <option key={effort}>{effort}</option>)}
          </select></label>}
        <p className="feature-note">{hint}</p>
      </>}
  </section>;
}
