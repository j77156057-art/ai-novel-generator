/**
 * 思考档位的展示与回填规则（模型设置 / 对话框快捷开关共用）。
 *
 * 后端 `thinking_control` 是渠道知识的唯一来源：前端不硬编码某渠道能选哪些档，
 * 只用这里做「标签翻译 + 当前值兜底 + 换渠道回填默认」。
 */
import type { LlmRoleConfig, LlmThinkingControl } from "@/api/types";

/** 思考档位中文名：内部键（high/medium/low/off/default）不直接展示。 */
export const THINKING_LABELS: Record<string, string> = {
  high: "高",
  medium: "中",
  low: "低",
  xhigh: "极高",
  max: "最高",
  off: "关",
  default: "渠道默认",
  none: "关",
};

export function thinkingLabel(level: string | null | undefined): string {
  const key = (level || "").trim();
  return THINKING_LABELS[key] ?? (key || "默认");
}

/** 当前角色可切换的思考档位；没有开关（mode=none）时为空数组。 */
export function thinkingLevels(cfg: LlmRoleConfig | null | undefined): string[] {
  const ctl = cfg?.thinking_control;
  if (!ctl || ctl.mode === "none") return [];
  const levels = [...(ctl.levels ?? [])];
  const current = (cfg?.thinking || "").trim();
  // 已保存档位不在表里（例如换过模型）也要能显示出来，而不是变成空白。
  if (current && !levels.includes(current)) levels.unshift(current);
  return levels;
}

/** 换渠道时的默认档位：后端按渠道下发（OpenCode Go=off，其余=high）。 */
export function defaultThinkingLevel(control: LlmThinkingControl | null | undefined): string {
  return control?.default || "high";
}

/**
 * 表单当前应使用的思考控制契约：
 * - 若表单仍是当前已保存的渠道+模型 → 用角色配置里的精确 control；
 * - 若用户刚切到其它渠道（尚未保存）→ 用该渠道的 thinking_options，避免拿旧渠道的档位；
 * - 都没有 → 回退到当前角色配置。
 */
export function controlForProvider(
  config: LlmRoleConfig | null | undefined,
  options: Record<string, LlmThinkingControl> | null | undefined,
  provider: string,
  model: string,
): LlmThinkingControl | null {
  if (config && provider === config.provider && model.trim() === (config.model || "")) {
    return config.thinking_control ?? null;
  }
  return options?.[provider] ?? config?.thinking_control ?? null;
}
