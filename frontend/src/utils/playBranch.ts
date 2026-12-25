/**
 * 分支树（B7）：把平铺的排演记录折成可渲染的树。
 *
 * 数据来自 `GET /theatre` 的 `history`（每条带 `id` / `parent_id` / `root` /
 * `number`）。此前前端只把「当前回合的后续」平铺成一行按钮，三层以上的分叉
 * 看不出来，也点不回更早的节点。
 */
import type { TheatreRecord } from "@/api/theatre";

export interface BranchNode {
  record: TheatreRecord;
  /** 根为 0，每下一层 +1。 */
  depth: number;
  children: BranchNode[];
}

/** 把平铺记录折成树（按 id 升序，保证同一输入渲染顺序稳定）。 */
export function branchTree(history: TheatreRecord[] | undefined | null): BranchNode[] {
  const records = [...(history ?? [])].sort((a, b) => a.id - b.id);
  const byId = new Map<number, BranchNode>();
  for (const record of records) {
    byId.set(record.id, { record, depth: 0, children: [] });
  }
  const roots: BranchNode[] = [];
  for (const record of records) {
    const node = byId.get(record.id)!;
    const parent = record.parent_id != null ? byId.get(record.parent_id) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  const walk = (node: BranchNode, depth: number): void => {
    node.depth = depth;
    for (const child of node.children) walk(child, depth + 1);
  };
  for (const root of roots) walk(root, 0);
  return roots;
}

/** 深度优先摊平（渲染用）：同一层按 id 升序。 */
export function flattenTree(nodes: BranchNode[]): BranchNode[] {
  const out: BranchNode[] = [];
  const walk = (node: BranchNode): void => {
    out.push(node);
    for (const child of node.children) walk(child);
  };
  for (const node of nodes) walk(node);
  return out;
}

/** 树的最大层数（根算 1 层）。 */
export function treeDepth(nodes: BranchNode[]): number {
  if (!nodes.length) return 0;
  return Math.max(...flattenTree(nodes).map(node => node.depth)) + 1;
}
