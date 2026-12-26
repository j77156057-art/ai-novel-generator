/**
 * 文游舞台的纯逻辑（upgrade3）：模式标签 / 前置校验 / 引擎账本归一 / 回合进度。
 *
 * 这里不碰 Vue、DOM、网络与随机源：
 * - 模式与扮演的约束与后端 `theatre.advance()` 一致（`PLAYER_MODES` 需持续扮演同一人，
 *   `simulation` 只能旁观），前端只做**前置提示**，不替后端裁决；
 * - 状态变化优先读 `world_state.ledger` 按 `turn_id` 过滤的引擎账本，只有旧数据
 *   （没有 ledger 数组）才退回 `round.changes`，并明确标成「模型声明（未经引擎核对）」；
 * - 进度只格式化后端 `round.progress` 的实测毫秒，不发明百分比。
 */
import type {
  PlayDifficulty,
  Round,
  RoundProgressStep,
  WorldState,
} from "@/api/theatre";

export const PLAY_MODES = ["scene", "tavern", "adventure", "tabletop", "simulation"] as const;
export type PlayMode = (typeof PLAY_MODES)[number];

/** 需要作者持续扮演同一人的模式（与后端 `theatre.PLAYER_MODES` 一致）。 */
export const PLAYER_MODES: readonly PlayMode[] = ["tavern", "adventure", "tabletop"];

export const MODE_LABELS: Record<PlayMode, string> = {
  scene: "角色剧场",
  tavern: "酒馆",
  adventure: "文字冒险",
  tabletop: "跑团",
  simulation: "模拟经营",
};

/** 分区首页那种「类型 · 模式」标签里用的短名（场景保留角色剧场语境）。 */
export const MODE_SHORT_LABELS: Record<PlayMode, string> = {
  scene: "场景",
  tavern: "酒馆",
  adventure: "文字冒险",
  tabletop: "跑团",
  simulation: "模拟经营",
};

export function isPlayMode(value: unknown): value is PlayMode {
  return typeof value === "string" && (PLAY_MODES as readonly string[]).includes(value);
}

export function normalizeMode(value: unknown, fallback: PlayMode = "scene"): PlayMode {
  return isPlayMode(value) ? value : fallback;
}

export function modeLabel(value: unknown): string {
  return MODE_LABELS[normalizeMode(value)];
}

export function shortModeLabel(value: unknown): string {
  return MODE_SHORT_LABELS[normalizeMode(value)];
}

export const PLAY_DIFFICULTIES: readonly PlayDifficulty[] = ["default", "light", "hard", "brutal"];

export const DIFFICULTY_LABELS: Record<PlayDifficulty, string> = {
  default: "标准",
  light: "轻松",
  hard: "困难",
  brutal: "残酷",
};

export function normalizeDifficulty(value: unknown): PlayDifficulty {
  return typeof value === "string" && (PLAY_DIFFICULTIES as readonly string[]).includes(value)
    ? value as PlayDifficulty
    : "default";
}

export function difficultyLabel(value: unknown): string {
  return DIFFICULTY_LABELS[normalizeDifficulty(value)];
}

/** 分区首页一局的中文标签：类型与模式同名时只写一次。 */
export function sessionModeTag(genreLabel: string, mode: unknown): string {
  const modeName = shortModeLabel(mode);
  const genre = String(genreLabel || "").trim();
  return genre && genre !== modeName ? `${genre} · ${modeName}` : modeName;
}

export interface ModeReadinessInput {
  mode: unknown;
  player: string;
  castNames: string[];
  /** 已经开演（有 current）时为 true：玩家模式必须仍是开演第一回的那个人。 */
  started?: boolean;
  firstPlayer?: string | null;
}

/**
 * 模式 / 扮演前置校验：与后端会 422 的条件对齐，让按钮提前禁用并给出可见原因。
 * 空串 = 合法。
 */
export function modeWarning(input: ModeReadinessInput): string {
  const mode = normalizeMode(input.mode);
  const player = String(input.player ?? "").trim();
  const cast = (input.castNames ?? []).map((name) => String(name || "")).filter(Boolean);
  const first = String(input.firstPlayer ?? "").trim();

  if (mode === "simulation") {
    return player ? "模拟模式必须旁观：请选择「旁观」，不能扮演角色。" : "";
  }
  if (PLAYER_MODES.includes(mode)) {
    if (!player) {
      return `「${MODE_LABELS[mode]}」模式需要先选择你要扮演的角色：在「我来扮演」里选一位在场人物。`;
    }
    if (cast.length && !cast.includes(player)) {
      return `你要扮演的「${player}」不在本场人物里，请重新选择。`;
    }
    if (input.started && first && player !== first) {
      return `本模式开演后需持续扮演同一人「${first}」，不能切换角色或改为旁观。`;
    }
    return "";
  }
  if (player && cast.length && !cast.includes(player)) {
    return `你要扮演的「${player}」不在本场人物里，请重新选择。`;
  }
  return "";
}

export function stateKindLabel(kind: unknown): string {
  switch (String(kind ?? "")) {
    case "scene": return "场景";
    case "character": return "角色";
    case "relationship": return "关系";
    case "resource": return "资源";
    case "rule": return "规则";
    case "item": return "道具";
    default: return String(kind ?? "") || "状态";
  }
}

function joinPairs(record: Record<string, unknown>): string {
  return Object.entries(record)
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([key, value]) => `${key} ${value !== null && typeof value === "object" ? formatStateValue(value) : String(value)}`)
    .join("、");
}

/**
 * 把账本 / 旧 changes 里的 `after`、`before` 归一成可读文本。
 *
 * - 结构化角色成长：`{attributes:{体魄:14}, skills:{潜行:2}}` → 「属性 体魄 14；技能 潜行 2」
 * - 结构化数量：`{qty:3, unit:"张", owner:"秋"}` → 「3张 · 秋」
 * - 其它对象：逐字段 `键 值`，不会出现 `[object Object]`。
 */
export function formatStateValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(formatStateValue).filter(Boolean).join("、");
  if (typeof value !== "object") return String(value);

  const obj = value as Record<string, unknown>;
  const parts: string[] = [];
  const attributes = obj.attributes;
  const skills = obj.skills;
  if (attributes && typeof attributes === "object" && !Array.isArray(attributes)) {
    const text = joinPairs(attributes as Record<string, unknown>);
    if (text) parts.push("属性 " + text);
  }
  if (skills && typeof skills === "object" && !Array.isArray(skills)) {
    const text = joinPairs(skills as Record<string, unknown>);
    if (text) parts.push("技能 " + text);
  }
  if (typeof obj.qty === "number") {
    let text = `${obj.qty}${typeof obj.unit === "string" ? obj.unit : ""}`;
    if (typeof obj.owner === "string" && obj.owner) text += " · " + obj.owner;
    if (obj.depleted === true) text += "（已用尽）";
    if (obj.mixed === true) text += "（数量未跟踪）";
    parts.push(text);
  }
  if (!parts.length) {
    for (const [key, item] of Object.entries(obj)) {
      if (item === null || item === undefined || item === "") continue;
      if (key === "name" || key === "unit" || key === "owner") continue;
      parts.push(`${key} ${item !== null && typeof item === "object" ? formatStateValue(item) : String(item)}`);
    }
  }
  if (parts.length) return parts.join("；");
  if (typeof obj.name === "string" && obj.name) return obj.name;
  try {
    return JSON.stringify(obj);
  } catch {
    return "";
  }
}

export type LedgerOrigin = "ledger" | "changes" | "none";
export type LedgerRowStatus = "accepted" | "rejected" | "declared";

export interface LedgerRowView {
  key: string;
  status: LedgerRowStatus;
  kind: string;
  kindLabel: string;
  target: string;
  before: string;
  after: string;
  reason: string;
  rejectReason: string;
}

export interface TurnLedgerView {
  origin: LedgerOrigin;
  accepted: LedgerRowView[];
  rejected: LedgerRowView[];
  declared: LedgerRowView[];
}

function emptyLedger(): TurnLedgerView {
  return { origin: "none", accepted: [], rejected: [], declared: [] };
}

/**
 * 本轮状态变化视图。
 *
 * 只要 `world_state.ledger` 是数组（新数据一定带，哪怕是空数组），就以引擎账本为准：
 * 按 `entry.turn_id === round.id` 过滤，`accepted` 进「已生效」，其余进「未生效」并带
 * `reject_reason`。只有旧数据**没有 ledger** 时才退回 `round.changes`，标为 declared。
 */
export function turnLedger(world?: WorldState | null, round?: Round | null): TurnLedgerView {
  if (!round) return emptyLedger();
  if (Array.isArray(world?.ledger)) {
    const view: TurnLedgerView = { origin: "ledger", accepted: [], rejected: [], declared: [] };
    world!.ledger!.forEach((entry, index) => {
      if (!entry || entry.turn_id !== round.id) return;
      const row: LedgerRowView = {
        key: `ledger-${entry.turn_id}-${entry.seq}-${index}-${entry.kind}-${entry.target}`,
        status: entry.accepted ? "accepted" : "rejected",
        kind: String(entry.kind ?? ""),
        kindLabel: stateKindLabel(entry.kind),
        target: String(entry.target ?? ""),
        before: formatStateValue(entry.before),
        after: formatStateValue(entry.after),
        reason: String(entry.reason ?? ""),
        rejectReason: String(entry.reject_reason ?? ""),
      };
      (entry.accepted ? view.accepted : view.rejected).push(row);
    });
    return view;
  }
  const changes = Array.isArray(round.changes) ? round.changes : [];
  if (!changes.length) return emptyLedger();
  return {
    origin: "changes",
    accepted: [],
    rejected: [],
    declared: changes.map((change, index) => ({
      key: `declared-${round.id}-${index}-${change?.kind ?? ""}-${change?.target ?? ""}`,
      status: "declared" as const,
      kind: String(change?.kind ?? ""),
      kindLabel: stateKindLabel(change?.kind),
      target: String(change?.target ?? ""),
      before: formatStateValue(change?.before),
      after: formatStateValue(change?.after),
      reason: String(change?.reason ?? ""),
      rejectReason: "",
    })),
  };
}

/** 本轮账本里已生效的 item / resource target（供 ItemGrid 高亮）。 */
export function changedItemTarget(view: TurnLedgerView): string | null {
  const hit = view.accepted.find((row) => row.kind === "item" || row.kind === "resource");
  return hit ? hit.target : null;
}

export interface ProgressStepView {
  key: string;
  step: number;
  label: string;
  ok: boolean;
  ms: number;
  msText: string;
  count: number | null;
  stateLabel: string;
}

export interface RoundProgressView {
  steps: ProgressStepView[];
  totalMs: number;
  totalText: string;
  okCount: number;
  failCount: number;
  count: number;
  hasCount: boolean;
}

/** 实测毫秒 → 可读时长：`480ms` / `1.2s` / `1m 5s`。 */
export function formatDuration(ms: unknown): string {
  const value = typeof ms === "number" && Number.isFinite(ms) ? Math.max(0, ms) : 0;
  if (value < 1000) return `${Math.round(value)}ms`;
  if (value < 60000) return `${(value / 1000).toFixed(1)}s`;
  const minutes = Math.floor(value / 60000);
  const seconds = Math.round((value % 60000) / 1000);
  return `${minutes}m ${seconds}s`;
}

/** 回合进度视图：只读后端 `round.progress`，不推算进行中百分比。 */
export function roundProgress(steps?: RoundProgressStep[] | null): RoundProgressView {
  const list: ProgressStepView[] = (Array.isArray(steps) ? steps : [])
    .filter((step) => !!step && typeof step === "object")
    .map((step, index) => {
      const ms = typeof step.ms === "number" && Number.isFinite(step.ms) ? Math.max(0, step.ms) : 0;
      const ok = step.ok !== false;
      return {
        key: String(step.key ?? `step-${index}`),
        step: typeof step.step === "number" ? step.step : index + 1,
        label: String(step.label ?? ""),
        ok,
        ms,
        msText: formatDuration(ms),
        count: typeof step.count === "number" && Number.isFinite(step.count) ? step.count : null,
        stateLabel: ok ? "完成" : "失败",
      };
    });
  const totalMs = list.reduce((sum, step) => sum + step.ms, 0);
  const okCount = list.filter((step) => step.ok).length;
  const failCount = list.length - okCount;
  const counted = list.filter((step) => step.count !== null);
  const count = counted.reduce((sum, step) => sum + (step.count ?? 0), 0);
  return {
    steps: list,
    totalMs,
    totalText: formatDuration(totalMs),
    okCount,
    failCount,
    count,
    hasCount: counted.length > 0,
  };
}
