import { afterEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mount } from "@vue/test-utils";
import ExecActivity from "@/components/ExecActivity.vue";
import {
  applyExecEvent,
  applyExecEvents,
  emptyExecState,
  settleExecState,
} from "@/utils/execEvents";
import type { ExecEvent, ExecStep } from "@/api/types";

function step(seq: number, overrides: Partial<ExecStep> = {}): ExecStep {
  return {
    step: 1,
    seq,
    name: `read_tool_${seq}`,
    status: "ok",
    latency_ms: 18,
    cached: false,
    args_preview: "chapter_range=1-3",
    ...overrides,
  };
}

function ev(seq: number, overrides: Partial<ExecEvent> = {}): ExecEvent {
  return { seq, phase: "tool", at_ms: seq * 100, ...overrides };
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("upgrade3 执行事件：开始→终态与乱序鲁棒性", () => {
  it("同一工具先 running 后 ok：按 tool.seq 合并成一行，保留真实耗时", () => {
    const start = applyExecEvent(emptyExecState(), ev(2, {
      tool: step(1, { status: "running", latency_ms: 0 }),
      message: "正在执行 read_tool_1",
    }));
    expect(start.steps).toHaveLength(1);
    expect(start.steps[0].status).toBe("running");
    expect(start.message).toBe("正在执行 read_tool_1");
    const done = applyExecEvent(start, ev(3, {
      tool: step(1, { status: "ok", latency_ms: 321 }),
    }));
    expect(done.steps).toHaveLength(1);
    expect(done.steps[0].status).toBe("ok");
    expect(done.steps[0].latency_ms).toBe(321);
    expect(done.message).toBeNull();
  });

  it("迟到的 running 帧不会覆盖已到达的终态", () => {
    const done = applyExecEvent(emptyExecState(), ev(5, {
      tool: step(1, { status: "ok", latency_ms: 40 }),
    }));
    const lateStart = applyExecEvent(done, ev(2, {
      tool: step(1, { status: "running", latency_ms: 0 }),
    }));
    expect(lateStart.steps[0].status).toBe("ok");
    expect(lateStart.steps[0].latency_ms).toBe(40);
  });

  it("旧 seq 只补工具，不回退阶段/耗时/提示（修复乱序契约）", () => {
    let state = applyExecEvents(emptyExecState(), [
      ev(3, { phase: "writing", at_ms: 900, message: "正在生成回答正文" }),
      ev(1, { phase: "thinking", at_ms: 100, message: "旧提示", tool: step(9) }),
    ]);
    expect(state.phase).toBe("writing");
    expect(state.durationMs).toBe(900);
    expect(state.message).toBe("正在生成回答正文");
    expect(state.steps.map((s) => s.seq)).toEqual([9]);
    // 再来一个更早的阶段 + 更长思考 —— 同样不得回退。
    state = applyExecEvent(state, ev(2, {
      phase: "thinking", at_ms: 200,
      thinking: { chars: 5, elapsed_ms: 40 },
    }));
    expect(state.phase).toBe("writing");
    expect(state.durationMs).toBe(900);
    expect(state.thinking).toBeNull();
  });

  it("收尾时仍 running 的步骤标为 interrupted，不留永转圈", () => {
    const state = applyExecEvents(emptyExecState(), [
      ev(1, { phase: "tool", tool: step(1, { status: "running", latency_ms: 0 }) }),
      ev(2, { phase: "error", at_ms: 500, message: "连接中断" }),
    ]);
    expect(state.phase).toBe("error");
    expect(state.steps[0].status).toBe("interrupted");
    expect(state.message).toBe("连接中断");
  });

  it("done 携带 pending_count 并持久到 state；settle 只追加严格递增 seq", () => {
    const state = applyExecEvent(emptyExecState(), ev(4, {
      phase: "done", at_ms: 2100, message: "回答已整理 · 2 项待确认", pending_count: 2,
    }));
    expect(state.pendingCount).toBe(2);
    const settled = settleExecState(emptyExecState(), "error", "回退失败");
    expect(settled.phase).toBe("error");
    expect(settled.maxSeq).toBe(1);
    expect(settled.message).toBe("回退失败");
    expect(settleExecState(state, "done").maxSeq).toBe(5);
  });
});

describe("upgrade3 ExecActivity：真实动作、错误可读、智能计数", () => {
  it("有 running 步骤时 L1 显示真实工具名与参数，而非泛化占位", () => {
    const wrapper = mount(ExecActivity, {
      props: {
        phase: "tool",
        streaming: true,
        steps: [step(1, { name: "read_chapter_outline", status: "running", latency_ms: 0 })],
      },
    });
    expect(wrapper.text()).toContain("正在执行 read_chapter_outline");
    expect(wrapper.find('[data-testid="exec-message"]').text()).toContain("chapter_range=1-3");
    expect(wrapper.find(".exec-activity-wrap").classes()).toContain("is-active");
    wrapper.unmount();
  });

  it("ok/denied/error 混合时不再把全部步骤称为「读资料」", () => {
    const wrapper = mount(ExecActivity, {
      props: {
        phase: "done", streaming: false, durationMs: 4100, pendingCount: 1,
        steps: [
          step(1),
          step(2, { status: "denied", message: "本轮仅讨论，未执行写操作" }),
          step(3, { status: "error", message: "工具超时" }),
        ],
      },
    });
    const bar = wrapper.find('[data-testid="exec-activity"]').text();
    expect(bar).toContain("工具 3 次");
    expect(bar).not.toContain("读资料 3 项");
    expect(bar).toContain("成功 1");
    expect(bar).toContain("未执行 1");
    expect(bar).toContain("失败 1");
    expect(bar).toContain("待确认 1 项");
    const rows = wrapper.findAll('[data-testid="exec-step"]');
    expect(rows[1].classes()).toContain("is-denied");
    expect(rows[1].classes().join(" ")).not.toContain("danger");
    expect(rows[1].classes().join(" ")).not.toContain("err");
    expect(rows[2].classes()).toContain("status-error");
    wrapper.unmount();
  });

  it("错误事件原因在组件内可读且 role=alert", () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "error", steps: [], streaming: false, message: "连接中断：模型服务不可用" },
    });
    expect(wrapper.find('[data-testid="exec-message"]').text()).toContain("连接中断");
    expect(wrapper.find('[role="alert"]').text()).toContain("模型服务不可用");
    wrapper.unmount();
  });

  it("Pretty 不拆值内逗号/等号；JSON 参数正常缩进", async () => {
    const wrapper = mount(ExecActivity, {
      props: {
        phase: "done", streaming: false,
        steps: [step(1, { args_preview: "chapter_range=1,3&query=a=b&mode=strict" })],
      },
    });
    await wrapper.find(".exec-step-head").trigger("click");
    const pretty = wrapper.find('[data-testid="exec-step-pretty"]').text();
    expect(pretty).toContain("chapter_range: 1,3");
    expect(pretty).toContain("query: a=b");
    expect(pretty).toContain("mode: strict");
    await wrapper.find(".exec-detail-tabs button:last-child").trigger("click");
    expect(wrapper.find(".exec-detail-tabs button:last-child").attributes("aria-selected")).toBe("true");
    wrapper.unmount();

    const obj = mount(ExecActivity, {
      props: {
        phase: "done", streaming: false,
        steps: [step(2, { args_preview: '{"chapter":3,"tags":["a,b"]}' })],
      },
    });
    await obj.find(".exec-step-head").trigger("click");
    expect(obj.find('[data-testid="exec-step-pretty"]').text()).toContain('"chapter": 3');
    obj.unmount();
  });

  it("步骤按钮有无障碍展开状态（aria-expanded/aria-controls）", async () => {
    const wrapper = mount(ExecActivity, {
      props: { phase: "done", steps: [step(1)], streaming: false },
    });
    const button = wrapper.find(".exec-step-head");
    expect(button.attributes("aria-expanded")).toBe("false");
    const id = button.attributes("aria-controls");
    expect(id).toBeTruthy();
    await button.trigger("click");
    expect(button.attributes("aria-expanded")).toBe("true");
    expect(wrapper.find(`#${id}`).exists()).toBe(true);
    wrapper.unmount();
  });
});

describe("upgrade3 接入契约（源码级，防回退）", () => {
  const root = resolve(__dirname, "../..");
  const read = (rel: string) => readFileSync(resolve(root, rel), "utf-8");

  it("聊天流错误回退会清空旧执行态并对账；旧后端无 done 也会收尾", () => {
    const view = read("src/views/AssistantWorkspace.vue");
    expect(view).toContain("writeExecState(turn, emptyExecState())");
    expect(view).toContain("settleExecState");
    expect(view).toContain(':message="turn.execMessage ?? null"');
    expect(view).toContain("role=\"alert\"");
  });

  it("执行快照进入本机历史类型（刷新后仍能回看阶段/步骤）", () => {
    const store = read("src/views/assistantChatHistory.ts");
    expect(store).toContain("exec?: StoredExecSnapshot");
    expect(store).toContain("interface StoredExecSnapshot");
    expect(store).toContain("interrupted?: boolean");
    const view = read("src/views/AssistantWorkspace.vue");
    expect(view).toContain("item.exec = {");
    expect(view).toContain("raw.exec");
  });

  it("聊天 SSE 联合类型包含 exec_event（不再靠 as 强转掩盖契约漂移）", () => {
    const types = read("src/api/types.ts");
    expect(types).toContain('type: "exec_event"');
    expect(types).toContain("pending_count?: number");
  });
});
