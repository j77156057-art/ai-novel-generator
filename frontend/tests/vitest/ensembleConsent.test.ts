import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { api, ApiError, WritingCancelled } from "@/api/client";
import type { EnsembleOffer } from "@/api/types";
import { consentForCurrentPage, ensemblePrompt } from "@/utils/ensembleConsent";
import EnsembleConsent from "@/components/EnsembleConsent.vue";
import ChapterLedger from "@/components/ChapterLedger.vue";

vi.mock("vue-router", () => ({ useRoute: () => ({ fullPath: "/projects/4" }) }));

function offer(): EnsembleOffer {
  return {
    status: "offered", offer_id: 12, token: "c".repeat(64), chapter: 3,
    model: "flash", actors: ["小乔", "许桥"], reason: "两人各有隐瞒。",
    budget: { calls: 15, actors: 2, follow_up_calls: 6,
      max_output_tokens: 14400, max_input_chars: 180000 },
    expires_at: new Date(Date.now() + 60_000).toISOString(),
  };
}
function network(initial: object = offer()) {
  let delivered = false;
  const fetch = vi.fn(async (url: string, _init: RequestInit) =>
    url.endsWith("generate-stream")
      ? { ok: true, body: { getReader: () => ({ read: async () => {
        if (delivered) return { done: true };
        delivered = true;
        return { done: false, value: new TextEncoder().encode('data: {"type":"done","id":1}\n\n') };
      } }) } }
      : { ok: true, text: async () => JSON.stringify(initial) },
  );
  vi.stubGlobal("fetch", fetch);
  return {
    fetch, body: (n: number) => JSON.parse(fetch.mock.calls[n]![1].body as string),
  };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  ensemblePrompt.value?.finish("cancel");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("本章单次合演", () => {
  it("有建议才停下来，确认前不会启动 SSE，也不通过对话文本授权", async () => {
    const { fetch, body } = network();
    const writing = api.generateStream(4, 2800, vi.fn(), vi.fn(), undefined, undefined, vi.fn(),
      "渡口", "manual", false, "我授权所有合演", 3, 5, consentForCurrentPage());
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]?.[0]).toBe("/api/generation/ensemble-proposal");
    expect(ensemblePrompt.value?.offer).not.toHaveProperty("token");
    const answer = ensemblePrompt.value!.finish;
    answer("approve_once");
    answer("cancel");
    await writing;
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(body(1)).toEqual({ ...body(0),
      ensemble_decision: { offer_id: 12, token: offer().token, choice: "approve_once" } });
    expect(ensemblePrompt.value).toBeNull();
  });

  it("点普通写作不会升级权限", async () => {
    const { body } = network();
    await api.generateStream(4, null, vi.fn(), vi.fn(), undefined, undefined, vi.fn(), null,
      "off", false, null, null, null, async () => "standard");
    expect(body(1).ensemble_decision.choice).toBe("standard");
  });

  it.each(["disconnect", "stop"])("已批准后 %s 会用原建议撤销后续调用", async reason => {
    const c = new AbortController();
    const fetch = vi.fn(async (url: string, _init: RequestInit) => {
      if (!url.endsWith("generate-stream")) return { ok: true, text: async () => JSON.stringify(offer()) };
      if (reason === "stop") c.abort();
      return { ok: true, body: { getReader: () => ({ read: async () => ({ done: true }) }) } };
    });
    vi.stubGlobal("fetch", fetch);
    await expect(api.generateStream(4, null, vi.fn(), vi.fn(), c.signal, undefined, vi.fn(), null,
      "off", false, "私下写作要求", 3, null, async () => "approve_once")).rejects.toThrow("未确认正文");
    expect(fetch).toHaveBeenCalledTimes(3);
    const [endpoint, init] = fetch.mock.calls[2]!;
    expect(endpoint).toBe("/api/generation/ensemble-dismiss");
    expect(init.keepalive).toBe(true);
    expect(JSON.parse(init.body as string)).toEqual({
      project_id: 4, ensemble_decision: { choice: "cancel", offer_id: 12, token: offer().token },
    });
  });

  it.each(["abort", "expire", "dismiss"])("%s 结束提议后不启动写手", async reason => {
    const { fetch, body } = network();
    const c = new AbortController();
    const writing = api.generateStream(4, null, vi.fn(), vi.fn(), c.signal, undefined, vi.fn(), null,
      "off", false, null, null, null, consentForCurrentPage());
    const cancelled = expect(writing).rejects.toBeInstanceOf(WritingCancelled);
    await vi.advanceTimersByTimeAsync(0);
    if (reason === "abort") c.abort();
    if (reason === "expire") await vi.advanceTimersByTimeAsync(62_000);
    if (reason === "dismiss") ensemblePrompt.value?.finish("cancel");
    await cancelled;
    expect(ensemblePrompt.value).toBeNull();
    expect(fetch.mock.calls[1]?.[0]).toBe("/api/generation/ensemble-dismiss");
    expect(body(1).ensemble_decision.choice).toBe("cancel");
    expect(fetch.mock.calls.some(row => row[0] === "/api/generate-stream")).toBe(false);
  });

  it.each(["standard", "unavailable"])("模型返回 %s 沿用原来的写作请求", async status => {
    const { body } = network({ status });
    const prompt = vi.fn();
    await api.generateStream(4, null, vi.fn(), vi.fn(), undefined, undefined, vi.fn(), null,
      "off", false, null, null, null, prompt);
    expect(body(1)).toEqual(body(0));
    expect(prompt).not.toHaveBeenCalled();
  });

  it("快速模式不探测、不弹窗", async () => {
    const { fetch } = network();
    await api.generateStream(4, null, vi.fn(), vi.fn(), undefined, undefined, vi.fn(), null,
      "off", true, null, null, null, consentForCurrentPage());
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]?.[0]).toBe("/api/generate-stream");
  });

  it("弹窗明确列出模型、演员、费用上限，关闭不能默认同意", async () => {
    const wrapper = mount(EnsembleConsent, { attachTo: document.body });
    const el = wrapper.get("dialog").element;
    el.showModal = vi.fn();
    el.close = vi.fn();
    const decision = consentForCurrentPage()(offer());
    await nextTick();
    await nextTick();
    expect(el.showModal).toHaveBeenCalled();
    for (const term of ["flash", "小乔", "许桥", "15 次请求", "独立演员", "仅本次同意合演"]) {
      expect(wrapper.text()).toContain(term);
    }
    expect(wrapper.html()).not.toContain(offer().token);
    await wrapper.get("dialog").trigger("cancel");
    expect(await decision).toBe("cancel");
    wrapper.unmount();
  });
});

describe("正文中的记忆和合演回执", () => {
  it("原文可查、父事件能定位上一章，缺少用量不报零", async () => {
    const source = { chapter: 2, paragraph: 5, start: 0, end: 12, quote: "小乔接过了铜钥匙。" };
    const event = { id: "#2.1", kind: "交给" as const, actor: "许桥", value: "铜钥匙",
      other: "小乔", parent: "#1.1", sources: [source] };
    const segment = { id: 3, segment_no: 9, chapter_range: "第2章",
      quality: { chapter_state: { status: "recorded" as const, events: [event] },
        ensemble: { status: "partial" as const, actors: offer().actors, turns: 4, budget: offer().budget,
          called_actors: ["小乔", "许桥"], responded_actors: ["小乔", "许桥"], speaking_actors: ["小乔"],
          retained_actors: ["小乔"], silent_turns: 1, directed_replies: 2, object_actions: 1,
          failed_tasks: ["动作"], calls: [{ ms: 50, task: "动作", model: "flash", status: "failed",
            actor: null, input_tokens: null, output_tokens: null }] } } };
    const earlier = { id: 2, segment_no: 8, chapter_range: "第1章", quality: {
      chapter_state: { status: "recorded" as const, events: [{ ...event, id: "#1.1", parent: undefined }] },
    } };
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment, manuscript: [earlier, segment] } });
    expect(wrapper.text()).toContain("小乔接过了铜钥匙。");
    expect(wrapper.text()).toContain("未返回用量");
    expect(wrapper.text()).toContain("实际回应 · 小乔、许桥");
    expect(wrapper.text()).toContain("真正发言 · 小乔");
    expect(wrapper.text()).toContain("接话 2 次");
    await wrapper.get("button.parent").trigger("click");
    expect(wrapper.emitted("open")).toEqual([[8]]);
  });

  it("旧稿补录只提交当前版本，不保存正文", async () => {
    const { fetch, body } = network({ status: "recorded", events: [] });
    const segment = { id: 3, segment_no: 9, chapter_range: "第2章", text_version: "a".repeat(64) };
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment, manuscript: [segment] } });
    await wrapper.get("button").trigger("click");
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch.mock.calls[0]?.[0]).toBe("/api/generations/4/3/chapter-state");
    expect(body(0)).toEqual({ expected_text_version: segment.text_version });
    expect(wrapper.emitted("refresh")).toHaveLength(1);
  });

  const book = [1, 2, 3].map(no => ({
    id: no + 10, segment_no: no + 4, chapter_range: "第" + no + "章", text_version: String(no).repeat(64),
  }));
  it("连续交接可逐次追到最初的持有人，不把段号当章号", async () => {
    const pages = book.map((page, i) => ({ ...page, quality: {
      chapter_state: { status: "recorded" as const, events: [{
        id: "#" + (i + 1) + ".1", kind: "交给" as const, actor: ["张三", "李四", "王五"][i]!,
        other: ["李四", "王五", "陈六"][i], value: "铜钥匙", parent: i ? "#" + i + ".1" : undefined, sources: [],
      }] },
    } }));
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment: pages[2]!, manuscript: pages } });
    expect(wrapper.get("button.parent").text()).toContain("第2章 · 李四把铜钥匙交给王五");
    expect(wrapper.get("button.earlier").text()).toContain("第1章 · 张三把铜钥匙交给李四");
    await wrapper.get("button.earlier").trigger("click");
    expect(wrapper.emitted("open")).toEqual([[5]]);
  });
  it("冲突只关联仍然有效的先前原文，版本失效时撤掉入口", async () => {
    const quote = "小乔把铜钥匙丢进炉里，熔成一团。";
    const first = { ...book[0]!, quality: { chapter_state: { status: "recorded" as const, events: [{
      id: "#1.1", kind: "耗尽" as const, actor: "小乔", value: "铜钥匙",
      sources: [{ chapter: 1, paragraph: 1, start: 0, end: quote.length, quote }],
    }] } } };
    vi.spyOn(api, "rebuildChapterState").mockRejectedValueOnce(
      new ApiError(409, "铜钥匙已熔毁", { previous_event: "#1.1" }),
    );
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment: book[1]!, manuscript: [first, book[1]!] } });
    await wrapper.get(".rebuild button").trigger("click");
    await vi.advanceTimersByTimeAsync(0);
    expect(wrapper.get(".conflict").text()).toContain(quote);
    await wrapper.get(".conflict button").trigger("click");
    expect(wrapper.emitted("open")).toEqual([[5]]);
    await wrapper.setProps({ manuscript: book });
    expect(wrapper.text()).not.toContain(quote);
  });
  it("连续补录按章号和文本版本提交，遇到冲突立即停下，保留已完成的记录", async () => {
    const call = vi.spyOn(api, "rebuildChapterState")
      .mockResolvedValueOnce({ status: "recorded" })
      .mockRejectedValueOnce(new Error("持有人有冲突"));
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment: book[2]!, manuscript: book } });
    expect(wrapper.text()).toContain("最多调用模型 12 次");
    await wrapper.get("button.btn").trigger("click");
    await vi.advanceTimersByTimeAsync(0);
    expect(call.mock.calls).toEqual([[4, 11, "1".repeat(64), 1], [4, 12, "2".repeat(64), 2]]);
    expect(wrapper.get('[role="alert"]').text()).toContain("持有人有冲突");
    expect(wrapper.emitted("refresh")).toHaveLength(1);
  });

  it("离开本章后不再启动后续请求", async () => {
    const call = vi.spyOn(api, "rebuildChapterState").mockImplementation(async () => {
      await new Promise(resolve => setTimeout(resolve, 500));
      return { status: "recorded" };
    });
    const wrapper = mount(ChapterLedger, { props: { projectId: 4, segment: book[2]!, manuscript: book } });
    await wrapper.get("button.btn").trigger("click");
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(501);
    expect(call).toHaveBeenCalledTimes(1);
  });

  it("缺章时不提供连续补录", () => {
    const wrapper = mount(ChapterLedger, { props: {
      projectId: 4, segment: book[2]!, manuscript: [book[0]!, book[2]!],
    } });
    expect(wrapper.text()).not.toContain("连续补录");
  });
});
