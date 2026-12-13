import { describe, expect, it } from "vitest";

import {
  collapseRepeatedBlocks,
  nextActiveAfterDelete,
  type ChatSession,
  type StoredTurn,
} from "@/views/assistantChatHistory";

/** 造一条会话：本轮只关心 id，其余字段给最小合法值。 */
function session(id: string): ChatSession {
  return { id, title: id, createdAt: 0, updatedAt: 0, turns: [] };
}

/** 造一条落盘轮次：文字按角色放在各自字段里。 */
function stored(role: "user" | "assistant", text: string): StoredTurn {
  return {
    role,
    text: role === "user" ? text : "",
    answer: role === "assistant" ? text : "",
    error: null,
    confidence: 0,
    agentRunId: 0,
  };
}

describe("历史恢复 · 合并紧邻重复块", () => {
  it("本地 + 服务端双回放造成的问答重复被收成一份", () => {
    const list = [
      stored("user", "问"),
      stored("assistant", "答"),
      stored("user", "问"),
      stored("assistant", "答"),
    ];
    expect(collapseRepeatedBlocks(list)).toHaveLength(2);
  });

  it("连续刷新造成的多份重复也能一次收干净", () => {
    const list = [
      stored("user", "问"),
      stored("assistant", "答"),
      stored("user", "问"),
      stored("assistant", "答"),
      stored("user", "问"),
      stored("assistant", "答"),
    ];
    expect(collapseRepeatedBlocks(list)).toHaveLength(2);
  });

  it("用户连发同一条短消息不合并（块里没有助手消息）", () => {
    const list = [stored("user", "继续"), stored("user", "继续")];
    expect(collapseRepeatedBlocks(list)).toHaveLength(2);
  });

  it("同一句助手正文紧邻重复只留一条", () => {
    const list = [stored("assistant", "答"), stored("assistant", "答")];
    expect(collapseRepeatedBlocks(list)).toHaveLength(1);
  });

  it("不相邻的相同问答不合并", () => {
    const list = [
      stored("user", "问一"),
      stored("assistant", "答一"),
      stored("user", "问二"),
      stored("assistant", "答二"),
      stored("user", "问一"),
      stored("assistant", "答一"),
    ];
    expect(collapseRepeatedBlocks(list)).toHaveLength(6);
  });
});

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
