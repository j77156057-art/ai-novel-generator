import type {
  AuthorialContractAudit,
  CreativeFeedbackOut,
  GenerationDelivery,
  GenerationOut,
  GenerationQuality,
  PlanProgressItem,
  PlotEvidenceItem,
} from "@/api/types";
import { generationTarget } from "@/composables/useCreativeFeedback";
import { narrativeRuntimeReview } from "@/utils/narrativeRuntimeReview";
import type { WorldReport } from "@/api/types";

type Segment = Pick<GenerationOut, "id" | "segment_no" | "text_version" | "quality">;
export type Check = {
  label: string; state: "ok" | "issue" | "unknown"; detail: string;
  evidence?: PlotEvidenceItem[];
  targets?: PlanProgressItem[];
  world?: WorldReport;
  continuity?: NonNullable<GenerationQuality["chapter_evidence"]>["continuity_review"];
  delivery?: GenerationDelivery | null;
  contractAudit?: AuthorialContractAudit | null;
};

type Delivery = NonNullable<GenerationQuality["delivery"]>;
type ContractAudit = NonNullable<GenerationQuality["authorial_contract_audit"]>;

const DELIVERY_LAYER_LABELS: Record<string, string> = {
  structure: "结构", continuity: "连续性", authorial: "作者性", finale: "终章", audit: "审计",
};
const MUST_NOT_STATUS_LABELS: Record<string, string> = {
  satisfied: "满足", violated: "违反", uncertain: "无法确认",
};
const REQUIRED_STATUS_LABELS: Record<string, string> = {
  satisfied: "已兑现", violated: "未兑现", uncertain: "无法确认", not_applicable: "不适用",
};
const PRIOR_STATUS_LABELS: Record<string, string> = {
  consistent: "一致", violated: "违反", reacquired: "已重新获得",
  not_referenced: "未提及", uncertain: "无法确认",
};
const FINALE_STATUS_LABELS: Record<string, string> = {
  passed: "通过", failed: "未通过", uncertain: "无法确认",
};
const FACT_CATEGORY_LABELS: Record<string, string> = {
  time: "时间/期限", number: "数字/次数/数量", testimony: "口供/知情断言",
  location: "位置", custody: "持有人",
};
const REPAIR_OUTCOME_LABELS: Record<string, string> = {
  passed: "复验通过", improved: "有改善", failed: "返修失败", disabled: "未启用",
  not_attempted: "未尝试", audit_unavailable: "审计不可用", exception: "返修异常",
};

function deliveryLayerLabel(layer: string): string {
  return DELIVERY_LAYER_LABELS[layer] ?? layer ?? "其他";
}
function deliveryTriText(value: boolean | null | undefined, required: boolean): string {
  if (value === true) return "通过";
  if (value === false) return "未通过";
  return required ? "未评估" : "未启用";
}
function factCategoryLabel(category?: string | null, label?: string | null): string {
  if (label) return label;
  if (category && FACT_CATEGORY_LABELS[category]) return FACT_CATEGORY_LABELS[category];
  return category || "事实";
}
function repairOutcomeLabel(outcome?: string | null): string {
  if (!outcome) return "未知";
  const label = REPAIR_OUTCOME_LABELS[outcome];
  return label ? `${label}（${outcome}）` : outcome;
}
function repairFailed(repair?: { outcome?: string } | null): boolean {
  return repair?.outcome === "failed" || repair?.outcome === "exception";
}
function auditSummaryCount(audit: ContractAudit, key: string): number {
  const value = audit.summary?.[key];
  return typeof value === "number" ? value : 0;
}
function factContinuityIssues(audit: ContractAudit): boolean {
  if (audit.fact_continuity_passed === false) return true;
  if (auditSummaryCount(audit, "fact_contradicted") > 0
    || auditSummaryCount(audit, "fact_uncertain") > 0) return true;
  const factChecks = Array.isArray(audit.prior_fact_checks) ? audit.prior_fact_checks : [];
  if (factChecks.some(row => !["consistent", "updated", "not_referenced"].includes(String(row.status)))) {
    return true;
  }
  const factEvents = Array.isArray(audit.fact_events) ? audit.fact_events : [];
  if (factEvents.some(event => event.evidence_verified === false)) return true;
  return false;
}
function authorialNewFieldIssues(audit: ContractAudit): boolean {
  if (auditSummaryCount(audit, "motif_overused") > 0) return true;
  const focus = Array.isArray(audit.focus_usage) ? audit.focus_usage : [];
  return focus.some(row => row.overused === true);
}
/**
 * 关键事实账本 / 母题上限 / 自动返修的新字段 fail-closed 检查。
 * 即使汇总布尔值（continuity_passed / authorial_passed）漏标，明细仍必须拦住。
 */
function contractNewFieldsPassed(audit: ContractAudit): boolean {
  if (factContinuityIssues(audit)) return false;
  if (authorialNewFieldIssues(audit)) return false;
  if (repairFailed(audit.repair)) return false;
  return true;
}
/** 事实/母题/返修摘要：仅在记录确实带有新字段（或修复记录）时输出，老数据保持原明细。 */
function factAuditSummary(audit: ContractAudit): string | null {
  const checksKnown = Array.isArray(audit.prior_fact_checks);
  const eventsKnown = Array.isArray(audit.fact_events);
  const ledgerKnown = Array.isArray(audit.fact_ledger_after);
  const summary = audit.summary ?? {};
  const summaryKeys = [
    "fact_events", "prior_fact_checks", "fact_ledger_after",
    "fact_contradicted", "fact_uncertain", "motif_overused",
  ];
  const hasSummary = summaryKeys.some(key => Object.hasOwn(summary, key));
  const repair = audit.repair ?? null;
  const evidenceRepair = audit.evidence_repair;
  if (!checksKnown && !eventsKnown && !ledgerKnown
    && !hasSummary && !repair && !evidenceRepair?.attempted) {
    return null;
  }
  const priorFacts = checksKnown ? audit.prior_fact_checks ?? [] : [];
  const factEvents = eventsKnown ? audit.fact_events ?? [] : [];
  const ledger = ledgerKnown ? audit.fact_ledger_after ?? [] : [];
  const focus = Array.isArray(audit.focus_usage) ? audit.focus_usage : [];
  const summaryNumber = (key: string): number | null => {
    const value = summary[key];
    return typeof value === "number" ? value : null;
  };
  const ledgerCount = ledgerKnown ? ledger.length : (summaryNumber("fact_ledger_after") ?? 0);
  const eventCount = eventsKnown ? factEvents.length : (summaryNumber("fact_events") ?? 0);
  const checkCount = checksKnown ? priorFacts.length : (summaryNumber("prior_fact_checks") ?? 0);
  const contradicted = checksKnown
    ? priorFacts.filter(row => row.status === "contradicted").length
    : (summaryNumber("fact_contradicted") ?? 0);
  const uncertain = checksKnown
    ? priorFacts.filter(row => row.status === "uncertain").length
    : (summaryNumber("fact_uncertain") ?? 0);
  const overused = focus.length
    ? focus.filter(row => row.overused === true).length
    : (summaryNumber("motif_overused") ?? 0);
  const parts = [
    `事实账本：${ledgerCount} 条记录`,
    `事实事件 ${eventCount} / 前序核对 ${checkCount}`,
    `事实冲突 ${contradicted} / 不确定 ${uncertain}`,
    `母题超限 ${overused}`,
  ];
  if (repair) {
    const outcomeLabel = REPAIR_OUTCOME_LABELS[repair.outcome] ?? repair.outcome;
    parts.push(`自动返修 ${repair.rounds} 轮 outcome=${repair.outcome}（${outcomeLabel}）`);
  }
  if (evidenceRepair?.attempted) {
    parts.push(`证据定位修复${evidenceRepair.applied ? "已采用" : "未采用"}`);
  }
  return parts.join("；");
}
function blockingLine(item: {
  layer: string; code?: string; message?: string; evidence?: string; reason?: string; prior_evidence?: string;
}): string {
  const head = `${deliveryLayerLabel(item.layer)}：${item.message || item.code || "验收阻断"}`;
  const reason = item.reason ? `（${item.reason}）` : "";
  const evidence = item.evidence ? `；原文证据「${item.evidence}」` : "";
  const prior = item.prior_evidence ? `；前章证据「${item.prior_evidence}」` : "";
  return `${head}${reason}${evidence}${prior}`;
}

/**
 * 最终交付是否真正通过：以 final_delivery_passed 为准，同时拦住显式失败的层、
 * 阻断项或未完成的审计（fail-closed，连续性/终章失败绝不放行）。
 */
function deliveryPassed(delivery: Delivery | null | undefined, audit?: ContractAudit | null): boolean {
  if (!delivery || delivery.final_delivery_passed !== true) return false;
  if (delivery.structure_passed === false) return false;
  if (delivery.continuity_passed === false || delivery.fact_continuity_passed === false) return false;
  if (delivery.authorial_passed === false) return false;
  if (delivery.finale_passed === false) return false;
  if (delivery.finale_required && delivery.finale_passed !== true) return false;
  if (delivery.audit_required && delivery.audit_status !== "reviewed") return false;
  if ((delivery.blocking?.length ?? 0) > 0) return false;
  if (repairFailed(delivery.repair)) return false;
  if (audit) {
    if (delivery.audit_required && audit.status !== "reviewed") return false;
    if ((audit.blocking?.length ?? 0) > 0) return false;
    if (audit.continuity_passed === false || audit.authorial_passed === false || audit.finale_passed === false) {
      return false;
    }
    if (!contractNewFieldsPassed(audit)) return false;
  }
  return true;
}

function contractAuditPassed(audit: ContractAudit): boolean {
  if (audit.status !== "reviewed") return false;
  const mustNotResults = Array.isArray(audit.must_not_results) ? audit.must_not_results : [];
  const configuredMustNot = Array.isArray(audit.must_not) ? audit.must_not : [];
  if (audit.must_not_passed === false) return false;
  if (configuredMustNot.length > 0 && mustNotResults.length === 0) return false;
  if (mustNotResults.some(row => row.status !== "satisfied" || row.evidence_verified === false)) return false;
  if (audit.required_change_passed === false) return false;
  const required = audit.required_change_check;
  if (audit.required_change) {
    if (!required || required.status !== "satisfied" || required.evidence_verified === false) return false;
  } else if (required && required.status !== "not_applicable" && required.status !== "satisfied") {
    return false;
  }
  if (audit.continuity_passed === false || audit.authorial_passed === false || audit.finale_passed === false) {
    return false;
  }
  if (!contractNewFieldsPassed(audit)) return false;
  const prior = Array.isArray(audit.prior_state_checks) ? audit.prior_state_checks : [];
  if (prior.some(row => !["consistent", "reacquired", "not_referenced"].includes(row.status))) return false;
  const events = Array.isArray(audit.state_events) ? audit.state_events : [];
  if (events.some(event => event.evidence_verified === false)) return false;
  if (audit.finale_gate) {
    if (audit.finale_gate.status !== "passed" || audit.finale_gate.passed !== true) return false;
    if ((audit.finale_gate.checks ?? []).some(row => row.status !== "passed" || row.evidence_verified === false)) {
      return false;
    }
  }
  if ((audit.blocking?.length ?? 0) > 0) return false;
  return true;
}

function deliveryCheck(delivery: Delivery, audit?: ContractAudit | null): Check {
  const label = "最终交付";
  const passed = deliveryPassed(delivery, audit);
  const auditRequired = delivery.audit_required === true;
  const structure = delivery.structure_passed === true ? "结构通过"
    : delivery.structure_passed === false ? "结构未通过" : "结构未评估";
  const factContinuityFailed = delivery.fact_continuity_passed === false
    || Boolean(audit && factContinuityIssues(audit));
  const continuity = `连续性${deliveryTriText(
    factContinuityFailed ? false : delivery.continuity_passed,
    auditRequired,
  )}`;
  const authorialFailed = delivery.authorial_passed === false
    || Boolean(audit && authorialNewFieldIssues(audit));
  const authorial = `作者性${deliveryTriText(
    authorialFailed ? false : delivery.authorial_passed,
    auditRequired,
  )}`;
  const finale = !delivery.finale_required
    ? "终章收束门未启用"
    : `终章收束门${deliveryTriText(delivery.finale_passed, true)}`;
  const literary = "文学表现未自动评估/需人工评审";
  const layers = [structure, continuity, authorial, finale, literary].join(" · ");
  const blocking = delivery.blocking?.length
    ? delivery.blocking
    : (audit?.blocking ?? []);
  if (passed) {
    const caveat = delivery.status === "structure_only" || !auditRequired
      ? "（仅结构闸门口径，未启用章节合同验收，不代表连续性或文学表现已验收）"
      : "";
    return {
      label,
      state: "ok",
      detail: `最终交付通过${caveat}：${layers}。`,
      delivery,
      contractAudit: audit ?? undefined,
    };
  }
  const summary = blocking.slice(0, 4).map(blockingLine);
  const more = blocking.length > 4 ? `；另有 ${blocking.length - 4} 项阻断` : "";
  const reasons = summary.length
    ? `阻断（${blocking.length}）：${summary.join("；")}${more}`
    : (audit || delivery.audit_status !== "reviewed" ? "详见章节合同验收" : "未提供阻断明细");
  return {
    label,
    state: "issue",
    detail: `最终交付未通过：${layers}。${reasons}。`,
    delivery,
    contractAudit: audit ?? undefined,
  };
}

function contractAuditCheck(audit: ContractAudit): Check {
  const label = "章节合同验收";
  const passed = contractAuditPassed(audit);
  const mustNotResults = Array.isArray(audit.must_not_results) ? audit.must_not_results : [];
  const configuredMustNot = Array.isArray(audit.must_not) ? audit.must_not : [];
  const violations = mustNotResults.filter(row => row.status !== "satisfied");
  const satisfied = mustNotResults.length - violations.length;
  const required = audit.required_change_check;
  const prior = Array.isArray(audit.prior_state_checks) ? audit.prior_state_checks : [];
  const events = Array.isArray(audit.state_events) ? audit.state_events : [];
  const factChecks = Array.isArray(audit.prior_fact_checks) ? audit.prior_fact_checks : [];
  const factEvents = Array.isArray(audit.fact_events) ? audit.fact_events : [];
  const focusUsage = Array.isArray(audit.focus_usage) ? audit.focus_usage : [];
  const finale = audit.finale_gate;
  const auditSummary = factAuditSummary(audit);
  if (passed) {
    const requiredText = audit.required_change
      ? "required_change 已核对"
      : "required_change 已核对（本章未设置）";
    const detailParts = [
      `must_not ${satisfied}/${mustNotResults.length}`,
      requiredText,
      "不可逆状态无冲突",
    ];
    if (auditSummary) detailParts.push(auditSummary);
    detailParts.push(finale ? "终章门通过" : "终章门未启用");
    return {
      label,
      state: "ok",
      detail: detailParts.join("、"),
      contractAudit: audit,
    };
  }
  const reasons: string[] = [];
  const coveredBlocking = new Set<string>();
  if (audit.status !== "reviewed") {
    reasons.push(audit.status === "unavailable"
      ? "验收未完成，不能交付：章节合同验收暂不可用（unavailable）"
      : "验收未完成，不能交付：章节合同验收结果格式或证据无效（invalid_evidence）");
    if (audit.error) reasons.push(`错误：${audit.error}`);
  }
  for (const row of violations) {
    reasons.push(
      `must_not ${row.id}「${row.text}」${MUST_NOT_STATUS_LABELS[row.status] ?? row.status}`
      + (row.evidence ? `，证据「${row.evidence}」` : "，未提供原文证据")
      + (row.evidence_verified === false ? "（未核验）" : "")
      + (row.reason ? `；${row.reason}` : ""),
    );
  }
  for (const row of mustNotResults) {
    if (row.status === "satisfied" && row.evidence_verified === false) {
      reasons.push(
        `must_not ${row.id}「${row.text}」声称满足但原文证据未核验`
        + (row.evidence ? `，证据「${row.evidence}」` : ""),
      );
    }
  }
  if (configuredMustNot.length > mustNotResults.length) {
    reasons.push(`must_not 有 ${configuredMustNot.length - mustNotResults.length} 条未返回结果（按未通过处理）`);
  }
  if (audit.must_not_passed === false && violations.length === 0) {
    reasons.push("must_not 未通过");
  }
  if (audit.required_change) {
    if (!required || required.status !== "satisfied" || required.evidence_verified === false) {
      const status = required?.status ?? "uncertain";
      reasons.push(
        `required_change「${audit.required_change}」${REQUIRED_STATUS_LABELS[status] ?? status}`
        + (required?.evidence ? `，证据「${required.evidence}」` : "，未提供原文证据")
        + (required?.evidence_verified === false ? "（未核验）" : "")
        + (required?.reason ? `；${required.reason}` : ""),
      );
    }
  } else if (required && required.status !== "not_applicable" && required.status !== "satisfied") {
    reasons.push(`required_change 核对${REQUIRED_STATUS_LABELS[required.status] ?? required.status}${required.reason ? `：${required.reason}` : ""}`);
  }
  for (const row of prior) {
    if (row.status !== "violated" && row.status !== "uncertain") continue;
    const statusText = PRIOR_STATUS_LABELS[row.status] ?? row.status;
    reasons.push(
      `连续性${statusText}：${row.subject}（第 ${row.prior_chapter ?? "?"} 章「${row.prior_state || "?"}」）`
      + `本章${statusText}`
      + (row.evidence ? `，证据「${row.evidence}」` : "，未提供原文证据")
      + (row.evidence_verified === false ? "（未核验）" : "")
      + (row.prior_evidence ? `；前章证据「${row.prior_evidence}」` : "")
      + (row.reason ? `；${row.reason}` : ""),
    );
  }
  for (const event of events) {
    if (event.evidence_verified !== false) continue;
    reasons.push(
      `连续性：状态事件「${event.subject} / ${event.resulting_state || event.action}」证据未核验`
      + (event.evidence ? `「${event.evidence}」` : "（无原文证据）"),
    );
  }
  let factProblem = false;
  for (const row of factChecks) {
    if (row.status !== "contradicted" && row.status !== "uncertain") continue;
    const category = factCategoryLabel(row.category, row.category_label);
    const holder = row.category === "custody" ? `（持有人：${row.holder ?? ""}）` : "";
    const message = row.status === "contradicted"
      ? `事实冲突（${category}）：${row.subject} 第 ${row.prior_chapter ?? "?"} 章为“${row.value ?? "?"}”${holder}，本章出现冲突且无明确更新过程`
      : `事实无法确认（${category}）：${row.subject} 第 ${row.prior_chapter ?? "?"} 章为“${row.value ?? "?"}”${holder}`;
    reasons.push(
      `连续性：${message}`
      + (row.evidence ? `，证据「${row.evidence}」` : "，未提供原文证据")
      + (row.evidence_verified === false ? "（未核验）" : "")
      + (row.prior_evidence ? `；前章证据「${row.prior_evidence}」` : "")
      + (row.reason ? `；${row.reason}` : ""),
    );
    coveredBlocking.add(`${row.status === "contradicted" ? "fact_contradicted" : "fact_uncertain"}::${row.entry_id}`);
    factProblem = true;
  }
  for (const event of factEvents) {
    if (event.evidence_verified !== false) continue;
    reasons.push(
      `连续性：事实事件「${factCategoryLabel(event.category)}·${event.subject}=${event.value}」证据未核验`
      + (event.evidence ? `，证据「${event.evidence}」` : "（无原文证据）"),
    );
    coveredBlocking.add(`fact_event_evidence_invalid::${event.id ?? ""}`);
    factProblem = true;
  }
  for (const row of focusUsage) {
    if (row.overused !== true) continue;
    const cap = row.motif_cap ?? audit.motif_cap ?? "?";
    reasons.push(
      `作者性：焦点母题超出上限：${row.entry_id} 在正文出现 ${row.mention_count ?? "?"} 次（上限 ${cap} 次）`
      + (row.evidence ? `，证据「${row.evidence}」` : "")
      + (row.reason ? `；${row.reason}` : row.change_note ? `；${row.change_note}` : ""),
    );
    coveredBlocking.add(`motif_cap_exceeded::${row.entry_id}`);
  }
  const summaryFactProblems = auditSummaryCount(audit, "fact_contradicted")
    + auditSummaryCount(audit, "fact_uncertain") > 0;
  if ((audit.fact_continuity_passed === false || summaryFactProblems) && !factProblem) {
    reasons.push("事实连续性未通过（关键事实账本存在冲突、不确定或证据未核验）");
    factProblem = true;
  }
  const summaryOverused = auditSummaryCount(audit, "motif_overused");
  if (summaryOverused > 0 && !focusUsage.some(row => row.overused === true)) {
    reasons.push(`作者性：焦点母题超出上限（${summaryOverused} 项）`);
  }
  if (audit.continuity_passed === false
    && !prior.some(row => row.status === "violated" || row.status === "uncertain")
    && !events.some(event => event.evidence_verified === false)
    && !factProblem) {
    reasons.push("连续性未通过（不可逆状态或证据核验存在冲突）");
  }
  if (finale) {
    const badChecks = Array.isArray(finale.checks)
      ? finale.checks.filter(row => row.status !== "passed" || row.evidence_verified === false)
      : [];
    if (finale.status !== "passed" || finale.passed !== true || badChecks.length) {
      if (badChecks.length) {
        for (const row of badChecks) {
          reasons.push(
            `终章门「${row.label}」${FINALE_STATUS_LABELS[row.status] ?? row.status}`
            + (row.evidence ? `，证据「${row.evidence}」` : "，未提供原文证据")
            + (row.evidence_verified === false ? "（未核验）" : "")
            + (row.reason ? `；${row.reason}` : ""),
          );
        }
      } else {
        reasons.push(`终章门${finale.status === "unavailable" ? "未完成" : "未通过"}（${finale.status}）`);
      }
    }
  } else if (audit.finale_passed === false) {
    reasons.push("终章门未通过");
  }
  // 汇总标志与明细不一致时（例如只有总结布尔值失败），仍把失败层说清楚。
  if (audit.must_not_passed === false && !reasons.some(reason => reason.includes("must_not"))) {
    reasons.push("must_not 未通过");
  }
  if (audit.required_change_passed === false && audit.required_change
    && !reasons.some(reason => reason.includes("required_change"))) {
    reasons.push("required_change 未通过");
  }
  if (audit.continuity_passed === false && !reasons.some(reason => reason.includes("连续性"))) {
    reasons.push("连续性未通过（不可逆状态或证据核验存在冲突）");
  }
  if (audit.authorial_passed === false && !reasons.some(reason => reason.includes("作者性"))) {
    reasons.push("作者性未通过");
  }
  if (audit.finale_passed === false && !reasons.some(reason => reason.includes("终章"))) {
    reasons.push("终章门未通过");
  }
  const failedRepair = audit.repair;
  if (repairFailed(failedRepair) && failedRepair) {
    reasons.push(
      `自动返修未通过：${failedRepair.rounds} 轮，阻断 ${failedRepair.initial_blocking ?? "?"} → ${failedRepair.final_blocking ?? "?"}`
      + (failedRepair.text_changed ? "，正文已改" : "，正文未改")
      + `（${repairOutcomeLabel(failedRepair.outcome)}）`,
    );
  }
  const evidenceRepair = audit.evidence_repair;
  if (evidenceRepair?.attempted && evidenceRepair.applied !== true) {
    reasons.push(
      "证据定位修复未采用"
      + (evidenceRepair.error ? `：${evidenceRepair.error}` : evidenceRepair.note ? `：${evidenceRepair.note}` : ""),
    );
  }
  for (const item of audit.blocking ?? []) {
    if (coveredBlocking.has(`${item.code}::${item.ref ?? ""}`)) continue;
    if (!reasons.some(reason => item.message && reason.includes(item.message))) {
      reasons.push(blockingLine(item));
    }
  }
  if (audit.status === "reviewed" && reasons.length === 0) {
    reasons.push("验收未通过（原因未明）");
  }
  if (auditSummary) reasons.push(auditSummary);
  return {
    label,
    state: "issue",
    detail: reasons.join("；"),
    contractAudit: audit,
  };
}

function worldCheck(world: WorldReport): Check {
  const label = "场记";
  if (world.status !== "reviewed" || !Array.isArray(world.conflicts) || !Array.isArray(world.facts)
    || !world.conflicts.every(c => c?.before?.quote && c.after?.quote && c.reason)
    || (world.links !== undefined && (!Array.isArray(world.links)
      || !world.links.every(link => link?.before?.quote && link.after?.quote && Array.isArray(link.subjects))))
    || !world.facts.every(f => f?.source?.quote)) {
    const messages: Record<string, string> = {
      stale: "正文已更新，旧场记已停用", insufficient_history: "没有连续且唯一的前章正文",
      too_long: "正文合计超过 6 万字符，已跳过", unavailable: "场记暂不可用",
    };
    return { label, state: "unknown", detail: Object.hasOwn(messages, world.status)
      ? messages[world.status] : "场记证据未通过核验" };
  }
  const count = world.conflicts.length;
  const scene = world.rehearsal;
  const issue = scene?.check === "issue" && !!scene.source?.quote;
  const skipped = scene && scene.status !== "not_applicable"
    && (scene.status !== "simulated" || !issue && scene.check !== "clear");
  const detail = [count ? `${count} 处疑点` : issue ? "动作前提待核实" : "未发现明确冲突",
    `${world.facts.length} 条原文记录`,
    scene?.steps && `写前推演 ${scene.steps} 步`,
    scene?.check === "unavailable" ? "动作复核未完成" : skipped ? "写前推演未采用" : "",
    count && issue && "动作前提待核实",
    world.links?.length && `${world.links.length} 处转折`,
    world.rejected && `${world.rejected} 项未核实`].filter(Boolean).join(" · ");
  return { label, detail, world, state: count || issue ? "issue" : world.rejected || skipped ? "unknown" : "ok" };
}

function planCheck(plan: NonNullable<GenerationQuality["plan_progress"]>): Check {
  const label = "总纲对照";
  const messages: Record<string, string> = {
    stale: "总纲或正文有改动，旧结论已停用",
    insufficient_history: "缺少可唯一定位的连续单章",
    too_long: "本次正文超过 6 万字符，已跳过",
    unavailable: "审校模型暂不可用",
  };
  const items = plan.items;
  if (plan.status !== "reviewed" || !Array.isArray(items) || !items.length
    || !items.every(item => item?.goal && item.reason && Number.isInteger(item.due)
      && (item.status === "uncertain" || (["met", "blocked"].includes(item.status)
        && Number.isInteger(item.chapter) && item.quote?.trim())))) {
    return { label, state: "unknown", detail: Object.hasOwn(messages, plan.status)
      ? messages[plan.status] : "总纲判断或引文未通过核验" };
  }
  const blocked = items.filter(i => i.status === "blocked");
  const met = items.filter(i => i.status === "met");
  const uncertain = items.filter(i => i.status === "uncertain");
  const detail = [`第${plan.start}–${plan.end}章`, `${met.length} 项已兑现`,
    blocked.length && `${blocked.length} 项受阻`, uncertain.length && `${uncertain.length} 项待核对`,
    plan.omitted && `${plan.omitted} 项未检查`].filter(Boolean).join(" · ");
  return { label, targets: [...blocked, ...uncertain, ...met], detail,
    state: blocked.length ? "issue" : uncertain.length || plan.omitted ? "unknown" : "ok" };
}

function chapterEvidenceCheck(review: NonNullable<GenerationQuality["chapter_evidence"]>): Check {
  const label = "伏笔验收";
  const messages: Record<string, string> = {
    stale: "正文或总纲已有改动，旧证据已停用",
    ambiguous: "同章有多段或跨章稿件，本次未自动核验",
    too_long: "超出单次伏笔验收范围，未做自动判定",
    unavailable: "暂未取得可核对的原文证据",
  };
  if (!review.items?.length || !["passed", "repaired", "review"].includes(review.status)) {
    return { label, state: "unknown", detail: Object.hasOwn(messages, review.status)
      ? messages[review.status] : "当前没有可用的核验记录" };
  }
  const needsReview = review.items.filter(i => i.state === "missing" || i.state === "violated");
  const uncertain = review.items.filter(i => i.state === "uncertain");
  const history = review.knowledge_sources ?? [];
  const unverifiedHistory = history.filter(source => source.state !== "met");
  const examples = (needsReview.length ? needsReview : uncertain.length ? uncertain : review.items)
    .slice(0, 2).map(item => {
      const quote = item.sources?.[0];
      return `「${item.thread}」${item.reason}${quote ? `（第 ${quote.paragraph} 段「${quote.quote}」）` : ""}`;
    });
  const provenance = unverifiedHistory.length ? `历史知情依据 ${unverifiedHistory.length} 条待核对` : "";
  const summary = review.status === "repaired" ? `已局部返修 ${review.paragraphs?.length ?? 0} 段并复验`
    : review.repair === "evidence_review" ? `${needsReview.length} 项待处理，线索证据需核对，已保留现稿`
    : needsReview.length ? `${needsReview.length} 项待处理，已保留现稿`
    : uncertain.length ? `${uncertain.length} 项仍待确认` : `${review.items.length} 项已核对`;
  return { label, state: needsReview.length ? "issue" : uncertain.length || unverifiedHistory.length ? "unknown" : "ok",
    detail: [summary, provenance, ...examples].filter(Boolean).join(" · ") };
}

function chapterContinuityCheck(
  review: NonNullable<GenerationQuality["chapter_evidence"]>["continuity_review"],
): Check | null {
  if (!review) return null;
  const label = "跨章连续性";
  const checks = Array.isArray(review.checks) ? review.checks : [];
  const confirmed = checks.filter(item => ["high", "medium", "low"].includes(item.severity));
  const uncertain = checks.filter(item => item.severity === "uncertain");
  if (review.status === "unavailable" || review.status === "ambiguous") {
    return { label, state: "unknown", detail: review.status === "ambiguous"
      ? "前章正文不唯一，未执行跨章核对" : "跨章核对暂不可用" };
  }
  if (!["passed", "review"].includes(review.status)) return null;
  const severityLabel: Record<string, string> = { high: "明确冲突", medium: "较强疑点", low: "轻微疑点", uncertain: "待确认" };
  const kindLabel: Record<string, string> = {
    object_state: "物件状态", space: "空间与路线", sequence: "行动顺序", knowledge: "知情边界", other: "其他事实",
  };
  const detail = checks.slice(0, 4).map(item => {
    const severity = severityLabel[item.severity] ?? "待核对";
    const kind = kindLabel[item.kind] ?? "连续性";
    const before = item.prior_sources?.[0]?.quote;
    const after = item.sources?.[0]?.quote;
    return [`${severity} · ${kind}`, item.reason,
      before && `第 ${review.prior_chapter ?? "前"} 章「${before}」`,
      after && `第 ${review.chapter ?? "本"} 章「${after}」`].filter(Boolean).join("：");
  });
  if (!checks.length) return { label, state: "ok", detail: "未发现有原文依据的跨章事实冲突" };
  return { label, state: confirmed.length ? "issue" : "unknown",
    detail: [`对照第 ${review.prior_chapter ?? "前"} 章与第 ${review.chapter ?? "本"} 章`,
      `${confirmed.length} 处有疑点`, uncertain.length && `${uncertain.length} 处信息不足`, ...detail].filter(Boolean).join(" · "),
    continuity: review };
}

function recallCheck(r: NonNullable<GenerationQuality["recall_revision"]>): Check {
  const label = "旧句复用";
  if (r.status === "stale") return { label, state: "unknown", detail: "稿件或来源已更新，旧验收已失效" };
  const approaches = { action: "动作", motive: "人物动机", voice: "对白", consequence: "剧情推进" };
  const count = r.attempted && r.passed != null ? `试写 ${r.attempted} 稿，${r.passed} 稿通过复核。` : "";
  if (r.status === "accepted" && typeof r.before === "number" && typeof r.after === "number") {
    const choice = r.selected ? `采用侧重${approaches[r.selected]}的版本` : "已返修";
    return { label, state: "ok", detail: `${count}${choice}，连续重复从 ${r.before} 字降至 ${r.after} 字。事实、衔接与推进已复核` };
  }
  const axes = { facts: "事实", transition: "场景衔接", progress: "剧情推进" };
  const failed = r.failed?.map(key => axes[key]).join("、");
  const reasons: Record<string, string> = {
    rejected: `${failed || "改稿"}未通过复核`, reported: "仅提示",
    repeated: "改稿仍重复", format: "改稿篇幅或格式不符", invalid: "验收依据不足",
    unavailable: "返修暂不可用", declined: "终审未选中合适的改稿",
  };
  if (!r.before) return { label, state: "unknown", detail: "未能完成旧句检查" };
  return { label, state: "issue", detail: `与场记原文连续重复 ${r.before} 字。${count}保留原稿，${reasons[r.status] || "待核对"}` };
}

/**
 * L1：正文卡片上**常驻的一行**文风引擎状态。
 *
 * 只读 `quality.deslop`，不编造：老行没有这个键 → 「未触发」。
 * 「还原这一段」按钮不在这里（L3 折叠节内，不常驻）。
 */
export function deslopLine(q?: GenerationQuality | null): string {
  const d = q?.deslop;
  if (!d) return "文风引擎：未触发";
  if (d.restored) return "文风引擎：已还原为原稿";
  // `rounds` 只在**真的采纳**后自增；`rewrite` 是**最后一轮**的结果
  // （ARCH §2.4.3）。「正文有没有被改过」只能看 `rounds > 0`，不能看
  // `rewrite.applied` —— 否则「前两轮改了、第三轮被护栏拒」会被显示成
  // 「已保留原稿」（与事实相反）。
  const rounds = Number(d.rounds ?? 0);
  const lastRejected = d.rewrite?.applied === false;
  if (rounds === 0) {
    // N2：跑过但一轮都没采纳 ≠ 「未触发」，把护栏拒绝如实说出来。
    if (lastRejected || (d.rounds_detail ?? []).some(item => item.applied === false)) {
      return "文风引擎：未改写，已保留原稿";
    }
    return d.mode === "report" ? "文风引擎：只报告，未改写" : "文风引擎：未触发";
  }
  const before = d.before_score ?? d.rounds_detail?.[0]?.before_score;
  const after = d.after_score ?? d.rounds_detail?.[d.rounds_detail.length - 1]?.after_score;
  const tail = lastRejected ? "（末轮未采纳）" : "";
  return `文风引擎：改写 ${rounds} 轮，AI 味 ${before ?? "?"} → ${after ?? "?"}${tail}`;
}

function deslopCheck(d: NonNullable<GenerationQuality["deslop"]>): Check {
  const label = "文风引擎";
  const rounds = Number(d.rounds ?? 0);
  const labels = (d.rules ?? []).slice(0, 3).map(item => item.label).filter(Boolean);
  const reasons = (d.rounds_detail ?? [])
    .filter(item => item.applied === false && item.reason)
    .map(item => `第 ${item.round} 轮${item.reason}`);
  const detail = [
    deslopLine({ deslop: d } as GenerationQuality).replace("文风引擎：", ""),
    labels.length ? `触发：${labels.join("、")}` : "",
    reasons.length ? `护栏拒绝：${reasons.join("；")}` : "",
    d.stop_reason ? `停止原因：${d.stop_reason}` : "",
  ].filter(Boolean).join(" · ");
  if (d.restored) return { label, state: "unknown", detail };
  // 采纳过轮次即正文已改；末轮被护栏拒只是「停手」，不是「原稿未动」。
  return { label, state: rounds > 0 ? "ok" : "unknown", detail };
}

function checks(q?: GenerationQuality | null): Check[] {
  const results: Check[] = [];
  // 新字段优先：最终交付 / 章节合同验收排在最前，阻断时先于旧检查被看到。
  if (q?.delivery) results.push(deliveryCheck(q.delivery, q.authorial_contract_audit));
  if (q?.authorial_contract_audit) results.push(contractAuditCheck(q.authorial_contract_audit));
  function verdict(label: string, report: Record<string, unknown> | undefined, issues: Record<string, string>) {
    const code = String(report?.verdict ?? "");
    const issue = Object.hasOwn(issues, code) ? issues[code] : undefined;
    const skipped = code === "skipped_short" ? "文本过短，已跳过" : code === "not_applicable" ? "不适用" : "未检测";
    results.push({
      label, state: issue ? "issue" : code === "ok" ? "ok" : "unknown",
      detail: issue || (code === "ok" ? "未发现问题" : skipped),
    });
  }
  verdict("重复", q?.repetition, { degenerate: "相似句段过多，建议合并重复描写" });
  verdict("篇幅", q?.length, { short: "篇幅偏短，可补充关键场景", long: "篇幅偏长，可精简过渡" });
  verdict("文体", q?.summary_style, { summary_style: "叙述接近梗概，可改成具体动作与对白" });
  const calibration = q?.implicit_ai_detection?.calibration;
  const sceneCalibration = q?.implicit_ai_detection?.scene_calibration;
  if (sceneCalibration?.status === "calibrated") {
    const sceneMetrics = Object.values(sceneCalibration.metrics ?? {});
    const sceneIssues = sceneMetrics.filter(item => item?.severity === "high");
    results.push({
      label: "场景文风",
      state: sceneIssues.length ? "issue" : "ok",
      detail: `${sceneCalibration.scene || "当前场景"}${sceneCalibration.fallback ? "（使用通用档案）" : ""}：${sceneIssues.length
        ? `${sceneIssues.slice(0, 2).map(item => item.label || "指标").join("、")}偏离参考分布`
        : "主要指标在场景参考范围内"}`,
    });
  }
  const trend = q?.implicit_ai_detection?.calibration_trend;
  if (trend?.status === "drifting") {
    const dimensions = (trend.drift_dimensions ?? []).slice(0, 3);
    results.push({ label: "文风趋势", state: "issue",
      detail: `连续 ${trend.sample_count ?? 0} 段${dimensions.length ? `在${dimensions.join("、")}上` : "出现"}偏离参考分布${trend.suggestions?.length ? `；建议：${trend.suggestions[0]}` : ""}` });
  } else if (trend?.status === "trend_unknown") {
    results.push({ label: "文风趋势", state: "unknown", detail: "连续样本不足，暂不判断趋势" });
  }
  if (calibration) {
    const metrics = Object.values(calibration.metrics ?? {});
    const severe = metrics.filter(item => item?.severity === "high");
    const review = metrics.filter(item => item?.severity === "review");
    if (calibration.status === "baseline_unknown") {
      results.push({ label: "文风校准", state: "unknown", detail: "参考样本不足，暂不判断偏离" });
    } else if (severe.length || review.length) {
      const labels = [...severe, ...review].slice(0, 3).map(item => item.label || "文风指标");
      results.push({ label: "文风校准", state: severe.length ? "issue" : "unknown",
        detail: `${labels.join("、")}偏离参考分布${calibration.suggestions?.length ? `；建议：${calibration.suggestions[0]}` : ""}` });
    } else {
      results.push({ label: "文风校准", state: "ok", detail: "主要节奏指标在参考分布内" });
    }
  }
  if (q?.world_state) results.push(worldCheck(q.world_state));
  if (q?.recall_revision) results.push(recallCheck(q.recall_revision));
  if (q?.plan_progress) results.push(planCheck(q.plan_progress));
  if (q?.chapter_evidence) {
    results.push(chapterEvidenceCheck(q.chapter_evidence));
    const continuity = chapterContinuityCheck(q.chapter_evidence.continuity_review);
    if (continuity) results.push(continuity);
  }
  const plot = q?.plot_progress;
  if (plot) {
    const label = "三章推进";
    const evidence = plot.evidence;
    if (Array.isArray(plot.threads) && plot.threads.length > 0 && plot.threads.length <= 3
        && ["stalled", "advanced", "uncertain"].includes(plot.status)
        && plot.threads[0]?.status === plot.status) {
      const labels = { investigation: "调查", relationship: "关系", decision: "抉择", scene: "场景" };
      plot.threads.forEach((line, i) => {
        const name = "剧情线 " + (i + 1);
        const items = line?.evidence;
        if (!line?.thread || !line.reason || !line.event_label || !Object.hasOwn(labels, line.axis)
            || !["stalled", "advanced", "uncertain"].includes(line.status)
            || !Array.isArray(items) || !items.length || items.length > 3
            || (line.status === "stalled" && items.length !== 3)
            || !items.every((e, j) => Number.isInteger(e?.chapter) && e.chapter > 0
              && (!j || e.chapter > items[j - 1].chapter)
              && typeof e.quote === "string" && e.quote.trim() && typeof e.state === "string" && e.state.trim())
            || items[items.length - 1].chapter - items[0].chapter > 2) {
          results.push({ label: name, state: "unknown", detail: "本线证据不足，暂不判断" });
          return;
        }
        const stalled = line.status === "stalled";
        results.push({
          label: name + " · " + labels[line.axis],
          state: stalled ? "issue" : line.status === "advanced" ? "ok" : "unknown",
          detail: [line.thread, line.event_label, line.reason, stalled && line.suggestion].filter(Boolean).join(" · "),
          evidence: items,
        });
      });
    } else if (!plot.threads && ["stalled", "advanced"].includes(plot.status) && plot.reason && plot.thread
      && Array.isArray(evidence) && evidence.length === 3
      && evidence.every((e, i) => Number.isInteger(e?.chapter) && e.chapter === evidence[0].chapter + i
        && typeof e.quote === "string" && e.quote.trim() && typeof e.state === "string" && e.state.trim())) {
      const stalled = plot.status === "stalled";
      const changes = [
        plot.changes?.world && "局势",
        plot.changes?.character && "人物",
        plot.changes?.reader && "读者认知",
      ].filter(Boolean);
      const progress = !stalled && changes.length ? `变化涉及${changes.join("、")}` : "";
      results.push({ label, state: stalled ? "issue" : "ok", evidence,
        detail: [plot.thread, progress, plot.reason, plot.suggestion].filter(Boolean).join(" · ") });
    } else {
      const messages: Record<string, string> = {
        stale: "正文版本已变化，旧判断已停用", too_long: "三章合计超过 3 万字符，已跳过",
        insufficient_history: "缺少连续的单章正文", invalid_evidence: "审校结论或引文未通过核验",
        unavailable: "模型复核暂不可用",
      };
      results.push({ label, state: "unknown",
        detail: Object.hasOwn(messages, plot.status) ? messages[plot.status] : "证据不足，暂不判定" });
    }
  }
  const findings = q?.coherence?.findings;
  const acknowledged = q?.coherence?.acknowledged;
  const ack = new Set(Array.isArray(acknowledged) ? acknowledged : []);
  if (!Array.isArray(findings) || findings.some(f => !f || typeof f !== "object" || Array.isArray(f))) {
    results.push({ label: "一致性", state: "unknown", detail: "未检测" });
  } else {
    const open = findings.filter(f => !f.key || !ack.has(f.key));
    results.push({ label: "一致性", state: open.length ? "issue" : "ok",
      detail: open.length ? open.map(f => String(f.message || "一处疑点待确认")).join(" / ")
        : findings.length ? "疑点已确认" : "未发现疑点" });
  }
  const runtime = narrativeRuntimeReview(q?.narrative_runtime);
  if (!runtime) {
    results.push({ label: "角色与场景", state: "unknown", detail: "未检测" });
  } else {
    const detail = runtime.findings.map(finding => {
      const reason = finding.reasons.join("；") || "建议结合上下文复核";
      const evidence = finding.evidence.length ? `；证据：${finding.evidence.join("；")}` : "";
      return `${finding.label}：${reason}${evidence}`;
    }).join(" / ");
    const flagged = runtime.blocked || runtime.findings.length > 0
      || ["warn", "repair", "block"].includes(runtime.status);
    results.push({
      label: "角色与场景",
      state: flagged ? "issue" : runtime.status === "pass" ? "ok" : "unknown",
      detail: detail || (runtime.status === "pass" ? "未发现问题" : runtime.summary),
    });
  }
  const selection = q?.candidate_selection;
  if (selection?.enabled && Number(selection.pool_size) > 1) {
    const total = Number(selection.pool_size);
    const rank = Number(selection.selected_rank || 1);
    const candidates = Array.isArray(selection.candidates) ? selection.candidates : [];
    const rejected = candidates.filter(item => item?.accepted === false).length;
    const source = Number(selection.selected_source_index);
    const known = Number.isInteger(source) && source > 0 && source <= total;
    const selected = known ? source : rank;
    const reviewCount = candidates.filter(item => item?.semantic?.structure_blocking
      || ["repair", "block"].includes(item?.semantic?.runtime_status ?? "")).length;
    const review = selection.review;
    const degraded = ["invalid_evidence", "unavailable", "inconclusive", "too_long", "unsupported"]
      .includes(review?.status ?? "");
    const note = degraded ? "模型复核未得出可靠结论，保留原排序"
      : review?.status === "checked" ? (review.changed ? "核对初稿引文后改选" : "已核对初稿引文") : "";
    const detail = rejected === total
      ? `生成 ${total} 稿均未通过基础验收，已保留最低偏离稿`
      : `${known ? "" : "按排序名次显示 · "}生成 ${total} 稿，选中第 ${selected} 稿`
        + (rejected ? `，淘汰 ${rejected} 稿` : "")
        + (reviewCount ? ` · ${reviewCount} 稿有剧情或连续性疑点` : " · 已比较文风、剧情推进和连续性");
    results.push({
      label: "候选择优",
      state: rejected === total || reviewCount === total ? "issue" : known && !degraded ? "ok" : "unknown",
      detail: note ? `${detail} · ${note}` : detail,
    });
  }
  const finalAudit = q?.candidate_final_audit;
  if (finalAudit && finalAudit.status !== "not_applicable") {
    const reasons = (finalAudit.reasons ?? []).slice(0, 2).join("，");
    const status = finalAudit.status;
    const issue = status === "drifted" || status === "needs_review";
    const detail = status === "drifted" ? "修订后剧情出现偏移"
      : status === "needs_review" ? "终稿仍有疑点"
      : status === "improved" ? "修订后剧情信号改善"
      : status === "stable" ? "修订前后剧情信号稳定"
      : "暂时无法判断修订影响";
    results.push({
      label: "候选终审",
      state: issue ? "issue" : status === "improved" || status === "stable" ? "ok" : "unknown",
      detail: reasons ? `${detail} · ${reasons}` : detail,
    });
  }
  if (q?.truncated === true) results.push({ label: "结尾", state: "issue", detail: "可能被截断，请核对最后一句" });
  // L3：文风引擎细节只在质量报告（折叠节）里可见，不常驻在正文卡片上。
  if (q?.deslop) results.push(deslopCheck(q.deslop));
  return results;
}

export function manuscriptReview(segment: Segment, history: Record<string, CreativeFeedbackOut>) {
  const target = generationTarget(segment);
  const saved = target && history[target.target_key];
  const results = checks(segment.quality);
  const issues = results.filter(c => c.state === "issue");
  const quality = segment.quality;
  const finalDeliveryBlocked = Boolean(
    quality?.delivery && !deliveryPassed(quality.delivery, quality.authorial_contract_audit),
  );
  const auditBlocked = Boolean(
    quality?.authorial_contract_audit && !contractAuditPassed(quality.authorial_contract_audit),
  );
  // 最终交付未通过时，不能被「已采纳」或「待确认」盖过。
  const status = finalDeliveryBlocked ? "最终交付未通过"
    : auditBlocked ? "有疑点"
    : saved ? {accepted: "已采纳", revise: "待调整", rejected: "不采纳"}[saved.feedback]
    : issues.length ? "有疑点" : results.every(c => c.state === "ok") ? "待确认"
    : results.every(c => c.state === "unknown") ? "未检测" : "部分未检测";
  return { segment, target, saved, results, status, issues, finalDeliveryBlocked,
    deslopLine: deslopLine(segment.quality),
    pending: !!target && (!saved || saved.feedback === "revise") };
}

type HintBlocking = {
  layer: string; code?: string; message?: string; evidence?: string;
  reason?: string; prior_evidence?: string;
};
/** 事实/母题等新增阻断优先进入讨论提示，避免被更早的普通阻断或长明细截断。 */
function hintBlockingLines(items: HintBlocking[], prefix: string): string[] {
  const prioritized = [
    ...items.filter(item => /^(fact_|motif_)/.test(item.code ?? "")),
    ...items.filter(item => !/^(fact_|motif_)/.test(item.code ?? "")),
  ];
  return prioritized.slice(0, 6).map(item => `${prefix}${blockingLine(item)}`);
}
function auditRepairHintLines(audit?: ContractAudit | null): string[] {
  if (!audit) return [];
  const lines: string[] = [];
  const repair = audit.repair;
  if (repair) {
    const outcomeLabel = REPAIR_OUTCOME_LABELS[repair.outcome] ?? repair.outcome;
    lines.push(
      `自动返修 ${repair.rounds} 轮 outcome=${repair.outcome}（${outcomeLabel}）`
      + `：阻断 ${repair.initial_blocking ?? "?"} → ${repair.final_blocking ?? "?"}`
      + (repair.text_changed ? "，正文已改" : "，正文未改"),
    );
  }
  const evidenceRepair = audit.evidence_repair;
  if (evidenceRepair?.attempted) {
    lines.push(
      `证据定位修复${evidenceRepair.applied ? "已采用" : "未采用"}：待定位 ${evidenceRepair.issues_found ?? 0} 项`
      + (evidenceRepair.error ? `，错误：${evidenceRepair.error}`
        : evidenceRepair.note ? `，说明：${evidenceRepair.note}` : ""),
    );
  }
  return lines;
}

/** Put runtime findings first so the assistant receives concrete continuity evidence. */
export function manuscriptDiscussionHints(
  review: Pick<ReturnType<typeof manuscriptReview>, "issues">,
): string {
  const runtime = review.issues.filter(item => item.label === "角色与场景");
  const remaining = review.issues.filter(item => item.label !== "角色与场景");
  const lines = [...runtime, ...remaining]
    .flatMap(item => [
      ...hintBlockingLines(item.delivery?.blocking ?? [], "最终交付阻断·"),
      ...auditRepairHintLines(item.contractAudit),
      ...hintBlockingLines(item.contractAudit?.blocking ?? [], "章节合同验收阻断·"),
      `${item.label}：${item.detail}`,
      item.world?.rehearsal?.check === "issue" && item.world.rehearsal.source
        ? `请核对「${item.world.rehearsal.source.quote}」发生前人物是否到场、持有物件并已获知所需信息。` : null,
      ...(item.world?.conflicts ?? []).slice(0, 2).map(c =>
        `第${c.before.chapter}章「${c.before.quote}」与第${c.after.chapter}章「${c.after.quote}」。${c.reason}`),
      ...(item.continuity?.checks ?? []).slice(0, 3).map(c =>
        `第${item.continuity?.prior_chapter ?? "前"}章「${c.prior_sources[0]?.quote ?? ""}」与第${item.continuity?.chapter ?? "本"}章「${c.sources[0]?.quote ?? ""}」。${c.reason}`),
      ...(!item.contractAudit?.blocking?.length
        ? (item.contractAudit?.must_not_results ?? [])
          .filter(row => row.status !== "satisfied")
          .slice(0, 4)
          .map(row => `must_not ${row.id}「${row.text}」${MUST_NOT_STATUS_LABELS[row.status] ?? row.status}${row.evidence ? `：原文证据「${row.evidence}」` : ""}`)
        : []),
      ...(item.targets ?? []).filter(t => t.status === "blocked").slice(0, 3)
        .map(t => `原定第${t.due}章${t.kind}「${t.goal.slice(0, 120)}」，第${t.chapter}章仍有阻碍「${t.quote}」。`),
      ...(item.evidence ?? []).map(e => `第${e.chapter}章「${e.quote}」`),
    ])
    .filter((line): line is string => Boolean(line && line.trim()));
  const seen = new Set<string>();
  return lines
    .filter(line => {
      const key = line.trim();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .join("\n")
    .slice(0, 1600);
}
