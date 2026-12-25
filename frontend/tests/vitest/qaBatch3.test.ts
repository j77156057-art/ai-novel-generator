/**
 * QA 独立验证（批次 3 · 前端）：分支树 + 世界状态投影（B7 / B8 / B11 展示口径）。
 *
 * 不复用实现者的 `worldState.test.ts` / `playBranch.test.ts` 的断言：
 * 这里重点钉三件事——「只分组不折叠」「mixed 必须显示数量未跟踪」「树在
 * 空历史 / 孤儿 / 乱序 / 环 下不炸」。
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  characterSheet, quantityText, stateCount, stateGroups, stateItems, stateText,
  STATE_KINDS,
} from "@/utils/worldState";
import { branchTree, flattenTree, treeDepth } from "@/utils/playBranch";
import type { WorldState } from "@/api/theatre";
import type { TheatreRecord } from "@/api/theatre";

const ROOT = resolve(__dirname, "../..");

function world(objects: WorldState["objects"], extra: Partial<WorldState> = {}): WorldState {
  return { version: "play-world-v1", objects, ...extra };
}

describe("worldState：只读后端投影（B8）", () => {
  it("按 kind 分组，六类恒定存在；顺序与 OBJECT_KINDS 一致", () => {
    const data = world({
      scene: { 北港: { after: "入夜", reason: "船离岸", turn_id: 2, seq: 1 } },
      item: {
        旧船票: {
          after: { name: "旧船票", qty: 2, unit: "张", owner: "秋" },
          reason: "捡到", turn_id: 1, seq: 1, mixed: false, depleted: false,
        },
      },
      character: { 秋: { after: "警觉", reason: "有人跟踪", turn_id: 3, seq: 2 } },
    });
    const groups = stateGroups(data);
    expect(Object.keys(groups)).toEqual(STATE_KINDS);
    expect(groups.item.map(i => i.target)).toEqual(["旧船票"]);
    expect(groups.scene.map(i => i.target)).toEqual(["北港"]);
    expect(groups.character.map(i => i.target)).toEqual(["秋"]);
    expect(groups.rule).toEqual([]);
    expect(groups.resource).toEqual([]);
    expect(groups.relationship).toEqual([]);
    // 摊平顺序按 STATE_KINDS（scene 在 item 前），不是按 turn_id
    expect(stateItems(data).map(i => `${i.kind}/${i.target}`)).toEqual([
      "scene/北港", "character/秋", "item/旧船票",
    ]);
    expect(stateCount(data)).toBe(3);
  });

  it("**不折叠**：ledger / dropped 里更早的变更不会出现在状态里", () => {
    const data = world(
      { item: { 旧船票: { after: "一张", reason: "用掉", turn_id: 9, seq: 2 } } },
      {
        ledger: [
          { turn_id: 1, seq: 1, kind: "item", target: "旧船票", before: null,
            after: "两张", reason: "捡到", accepted: true, reject_reason: "" },
          { turn_id: 2, seq: 1, kind: "item", target: "铜钥匙", before: null,
            after: "一把", reason: "捡到", accepted: true, reject_reason: "" },
          { turn_id: 3, seq: 0, kind: "item", target: "万能钥匙", before: null,
            after: "一把", reason: "凭空给出", accepted: false,
            reject_reason: "unknown_item：x" },
        ],
        dropped: [],
      },
    );
    const items = stateItems(data);
    expect(items.map(i => i.target)).toEqual(["旧船票"]);           // 只认 objects
    expect(items[0].after).toBe("一张");
    expect(items[0].turn_id).toBe(9);            // 取的是 objects 里的那条
    expect(stateText(items[0])).toBe("一张");
    // ledger 里被拒的对象、更早的铜钥匙都不该冒出来
    expect(JSON.stringify(items)).not.toContain("铜钥匙");
    expect(JSON.stringify(items)).not.toContain("万能钥匙");
  });

  it("mixed=True 必须显示「数量未跟踪」，有 qty 也不只显示数字", () => {
    const withQty = stateText({
      kind: "item", target: "旧船票",
      after: { name: "旧船票", qty: 2, unit: "张", owner: "秋" },
      reason: "x", turn_id: 1, mixed: true, depleted: false,
    });
    expect(withQty).toContain("数量未跟踪");
    expect(withQty).toContain("2张");
    const noQty = stateText({
      kind: "item", target: "旧船票", after: "纸发黄了",
      reason: "x", turn_id: 1, mixed: true, depleted: false,
    });
    expect(noQty).toBe("数量未跟踪");
  });

  it("结构化数量与角色卡展示", () => {
    const item = {
      kind: "item" as const, target: "旧船票",
      after: { name: "旧船票", qty: 0, unit: "张", owner: "秋" },
      reason: "用完了", turn_id: 4, mixed: false, depleted: true,
    };
    expect(quantityText(item)).toBe("0张 · 秋");
    expect(stateText(item)).toBe("0张 · 秋");        // depleted 仍显示 0，不藏
    expect(stateText({ ...item, after: { name: "旧船票" } })).toBe('{"name":"旧船票"}');

    const sheet = characterSheet({
      kind: "character", target: "秋",
      after: { name: "秋", attributes: { 体魄: 16 }, skills: { 潜行: 2 } },
      reason: "检定成长", turn_id: 5, mixed: false, depleted: false,
    });
    expect(sheet).toEqual({ attributes: { 体魄: 16 }, skills: { 潜行: 2 } });
    // 结构化角色 → 一行字给技能；自由文本角色 → 原样
    expect(stateText({
      kind: "character", target: "秋",
      after: { name: "秋", attributes: { 体魄: 16 }, skills: { 潜行: 2 } },
      reason: "检定成长", turn_id: 5, mixed: false, depleted: false,
    })).toBe("潜行 2");
  });

  it("空状态 / 老行没有 world_state → 空结果，不编造", () => {
    for (const empty of [undefined, null, world({}), { version: "x", objects: {} }]) {
      expect(stateItems(empty as WorldState | undefined)).toEqual([]);
      expect(stateCount(empty as WorldState | undefined)).toBe(0);
      const groups = stateGroups(empty as WorldState | undefined);
      expect(Object.keys(groups)).toEqual(STATE_KINDS);
      expect(STATE_KINDS.every(kind => groups[kind].length === 0)).toBe(true);
    }
  });
});

function rec(id: number, parent_id: number | null, root = 1): TheatreRecord {
  return {
    id, root, parent_id, place: `地点${id}`, number: 1, hook: "", end: false,
  };
}

describe("playBranch：分支树（B7）", () => {
  it("四层链（1→2→4→5）折得出、深度可读、节点可点（带 id）", () => {
    const tree = branchTree([rec(1, null), rec(2, 1), rec(4, 2), rec(5, 4)]);
    expect(tree).toHaveLength(1);
    expect(tree[0].record.id).toBe(1);
    expect(tree[0].depth).toBe(0);
    expect(treeDepth(tree)).toBe(4);
    const flat = flattenTree(tree);
    expect(flat.map(n => [n.record.id, n.depth])).toEqual([[1, 0], [2, 1], [4, 2], [5, 3]]);
  });

  it("同一根下的两条分支都保留，深度各自算", () => {
    const tree = branchTree([
      rec(1, null), rec(2, 1), rec(3, 1), rec(4, 2), rec(5, 3),
    ]);
    const flat = flattenTree(tree);
    expect(flat.map(n => n.record.id)).toEqual([1, 2, 4, 3, 5]);
    expect(flat.find(n => n.record.id === 4)!.depth).toBe(2);
    expect(flat.find(n => n.record.id === 5)!.depth).toBe(2);
    expect(treeDepth(tree)).toBe(3);
  });

  it("乱序输入结果一致（渲染顺序稳定）", () => {
    const records = [rec(5, 4), rec(2, 1), rec(1, null), rec(4, 2), rec(3, 1)];
    const a = JSON.stringify(flattenTree(branchTree(records)));
    const b = JSON.stringify(flattenTree(branchTree([...records].reverse())));
    expect(a).toBe(b);
  });

  it("空历史 / 缺 parent_id / 孤儿记录 / 环 都不炸", () => {
    expect(branchTree([])).toEqual([]);
    expect(branchTree(undefined)).toEqual([]);
    expect(branchTree(null)).toEqual([]);
    expect(treeDepth([])).toBe(0);

    // 孤儿：parent_id 指向不存在的记录 → 当根处理（不丢数据，也不崩）
    const orphan = branchTree([rec(7, 999)]);
    expect(orphan).toHaveLength(1);
    expect(orphan[0].record.id).toBe(7);
    expect(orphan[0].depth).toBe(0);

    // 环：1↔2 互为父子 → 没有根，渲染为空但不挂起
    expect(branchTree([rec(1, 2), rec(2, 1)])).toEqual([]);
    // 自指
    expect(branchTree([rec(3, 3)])).toEqual([]);
    expect(flattenTree([])).toEqual([]);
  });

  it("根自带 parent_id=null 与带 root 字段的记录都认", () => {
    const tree = branchTree([rec(1, null, 1), { ...rec(2, 1, 1), root: 1 }]);
    expect(flattenTree(tree).map(n => n.record.id)).toEqual([1, 2]);
  });
});

describe("源码级：B8 真的落地了", () => {
  it("TheatreView 不再自己折叠，改读 world_state", () => {
    const view = readFileSync(resolve(ROOT, "src/views/TheatreView.vue"), "utf-8");
    expect(view).not.toContain("latestChanges");
    expect(view).not.toContain("allChanges");
    expect(view).toContain("worldState");
    expect(view).toContain("stateGroups");
    // B7 的两个 UI 钩子都在
    expect(view).toContain('data-testid="branch-tree"');
    expect(view).toContain('data-testid="mark-checkpoint"');
    expect(view).toContain('data-testid="checkpoints"');
    // 5 模式下拉与既有 /theatre 语义原样保留
    for (const mode of ["scene", "tavern", "adventure", "tabletop", "simulation"]) {
      expect(view).toContain(mode);
    }
  });

  it("worldState.ts 里没有任何「按 changes 折叠」的实现", () => {
    const util = readFileSync(resolve(ROOT, "src/utils/worldState.ts"), "utf-8");
    // 只允许读 `world.objects`，不得出现「遍历回合 / 遍历变更」的折叠实现
    expect(util).not.toContain("rounds");
    expect(util).not.toContain("flatMap");
    expect(util).not.toMatch(/\.reduce\(/);
    expect(util).not.toMatch(/stateItems\([^)]*changes/);
    // StateChange 只作为类型引入，不读它的字段
    expect(util).toContain("import type");
  });
});
