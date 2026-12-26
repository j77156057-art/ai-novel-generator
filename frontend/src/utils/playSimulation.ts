/**
 * 模拟经营（simulation）的纯逻辑（upgrade3 模式体验）。
 *
 * 口径：
 * - 时段：新回合 `round.simulation.period/total_periods` 才是引擎记录的权威时段；
 *   旧回合没有 `simulation` → 用 rounds 索引推 period，并明确标注「旧记录按回合顺序」；
 * - 资源仪表：只读 `world_state.objects.resource/item`，单位/数量/耗尽/未跟踪都照实说；
 * - 资源趋势：只从 `world_state.ledger` 里 `accepted === true` 且 `after.qty` 为数字的
 *   item/resource 条目取点；rejected、自由文本一律不画、不补零、不造历史；
 * - 时段记录：每个有回合的时段展示 event、各角色行动、consequence（都是公开数据）。
 */
import type { Round, WorldState} from "@/api/theatre";
import {formatStateValue} from "@/utils/playStage";
import {formatSigned} from "@/utils/playVisual";

export const SIMULATION_TOTAL_PERIODS = 6;
/** 旧回合没有 `simulation` 时的统一标注（不要和「权威时段」混用）。 */
export const LEGACY_PERIOD_NOTE = "旧记录按回合顺序";
export const SIM_TREND_NO_LEDGER = "没有引擎账本：旧记录无法还原资源趋势，不补画曲线。";
export const SIM_TREND_NO_SERIES = "账本里还没有带结构化数量的资源变化。";

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function finiteInt(value: unknown): number | null {
  const num = typeof value === "number" ? value : typeof value === "string" && value.trim() ? Number(value) : NaN;
  return Number.isFinite(num) && Number.isInteger(num) ? num : null;
}

export interface SimulationRoundInfo {
  round: Round;
  index: number;
  roundId: number;
  period: number;
  totalPeriods: number;
  authoritative: boolean;
  legacy: boolean;
  /** 「第 2 时段」/「第 2 段」。 */
  label: string;
  note: string;
}

/** 单个回合的时段解析：优先 `round.simulation`，缺失才按索引推并标 legacy。 */
export function simulationRoundInfo(round: Round, index: number): SimulationRoundInfo {
  const sim = round?.simulation && typeof round.simulation === "object" ? round.simulation : null;
  const rawPeriod = sim ? finiteInt((sim as {period?: unknown}).period) : null;
  const rawTotal = sim ? finiteInt((sim as {total_periods?: unknown}).total_periods) : null;
  const authoritative = !!sim && rawPeriod !== null && rawPeriod >= 1;
  const period = authoritative ? rawPeriod! : index + 1;
  let totalPeriods = rawTotal !== null && rawTotal >= 1 ? rawTotal : SIMULATION_TOTAL_PERIODS;
  if (authoritative) {
    totalPeriods = Math.max(totalPeriods, period);
  } else {
    totalPeriods = Math.max(totalPeriods, period, SIMULATION_TOTAL_PERIODS);
  }
  return {
    round,
    index,
    roundId: typeof round?.id === "number" && Number.isFinite(round.id) ? round.id : 0,
    period,
    totalPeriods,
    authoritative,
    legacy: !authoritative,
    label: authoritative ? `第 ${period} 时段` : `第 ${period} 段`,
    note: authoritative ? "" : LEGACY_PERIOD_NOTE,
  };
}

export function simulationRoundInfos(rounds?: Round[] | null): SimulationRoundInfo[] {
  return (Array.isArray(rounds) ? rounds : [])
    .filter((round): round is Round => !!round && typeof round === "object")
    .map((round, index) => simulationRoundInfo(round, index));
}

export interface SimulationClock {
  hasRounds: boolean;
  period: number;
  totalPeriods: number;
  authoritative: boolean;
  legacy: boolean;
  ended: boolean;
  /** 「第 3 / 6 时段」/「第 3 / 6 段」。 */
  label: string;
  /** 新数据才写「权威时段」；旧数据只写「旧记录按回合顺序」。 */
  sourceLabel: string;
  state: string;
  previousState: string;
  hasState: boolean;
  hasPreviousState: boolean;
  currentRoundId: number | null;
  event: string;
  consequence: string;
}

const EMPTY_CLOCK: SimulationClock = {
  hasRounds: false,
  period: 0,
  totalPeriods: SIMULATION_TOTAL_PERIODS,
  authoritative: false,
  legacy: false,
  ended: false,
  label: "",
  sourceLabel: "",
  state: "",
  previousState: "",
  hasState: false,
  hasPreviousState: false,
  currentRoundId: null,
  event: "",
  consequence: "",
};

/** 当前时段时钟：只读最后一个回合的 `simulation`（旧数据回退索引并标旧）。 */
export function simulationClock(rounds?: Round[] | null): SimulationClock {
  const infos = simulationRoundInfos(rounds);
  if (!infos.length) return {...EMPTY_CLOCK};
  const last = infos[infos.length - 1];
  const round = last.round;
  const state = text(round.state);
  // 旧回合没有 simulation.previous_state，不拿上一回合 state 冒充；只显示旧数据说明。
  const previousState = last.authoritative
    ? text((round.simulation as {previous_state?: unknown} | undefined)?.previous_state)
    : "";
  return {
    hasRounds: true,
    period: last.period,
    totalPeriods: last.totalPeriods,
    authoritative: last.authoritative,
    legacy: last.legacy,
    ended: last.period >= last.totalPeriods,
    label: `第 ${last.period} / ${last.totalPeriods} ${last.authoritative ? "时段" : "段"}`,
    sourceLabel: last.authoritative ? "权威时段" : LEGACY_PERIOD_NOTE,
    state,
    previousState,
    hasState: !!state,
    hasPreviousState: !!previousState,
    currentRoundId: last.roundId,
    event: text(round.event),
    consequence: text(round.consequence),
  };
}

export interface SimulationMoveView {
  name: string;
  action: string;
  speech: string;
  leave: boolean;
  isPlayer: boolean;
}

export interface SimulationPeriodView {
  period: number;
  label: string;
  shortLabel: string;
  state: "past" | "current" | "future";
  hasRound: boolean;
  authoritative: boolean;
  legacy: boolean;
  note: string;
  roundId: number | null;
  event: string;
  consequence: string;
  moves: SimulationMoveView[];
}

/** 六时段轴 + 每段记录；未来时段只标「尚未推进」，不补历史。 */
export function simulationPeriods(rounds?: Round[] | null): SimulationPeriodView[] {
  const infos = simulationRoundInfos(rounds);
  if (!infos.length) return [];
  const clock = simulationClock(rounds);
  const total = Math.max(clock.totalPeriods, ...infos.map(info => info.period));
  const out: SimulationPeriodView[] = [];
  for (let period = 1; period <= total; period += 1) {
    const info = infos.find(item => item.period === period) || null;
    const round = info?.round ?? null;
    const state: SimulationPeriodView["state"] = period < clock.period
      ? "past"
      : period === clock.period && round
        ? "current"
        : period <= clock.period
          ? "past"
          : "future";
    const authoritative = info ? info.authoritative : clock.authoritative;
    out.push({
      period,
      label: authoritative ? `第 ${period} 时段` : `第 ${period} 段`,
      shortLabel: authoritative ? `第${period}时段` : `第${period}段`,
      state,
      hasRound: !!round,
      authoritative,
      legacy: !authoritative,
      note: authoritative ? "" : LEGACY_PERIOD_NOTE,
      roundId: round && typeof round.id === "number" ? round.id : null,
      event: text(round?.event),
      consequence: text(round?.consequence),
      moves: (Array.isArray(round?.moves) ? round!.moves : []).map(move => ({
        name: text(move?.name),
        action: text(move?.action),
        speech: text(move?.speech),
        leave: move?.leave === true,
        isPlayer: !!round?.player && move?.name === round.player,
      })),
    });
  }
  return out;
}

export interface SimulationResource {
  key: string;
  kind: "item" | "resource";
  kindLabel: string;
  name: string;
  qty: number | null;
  unit: string;
  owner: string;
  depleted: boolean;
  untracked: boolean;
  qtyText: string;
  detailText: string;
  stateLabel: string;
}

/**
 * 资源仪表：只读 `world_state.objects.resource/item`。
 * 没有结构化 qty 的条目标「数量未跟踪」，并保留真实自由文本作补充；不估、不填百分比。
 */
export function simulationResources(world?: WorldState | null): SimulationResource[] {
  const objects = (world?.objects || {}) as Record<string, Record<string, any>>;
  const pick = (kind: "resource" | "item"): SimulationResource[] => {
    const bucket = objects[kind] && typeof objects[kind] === "object" ? objects[kind] : {};
    return Object.keys(bucket).sort().map(target => {
      const entry = bucket[target] && typeof bucket[target] === "object" ? bucket[target] : {};
      const after = entry.after;
      const data = after && typeof after === "object" && !Array.isArray(after)
        ? after as Record<string, unknown>
        : {};
      const qty = typeof data.qty === "number" && Number.isFinite(data.qty) ? data.qty : null;
      const unit = text(data.unit);
      const owner = text(data.owner);
      const mixed = entry.mixed === true || data.mixed === true;
      const depleted = entry.depleted === true || data.depleted === true || qty === 0;
      const untracked = mixed || qty === null;
      const qtyText = qty === null ? "数量未跟踪" : `${qty}${unit ? " " + unit : ""}`;
      const detailText = qty === null ? formatStateValue(after).trim() : "";
      const stateLabel = untracked ? "数量未跟踪" : depleted ? "已耗尽" : "已追踪";
      return {
        key: `${kind}:${target}`,
        kind,
        kindLabel: kind === "resource" ? "资源" : "道具",
        name: String(target || data.name || ""),
        qty,
        unit,
        owner,
        depleted,
        untracked,
        qtyText,
        detailText,
        stateLabel,
      };
    });
  };
  return [...pick("resource"), ...pick("item")];
}

export interface SimulationTrendPoint {
  key: string;
  turnId: number;
  seq: number;
  period: number | null;
  periodLabel: string;
  authoritative: boolean;
  legacy: boolean;
  qty: number;
  unit: string;
  qtyText: string;
  afterText: string;
  beforeText: string;
  beforeQty: number | null;
  delta: number | null;
  deltaText: string;
  reason: string;
  owner: string;
  target: string;
  kind: "item" | "resource";
  kindLabel: string;
}

export interface SimulationTrendSeries {
  key: string;
  name: string;
  kind: "item" | "resource";
  kindLabel: string;
  unit: string;
  points: SimulationTrendPoint[];
  maxQty: number;
  minQty: number;
}

export interface SimulationTrendView {
  hasLedger: boolean;
  hasSeries: boolean;
  series: SimulationTrendSeries[];
  emptyText: string;
  acceptedEntries: number;
  skippedRejected: number;
}

/**
 * 资源趋势：只从 accepted 的 ledger 条目里取 `after.qty` 为数字的点。
 * 缺账本 / 只有 rejected / 只有自由文本 → 明确空态，绝不补零或插值。
 */
export function simulationResourceTrend(
  world?: WorldState | null,
  rounds?: Round[] | null,
): SimulationTrendView {
  const ledger = Array.isArray(world?.ledger) ? world!.ledger : null;
  if (!ledger) {
    return {
      hasLedger: false,
      hasSeries: false,
      series: [],
      emptyText: SIM_TREND_NO_LEDGER,
      acceptedEntries: 0,
      skippedRejected: 0,
    };
  }

  const infos = simulationRoundInfos(rounds);
  const seriesMap = new Map<string, SimulationTrendSeries>();
  let acceptedEntries = 0;
  let skippedRejected = 0;

  ledger.forEach((entry, index) => {
    if (!entry || typeof entry !== "object") return;
    const kind = entry.kind === "resource" ? "resource" : entry.kind === "item" ? "item" : null;
    if (!kind) return;
    if (entry.accepted !== true) {
      skippedRejected += 1;
      return;
    }
    const after = entry.after;
    if (!after || typeof after !== "object" || Array.isArray(after)) return;
    const afterData = after as Record<string, unknown>;
    const qty = afterData.qty;
    if (typeof qty !== "number" || !Number.isFinite(qty)) return;
    const target = text(entry.target) || text(afterData.name);
    if (!target) return;

    const before = entry.before;
    let beforeQty: number | null = null;
    if (before && typeof before === "object" && !Array.isArray(before)) {
      const raw = (before as Record<string, unknown>).qty;
      if (typeof raw === "number" && Number.isFinite(raw)) beforeQty = raw;
    }
    const unit = text(afterData.unit);
    const owner = text(afterData.owner);
    const turnId = typeof entry.turn_id === "number" && Number.isFinite(entry.turn_id) ? entry.turn_id : 0;
    const seq = typeof entry.seq === "number" && Number.isFinite(entry.seq) ? entry.seq : 0;
    const info = infos.find(item => item.roundId === turnId) || null;
    const period = info ? info.period : null;
    const authoritative = info?.authoritative === true;
    const legacy = info?.legacy === true;
    const periodLabel = info
      ? info.authoritative
        ? `第 ${info.period} 时段`
        : `第 ${info.period} 段 · ${LEGACY_PERIOD_NOTE}`
      : `记录 #${turnId}`;
    const delta = beforeQty !== null ? qty - beforeQty : null;
    const point: SimulationTrendPoint = {
      key: `${kind}:${target}:${turnId}:${seq}:${index}`,
      turnId,
      seq,
      period,
      periodLabel,
      authoritative,
      legacy,
      qty,
      unit,
      qtyText: `${qty}${unit ? " " + unit : ""}`,
      afterText: formatStateValue(after).trim(),
      beforeText: formatStateValue(before).trim(),
      beforeQty,
      delta,
      deltaText: delta === null ? "" : formatSigned(delta),
      reason: text(entry.reason),
      owner,
      target,
      kind,
      kindLabel: kind === "resource" ? "资源" : "道具",
    };
    acceptedEntries += 1;
    const key = `${kind}:${target}`;
    let series = seriesMap.get(key);
    if (!series) {
      series = {
        key,
        name: target,
        kind,
        kindLabel: point.kindLabel,
        unit,
        points: [],
        maxQty: qty,
        minQty: qty,
      };
      seriesMap.set(key, series);
    }
    if (unit) series.unit = unit;
    series.points.push(point);
    series.maxQty = Math.max(series.maxQty, qty);
    series.minQty = Math.min(series.minQty, qty);
  });

  const series = [...seriesMap.values()]
    .map(item => ({
      ...item,
      points: [...item.points].sort((a, b) => a.turnId - b.turnId || a.seq - b.seq),
    }))
    .sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "resource" ? -1 : 1));

  return {
    hasLedger: true,
    hasSeries: series.length > 0,
    series,
    emptyText: series.length ? "" : SIM_TREND_NO_SERIES,
    acceptedEntries,
    skippedRejected,
  };
}

export interface SimulationView extends SimulationClock {
  periods: SimulationPeriodView[];
  resources: SimulationResource[];
  trend: SimulationTrendView;
}

/** 组件消费的聚合视图：时钟 + 六时段 + 资源仪表 + 趋势 + 记录。 */
export function simulationView(
  rounds?: Round[] | null,
  world?: WorldState | null,
): SimulationView {
  return {
    ...simulationClock(rounds),
    periods: simulationPeriods(rounds),
    resources: simulationResources(world),
    trend: simulationResourceTrend(world, rounds),
  };
}
