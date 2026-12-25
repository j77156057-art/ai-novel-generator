import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { branchTree, flattenTree, treeDepth } from "@/utils/playBranch";
import type { TheatreRecord } from "@/api/theatre";

function record(id: number, parent: number | null, over: Partial<TheatreRecord> = {}): TheatreRecord {
  return {
    id, root: 1, parent_id: parent, place: `地点${id}`, number: 1,
    hook: `悬念${id}`, end: false, ...over,
  };
}

/** 一棵 3 层的树：1 → 2 → 3，且 2 还有一个兄弟分支 4。 */
const HISTORY = [
  record(1, null),
  record(2, 1),
  record(3, 2),
  record(4, 2),
  record(5, 4),
];

describe("分支树（B7）", () => {
  it("V4：≥3 层的分支树能折出来，层数可读", () => {
    const tree = branchTree(HISTORY);
    expect(tree.map(node => node.record.id)).toEqual([1]);
    expect(treeDepth(tree)).toBe(4); // 1 → 2 → 4 → 5
    const flat = flattenTree(tree);
    expect(flat.map(node => [node.record.id, node.depth])).toEqual([
      [1, 0], [2, 1], [3, 2], [4, 2], [5, 3],
    ]);
  });

  it("节点可跳转：每个节点都带 id（渲染成按钮调 open(id)）", () => {
    const flat = flattenTree(branchTree(HISTORY));
    expect(flat.every(node => Number.isInteger(node.record.id))).toBe(true);
    const source = readFileSync(
      resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
    expect(source).toContain('data-testid="branch-tree"');
    expect(source).toContain("open(node.record.id)");
    expect(source).toContain("node.depth * 16");
  });

  it("空历史 / 老数据（缺 parent_id）不炸", () => {
    expect(branchTree([])).toEqual([]);
    expect(branchTree(undefined)).toEqual([]);
    expect(treeDepth([])).toBe(0);
    const orphans = branchTree([record(9, 999)]);
    expect(orphans.map(node => node.record.id)).toEqual([9]);
  });

  it("同一输入渲染顺序稳定（按 id 升序）", () => {
    const shuffled = [...HISTORY].reverse();
    expect(flattenTree(branchTree(shuffled)).map(n => n.record.id))
      .toEqual(flattenTree(branchTree(HISTORY)).map(n => n.record.id));
  });

  it("存档点可从存档点继续（前端调 open(checkpoint.turn_id)）", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
    expect(source).toContain('data-testid="checkpoints"');
    expect(source).toContain("open(mark.turn_id)");
    expect(source).toContain('data-testid="mark-checkpoint"');
    expect(source).toContain("addPlayCheckpoint");
  });
});
