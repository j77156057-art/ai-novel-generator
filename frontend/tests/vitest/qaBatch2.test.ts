/**
 * QA 独立验证（批次 2 · 前端）。
 *
 * 只断言两件事，且**不复用**实现者 `manuscriptReview.test.ts` 的期望值：
 * 1. QA-F2 / N2 的修复在「部分采纳」与「一轮未采纳」两种输入上都给出正确状态行；
 * 2. 分区路由与顶部导航高亮（`/play` / `/play/:sid` / `/theatre`）都认。
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { GenerationQuality } from "@/api/types";
import { manuscriptReview, deslopLine } from "@/utils/manuscriptReview";

const segment = { id: 10, segment_no: 2, text_version: "b".repeat(64) };
const review = (quality: GenerationQuality) => manuscriptReview({ ...segment, quality }, {});
const ROOT = resolve(__dirname, "../..");

describe("QA-F2：deslopLine 不再用 rewrite.applied 判断「正文有没有被改过」", () => {
  it("部分采纳（前 2 轮成功 + 第 3 轮被护栏拒）必须说「改写 2 轮」而不是「已保留原稿」", () => {
    const line = deslopLine({ deslop: {
      mode: "rewrite", rounds: 2, before_score: 7, after_score: 3,
      rewrite: { applied: false, reason: "AI 味未下降" },
      rounds_detail: [
        { round: 1, before_score: 7, after_score: 5, applied: true },
        { round: 2, before_score: 5, after_score: 3, applied: true },
        { round: 3, before_score: 3, after_score: 3, applied: false },
      ],
      stop_reason: "guard_rejected:AI 味未下降",
    } });
    expect(line).not.toContain("已保留原稿");
    expect(line).toContain("改写 2 轮");
    expect(line).toContain("7 → 3");
  });

  it("部分采纳时质量报告判 ok（正文确实改过），detail 里仍能看到末轮被拒", () => {
    const check = review({ deslop: {
      mode: "rewrite", rounds: 1, rewrite: { applied: false, reason: "字数越界" },
      rounds_detail: [
        { round: 1, before_score: 7, after_score: 5, applied: true },
        { round: 2, before_score: 5, after_score: 5, applied: false, reason: "字数越界" },
      ],
      stop_reason: "guard_rejected:字数越界",
    } }).results.find(item => item.label === "文风引擎");
    expect(check?.state).toBe("ok");
    expect(check?.detail).toContain("第 2 轮字数越界");
  });

  it("N2：一轮都没采纳但确实跑过 → 「未改写，已保留原稿」，不是「未触发」", () => {
    const line = deslopLine({ deslop: {
      mode: "rewrite", rounds: 0, rewrite: { applied: false, reason: "字数越界" },
      rounds_detail: [{ round: 1, applied: false, reason: "字数越界" }],
      stop_reason: "guard_rejected:字数越界",
    } });
    expect(line).toBe("文风引擎：未改写，已保留原稿");
    expect(line).not.toContain("未触发");
  });

  it("全绿时行为不变：真改过就说改写 N 轮", () => {
    expect(deslopLine({ deslop: {
      rounds: 3, rewrite: { applied: true }, before_score: 9, after_score: 2,
    } })).toBe("文风引擎：改写 3 轮，AI 味 9 → 2");
    expect(deslopLine({ deslop: { rounds: 0, mode: "report" } }))
      .toBe("文风引擎：只报告，未改写");
    expect(deslopLine(undefined)).toBe("文风引擎：未触发");
    expect(deslopLine({ deslop: { rounds: 2, restored: true } }))
      .toBe("文风引擎：已还原为原稿");
  });

  it("源码级：判据里不再出现 rewrite?.applied === true", () => {
    const source = readFileSync(resolve(ROOT, "src/utils/manuscriptReview.ts"), "utf-8");
    expect(source).not.toContain("d.rewrite?.applied === true");
    expect(source).not.toContain("d.rewrite?.applied !== true");
  });
});

describe("B6 分区路由与导航高亮", () => {
  it("/play 是分区首页，/play/:sid 是既有 TheatreView，/theatre 重定向仍在", () => {
    const routes = readFileSync(resolve(ROOT, "src/router/index.ts"), "utf-8");
    const play = routes.match(/path: "\/projects\/:id\/play"[\s\S]{0,160}?\},/);
    expect(play?.[0]).toContain("PlayHub.vue");
    const session = routes.match(/path: "\/projects\/:id\/play\/:sid"[\s\S]{0,200}?\},/);
    expect(session?.[0]).toContain("TheatreView.vue");
    // 既有 /theatre 重定向一行未改（仍指向 play）
    expect(routes).toMatch(/path: "\/projects\/:id\/theatre"[\s\S]{0,160}redirect:[\s\S]{0,120}name: "play"/);
  });

  it("顶部导航把 /play/:sid 也算成「文游」，否则进了一局后导航不再高亮", () => {
    const app = readFileSync(resolve(ROOT, "src/App.vue"), "utf-8");
    const line = app.split("\n").find(row => row.includes("const active = computed")) ?? "";
    expect(line).toContain("/play");
    expect(line).toMatch(/\/play\//);
    expect(line).toContain("/theatre");
  });

  it("TheatreView 只多了一个 bind 钩子：5 个 mode 与旧直链行为保留", () => {
    const view = readFileSync(resolve(ROOT, "src/views/TheatreView.vue"), "utf-8");
    for (const mode of ["scene", "tavern", "adventure", "tabletop", "simulation"]) {
      expect(view).toContain(mode);
    }
    expect(view).toContain("route.params.sid");
    expect(view).toContain("bindPlaySession");
    // 没有 sid 时不发 bind 请求：`if (hasSession)` 守着
    expect(view).toMatch(/if\s*\(hasSession\)/);
  });
});
