import { describe, expect, it } from "vitest";

import {
  nextActiveAfterDelete,
  type ChatSession,
} from "@/views/assistantChatHistory";

/** 造一条会话：本轮只关心 id，其余字段给最小合法值。 */
function session(id: string): ChatSession {
  return { id, title: id, createdAt: 0, updatedAt: 0, turns: [] };
}

describe("删除本机会话后的落点", () => {
  const ordered = [session("a"), session("b"), session("c")];

  it("删的不是当前会话：当前会话不变", () => {
    expect(nextActiveAfterDelete(ordered, 0, "a", "b")).toBe("b");
  });

  it("删的是当前会话：落到原位置的下一条", () => {
    expect(nextActiveAfterDelete(ordered, 1, "b", "b")).toBe("c");
  });

  it("删的是最后一条：落到新的最后一条", () => {
    expect(nextActiveAfterDelete(ordered, 2, "c", "c")).toBe("b");
  });

  it("删空了：返回 null，由调用方补一条空会话", () => {
    expect(nextActiveAfterDelete([session("only")], 0, "only", "only")).toBeNull();
  });
});
