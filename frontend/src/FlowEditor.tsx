import { useState } from "react";
import { GitBranch, Save, X } from "lucide-react";
import { api, type WorkflowGraph } from "./api";

const defaultId = "feature-flow-custom";

function fork(source: WorkflowGraph): WorkflowGraph {
  return {
    ...source, id: defaultId, name: source.id === "feature-bootstrap" ? "Custom feature flow" : source.name + " copy", version: 1,
  };
}

export function FlowEditor({ source, onPreview, onSave, onClose }: {
  source: WorkflowGraph;
  onPreview: (graph: WorkflowGraph | undefined) => void;
  onSave: (graph: WorkflowGraph) => void;
  onClose: () => void;
}) {
  const [copy, setCopy] = useState(source.id === "feature-bootstrap");
  const [text, setText] = useState(() => JSON.stringify(source.id === "feature-bootstrap" ? fork(source) : source, null, 2));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);

  let graph: WorkflowGraph | null = null;
  try {
    const data = JSON.parse(text);
    if (typeof data?.id === "string" && typeof data?.name === "string" && data.nodes?.outcome_review && Array.isArray(data.edges) && data.edges.every((edge: unknown) => !!edge && typeof edge === "object")) graph = data;
  } catch { /* Keep incomplete JSON editable. */ }

  function update(graph: WorkflowGraph) {
    setText(JSON.stringify(graph, null, 2));
    onPreview(undefined);
    setMessage("");
  }

  async function apply(save: boolean) {
    setBusy(true);
    setMessage("");
    setFailed(false);
    try {
      const data = JSON.parse(text);
      if (!copy && data.id !== source.id) throw new Error("Use Save as copy to change the flow ID.");
      const next = save ? await api.saveFlow(data, copy ? 0 : source.version) : await api.previewFlow(data);
      if (save) onSave(next);
      else {
        onPreview(next);
        setMessage("The draft is valid. Its routes are shown in the graph below.");
      }
    } catch (error) {
      setFailed(true);
      setMessage(error instanceof Error ? error.message : "Could not validate the flow.");
    } finally {
      setBusy(false);
    }
  }

  const decisionRoute = graph?.nodes.review_route ? "review_route" : "review_join";
  const isActionable = (condition: unknown) => condition && typeof condition === "object" &&
    "value" in condition && condition.value === "actionable_failure";
  const failureEdge = (source: string) => graph && graph.edges.find((edge) =>
    edge.source === source && (graph.nodes.review_route ? isActionable(edge.condition) : !edge.condition));
  const checkRoute = failureEdge("checks");
  const reviewRoute = failureEdge(decisionRoute);
  const repair = graph?.nodes.repair;
  function setFailureRoute(sourceId: "checks" | "review_join" | "review_route", target: "repair" | "verification_failed") {
    if (!graph) return;
    const edges = graph.edges.map((edge) => (
      edge === failureEdge(sourceId) ? { ...edge, target } : edge
    ));
    const nodes = { ...graph.nodes };
    if (target === "verification_failed" && !nodes.verification_failed) {
      nodes.verification_failed = {
        kind: "terminal", label: "Verification failed", handler: null, join: null,
        max_attempts: 1, max_visits: null, params: { status: "failed" },
      };
    }
    if (target === "repair" && !nodes.repair) {
      nodes.repair = source.nodes.repair ?? {
        kind: "action", label: "Repair candidate", handler: "feature_repair",
        join: null, max_attempts: 1, max_visits: 3, params: {},
      };
      edges.push({ source: "repair", target: "checks", label: "Recheck repair", condition: null });
    }
    if (!edges.some((edge) => edge.target === "verification_failed")) delete nodes.verification_failed;
    if (!edges.some((edge) => edge.target === "repair")) {
      delete nodes.repair;
      update({ ...graph, nodes, edges: edges.filter((edge) => edge.source !== "repair") });
    } else {
      update({ ...graph, nodes, edges });
    }
  }

  return <section className="feature-intake flow-editor" aria-labelledby="flow-editor-heading">
    <div className="feature-heading">
      <h2 id="flow-editor-heading">{copy ? "Create feature flow" : "Edit feature flow"}</h2>
      <button className="button quiet-button" onClick={onClose} type="button"><X size={16} />Close editor</button>
    </div>
    <p className="quiet">Configure retries and failure routes. Successful runs pass project checks, both independent reviews, and outcome approval.</p>
    {graph && <fieldset className="flow-fields" disabled={busy}>
      <label>Flow name<input value={graph.name} maxLength={100}
        onChange={(event) => update({ ...graph, name: event.target.value })} /></label>
      <label>Flow ID<input value={graph.id} maxLength={64} readOnly={!copy}
        onChange={(event) => update({ ...graph, id: event.target.value })} /></label>
      <label>Step budget<input type="number" min={1} max={1000} value={graph.max_steps ?? 80}
        onChange={(event) => update({ ...graph, max_steps: Number(event.target.value) })} /></label>
      <label className="auto-bugfix-option"><input type="checkbox" checked={graph.auto_bugfix ?? false}
        onChange={(event) => update({ ...graph, auto_bugfix: event.target.checked })} />
        Automatically start a Bugfix for an eligible offline regression</label>
      <label className="auto-bugfix-option"><input type="checkbox" checked={graph.god_mode ?? false}
        onChange={(event) => update({ ...graph, god_mode: event.target.checked })} />
        Enable God mode automatically for new runs (manual approval and handoff still required)</label>
      {repair && <label>Repair visits<input type="number" min={1} max={1000} value={repair.max_visits ?? 6}
        onChange={(event) => update({ ...graph, nodes: {
          ...graph.nodes, repair: { ...repair, max_visits: Number(event.target.value) },
        } })} /></label>}
      {checkRoute && ["repair", "verification_failed"].includes(checkRoute.target) && <label>When checks fail
        <select value={checkRoute.target}
          onChange={(event) => setFailureRoute("checks", event.target.value as "repair" | "verification_failed")}>
          <option value="repair">Repair and recheck</option><option value="verification_failed">End run as failed</option>
        </select></label>}
      {reviewRoute && ["repair", "verification_failed"].includes(reviewRoute.target) && <label>When review fails
        <select value={reviewRoute.target}
          onChange={(event) => setFailureRoute(decisionRoute, event.target.value as "repair" | "verification_failed")}>
          <option value="repair">Repair and recheck</option><option value="verification_failed">End run as failed</option>
        </select></label>}
    </fieldset>}
    <details>
      <summary>Graph declaration (JSON)</summary>
      <label className="flow-source">Workflow JSON<textarea rows={14} spellCheck={false} value={text} disabled={busy}
        onChange={(event) => {
          setText(event.target.value);
          onPreview(undefined);
          setMessage("");
        }} /></label>
    </details>
    {message && <p role={failed ? "alert" : "status"}>{message}</p>}
    <div className="flow-actions">
      {!copy && <button className="button quiet-button" type="button" disabled={busy || !graph} onClick={() => {
        if (graph) update(fork(graph));
        setCopy(true);
      }}>Save as copy</button>}
      <button className="button quiet-button" type="button" disabled={busy} onClick={() => void apply(false)}><GitBranch size={15} />Preview flow</button>
      <button className="button primary" type="button" disabled={busy} onClick={() => void apply(true)}><Save size={15} />Save flow</button>
    </div>
  </section>;
}
