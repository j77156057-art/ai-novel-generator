/**
 * 把助手每轮的「工具调用轨迹 + 工具结果」摊平成右栏子 Agent 事件。
 *
 * 纯函数：输入只读、输出新数组，便于组件外单测（截断、排序、序列化）。
 * 不在这里判断工具是否只读/合法——那是后端注册表的职责，前端只负责展示。
 */

export interface SubAgentTraceItem {
  seq: number;
  name: string;
  arguments?: string;
  status: string;
  latency_ms?: number;
}

export interface SubAgentTurnLike {
  key: string;
  /** 本轮问答的 AgentRun id：有它时和落库记录用同一个去重键。 */
  agentRunId?: number;
  answer?: string;
  toolTrace?: SubAgentTraceItem[];
  toolResults?: Record<string, unknown>;
}

export interface SubAgentEvent {
  key: string;
  name: string;
  status: string;
  latency: number;
  args: string;
  result: string;
  answer: string;
}

/** 单条结果的展示上限：右栏是摘要，完整结果仍以对话流/详情面板为准。 */
export const SUB_AGENT_RESULT_MAX_CHARS = 600;
/** 参数原文上限（服务端已截断到 300，这里再兜一次）。 */
export const SUB_AGENT_ARGS_MAX_CHARS = 300;
/** 本轮回答摘要上限。 */
export const SUB_AGENT_ANSWER_MAX_CHARS = 180;

function clip(text: string, limit: number): string {
  return text.length <= limit ? text : `${text.slice(0, limit)}…`;
}

function stringifyResult(raw: unknown): string {
  if (raw === undefined || raw === null) return "";
  if (typeof raw === "string") return raw;
  try {
    return JSON.stringify(raw);
  } catch {
    return String(raw);
  }
}

/**
 * 按对话顺序聚合；返回时**最新在前**，与右栏自上而下的阅读方向一致。
 */
export function buildSubAgentEvents(
  turns: SubAgentTurnLike[],
): SubAgentEvent[] {
  const out: SubAgentEvent[] = [];
  for (const turn of turns) {
    if (!turn.toolTrace?.length) continue;
    for (const item of turn.toolTrace) {
      out.push({
        key: turn.agentRunId
          ? `run-${turn.agentRunId}:${item.seq}`
          : `${turn.key}:${item.seq}`,
        name: item.name,
        status: item.status,
        latency: Number(item.latency_ms) || 0,
        args: clip(item.arguments || "", SUB_AGENT_ARGS_MAX_CHARS),
        result: clip(
          stringifyResult(turn.toolResults?.[item.name]),
          SUB_AGENT_RESULT_MAX_CHARS,
        ),
        answer: clip(
          (turn.answer || "").replace(/\s+/g, " "),
          SUB_AGENT_ANSWER_MAX_CHARS,
        ),
      });
    }
  }
  return out.reverse();
}

/** 落库的工具调用记录（`GET /projects/{id}/tool-invocations` 的 items 子集）。 */
export interface ToolInvocationLike {
  id: number;
  run_id: number | null;
  seq: number | null;
  tool_name: string;
  status: string;
  latency_ms?: number;
  arguments?: string;
  result?: string;
  error?: string | null;
}

/**
 * 落库记录 → 右栏同一个事件形状。
 *
 * 用 `run-{run_id}:{seq}` 与实时事件对齐：同一轮问答刷新后重新加载时，
 * 两者会得到相同 key，`mergeSubAgentEvents` 只保留实时那份（带回答摘要）。
 */
export function buildHistorySubAgentEvents(
  rows: ToolInvocationLike[],
): SubAgentEvent[] {
  return rows.map((row) => ({
    key: row.run_id
      ? `run-${row.run_id}:${row.seq ?? row.id}`
      : `inv-${row.id}`,
    name: row.tool_name,
    status: row.status,
    latency: Number(row.latency_ms) || 0,
    args: clip(row.arguments || "", SUB_AGENT_ARGS_MAX_CHARS),
    result: clip(
      row.result || row.error || "",
      SUB_AGENT_RESULT_MAX_CHARS,
    ),
    // 落库记录没有本轮最终回答；空串让面板不渲染该行。
    answer: "",
  }));
}

/**
 * 合并实时事件与落库历史：实时优先、按 key 去重、总体最新在前。
 *
 * 历史接口本身按 id 倒序返回，直接追加在实时事件之后即可保持新旧顺序。
 */
export function mergeSubAgentEvents(
  live: SubAgentEvent[],
  history: SubAgentEvent[],
  limit = 50,
): SubAgentEvent[] {
  const seen = new Set(live.map((item) => item.key));
  const merged = [...live];
  for (const item of history) {
    if (seen.has(item.key)) continue;
    seen.add(item.key);
    merged.push(item);
  }
  return merged.slice(0, limit);
}
