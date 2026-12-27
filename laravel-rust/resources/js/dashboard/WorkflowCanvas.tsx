import { memo, useEffect, useMemo } from "react";
import {
  Background, BackgroundVariant, BaseEdge, Handle, MarkerType, Position, ReactFlow,
  ViewportPortal, getSmoothStepPath, useReactFlow, useViewportStore,
  type Edge, type EdgeProps, type Node, type NodeProps, type XYPosition,
} from "@xyflow/react";
import {
  Ban, Check, Circle, CircleAlert, CircleCheck, CircleDashed, CircleX, Clock3, FileText, Focus,
  GitBranch, GitMerge, ListChecks, LoaderCircle, LockKeyhole, Minus, Plus, Radio, RotateCcw,
  ShieldCheck, Workflow, Wrench,
} from "lucide-react";

import { isFeatureFlow, type NodeSpec, type WorkflowGraph } from "./api";
import { edgeRole, formatTokens, statusLabels, type NodeState, type NodeStatus } from "./graph-state";
import { isDemoLayout, nodeHeight, nodeWidth, positions, roundedPath, routeFor } from "./graph-layout";

type CardData = {
  spec: NodeSpec;
  label: string;
  execution: NodeState;
};
type CardNode = Node<CardData, "workflowCard">;
type EdgeData = {
  via?: XYPosition[];
  traversals: number;
  edgeKey: string;
  stroke: string;
  width: number;
  opacity: number;
  dash?: string;
};
type RoutedEdge = Edge<EdgeData, "workflowEdge">;

const kindIcons = {
  action: Circle,
  fork: GitBranch,
  join: GitMerge,
  approval: LockKeyhole,
  terminal: CircleCheck,
};

const actionIcons: Record<string, typeof Circle> = {
  requirements: FileText,
  design: Workflow,
  plan: ListChecks,
  test: Check,
  architecture_review: ShieldCheck,
  security_review: ShieldCheck,
  revise_implementation: Wrench,
  revise_design: Wrench,
  revise_security: Wrench,
  telemetry: Radio,
};

const statusIcons: Record<NodeStatus, typeof Circle> = {
  pending: CircleDashed,
  running: LoaderCircle,
  complete: CircleCheck,
  finding: CircleAlert,
  waiting: Clock3,
  failed: CircleX,
  stopped: Ban,
};

const sides = [Position.Left, Position.Right, Position.Top, Position.Bottom];
// Cards have fixed dimensions. Seed handles so edges can render even before
// React Flow observes the DOM, including when a run snapshot replaces a preview.
const cardHandles: NonNullable<CardNode["handles"]> = sides.flatMap((position) => {
  const x = position === Position.Left ? -.5 : position === Position.Right ? nodeWidth - .5 : (nodeWidth - 1) / 2;
  const y = position === Position.Top ? -.5 : position === Position.Bottom ? nodeHeight - .5 : (nodeHeight - 1) / 2;
  return (["source", "target"] as const).map((type) => ({ id: `${type}-${position}`, type, position, x, y, width: 1, height: 1 }));
});

const WorkflowCard = memo(function WorkflowCard({ id, data }: NodeProps<CardNode>) {
  const { spec, label, execution } = data;
  const Icon = actionIcons[id] ?? kindIcons[spec.kind];
  const StatusIcon = statusIcons[execution.status];
  const approvalNeeded = id === "outcome_review" && execution.status === "waiting";
  const statusLabel = approvalNeeded ? "Approval needed" : statusLabels[execution.status];
  const usage = execution.usage && execution.usage.total_tokens > 0 ?
    ` · ${formatTokens(execution.usage.total_tokens)} tokens` : "";
  const hint = execution.visits > 1 ? `Visit ${execution.visits} · ${statusLabel}${usage}` :
    `${statusLabel}${usage}`;
  const usageDetail = execution.usage && `${execution.usage.input_tokens.toLocaleString()} input · ${execution.usage.output_tokens.toLocaleString()} output`;

  return (
    <div className={`workflow-card workflow-card--${spec.kind} is-${execution.status}${approvalNeeded ? " is-approval-needed" : ""}`}
      data-testid={`graph-node-${id}`} title={`${label} · ${hint}${usageDetail ? ` · ${usageDetail}` : ""}`}>
      {sides.flatMap((side) => [
        <Handle key={`target-${side}`} type="target" position={side} id={`target-${side}`} />,
        <Handle key={`source-${side}`} type="source" position={side} id={`source-${side}`} />,
      ])}
      <div className="card-icon"><Icon size={14} strokeWidth={1.85} /></div>
      <div className="card-copy"><strong>{label}</strong></div>
      <span className={`node-status node-status--${execution.status}`} title={statusLabel}
        aria-label={statusLabel} role="img" data-node-status={execution.status}>
        <StatusIcon size={13} strokeWidth={2.15} aria-hidden="true" />
      </span>
      {execution.visits > 1 && <span className="node-retry" title={`Retried · ${execution.visits} visits`}
        aria-label={`Retried · ${execution.visits} visits`} role="img" data-node-visits={execution.visits}>
        <RotateCcw size={9} strokeWidth={2.4} aria-hidden="true" /><span>{execution.visits}</span>
      </span>}
    </div>
  );
});

function attemptOffsets(traversals: number) {
  // Keep each traversal as its own close parallel stroke so repeated repair loops visibly thicken.
  const extra = Math.min(Math.max(traversals - 1, 0), 5);
  return Array.from({ length: extra }, (_, index) => {
    const step = Math.floor(index / 2) + 1;
    return (index % 2 === 0 ? 1 : -1) * step * 1.8;
  });
}

function WorkflowEdge({ data, sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition, markerEnd }: EdgeProps<RoutedEdge>) {
  const path = data?.via ? roundedPath([{ x: sourceX, y: sourceY }, ...data.via, { x: targetX, y: targetY }]) :
    getSmoothStepPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition,
      borderRadius: 12, offset: 12 })[0];
  const traversals = data?.traversals ?? 0;
  const horizontal = sourcePosition === Position.Left || sourcePosition === Position.Right;
  const lineStyle = {
    stroke: data?.stroke ?? "#667972",
    strokeWidth: data?.width ?? 1.2,
    opacity: data?.opacity ?? 0.4,
    strokeDasharray: data?.dash,
  };

  return (
    <g className="workflow-edge" data-edge-key={data?.edgeKey} data-traversals={traversals}>
      <BaseEdge path={path} markerEnd={markerEnd} style={lineStyle} interactionWidth={0} />
      {attemptOffsets(traversals).map((offset) => (
        <path key={offset} d={path} className="workflow-edge-attempt" fill="none" style={lineStyle}
          transform={horizontal ? `translate(0 ${offset})` : `translate(${offset} 0)`} />
      ))}
    </g>
  );
}

const nodeTypes = { workflowCard: WorkflowCard };
const edgeTypes = { workflowEdge: WorkflowEdge };
const fitViewOptions = { padding: 0.16, minZoom: 0.12, maxZoom: 1.12 };
// Include the external learning loop and phase labels, which extend beyond the nodes.
const demoBounds = { x: 2, y: -9, width: 910, height: 582 };

function CanvasTools({ demo, inspectionTarget, focusX, focusY }: {
  demo: boolean;
  inspectionTarget?: { node: string } | null;
  focusX?: number;
  focusY?: number;
}) {
  const { zoomIn, zoomOut, fitView, fitBounds, getViewport, setCenter } = useReactFlow();
  const width = useViewportStore((store) => store.width);
  const height = useViewportStore((store) => store.height);

  useEffect(() => {
    if (demo && width && height) void fitBounds(demoBounds, { padding: 0.04 });
  }, [demo, width, height, fitBounds]);

  useEffect(() => {
    if (!inspectionTarget || focusX === undefined || focusY === undefined || !width || !height) return;
    const { x, y, zoom } = getViewport();
    const left = x + focusX * zoom;
    const top = y + focusY * zoom;
    const margin = 8;
    // Don't move a visible step or zoom away from its connecting routes.
    if (left < margin || top < margin || left + nodeWidth * zoom > width - margin || top + nodeHeight * zoom > height - margin) {
      void setCenter(focusX + nodeWidth / 2, focusY + nodeHeight / 2, { zoom });
    }
  }, [inspectionTarget, focusX, focusY, width, height, getViewport, setCenter]);

  function fitGraph() {
    if (demo) return fitBounds(demoBounds, { padding: 0.04, duration: 210 });
    return fitView({ ...fitViewOptions, duration: 210 });
  }
  return (
    <div className="canvas-tools" aria-label="Graph zoom controls">
      <button type="button" aria-label="Zoom out" title="Zoom out" onClick={() => zoomOut({ duration: 160 })}><Minus size={15} /></button>
      <button type="button" aria-label="Fit graph" title="Fit graph" onClick={() => void fitGraph()}><Focus size={15} /></button>
      <button type="button" aria-label="Zoom in" title="Zoom in" onClick={() => zoomIn({ duration: 160 })}><Plus size={15} /></button>
    </div>
  );
}

function PhaseLabels() {
  return (
    <ViewportPortal>
      <div className="phase" style={{ top: 43, left: 37 }}>Specify &amp; build</div>
      <div className="phase" style={{ top: 169, left: 37 }}>Verify &amp; correct</div>
      <div className="phase" style={{ top: 383, left: 37 }}>Approve &amp; learn</div>
      <div className="learning-path" style={{ top: 5, left: 399 }}>Telemetry → requirements</div>
    </ViewportPortal>
  );
}

interface Props {
  graph: WorkflowGraph;
  states: Record<string, NodeState>;
  visitedEdges: Set<string>;
  edgeTraversals: Record<string, number>;
  selected: string | null;
  inspectionTarget?: { node: string } | null;
  onSelect: (node: string | null) => void;
}

export function WorkflowCanvas({ graph, states, visitedEdges, edgeTraversals, selected, inspectionTarget, onSelect }: Props) {
  const demo = isDemoLayout(graph);
  const approvalPending = states.outcome_review?.status === "waiting";
  const layout = useMemo(() => positions(graph), [graph]);
  const focus = inspectionTarget ? layout[inspectionTarget.node] : undefined;

  const nodes: CardNode[] = Object.entries(graph.nodes).map(([id, spec]) => {
    const execution = states[id];
    const label = spec.label || id.replaceAll("_", " ");
    return {
      id, data: { spec, label, execution }, position: layout[id], type: "workflowCard",
      width: nodeWidth, height: nodeHeight, handles: cardHandles, selected: id === selected,
      ariaLabel: `${label}: ${statusLabels[execution.status]}`,
    };
  });

  const edges: RoutedEdge[] = graph.edges.map((edge, index) => {
    const key = `${edge.source}:${edge.target}`;
    const traversals = edgeTraversals[key] ?? (visitedEdges.has(key) ? 1 : 0);
    const traversed = traversals > 0;
    const role = edgeRole(edge.source, edge.target);
    const route = routeFor(key, layout[edge.source], layout[edge.target], demo, isFeatureFlow(graph));
    const alternate = Boolean(edge.condition) || role !== "forward" || edge.label === "Declined or expired";
    const stroke = role === "learning" ? (traversed ? "#4953a4" : "#626bb0") :
      role === "correction" ? (traversed ? "#755019" : "#8a6226") : traversed ? "#246451" : "#667972";
    const label = edge.label || `${graph.nodes[edge.source].label} to ${graph.nodes[edge.target].label}`;

    return {
      id: `${key}:${index}`, source: edge.source, target: edge.target, type: "workflowEdge",
      sourceHandle: "source-" + route.from, targetHandle: "target-" + route.to,
      data: {
        via: route.via, traversals, edgeKey: key, stroke, width: traversed ? 2.4 : 1.2,
        opacity: traversed ? 1 : 0.4, dash: alternate ? "5 3" : undefined,
      },
      selectable: false,
      ariaLabel: `${label}${traversals > 1 ? `, ${traversals} traversals` : ""}`,
      markerEnd: { type: MarkerType.ArrowClosed, color: stroke, height: 13, width: 13 },
    };
  });

  return (
    <div className={`graph-stage${approvalPending ? " is-approval-pending" : ""}`} data-testid="workflow-graph">
      <ReactFlow
        nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
        fitView={!demo} fitViewOptions={fitViewOptions} minZoom={0.12} maxZoom={2.5}
        nodesDraggable={false} nodesConnectable={false} edgesReconnectable={false}
        panOnScroll={false} zoomOnScroll={false} selectionOnDrag={false}
        onNodeClick={(_, node) => onSelect(selected === node.id ? null : node.id)}
        onPaneClick={() => onSelect(null)} proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#dce4df" />
        {demo && <PhaseLabels />}
        <CanvasTools demo={demo} inspectionTarget={inspectionTarget} focusX={focus?.x} focusY={focus?.y} />
      </ReactFlow>
    </div>
  );
}
