/**
 * 酒馆（tavern）「关系与桌风」的纯逻辑（upgrade3 模式体验）。
 *
 * 口径：
 * - 公开关系只来自 `world_state.objects.relationship` 与 **accepted** 的引擎账本条目；
 *   rejected 的关系变化哪怕写得再像真的，也绝不进入公开关系；
 * - 私下风向只来自本回合 `round.memories[].shift`（仅作者可见），且只列出带证据
 *   （quote / reason）的项；证据为空就丢弃，不补写；
 * - 话题、氛围只读 `round.tavern`，缺失返回空串，由组件决定不渲染。
 */
import type { Round, WorldState } from "@/api/theatre";
import {formatStateValue} from "@/utils/playStage";

export interface TavernPublicChange {
  turnId: number;
  seq: number;
  before: string;
  after: string;
  reason: string;
}

export interface TavernPublicRelation {
  target: string;
  current: string;
  reason: string;
  turnId: number;
  changedThisRound: boolean;
  acceptedChanges: TavernPublicChange[];
}

export interface TavernPrivateShift {
  owner: string;
  target: string;
  direction: string;
  quote: string;
  reason: string;
}

export interface TavernRelationsView {
  publicRelations: TavernPublicRelation[];
  privateShifts: TavernPrivateShift[];
}

export interface TavernMeta {
  topic: string;
  atmosphere: string;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** `round.tavern` 的公开话题/氛围；没有就空串（组件据此完全隐藏）。 */
export function tavernMeta(round?: Round | null): TavernMeta {
  const raw = round?.tavern && typeof round.tavern === "object" ? round.tavern : null;
  return {topic: text(raw?.topic), atmosphere: text(raw?.atmosphere)};
}

/**
 * 推导当前可见的关系视图。
 *
 * 1. `objects.relationship` 给出折叠后的当前公开关系（后端唯一真相）；
 * 2. `ledger` 里 `accepted === true && kind === "relationship"` 的条目作为已生效变化：
 *    - 目标已有对象时补充「已生效的变化」历史；
 *    - 旧数据只有账本、没有对象时，用最后一条 accepted 条目作为当前状态；
 * 3. rejected 条目一律忽略，不创建卡片、不进入历史；
 * 4. 私下风向只读本回合 memories[].shift，且必须有 quote 或 reason 证据。
 */
export function tavernRelations(
  world?: WorldState | null,
  round?: Round | null,
): TavernRelationsView {
  const map = new Map<string, TavernPublicRelation>();
  const objects = (world?.objects || {}) as Record<string, Record<string, any>>;
  const relationship = objects.relationship && typeof objects.relationship === "object"
    ? objects.relationship
    : {};

  for (const target of Object.keys(relationship).sort()) {
    const entry = relationship[target];
    if (!entry || typeof entry !== "object") continue;
    const current = formatStateValue(entry.after).trim();
    if (!current) continue;
    map.set(target, {
      target,
      current,
      reason: text(entry.reason),
      turnId: typeof entry.turn_id === "number" && Number.isFinite(entry.turn_id) ? entry.turn_id : 0,
      changedThisRound: !!round && entry.turn_id === round.id,
      acceptedChanges: [],
    });
  }

  const ledger = Array.isArray(world?.ledger) ? world!.ledger : [];
  for (const entry of ledger) {
    if (!entry || entry.accepted !== true || entry.kind !== "relationship") continue;
    const target = text(entry.target);
    if (!target) continue;
    let card = map.get(target);
    if (!card) {
      card = {
        target,
        current: "",
        reason: "",
        turnId: 0,
        changedThisRound: false,
        acceptedChanges: [],
      };
      map.set(target, card);
    }
    const turnId = typeof entry.turn_id === "number" && Number.isFinite(entry.turn_id) ? entry.turn_id : 0;
    const seq = typeof entry.seq === "number" && Number.isFinite(entry.seq) ? entry.seq : 0;
    card.acceptedChanges.push({
      turnId,
      seq,
      before: formatStateValue(entry.before).trim(),
      after: formatStateValue(entry.after).trim(),
      reason: text(entry.reason),
    });
    if (round && entry.turn_id === round.id) card.changedThisRound = true;
    if (!card.turnId) card.turnId = turnId;
  }

  for (const card of map.values()) {
    card.acceptedChanges.sort((a, b) => a.turnId - b.turnId || a.seq - b.seq);
    if (!card.current) {
      const latest = card.acceptedChanges[card.acceptedChanges.length - 1];
      if (latest) {
        card.current = latest.after;
        card.reason = latest.reason;
        card.turnId = latest.turnId || card.turnId;
      }
    }
  }

  const publicRelations = [...map.values()]
    .filter(card => !!card.current)
    .sort((a, b) => {
      if (a.changedThisRound !== b.changedThisRound) return a.changedThisRound ? -1 : 1;
      return a.target.localeCompare(b.target);
    });

  const privateShifts: TavernPrivateShift[] = [];
  const memories = Array.isArray(round?.memories) ? round!.memories : [];
  for (const memory of memories) {
    const shift = memory?.shift;
    if (!shift || typeof shift !== "object") continue;
    const quote = text(shift.quote);
    const reason = text(shift.reason);
    // 只列有证据的私下风向：没有 quote / reason 就不展示，更不补写。
    if (!quote && !reason) continue;
    const target = text(shift.target);
    const direction = text(shift.direction);
    if (!target && !direction) continue;
    privateShifts.push({owner: text(memory.name), target, direction, quote, reason});
  }

  return {publicRelations, privateShifts};
}

export interface TavernSocialMove {
  key: string;
  label: string;
  hint: string;
  action: string;
  speech: string;
  ariaLabel: string;
}

/**
 * 酒馆社交快捷键：只把行动/台词填进输入框，不直接发送。
 * 三个招法覆盖「追问 / 留台阶 / 只碰杯」，最后一个 speech 留空验证「沉默也成立」。
 */
export const TAVERN_SOCIAL_MOVES: readonly TavernSocialMove[] = [
  {
    key: "probe",
    label: "轻轻追问",
    hint: "把话头递回去，不逼问",
    action: "把杯子往对方那边推了推，没有催。",
    speech: "然后呢？你刚才说到一半。",
    ariaLabel: "用「轻轻追问」填入行动和台词",
  },
  {
    key: "grace",
    label: "替对方留台阶",
    hint: "不点破，先把话接住",
    action: "没有点破，只把目光移开，给对方留了一点空白。",
    speech: "不想说也没关系，我们先喝一口。",
    ariaLabel: "用「替对方留台阶」填入行动和台词",
  },
  {
    key: "toast",
    label: "只碰杯不接话",
    hint: "用动作代替回答",
    action: "抬手轻轻碰了一下杯沿，没有说话。",
    speech: "",
    ariaLabel: "用「只碰杯不接话」填入行动",
  },
];
