/**
 * `exec_event` 的前端状态折叠（upgrade2 / U-A / VA5）。
 *
 * 纯函数，兼容旧的 `ExecState` 字段；在此之上补三件事：
 * - 同一 `seq` 重复到达原样返回；晚到的旧 `seq` 只补工具记录，不回退阶段 / 耗时；
 * - 工具开始（running）与同一调用终态（ok / error / denied）按 `tool.seq` 合并，
 *   不新增假行；终态之后不会被迟到的 running 帧覆盖；
 * - 收尾时仍处于 running 的步骤标为 interrupted（只派生 UI 状态，不伪造成功）。
 */
import type { ExecEvent, ExecPhase, ExecStep } from "@/api/types";

export interface ExecState {
  phase: ExecPhase;
  steps: ExecStep[];
  seen: Record<number, boolean>;
  thinking: { chars: number; elapsed_ms: number } | null;
  durationMs: number | null;
  /** 已应用的最大事件序号：阶段/耗时/提示只增不退。 */
  maxSeq: number;
  /** 最近一条事件的人读说明（后端真实 message，如「正在执行 read_outline」）。 */
  message: string | null;
  /** 收尾时仍未确认的待确认卡片数（后端 done 事件携带）。 */
  pendingCount: number | null;
}

export function emptyExecState(): ExecState {
  return {
    phase: "queued",
    steps: [],
    seen: {},
    thinking: null,
    durationMs: null,
    maxSeq: 0,
    message: null,
    pendingCount: null,
  };
}

const TERMINAL_PHASES: ReadonlySet<string> = new Set(["done", "error"]);

export function applyExecEvent(state: ExecState, ev: ExecEvent): ExecState {
  if (state.seen[ev.seq]) return state;
  const previousMax = Math.max(state.maxSeq ?? 0, ...Object.keys(state.seen ?? {}).map(Number), 0);
  // 兼容调用方手工构造、没有 maxSeq 的旧状态。
  const maxSeq = Math.max(previousMax, ev.seq);
  const newest = ev.seq > previousMax;
  const next: ExecState = {
    ...state,
    seen: { ...state.seen, [ev.seq]: true },
    maxSeq,
  };
  if (newest) {
    next.phase = ev.phase;
    if (ev.thinking) next.thinking = { ...ev.thinking };
    if (typeof ev.at_ms === "number") next.durationMs = ev.at_ms;
    if (typeof ev.pending_count === "number") next.pendingCount = ev.pending_count;
    if (ev.message) {
      next.message = ev.message;
    } else if (ev.phase !== state.phase || (ev.tool && ev.tool.status !== "running")) {
      next.message = null;
    }
  }
  if (ev.tool) {
    const incoming = ev.tool;
    const previous = state.steps.find((item) => item.seq === incoming.seq);
    const steps = state.steps.filter((item) => item.seq !== incoming.seq);
    // 同一调用的终态已到，不再被迟到的 running 帧覆盖；否则用最新帧并保留
    // 上一帧里只出现过一次的 message（例如 start 时没有错误原因）。
    let merged: ExecStep = { ...incoming };
    if (previous) {
      if (previous.status !== "running" && incoming.status === "running") {
        merged = previous;
      } else {
        merged = {
          ...previous,
          ...incoming,
          message: incoming.message ?? previous.message,
        };
      }
    }
    steps.push(merged);
    steps.sort((left, right) => left.seq - right.seq);
    next.steps = steps;
  }
  if (newest && TERMINAL_PHASES.has(ev.phase)) {
    // 流因异常/断连结束时没有收到某些工具的终态：明确标为 interrupted，
    // 不留一个永远转圈的 running 假象。
    next.steps = next.steps.map((item) =>
      item.status === "running"
        ? { ...item, status: "interrupted", message: item.message || "未收到该步骤的结束回执" }
        : item);
  }
  return next;
}

/** 按到达顺序折叠一批事件（乱序 + 重复都安全）。 */
export function applyExecEvents(state: ExecState, events: ExecEvent[]): ExecState {
  return events.reduce(applyExecEvent, state);
}

/**
 * 用一条本地收尾事件把未收尾的状态落到 done / error。
 *
 * 只用于「实际工作已经结束但流没有给出终态」的对账（例如旧后端、非流式回退、
 * 网络断开）。生成的 seq 严格大于所有已见事件；不是伪造执行结果，步骤与耗时
 * 都保留已有事实。
 */
export function settleExecState(
  state: ExecState,
  phase: Extract<ExecPhase, "done" | "error">,
  message?: string,
): ExecState {
  const highest = Math.max(
    state.maxSeq ?? 0,
    ...Object.keys(state.seen ?? {}).map(Number),
    0,
  );
  return applyExecEvent(state, {
    seq: highest + 1,
    phase,
    at_ms: state.durationMs ?? 0,
    ...(message ? { message } : {}),
  });
}
