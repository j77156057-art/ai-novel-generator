import type { NarrativeRuntimeReport } from "@/api/types";

export type NarrativeFinding = {
  key: string;
  label: string;
  status: "repair" | "warn" | "block";
  reasons: string[];
  evidence: string[];
};

const CHECK_LABELS: Record<string, string> = {
  ooc: "人物行为",
  scene_continuity: "场景连续",
  dialogue_repetition: "对白重复",
  dialogue_humanity: "对白节奏",
  personality_collision: "角色声纹",
  knowledge_boundary: "信息边界",
  agency: "角色主动性",
  cards: "剧情卡与道具卡",
};

function text(value: unknown, limit = 180): string {
  if (typeof value === "string") return value.trim().slice(0, limit);
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(item => text(item, 80)).filter(Boolean).join("、").slice(0, limit);
  return "";
}

function evidenceText(value: unknown): string {
  if (typeof value === "string") return value.trim().slice(0, 180);
  if (!value || typeof value !== "object" || Array.isArray(value)) return text(value);
  const row = value as Record<string, unknown>;
  const fields: [string, string][] = [
    ["character", "角色"], ["characters", "角色"], ["boundary", "底线"],
    ["rule", "规则"], ["action", "行为"], ["fact", "信息"],
    ["quote", "对白"], ["place", "地点"], ["from", "原地点"],
    ["to", "新地点"], ["missing", "缺少"], ["sentence", "正文"],
    ["speaker", "人物"], ["pattern", "模式"], ["quotes", "相关对白"], ["suggestion", "建议"],
  ];
  const parts = fields.flatMap(([key, label]) => {
    const valueText = key === "quotes" && Array.isArray(row.quotes)
      ? row.quotes.slice(0, 6).map(quote => text(quote, 24)).filter(Boolean)
        .map(quote => `“${quote}”`).join(" ").slice(0, 85)
      : text(row[key], 100);
    return valueText ? [`${label}：${valueText}`] : [];
  });
  return (parts.length ? parts.join("；") : JSON.stringify(row)).slice(0, 180);
}

export function narrativeRuntimeReview(report?: NarrativeRuntimeReport | null) {
  if (!report) return null;
  const status = String(report.status ?? "").toLowerCase();
  if (status === "unavailable") {
    return {
      status,
      blocked: false,
      unavailable: true,
      summary: report.warning || "叙事运行时复核未完成，请人工核对角色与场景连续性",
      checkedCharacters: null,
      findings: [] as NarrativeFinding[],
    };
  }
  if (!report.checks || typeof report.checks !== "object") return null;
  const findings: NarrativeFinding[] = [];
  for (const [key, value] of Object.entries(report.checks)) {
    if (!value || typeof value !== "object") continue;
    const status = String(value.status ?? "").toLowerCase();
    if (status !== "repair" && status !== "warn" && status !== "block") continue;
    const reasons = Array.isArray(value.reasons) ? value.reasons.map(item => text(item, 220)).filter(Boolean) : [];
    const evidence = Array.isArray(value.evidence) ? value.evidence.map(evidenceText).filter(Boolean).slice(0, 3) : [];
    findings.push({ key, label: CHECK_LABELS[key] ?? key, status, reasons, evidence });
  }
  const summary = status === "block" || report.blocked
    ? "检测到强制设定冲突，需要先处理"
    : findings.some(item => item.status === "repair")
      ? "发现需要复核的剧情问题"
      : findings.length
        ? "有几项写作提醒"
        : status === "pass"
          ? "本次预检未发现明显问题"
          : "本次预检没有可展示的问题";
  const checked = Number(report.summary?.checked_characters);
  return {
    status,
    blocked: Boolean(report.blocked),
    unavailable: false,
    summary,
    checkedCharacters: Number.isFinite(checked) ? checked : null,
    findings,
  };
}

export function narrativeRuntimeRepairInstruction(review: ReturnType<typeof narrativeRuntimeReview>): string {
  if (!review?.findings.length) return "";
  const lines = review.findings.slice(0, 8).map(finding => {
    const detail = finding.reasons.join("、") || finding.label;
    const evidence = finding.evidence.slice(0, 2).join("；");
    return `- ${finding.label}：${detail}${evidence ? `（${evidence}）` : ""}`;
  });
  return [
    "请依据正文叙事预检建议重写本段。保持原有事件顺序、人物核心动机和结尾，不新增未确认设定；逐项核对并修正以下疑点：",
    ...(review.findings.some(item => ["dialogue_humanity", "personality_collision"].includes(item.key))
      ? ["对白建议只供核对。保留有意的呼应、沉默和人物口头习惯，不为凑数补语气词。"] : []),
    ...lines,
  ].join("\n").slice(0, 2200);
}
