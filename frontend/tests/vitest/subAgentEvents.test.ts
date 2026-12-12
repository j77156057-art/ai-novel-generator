import { describe, expect, it } from "vitest";
import {
  buildHistorySubAgentEvents,
  buildSubAgentEvents,
  mergeSubAgentEvents,
  SUB_AGENT_ARGS_MAX_CHARS,
  SUB_AGENT_RESULT_MAX_CHARS,
} from "@/utils/subAgentEvents";

describe("buildSubAgentEvents · 右栏子 Agent", () => {
  it("按轮次摊平工具调用，最新一轮排在最前", () => {
    const events = buildSubAgentEvents([
      {
        key: "t1",
        answer: "第一轮回答",
        toolTrace: [{
          seq: 1,
          name: "search_novel_chunks",
          arguments: '{"query":"雨夜"}',
          status: "ok",
          latency_ms: 12,
        }],
        toolResults: { search_novel_chunks: { count: 2 } },
      },
      {
        key: "t2",
        answer: "第二  轮回答",
        toolTrace: [{
          seq: 1,
          name: "get_lens_archive",
          arguments: "{}",
          status: "error",
          latency_ms: 3,
        }],
        toolResults: {},
      },
    ]);

    expect(events.map((item) => item.key)).toEqual(["t2:1", "t1:1"]);
    expect(events[0].status).toBe("error");
    expect(events[0].result).toBe("");
    // 回答里的连续空白会被压成单空格。
    expect(events[0].answer).toBe("第二 轮回答");
    expect(events[1].result).toBe('{"count":2}');
    expect(events[1].latency).toBe(12);
  });

  it("没有工具轨迹的轮次不产生事件", () => {
    const events = buildSubAgentEvents([
      { key: "plain", answer: "直接回答" },
      { key: "empty", toolTrace: [] },
    ]);
    expect(events).toEqual([]);
  });

  it("参数与结果按上限截断，并打省略号", () => {
    const events = buildSubAgentEvents([{
      key: "long",
      toolTrace: [{
        seq: 7,
        name: "big_tool",
        arguments: "a".repeat(SUB_AGENT_ARGS_MAX_CHARS + 50),
        status: "ok",
      }],
      toolResults: { big_tool: "x".repeat(SUB_AGENT_RESULT_MAX_CHARS + 50) },
    }]);

    expect(events[0].args.length).toBe(SUB_AGENT_ARGS_MAX_CHARS + 1);
    expect(events[0].args.endsWith("…")).toBe(true);
    expect(events[0].result.length).toBe(SUB_AGENT_RESULT_MAX_CHARS + 1);
    expect(events[0].result.endsWith("…")).toBe(true);
  });

  it("有 agentRunId 时用 run:seq 作为 key，与落库记录对齐", () => {
    const events = buildSubAgentEvents([{
      key: "t1",
      agentRunId: 88,
      toolTrace: [{ seq: 3, name: "get_lens_archive", status: "ok" }],
    }]);
    expect(events[0].key).toBe("run-88:3");
  });
});

describe("buildHistorySubAgentEvents / mergeSubAgentEvents", () => {
  it("落库记录转成同一形状，失败时用 error 兜底 result", () => {
    const events = buildHistorySubAgentEvents([{
      id: 5,
      run_id: 9,
      seq: 2,
      tool_name: "get_distill_progress",
      status: "error",
      latency_ms: 40,
      arguments: '{"limit":3}',
      result: "",
      error: "boom",
    }]);
    expect(events[0].key).toBe("run-9:2");
    expect(events[0].name).toBe("get_distill_progress");
    expect(events[0].latency).toBe(40);
    expect(events[0].result).toBe("boom");
    expect(events[0].answer).toBe("");
  });

  it("合并时实时优先，同 key 不重复，历史追加在后", () => {
    const live = [{
      key: "run-9:2", name: "fresh", status: "ok",
      latency: 1, args: "", result: "live", answer: "本轮回答",
    }];
    const history = [
      live[0],
      {
        key: "run-8:1", name: "old", status: "ok",
        latency: 2, args: "", result: "history", answer: "",
      },
    ];
    const merged = mergeSubAgentEvents(live, history);
    expect(merged.map((item) => item.key)).toEqual(["run-9:2", "run-8:1"]);
    expect(merged[0].result).toBe("live");
  });

  it("合并结果按 limit 截断", () => {
    const events = Array.from({ length: 5 }, (_, i) => ({
      key: `k${i}`, name: "t", status: "ok",
      latency: 0, args: "", result: "", answer: "",
    }));
    expect(mergeSubAgentEvents(events, [], 3)).toHaveLength(3);
  });
});
