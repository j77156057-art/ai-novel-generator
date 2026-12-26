/**
 * 冒险（adventure）「岔路罗盘」的纯逻辑（upgrade3 模式体验）。
 *
 * 只在 `choice_details` 与 `choices` **恰好同长 3**、且 3 条都带合法 approach/risk 时消费；
 * 长度不匹配、缺失或任意一条不合法 → 整体退回纯 A/B/C 文本，绝不编造风险或百分比。
 */
import type { ChoiceDetail } from "@/api/theatre";

export type AdventureApproach = "direct" | "probe" | "detour";
export type AdventureRisk = "low" | "mid" | "high";

export const ADVENTURE_APPROACH_LABELS: Record<AdventureApproach, string> = {
  direct: "直接争取",
  probe: "试探",
  detour: "另辟蹊径",
};

export const ADVENTURE_RISK_LABELS: Record<AdventureRisk, string> = {
  low: "低风险",
  mid: "中风险",
  high: "高风险",
};

export interface AdventureChoiceDetail {
  index: number;
  approach: AdventureApproach;
  approachLabel: string;
  risk: AdventureRisk;
  riskLabel: string;
  stakes: string;
}

function isApproach(value: unknown): value is AdventureApproach {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(ADVENTURE_APPROACH_LABELS, value);
}

function isRisk(value: unknown): value is AdventureRisk {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(ADVENTURE_RISK_LABELS, value);
}

/**
 * 返回与 choices 对齐的 3 条详情；不合法返回 null（调用方据此完全退回旧 A/B/C 文本）。
 * 三处都严格校验：长度 3、每条是对象、approach/risk 都在枚举内；stakes 可选。
 */
export function adventureChoiceDetails(
  choices: unknown,
  details: unknown,
): AdventureChoiceDetail[] | null {
  if (!Array.isArray(choices) || choices.length !== 3) return null;
  if (!Array.isArray(details) || details.length !== 3) return null;
  const out: AdventureChoiceDetail[] = [];
  for (let index = 0; index < 3; index += 1) {
    const raw = details[index] as Partial<ChoiceDetail> | null;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    if (!isApproach(raw.approach) || !isRisk(raw.risk)) return null;
    const stakes = typeof raw.stakes === "string" ? raw.stakes.trim() : "";
    out.push({
      index,
      approach: raw.approach,
      approachLabel: ADVENTURE_APPROACH_LABELS[raw.approach],
      risk: raw.risk,
      riskLabel: ADVENTURE_RISK_LABELS[raw.risk],
      stakes,
    });
  }
  return out;
}
