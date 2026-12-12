import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import AssistantContextPanel from "@/components/AssistantContextPanel.vue";

const baseProps = {
  open: false,
  projectId: 6,
  // 跳过 WorkflowStrip：它挂载时会请求接口，本用例只测右栏布局与子 Agent 渲染。
  badId: true,
  projectTitle: "本群禁止飞升",
  projectMeta: "都市",
  bookSegments: 64,
  bookChars: 100000,
  chapterCount: 0,
  isShortWork: false,
  bibleCharacters: 0,
  bibleRelations: 0,
  chips: [],
  evidence: [],
  memories: [],
  models: [],
  writtenChapters: 0,
  latestWrittenChapter: null,
};

describe("AssistantContextPanel · 右栏子 Agent", () => {
  it("没有调用时显示空状态", () => {
    const wrapper = mount(AssistantContextPanel, {
      props: { ...baseProps, subAgents: [] },
    });

    expect(wrapper.text()).toContain("子 Agent");
    expect(wrapper.text()).toContain("还没有启动子 Agent");
    expect(wrapper.find(".agent-bubble").exists()).toBe(false);
  });

  it("渲染每个子 Agent 的名称/状态/参数/结果/回答摘要", () => {
    const wrapper = mount(AssistantContextPanel, {
      props: {
        ...baseProps,
        subAgents: [{
          key: "t1:1",
          name: "get_lens_archive",
          status: "ok",
          latency: 12,
          args: '{"status":"active"}',
          result: '{"count":4}',
          answer: "镜头档案里有 4 个 active 镜头",
        }],
      },
    });

    const text = wrapper.text();
    expect(text).toContain("get_lens_archive");
    expect(text).toContain("ok · 12ms");
    expect(text).toContain('{"status":"active"}');
    expect(text).toContain('{"count":4}');
    expect(text).toContain("镜头档案里有 4 个 active 镜头");
    expect(wrapper.findAll(".agent-bubble")).toHaveLength(1);
  });

  it("点关闭会向页面抛出 close", async () => {
    const wrapper = mount(AssistantContextPanel, {
      props: { ...baseProps, subAgents: [] },
    });

    await wrapper.find(".ctx-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });
});
