/**
 * QA 独立验证（core3 P1/P2 收尾 · 前端 T5.6–T5.8）。
 *
 * 只钉「作者能看到、能操作、不被骗」三件事，不复用实现者的期望值。
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const ROOT = resolve(__dirname, "../..");
const READ = (rel: string) => readFileSync(resolve(ROOT, rel), "utf-8");

describe("L3 文风引擎折叠节（T5.6）", () => {
  it("整块在默认关闭的 <details> 里，且五类信息 + 三个按钮都在", () => {
    const src = READ("src/components/DeslopReport.vue");
    expect(src).toMatch(/<details[^>]*data-testid="deslop-report"/);
    expect(src).not.toMatch(/<details[^>]*\bopen\b/);        // 默认关闭
    for (const id of ["deslop-rules", "deslop-rounds", "deslop-rejects",
                      "deslop-diff", "deslop-implicit", "deslop-restore",
                      "deslop-rerun", "deslop-exempt"]) {
      expect(src).toContain(`data-testid="${id}"`);
    }
  });

  it("diff 复用既有 compareManuscripts，不新写算法；摘要未同步有明确提示", () => {
    const src = READ("src/components/DeslopReport.vue");
    expect(src).toContain('from "@/utils/revisionDiff"');
    expect(src).toContain("compareManuscripts(");
    expect(src).toContain("deslop-summary-stale");
  });

  it("V7：正文卡片常驻元素仍是 1 行文字 + 1 个开关（折叠节不常驻）", () => {
    const panel = READ("src/components/WritingPanel.vue");
    expect((panel.match(/data-testid="deslop-line"/g) ?? []).length).toBe(1);
    expect((panel.match(/data-testid="deslop-switch"/g) ?? []).length).toBe(1);
    // 折叠节挂在总纲/工作台里，不是写作面板的常驻头
    expect(READ("src/views/ProjectWorkspace.vue")).toContain("DeslopReport");
  });
});

describe("文游地图与送入正文（T5.7）", () => {
  it("没有 places 时整段不渲染；有 place 才出地点面板与移动留痕", () => {
    const view = READ("src/views/TheatreView.vue");
    expect(view).toMatch(/<section v-if="places"[^>]*data-testid="places-panel"/);
    expect(view).toContain("adjacency === 'fallback_fully_connected'");
    expect(view).toContain("recentMoves");
    expect(view).toContain("places.current");
  });

  it("chip 只预填、按钮跳到写作台并带 theatre_round（写入面板按 query 预填）", () => {
    const view = READ("src/views/TheatreView.vue");
    expect(view).toContain("theatre-to-writing");
    expect(view).toMatch(/query\s*:\s*\{[^}]*theatre_round/);
    const workspace = READ("src/views/ProjectWorkspace.vue");
    expect(workspace).toContain("theatre_round");
    const panel = READ("src/components/WritingPanel.vue");
    expect(panel).toContain("initialTheatreRound");
    expect(panel).toContain("loadTheatreOnce");
  });
});

describe("提案入口与修复章纲（T5.8）", () => {
  it("总纲页第 4 个模式「先出提案」，客户端封了 outline-qa repair", () => {
    const view = READ("src/views/StoryPlanView.vue");
    expect(view).toContain("propose");
    expect(view).toContain("先出提案");
    expect(READ("src/api/client.ts")).toContain("startOutlineQaRepair");
  });

  it("Z4：watchQaJob / qaRunning 的 kind 联合与守卫都扩到 repair", () => {
    const view = READ("src/views/ChapterOutlineView.vue");
    expect(view).toContain('data-testid="qa-repair"');
    for (const fn of ["qaRunning", "rememberQaJob", "watchQaJob"]) {
      expect(view).toContain(fn);
    }
    // 联合类型里有 repair（否则点了没反应）
    expect(view).toMatch(/qaRunning\s*=\s*ref<[^>]*"repair"/);
    expect(view).toMatch(/watchQaJob\(jobId:\s*number,\s*kind:\s*[^)]*"repair"/);
    expect(view).toMatch(/rememberQaJob\(jobId:\s*number \| null,\s*kind:\s*[^)]*"repair"/);
    // 恢复已存 job 的守卫也要认 repair
    expect(view).toMatch(/\["audit",\s*"dedup",\s*"repair"\]/);
  });
});
