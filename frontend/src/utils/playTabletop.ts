/**
 * 跑团（tabletop）检定台的纯逻辑（upgrade3 模式体验）。
 *
 * 设计口径：
 * - 结算只读 `round.check`（roll / difficulty / success）与 `round.check_detail`（后端真实明细）；
 * - 旧回合没有 `check_detail` → 只显示三字段并明确「没有明细」，绝不补算属性/技能修正；
 * - 明细里缺失的数值显示为「未记录」，不拿 0 冒充；
 * - `declare` / `previewCheck` 只带作者显式选择的属性或技能，空串不发。
 */
import type {
  CheckDetail,
  CheckOptionAttribute,
  CheckOptionSkill,
  CheckOptions,
  CheckPreviewRequest,
  Round,
  TheatreInput,
} from "@/api/theatre";
import {formatSigned} from "@/utils/playVisual";

const DC_SOURCE_LABELS: Record<string, string> = {
  declared: "明示难度",
  declared_dc: "明示难度",
  dc_table: "技能难度表",
  default: "规则默认",
  default_dc: "规则默认",
  difficulty_tier: "难度档",
};

const RULES_SOURCE_LABELS: Record<string, string> = {
  card: "规则卡",
  rule_card: "规则卡",
  rules_card: "规则卡",
  default: "内置默认规则",
  builtin: "内置默认规则",
  builtin_default: "内置默认规则",
  ruleset: "规则集",
};

const DIFFICULTY_TIER_LABELS: Record<string, string> = {
  default: "标准",
  light: "轻松",
  hard: "困难",
  brutal: "残酷",
};

const hasOwn = (table: Record<string, string>, key: string) =>
  Object.prototype.hasOwnProperty.call(table, key);

/**
 * 来源中文映射；遇到未知来源原样显示，不猜。
 * 已映射的写成「中文（原始值）」，既给中文口径也保留可追溯原始值。
 */
export function checkSourceLabel(kind: "dc" | "rules", raw: unknown): string {
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) return "";
  const table = kind === "dc" ? DC_SOURCE_LABELS : RULES_SOURCE_LABELS;
  const key = value.toLowerCase();
  const hit = hasOwn(table, value) ? table[value] : hasOwn(table, key) ? table[key] : "";
  return hit ? `${hit}（${value}）` : value;
}

export function difficultyTierLabel(tier: unknown): string {
  const value = typeof tier === "string" ? tier.trim() : "";
  if (!value) return "";
  const key = value.toLowerCase();
  return hasOwn(DIFFICULTY_TIER_LABELS, value)
    ? DIFFICULTY_TIER_LABELS[value]
    : hasOwn(DIFFICULTY_TIER_LABELS, key)
      ? DIFFICULTY_TIER_LABELS[key]
      : value;
}

/** 属性下拉项：只拼接后端给的真实值，缺失字段不补。 */
export function attributeOptionLabel(option: CheckOptionAttribute): string {
  const name = typeof option?.name === "string" ? option.name.trim() : "";
  const parts: string[] = [];
  if (typeof option?.value === "number" && Number.isFinite(option.value)) parts.push(String(option.value));
  if (typeof option?.modifier === "number" && Number.isFinite(option.modifier)) {
    parts.push("修正 " + formatSigned(option.modifier));
  }
  if (option?.missing === true) parts.push("角色卡缺省，按规则默认计");
  return parts.length ? `${name}（${parts.join(" · ")}）` : name;
}

/** 技能下拉项：等级 / 修正 / 难度都是后端给的真实值。 */
export function skillOptionLabel(option: CheckOptionSkill): string {
  const name = typeof option?.name === "string" ? option.name.trim() : "";
  const parts: string[] = [];
  if (typeof option?.rank === "number" && Number.isFinite(option.rank)) parts.push(`${option.rank} 级`);
  if (typeof option?.modifier === "number" && Number.isFinite(option.modifier)) {
    parts.push("修正 " + formatSigned(option.modifier));
  }
  if (typeof option?.difficulty === "number" && Number.isFinite(option.difficulty)) {
    parts.push("难度 " + option.difficulty);
  }
  return parts.length ? `${name}（${parts.join(" · ")}）` : name;
}

/** 预览请求体：默认只发 `{actor}`；只有显式选择才带 attribute / skill。 */
export function buildTabletopPreviewBody(
  actor: string,
  attribute?: string,
  skill?: string,
): CheckPreviewRequest {
  const body: CheckPreviewRequest = {actor};
  const attr = typeof attribute === "string" ? attribute.trim() : "";
  const sk = typeof skill === "string" ? skill.trim() : "";
  if (attr) body.attribute = attr;
  if (sk) body.skill = sk;
  return body;
}

/**
 * 回合提交的 `declare`：没有任何显式选择 → `undefined`（请求体里不能出现这个键）；
 * 只带实际选了的键，空串不发送。
 */
export function buildTabletopDeclare(
  attribute?: string,
  skill?: string,
): TheatreInput["declare"] | undefined {
  const attr = typeof attribute === "string" ? attribute.trim() : "";
  const sk = typeof skill === "string" ? skill.trim() : "";
  if (!attr && !sk) return undefined;
  const tabletop: {attribute?: string; skill?: string} = {};
  if (attr) tabletop.attribute = attr;
  if (sk) tabletop.skill = sk;
  return {tabletop};
}

export interface TabletopDetailRow {
  key: string;
  label: string;
  value: string;
}

export interface TabletopGrowth {
  skill: string;
  from: number;
  to: number;
}

export interface TabletopCheckView {
  /** 有 `round.check`（三字段）时为 true。 */
  hasCheck: boolean;
  /** 有 `round.check_detail` 对象时为 true（旧回合为 false）。 */
  hasDetail: boolean;
  /** 有任一检定记录（用于空态判断）。 */
  hasAny: boolean;
  /** 旧回合：只有 check 三字段、没有明细。 */
  legacy: boolean;
  roll: number | null;
  difficulty: number | null;
  success: boolean | null;
  modifier: number | null;
  attribute: string;
  skill: string;
  attrMod: number | null;
  skillMod: number | null;
  total: number | null;
  dcSource: string;
  dcSourceLabel: string;
  rulesSource: string;
  rulesSourceLabel: string;
  growth: TabletopGrowth | null;
  /** 真实明细行：只收后端给了的字段；旧回合没有明细 → 空数组。 */
  detailRows: TabletopDetailRow[];
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function str(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function tabletopCheckView(round?: Round | null): TabletopCheckView {
  const check = round?.check && typeof round.check === "object" ? round.check : null;
  const rawDetail = round?.check_detail;
  const detail: CheckDetail | null =
    rawDetail && typeof rawDetail === "object" && !Array.isArray(rawDetail) ? rawDetail : null;
  const breakdown =
    detail?.breakdown && typeof detail.breakdown === "object" && !Array.isArray(detail.breakdown)
      ? detail.breakdown
      : {};
  const hasCheck = !!check;
  const hasDetail = !!detail;

  const roll = hasCheck ? num(check!.roll) : null;
  const difficulty = hasCheck ? num(check!.difficulty) : null;
  const success = hasCheck && typeof check!.success === "boolean" ? check!.success : null;

  const modifier = hasDetail ? num(detail!.modifier) : null;
  const attribute = hasDetail ? str(detail!.attribute) : "";
  const skill = hasDetail ? str(detail!.skill) : "";
  const attrMod = hasDetail ? num(breakdown.attr_mod) : null;
  const skillMod = hasDetail ? num(breakdown.skill_mod) : null;
  const total = hasDetail ? num(detail!.total) ?? num(breakdown.total) : null;
  const dcSource = hasDetail ? str(detail!.dc_source) || str(breakdown.dc_source) : "";
  const rulesSource = hasDetail ? str(detail!.rules_source) || str(breakdown.rules_source) : "";
  const dcSourceLabel = checkSourceLabel("dc", dcSource);
  const rulesSourceLabel = checkSourceLabel("rules", rulesSource);

  let growth: TabletopGrowth | null = null;
  const rawGrowth = detail?.growth;
  if (rawGrowth && typeof rawGrowth === "object" && !Array.isArray(rawGrowth)) {
    const growthSkill = str(rawGrowth.skill);
    const from = num(rawGrowth.from);
    const to = num(rawGrowth.to);
    if (growthSkill && from !== null && to !== null) growth = {skill: growthSkill, from, to};
  }

  const detailRows: TabletopDetailRow[] = [];
  const push = (key: string, label: string, value: string) => {
    if (value) detailRows.push({key, label, value});
  };
  if (hasDetail) {
    if (modifier !== null) push("modifier", "修正", formatSigned(modifier));
    if (attribute) push("attribute", "属性", attribute);
    if (skill) push("skill", "技能", skill);
    if (attrMod !== null) push("attr_mod", "属性修正", formatSigned(attrMod));
    if (skillMod !== null) push("skill_mod", "技能修正", formatSigned(skillMod));
    if (total !== null) push("total", "总值", String(total));
    if (dcSource) push("dc_source", "难度来源", dcSourceLabel);
    if (rulesSource) push("rules_source", "规则来源", rulesSourceLabel);
  }

  return {
    hasCheck,
    hasDetail,
    hasAny: hasCheck || hasDetail,
    legacy: hasCheck && !hasDetail,
    roll,
    difficulty,
    success,
    modifier,
    attribute,
    skill,
    attrMod,
    skillMod,
    total,
    dcSource,
    dcSourceLabel,
    rulesSource,
    rulesSourceLabel,
    growth,
    detailRows,
  };
}

/** 规则摘要行（仅把后端给的来源/难度档拼成一句，不推断）。 */
export function checkOptionsSummary(options: CheckOptions | null | undefined): string[] {
  if (!options || typeof options !== "object") return [];
  const lines: string[] = [];
  const rules = checkSourceLabel("rules", options.rules_source);
  if (rules) lines.push("规则来源：" + rules);
  const tier = difficultyTierLabel(options.difficulty_tier);
  if (tier) {
    const offset = num(options.difficulty_offset);
    lines.push("难度档：" + tier + (offset !== null && offset !== 0 ? `（DC ${formatSigned(offset)}）` : ""));
  }
  const defaults: string[] = [];
  if (options.default_attribute) defaults.push("默认属性 " + options.default_attribute);
  if (options.default_skill) defaults.push("默认技能 " + options.default_skill);
  if (defaults.length) lines.push(defaults.join(" · "));
  return lines;
}
