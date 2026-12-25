/**
 * `exec_event` 的前端状态折叠（upgrade2 / U-A / VA5）。
 *
 * 纯函数：同一 `seq` 重复到达丢弃；`steps` 按 `tool.seq` 排序（不是按到达顺序）；
 * 乱序到达也不影响最终结果。
 */
import type { ExecEvent, ExecPhase, ExecStep } from "@/api/types";

export interface ExecState {
  phase: ExecPhase;
  steps: ExecStep[];
  seen: Record<number, boolean>;
  thinking: { chars: number; elapsed_ms: number } | null;
  durationMs: number | null;
}

export function emptyExecState(): ExecState {
  return {
    phase: "queued",
    steps: [],
    seen: {},
    thinking: null,
    durationMs: null,
  };
}

export function applyExecEvent(state: ExecState, ev: ExecEvent): ExecState {
  if (state.seen[ev.seq]) return state;
  const next: ExecState = {
    ...state,
    seen: { ...state.seen, [ev.seq]: true },
    phase: ev.phase,
  };
  if (ev.thinking) next.thinking = { ...ev.thinking };
  if (typeof ev.at_ms === "number") next.durationMs = ev.at_ms;
  if (ev.tool) {
    const steps = state.steps.filter((item) => item.seq !== ev.tool!.seq);
    steps.push({ ...ev.tool });
    steps.sort((left, right) => left.seq - right.seq);
    next.steps = steps;
  }
  return next;
}

/** 按到达顺序折叠一批事件（乱序 + 重复都安全）。 */
export function applyExecEvents(state: ExecState, events: ExecEvent[]): ExecState {
  return events.reduce(applyExecEvent, state);
}
