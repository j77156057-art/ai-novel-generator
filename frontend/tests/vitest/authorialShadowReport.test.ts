import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import AuthorialShadowReport from "@/components/AuthorialShadowReport.vue";
import type { AuthorialShadowMetric, AuthorialShadowReport as ShadowReport } from "@/api/types";

const apiMock = vi.hoisted(() => ({
  getAuthorialShadow: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
  blockedDetailText: () => "",
}));

function metric(over: Partial<AuthorialShadowMetric>): AuthorialShadowMetric {
  return {
    id: "recap_restatement",
    label: "前情重述",
    kind: "deterministic",
    mode: "shadow",
    blocking: false,
    status: "clear",
    value: 0,
    unit: "rate",
    confidence: 0.7,
    needs_human_confirmation: false,
    summary: "未发现明显信号。",
    evidence: [],
    exemptions: ["有意的回环、角色复述可能命中。"],
    suggestion: "无需处理。",
    signals: {},
    notes: "",
    ...over,
  };
}

function report(): ShadowReport {
  return {
    schema_version: 1,
    mode: "shadow",
    blocking: false,
    read_only: true,
    project_id: 7,
    generation_id: 11,
    segment_no: 2,
    chapter: 2,
    generated_at: "2026-12-27T13:00:00+00:00",
    contract_revision: 4,
    contract_used: { revision: 4, active_entries: 2, proposed_entries: 1, chapter_policy_source: "author" },
    chapter_policy: {
      chapter_role: "quiet", closure_level: "none", linger_budget: 0.2, focus_count: 1,
      chapter_policy_source: "author",
    },
    human_review_required: true,
    summary: { clear: 2, watch: 1, flagged: 1, insufficient_data: 1 },
    metrics: [
      metric({
        id: "recap_restatement", label: "前情重述", status: "flagged", value: 0.12,
        confidence: 0.86, needs_human_confirmation: true,
        summary: "发现 2 句与前情大段重合（占比 12.0%）。",
        evidence: [
          {
            id: "ev_aaaaaaaaaaaa", quote: "老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。",
            note: "与前序第 1 段有连续 18 字重叠；像在重述已写过的前情。",
            location: "第1段第1句", paragraph: 1, sentence: 1, matched_prior_segment: 1,
          },
        ],
        suggestion: "删去与前文重合的前情交代；若是有意回环请人工确认。",
      }),
      metric({
        id: "setting_label_repetition", label: "设定标签复读", status: "watch", value: 0.08,
        confidence: 0.78, needs_human_confirmation: true,
        summary: "发现 1 句用断言方式复述已知设定标签。",
        evidence: [
          {
            id: "ev_bbbbbbbbbbbb", quote: "老周是渡口末班摆渡人，这一点谁都知道。",
            note: "命中设定标签「渡口末班摆渡人」：前序第 1 段已出现该设定标签。",
            location: "第2段第1句",
          },
        ],
        suggestion: "改用具体动作或他人反应体现。",
      }),
      metric({ id: "ending_summary_uplift", label: "章末总结 / 升华", status: "clear" }),
      metric({
        id: "rhythm_uniformity", label: "段落 / 句长均匀度", kind: "semi_deterministic",
        status: "clear", value: 0.04, unit: "index", confidence: 0.65,
        summary: "句长 CV 0.73／段长 CV 0.47，未同时落入过均匀阈值。",
        signals: {
          sentences: 21, eligible_paragraphs: 7, sentence_cv: 0.7303,
          paragraph_cv: 0.4705, dialogue_ratio: 0.0343, uniformity_index: 0.03,
        },
        suggestion: "未发现需要局部处理的节奏信号。",
      }),
      metric({
        id: "pov_exposition", label: "视角越界 / 全知解释", kind: "semi_deterministic",
        status: "insufficient_data", confidence: 0, summary: "正文没有可用于检查的叙述句。",
        suggestion: "无需处理。",
      }),
    ],
    disclaimer: "影子报告只根据确定性/半确定性文本信号给出原文证据与人工确认提示；不阻断生成、不自动改写，也不把任何信号或分数当作 AI 作者身份判定。",
  };
}

async function mountReport(generationId = 11) {
  const wrapper = mount(AuthorialShadowReport, {
    props: { projectId: 7, generationId },
  });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  (apiMock as unknown as { getAuthorialShadow: ReturnType<typeof vi.fn> }).getAuthorialShadow = vi.fn();
  apiMock.getAuthorialShadow.mockResolvedValue(report());
});

describe("AuthorialShadowReport（作者性影子报告）", () => {
  it("折叠只读：五项、状态、置信度、原文证据、人工确认与局部建议均可见，且没有自动修复按钮", async () => {
    const wrapper = await mountReport();
    expect(apiMock.getAuthorialShadow).toHaveBeenCalledWith(7, 11);
    const details = wrapper.get('[data-testid="authorial-shadow"]');
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    expect(details.get("summary").text()).toContain("2 项值得人工复核");
    expect(details.get("summary").text()).toContain("只报告，不改稿");
    expect(details.get("summary").text()).toContain("含需人工确认项");
    expect(wrapper.get('[data-testid="authorial-shadow-readonly"]').text()).toContain("不阻断生成");
    expect(wrapper.get('[data-testid="authorial-shadow-readonly"]').text()).toContain("不自动改写");
    expect(wrapper.get('[data-testid="authorial-shadow-context"]').text()).toContain("安静 / 日常");
    expect(wrapper.get('[data-testid="authorial-shadow-context"]').text()).toContain("作者设置");
    expect(wrapper.get('[data-testid="authorial-shadow-context"]').text()).toContain("合约 revision 4");

    const cards = wrapper.findAll('[data-testid="authorial-shadow-metrics"] article');
    expect(cards).toHaveLength(5);
    expect(cards.map(card => card.attributes("data-status"))).toEqual([
      "flagged", "watch", "clear", "clear", "insufficient_data",
    ]);

    const recap = wrapper.get('[data-testid="authorial-shadow-metric-recap_restatement"]');
    expect(recap.text()).toContain("前情重述");
    expect(recap.text()).toContain("需人工复核");
    expect(recap.text()).toContain("占比 12%");
    expect(recap.text()).toContain("置信度 86%");
    expect(recap.text()).toContain("需人工确认");
    expect(recap.get('[data-testid="authorial-shadow-evidence"]').text())
      .toContain("老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。");
    expect(recap.text()).toContain("第1段第1句");
    expect(recap.text()).toContain("连续 18 字重叠");
    expect(recap.text()).toContain("若是有意回环请人工确认");
    expect(recap.text()).toContain("可能是有意为之");

    const setting = wrapper.get('[data-testid="authorial-shadow-metric-setting_label_repetition"]');
    expect(setting.text()).toContain("值得留意");
    expect(setting.text()).toContain("置信度 78%");

    const rhythm = wrapper.get('[data-testid="authorial-shadow-metric-rhythm_uniformity"]');
    expect(rhythm.text()).toContain("均匀度指数 0.04");
    expect(rhythm.text()).toContain("句长 CV 0.73");
    expect(rhythm.text()).toContain("段长 CV 0.47");
    expect(rhythm.text()).toContain("21 句 / 7 个合格段");

    const pov = wrapper.get('[data-testid="authorial-shadow-metric-pov_exposition"]');
    expect(pov.text()).toContain("样本不足 / 暂不判断");
    expect(pov.find('[data-testid="metric-needs-confirm"]').exists()).toBe(false);

    expect(wrapper.findAll('[data-testid="metric-needs-confirm"]')).toHaveLength(2);
    expect(wrapper.get('[data-testid="authorial-shadow-disclaimer"]').text()).toContain("不阻断生成");
    expect(wrapper.get('[data-testid="authorial-shadow-disclaimer"]').text()).toContain("不自动改写");
    // 没有任何“应用/返修/改写/确认”按钮；纯粹只读报告
    expect(wrapper.findAll("button")).toHaveLength(0);
    wrapper.unmount();
  });

  it("旧后端缺接口（404）时完全不渲染，不报错也不阻塞阅读", async () => {
    apiMock.getAuthorialShadow.mockRejectedValueOnce(Object.assign(new Error("Not Found"), { status: 404 }));
    const wrapper = await mountReport();
    expect(wrapper.find('[data-testid="authorial-shadow"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="authorial-shadow-error"]').exists()).toBe(false);
    expect(wrapper.html()).not.toContain("authorial-shadow");
    wrapper.unmount();

    // 前端客户端缺少该方法（旧前端/旧接口）也静默
    apiMock.getAuthorialShadow.mockClear();
    (apiMock as unknown as { getAuthorialShadow?: unknown }).getAuthorialShadow = undefined;
    const second = await mountReport(12);
    expect(apiMock.getAuthorialShadow).toBeUndefined();
    expect(second.find('[data-testid="authorial-shadow"]').exists()).toBe(false);
    expect(second.find('[data-testid="authorial-shadow-error"]').exists()).toBe(false);
    expect(second.html()).toBe("<!--v-if-->");
    second.unmount();
  });

  it("网络错误显示轻量重试，重试成功后恢复报告", async () => {
    apiMock.getAuthorialShadow
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(report());
    const wrapper = await mountReport();
    const alert = wrapper.get('[data-testid="authorial-shadow-error"]');
    expect(alert.text()).toContain("作者性影子报告暂不可用");
    expect(alert.text()).toContain("连不上");
    expect(wrapper.find('[data-testid="authorial-shadow"]').exists()).toBe(false);
    await alert.get("button").trigger("click");
    await flushPromises();
    expect(apiMock.getAuthorialShadow).toHaveBeenCalledTimes(2);
    expect(wrapper.find('[data-testid="authorial-shadow-error"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="authorial-shadow"]').exists()).toBe(true);
    wrapper.unmount();
  });

  it("切换正文段时重新拉取当前段的报告", async () => {
    const wrapper = await mountReport(11);
    expect(apiMock.getAuthorialShadow).toHaveBeenLastCalledWith(7, 11);
    const next = report();
    next.generation_id = 12;
    next.segment_no = 3;
    next.metrics[0].status = "clear";
    next.metrics[0].needs_human_confirmation = false;
    next.metrics[0].evidence = [];
    next.summary = { clear: 4, watch: 0, flagged: 0, insufficient_data: 1 };
    next.human_review_required = false;
    apiMock.getAuthorialShadow.mockResolvedValueOnce(next);
    await wrapper.setProps({ generationId: 12 });
    await flushPromises();
    expect(apiMock.getAuthorialShadow).toHaveBeenLastCalledWith(7, 12);
    expect(wrapper.get('[data-testid="authorial-shadow"] summary').text()).toContain("5 项未见明显信号");
    expect(wrapper.get('[data-testid="authorial-shadow"] summary').text()).not.toContain("含需人工确认项");
    wrapper.unmount();
  });
});
