/**
 * 文游视觉辅助（upgrade3）：把确定性 SVG / 场景底图安全地放进 CSS，格式化概率与修正。
 * 全部纯函数，无随机源。
 */

/**
 * `sceneBackdrop()` 可能返回 `url(/bindings/x.webp)` 或内联 `<svg…>`。
 * 后者不能直接塞进 CSS `background`：转成 UTF-8 data URI（百分号编码）再包成 `url("…")`。
 */
export function cssBackdrop(art: unknown): string {
  const value = String(art ?? "").trim();
  if (!value) return "none";
  if (/^url\(/i.test(value)) return value;
  return `url("data:image/svg+xml;charset=utf-8,${encodeURIComponent(value)}")`;
}

/** 0..1 的概率 → 百分比文本（不补零、不四舍五入到假精度：整数百分比）。 */
export function formatPercent(probability: unknown): string {
  if (typeof probability !== "number" || !Number.isFinite(probability)) return "";
  const clamped = Math.max(0, Math.min(1, probability));
  return `${Math.round(clamped * 100)}%`;
}

/** 带符号的修正值：`+2` / `-1` / `0`。 */
export function formatSigned(value: unknown): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "";
  return value > 0 ? `+${value}` : String(value);
}

export const RISK_LABELS: Record<string, string> = {
  low: "低风险",
  mid: "中等风险",
  high: "高风险",
};

export function riskLabel(risk: unknown): string {
  return RISK_LABELS[String(risk ?? "")] || "风险未知";
}
