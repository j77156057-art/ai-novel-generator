import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import ProjectWorkspace from "@/views/ProjectWorkspace.vue";
// ApiError 取自被 vi.mock 替换后的模块（工厂里返回的那个类），用来构造 409 拒绝。
import { ApiError } from "@/api/client";

/**
 * 阶段 D · 导出成品面板组件测试（自建 api mock，不改 projectWorkspace.test.ts）。
 *
 * 覆盖：旧「导出 txt」入口保留、面板打开才调 preflight、block/warn 的按钮与提示、
 * 三种格式导出成功的 actionNotice 文案、409 中文 detail 透出。
 */

const apiMock = vi.hoisted(() => ({
  getProject: vi.fn(),
  listNovels: vi.fn(),
  listGenerations: vi.fn(),
  listSnapshots: vi.fn(),
  listSnapshotGroups: vi.fn(),
  listProposals: vi.fn(),
  listStoryCards: vi.fn(),
  getBackground: vi.fn(),
  listForeshadows: vi.fn(),
  listAlerts: vi.fn(),
  listNarrativeTiers: vi.fn(),
  listDistillJobs: vi.fn(),
  listStyleDistills: vi.fn(),
  getLlmConfig: vi.fn(),
  preflight: vi.fn(),
  exportBook: vi.fn(),
  exportTxt: vi.fn(),
}));

vi.mock("@/api/client", () => {
  class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(status: number, message: string, detail?: unknown) {
      super(message);
      this.status = status;
      this.detail = detail === undefined ? message : detail;
    }
  }
  class WritingCancelled extends Error {}
  return {
    api: apiMock,
    ApiError,
    WritingCancelled,
    planGateStatus: () => null,
  };
});

vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "8" }, query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

function projectFixture(overrides: Record<string, unknown> = {}) {
  return {
    id: 8,
    title: "测试项目",
    target_length: 5000,
    mode: "quick",
    status: "created",
    style_dims: null,
    outline: null,
    created_at: null,
    genre: "悬疑",
    style: "知乎盐选",
    premise: "测试前提",
    reference_novel_ids: [],
    plot_bible: null,
    generation_length: 3000,
    segment_count: 0,
    narrative_tier: null,
    style_narrative: null,
    active_novel_id: null,
    continuation_novel_id: null,
    ...overrides,
  };
}

function generationsFixture() {
  return [
    { id: 1, project_id: 8, segment_no: 1, text: "第一段正文。", chars: 6, materials: [] },
    { id: 2, project_id: 8, segment_no: 2, text: "第二段正文。", chars: 6, materials: [] },
  ];
}


function checkFixture(
  id: string,
  label: string,
  status: string,
  message: string,
  count = 0,
  items: Record<string, unknown>[] = [],
) {
  return { id, label, status, message, count, items };
}

function reportFixture(status: "ok" | "warn" | "block" = "ok") {
  const checks = [
    checkFixture("body", "正文完整性", "ok", "共 2 段、合计 12 字"),
    status === "warn"
      ? checkFixture(
          "word_count",
          "字数",
          "warn",
          "2 段字数偏离目标（目标 3000 字/段）",
          2,
          [
            { segment_no: 1, chars: 1200, threshold: 1500 },
            { segment_no: 2, chars: 1200, threshold: 1500 },
          ],
        )
      : checkFixture("word_count", "字数", "ok", "各段字数都在目标区间内（目标 3000 字/段）"),
    status === "block"
      ? checkFixture(
          "coherence",
          "一致性",
          "block",
          "有 1 条必须处理的一致性问题（未确认）",
          7,
          [
            {
              generation_id: 1,
              segment_no: 1,
              key: "chapter_prohibition@1",
              check: "chapter_prohibition",
              severity: "blocking",
              message: "必须处理的问题",
            },
            {
              generation_id: 2,
              segment_no: 2,
              key: "no_antecedent@1",
              check: "no_antecedent",
              severity: "review_required",
              message: "需复核的问题",
            },
          ],
        )
      : checkFixture("coherence", "一致性", "info", "尚未生成一致性检测结果（本检查不补跑）"),
    checkFixture("continuity", "跨章连续性", "info", "尚无有效的跨章连续性报告"),
    checkFixture("eval_regression", "评测回归", "info", "尚未做过评测，可在评测看板运行一次"),
  ];
  const counts = { block: 0, warn: 0, info: 0 };
  for (const check of checks) {
    if (check.status === "block") counts.block += 1;
    else if (check.status === "warn") counts.warn += 1;
    else if (check.status === "info") counts.info += 1;
  }
  return {
    project_id: 8,
    status,
    counts,
    checks,
    checked_at: "2026-10-01T08:00:00Z",
  };
}

function applyDefaults() {
  apiMock.getProject.mockResolvedValue(projectFixture());
  apiMock.listNovels.mockResolvedValue([]);
  apiMock.getLlmConfig.mockResolvedValue({
    provider: "test",
    model: "test-model",
    keys: {},
    providers: {},
    effective: {
      provider: "test",
      model: "test-model",
      label: "测试模型",
      is_fallback: false,
    },
    writer: null,
    assistant: null,
    distiller: null,
    kg_extract: null,
  });
  apiMock.listGenerations.mockResolvedValue(generationsFixture());
  apiMock.listSnapshots.mockResolvedValue({ items: [] });
  apiMock.listSnapshotGroups.mockResolvedValue({ items: [] });
  apiMock.listProposals.mockResolvedValue({ proposals: [] });
  apiMock.listStoryCards.mockResolvedValue({ kinds: [], seeded: true, cards: [] });
  apiMock.getBackground.mockResolvedValue({ background: {} });
  apiMock.listForeshadows.mockResolvedValue({
    project_id: 8,
    entries: [],
    summary: { open: 0, resolved: 0, dropped: 0 },
    legacy: [],
    kg: { importable: [], resolvable: [] },
  });
  apiMock.listAlerts.mockResolvedValue({
    items: [],
    by_severity: { err: 0, warn: 0 },
    rules: {},
  });
  apiMock.listNarrativeTiers.mockResolvedValue({ tiers: [], default: "full" });
  apiMock.listDistillJobs.mockResolvedValue({ items: [] });
  apiMock.listStyleDistills.mockResolvedValue({ items: [] });
  apiMock.preflight.mockResolvedValue(reportFixture("ok"));
  apiMock.exportBook.mockResolvedValue(undefined);
  apiMock.exportTxt.mockResolvedValue(undefined);
}

async function mountWorkspace() {
  const wrapper = mount(ProjectWorkspace, {
    shallow: true,
    global: { stubs: { RouterLink: true } },
  });
  await flushPromises();
  await flushPromises();
  return wrapper;
}

/** 导出按钮在「项目设置 → 生成控制台」（step 6）里，默认写作台首屏看不到。 */
async function openGenerationConsole(wrapper: Awaited<ReturnType<typeof mountWorkspace>>) {
  const settingsEntry = wrapper
    .findAll("button")
    .find((item) => item.text().includes("项目设置"));
  expect(settingsEntry, "写作台应有「项目设置」入口").toBeTruthy();
  await settingsEntry!.trigger("click");
  await flushPromises();
  const nav = wrapper
    .findAll("button")
    .find((item) => item.text().includes("生成控制台"));
  expect(nav, "项目设置导航应有「生成控制台」").toBeTruthy();
  await nav!.trigger("click");
  await flushPromises();
}

async function openExportPanel(wrapper: Awaited<ReturnType<typeof mountWorkspace>>) {
  await openGenerationConsole(wrapper);
  const trigger = wrapper
    .findAll("button")
    .find((item) => item.text().includes("导出成品…"));
  expect(trigger, "应有「导出成品…」按钮").toBeTruthy();
  await trigger!.trigger("click");
  await flushPromises();
  await flushPromises();
}

function panelButton(
  wrapper: Awaited<ReturnType<typeof mountWorkspace>>,
  label: string,
) {
  return wrapper
    .findAll(".export-panel button")
    .find((item) => item.text().trim() === label);
}

describe("ProjectWorkspace 导出成品面板", () => {
  beforeEach(() => {
    applyDefaults();
  });

  it("保留原「导出 txt」按钮与行为，且 onMounted 不调 preflight", async () => {
    const wrapper = await mountWorkspace();
    expect(apiMock.preflight).not.toHaveBeenCalled();
    await openGenerationConsole(wrapper);
    const legacy = wrapper
      .findAll("button")
      .find((item) => item.text().trim() === "导出 txt");
    expect(legacy).toBeTruthy();
    expect(apiMock.preflight).not.toHaveBeenCalled();
    await legacy!.trigger("click");
    await flushPromises();
    expect(apiMock.exportTxt).toHaveBeenCalledWith(8, "测试项目");
    expect(wrapper.find(".action-notice").text()).toContain(
      "正文导出已开始，请在浏览器下载记录中查看。",
    );
    wrapper.unmount();
  });

  it("空项目时两个导出按钮都禁用", async () => {
    apiMock.listGenerations.mockResolvedValue([]);
    const wrapper = await mountWorkspace();
    await openGenerationConsole(wrapper);
    const legacy = wrapper
      .findAll("button")
      .find((item) => item.text().trim() === "导出 txt");
    const panelBtn = wrapper
      .findAll("button")
      .find((item) => item.text().includes("导出成品…"));
    expect(legacy!.attributes("disabled")).toBeDefined();
    expect(panelBtn!.attributes("disabled")).toBeDefined();
    wrapper.unmount();
  });

  it("打开面板调用 preflight；block 时禁用导出并提供「仍要导出」", async () => {
    apiMock.preflight.mockResolvedValue(reportFixture("block"));
    const wrapper = await mountWorkspace();
    await openExportPanel(wrapper);
    expect(apiMock.preflight).toHaveBeenCalledWith(8);
    const panel = wrapper.find(".export-panel");
    expect(panel.exists()).toBe(true);
    const text = panel.text();
    expect(text).toContain("阻断");
    expect(text).toContain("发布前检查有阻断项，请先处理或选择「仍要导出」。");
    expect(text).toContain("第 1 段 · chapter_prohibition · 必须处理的问题");
    expect(text).toContain("第 2 段 · no_antecedent · 需复核的问题");
    expect(text).toContain("另有 5 条");
    const exportBtn = panelButton(wrapper, "导出");
    expect(exportBtn).toBeTruthy();
    expect(exportBtn!.attributes("disabled")).toBeDefined();
    const forceBtn = panelButton(wrapper, "仍要导出");
    expect(forceBtn).toBeTruthy();
    await forceBtn!.trigger("click");
    await flushPromises();
    expect(apiMock.exportBook).toHaveBeenCalledWith(8, {
      format: "txt",
      aiLabel: true,
      force: true,
      fallbackName: "测试项目",
    });
    wrapper.unmount();
  });

  it("warn 时顶部提示建议先确认且导出可用", async () => {
    apiMock.preflight.mockResolvedValue(reportFixture("warn"));
    const wrapper = await mountWorkspace();
    await openExportPanel(wrapper);
    const text = wrapper.find(".export-panel").text();
    expect(text).toContain("需确认");
    expect(text).toContain("有 1 项建议先确认");
    expect(text).toContain("2 段字数偏离目标（目标 3000 字/段）");
    const exportBtn = panelButton(wrapper, "导出");
    expect(exportBtn!.attributes("disabled")).toBeUndefined();
    await exportBtn!.trigger("click");
    await flushPromises();
    expect(apiMock.exportBook).toHaveBeenCalledWith(8, {
      format: "txt",
      aiLabel: true,
      force: false,
      fallbackName: "测试项目",
    });
    wrapper.unmount();
  });

  const formatCases = [
    { format: "txt", label: "TXT" },
    { format: "md", label: "Markdown" },
    { format: "epub", label: "EPUB" },
  ] as const;

  for (const item of formatCases) {
    it(`导出成功（${item.label}）：actionNotice 文案精确且面板关闭`, async () => {
      const wrapper = await mountWorkspace();
      await openExportPanel(wrapper);
      const radio = wrapper.find(
        `.export-panel input[type="radio"][value="${item.format}"]`,
      );
      await radio.setValue(true);
      await panelButton(wrapper, "导出")!.trigger("click");
      await flushPromises();
      expect(apiMock.exportBook).toHaveBeenCalledWith(8, {
        format: item.format,
        aiLabel: true,
        force: false,
        fallbackName: "测试项目",
      });
      expect(wrapper.find(".action-notice").text()).toContain(
        `成品导出已开始（${item.label}），请在浏览器下载记录中查看。`,
      );
      expect(wrapper.find(".export-panel").exists()).toBe(false);
      wrapper.unmount();
    });
  }

  it("关闭 AI 标识后导出携带 aiLabel=false", async () => {
    const wrapper = await mountWorkspace();
    await openExportPanel(wrapper);
    const checkbox = wrapper.find('.export-panel input[type="checkbox"]');
    expect(checkbox.exists()).toBe(true);
    await checkbox.setValue(false);
    await panelButton(wrapper, "导出")!.trigger("click");
    await flushPromises();
    expect(apiMock.exportBook).toHaveBeenCalledWith(8, {
      format: "txt",
      aiLabel: false,
      force: false,
      fallbackName: "测试项目",
    });
    wrapper.unmount();
  });

  it("导出失败（409）：透出服务端中文 detail，面板保持打开", async () => {
    const detail = "发布前检查有阻断项，无法导出：必须处理的问题";
    apiMock.exportBook.mockRejectedValue(new ApiError(409, detail, detail));
    const wrapper = await mountWorkspace();
    await openExportPanel(wrapper);
    await panelButton(wrapper, "导出")!.trigger("click");
    await flushPromises();
    const notice = wrapper.find(".action-notice");
    expect(notice.text()).toContain("成品导出失败");
    expect(notice.text()).toContain(detail);
    expect(notice.classes()).toContain("err");
    expect(wrapper.find(".export-panel").exists()).toBe(true);
    wrapper.unmount();
  });
});
