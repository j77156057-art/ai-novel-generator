/**
 * 世界状态投影的**只读**视图工具（B8）。
 *
 * ## 为什么这里不做「折叠」
 *
 * 折叠（把一条分支上所有 `changes` 折成当前状态）**只存在于后端**
 * （`app/generation/play_world.py::aggregate`）。前端此前自己算了一遍
 * `latestChanges` / `stateGroups`，于是同一份状态有两套口径，长期必然漂移。
 * 这里只做「把后端已经折好的 `world_state.objects` 按 kind 分组 + 渲染成一行字」，
 * 不含任何「后写覆盖前写」的语义。
 */
import type { ObjectEntry, StateChange, WorldState } from "@/api/theatre";

export type StateKind = StateChange["kind"];

/** 六类对象的固定展示顺序（与后端 `OBJECT_KINDS` 一致）。 */
export const STATE_KINDS: StateKind[] = [
  "scene", "character", "relationship", "resource", "rule", "item",
];

export interface StateItem {
  kind: StateKind;
  target: string;
  after: string | Record<string, unknown>;
  reason: string;
  turn_id: number;
  mixed: boolean;
  depleted: boolean;
}

function toItem(kind: StateKind, target: string, entry: ObjectEntry): StateItem {
  return {
    kind,
    target,
    after: entry.after,
    reason: entry.reason ?? "",
    turn_id: Number(entry.turn_id ?? 0),
    mixed: entry.mixed === true,
    depleted: entry.depleted === true,
  };
}

/** 把 `world_state.objects` 摊平成列表（按 kind 固定顺序、target 字典序）。 */
export function stateItems(world?: WorldState | null): StateItem[] {
  const objects = world?.objects;
  if (!objects) return [];
  const out: StateItem[] = [];
  for (const kind of STATE_KINDS) {
    const bucket = objects[kind];
    if (!bucket) continue;
    for (const target of Object.keys(bucket).sort()) {
      const entry = bucket[target];
      if (entry) out.push(toItem(kind, target, entry));
    }
  }
  return out;
}

/** 按 kind 分组（**不是折叠**：后端已经折好，这里只分组）。 */
export function stateGroups(world?: WorldState | null): Record<StateKind, StateItem[]> {
  const groups = Object.fromEntries(
    STATE_KINDS.map(kind => [kind, [] as StateItem[]])) as Record<StateKind, StateItem[]>;
  for (const item of stateItems(world)) groups[item.kind].push(item);
  return groups;
}

/** 状态对象总数（`truncated` 是后端裁掉的条数，不是对象）。 */
export function stateCount(world?: WorldState | null): number {
  return stateItems(world).length;
}

function structured(after: StateItem["after"]): Record<string, unknown> | null {
  return after && typeof after === "object" ? after as Record<string, unknown> : null;
}

/** 结构化数量的一行字：`2张 · 秋`；没有 qty 时返回空串。 */
export function quantityText(item: StateItem): string {
  const data = structured(item.after);
  if (!data) return "";
  const qty = data.qty;
  if (typeof qty !== "number") return "";
  const unit = String(data.unit ?? "");
  const owner = String(data.owner ?? "");
  return [qty + unit, owner].filter(Boolean).join(" · ");
}

/**
 * 一个状态对象的展示文本。
 *
 * `mixed=true`（结构化与自由文本混用）时**必须**显示「数量未跟踪」——
 * 那时余额已经不可信，显示一个具体数字会骗人。
 */
export function stateText(item: StateItem): string {
  const qty = quantityText(item);
  if (item.mixed) return qty ? `${qty} · 数量未跟踪` : "数量未跟踪";
  const data = structured(item.after);
  if (data) {
    if (qty) return qty;
    const skills = data.skills;
    if (skills && typeof skills === "object") {
      const parts = Object.entries(skills as Record<string, number>)
        .map(([name, rank]) => `${name} ${rank}`);
      if (parts.length) return parts.join("、");
    }
    return JSON.stringify(data);
  }
  return String(item.after ?? "");
}

/** 角色条目上的属性/技能（B13 成长写回的结构化 after）。 */
export function characterSheet(item: StateItem): { attributes: Record<string, number>; skills: Record<string, number> } {
  const data = structured(item.after);
  const attributes = (data?.attributes && typeof data.attributes === "object")
    ? data.attributes as Record<string, number> : {};
  const skills = (data?.skills && typeof data.skills === "object")
    ? data.skills as Record<string, number> : {};
  return { attributes, skills };
}
