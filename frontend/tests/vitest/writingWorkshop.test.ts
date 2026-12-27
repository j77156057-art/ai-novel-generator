import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import WritingWorkshopView from "@/views/WritingWorkshopView.vue";
import type {
  WritingPackChapterViewPreview, WritingPackPreview, WritingPackRecord,
  WritingPackRuntime, WritingPackSettingPanelPreview, WritingPackWorkflowPreview,
} from "@/api/writingPacks";

const apiMock = vi.hoisted(() => ({
  writingPacks: vi.fn(),
  writingPackRuntime: vi.fn(),
  generateWritingPack: vi.fn(),
  validateWritingPack: vi.fn(),
  enableWritingPack: vi.fn(),
  disableWritingPack: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(status: number, message: string, detail?: unknown) {
      super(message);
      this.status = status;
      this.detail = detail === undefined ? message : detail;
    }
  },
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7" }, path: "/projects/7/writing-workshop", query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

import { ApiError } from "@/api/client";

const ACCENT = "#5b4b8a";
const NOW = "2026-12-27T08:00:00+00:00";

function workflowPack(over: Record<string, unknown> = {}) {
  return {
    schema_version: "writing-pack.v1", id: "suspense-workflow", name: "悬疑三幕工作流",
    description: "给悬疑/推理创作加一套可对照的悬念埋设、线索与回收检查清单。",
    glyph: "流", accent: ACCENT, surface: "workflow" as const,
    workflow: {
      subtitle: "先立悬念，再埋线索，最后回收", note: "只读清单，不改系统工序。",
      steps: [
        { id: "hook_promise", label: "开篇立约", description: "第一章前确认核心悬念。", checklist: ["用一句话写清核心悬念", "列出至少 3 条可回收线索"] },
        { id: "clue_plant", label: "线索埋设", description: "每一章都让悬念往前走半步。", checklist: ["每章至少埋 1 条新线索或伏笔"] },
      ],
    },
    ...over,
  };
}

function chapterPack() {
  return {
    schema_version: "writing-pack.v1", id: "suspense-chapter-board", name: "悬疑章板",
    description: "把章纲、进度与正文/草稿字数排成一张只读章节视图。",
    glyph: "章", accent: "#1f6b5c", surface: "chapter_view" as const,
    chapter_view: {
      title: "悬疑章板", subtitle: "从章纲到正文的悬念推进一览",
      columns: [
        { id: "chapter", label: "章", source: "chapter_no", hint: "章号" },
        { id: "title", label: "章名", source: "chapter_title", hint: "来自项目章纲" },
        { id: "outline", label: "章纲 / 悬念", source: "chapter_outline", hint: "章纲摘要" },
        { id: "state", label: "进度", source: "chapter_status", hint: "章纲与正文完成度" },
        { id: "words", label: "正文 / 草稿字数", source: "word_count", hint: "草稿 + 已生成正文" },
      ],
      footnotes: ["只读视图，不修改章纲、草稿或正文。"],
    },
  };
}

function settingPack() {
  return {
    schema_version: "writing-pack.v1", id: "character-motive-panel", name: "人物动机板",
    description: "从项目剧情圣经与设定卡生成只读设定面板。",
    glyph: "设", accent: "#8a5a2b", surface: "setting_panel" as const,
    setting_panel: {
      title: "人物动机板", subtitle: "先看人物想要什么，再看线索指向哪里",
      groups: [
        { id: "synopsis", title: "故事梗概", source: "bible.synopsis", display: "list" as const, fields: [], max_items: 1 },
        { id: "characters", title: "人物与动机", source: "bible.characters", display: "cards" as const, fields: ["role", "motivation"], max_items: 8 },
        { id: "foreshadowing", title: "待回收伏笔", source: "bible.foreshadowing", display: "chips" as const, fields: [], max_items: 10 },
      ],
      footnotes: ["只读展示；不修改设定。"],
    },
  };
}

function workflowPreview(): WritingPackWorkflowPreview {
  return {
    surface: "workflow", pack_id: "suspense-workflow", name: "悬疑三幕工作流", glyph: "流",
    accent: ACCENT, revision: 1, enabled_at: NOW,
    title: "悬疑三幕工作流", subtitle: "先立悬念，再埋线索，最后回收", note: "只读清单，不改系统工序。",
    steps: [
      { id: "hook_promise", label: "开篇立约", description: "第一章前确认核心悬念。", checklist: [{ id: "hook_promise_1", text: "用一句话写清核心悬念" }, { id: "hook_promise_2", text: "列出至少 3 条可回收线索" }] },
      { id: "clue_plant", label: "线索埋设", description: "每一章都让悬念往前走半步。", checklist: [{ id: "clue_plant_1", text: "每章至少埋 1 条新线索或伏笔" }] },
    ],
  };
}

function chapterPreview(): WritingPackChapterViewPreview {
  return {
    surface: "chapter_view", pack_id: "suspense-chapter-board", name: "悬疑章板", glyph: "章",
    accent: "#1f6b5c", revision: 1, enabled_at: NOW,
    title: "悬疑章板", subtitle: "从章纲到正文的悬念推进一览",
    columns: [
      { id: "chapter", label: "章", source: "chapter_no", hint: "章号" },
      { id: "title", label: "章名", source: "chapter_title", hint: "来自项目章纲" },
      { id: "outline", label: "章纲 / 悬念", source: "chapter_outline", hint: "章纲摘要" },
      { id: "state", label: "进度", source: "chapter_status", hint: "章纲与正文完成度" },
      { id: "words", label: "正文 / 草稿字数", source: "word_count", hint: "草稿 + 已生成正文" },
    ],
    rows: [
      { chapter_no: 1, chapter_title: "靠岸", chapter_status: "已列章纲", written: false, cells: [
        { id: "chapter", label: "章", source: "chapter_no", text: "第1章" },
        { id: "title", label: "章名", source: "chapter_title", text: "靠岸" },
        { id: "outline", label: "章纲 / 悬念", source: "chapter_outline", text: "旧船票在抽屉里出现。" },
        { id: "state", label: "进度", source: "chapter_status", text: "已列章纲" },
        { id: "words", label: "正文 / 草稿字数", source: "word_count", text: "0 字" },
      ] },
      { chapter_no: 2, chapter_title: "回摆", chapter_status: "已写正文", written: true, cells: [
        { id: "chapter", label: "章", source: "chapter_no", text: "第2章" },
        { id: "title", label: "章名", source: "chapter_title", text: "回摆" },
        { id: "outline", label: "章纲 / 悬念", source: "chapter_outline", text: "钟声从水下传来。" },
        { id: "state", label: "进度", source: "chapter_status", text: "已写正文" },
        { id: "words", label: "正文 / 草稿字数", source: "word_count", text: "1,800 字" },
      ] },
    ],
    footnotes: ["只读视图，不修改章纲、草稿或正文。"],
    total_chapters: 2, outlined_chapters: 2, written_chapters: 1,
  };
}

function settingPreview(): WritingPackSettingPanelPreview {
  return {
    surface: "setting_panel", pack_id: "character-motive-panel", name: "人物动机板", glyph: "设",
    accent: "#8a5a2b", revision: 1, enabled_at: NOW,
    title: "人物动机板", subtitle: "先看人物想要什么，再看线索指向哪里",
    groups: [
      { id: "synopsis", title: "故事梗概", source: "bible.synopsis", source_label: "故事梗概", display: "list", fields: [], items: [{ title: "故事梗概", subtitle: "", text: "摆渡人在雨夜循环里寻找失约的真相。", fields: [] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无" },
      { id: "characters", title: "人物与动机", source: "bible.characters", source_label: "人物与动机", display: "cards", fields: [{ key: "role", label: "角色 / 身份" }], items: [{ title: "阿澄", subtitle: "", text: "", fields: [{ key: "role", label: "角色 / 身份", value: "摆渡人" }] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无" },
      { id: "foreshadowing", title: "待回收伏笔", source: "bible.foreshadowing", source_label: "伏笔 / 线索", display: "chips", fields: [], items: [{ title: "旧船票背面的褪色印章", subtitle: "", text: "", fields: [] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无" },
    ],
    footnotes: ["只读展示；不修改设定。"],
  };
}

function previewFor(pack: { surface: string }): WritingPackPreview {
  if (pack.surface === "chapter_view") return chapterPreview();
  if (pack.surface === "setting_panel") return settingPreview();
  return workflowPreview();
}

function makeRecord(pack: any, over: Partial<WritingPackRecord> = {}): WritingPackRecord {
  return {
    id: pack.id, revision: 1, builtin: true, enabled_projects: [], enabled_at: {},
    created_at: NOW, updated_at: NOW,
    generation: { source: "builtin", prompt: "", attempts: [], repaired: false, notes: ["内置写作包模板"], forked_from: null, created_at: NOW },
    validation: { ok: true, errors: [], warnings: [], validated_at: NOW },
    preview: previewFor(pack), pack, ...over,
  };
}

function builtins(): WritingPackRecord[] {
  return [makeRecord(workflowPack()), makeRecord(chapterPack()), makeRecord(settingPack())];
}

function emptyRuntime(over: Partial<WritingPackRuntime> = {}): WritingPackRuntime {
  return {
    project_id: 7, project_title: "雨夜渡口", active_count: 0,
    workflow: [], chapter_views: [], setting_panels: [],
    context_summary: { outline_chapters: 3, written_chapters: 0, characters: 2, foreshadowing: 2, story_cards: 3 },
    ...over,
  };
}

function fullRuntime(): WritingPackRuntime {
  return emptyRuntime({ active_count: 3, workflow: [workflowPreview()], chapter_views: [chapterPreview()], setting_panels: [settingPreview()] });
}

function mountView() {
  return mount(WritingWorkshopView, {
    global: { stubs: { ProjectNav: true, RouterLink: { template: "<a><slot /></a>" } } },
  });
}

async function settle(): Promise<void> {
  await flushPromises();
  await new Promise(resolve => setTimeout(resolve, 0));
  await flushPromises();
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.writingPacks.mockResolvedValue({
    packs: builtins(), builtin_pack_ids: ["suspense-workflow", "suspense-chapter-board", "character-motive-panel"],
    schema_version: "writing-pack.v1", surfaces: [],
  });
  apiMock.writingPackRuntime.mockResolvedValue(emptyRuntime());
});

describe("创作工坊：加载、生成与修改", () => {
  it("加载内置模板并展示声明预览；运行视图未启用时为空态（旧界面不受影响）", async () => {
    const wrapper = mountView();
    await settle();
    expect(apiMock.writingPacks).toHaveBeenCalledTimes(1);
    expect(apiMock.writingPackRuntime).toHaveBeenCalledWith(7);
    expect(wrapper.text()).toContain("创作工坊");
    expect(wrapper.text()).toContain("WritingPack v1 · 只读写作包");
    expect(wrapper.findAll('[data-testid="ww-pack-row"]').length).toBe(3);
    expect(wrapper.get('[data-testid="ww-pack-row"][data-pack-id="suspense-workflow"]').text()).toContain("悬疑三幕工作流");
    // 默认选中第一个内置工作流，展示内置来源、样例预览与清单
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("悬疑三幕工作流");
    expect(wrapper.get('[data-testid="ww-source"]').text()).toContain("内置写作包模板");
    expect(wrapper.get('[data-testid="ww-enabled-badge"]').text()).toContain("未在本作品启用");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("开篇立约");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("用一句话写清核心悬念");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("中性样例数据");
    expect(wrapper.text()).toContain("本作品已启用 0 个写作包");
    // 切到运行视图：未启用空态
    await wrapper.get('[data-testid="ww-tab-runtime"]').trigger("click");
    expect(wrapper.get('[data-testid="ww-runtime-empty"]').text()).toContain("还没有启用任何写作包");
    expect(wrapper.get('[data-testid="ww-runtime-tab-chapter_view"]').text()).toContain("章节视图");
    expect(wrapper.find('[data-testid="ww-runtime-card-chapter_view"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("离线示例：选设定面板示例 → 生成新写作包，带轮询更新选中、预览和提示（未启用）", async () => {
    const createdPack = settingPack();
    createdPack.id = "character-motive-panel-2";
    createdPack.name = "人物动机板（定制）";
    const created = makeRecord(createdPack, {
      builtin: false, revision: 1,
      generation: { source: "local_template", prompt: "做一个设定面板，突出人物动机和待回收伏笔", attempts: [{ attempt: 1, ok: true, phase: "local_template", errors: [], preview_ok: true }], repaired: false, notes: ["离线示范模板（未调用真实模型）"], forked_from: null },
    });
    apiMock.generateWritingPack.mockResolvedValue({ ok: true, created: true, edited: false, forked: false, forked_from: null, record: created, authoring: { ok: true, source: "local_template", error: "", attempts: [], notes: [], validation: created.validation } });
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ww-example-1"]').trigger("click");
    expect((wrapper.get('[data-testid="ww-prompt"]').element as HTMLTextAreaElement).value).toBe("做一个设定面板，突出人物动机和待回收伏笔");
    await wrapper.get('[data-testid="ww-generate"]').trigger("click");
    await settle();
    expect(apiMock.generateWritingPack).toHaveBeenCalledTimes(1);
    expect(apiMock.generateWritingPack.mock.calls[0][0]).toEqual({ prompt: "做一个设定面板，突出人物动机和待回收伏笔" });
    const notice = wrapper.get('[data-testid="ww-notice"]').text();
    expect(notice).toContain("人物动机板（定制）");
    expect(notice).toContain("离线示范模板（未调用真实模型）");
    expect(notice).toContain("尚未在本作品启用");
    expect(wrapper.findAll('[data-testid="ww-pack-row"]').length).toBe(4);
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("人物动机板（定制）");
    expect(wrapper.get('[data-testid="ww-source"]').text()).toContain("离线示范模板");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("阿澄");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("旧船票背面的褪色印章");
    expect((wrapper.get('[data-testid="ww-prompt"]').element as HTMLTextAreaElement).value).toBe("");
    expect(wrapper.get('[data-testid="ww-enabled-badge"]').text()).toContain("未在本作品启用");
    wrapper.unmount();
  });

  it("修改内置工作流 → fork 副本保留原包；修改自定义包 → 原地 r+1 并提示重置启用", async () => {
    const forkPack = workflowPack({ id: "suspense-workflow-custom", name: "悬疑三幕工作流（定制）" });
    (forkPack.workflow.steps[0].checklist as string[]).push("每个线索都要有回收");
    const fork = makeRecord(forkPack, {
      builtin: false, revision: 1,
      generation: { source: "local_template", prompt: "给工作流加一条检查项「每个线索都要有回收」", attempts: [{ attempt: 1, ok: true, phase: "local_template", errors: [], preview_ok: true }], repaired: false, notes: ["离线示范模板（未调用真实模型）"], forked_from: "suspense-workflow" },
    });
    apiMock.generateWritingPack.mockResolvedValueOnce({ ok: true, created: true, edited: false, forked: true, forked_from: "suspense-workflow", record: fork, authoring: { ok: true, source: "local_template", error: "", attempts: [], notes: [], validation: fork.validation } });
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ww-example-3"]').trigger("click");
    expect((wrapper.get('[data-testid="ww-prompt"]').element as HTMLTextAreaElement).value).toContain("每个线索都要有回收");
    await wrapper.get('[data-testid="ww-edit"]').trigger("click");
    await settle();
    expect(apiMock.generateWritingPack).toHaveBeenCalledWith({ prompt: "给工作流加一条检查项「每个线索都要有回收」", pack_id: "suspense-workflow", base_revision: 1 });
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("fork");
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("内置原包保持原样");
    expect(wrapper.findAll('[data-testid="ww-pack-row"]').length).toBe(4);
    expect(wrapper.find('[data-testid="ww-pack-row"][data-pack-id="suspense-workflow"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("悬疑三幕工作流（定制）");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("每个线索都要有回收");

    // 再改自定义副本 → 原地升级，提示需重新启用
    const inPlace = {
      ...fork, revision: 2, enabled_projects: [],
      pack: {
        ...forkPack,
        workflow: {
          ...forkPack.workflow,
          steps: forkPack.workflow.steps.map((s, i) => i === 0 ? { ...s, checklist: [...s.checklist, "核对每章开头是否承接上一章"] } : s),
        },
      },
      preview: workflowPreview(),
      generation: { ...fork.generation, source: "local_template", prompt: "给工作流加一条检查项：核对每章开头是否承接上一章" },
    };
    apiMock.generateWritingPack.mockResolvedValueOnce({ ok: true, created: false, edited: true, forked: false, forked_from: null, record: inPlace, authoring: { ok: true, source: "local_template", error: "", attempts: [], notes: [], validation: inPlace.validation } });
    await wrapper.get('[data-testid="ww-prompt"]').setValue("给工作流加一条检查项：核对每章开头是否承接上一章");
    await wrapper.get('[data-testid="ww-edit"]').trigger("click");
    await settle();
    expect(apiMock.generateWritingPack).toHaveBeenLastCalledWith({ prompt: "给工作流加一条检查项：核对每章开头是否承接上一章", pack_id: fork.id, base_revision: 1 });
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("已重置启用状态");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("r2");
    wrapper.unmount();
  });

  it("生成失败（422）显示可读错误；无提示词时按钮禁用", async () => {
    apiMock.generateWritingPack.mockRejectedValue(new ApiError(422, "unprocessable", { message: "离线示范模板目前只支持三类写作包需求：写作工作流/流程清单、章节视图/章板、设定面板/人物动机板" }));
    const wrapper = mountView();
    await settle();
    const gen = wrapper.get('[data-testid="ww-generate"]');
    expect(gen.attributes("disabled")).toBeDefined();
    await wrapper.get('[data-testid="ww-prompt"]').setValue("帮我写一个自动续写插件");
    expect(wrapper.get('[data-testid="ww-generate"]').attributes("disabled")).toBeUndefined();
    await wrapper.get('[data-testid="ww-generate"]').trigger("click");
    await settle();
    expect(wrapper.get('[data-testid="ww-action-error"]').text()).toContain("离线示范模板目前只支持三类写作包需求");
    expect(wrapper.findAll('[data-testid="ww-pack-row"]').length).toBe(3);
    wrapper.unmount();
  });
});

describe("创作工坊：校验、启用/停用与真实运行视图", () => {
  it("校验并刷新预览：成功与失败都有明确反馈", async () => {
    const wf = makeRecord(workflowPack());
    const wrapper = mountView();
    await settle();
    const validation = { ok: true, errors: [], warnings: ["工作流只有 1 个步骤，检查清单可能不够覆盖完整流程"], validated_at: NOW };
    apiMock.validateWritingPack.mockResolvedValueOnce({ ok: true, record: { ...wf, revision: 1, validation }, validation, preview: workflowPreview() });
    await wrapper.get('[data-testid="ww-validate"]').trigger("click");
    await settle();
    expect(apiMock.validateWritingPack).toHaveBeenCalledWith("suspense-workflow");
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("校验与样例预览自检通过");
    expect(wrapper.get('[data-testid="ww-detail"]').text()).toContain("工作流只有 1 个步骤");

    apiMock.validateWritingPack.mockResolvedValueOnce({ ok: false, record: { ...wf, validation: { ok: false, errors: ["工作流没有任何步骤"], warnings: [], validated_at: NOW } }, validation: { ok: false, errors: ["工作流没有任何步骤"], warnings: [], validated_at: NOW }, preview: null });
    await wrapper.get('[data-testid="ww-validate"]').trigger("click");
    await settle();
    expect(wrapper.get('[data-testid="ww-action-error"]').text()).toContain("校验/预览自检未通过");
    expect(wrapper.get('[data-testid="ww-validation-errors"]').text()).toContain("工作流没有任何步骤");
    expect(wrapper.get('[data-testid="ww-validation-status"]').text()).toContain("未通过");
    wrapper.unmount();
  });

  it("启用章节视图 → 运行视图渲染真实作品数据；切换三类视图、空分类提示、停用后消失", async () => {
    const chapterEnabled = makeRecord(chapterPack(), { enabled_projects: [7], enabled_at: { "7": NOW } });
    const chapterRuntime = emptyRuntime({ active_count: 1, chapter_views: [chapterPreview()] });
    apiMock.enableWritingPack.mockResolvedValue({ ok: true, record: chapterEnabled, validation: chapterEnabled.validation, preview: chapterEnabled.preview });
    apiMock.disableWritingPack.mockResolvedValue({ ok: true, record: makeRecord(chapterPack()) });
    apiMock.writingPackRuntime.mockResolvedValueOnce(emptyRuntime()).mockResolvedValueOnce(chapterRuntime).mockResolvedValueOnce(emptyRuntime());
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ww-pack-row"][data-pack-id="suspense-chapter-board"]').trigger("click");
    await wrapper.get('[data-testid="ww-enable"]').trigger("click");
    await settle();
    expect(apiMock.enableWritingPack).toHaveBeenCalledWith("suspense-chapter-board", 7, 1);
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("已在本作品启用「悬疑章板」");
    expect(wrapper.get('[data-testid="ww-enabled-badge"]').text()).toContain("已在本作品启用");
    expect(wrapper.find('[data-testid="ww-disable"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="ww-enable"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("本作品已启用 1 个写作包");

    // 切到运行视图：章节视图 tab 默认含真实行；工作流/设定面板显示空分类提示
    await wrapper.get('[data-testid="ww-tab-runtime"]').trigger("click");
    expect(wrapper.get('[data-testid="ww-runtime-card-chapter_view"]').text()).toContain("悬疑章板");
    expect(wrapper.get('[data-testid="ww-runtime-card-chapter_view"]').text()).toContain("靠岸");
    expect(wrapper.get('[data-testid="ww-runtime-card-chapter_view"]').text()).toContain("旧船票在抽屉里出现。");
    expect(wrapper.get('[data-testid="ww-runtime-card-chapter_view"]').text()).toContain("1,800 字");
    expect(wrapper.get('[data-testid="ww-runtime-card-chapter_view"]').text()).toContain("已在本作品启用");
    await wrapper.get('[data-testid="ww-runtime-tab-workflow"]').trigger("click");
    expect(wrapper.get('[data-testid="ww-runtime-empty-surface"]').text()).toContain("尚未启用「写作工作流」类写作包");
    await wrapper.get('[data-testid="ww-runtime-tab-setting_panel"]').trigger("click");
    expect(wrapper.get('[data-testid="ww-runtime-empty-surface"]').text()).toContain("尚未启用「设定面板」类写作包");
    await wrapper.get('[data-testid="ww-runtime-tab-chapter_view"]').trigger("click");
    expect(wrapper.find('[data-testid="ww-runtime-card-chapter_view"]').exists()).toBe(true);

    // 去工坊停用：runtime 变空
    await wrapper.get('[data-testid="ww-go-workshop"]').trigger("click");
    await wrapper.get('[data-testid="ww-disable"]').trigger("click");
    await settle();
    expect(apiMock.disableWritingPack).toHaveBeenCalledWith("suspense-chapter-board", 7);
    expect(wrapper.get('[data-testid="ww-notice"]').text()).toContain("已在本作品停用");
    expect(wrapper.get('[data-testid="ww-enabled-badge"]').text()).toContain("未在本作品启用");
    expect(wrapper.text()).toContain("本作品已启用 0 个写作包");
    wrapper.unmount();
  });

  it("运行视图三块均渲染真实作品数据；Vue 插值转义，文本里的 HTML 不会变成元素", async () => {
    const xss = '<img src=x onerror="alert(1)">';
    const wf = workflowPreview();
    wf.steps[0].checklist.push({ id: "xss", text: `检查清单里的尖括号：${xss}` });
    const chapter = chapterPreview();
    chapter.rows[0].cells[2].text = `章纲里的尖括号：${xss}`;
    const setting = settingPreview();
    setting.groups[1].items[0].fields[0].value = `动机里的尖括号：${xss}`;
    apiMock.writingPackRuntime.mockResolvedValue(emptyRuntime({ active_count: 3, workflow: [wf], chapter_views: [chapter], setting_panels: [setting] }));
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ww-tab-runtime"]').trigger("click");
    // 默认 workflow
    expect(wrapper.get('[data-testid="ww-runtime-card-workflow"]').text()).toContain("开篇立约");
    expect(wrapper.get('[data-testid="ww-runtime-card-workflow"]').text()).toContain("用一句话写清核心悬念");
    expect(wrapper.get('[data-testid="ww-runtime-card-workflow"]').text()).toContain(xss);
    expect(wrapper.get('[data-testid="ww-runtime-card-workflow"]').find("img").exists()).toBe(false);
    await wrapper.get('[data-testid="ww-runtime-tab-chapter_view"]').trigger("click");
    const chapterCard = wrapper.get('[data-testid="ww-runtime-card-chapter_view"]');
    expect(chapterCard.text()).toContain("靠岸");
    expect(chapterCard.text()).toContain("回摆");
    expect(chapterCard.find("table").exists()).toBe(true);
    expect(chapterCard.findAll("tbody tr").length).toBe(2);
    expect(chapterCard.text()).toContain(xss);
    expect(chapterCard.find("img").exists()).toBe(false);
    await wrapper.get('[data-testid="ww-runtime-tab-setting_panel"]').trigger("click");
    const settingCard = wrapper.get('[data-testid="ww-runtime-card-setting_panel"]');
    expect(settingCard.text()).toContain("人物与动机");
    expect(settingCard.text()).toContain("阿澄");
    expect(settingCard.text()).toContain("摆渡人");
    expect(settingCard.text()).toContain("旧船票背面的褪色印章");
    expect(settingCard.text()).toContain(xss);
    expect(settingCard.find("img").exists()).toBe(false);
    expect(wrapper.text()).toContain("只读边界");
    wrapper.unmount();
  });
});
