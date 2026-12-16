/** 自动接管只执行单张追加正文卡或蒸馏卡，覆盖和未知动作保留人工确认。 */
export function canAutoRunCreativeAction(action: {
  kind: string;
  detail?: Record<string, unknown>;
  body?: Record<string, unknown>;
}): boolean {
  if (action.detail?.destructive || action.body?.destructive) return false;
  if (action.kind === "distill_start") return true;
  return action.kind === "invoke_generation" && action.body?.action === "generate_next";
}
