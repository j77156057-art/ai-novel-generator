import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import type { DraftContext } from "@/api/types";

/**
 * 草稿编辑器（DraftEditor.vue）的组件级测试。
 *
 * 覆盖的是「平台层」行为，不碰任何小说正文：
 * - 载入草稿 → 正文/字数/保存状态；
 * - 输入 → 1.5s 防抖自动保存；版本冲突 → 提示 + 重新载入；
 * - AI 补全 → 幽灵文本、Tab 采纳、Esc 关闭、空结果提示、单次字数上限；
 * - 幽灵文本的镜像层对齐（宽度跟随 textarea、底部留白补幽灵高度）；
 * - 实时体检 → 问题列表与「插入」；
 * - 提交 → 写正文 + 轮询校验报告。
 */

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    getDraftContext: vi.fn(),
    saveDraft: vi.fn(),
    liveCheckDraft: vi.fn(),
    submitDraft: vi.fn(),
    getDraftReview: vi.fn(),
    ghostStream: vi.fn(),
  },
}));

vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    detail: unknown;
    constructor(message: string, detail?: unknown) {
      super(message);
      this.name = "ApiError";
      this.detail = detail;
    }
  },
}));

import DraftEditor from "@/components/DraftEditor.vue";

function makeContext(overrides: Partial<DraftContext> = {}): DraftContext {
  return {
    segment_no: 1,
    chapter_no: 1,
    chapter_label: "第1章",
    outline_entry: "许砚去旧货市场找录音笔。",
    target_chars: 3000,
    characters: [],
    plotholes: [{ question: "录音笔是谁寄的？" }],
    items: [{ name: "录音笔", kind: "item" }],
    has_user_profile: false,
    has_generation: false,
    draft: {
      exists: true,
      segment_no: 1,
      text: "许砚把录音笔放在桌上。",
      word_count: 11,
      revision: 3,
      status: "draft",
      updated_at: null,
    },
    ...overrides,
  };
}

async function mountEditor(context: DraftContext = makeContext()) {
  apiMock.getDraftContext.mockResolvedValue(context);
  apiMock.liveCheckDraft.mockResolvedValue({
    segment_no: 1,
    word_count: 0,
    issues: [],
    beat: "",
    missing: [],
    note: "",
  });
  const wrapper = mount(DraftEditor, {
    props: { projectId: 32, segmentNo: 1 },
    attachTo: document.body,
  });
  await flushPromises();
  return wrapper;
}

function textarea(wrapper: Awaited<ReturnType<typeof mountEditor>>) {
  return wrapper.find('textarea[aria-label="作者手写正文"]');
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.saveDraft.mockResolvedValue({
    draft_id: 1,
    revision: 4,
    word_count: 12,
    saved_at: "2026-11-26T00:00:00Z",
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("DraftEditor 载入与自动保存", () => {
  it("载入草稿后显示正文、字数与已保存状态", async () => {
    const wrapper = await mountEditor();
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toBe(
      "许砚把录音笔放在桌上。",
    );
    expect(wrapper.find(".de-count").text()).toContain("11 字");
    expect(wrapper.find(".de-save").text()).toBe("已保存");
    wrapper.unmount();
  });

  it("输入后 1.5s 防抖保存，并带上当前 revision", async () => {
    const wrapper = await mountEditor();
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来。");
    // 防抖未到点：不保存。
    expect(apiMock.saveDraft).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1500);
    expect(apiMock.saveDraft).toHaveBeenCalledTimes(1);
    expect(apiMock.saveDraft).toHaveBeenCalledWith(32, 1, {
      text: "许砚把录音笔放在桌上，又拿起来。",
      revision: 3,
    });
    expect(wrapper.find(".de-save").text()).toBe("已保存");
    wrapper.unmount();
  });

  it("保存遇到版本冲突时提示并给出重新载入入口", async () => {
    const wrapper = await mountEditor();
    apiMock.saveDraft.mockRejectedValueOnce(new Error("草稿已在别处更新，请重新载入后再保存。"));
    vi.useFakeTimers();
    await textarea(wrapper).setValue("改过的内容");
    await vi.advanceTimersByTimeAsync(1500);
    expect(wrapper.find(".de-save").text()).toContain("草稿已在别处更新");
    expect(wrapper.text()).toContain("重新载入");
    wrapper.unmount();
  });

  it("切段时把旧段正文存到旧段号，不写进新段", async () => {
    const wrapper = await mountEditor();
    await textarea(wrapper).setValue("这是第一段的内容。");
    // 切到第 2 段：必须先按**旧段号 1** 存盘，再载入第 2 段。
    apiMock.getDraftContext.mockResolvedValue(
      makeContext({
        segment_no: 2,
        chapter_no: 2,
        chapter_label: "第2章",
        draft: {
          exists: false, segment_no: 2, text: "", word_count: 0,
          revision: 0, status: "editing", updated_at: null,
        },
      }),
    );
    await wrapper.find('input[aria-label="写第几段"]').setValue("2");
    await flushPromises();

    expect(apiMock.saveDraft).toHaveBeenCalledWith(32, 1, {
      text: "这是第一段的内容。",
      revision: 3,
    });
    // 新段是空的，旧段正文没有串过来。
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toBe("");
    wrapper.unmount();
  });

  it("切段时清掉上一段的幽灵文本与体检结果", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
      },
    );
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();
    expect(wrapper.find(".de-ghost").exists()).toBe(true);

    apiMock.getDraftContext.mockResolvedValue(
      makeContext({
        segment_no: 2,
        draft: {
          exists: false, segment_no: 2, text: "", word_count: 0,
          revision: 0, status: "editing", updated_at: null,
        },
      }),
    );
    await wrapper.find('input[aria-label="写第几段"]').setValue("2");
    await flushPromises();

    expect(wrapper.find(".de-ghost").exists()).toBe(false);
    wrapper.unmount();
  });

  it("提交前保存失败时不再发提交请求，并说明是保存失败", async () => {
    const wrapper = await mountEditor();
    apiMock.saveDraft.mockRejectedValueOnce(new Error("草稿已在别处更新，请重新载入后再保存。"));
    await textarea(wrapper).setValue("改过的内容");
    await wrapper.find(".de-foot .btn.primary").trigger("click");
    await flushPromises();

    expect(apiMock.submitDraft).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("提交前保存失败");
    wrapper.unmount();
  });
});

describe("DraftEditor AI 补全", () => {
  it("停笔 1.2s 后自动补全（默认开启）", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
      },
    );
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。");
    // 停笔未到点：不请求。
    expect(apiMock.ghostStream).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2500);
    await flushPromises();
    expect(apiMock.ghostStream).toHaveBeenCalledTimes(1);
    expect(wrapper.find(".de-ghost").text()).toBe("他推开门。");
    wrapper.unmount();
  });

  it("关掉自动补全后停笔不再请求", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockResolvedValue(undefined);
    await wrapper.find('input[aria-label="停笔后自动补全"]').setValue(false);
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。");
    await vi.advanceTimersByTimeAsync(5000);
    expect(apiMock.ghostStream).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("正文太短时不自动补全（模型只能瞎编）", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockResolvedValue(undefined);
    vi.useFakeTimers();
    await textarea(wrapper).setValue("一个");
    await vi.advanceTimersByTimeAsync(5000);
    expect(apiMock.ghostStream).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("采纳后不会自动接着补全（防止一路自动写下去）", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
      },
    );
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。");
    await vi.advanceTimersByTimeAsync(2500);
    await flushPromises();
    expect(apiMock.ghostStream).toHaveBeenCalledTimes(1);

    await textarea(wrapper).trigger("keydown", { key: "Tab" });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(5000);
    // 采纳本身不触发第二次请求。
    expect(apiMock.ghostStream).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("自动补全期间显示「正在补全」状态", async () => {
    const wrapper = await mountEditor();
    let release: (() => void) | undefined;
    apiMock.ghostStream.mockImplementation(
      () => new Promise<void>((resolve) => { release = () => resolve(); }),
    );
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。");
    await vi.advanceTimersByTimeAsync(1200);
    await flushPromises();

    expect(wrapper.find(".de-thinking").exists()).toBe(true);
    expect(wrapper.text()).toContain("正在补全");
    release?.();
    await flushPromises();
    expect(wrapper.find(".de-thinking").exists()).toBe(false);
    wrapper.unmount();
  });

  it("继续打字会取消在途的补全请求，且不报错", async () => {
    const wrapper = await mountEditor();
    let captured: AbortSignal | undefined;
    apiMock.ghostStream.mockImplementation(
      (_p: number, _s: number, _b: unknown, _d: unknown, _done: unknown, signal?: AbortSignal) => {
        captured = signal;
        return new Promise<void>((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            const err = new Error("aborted");
            err.name = "AbortError";
            reject(err);
          });
        });
      },
    );
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。");
    await vi.advanceTimersByTimeAsync(1200);
    await flushPromises();
    expect(captured?.aborted).toBe(false);

    await textarea(wrapper).setValue("许砚把录音笔放在桌上，又拿起来看了看，最后还是放下了。他叹了口气。");
    await flushPromises();
    expect(captured?.aborted).toBe(true);
    // 取消不是错误：不显示失败提示。
    expect(wrapper.text()).not.toContain("补全失败");
    wrapper.unmount();
  });

  it("Esc 关闭幽灵文本时阻止冒泡，不会连带关掉写作面板", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
      },
    );
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();

    // 模拟写作面板挂在 window 上的 Esc 监听。
    const panelEsc = vi.fn();
    window.addEventListener("keydown", panelEsc);
    try {
      const ev = new KeyboardEvent("keydown", {
        key: "Escape", bubbles: true, cancelable: true,
      });
      (textarea(wrapper).element as HTMLTextAreaElement).dispatchEvent(ev);
      await flushPromises();
      expect(wrapper.find(".de-ghost").exists()).toBe(false);
      expect(panelEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener("keydown", panelEsc);
    }
    wrapper.unmount();
  });

  it("作者敲了回车再等补全时，幽灵文本仍紧贴最后一句（不另起一段）", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "这屋里少了一样东西。", profile_used: { kind: "ai" } });
      },
    );
    // 末尾带换行：模拟作者敲了回车再等补全。
    await textarea(wrapper).setValue("许砚把录音笔放在桌上。\n然后\n");
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();

    // 幽灵必须插在「然后」之后、换行之前，而不是跑到新行去。
    const mirror = wrapper.find(".de-mirror").element as HTMLElement;
    const spans = Array.from(mirror.querySelectorAll("span"));
    const ghostIndex = spans.findIndex((s) => s.classList.contains("de-ghost"));
    expect(ghostIndex).toBeGreaterThan(0);
    // 幽灵前一段文本必须以「然后」结尾（不含换行）。
    expect(spans[ghostIndex - 1].textContent).toBe("许砚把录音笔放在桌上。\n然后");
    // 幽灵后一段是剩下的换行。
    expect(spans[ghostIndex + 1]?.textContent).toBe("\n");
    wrapper.unmount();
  });

  it("采纳时补全插在最后一句之后，而不是文本最末尾", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "这屋里少了一样东西。", profile_used: { kind: "ai" } });
      },
    );
    await textarea(wrapper).setValue("许砚把录音笔放在桌上。\n然后\n");
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();

    await textarea(wrapper).trigger("keydown", { key: "Tab" });
    await flushPromises();
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toBe(
      "许砚把录音笔放在桌上。\n然后这屋里少了一样东西。\n",
    );
    wrapper.unmount();
  });

  it("流式返回的幽灵文本显示在镜像层，Tab 采纳后并入正文", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _body: unknown, onDelta: (t: string) => void, onDone: (m: unknown) => void) => {
        onDelta("他推开门，");
        onDelta("屋里没有人。");
        onDone({ ghost: "他推开门，屋里没有人。", profile_used: { kind: "ai" } });
      },
    );

    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();
    expect(wrapper.find(".de-ghost").text()).toBe("他推开门，屋里没有人。");

    await textarea(wrapper).trigger("keydown", { key: "Tab" });
    await flushPromises();
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toBe(
      "许砚把录音笔放在桌上。他推开门，屋里没有人。",
    );
    expect(wrapper.find(".de-ghost").exists()).toBe(false);
    wrapper.unmount();
  });

  it("Esc 关闭幽灵文本，不写入正文", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
      },
    );
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();
    expect(wrapper.find(".de-ghost").exists()).toBe(true);

    await textarea(wrapper).trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(wrapper.find(".de-ghost").exists()).toBe(false);
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toBe(
      "许砚把录音笔放在桌上。",
    );
    wrapper.unmount();
  });

  it("模型返回空补全时给出可重试提示", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockImplementation(
      async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
        onDone({ ghost: "", profile_used: { kind: "ai" } });
      },
    );
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("这次没补出内容");
    wrapper.unmount();
  });

  it("单次字数默认 60，改成 30 后请求带上 max_chars=30", async () => {
    const wrapper = await mountEditor();
    apiMock.ghostStream.mockResolvedValue(undefined);
    const select = wrapper.find('select[aria-label="单次补全字数"]');
    expect((select.element as HTMLSelectElement).value).toBe("60");

    await select.setValue("30");
    await wrapper.find(".de-head .link-btn").trigger("click");
    await flushPromises();
    expect(apiMock.ghostStream).toHaveBeenCalledTimes(1);
    const body = apiMock.ghostStream.mock.calls[0][2] as { max_chars: number };
    expect(body.max_chars).toBe(30);
    wrapper.unmount();
  });
});

describe("DraftEditor 幽灵文本对齐", () => {
  it("镜像层宽度跟随 textarea 的内容宽度（滚动条不占位）", async () => {
    const wrapper = await mountEditor();
    const input = textarea(wrapper).element as HTMLTextAreaElement;
    Object.defineProperty(input, "clientWidth", { value: 505, configurable: true });

    await textarea(wrapper).trigger("scroll");
    const mirror = wrapper.find(".de-mirror").element as HTMLElement;
    expect(mirror.style.width).toBe("505px");
    wrapper.unmount();
  });

  it("幽灵文本高度补成 textarea 的底部留白，滚到底也能看全", async () => {
    const wrapper = await mountEditor();
    const original = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const height = this.classList?.contains("de-ghost") ? 60 : 0;
      return {
        x: 0, y: 0, top: 0, left: 0, right: 0, bottom: height,
        width: 0, height, toJSON: () => ({}),
      } as DOMRect;
    };
    try {
      apiMock.ghostStream.mockImplementation(
        async (_p: number, _s: number, _b: unknown, _d: unknown, onDone: (m: unknown) => void) => {
          onDone({ ghost: "他推开门。", profile_used: { kind: "ai" } });
        },
      );

      await wrapper.find(".de-head .link-btn").trigger("click");
      await flushPromises();
      await flushPromises();

      const input = textarea(wrapper).element as HTMLTextAreaElement;
      // 12px 基础内边距 + 60px 幽灵高度。
      expect(input.style.paddingBottom).toBe("72px");
    } finally {
      Element.prototype.getBoundingClientRect = original;
    }
    wrapper.unmount();
  });
});

describe("DraftEditor 实时体检与提交", () => {
  it("实时检查的问题可一键插入正文", async () => {
    const wrapper = await mountEditor();
    apiMock.liveCheckDraft.mockResolvedValue({
      segment_no: 1,
      word_count: 11,
      issues: [
        {
          kind: "missing_character",
          severity: "warn",
          message: "本章还没出现：罗建平",
          insert_text: "罗建平在门口喊了一声。",
        },
      ],
      beat: "许砚去旧货市场。",
      missing: ["罗建平"],
      note: "规则检查",
    });
    // 实时检查是 800ms 防抖，必须推进定时器才会真正发出请求。
    vi.useFakeTimers();
    await textarea(wrapper).setValue("许砚把录音笔放在桌上。");
    await vi.advanceTimersByTimeAsync(800);
    await flushPromises();

    expect(wrapper.text()).toContain("本章还没出现：罗建平");
    const insert = wrapper
      .findAll(".de-card .link-btn")
      .find((b) => b.text() === "插入");
    expect(insert).toBeTruthy();
    await insert!.trigger("click");
    await flushPromises();
    expect((textarea(wrapper).element as HTMLTextAreaElement).value).toContain(
      "罗建平在门口喊了一声。",
    );
    wrapper.unmount();
  });

  it("提交后通知父组件并轮询校验报告", async () => {
    const wrapper = await mountEditor();
    apiMock.submitDraft.mockResolvedValue({
      generation_id: 9,
      segment_no: 1,
      review_id: 77,
      status: "queued",
    });
    apiMock.getDraftReview.mockResolvedValue({
      id: 77,
      status: "done",
      verdict: "pass",
      model_participated: true,
      report: { note: "规则与模型都没发现问题。", issues: [] },
      created_at: null,
    });

    await wrapper.find(".de-foot .btn.primary").trigger("click");
    await flushPromises();

    expect(apiMock.submitDraft).toHaveBeenCalledWith(32, 1, {
      text: "许砚把录音笔放在桌上。",
      revision: 3,
    });
    expect(wrapper.emitted("updated")?.[0]).toEqual([{ segment_no: 1 }]);
    expect(wrapper.text()).toContain("提交校验");
    expect(wrapper.text()).toContain("通过");
    wrapper.unmount();
  });
});
