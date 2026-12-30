/**
 * Round64：深画像完成后要通知父组件刷新书级计数。
 *
 * 为什么单独测：R63 真实服务点验发现「lite 0 · deep 2」更新了，但
 * 「参考书 1 份（其中深度 1 份）」停在 1，直到手动点「刷新状态」。
 * 这里锁死：只有「运行中 → 终态」才 emit 一次，运行中轮询不 emit。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

vi.mock("@/api/client", () => ({
  api: {
    characterMap: vi.fn(),
    characterDeepStatus: vi.fn(),
    startCharacterDeep: vi.fn(),
    saveCharacterMap: vi.fn(),
  },
}));

import { api } from "@/api/client";
import StyleCharacterPanel from "@/components/StyleCharacterPanel.vue";

const mocked = api as unknown as {
  characterMap: ReturnType<typeof vi.fn>;
  characterDeepStatus: ReturnType<typeof vi.fn>;
};

function deepStatus(status: string) {
  return {
    profiles: { lite: 0, deep: 1 },
    job: {
      id: 7,
      project_id: 51,
      kind: "character_deep",
      novel_id: 10,
      tier: "deep",
      status,
      stage: "程霜: reduce",
      progress_current: 1,
      progress_total: 2,
      n_chapters: 1,
      rule_count: 0,
      rejected: 0,
      error: null,
      created_at: null,
      started_at: null,
      finished_at: null,
      progress_at: null,
      expected_minutes: 2,
      elapsed_minutes: null,
      health: null,
      health_note: null,
    },
  };
}

describe("StyleCharacterPanel · 深画像完成后刷新书级计数", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mocked.characterMap.mockResolvedValue({
      mapping: {},
      project_characters: [],
      reference_characters: [],
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  it("running 轮询到 success 时 emit books-changed 一次", async () => {
    mocked.characterDeepStatus
      .mockResolvedValueOnce(deepStatus("running"))
      .mockResolvedValueOnce(deepStatus("success"));
    const wrapper = mount(StyleCharacterPanel, {
      props: { projectId: 51, books: [] },
    });
    await flushPromises();
    expect(wrapper.emitted("books-changed")).toBeUndefined();

    await vi.advanceTimersByTimeAsync(4000);
    await flushPromises();

    expect(wrapper.emitted("books-changed")).toHaveLength(1);
    // 轮询在终态停止：再等一轮不会重复 emit，也不会再发请求。
    await vi.advanceTimersByTimeAsync(8000);
    await flushPromises();
    expect(mocked.characterDeepStatus).toHaveBeenCalledTimes(2);
    expect(wrapper.emitted("books-changed")).toHaveLength(1);
    wrapper.unmount();
  });

  it("一直 running 时不 emit", async () => {
    mocked.characterDeepStatus.mockResolvedValue(deepStatus("running"));
    const wrapper = mount(StyleCharacterPanel, {
      props: { projectId: 51, books: [] },
    });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(12000);
    await flushPromises();
    expect(wrapper.emitted("books-changed")).toBeUndefined();
    wrapper.unmount();
  });
});
