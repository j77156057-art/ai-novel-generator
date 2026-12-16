import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { api } from "@/api/client";
import type { AssistantPendingAction } from "@/api/types";
import AssistantGenerationCard from "@/components/AssistantGenerationCard.vue";
import { canAutoRunCreativeAction } from "@/utils/creativeExecution";

afterEach(() => vi.unstubAllGlobals());

describe("创作接管权限", () => {
  it("允许明确追加正文的生成卡", () => {
    expect(canAutoRunCreativeAction({
      kind: "invoke_generation", body: { action: "generate_next" },
    })).toBe(true);
  });

  it("允许蒸馏卡", () => {
    expect(canAutoRunCreativeAction({ kind: "distill_start" })).toBe(true);
  });

  it.each(["regenerate_segment", "delete", "unknown", undefined])(
    "不自动执行 action=%s 的生成卡",
    (action) => {
      expect(canAutoRunCreativeAction({
        kind: "invoke_generation", body: { action },
      })).toBe(false);
    },
  );

  it.each(["chapter_outline_put", "snapshot_rollback", "unknown"])(
    "不自动执行 %s 卡",
    (kind) => {
      expect(canAutoRunCreativeAction({
        kind, body: { action: "generate_next" },
      })).toBe(false);
    },
  );

  it.each(["body", "detail"] as const)(
    "%s 声明破坏性操作时阻止自动执行",
    (field) => {
      for (const kind of ["invoke_generation", "distill_start"]) {
        expect(canAutoRunCreativeAction({
          kind,
          body: { action: "generate_next" },
          [field]: { destructive: true, action: "generate_next" },
        })).toBe(false);
      }
    },
  );
});

function captureStreamRequest() {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    body: {
      getReader: () => ({ read: async () => ({ done: true }) }),
    },
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    fetchMock,
    body: () => JSON.parse(fetchMock.mock.calls[0]![1].body as string),
  };
}

describe("写作请求传递作者要求", () => {
  it("续写保留完整要求和已有模式参数", async () => {
    const { fetchMock, body } = captureStreamRequest();
    const instruction = "按第二个方案续写\n保留旧开头，不要让配角出场。";
    const controller = new AbortController();
    await api.generateStream(
      7, 3200, vi.fn(), vi.fn(), controller.signal, undefined, undefined,
      "雨夜开场", "off", true, instruction, undefined, 42,
    );
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/generate-stream");
    expect(fetchMock.mock.calls[0]![1].signal).toBe(controller.signal);
    expect(body()).toEqual({
      project_id: 7, max_chars: 3200, chapter_opening: "雨夜开场",
      foreshadow_mode: "off", fast: true, instruction, theatre_round_id: 42,
    });
  });

  it("重写保留段号和完整要求", async () => {
    const { fetchMock, body } = captureStreamRequest();
    const instruction = "只修改结尾对白\n不要改变人物身份。";
    await api.regenerateStream(
      7, 3, 2800, vi.fn(), vi.fn(), undefined, undefined, undefined,
      "manual", false, instruction,
    );
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/regenerate-stream");
    expect(body()).toEqual({
      project_id: 7, segment_no: 3, max_chars: 2800,
      foreshadow_mode: "manual", fast: false, instruction,
    });
  });

  it.each([undefined, null, "", " \n "])(
    "空要求 %s 不改变旧版请求字段",
    async (instruction) => {
      const { body, fetchMock } = captureStreamRequest();
      await api.generateStream(
        7, null, vi.fn(), vi.fn(), undefined, undefined, undefined,
        undefined, undefined, undefined, instruction,
      );
      expect(body()).not.toHaveProperty("instruction");
      expect(body().foreshadow_mode).toBe("auto");
      fetchMock.mockClear();
      await api.regenerateStream(
        7, 3, null, vi.fn(), vi.fn(), undefined, undefined, undefined,
        undefined, undefined, instruction,
      );
      expect(body()).not.toHaveProperty("instruction");
      expect(body().segment_no).toBe(3);
    },
  );

  it("未选择排演参照时不增加请求字段", async () => {
    const { body } = captureStreamRequest();
    await api.generateStream(
      7, null, vi.fn(), vi.fn(), undefined, undefined, undefined,
      undefined, undefined, undefined, undefined, undefined, null,
    );
    expect(body()).not.toHaveProperty("theatre_round_id");
  });
});

function action(body: Record<string, unknown>): AssistantPendingAction {
  return {
    kind: "invoke_generation", title: "执行已确认方案", detail: {},
    endpoint: "/api/assistant/invoke-generation", method: "POST", body,
  };
}

describe("创作约定乐观版本", () => {
  it("更新约定时发送客户端读取到的版本令牌", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({ id: 9, version: "new-version" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await api.patchStoryCard(7, 9, {
      title: "创作约定",
      fields: { "约定内容": "铜镜来历先不揭晓。" },
      expected_version: "read-version",
    });
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/projects/7/story-cards/9");
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body as string)).toEqual({
      title: "创作约定",
      fields: { "约定内容": "铜镜来历先不揭晓。" },
      expected_version: "read-version",
    });
  });
});

describe("写作卡片展示执行范围", () => {
  it("展示要求全文，展开要求不会触发生成", async () => {
    const instruction = "按第二个方案续写\n只写到主角离开客栈。";
    const wrapper = mount(AssistantGenerationCard, {
      props: { card: { action: action({ action: "generate_next", instruction }),
        state: "pending", notice: "" } },
    });
    expect(wrapper.find(".gen-instruction").text()).toBe(instruction);
    await wrapper.find("summary").trigger("click");
    expect(wrapper.emitted("open")).toBeUndefined();
    await wrapper.find("summary").trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("open")).toBeUndefined();
    await wrapper.find(".gen-card").trigger("click");
    expect(wrapper.emitted("open")).toHaveLength(1);
  });

  it("重写卡明确提示覆盖正文和人工确认", () => {
    const wrapper = mount(AssistantGenerationCard, {
      props: { card: { action: action({ action: "regenerate_segment", segment_no: 3 }),
        state: "pending", notice: "" } },
    });
    expect(wrapper.text()).toContain("将覆盖已有正文，执行前需要确认");
  });

  it("无要求的追加卡不显示空要求和覆盖警告", () => {
    const wrapper = mount(AssistantGenerationCard, {
      props: { card: { action: action({ action: "generate_next" }),
        state: "pending", notice: "" } },
    });
    expect(wrapper.find("details").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("将覆盖已有正文");
  });
});
