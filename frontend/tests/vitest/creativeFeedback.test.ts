import { describe, expect, it } from "vitest";
import { discussionDraft, feedbackLabel, generationTarget } from "@/composables/useCreativeFeedback";

describe("creative feedback", () => {
  it("pins generation feedback to the exact text version", () => {
    const target = generationTarget({ id: 7, segment_no: 3, text_version: "a".repeat(64) }, 19);
    expect(target).toEqual({
      target_key: "generation:7:" + "a".repeat(64),
      target_kind: "generation",
      segment_no: 3,
      agent_run_id: 19,
    });
  });

  it("keeps revision feedback as a discussion draft", () => {
    const text = discussionDraft({
      id: 2,
      project_id: 1,
      target_key: "run:9",
      target_kind: "plan",
      feedback: "revise",
      instruction: "让冲突更早发生",
      target_excerpt: "他们在门口相遇。",
      segment_no: null,
      agent_run_id: 9,
      chat_session_id: "s",
      created_at: null,
      revision: 1,
      preference: "",
      updated_at: null,
    });
    expect(text).toContain("只讨论这条反馈，先别改正文");
    expect(text).toContain("让冲突更早发生");
    expect(text).toContain("这条回复");
  });

  it("labels action cards separately from plans", () => {
    expect(feedbackLabel({ target_key: "card:1:0", target_kind: "action_card" })).toBe("这张方案卡");
  });
});
