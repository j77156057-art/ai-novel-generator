import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import ProjectWorkspace from "@/views/ProjectWorkspace.vue";
import ContractAcceptanceReport from "@/components/ContractAcceptanceReport.vue";

/**
 * 工作台关键交互的组件级测试（mock 掉 API 与路由，不连后端）。
 *
 * 覆盖两块最容易被后续改动碰坏的接线：
 * 1. 步骤 6 的「写作执行看板」指标与风险清单；
 * 2. 步骤 5 伏笔台账的「从 KG 登记未填坑」按钮与点击后的回执。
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
  importForeshadowsFromKg: vi.fn(),
}));

vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));

vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "8" }, query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

const FORESHADOW_PAYLOAD = {
  project_id: 8,
  entries: [],
  summary: { open: 0, resolved: 0, dropped: 0 },
  legacy: [],
  kg: {
    importable: [
      { question: "铜镜为什么裂了？", status: "open", first_chapter: 3 },
      { question: "师父去了哪？", status: "open", first_chapter: 4 },
    ],
    resolvable: [],
  },
};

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

function storyCardFixture(index: number) {
  return {
    id: index + 1,
    project_id: 8,
    kind: "character",
    title: `角色 ${index + 1}`,
    fields: {},
    enabled: true,
    sort_order: index,
    created_at: null,
    updated_at: null,
  };
}

function applyDefaults() {
  apiMock.getProject.mockResolvedValue(projectFixture());
  apiMock.listNovels.mockResolvedValue([]);
  apiMock.listGenerations.mockResolvedValue([]);
  apiMock.listSnapshots.mockResolvedValue({ items: [] });
  apiMock.listSnapshotGroups.mockResolvedValue({ items: [] });
  apiMock.listProposals.mockResolvedValue({ proposals: [] });
  apiMock.listStoryCards.mockResolvedValue({
    kinds: [],
    seeded: true,
    cards: Array.from({ length: 12 }, (_, index) => storyCardFixture(index)),
  });
  apiMock.getBackground.mockResolvedValue({ background: {} });
  apiMock.listForeshadows.mockResolvedValue(FORESHADOW_PAYLOAD);
  apiMock.listAlerts.mockResolvedValue({
    items: [],
    by_severity: { err: 0, warn: 0 },
    rules: {},
  });
  apiMock.listNarrativeTiers.mockResolvedValue({ tiers: [], default: "full" });
  apiMock.listDistillJobs.mockResolvedValue({ items: [] });
  apiMock.listStyleDistills.mockResolvedValue({ items: [] });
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
  apiMock.importForeshadowsFromKg.mockResolvedValue({
    ...FORESHADOW_PAYLOAD,
    // 登记后 KG 里不再有可登记的坑：写作台的风险项应随之消失。
    kg: { importable: [], resolvable: [] },
    created: 2,
    titles: ["铜镜为什么裂了？", "师父去了哪？"],
  });
}

async function mountWorkspace() {
  const wrapper = mount(ProjectWorkspace, {
    shallow: true,
    global: { stubs: { RouterLink: true } },
  });
  // initialize 里有多次 await（项目 / 正文 / 台账 / 设定卡），多刷两轮。
  await flushPromises();
  await flushPromises();
  return wrapper;
}

describe("ProjectWorkspace", () => {
  beforeEach(() => {
    applyDefaults();
  });

  it("默认进入写作台：书头 + 待处理 + 项目设置入口", async () => {
    // plot_bible 非空也不再决定「落在第几步」——默认视图是写作台。
    apiMock.getProject.mockResolvedValue(projectFixture({ plot_bible: {} }));
    const wrapper = await mountWorkspace();
    const text = wrapper.text();
    expect(wrapper.find('[aria-label="写作台"]').exists()).toBe(true);
    expect(text).toContain("待处理");
    expect(text).toContain("开始写第一段");
    // 首屏只留正文 / 阅读 / 待处理；6 个设定 chip 已收进「项目设置」。
    expect(text).toContain("项目设置");
    expect(wrapper.find(".desk-shelf").exists()).toBe(false);
    // 向导不再是首屏：写作看板收进了「项目设置」抽屉。
    expect(wrapper.find('[aria-label="写作执行看板"]').exists()).toBe(false);

    wrapper.unmount();
  });

  it("写作台「待处理」可直接登记 KG 未填坑，不必再找隐藏页", async () => {
    const wrapper = await mountWorkspace();
    const todo = wrapper.find(".desk-todo");
    expect(todo.exists()).toBe(true);
    expect(todo.text()).toContain("未填坑没登记台账");

    const fix = todo
      .findAll("button")
      .find((item) => item.text().includes("登记 2 条"));
    expect(fix, "待处理里应有就地登记按钮").toBeTruthy();

    await fix!.trigger("click");
    await flushPromises();

    expect(apiMock.importForeshadowsFromKg).toHaveBeenCalledWith(8);
    expect(wrapper.text()).toContain("已从知识图谱登记 2 条未填坑");
    // 登记后这条风险应消失，不再让作者重复处理。
    expect(wrapper.text()).not.toContain("未填坑没登记台账");

    wrapper.unmount();
  });

  it("从写作台进「项目设置」后，步骤 5 伏笔台账可从 KG 一键登记未填坑", async () => {
    // 只有 premise → inferStep() = 5。
    const wrapper = await mountWorkspace();
    // 写作台只保留一个「项目设置」入口，设定分页在抽屉里直达。
    const settingsEntry = wrapper
      .findAll("button")
      .find((item) => item.text().includes("项目设置"));
    expect(settingsEntry, "写作台应有「项目设置」入口").toBeTruthy();
    await settingsEntry!.trigger("click");
    await flushPromises();
    const bibleStep = wrapper
      .findAll("button")
      .find((item) => item.text().includes("构思剧情"));
    expect(bibleStep, "项目设置分页导航应有「构思剧情」").toBeTruthy();
    await bibleStep!.trigger("click");
    await flushPromises();

    const button = wrapper
      .findAll("button")
      .find((item) => item.text().includes("从知识图谱登记未填坑"));
    expect(button, "知识图谱登记按钮应出现在伏笔台账面板").toBeTruthy();
    expect(button!.text()).toContain("2 条");

    await button!.trigger("click");
    await flushPromises();

    expect(apiMock.importForeshadowsFromKg).toHaveBeenCalledWith(8);
    expect(wrapper.text()).toContain("已从知识图谱登记 2 条未填坑");

    wrapper.unmount();
  });

  it("阅读区按段切换，默认落在最新一段", async () => {
    apiMock.listGenerations.mockResolvedValue([
      { id: 1, project_id: 8, segment_no: 1, text: "第一段正文。", chars: 6, materials: [] },
      { id: 2, project_id: 8, segment_no: 2, text: "第二段正文。", chars: 6, materials: [] },
    ]);
    const wrapper = await mountWorkspace();

    const items = wrapper.findAll(".reader-toc-item");
    expect(items.map((i) => i.text())).toEqual(["第 1 段", "第 2 段"]);
    // 默认读最新一段，不用先点
    expect(wrapper.find(".reader-body").text()).toContain("第二段正文");

    await items[0].trigger("click");
    expect(wrapper.find(".reader-body").text()).toContain("第一段正文");

    wrapper.unmount();
  });

  it("仅当正文带 delivery / authorial_contract_audit 时在审阅栏渲染交付验收，旧正文不受影响", async () => {
    apiMock.listGenerations.mockResolvedValue([
      {
        id: 1,
        project_id: 8,
        segment_no: 1,
        text: "第一段正文。",
        chars: 6,
        materials: [],
        quality: {
          delivery: {
            version: "delivery-layers-v1",
            audit_required: true,
            audit_status: "reviewed",
            structure_passed: true,
            continuity_passed: false,
            authorial_passed: false,
            finale_required: true,
            finale_passed: false,
            literary_passed: null,
            literary_status: "not_automated",
            final_delivery_passed: false,
            status: "blocked",
            blocking: [{
              layer: "finale", code: "finale_ending_action_failed",
              message: "终章收束门未通过：停在合同指定的最后动作上",
              evidence: "他转身走向渡口",
            }],
          },
        },
      },
    ]);
    const wrapper = await mountWorkspace();
    expect(wrapper.findComponent(ContractAcceptanceReport).exists()).toBe(true);
    expect(wrapper.find(".review-queue").text()).toContain("终章收束门未通过");
    expect(wrapper.find(".finding").text()).toContain("最终交付未通过");
    wrapper.unmount();

    applyDefaults();
    apiMock.listGenerations.mockResolvedValue([
      { id: 1, project_id: 8, segment_no: 1, text: "旧正文。", chars: 4, materials: [] },
    ]);
    const legacy = await mountWorkspace();
    expect(legacy.findComponent(ContractAcceptanceReport).exists()).toBe(false);
    expect(legacy.find(".review-queue").text()).not.toContain("最终交付");
    legacy.unmount();
  });

  it("重写快照行标出「局部改写被整段重写 / 篇幅跌幅偏大」", async () => {
    apiMock.listSnapshots.mockResolvedValue({
      items: [
        {
          id: 1,
          project_id: 8,
          generation_id: 3,
          segment_no: 3,
          batch_id: null,
          operation: "rewrite",
          status: "applied",
          before_hash: "a",
          after_hash: "b",
          instruction: "只改段尾",
          scope_mismatch: { message: "你的指令限定了局部修改，但这次更像整段重写。" },
          length_drop: { message: "原文 2273 字，重写后 1212 字（53.3%）。" },
          agent_run_id: null,
          bible_hash: null,
          error_reason: null,
          clarification: null,
          created_at: null,
          finished_at: null,
          rolled_back_at: null,
          rolled_back_by_snapshot_id: null,
          before_chars: 2273,
          after_chars: 1212,
          generation_exists: true,
          undoable: true,
        },
      ],
    });
    const wrapper = await mountWorkspace();
    // 打开「项目设置」→ 点「生成控制台」页（step 6）。
    const settingsEntry = wrapper
      .findAll("button")
      .find((item) => item.text().includes("项目设置"));
    expect(settingsEntry, "写作台应有「项目设置」入口").toBeTruthy();
    await settingsEntry!.trigger("click");
    await flushPromises();
    const consoleStep = wrapper
      .findAll("button")
      .find((item) => item.text().includes("生成控制台"));
    expect(consoleStep, "抽屉分页导航应有「生成控制台」").toBeTruthy();
    await consoleStep!.trigger("click");
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain("局部改写被整段重写");
    expect(text).toContain("篇幅跌幅偏大");
    // 完整原因放 title，不直接铺在行里。
    const tags = wrapper.findAll("span.tag.warn");
    expect(tags.some((t) => (t.attributes("title") || "").includes("2273 字"))).toBe(true);

    wrapper.unmount();
  });
});
