import { Position, type XYPosition } from "@xyflow/react";
import type { WorkflowGraph } from "./api";

export const nodeWidth = 144;
export const nodeHeight = 46;

const demoPositions: Record<string, XYPosition> = {
  requirements: { x: 37, y: 75 },
  design: { x: 205, y: 75 },
  plan: { x: 373, y: 75 },
  develop: { x: 541, y: 75 },
  implement_application: { x: 709, y: 43 },
  implement_configuration: { x: 709, y: 108 },
  develop_join: { x: 709, y: 234 },
  integrate: { x: 541, y: 234 },
  test: { x: 373, y: 234 },
  review: { x: 205, y: 234 },
  architecture_review: { x: 37, y: 202 },
  security_review: { x: 37, y: 267 },
  revise_design: { x: 205, y: 155 },
  revise_implementation: { x: 373, y: 326 },
  revise_security: { x: 205, y: 326 },
  review_join: { x: 37, y: 418 },
  package: { x: 205, y: 418 },
  approve: { x: 373, y: 418 },
  release: { x: 541, y: 418 },
  telemetry: { x: 709, y: 418 },
  review_failed: { x: 37, y: 510 },
  rejected: { x: 373, y: 510 },
  done: { x: 709, y: 510 },
};

export function isDemoLayout(graph: WorkflowGraph) {
  // Respect snapshots and custom topologies rather than relying on a graph ID.
  return Object.keys(graph.nodes).length === Object.keys(demoPositions).length &&
    Object.keys(graph.nodes).every((id) => id in demoPositions);
}

export function positions(graph: WorkflowGraph): Record<string, XYPosition> {
  if (isDemoLayout(graph)) return demoPositions;

  const layers = new Map([[graph.entry, 0]]);
  const queue = [graph.entry];
  for (let index = 0; index < queue.length; index++) {
    const from = queue[index];
    for (const edge of graph.edges.filter(({ source }) => source === from)) {
      if (layers.has(edge.target)) continue;
      layers.set(edge.target, layers.get(from)! + 1);
      queue.push(edge.target);
    }
  }

  const rowByLayer = new Map<number, number>();
  return Object.fromEntries(Object.keys(graph.nodes).map((id) => {
    const layer = layers.get(id) ?? 0;
    const row = rowByLayer.get(layer) ?? 0;
    rowByLayer.set(layer, row + 1);
    return [id, { x: layer * 205 + 25, y: row * 100 + 25 }];
  }));
}

type Route = {
  from: Position;
  to: Position;
  via?: XYPosition[];
};

const { Left, Right, Top, Bottom } = Position;
const routes: Record<string, Route> = {
  "implement_application:develop_join": { from: Right, to: Right, via: [{ x: 871, y: 66 }, { x: 871, y: 257 }] },
  "implement_configuration:develop_join": { from: Right, to: Right, via: [{ x: 871, y: 131 }, { x: 871, y: 257 }] },
  "architecture_review:review_join": { from: Left, to: Left, via: [{ x: 19, y: 225 }, { x: 19, y: 441 }] },
  "security_review:review_join": { from: Left, to: Left, via: [{ x: 19, y: 290 }, { x: 19, y: 441 }] },
  "test:revise_implementation": { from: Bottom, to: Top },
  "revise_implementation:test": { from: Right, to: Bottom, via: [{ x: 529, y: 349 }, { x: 529, y: 297 }, { x: 445, y: 297 }] },
  "review_join:revise_design": { from: Right, to: Left, via: [{ x: 192, y: 441 }, { x: 192, y: 178 }] },
  "revise_design:design": { from: Top, to: Bottom },
  "review_join:revise_security": { from: Top, to: Left, via: [{ x: 109, y: 349 }] },
  "revise_security:test": { from: Right, to: Bottom, via: [{ x: 360, y: 349 }, { x: 360, y: 311 }, { x: 445, y: 311 }] },
  "telemetry:requirements": { from: Right, to: Top, via: [{ x: 897, y: 441 }, { x: 897, y: 15 }, { x: 109, y: 15 }] },
};

export function routeFor(id: string, source: XYPosition, target: XYPosition, demo: boolean): Route {
  if (demo && routes[id]) return routes[id];
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  if (Math.abs(dx) >= Math.abs(dy) / 1.5 && dx !== 0) {
    return dx > 0 ? { from: Right, to: Left } : { from: Left, to: Right };
  }
  return dy >= 0 ? { from: Bottom, to: Top } : { from: Top, to: Bottom };
}

export function roundedPath(points: XYPosition[]) {
  const first = points[0];
  const last = points[points.length - 1];
  let path = `M ${first.x} ${first.y}`;
  for (let index = 1; index < points.length - 1; index++) {
    const current = points[index];
    const incoming = direction(current, points[index - 1]);
    const outgoing = direction(current, points[index + 1]);
    path += ` L ${incoming.x} ${incoming.y} Q ${current.x} ${current.y} ${outgoing.x} ${outgoing.y}`;
  }
  return path + ` L ${last.x} ${last.y}`;
}

function direction(from: XYPosition, to: XYPosition): XYPosition {
  const distance = Math.hypot(to.x - from.x, to.y - from.y);
  const ratio = distance ? Math.min(0.5, 9 / distance) : 0;
  return { x: from.x + (to.x - from.x) * ratio, y: from.y + (to.y - from.y) * ratio };
}
