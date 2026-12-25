import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const STORY = readFileSync(resolve(__dirname, "../../src/views/StoryPlanView.vue"), "utf-8");
const OUTLINE = readFileSync(
  resolve(__dirname, "../../src/views/ChapterOutlineView.vue"), "utf-8");
const CLIENT = readFileSync(resolve(__dirname, "../../src/api/client.ts"), "utf-8");
const TYPES = readFileSync(resolve(__dirname, "../../src/api/storyPlan.ts"), "utf-8");

describe("C9 前端：先出提案模式", () => {
  it("模式选择器有第四项「先出提案」", () => {
    expect(STORY).toContain('data-testid="propose-mode"');
    expect(STORY).toContain("先出提案");
    expect(STORY).toContain('mode=\'propose\'');
    expect(STORY).toContain('mode=ref<"discuss"|"draft"|"propose">');
    // 说明文案（只出简介与分卷走向）
    expect(STORY).toContain("只出全书简介与分卷走向，确认后再展开细节");
  });

  it("提案分支产出提案行后刷新提案面板（复用既有的三个动作）", () => {
    expect(STORY).toContain("if(result.proposal) await loadProposals();");
    // 复用既有 /outline-proposals/{id}/accept|revise|reject
    for (const label of ["同意并深入", "快速出粗纲", "改一改", "先不要"]) {
      expect(STORY).toContain(label);
    }
  });

  it("StoryTurn 类型带可选 proposal、Mode 多了 propose", () => {
    expect(TYPES).toContain("proposal?:import(\"./types\").OutlineProposal|null;");
    expect(TYPES).toContain('"propose"');
  });
});

describe("C10-b 前端：repair 入口", () => {
  it("有「修复章纲」按钮且调 startOutlineQaRepair", () => {
    expect(OUTLINE).toContain('data-testid="qa-repair"');
    expect(OUTLINE).toContain("修复章纲");
    expect(OUTLINE).toContain("api.startOutlineQaRepair");
    expect(CLIENT).toContain("startOutlineQaRepair");
    expect(CLIENT).toContain("/outline/qa/repair");
  });

  it("Z4：kind 联合与守卫都扩到了 repair（否则点了静默无反应）", () => {
    expect(OUTLINE).toContain('qaRunning = ref<"gate" | "audit" | "dedup" | "apply" | "repair" | null>');
    expect(OUTLINE).toContain('kind: "audit" | "dedup" | "repair"');
    expect(OUTLINE).toContain('"repair"');
    expect(OUTLINE).toContain('!["audit", "dedup", "repair"].includes(kind || "")');
    // 旧的二选一守卫必须已经不在了
    expect(OUTLINE).not.toContain('(kind !== "audit" && kind !== "dedup")');
    // 运行器把 jobId 交给 watchQaJob(kind="repair")
    expect(OUTLINE).toContain('rememberQaJob(created.job_id, "repair")');
    expect(OUTLINE).toContain('await watchQaJob(created.job_id, "repair")');
    expect(OUTLINE).toContain('if (qaRunning.value === "repair") return "修复章纲";');
  });
});
