import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import WritingPackSurfaceView from "@/views/WritingPackSurfaceView.vue";
import type {
  WritingPackChapterViewPreview, WritingPackRuntime, WritingPackSettingPanelPreview,
} from "@/api/writingPacks";

const apiMock = vi.hoisted(() => ({ writingPackRuntime: vi.fn() }));
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {},
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7" }, path: "/projects/7/chapter-view", query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

const RouterLinkStub = {
  props: ["to"],
  template: `<a :data-to="typeof to === 'string' ? to : ''"><slot /></a>`,
};
const NOW = "2026-12-27T09:00:00+00:00";

function chapterPreview(over: Partial<WritingPackChapterViewPreview> = {}): WritingPackChapterViewPreview {
  return {
    surface: "chapter_view", pack_id: "suspense-chapter-board", name: "悬疑章板", glyph: "章",
    accent: "#1f6b5c", revision: 1, enabled_at: NOW,
    title: "悬疑章板", subtitle: "从章纲到正文的悬念推进一览",
    columns: [
      { id: "chapter", label: "章", source: "chapter_no", hint: "章号" },
      { id: "title", label: "章名", source: "chapter_title", hint: "来自章纲" },
      { id: "outline", label: "章纲", source: "chapter_outline", hint: "章纲摘要" },
      { id: "state", label: "进度", source: "chapter_status", hint: "章纲与正文完成度" },
      { id: "words", label: "正文字数", source: "word_count", hint: "草稿 + 正文" },
    ],
    rows: [
      { chapter_no: 1, chapter_title: "靠岸", chapter_status: "已列章纲", written: false, cells: [
        { id: "chapter", label: "章", source: "chapter_no", text: "第1章" },
        { id: "title", label: "章名", source: "chapter_title", text: "靠岸" },
        { id: "outline", label: "章纲", source: "chapter_outline", text: "旧船票在抽屉里出现。" },
        { id: "state", label: "进度", source: "chapter_status", text: "已列章纲" },
        { id: "words", label: "正文字数", source: "word_count", text: "0 字" },
      ] },
      { chapter_no: 2, chapter_title: "回摆", chapter_status: "已写正文", written: true, cells: [
        { id: "chapter", label: "章", source: "chapter_no", text: "第2章" },
        { id: "title", label: "章名", source: "chapter_title", text: "回摆" },
        { id: "outline", label: "章纲", source: "chapter_outline", text: "钟声从水下传来。" },
        { id: "state", label: "进度", source: "chapter_status", text: "已写正文" },
        { id: "words", label: "正文字数", source: "word_count", text: "1,800 字" },
      ] },
    ],
    footnotes: ["只读视图，不修改章纲、草稿或正文。"],
    total_chapters: 2, outlined_chapters: 2, written_chapters: 1,
    ...over,
  };
}

function settingPreview(): WritingPackSettingPanelPreview {
  return {
    surface: "setting_panel", pack_id: "character-motive-panel", name: "人物动机板", glyph: "设",
    accent: "#8a5a2b", revision: 1, enabled_at: NOW,
    title: "人物动机板", subtitle: "先看人物想要什么，再看线索指向哪里",
    groups: [
      { id: "synopsis", title: "故事梗概", source: "bible.synopsis", source_label: "故事梗概", display: "list", fields: [], items: [{ title: "故事梗概", subtitle: "", text: "摆渡人在雨夜循环里寻找失约的真相。", fields: [] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无梗概" },
      { id: "characters", title: "人物与动机", source: "bible.characters", source_label: "人物与动机", display: "cards", fields: [{ key: "role", label: "角色 / 身份" }], items: [{ title: "阿澄", subtitle: "", text: "", fields: [{ key: "role", label: "角色 / 身份", value: "摆渡人" }] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无人物" },
      { id: "foreshadowing", title: "待回收伏笔", source: "bible.foreshadowing", source_label: "伏笔 / 线索", display: "chips", fields: [], items: [{ title: "旧船票背面的褪色印章", subtitle: "", text: "", fields: [] }], total: 1, shown: 1, truncated: 0, empty_text: "暂无伏笔" },
    ],
    footnotes: ["只读展示；不修改设定。"],
  };
}

function makeRuntime(over: Partial<WritingPackRuntime> = {}): WritingPackRuntime {
  return {
    project_id: 7, project_title: "雨夜渡口", active_count: 0,
    workflow: [], chapter_views: [], setting_panels: [],
    context_summary: { outline_chapters: 3, written_chapters: 0, characters: 2, foreshadowing: 2, story_cards: 3 },
    ...over,
  };
}

function mountPage(surface: "chapter_view" | "setting_panel") {
  return mount(WritingPackSurfaceView, {
    props: { surface },
    global: { stubs: { ProjectNav: true, RouterLink: RouterLinkStub } },
  });
}

async function settle(): Promise<void> {
  await flushPromises();
  await new Promise(resolve => setTimeout(resolve, 0));
  await flushPromises();
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("写作包只读页面：章节视图 / 设定面板", () => {
  it("章节视图页：只渲染真实作品数据的章节视图包；跨页链接与刷新生效", async () => {
    apiMock.writingPackRuntime
      .mockResolvedValueOnce(makeRuntime({ active_count: 2, chapter_views: [chapterPreview()], setting_panels: [settingPreview()] }))
      .mockResolvedValueOnce(makeRuntime({ active_count: 2, chapter_views: [chapterPreview(), chapterPreview({ pack_id: "suspense-chapter-board-2", name: "悬疑章板（定制）", revision: 2 })], setting_panels: [settingPreview()] }));
    const wrapper = mountPage("chapter_view");
    await settle();
    expect(apiMock.writingPackRuntime).toHaveBeenCalledWith(7);
    expect(wrapper.get("h1").text()).toBe("章节视图");
    expect(wrapper.text()).toContain("WritingPack v1 · 只读视图");
    expect(wrapper.text()).toContain("当前作品 雨夜渡口");
    expect(wrapper.get('[data-testid="wps-active-count"]').text()).toBe("1");
    expect(wrapper.get('[data-testid="wps-card-chapter_view"]').text()).toContain("悬疑章板");
    const card = wrapper.get('[data-testid="wps-card-chapter_view"]');
    expect(card.findAll("tbody tr").length).toBe(2);
    for (const needle of ["第1章", "靠岸", "旧船票在抽屉里出现。", "已列章纲", "0 字", "回摆", "已写正文", "1,800 字"]) {
      expect(card.text()).toContain(needle);
    }
    // 只显示章节视图，不把设定面板串进章节页
    expect(wrapper.find('[data-testid="wps-card-setting_panel"]').exists()).toBe(false);
    expect(card.text()).not.toContain("人物与动机");
    // 跨页链接：已经启用设定面板时提示可切过去
    const cross = wrapper.get('[data-testid="wps-cross-link"]');
    expect(cross.text()).toContain("查看设定面板（1）");
    expect(cross.attributes("data-to")).toBe("/projects/7/setting-panel");
    expect(wrapper.get('[data-testid="wps-workshop-link"]').attributes("data-to")).toBe("/projects/7/writing-workshop");
    // 刷新后出现第二个章节包
    await wrapper.get('[data-testid="wps-refresh"]').trigger("click");
    await settle();
    expect(apiMock.writingPackRuntime).toHaveBeenCalledTimes(2);
    expect(wrapper.findAll('[data-testid="wps-card-chapter_view"]').length).toBe(2);
    expect(wrapper.text()).toContain("悬疑章板（定制）");
    wrapper.unmount();
  });

  it("设定面板页：渲染人物动机/伏笔/设定卡分组与跨页链接", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(makeRuntime({ active_count: 1, chapter_views: [chapterPreview()], setting_panels: [settingPreview()] }));
    const wrapper = mountPage("setting_panel");
    await settle();
    expect(wrapper.get("h1").text()).toBe("设定面板");
    expect(wrapper.text()).toContain("WritingPack v1 · 只读设定");
    const card = wrapper.get('[data-testid="wps-card-setting_panel"]');
    for (const needle of ["人物动机板", "摆渡人在雨夜循环里寻找失约的真相", "阿澄", "摆渡人", "旧船票背面的褪色印章"]) {
      expect(card.text()).toContain(needle);
    }
    expect(wrapper.find("table").exists()).toBe(false);
    expect(wrapper.find('[data-testid="wps-card-chapter_view"]').exists()).toBe(false);
    const cross = wrapper.get('[data-testid="wps-cross-link"]');
    expect(cross.text()).toContain("查看章节视图（1）");
    expect(cross.attributes("data-to")).toBe("/projects/7/chapter-view");
    wrapper.unmount();
  });

  it("未启用同类写作包：显示空态与去工坊启用入口（旧编辑入口仍在）", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(makeRuntime());
    const wrapper = mountPage("chapter_view");
    await settle();
    expect(wrapper.find('[data-testid="wps-card-chapter_view"]').exists()).toBe(false);
    const empty = wrapper.get('[data-testid="wps-empty"]');
    expect(empty.text()).toContain("还没有为当前作品启用章节视图写作包");
    expect(empty.text()).toContain("启用后这里会用真实的章纲 / 草稿 / 正文计算进度与字数");
    expect(wrapper.get('[data-testid="wps-go-workshop"]').attributes("data-to")).toBe("/projects/7/writing-workshop");
    expect(wrapper.get('[data-testid="wps-empty"]').text()).toContain("打开章纲编辑");
    // 空态但另一类已启用：跨页链接仍提示
    apiMock.writingPackRuntime.mockResolvedValueOnce(makeRuntime({ active_count: 1, setting_panels: [settingPreview()] }));
    const wrapper2 = mountPage("chapter_view");
    await settle();
    expect(wrapper2.get('[data-testid="wps-empty"]').text()).toContain("还没有为当前作品启用章节视图写作包");
    expect(wrapper2.get('[data-testid="wps-cross-link"]').text()).toContain("查看设定面板（1）");
    // 设定面板空态同理
    apiMock.writingPackRuntime.mockResolvedValueOnce(makeRuntime());
    const wrapper3 = mountPage("setting_panel");
    await settle();
    expect(wrapper3.get('[data-testid="wps-empty"]').text()).toContain("还没有为当前作品启用设定面板写作包");
    expect(wrapper3.get('[data-testid="wps-go-workshop"]').attributes("data-to")).toBe("/projects/7/writing-workshop");
    wrapper.unmount();
    wrapper2.unmount();
    wrapper3.unmount();
  });

  it("读取失败显示可读错误并可重试恢复", async () => {
    apiMock.writingPackRuntime.mockRejectedValueOnce(new Error("runtime 读取失败：数据库锁定"));
    apiMock.writingPackRuntime.mockResolvedValueOnce(makeRuntime({ active_count: 1, chapter_views: [chapterPreview()] }));
    const wrapper = mountPage("chapter_view");
    await settle();
    expect(wrapper.get('[data-testid="wps-error"]').text()).toContain("runtime 读取失败：数据库锁定");
    expect(wrapper.find('[data-testid="wps-card-chapter_view"]').exists()).toBe(false);
    await wrapper.get('[data-testid="wps-retry"]').trigger("click");
    await settle();
    expect(wrapper.find('[data-testid="wps-error"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="wps-card-chapter_view"]').text()).toContain("靠岸");
    wrapper.unmount();
  });
});
