import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick, ref } from "vue";
import CreativeFeedbackPanel from "@/components/CreativeFeedbackPanel.vue";
import { creativeFeedbackKey, useCreativeFeedback } from "@/composables/useCreativeFeedback";
import { api } from "@/api/client";
import type { CreativeFeedbackOut } from "@/api/types";

function item(): CreativeFeedbackOut {
  return {
    id: 3,
    project_id: 1,
    target_key: "run:8",
    target_kind: "plan",
    feedback: "revise",
    instruction: "让冲突更早发生",
    target_excerpt: "他们在门口相遇。",
    segment_no: null,
    agent_run_id: 8,
    chat_session_id: "session-a",
    created_at: null,
    revision: 1,
    preference: "",
    updated_at: null,
  };
}

function store(saved = item()) {
  const byTarget = ref<Record<string, CreativeFeedbackOut>>({ [saved.target_key]: saved });
  return {
    byTarget,
    session: () => "session-a",
    discuss: vi.fn(() => "已拟好讨论稿，确认后再发送。"),
    record: vi.fn(async (_target, _revision, feedback, instruction) => {
      const next = { ...saved, feedback, instruction, revision: saved.revision + 1 };
      byTarget.value[next.target_key] = next;
      return next;
    }),
    setPreference: vi.fn(async (_id, _revision, preference) => {
      const next = { ...saved, preference, revision: saved.revision + 1 };
      byTarget.value[next.target_key] = next;
    }),
    load: vi.fn(),
  };
}

describe("CreativeFeedbackPanel", () => {
  it("偏好版本不变时仍刷新候选采纳与撤销记录", async () => {
    const saved = {...item(), preference: "少写内心独白"};
    const decisions = {applied: 1, discarded: 0, undone: 0};
    const mock = vi.spyOn(api, "listCreativeFeedback")
      .mockResolvedValueOnce({project_id:1, count:1, before_id:null, items:[{...saved, decisions}]})
      .mockResolvedValueOnce({project_id:1, count:1, before_id:null, items:[{...saved,
        decisions: {applied: 0, discarded: 0, undone: 1}}]});
    try {
      const feedbackStore = useCreativeFeedback(1, () => "s", () => "");
      await feedbackStore.load();
      expect(feedbackStore.history.value[0].decisions?.applied).toBe(1);
      await feedbackStore.load();
      expect(feedbackStore.history.value[0].decisions).toEqual({applied: 0, discarded: 0, undone: 1});
    } finally { mock.mockRestore(); }
  });
  it("历史反馈仍可改意见并单独确认偏好", async () => {
    const feedbackStore = store();
    const wrapper = mount(CreativeFeedbackPanel, {
      props: { target: item(), history: true },
      global: { provide: { [creativeFeedbackKey as symbol]: feedbackStore } },
    });
    await wrapper.get('button[aria-pressed="false"]').trigger("click");
    expect(wrapper.text()).toContain("仅记录这次意见");
    await wrapper.get("textarea").setValue("冲突要更早");
    await wrapper.get("button.primary").trigger("click");
    expect(feedbackStore.record).toHaveBeenCalled();

    await nextTick();
    await wrapper.findAll("button").find((b) => b.text() === "设为本书偏好")!.trigger("click");
    expect(wrapper.text()).toContain("确认后用于后续讨论、续写和重写");
    expect(feedbackStore.setPreference).not.toHaveBeenCalled();
    await wrapper.get("textarea").setValue("用对白制造冲突");
    await wrapper.get("button.primary").trigger("click");
    expect(feedbackStore.setPreference).toHaveBeenCalledWith(3, 2, "用对白制造冲突");
  });

  it("继续讨论只调用草稿回填，不自动发送", async () => {
    const feedbackStore = store();
    const wrapper = mount(CreativeFeedbackPanel, {
      props: { target: item(), history: true },
      global: { provide: { [creativeFeedbackKey as symbol]: feedbackStore } },
    });
    const buttons = wrapper.findAll("button");
    await buttons.find((button) => button.text() === "继续讨论")!.trigger("click");
    expect(feedbackStore.discuss).toHaveBeenCalledOnce();
  });
});
