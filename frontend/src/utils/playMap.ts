/**
 * 文游地图纯函数（upgrade3 / B16）：可达性 + 确定性节点坐标 + 连线。
 *
 * 坐标只用 `hash32(name)` 与固定半径，同数据同图；SVG 连线与节点按钮共用
 * `0..MAP_SIZE` 这一套坐标系（节点按百分比绝对定位），不再出现「线是一张图、
 * 节点是另一排 chip」的割裂。
 */
import { hash32 } from "@/utils/proceduralArt";
import type { PlaceNode, WorldPlaces } from "@/api/theatre";

export const MAP_SIZE = 280;
export const MAP_CENTER = MAP_SIZE / 2;
export const MAP_RADIUS = 96;

/**
 * 可达地点（与后端 `play_world._apply_move` 一致）：
 * - `adjacency === "fallback_fully_connected"`：未声明邻接，其余节点全可达；
 * - 否则只认当前节点的 `neighbors`（过滤不存在的节点与自身），空就空——不再兜底全联通。
 */
export function reachablePlaces(places?: WorldPlaces | null): string[] {
  if (!places) return [];
  const nodes = places.nodes ?? {};
  const current = places.current || "";
  if (places.adjacency === "fallback_fully_connected") {
    return Object.keys(nodes).filter((name) => name !== current).sort();
  }
  const node = nodes[current];
  if (!node || !Array.isArray(node.neighbors)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const name of node.neighbors) {
    if (name === current || !nodes[name] || seen.has(name)) continue;
    seen.add(name);
    out.push(name);
  }
  return out;
}

export interface MapNodeView {
  name: string;
  x: number;
  y: number;
  current: boolean;
  unlocked: boolean;
  neighbors: string[];
  detail: PlaceNode | undefined;
}

export interface MapEdgeView {
  a: string;
  b: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** 按名字排序的节点 + 确定性坐标（与旧版公式一致）。 */
export function mapNodeViews(places?: WorldPlaces | null, reachable: string[] = []): MapNodeView[] {
  const nodes = places?.nodes ?? {};
  const names = Object.keys(nodes).sort();
  const reach = new Set(reachable ?? []);
  const current = places?.current || "";
  return names.map((name, index) => {
    const hash = hash32(name);
    const angle = names.length === 1
      ? -Math.PI / 2
      : (hash % 360) * (Math.PI / 180) + index * (Math.PI * 2 / Math.max(1, names.length));
    const radius = names.length === 1 ? 0 : MAP_RADIUS;
    return {
      name,
      x: Number((MAP_CENTER + radius * Math.cos(angle)).toFixed(2)),
      y: Number((MAP_CENTER + radius * Math.sin(angle)).toFixed(2)),
      current: current === name,
      unlocked: reach.has(name) || current === name,
      neighbors: [...new Set(nodes[name]?.neighbors ?? [])],
      detail: nodes[name],
    };
  });
}

/** 无向边：每条边只画一次；只画两端都在图里的边。 */
export function mapEdgeViews(nodes: MapNodeView[]): MapEdgeView[] {
  const byName = new Map(nodes.map((node) => [node.name, node]));
  const out: MapEdgeView[] = [];
  for (const node of nodes) {
    for (const neighbor of node.neighbors) {
      if (neighbor <= node.name) continue;
      const other = byName.get(neighbor);
      if (!other) continue;
      out.push({ a: node.name, b: neighbor, x1: node.x, y1: node.y, x2: other.x, y2: other.y });
    }
  }
  return out;
}

/** 移动预算文案：预算非空时显示 `已用 1 / 预算 5`，否则只显示已用。 */
export function budgetText(places?: WorldPlaces | null): string {
  if (!places) return "";
  const spent = Number.isFinite(places.spent) ? places.spent : 0;
  return places.budget !== null && places.budget !== undefined
    ? `已用 ${spent} / 预算 ${places.budget}`
    : `已用 ${spent}`;
}

/** 预算使用比例（0..100）；没有预算或预算非正数时返回 null（不编造进度）。 */
export function budgetPercent(places?: WorldPlaces | null): number | null {
  if (!places || places.budget === null || places.budget === undefined || !(places.budget > 0)) return null;
  const spent = Number.isFinite(places.spent) ? places.spent : 0;
  return Math.max(0, Math.min(100, Math.round((spent / places.budget) * 100)));
}
