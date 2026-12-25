/**
 * QA 独立验证（upgrade2 · 前端）：U-A 事件折叠 / U-B 确定性 SVG 与动效 token /
 * U-C 面板 / U-D 展示口径。
 *
 * 不复用实现者的期望值；关键点是「确定性」「去重排序」「静态占位真删」「数据都来自后端」。
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  applyExecEvent, applyExecEvents, emptyExecState,
} from "@/utils/execEvents";
import {
  characterSeal, collectibleCard, hash32, itemGlyph, sceneBackdrop,
  SCENE_BACKDROP_MAP,
} from "@/utils/proceduralArt";
import type { ExecEvent } from "@/api/types";

const ROOT = resolve(__dirname, "../..");
const READ = (rel: string) => readFileSync(resolve(ROOT, rel), "utf-8");

function ev(seq: number, phase: ExecEvent["phase"], extra: Partial<ExecEvent> = {}): ExecEvent {
  return { seq, phase, status: "ok", at_ms: seq * 10, ...extra };
}

describe("U-A：exec_event 的前端折叠", () => {
  it("同一 seq 重复到达丢弃（幂等），phase 跟随最后一条有效事件", () => {
    const first = applyExecEvent(emptyExecState(), ev(1, "retrieving"));
    const dup = applyExecEvent(first, ev(1, "writing"));      // 同 seq，不同 phase
    expect(dup).toBe(first);                                  // 直接返回原对象
    expect(dup.phase).toBe("retrieving");
    const next = applyExecEvent(first, ev(2, "writing"));
    expect(next.phase).toBe("writing");
    expect(next.durationMs).toBe(20);
  });

  it("steps 按 tool.seq 排序，乱序 + 重复到达结果一致", () => {
    const events: ExecEvent[] = [
      ev(1, "tool", { tool: { step: 2, seq: 2, name: "b", status: "ok",
                              latency_ms: 5, cached: false, args_preview: "" } }),
      ev(2, "tool", { tool: { step: 1, seq: 1, name: "a", status: "ok",
                              latency_ms: 3, cached: true, args_preview: "" } }),
      ev(2, "tool", { tool: { step: 1, seq: 1, name: "dup", status: "ok",
                              latency_ms: 3, cached: true, args_preview: "" } }),
      ev(3, "tool", { tool: { step: 3, seq: 3, name: "c", status: "error",
                              latency_ms: 9, cached: false, args_preview: "" } }),
    ];
    const ordered = applyExecEvents(emptyExecState(), events);
    const shuffled = applyExecEvents(emptyExecState(),
      [events[3], events[1], events[0], events[2]]);
    expect(ordered.steps.map(s => s.seq)).toEqual([1, 2, 3]);
    expect(shuffled.steps.map(s => s.seq)).toEqual([1, 2, 3]);
    expect(ordered.steps[0].name).toBe("a");                 // 重复 seq 被替换而非追加
    expect(ordered.steps).toHaveLength(3);
  });

  it("thinking 心跳被记录，且不污染 steps", () => {
    const state = applyExecEvents(emptyExecState(), [
      ev(1, "thinking", { thinking: { chars: 120, elapsed_ms: 800 } }),
    ]);
    expect(state.thinking).toEqual({ chars: 120, elapsed_ms: 800 });
    expect(state.steps).toEqual([]);
  });

  it("服务端与前端都不再有「进行中」静态占位", () => {
    const view = READ("src/views/AssistantWorkspace.vue");
    expect(view).not.toContain('=== "进行中"');
    expect(view).toContain("ExecActivity");
    const activity = READ("src/components/ExecActivity.vue");
    expect(activity).toContain("data-testid");
  });
});

describe("U-B：确定性 SVG 与动效 token", () => {
  it("同 seed 同图、不同 seed 不同图（纯函数，无随机源）", () => {
    for (const build of [
      (s: string) => characterSeal(s),
      (s: string) => itemGlyph("item", s),
      (s: string) => collectibleCard(s, "旧船票"),
      (s: string) => sceneBackdrop(s, "雨夜"),
    ]) {
      const a = build("阿澄");
      expect(build("阿澄")).toBe(a);
      expect(build("阿澄2")).not.toBe(a);
      expect(a).toContain("<svg");
    }
    expect(hash32("阿澄")).toBe(hash32("阿澄"));
    expect(hash32("阿澄")).not.toBe(hash32("宋"));
    expect(hash32("")).toBeGreaterThanOrEqual(0);
  });

  it("SVG 都带 role=img 与 aria-label（可读，不是装饰噪点）", () => {
    for (const svg of [characterSeal("阿澄"), itemGlyph("item", "旧船票"),
                       collectibleCard("旧船票", "旧船票"),
                       sceneBackdrop("阿澄", "雨夜")]) {
      expect(svg).toContain('role="img"');
      expect(svg).toMatch(/aria-label="[^"]+"/);
    }
  });

  it("sceneBackdrop 命中既有 13 张 webp 映射时用图、未命中才内联 SVG", () => {
    const keys = Object.keys(SCENE_BACKDROP_MAP);
    expect(keys.length).toBeGreaterThan(0);
    for (const value of Object.values(SCENE_BACKDROP_MAP)) {
      expect(value).toMatch(/^[a-z]+$/);               // 映射值是素材基名
    }
    const hit = sceneBackdrop("任意 seed", "adventure");
    expect(hit).toBe(`url(/bindings/${SCENE_BACKDROP_MAP.adventure}.webp)`);
    const miss = sceneBackdrop("一个不在映射里的场景", "雨夜");
    expect(miss).toContain("<svg");
  });

  it("tokens.css 有 4 档时长 + 3 条缓动；reduced-motion 兜底保留", () => {
    const tokens = READ("src/style/tokens.css");
    for (const name of ["--dur-1", "--dur-2", "--dur-3", "--dur-4",
                        "--ease-standard", "--ease-out", "--ease-in"]) {
      expect(tokens).toContain(name);
    }
    const base = READ("src/style/base.css");
    expect(base).toContain("prefers-reduced-motion");
    expect(base).toContain("animation-duration: .01ms");
  });
});

describe("U-C / U-D：数据都来自后端，前端不编造", () => {
  it("StatPanel / ItemGrid / PlaceMap 不自己算数值（只读 world_state / characterSheet）", () => {
    const stat = READ("src/components/play/StatPanel.vue");
    // 组件只吃 props（attributes/skills），值由调用方从 characterSheet 取
    expect(stat).toContain("props.attributes");
    expect(stat).toContain("props.skills");
    expect(stat).not.toMatch(/Math\.random/);
    const view = READ("src/views/TheatreView.vue");
    expect(view).toContain("characterSheet");
    // 三张面板的数据源都在 TheatreView 里从 world_state / props 传下去
    expect(view).toMatch(/:items=|items=/);
    const grid = READ("src/components/play/ItemGrid.vue");
    expect(grid).toContain("props.items");            // 只吃 props.items（由 world_state 投影）
    expect(grid).not.toMatch(/Math\.random/);
    const map = READ("src/components/play/PlaceMap.vue");
    expect(map).toContain("neighbors");
    expect(map).not.toMatch(/Math\.random/);
  });

  it("TheatreView 静态流程条已删，改读 round.progress / 不再硬编码四段字面量", () => {
    const view = READ("src/views/TheatreView.vue");
    expect(view).toContain("progress");
    expect(view).toContain("StatPanel");
    expect(view).toContain("ItemGrid");
    expect(view).toContain("PlaceMap");
    expect(view).not.toContain("读取卡片");
    expect(view).not.toContain("裁决后果");
  });

  it("UN-C：检定结算数字始终在 DOM 里（动效只是 reveal）", () => {
    const view = READ("src/views/TheatreView.vue");
    expect(view).toContain("last.check.roll");
    expect(view).toContain("last.check.difficulty");
  });
});
