import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";

import DeslopReport from "@/components/DeslopReport.vue";
import { manuscriptReview } from "@/utils/manuscriptReview";
import type { GenerationQuality } from "@/api/types";

const apiMock = vi.hoisted(() => ({
  restoreDeslop: vi.fn(),
  deslopRerun: vi.fn(),
  deslopExemptions: vi.fn(),
  setDeslopExemptions: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock, ApiError: class ApiError extends Error {},
}));

const DESLOP: NonNullable<GenerationQuality["deslop"]> = {
  mode: "rewrite",
  hits: 2,
  score: 2,
  rules: [
    { id: "p_gaze", label: "凝视动作密集", count: 3, severity: "mid", hint: "换别的动作" },
    { id: "p_dash", label: "破折号过密", count: 2, severity: "high", hint: "少用破折号" },
  ],
  rounds: 2,
  stop_reason: "guard_rejected:字数越界",
  rounds_detail: [
    { round: 1, before_score: 5, after_score: 2, applied: true, reason: "", attempt: 1 },
    { round: 2, before_score: 2, after_score: 2, applied: false, reason: "字数越界", attempt: 2 },
  ],
  original_text: "陈默盯着屏幕。",
  restored: false,
};

function mountReport(over: Record<string, unknown> = {}) {
  return mount(DeslopReport, {
    props: {
      projectId: 7, generationId: 11, textVersion: "a".repeat(64),
      text: "陈默把手机扣在桌上。", deslop: DESLOP, implicit: null, ...over,
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.deslopExemptions.mockResolvedValue({ exemptions: [], rules: [] });
  apiMock.setDeslopExemptions.mockResolvedValue({ exemptions: ["p_gaze"] });
  apiMock.deslopRerun.mockResolvedValue({ generation_id: 11, text_version: "b".repeat(64), applied: true, summary_stale: true });
  apiMock.restoreDeslop.mockResolvedValue({ generation_id: 11, text_version: "c".repeat(64), restored: true });
});

describe("L3 文风引擎折叠节（A8）", () => {
  it("折叠节默认关闭，且不显示任何 rule_id 形态的文本", () => {
    const wrapper = mountReport();
    const details = wrapper.get('[data-testid="deslop-report"]');
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    const text = wrapper.text();
    expect(text).not.toMatch(/\b(p|t|o)_[a-z_]+/);
    // 只显示中文 label
    expect(text).toContain("凝视动作密集");
    expect(text).toContain("破折号过密");
    wrapper.unmount();
  });

  it("渲染逐轮前后分与护栏拒绝原因", () => {
    const wrapper = mountReport();
    const rows = wrapper.get('[data-testid="deslop-rounds"]').findAll("tbody tr");
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain("第 1 轮");
    expect(rows[0].text()).toContain("5");
    expect(rows[0].text()).toContain("已采纳");
    expect(rows[1].text()).toContain("未采纳");
    expect(wrapper.get('[data-testid="deslop-rejects"]').text()).toContain("字数越界");
    wrapper.unmount();
  });

  it("有原稿时渲染 diff（走 compareManuscripts）", () => {
    const wrapper = mountReport();
    expect(wrapper.find('[data-testid="deslop-diff"]').exists()).toBe(true);
    wrapper.unmount();
    const withoutOriginal = mountReport({ deslop: { ...DESLOP, original_text: "" } });
    expect(withoutOriginal.find('[data-testid="deslop-diff"]').exists()).toBe(false);
    withoutOriginal.unmount();
  });

  it("restored=true 时还原按钮禁用且文案改为已还原", () => {
    const wrapper = mountReport({ deslop: { ...DESLOP, restored: true } });
    const button = wrapper.get('[data-testid="deslop-restore"]');
    expect((button.element as HTMLButtonElement).disabled).toBe(true);
    expect(button.text()).toBe("已还原为原稿");
    wrapper.unmount();
  });

  it("textVersion 为空串时两个 CAS 按钮都禁用", () => {
    const wrapper = mountReport({ textVersion: "" });
    expect((wrapper.get('[data-testid="deslop-restore"]').element as HTMLButtonElement).disabled).toBe(true);
    expect((wrapper.get('[data-testid="deslop-rerun"]').element as HTMLButtonElement).disabled).toBe(true);
    wrapper.unmount();
  });

  it("三个按钮各自调对端点", async () => {
    const wrapper = mountReport();
    await wrapper.get('[data-testid="deslop-rerun"]').trigger("click");
    expect(apiMock.deslopRerun).toHaveBeenCalledWith(7, 11, "a".repeat(64));
    await wrapper.get('[data-testid="deslop-restore"]').trigger("click");
    expect(apiMock.restoreDeslop).toHaveBeenCalledWith(7, 11, "a".repeat(64));
    await wrapper.get('[data-testid="deslop-exempt"]').trigger("click");
    expect(apiMock.setDeslopExemptions).toHaveBeenCalledWith(7, ["p_gaze"]);
    wrapper.unmount();
  });

  it("summary_stale 时不静默：显示「摘要未同步」", () => {
    const wrapper = mountReport({ deslop: { ...DESLOP, summary_stale: true } });
    expect(wrapper.get('[data-testid="deslop-summary-stale"]').text()).toContain("摘要未同步");
    wrapper.unmount();
  });
});

describe("A10 隐性文风（只读提示，不进审阅队列）", () => {
  it("risk_level=high 也不产生 issues 条目", () => {
    const implicit = {
      risk_level: "high", overall_score: 0.41,
    } as GenerationQuality["implicit_ai_detection"];
    const wrapper = mountReport({ deslop: undefined, implicit });
    expect(wrapper.get('[data-testid="deslop-implicit"]').text()).toContain("隐性文风偏离 41%");
    expect(wrapper.get('[data-testid="deslop-implicit"]').text()).toContain("不参与重写触发");
    wrapper.unmount();

    const review = manuscriptReview(
      { id: 11, segment_no: 1, text_version: "a".repeat(64),
        quality: { implicit_ai_detection: implicit } } as never, {});
    expect(review.issues.map(item => item.label)).not.toContain("文风引擎");
  });

  it("quality.deslop 缺失但 implicit 存在时折叠节仍渲染", () => {
    const wrapper = mountReport({ deslop: undefined,
      implicit: { risk_level: "low", overall_score: 0.02 } as GenerationQuality["implicit_ai_detection"] });
    expect(wrapper.find('[data-testid="deslop-report"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="deslop-implicit"]').text()).toContain("正常");
    wrapper.unmount();
  });
});

describe("V7 常驻元素不增", () => {
  it("WritingPanel 仍然只有 1 行文字 + 1 个开关", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/components/WritingPanel.vue"), "utf-8");
    expect((source.match(/data-testid="deslop-line"/g) ?? []).length).toBe(1);
    expect((source.match(/data-testid="deslop-switch"/g) ?? []).length).toBe(1);
    // L3 折叠节不在正文卡片里
    expect(source).not.toContain("data-testid=\"deslop-report\"");
    expect(source).not.toContain("deslop-restore");
  });
});
