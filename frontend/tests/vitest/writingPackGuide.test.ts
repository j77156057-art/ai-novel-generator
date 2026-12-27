import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import WritingPackGuide from "@/components/WritingPackGuide.vue";
import type { WritingPackRuntime, WritingPackWorkflowPreview } from "@/api/writingPacks";

const apiMock = vi.hoisted(() => ({
  writingPackRuntime: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {},
}));

function workflowPreview(): WritingPackWorkflowPreview {
  return {
    surface: "workflow", pack_id: "suspense-workflow", name: "悬疑三幕工作流",
    glyph: "流", accent: "#5b4b8a", revision: 1, enabled_at: "2026-12-27T08:00:00+00:00",
    title: "悬疑三幕工作流", subtitle: "先立悬念，再埋线索，最后回收",
    note: "只展示清单，不自动执行或改写工序状态。",
    steps: [
      {
        id: "hook_promise", label: "开篇立约", description: "第一章前确认核心悬念与公平线索。",
        checklist: [
          { id: "hook_promise_1", text: "用一句话写清核心悬念（谁想知道什么、为什么不能立刻知道）" },
          { id: "hook_promise_2", text: "列出至少 3 条可回收线索，并标注首次出现的位置" },
        ],
      },
      {
        id: "clue_plant", label: "线索埋设", description: "每一章都让悬念往前走半步。",
        checklist: [{ id: "clue_plant_1", text: "每章至少埋 1 条新线索或伏笔" }],
      },
    ],
  };
}

function runtime(workflow: WritingPackWorkflowPreview[]): WritingPackRuntime {
  return {
    project_id: 7, project_title: "雨夜渡口", active_count: workflow.length,
    workflow, chapter_views: [], setting_panels: [],
    context_summary: { outline_chapters: 3, written_chapters: 0, characters: 2, foreshadowing: 2, story_cards: 3 },
  };
}

function mountGuide(projectId = 7, extra: Record<string, unknown> = {}) {
  return mount(WritingPackGuide, {
    props: { projectId, ...extra },
    global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("助手右栏：写作包工作流清单", () => {
  it("有已启用工作流包时展示只读清单与创作工坊入口", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(runtime([workflowPreview()]));
    const wrapper = mountGuide();
    await flushPromises();
    expect(apiMock.writingPackRuntime).toHaveBeenCalledWith(7);
    expect(wrapper.get('[data-testid="wp-guide"]').text()).toContain("写作包清单");
    expect(wrapper.text()).toContain("悬疑三幕工作流");
    expect(wrapper.text()).toContain("开篇立约");
    expect(wrapper.text()).toContain("用一句话写清核心悬念");
    expect(wrapper.text()).toContain("线索埋设");
    expect(wrapper.text()).toContain("只读清单，不改变工序链与生成管线");
    // 链接去创作工坊（RouterLink stub 不渲染 href，但文字存在）
    expect(wrapper.text()).toContain("创作工坊");
    wrapper.unmount();
  });

  it("没有启用任何工作流包时不渲染任何东西（旧界面不变）", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(runtime([]));
    const wrapper = mountGuide();
    await flushPromises();
    expect(wrapper.find('[data-testid="wp-guide"]').exists()).toBe(false);
    expect(wrapper.text()).toBe("");
    wrapper.unmount();
  });

  it("API 失败或旧 mock 没有该方法时静默降级，不打扰助手主流程", async () => {
    apiMock.writingPackRuntime.mockRejectedValueOnce(new Error("network down"));
    const wrapper = mountGuide();
    await flushPromises();
    expect(wrapper.find('[data-testid="wp-guide"]').exists()).toBe(false);
    wrapper.unmount();

    // 模拟旧测试注入的 api 没有 writingPackRuntime 方法
    const saved = apiMock.writingPackRuntime;
    (apiMock as Record<string, unknown>).writingPackRuntime = undefined;
    const wrapper2 = mountGuide();
    await flushPromises();
    expect(wrapper2.find('[data-testid="wp-guide"]').exists()).toBe(false);
    expect(wrapper2.text()).toBe("");
    wrapper2.unmount();
    (apiMock as Record<string, unknown>).writingPackRuntime = saved;
  });

  it("collapsible：写作面板里渲染为默认收起的 details 折叠卡（只读核对清单）", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(runtime([workflowPreview()]));
    const wrapper = mountGuide(7, { collapsible: true });
    await flushPromises();
    const root = wrapper.get('[data-testid="wp-guide"]');
    expect(root.element.tagName).toBe("DETAILS");
    expect(root.classes()).toContain("wp-guide-fold");
    expect((root.element as HTMLDetailsElement).open).toBe(false);
    const summary = root.get("summary").text();
    expect(summary).toContain("写作包检查清单");
    expect(summary).toContain("1");
    expect(summary).toContain("悬疑三幕工作流");
    expect(summary).toContain("展开 / 收起");
    expect(root.text()).toContain("开篇立约");
    expect(root.text()).toContain("用一句话写清核心悬念");
    expect(root.text()).toContain("只读清单，不改变工序链与生成管线");
    wrapper.unmount();
  });

  it("collapsible：没有启用工作流包时连折叠卡摘要也不渲染", async () => {
    apiMock.writingPackRuntime.mockResolvedValue(runtime([]));
    const wrapper = mountGuide(7, { collapsible: true });
    await flushPromises();
    expect(wrapper.find("details").exists()).toBe(false);
    expect(wrapper.find('[data-testid="wp-guide"]').exists()).toBe(false);
    wrapper.unmount();
  });
});
