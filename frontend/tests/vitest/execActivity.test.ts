import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import ExecActivity from "@/components/ExecActivity.vue";
import { applyExecEvent, applyExecEvents, emptyExecState } from "@/utils/execEvents";
import type { ExecEvent, ExecStep } from "@/api/types";

function step(seq: number, overrides: Partial<ExecStep> = {}): ExecStep {
  return {
    step: 1,
    seq,
    name: `tool_${seq}`,
    status: "ok",
    latency_ms: seq * 10,
    cached: false,
    args_preview: `chapter_range=1-${seq}`,
    ...overrides,
  };
}

function event(seq: number, overrides: Partial<ExecEvent> = {}): ExecEvent {
  return { seq, phase: "tool", at_ms: seq * 100, tool: step(seq), ...overrides };
}

describe("ExecActivity（UA4 / UA7 / UA8 / UA10）", () => {
  it("L1 一行活动条汇总资料数 / 思考时长 / 阶段", () => {
    const wrapper = mount(ExecActivity, {
      props: {
        phase: "thinking",
        steps: [step(1), step(2)],
        thinking: { chars: 1024, elapsed_ms: 2100 },
        durationMs: null,
        streaming: true,
      },
    });
    const bar = wrapper.find('[data-testid="exec-activity"]');
    expect(bar.exists()).toBe(true);
    expect(bar.text()).toContain("读资料 2 项");
    expect(bar.text()).toContain("思考 2.1s");
    expect(bar.text()).toContain("思考");
  });

  it("L2 步骤列表默认折叠，展开后每步含耗时与状态", async () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "tool", steps: [step(1), step(2)], streaming: true },
    });
    const details = wrapper.find('[data-testid="exec-steps"]');
    expect(details.exists()).toBe(true);
    expect(details.attributes("open")).toBeUndefined();
    const rows = wrapper.findAll('[data-testid="exec-step"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].text()).toContain("10 ms");
    expect(rows[0].text()).toContain("ok");
    await wrapper.find(".exec-step-head").trigger("click");
    expect(wrapper.find('[data-testid="exec-step-pretty"]').exists()).toBe(true);
  });

  it("L3 单步详情有 Pretty / JSON 双视角", async () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "tool", steps: [step(1)], streaming: false },
    });
    await wrapper.find(".exec-step-head").trigger("click");
    const pretty = wrapper.find('[data-testid="exec-step-pretty"]');
    expect(pretty.text()).toContain("chapter_range: 1-1");
    const tabs = wrapper.findAll(".exec-detail-tabs button");
    await tabs[1].trigger("click");
    const json = wrapper.find('[data-testid="exec-step-json"]');
    expect(json.text()).toContain('"name": "tool_1"');
  });

  it("denied 步骤留在原位且不带 danger / err 类（VA6）", () => {
    const wrapper = mount(ExecActivity, {
      props: {
        phase: "tool",
        steps: [step(1, { status: "denied" }), step(2)],
        streaming: true,
      },
    });
    const rows = wrapper.findAll('[data-testid="exec-step"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].classes()).toContain("is-denied");
    expect(rows[0].classes().join(" ")).not.toContain("danger");
    expect(rows[0].classes().join(" ")).not.toContain("err");
    expect(rows[0].text()).toContain("denied");
  });

  it("needs_human 时不再显示工作动效", () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "needs_human", steps: [step(1)], streaming: true },
    });
    expect(wrapper.find(".exec-activity-wrap").classes()).not.toContain("is-active");
  });

  it("done 时显示耗时汇总", () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "done", steps: [step(1), step(2)], durationMs: 3200, streaming: false },
    });
    expect(wrapper.find(".exec-duration").text()).toContain("3.2 s");
    expect(wrapper.find(".exec-duration").text()).toContain("工具 2 次");
  });
});

describe("exec 事件折叠（VA5）", () => {
  it("seq 严格递增；乱序 + 重复注入后长度不变", () => {
    const events = [
      event(3, { tool: step(3) }),
      event(1, { tool: step(1) }),
      event(2, { tool: step(2) }),
      event(2, { tool: step(2) }),      // 重复
      event(1, { tool: step(1) }),      // 重复
    ];
    const state = applyExecEvents(emptyExecState(), events);
    expect(state.steps).toHaveLength(3);
    expect(state.steps.map((item) => item.seq)).toEqual([1, 2, 3]);
  });

  it("同一 seq 的第二次到达被丢弃（不改状态）", () => {
    let state = applyExecEvent(emptyExecState(), event(1));
    const snapshot = state;
    state = applyExecEvent(state, event(1, { phase: "writing" }));
    expect(state).toBe(snapshot);
  });

  it("thinking 心跳与 at_ms 被记录", () => {
    const state = applyExecEvent(emptyExecState(), {
      seq: 1, phase: "thinking", at_ms: 900,
      thinking: { chars: 120, elapsed_ms: 900 },
    });
    expect(state.thinking).toEqual({ chars: 120, elapsed_ms: 900 });
    expect(state.durationMs).toBe(900);
    expect(state.phase).toBe("thinking");
  });
});
