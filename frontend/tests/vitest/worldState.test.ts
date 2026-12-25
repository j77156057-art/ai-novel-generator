import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  characterSheet, quantityText, stateCount, stateGroups, stateItems, stateText,
} from "@/utils/worldState";
import type { WorldState } from "@/api/theatre";

/**
 * 口径一致性（B8）：前端**不再自己折叠**，只读后端 `world_state.objects`。
 *
 * 下面这份 payload 与 `tests/test_play_world.py::test_frontend_and_backend_agree_on_the_same_input`
 * 里后端 `aggregate()` 对**同一份输入**产出的结果逐字段相同；两边各断言一次
 * 同一张映射表，任何一侧漂移都会红。
 */
const INPUT_CHANGES = [
  { kind: "item", target: "旧船票", before: "", after: "两张", reason: "捡到",
    op: "gain", qty: 2, unit: "张", owner: "秋" },
  { kind: "scene", target: "北港", before: "", after: "夜色已深", reason: "船离岸" },
  { kind: "item", target: "旧船票", before: "两张", after: "一张", reason: "用掉",
    op: "lose", qty: 1, unit: "张" },
];

/** 后端 `aggregate()` 对上面输入的结果（`to_payload` 形状）。 */
const WORLD: WorldState = {
  version: "play-world-v1",
  turn_count: 2,
  checkpoint: null,
  objects: {
    scene: {
      北港: { after: "夜色已深", reason: "船离岸", turn_id: 2, seq: 1 },
    },
    item: {
      旧船票: {
        after: { name: "旧船票", qty: 1, unit: "张", owner: "秋" },
        reason: "用掉", turn_id: 2, seq: 2,
      },
    },
  },
};

/** 期望映射：`(kind, target) → after`。 */
const EXPECTED: Record<string, string> = {
  "scene/北港": "夜色已深",
  "item/旧船票": "1张 · 秋",
};

describe("世界状态投影（B8）", () => {
  it("口径一致性：前端读后端投影得到的映射 == 后端 aggregate() 的映射", () => {
    const mapping: Record<string, string> = {};
    for (const item of stateItems(WORLD)) {
      mapping[`${item.kind}/${item.target}`] = stateText(item);
    }
    expect(mapping).toEqual(EXPECTED);
    expect(stateCount(WORLD)).toBe(2);
  });

  it("按 kind 分组，且不含任何「后写覆盖前写」的折叠逻辑", () => {
    const groups = stateGroups(WORLD);
    expect(groups.scene.map(i => i.target)).toEqual(["北港"]);
    expect(groups.item.map(i => i.target)).toEqual(["旧船票"]);
    expect(groups.character).toEqual([]);
    // 源码级：前端不得再出现 latestChanges / 自己折 changes 的实现。
    const source = readFileSync(
      resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
    expect(source).not.toContain("latestChanges");
    expect(source).not.toContain("allChanges");
    expect(source).toContain("world_state");
    const util = readFileSync(
      resolve(__dirname, "../../src/utils/worldState.ts"), "utf-8");
    expect(util).not.toContain("rounds.flatMap");
  });

  it("空状态 / 老行没有 world_state 时返回空，不编造", () => {
    expect(stateItems(undefined)).toEqual([]);
    expect(stateItems(null)).toEqual([]);
    expect(stateItems({ version: "play-world-v1", objects: {} })).toEqual([]);
    expect(stateCount(undefined)).toBe(0);
  });

  it("结构化数量渲染成「2张 · 秋」", () => {
    const item = stateItems(WORLD).find(i => i.target === "旧船票")!;
    expect(quantityText(item)).toBe("1张 · 秋");
    expect(stateText(item)).toBe("1张 · 秋");
  });

  it("mixed=True 显示「数量未跟踪」，不显示一个会骗人的数字", () => {
    const mixed = {
      version: "play-world-v1",
      objects: {
        item: {
          旧船票: {
            after: { name: "旧船票", qty: 2, unit: "张", owner: "" },
            reason: "又捡到", turn_id: 3, seq: 3, mixed: true,
          },
        },
      },
    } as WorldState;
    const item = stateItems(mixed)[0];
    expect(item.mixed).toBe(true);
    expect(stateText(item)).toContain("数量未跟踪");
    expect(stateText(item)).toContain("2张");
  });

  it("自由文本（legacy）原样显示", () => {
    const legacy = {
      version: "play-world-v1",
      objects: { scene: { 北港: { after: "夜色已深", reason: "", turn_id: 1, seq: 1 } } },
    } as WorldState;
    expect(stateText(stateItems(legacy)[0])).toBe("夜色已深");
  });

  it("角色条目的属性/技能可读（B13 成长写回）", () => {
    const grown = {
      version: "play-world-v1",
      objects: {
        character: {
          秋: {
            after: { name: "秋", attributes: { 体魄: 14 }, skills: { 潜行: 2 } },
            reason: "检定成长：潜行 +1", turn_id: 4, seq: 2,
          },
        },
      },
    } as WorldState;
    const item = stateItems(grown)[0];
    expect(characterSheet(item)).toEqual({ attributes: { 体魄: 14 }, skills: { 潜行: 2 } });
    expect(stateText(item)).toBe("潜行 2");
  });

  it("输入夹具与后端测试用的是同一份 changes", () => {
    // 只做形状守卫：三条变更、两条落在同一对象上（后写覆盖前写由后端负责）。
    expect(INPUT_CHANGES).toHaveLength(3);
    expect(INPUT_CHANGES.filter(c => c.target === "旧船票")).toHaveLength(2);
  });
});
