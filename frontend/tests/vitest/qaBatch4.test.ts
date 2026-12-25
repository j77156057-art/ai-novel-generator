/**
 * QA 独立验证（批次 4 · 前端）：大纲提案面板（C3/C4/C8）。
 *
 * 只钉「作者能看见、能操作、不被骗」这三件事，不复用实现者的期望值。
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const ROOT = resolve(__dirname, "../..");
const READ = (rel: string) => readFileSync(resolve(ROOT, rel), "utf-8");

describe("大纲两段式提案（前端）", () => {
  it("提案面板四个动作齐全，且面板只在有提案时出现", () => {
    const view = READ("src/views/StoryPlanView.vue");
    expect(view).toContain('data-testid="outline-proposals"');
    for (const label of ["同意并深入", "快速出粗纲", "改一改", "先不要"]) {
      expect(view).toContain(label);
    }
    // 没有提案时不占位置（不污染既有总纲页）
    expect(view).toMatch(/v-if="proposals\.length"[^>]*data-testid="outline-proposals"/);
  });

  it("U3 的诚实标注与截断提示都上了 UI（不把合成内容/越界内容藏起来）", () => {
    const view = READ("src/views/StoryPlanView.vue");
    expect(view).toContain("时间线骨架由分卷走向自动生成");
    expect(view).toContain("模型越界，已截断");
    // 四种状态都有中文标签
    for (const label of ["待确认", "已确认", "先不要", "已被新版取代"]) {
      expect(view).toContain(label);
    }
  });

  it("确认前不写大纲：面板只调提案端点，不直接调任何 outline 写接口", () => {
    const view = READ("src/views/StoryPlanView.vue");
    const panel = view.slice(view.indexOf("outline-proposals"));
    for (const call of ["acceptOutlineProposal", "reviseOutlineProposal", "rejectOutlineProposal"]) {
      expect(view).toContain(call);
    }
    // 提案面板里没有「直接改 project.outline」的调用
    expect(panel).not.toContain("saveOutline");
    expect(panel).not.toContain("patchProject");
  });

  it("客户端封了 6 个提案端点，路径与后端路由一致", () => {
    const client = READ("src/api/client.ts");
    expect(client).toContain("`/projects/${pid}/outline-proposals`");
    expect(client).toContain("`/projects/${pid}/outline-proposals/${id}/accept`");
    expect(client).toContain("`/projects/${pid}/outline-proposals/${id}/revise`");
    expect(client).toContain("`/projects/${pid}/outline-proposals/${id}/reject`");
    expect(client).toContain("`/projects/${pid}/outline-proposals/${id}`, jsonInit(\"PUT\"");
    // accept 必须带 base_fingerprint（过期校验的载体）
    expect(client).toMatch(/acceptOutlineProposal[\s\S]{0,400}base_fingerprint/);
    // revise 必须带 request_id（幂等键）
    expect(client).toMatch(/reviseOutlineProposal[\s\S]{0,400}request_id/);
  });

  it("类型契约：提案只有 answer/overview/volumes + 留痕字段，没有章级细节", () => {
    const types = READ("src/api/types.ts");
    const block = types.slice(types.indexOf("export interface OutlineProposal"),
                             types.indexOf("export type DeslopMode"));
    for (const key of ["answer", "overview", "volumes", "status",
                       "synthesized_timeline", "base_fingerprint", "parent_proposal_id"]) {
      expect(block).toContain(key);
    }
    // 不得出现章级/时间线字段（`synthesized_timeline` 是布尔标注，不算字段）
    expect(block).not.toMatch(/^\s*(timeline|chapters|characters|relationships)\??:/m);
  });
});
