<script setup lang="ts">
/**
 * 分层交付 + 章节合同验收报告（只读、窄栏友好）。
 *
 * 纪律：
 * 1. 最终交付只认 `delivery.final_delivery_passed` 与各自动层；
 *    连续性 / 作者性 / 终章门失败时绝不显示为通过。
 * 2. 文学表现没有自动判据（`literary_passed: null`），只显示“未自动评估 / 需人工评审”。
 * 3. 审计不可用 / 证据无效时明确提示“验收未完成，不能交付”。
 * 4. 旧行没有 `delivery` 与 `authorial_contract_audit` 时不渲染任何内容。
 */
import { computed } from "vue";
import { AlertCircle, CircleCheck } from "@lucide/vue";
import type {
  AuthorialContractAudit,
  ContractEvidenceRepairSummary,
  ContractFactEvent,
  ContractFactLedgerEntry,
  ContractFinaleGate,
  ContractFocusUsage,
  ContractMustNotResult,
  ContractPriorFactCheck,
  ContractRepairRound,
  ContractRepairSummary,
  ContractRequiredChangeCheck,
  DeliveryBlockingItem,
  GenerationQuality,
} from "@/api/types";

const props = defineProps<{ quality?: GenerationQuality | null }>();

type Tone = "pass" | "fail" | "warn" | "neutral";

const delivery = computed(() => props.quality?.delivery ?? null);
const audit = computed(() => props.quality?.authorial_contract_audit ?? null);
const hasReport = computed(() => Boolean(delivery.value || audit.value));

const LAYER_LABELS: Record<string, string> = {
  structure: "结构",
  continuity: "连续性",
  authorial: "作者性",
  finale: "终章门",
  audit: "审计",
};
const ROLE_LABELS: Record<string, string> = {
  normal: "常规推进", setup: "铺垫", transition: "过渡", aftermath: "余波",
  quiet: "安静 / 日常", build_up: "蓄势", climax: "高潮", finale: "终章",
};
const ACTION_LABELS: Record<string, string> = {
  acquired: "取得", held: "持有/使用", handed_over: "交出", returned: "归还",
  burned: "烧毁", destroyed: "销毁", consumed: "用尽/吃掉", opened: "拆开/打开",
  closed: "关闭/锁上", reopened: "重新打开", lost: "遗失", found: "找回",
  healed: "伤口愈合", injured: "受伤/新伤", power_off: "停电/断电",
  power_on: "来电/恢复供电", other: "其他状态变化",
};
const MUST_NOT_STATUS: Record<string, string> = {
  satisfied: "满足（satisfied）",
  violated: "违反（violated）",
  uncertain: "无法确认（uncertain）",
};
const REQUIRED_STATUS: Record<string, string> = {
  satisfied: "已兑现（satisfied）",
  violated: "未兑现（violated）",
  uncertain: "无法确认（uncertain）",
  not_applicable: "不适用（not_applicable）",
};
const PRIOR_STATUS: Record<string, string> = {
  consistent: "一致（consistent）",
  violated: "违反（violated）",
  reacquired: "重新获得（reacquired）",
  not_referenced: "未提及（not_referenced）",
  uncertain: "无法确认（uncertain）",
};
const FINALE_STATUS: Record<string, string> = {
  passed: "通过（passed）",
  failed: "未通过（failed）",
  uncertain: "无法确认（uncertain）",
};
const FACT_CATEGORY: Record<string, string> = {
  time: "时间/期限",
  number: "数字/次数/数量",
  testimony: "口供/知情断言",
  location: "位置",
  custody: "持有人",
};
const FACT_STATUS: Record<string, string> = {
  consistent: "一致（consistent）",
  contradicted: "冲突（contradicted）",
  updated: "已更新（updated）",
  not_referenced: "未提及（not_referenced）",
  uncertain: "无法确认（uncertain）",
};
const REPAIR_OUTCOME: Record<string, string> = {
  passed: "复验通过（passed）",
  improved: "有改善（improved）",
  failed: "返修失败（failed）",
  disabled: "自动返修未启用（disabled）",
  not_attempted: "未尝试自动返修（not_attempted）",
  audit_unavailable: "审计不可用（audit_unavailable）",
  exception: "返修异常（exception）",
};

function layerLabel(layer: string): string {
  return LAYER_LABELS[layer] ?? layer ?? "其他";
}
function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role;
}
function actionLabel(action: string): string {
  const label = ACTION_LABELS[action];
  return label ? `${label}（${action}）` : (action || "其他");
}
function mustNotStatusLabel(status: string): string {
  return MUST_NOT_STATUS[status] ?? status;
}
function requiredStatusLabel(status: string): string {
  return REQUIRED_STATUS[status] ?? status;
}
function priorStatusLabel(status: string): string {
  return PRIOR_STATUS[status] ?? status;
}
function finaleCheckLabel(status: string): string {
  return FINALE_STATUS[status] ?? status;
}
function verifyLabel(value: boolean | null | undefined): string {
  return value === true ? "已核验" : "未核验";
}
function focusChangeLabel(value: boolean | null | undefined): string {
  if (value === true) return "较上次有变化";
  if (value === false) return "仅复读（冷却 2 章）";
  return "首次使用 / 无对比";
}
function factCategoryLabel(category?: string | null, label?: string | null): string {
  if (label) return label;
  return (category && FACT_CATEGORY[category]) || category || "事实";
}
function factStatusLabel(status: string): string {
  return FACT_STATUS[status] ?? status;
}
function repairOutcomeLabel(outcome?: string | null): string {
  if (!outcome) return "未知";
  return REPAIR_OUTCOME[outcome] ?? outcome;
}
function repairOutcomeTone(outcome?: string | null): Tone {
  if (outcome === "passed") return "pass";
  if (outcome === "failed" || outcome === "exception") return "fail";
  if (outcome === "improved") return "warn";
  return "neutral";
}
function repairFailed(repair: ContractRepairSummary | null | undefined): boolean {
  return repair?.outcome === "failed" || repair?.outcome === "exception";
}
function scoreLabel(score?: number[] | null): string {
  return Array.isArray(score) && score.length ? score.join(" / ") : "—";
}
function roundAcceptedLabel(accepted: boolean): string {
  return accepted ? "已接受（accepted）" : "未接受（not accepted）";
}
function focusMentionText(row: ContractFocusUsage): string {
  const cap = row.motif_cap ?? audit.value?.motif_cap;
  const parts: string[] = [];
  if (row.mention_count !== null && row.mention_count !== undefined) {
    parts.push(`出现 ${row.mention_count} 次`);
  }
  if (cap !== null && cap !== undefined) parts.push(`上限 ${cap} 次`);
  if (row.prior_mention_count !== null && row.prior_mention_count !== undefined) {
    parts.push(`上次 ${row.prior_mention_count} 次`);
  }
  return parts.join(" / ");
}

const repair = computed<ContractRepairSummary | null>(
  () => audit.value?.repair ?? delivery.value?.repair ?? null,
);
const repairHistory = computed<ContractRepairRound[]>(
  () => (Array.isArray(repair.value?.history) ? repair.value.history : []),
);
const evidenceRepair = computed<ContractEvidenceRepairSummary | null>(
  () => audit.value?.evidence_repair ?? null,
);
const evidenceRepairAttempted = computed(() => evidenceRepair.value?.attempted === true);
const repairSectionVisible = computed(() => Boolean(repair.value) || evidenceRepairAttempted.value);
const factEvents = computed<ContractFactEvent[]>(() => {
  const value = audit.value?.fact_events;
  return Array.isArray(value) ? value : [];
});
const priorFactChecks = computed<ContractPriorFactCheck[]>(() => {
  const value = audit.value?.prior_fact_checks;
  return Array.isArray(value) ? value : [];
});
const factLedgerAfter = computed<ContractFactLedgerEntry[]>(() => {
  const value = audit.value?.fact_ledger_after;
  return Array.isArray(value) ? value : [];
});
const focusUsage = computed<ContractFocusUsage[]>(() => {
  const value = audit.value?.focus_usage;
  return Array.isArray(value) ? value : [];
});
const hasFactData = computed(() => {
  const a = audit.value;
  if (!a) return false;
  if (Array.isArray(a.fact_events) || Array.isArray(a.prior_fact_checks)
    || Array.isArray(a.fact_ledger_after) || Array.isArray(a.prior_fact_ledger)) return true;
  if (a.fact_continuity_passed !== undefined && a.fact_continuity_passed !== null) return true;
  if (a.summary && [
    "fact_events", "prior_fact_checks", "fact_ledger_after",
    "fact_contradicted", "fact_uncertain", "motif_overused",
  ].some(key => Object.hasOwn(a.summary ?? {}, key))) return true;
  return false;
});
const factContinuityFailed = computed(() => {
  const a = audit.value;
  if (delivery.value?.fact_continuity_passed === false || a?.fact_continuity_passed === false) return true;
  const contradicted = a?.summary?.fact_contradicted;
  const uncertain = a?.summary?.fact_uncertain;
  if ((typeof contradicted === "number" && contradicted > 0)
    || (typeof uncertain === "number" && uncertain > 0)) return true;
  if (priorFactChecks.value.some(row => !["consistent", "updated", "not_referenced"].includes(row.status))) return true;
  if (factEvents.value.some(event => event.evidence_verified === false)) return true;
  return false;
});
const factContinuityPassed = computed<boolean | null>(() => {
  if (factContinuityFailed.value) return false;
  if (audit.value?.fact_continuity_passed === true || delivery.value?.fact_continuity_passed === true) return true;
  return null;
});
const factContinuityTone = computed<Tone>(() => {
  if (factContinuityPassed.value === true) return "pass";
  if (factContinuityPassed.value === false) return "fail";
  return "neutral";
});
const factContinuityLabel = computed(() => {
  if (factContinuityPassed.value === true) return "事实连续性：通过";
  if (factContinuityPassed.value === false) return "事实连续性：未通过";
  return "事实连续性：未评估";
});
const factSummary = computed(() => {
  const a = audit.value;
  const checksArray = Array.isArray(a?.prior_fact_checks);
  const focusArray = Array.isArray(a?.focus_usage);
  const summaryValue = (key: string): number => {
    const value = a?.summary?.[key];
    return typeof value === "number" ? value : 0;
  };
  return {
    contradicted: checksArray
      ? priorFactChecks.value.filter(row => row.status === "contradicted").length
      : summaryValue("fact_contradicted"),
    uncertain: checksArray
      ? priorFactChecks.value.filter(row => row.status === "uncertain").length
      : summaryValue("fact_uncertain"),
    overused: focusArray
      ? focusUsage.value.filter(row => row.overused === true).length
      : summaryValue("motif_overused"),
  };
});
const authorialNewFieldsFailed = computed(() => {
  const overused = audit.value?.summary?.motif_overused;
  if (typeof overused === "number" && overused > 0) return true;
  return focusUsage.value.some(row => row.overused === true);
});
const factLedgerSummaryText = computed(() => {
  const parts = [
    `前序核对 ${priorFactChecks.value.length} 条`,
    `事实事件 ${factEvents.value.length} 条`,
    `事实账本 ${factLedgerAfter.value.length} 条`,
  ];
  if (factSummary.value.contradicted) parts.push(`冲突 ${factSummary.value.contradicted}`);
  if (factSummary.value.uncertain) parts.push(`不确定 ${factSummary.value.uncertain}`);
  if (factSummary.value.overused) parts.push(`母题超限 ${factSummary.value.overused}`);
  return parts.join(" · ");
});
const factChecksPassed = computed(() => !factContinuityFailed.value && !authorialNewFieldsFailed.value);

/**
 * 最终交付是否真正通过：除 final_delivery_passed 外，
 * 也拦住任何显式失败的层、阻断项或未完成的审计（fail-closed）。
 */
const deliveryPassed = computed<boolean>(() => {
  const d = delivery.value;
  if (!d || d.final_delivery_passed !== true) return false;
  if (d.structure_passed === false) return false;
  if (d.continuity_passed === false || d.fact_continuity_passed === false) return false;
  if (d.authorial_passed === false) return false;
  if (d.finale_passed === false) return false;
  if (d.finale_required && d.finale_passed !== true) return false;
  if (d.audit_required && d.audit_status !== "reviewed") return false;
  if ((d.blocking?.length ?? 0) > 0) return false;
  if (repairFailed(d.repair)) return false;
  const a = audit.value;
  if (a) {
    if (d.audit_required && a.status !== "reviewed") return false;
    if ((a.blocking?.length ?? 0) > 0) return false;
    if (a.continuity_passed === false || a.authorial_passed === false || a.finale_passed === false) {
      return false;
    }
    if (!factChecksPassed.value || repairFailed(a.repair)) return false;
  }
  return true;
});

const structureOnly = computed(() => delivery.value?.status === "structure_only");
const verdictPassed = computed(() => Boolean(delivery.value) && deliveryPassed.value);
const verdictLabel = computed(() => {
  if (!delivery.value) return "未通过";
  if (!deliveryPassed.value) return "未通过";
  return structureOnly.value ? "通过（仅结构层）" : "通过";
});
const verdictTone = computed<Tone>(() => {
  if (!verdictPassed.value) return "fail";
  return structureOnly.value ? "warn" : "pass";
});
const verdictSub = computed(() => {
  const d = delivery.value;
  if (!d) return "缺少分层交付结论（delivery），不能视为最终交付通过";
  if (!deliveryPassed.value) {
    if (d.audit_required && d.audit_status !== "reviewed") return "章节合同验收未完成";
    if (d.structure_passed === false) return "结构未通过";
    if (d.continuity_passed === false) return "连续性未通过";
    if (factContinuityFailed.value) return "事实连续性未通过";
    if (d.authorial_passed === false) return "作者性未通过";
    if (authorialNewFieldsFailed.value) return "作者性未通过（母题超限）";
    if (d.finale_required && d.finale_passed !== true) return "终章收束门未通过";
    if ((d.blocking?.length ?? 0) > 0) return `存在 ${d.blocking.length} 项阻断原因`;
    return "存在未通过的验收层";
  }
  if (structureOnly.value) return "未启用章节合同验收，仅按结构闸门口径";
  return "";
});

const auditUnfinished = computed(() => {
  const d = delivery.value;
  const a = audit.value;
  if (d?.audit_status === "unavailable" || d?.audit_status === "invalid_evidence") return true;
  if (d?.audit_required && d.audit_status !== "reviewed") return true;
  if (a && a.status !== "reviewed") return true;
  return false;
});
const auditUnfinishedDetail = computed(() => {
  const status = audit.value?.status ?? delivery.value?.audit_status;
  if (status === "unavailable") return "章节合同验收审计暂不可用（unavailable）。";
  if (status === "invalid_evidence") return "章节合同验收结果格式或证据无效（invalid_evidence）。";
  if (delivery.value?.audit_required) return "章节合同验收尚未得出有效结论。";
  return "章节合同验收尚未完成。";
});

const layers = computed(() => {
  const d = delivery.value;
  const a = audit.value;
  const auditRequired = d ? d.audit_required : Boolean(a);
  const tri = (value: boolean | null | undefined, required: boolean): { text: string; tone: Tone; state: string } => {
    if (value === true) return { text: "通过", tone: "pass", state: "passed" };
    if (value === false) return { text: "未通过", tone: "fail", state: "failed" };
    return required
      ? { text: "未评估", tone: "warn", state: "unassessed" }
      : { text: "未启用", tone: "neutral", state: "disabled" };
  };
  const structure = d
    ? (d.structure_passed === true
      ? { text: "通过", tone: "pass" as Tone, state: "passed" }
      : d.structure_passed === false
        ? { text: "未通过", tone: "fail" as Tone, state: "failed" }
        : { text: "未评估", tone: "warn" as Tone, state: "unassessed" })
    : { text: "未评估", tone: "neutral" as Tone, state: "unassessed" };
  const continuity = factContinuityFailed.value
    ? { text: "未通过", tone: "fail" as Tone, state: "failed" }
    : tri(d ? d.continuity_passed : (a?.continuity_passed ?? null), auditRequired);
  const rawAuthorial = d ? d.authorial_passed : (a?.authorial_passed ?? null);
  const authorial = authorialNewFieldsFailed.value
    ? { text: "未通过", tone: "fail" as Tone, state: "failed" }
    : tri(rawAuthorial, auditRequired);
  const finaleRequired = d ? d.finale_required : Boolean(a?.finale_gate);
  const finaleValue = d
    ? d.finale_passed
    : (a?.finale_gate?.passed ?? a?.finale_passed ?? null);
  const finale = finaleRequired
    ? tri(finaleValue, true)
    : { text: "未启用", tone: "neutral" as Tone, state: "disabled" };
  return [
    { key: "structure", label: "结构", ...structure },
    { key: "continuity", label: "连续性", ...continuity },
    { key: "authorial", label: "作者性", ...authorial },
    {
      key: "literary", label: "文学表现",
      text: "未自动评估/需人工评审", tone: "neutral" as Tone, state: "not_automated",
    },
    { key: "finale", label: "终章收束门", ...finale },
  ];
});

const blocking = computed<DeliveryBlockingItem[]>(() => {
  const d = delivery.value;
  if (d?.blocking?.length) return d.blocking;
  const a = audit.value;
  if (a?.blocking?.length) {
    return a.blocking.map(item => ({
      layer: item.layer as DeliveryBlockingItem["layer"],
      code: item.code,
      ref: item.ref,
      message: item.message,
      evidence: item.evidence,
      reason: item.reason,
      prior_evidence: item.prior_evidence,
    }));
  }
  return [];
});

const mustNotRows = computed<ContractMustNotResult[]>(() => {
  const a = audit.value;
  if (!a) return [];
  const results = Array.isArray(a.must_not_results) ? a.must_not_results : [];
  if (results.length) return results;
  return (a.must_not ?? []).map((text, index) => ({
    id: `must_not_${String(index + 1).padStart(3, "0")}`,
    text,
    status: "uncertain" as const,
    evidence: "",
    evidence_verified: false,
    reason: a.status === "reviewed" ? "验收未返回该条负向约束的结论" : "验收未完成",
  }));
});
const mustNotSummary = computed(() => {
  const rows = mustNotRows.value;
  if (!rows.length) return "未设置";
  const total = rows.length;
  const satisfied = rows.filter(row => row.status === "satisfied").length;
  const violated = rows.filter(row => row.status === "violated").length;
  const uncertain = rows.filter(row => row.status === "uncertain").length;
  return [
    `${satisfied}/${total} 满足`,
    violated ? `${violated} 违反` : "",
    uncertain ? `${uncertain} 无法确认` : "",
  ].filter(Boolean).join(" · ");
});

const requiredCheck = computed<ContractRequiredChangeCheck>(() => audit.value?.required_change_check ?? {
  status: "uncertain",
  evidence: "",
  evidence_verified: null,
  reason: "验收未完成",
});

const auditTone = computed<Tone>(() => audit.value?.status === "reviewed" ? "pass" : "fail");
const auditStatusLabel = computed(() => {
  switch (audit.value?.status) {
    case "reviewed": return "已完成（reviewed）";
    case "unavailable": return "不可用（unavailable）";
    case "invalid_evidence": return "证据无效（invalid_evidence）";
    default: return audit.value?.status ?? "未知";
  }
});

const finaleGate = computed<ContractFinaleGate | null>(() => audit.value?.finale_gate ?? null);
const finaleGateTone = computed<Tone>(() => {
  const gate = finaleGate.value;
  if (!gate) return "neutral";
  if (gate.status === "passed" && gate.passed === true) return "pass";
  if (gate.status === "unavailable") return "warn";
  return "fail";
});
const finaleGateLabel = computed(() => {
  const gate = finaleGate.value;
  if (!gate) return "未启用";
  if (gate.status === "passed" && gate.passed === true) return "通过（passed）";
  if (gate.status === "unavailable") return "未完成（unavailable）";
  return "未通过（failed）";
});
</script>

<template>
  <section v-if="hasReport" class="acceptance-report" data-testid="acceptance-report">
    <header class="acceptance-head">
      <strong class="acceptance-title">交付验收</strong>
      <span class="faint">分层交付 · 章节合同验收</span>
    </header>

    <div
      class="verdict"
      :class="`tone-${verdictTone}`"
      role="status"
      data-testid="acceptance-delivery-verdict"
      :data-passed="verdictPassed ? 'true' : 'false'"
      :data-status="delivery?.status ?? 'missing_delivery'"
    >
      <component :is="verdictPassed ? CircleCheck : AlertCircle" :size="17" />
      <div class="verdict-copy">
        <strong>最终交付：{{ verdictLabel }}</strong>
        <span v-if="verdictSub" class="verdict-sub">{{ verdictSub }}</span>
      </div>
    </div>
    <p class="acceptance-explainer" data-testid="acceptance-explainer">
      最终交付 = 自动结构 + 连续性 + 作者性 + 终章收束门；<strong>不代表文学表现已经过</strong>——文学表现未自动评估，需人工或独立评审。
    </p>

    <div v-if="auditUnfinished" class="audit-unfinished" role="alert" data-testid="acceptance-audit-unfinished">
      <strong>验收未完成，不能交付</strong>
      <span>{{ auditUnfinishedDetail }}</span>
      <span v-if="audit?.error" class="audit-error">（{{ audit.error }}）</span>
    </div>

    <div class="layers" data-testid="acceptance-layers">
      <div
        v-for="layer in layers"
        :key="layer.key"
        class="layer-row"
        :class="`tone-${layer.tone}`"
        :data-testid="`acceptance-layer-${layer.key}`"
        :data-state="layer.state"
      >
        <span class="layer-name">{{ layer.label }}</span><span class="layer-state">{{ layer.text }}</span>
      </div>
    </div>

    <p v-if="!delivery && audit" class="acceptance-missing" data-testid="acceptance-missing-delivery">
      缺少分层交付结论（delivery），不能视为最终交付通过。
    </p>
    <p v-if="delivery?.note" class="acceptance-note">{{ delivery.note }}</p>
    <p v-if="delivery?.legacy_continuity_high" class="acceptance-note">
      旧版连续性高严重度告警：{{ delivery.legacy_continuity_high }} 项（仅供参考）。
    </p>

    <details v-if="blocking.length" class="audit-section blocking-section" open data-testid="acceptance-blocking">
      <summary>阻断原因（{{ blocking.length }}）</summary>
      <ul class="audit-list">
        <li
          v-for="(item, index) in blocking"
          :key="`${item.layer}-${item.code}-${item.ref ?? index}`"
          class="audit-item blocking-item"
          data-testid="acceptance-blocking-item"
          :data-layer="item.layer"
        >
          <div class="item-head">
            <span class="badge layer-badge">{{ layerLabel(item.layer) }}</span>
            <span v-if="item.ref" class="faint">{{ item.ref }}</span>
            <code class="faint">{{ item.code }}</code>
          </div>
          <p class="item-text">{{ item.message }}</p>
          <p v-if="item.evidence" class="quote">原文证据：「{{ item.evidence }}」</p>
          <p v-if="item.reason" class="reason">原因：{{ item.reason }}</p>
          <p v-if="item.prior_evidence" class="quote prior">前章证据：「{{ item.prior_evidence }}」</p>
        </li>
      </ul>
    </details>

    <div v-if="audit" class="audit-section audit-meta" data-testid="acceptance-audit">
      <div class="section-head">
        <strong>章节合同验收</strong>
        <span
          class="badge"
          :class="`tone-${auditTone}`"
          data-testid="acceptance-audit-status"
          :data-status="audit.status"
        >{{ auditStatusLabel }}</span>
      </div>
      <p class="meta-line">
        第 {{ audit.chapter }} 章 · {{ roleLabel(audit.chapter_role) }}
        <span v-if="audit.closing_chapter"> · 收束章</span>
        <span v-if="audit.attempts"> · 尝试 {{ audit.attempts }} 次</span>
      </p>
      <p v-if="audit.error" class="meta-line">错误：{{ audit.error }}</p>
    </div>

    <div v-if="repairSectionVisible" class="audit-section" data-testid="acceptance-repair">
      <div class="section-head">
        <strong>章节合同自动返修 / 证据定位修复</strong>
      </div>
      <div
        v-if="repair"
        class="extra-block repair-block"
        data-testid="acceptance-auto-repair"
        :data-outcome="repair.outcome"
        :data-text-changed="repair.text_changed ? 'true' : 'false'"
      >
        <div class="extra-title">
          自动返修
          <span
            class="badge"
            :class="`tone-${repairOutcomeTone(repair.outcome)}`"
            data-testid="acceptance-repair-outcome"
            :data-outcome="repair.outcome"
          >{{ repairOutcomeLabel(repair.outcome) }}</span>
        </div>
        <p class="meta-line" data-testid="acceptance-repair-meta">
          轮次：{{ repair.rounds }}<span v-if="repair.max_rounds != null">（上限 {{ repair.max_rounds }} 轮）</span>
          · 是否改正文：{{ repair.text_changed ? "已改正文" : "未改正文" }}
          · 阻断：{{ repair.initial_blocking ?? "?" }} → {{ repair.final_blocking ?? "?" }}
          <span v-if="repair.initial_score?.length || repair.final_score?.length">
            · 评分：{{ scoreLabel(repair.initial_score) }} → {{ scoreLabel(repair.final_score) }}
          </span>
        </p>
        <ul v-if="repairHistory.length" class="audit-list">
          <li
            v-for="round in repairHistory"
            :key="round.round"
            class="audit-item"
            :class="round.accepted ? 'st-satisfied' : 'st-violated'"
            data-testid="acceptance-repair-round"
            :data-round="round.round"
            :data-accepted="round.accepted ? 'true' : 'false'"
          >
            <div class="item-head">
              <strong>第 {{ round.round }} 轮</strong>
              <span class="badge" :class="round.accepted ? 'st-satisfied' : 'st-violated'">{{ roundAcceptedLabel(round.accepted) }}</span>
              <span class="faint">阻断 {{ round.before_blocking ?? "?" }} → {{ round.after_blocking ?? "?" }}</span>
              <span v-if="round.score?.length" class="faint">候选评分 {{ scoreLabel(round.score) }}</span>
              <span v-if="round.candidate_chars != null" class="faint">候选 {{ round.candidate_chars }} 字</span>
            </div>
            <p v-if="round.reason" class="reason">原因：{{ round.reason }}</p>
          </li>
        </ul>
        <p v-else class="faint empty">未执行返修轮次。</p>
      </div>
      <div
        v-if="evidenceRepairAttempted && evidenceRepair"
        class="extra-block"
        data-testid="acceptance-evidence-repair"
        :data-applied="evidenceRepair.applied ? 'true' : 'false'"
      >
        <div class="extra-title">
          证据定位修复
          <span class="badge" :class="evidenceRepair.applied ? 'tone-pass' : 'tone-warn'">
            {{ evidenceRepair.applied ? "已采用（applied）" : "未采用（not applied）" }}
          </span>
        </div>
        <p class="meta-line">
          待定位问题：{{ evidenceRepair.issues_found ?? 0 }} 项
          <span v-if="evidenceRepair.issue_refs?.length"> · 涉及条目：{{ evidenceRepair.issue_refs.join("、") }}</span>
        </p>
        <p v-if="evidenceRepair.before_score?.length || evidenceRepair.after_score?.length" class="meta-line">
          评分：{{ scoreLabel(evidenceRepair.before_score) }} → {{ scoreLabel(evidenceRepair.after_score) }}
        </p>
        <p v-if="evidenceRepair.error" class="reason">错误：{{ evidenceRepair.error }}</p>
        <p v-if="evidenceRepair.note" class="reason">说明：{{ evidenceRepair.note }}</p>
      </div>
    </div>

    <div
      v-if="audit && hasFactData"
      class="audit-section"
      data-testid="acceptance-fact-ledger-section"
    >
      <div class="section-head">
        <strong>关键事实账本</strong>
        <span
          class="badge"
          :class="`tone-${factContinuityTone}`"
          data-testid="acceptance-fact-continuity"
          :data-status="factContinuityPassed === true ? 'passed' : factContinuityPassed === false ? 'failed' : 'unassessed'"
        >{{ factContinuityLabel }}</span>
      </div>
      <p class="faint">{{ factLedgerSummaryText }}</p>
      <div
        v-if="factContinuityFailed"
        class="fact-continuity-alert"
        role="alert"
        data-testid="acceptance-fact-continuity-alert"
      >
        <strong>事实连续性未通过</strong>
        <span>关键事实账本存在冲突、不确定或证据未核验，不能视为最终交付通过。</span>
      </div>

      <div class="fact-block" data-testid="acceptance-prior-fact-checks">
        <div class="extra-title">前序关键事实核对（prior_fact_checks，{{ priorFactChecks.length }} 条）</div>
        <p v-if="!priorFactChecks.length" class="faint empty">没有需要核对的前序关键事实。</p>
        <ul v-else class="audit-list">
          <li
            v-for="row in priorFactChecks"
            :key="row.entry_id"
            class="audit-item"
            :class="`st-${row.status}`"
            data-testid="acceptance-prior-fact-check"
            :data-status="row.status"
            :data-entry-id="row.entry_id"
          >
            <div class="item-head">
              <span class="badge fact-category">{{ factCategoryLabel(row.category, row.category_label) }}</span>
              <strong>{{ row.subject }}</strong>
              <span class="faint">{{ row.entry_id }}</span>
              <span class="badge" :class="`st-${row.status}`">{{ factStatusLabel(row.status) }}</span>
            </div>
            <p class="item-text">
              前章第 {{ row.prior_chapter ?? "?" }} 章：{{ row.value ?? "—" }}
              <span v-if="row.holder"> · 持有人：{{ row.holder }}</span>
              <span v-if="row.speaker"> · 说话人：{{ row.speaker }}</span>
            </p>
            <p v-if="row.prior_evidence" class="quote prior">前章证据：「{{ row.prior_evidence }}」</p>
            <p v-if="row.evidence" class="quote">
              本章证据：「{{ row.evidence }}」<span class="verify" :class="row.evidence_verified ? 'ok' : 'warn'">{{ row.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">
              {{ row.status === "not_referenced" ? "本章未提及该事实，无原文证据" : "本章未提供原文证据（未核验）" }}
            </p>
            <p v-if="row.reason" class="reason">原因：{{ row.reason }}</p>
          </li>
        </ul>
      </div>

      <div class="fact-block" data-testid="acceptance-fact-events">
        <div class="extra-title">本章关键事实事件（fact_events，{{ factEvents.length }} 条）</div>
        <p v-if="!factEvents.length" class="faint empty">本章未记录新的关键事实事件。</p>
        <ul v-else class="audit-list">
          <li
            v-for="event in factEvents"
            :key="event.id"
            class="audit-item"
            :class="event.evidence_verified ? '' : 'st-violated'"
            data-testid="acceptance-fact-event"
            :data-verified="event.evidence_verified ? 'true' : 'false'"
          >
            <div class="item-head">
              <span class="badge fact-category">{{ factCategoryLabel(event.category) }}</span>
              <strong>{{ event.subject }}</strong>
              <span class="item-action">= {{ event.value }}</span>
              <span class="faint">{{ event.id }}</span>
              <span v-if="event.evidence_verified === false" class="badge st-violated">证据未核验</span>
            </div>
            <p v-if="event.holder || event.speaker" class="item-text">
              <span v-if="event.holder">持有人：{{ event.holder }}</span>
              <span v-if="event.holder && event.speaker"> · </span>
              <span v-if="event.speaker">说话人：{{ event.speaker }}</span>
            </p>
            <p v-if="event.evidence" class="quote">
              原文证据：「{{ event.evidence }}」<span class="verify" :class="event.evidence_verified ? 'ok' : 'warn'">{{ event.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">未提供原文证据（未核验）</p>
          </li>
        </ul>
      </div>

      <details v-if="factLedgerAfter.length" class="fact-ledger-details" data-testid="acceptance-fact-ledger">
        <summary>事实账本 fact_ledger_after（{{ factLedgerAfter.length }} 条）</summary>
        <ul class="audit-list">
          <li
            v-for="entry in factLedgerAfter"
            :key="entry.entry_id"
            class="audit-item"
            data-testid="acceptance-fact-ledger-entry"
          >
            <div class="item-head">
              <span class="badge fact-category">{{ factCategoryLabel(entry.category) }}</span>
              <strong>{{ entry.subject }}</strong>
              <span class="item-action">= {{ entry.value }}</span>
              <span class="faint">{{ entry.entry_id }} · 第 {{ entry.chapter }} 章</span>
              <span v-if="entry.updated_by" class="badge">更新：{{ entry.updated_by }}</span>
            </div>
            <p v-if="entry.holder || entry.speaker" class="item-text">
              <span v-if="entry.holder">持有人：{{ entry.holder }}</span>
              <span v-if="entry.holder && entry.speaker"> · </span>
              <span v-if="entry.speaker">说话人：{{ entry.speaker }}</span>
            </p>
            <p v-if="entry.evidence" class="quote">原文证据：「{{ entry.evidence }}」</p>
          </li>
        </ul>
      </details>
    </div>

    <template v-if="audit">

      <div class="audit-section" data-testid="acceptance-must-not">
        <div class="section-head">
          <strong>负向约束 must_not</strong>
          <span class="faint">{{ mustNotSummary }}</span>
        </div>
        <p v-if="!mustNotRows.length" class="faint empty">本章未设置 must_not 负向约束。</p>
        <ul v-else class="audit-list">
          <li
            v-for="row in mustNotRows"
            :key="row.id"
            class="audit-item"
            :class="`st-${row.status}`"
            data-testid="acceptance-must-not-item"
            :data-status="row.status"
          >
            <div class="item-head">
              <span class="item-id">{{ row.id }}</span>
              <span class="badge" :class="`st-${row.status}`">{{ mustNotStatusLabel(row.status) }}</span>
            </div>
            <p class="item-text">{{ row.text }}</p>
            <p v-if="row.evidence" class="quote">
              原文证据：「{{ row.evidence }}」<span class="verify" :class="row.evidence_verified ? 'ok' : 'warn'">{{ row.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">未提供原文证据（未核验）</p>
            <p v-if="row.reason" class="reason">原因：{{ row.reason }}</p>
          </li>
        </ul>
      </div>

      <div class="audit-section" data-testid="acceptance-required-change">
        <div class="section-head">
          <strong>本章必须发生的变化</strong>
          <span
            class="badge"
            :class="`st-${requiredCheck.status}`"
            data-testid="acceptance-required-status"
            :data-status="requiredCheck.status"
          >{{ requiredStatusLabel(requiredCheck.status) }}</span>
        </div>
        <p class="item-text">
          {{ audit.required_change ? `required_change：${audit.required_change}` : "未设置 required_change" }}
        </p>
        <p v-if="requiredCheck.evidence" class="quote">
          原文证据：「{{ requiredCheck.evidence }}」<span class="verify" :class="requiredCheck.evidence_verified ? 'ok' : 'warn'">{{ verifyLabel(requiredCheck.evidence_verified) }}</span>
        </p>
        <p v-else-if="requiredCheck.status !== 'not_applicable'" class="faint">
          未提供原文证据（{{ verifyLabel(requiredCheck.evidence_verified) }}）
        </p>
        <p v-if="requiredCheck.reason" class="reason">原因：{{ requiredCheck.reason }}</p>
      </div>

      <div class="audit-section" data-testid="acceptance-state-events">
        <div class="section-head">
          <strong>状态事件 state_events</strong>
          <span class="faint">{{ audit.state_events?.length ?? 0 }} 条</span>
        </div>
        <p v-if="!(audit.state_events?.length)" class="faint empty">本章未记录状态变化事件。</p>
        <ul v-else class="audit-list">
          <li
            v-for="event in audit.state_events"
            :key="event.id"
            class="audit-item"
            data-testid="acceptance-state-event"
          >
            <div class="item-head">
              <strong>{{ event.subject }}</strong>
              <span class="item-action">{{ actionLabel(event.action) }}</span>
              <span v-if="event.irreversible" class="badge irreversible">
                不可逆{{ event.restriction_class ? `（${event.restriction_class}）` : "" }}
              </span>
            </div>
            <p class="item-text">状态：{{ event.resulting_state }}</p>
            <p v-if="event.evidence" class="quote">
              原文证据：「{{ event.evidence }}」<span class="verify" :class="event.evidence_verified ? 'ok' : 'warn'">{{ event.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">未提供原文证据（未核验）</p>
          </li>
        </ul>
      </div>

      <div class="audit-section" data-testid="acceptance-prior-checks">
        <div class="section-head">
          <strong>前序不可逆状态核对</strong>
          <span class="faint">{{ audit.prior_state_checks?.length ?? 0 }} 条</span>
        </div>
        <p v-if="!(audit.prior_state_checks?.length)" class="faint empty">没有需要核对的前序不可逆状态。</p>
        <ul v-else class="audit-list">
          <li
            v-for="row in audit.prior_state_checks"
            :key="row.entry_id"
            class="audit-item"
            :class="`st-${row.status}`"
            data-testid="acceptance-prior-check"
            :data-status="row.status"
          >
            <div class="item-head">
              <strong>{{ row.subject }}</strong>
              <span class="faint">{{ row.entry_id }}</span>
              <span class="badge" :class="`st-${row.status}`">{{ priorStatusLabel(row.status) }}</span>
            </div>
            <p class="item-text">
              前章第 {{ row.prior_chapter ?? "?" }} 章状态：{{ row.prior_state || "—" }}<span v-if="row.prior_action">（{{ actionLabel(row.prior_action) }}）</span>
            </p>
            <p v-if="row.prior_evidence" class="quote prior">前章证据：「{{ row.prior_evidence }}」</p>
            <p v-if="row.evidence" class="quote">
              本章证据：「{{ row.evidence }}」<span class="verify" :class="row.evidence_verified ? 'ok' : 'warn'">{{ row.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">
              本章未提供原文证据（{{ row.status === "not_referenced" ? "未提及该状态" : "未核验" }}）
            </p>
            <p v-if="row.reason" class="reason">原因：{{ row.reason }}</p>
          </li>
        </ul>
      </div>

      <div v-if="finaleGate" class="audit-section" data-testid="acceptance-finale-gate">
        <div class="section-head">
          <strong>终章收束门</strong>
          <span
            class="badge"
            :class="`tone-${finaleGateTone}`"
            data-testid="acceptance-finale-status"
            :data-status="finaleGate.status"
          >{{ finaleGateLabel }}</span>
        </div>
        <p v-if="finaleGate.ending_action" class="item-text">
          结尾最后动作 ending_action：{{ finaleGate.ending_action }}
        </p>
        <p v-if="finaleGate.required_change" class="item-text">
          required_change：{{ finaleGate.required_change }}
        </p>
        <ul class="audit-list">
          <li
            v-for="row in finaleGate.checks"
            :key="row.key"
            class="audit-item"
            :class="`st-${row.status}`"
            data-testid="acceptance-finale-check"
            :data-status="row.status"
          >
            <div class="item-head">
              <strong>{{ row.label }}</strong>
              <span class="badge" :class="`st-${row.status}`">{{ finaleCheckLabel(row.status) }}</span>
            </div>
            <p v-if="row.evidence" class="quote">
              原文证据：「{{ row.evidence }}」<span class="verify" :class="row.evidence_verified ? 'ok' : 'warn'">{{ row.evidence_verified ? "已核验" : "未核验" }}</span>
            </p>
            <p v-else class="faint">未提供原文证据（未核验）</p>
            <p v-if="row.reason" class="reason">原因：{{ row.reason }}</p>
          </li>
        </ul>
        <details v-if="finaleGate.last_paragraph" class="last-paragraph">
          <summary>最后一段原文</summary>
          <blockquote>{{ finaleGate.last_paragraph }}</blockquote>
        </details>
      </div>

      <details
        v-if="(audit.ledger_after?.length ?? 0) + (audit.focus_usage?.length ?? 0) > 0"
        class="audit-section acceptance-extra"
        data-testid="acceptance-ledger-extra"
      >
        <summary>
          状态账本与焦点冷却（账本 {{ audit.ledger_after?.length ?? 0 }} 条 · 焦点 {{ audit.focus_usage?.length ?? 0 }} 条）
        </summary>
        <div v-if="audit.ledger_after?.length" class="extra-block">
          <div class="extra-title">不可逆状态账本</div>
          <ul class="audit-list">
            <li
              v-for="entry in audit.ledger_after"
              :key="entry.entry_id"
              class="audit-item"
              data-testid="acceptance-ledger-entry"
            >
              <div class="item-head">
                <strong>{{ entry.subject }}</strong>
                <span class="item-action">{{ actionLabel(entry.action) }}</span>
                <span class="faint">第 {{ entry.chapter }} 章</span>
                <span v-if="entry.restriction_class" class="faint">{{ entry.restriction_class }}</span>
              </div>
              <p class="item-text">状态：{{ entry.state }}</p>
              <p v-if="entry.evidence" class="quote">原文证据：「{{ entry.evidence }}」</p>
            </li>
          </ul>
        </div>
        <div v-if="audit.focus_usage?.length" class="extra-block">
          <div class="extra-title">焦点使用与冷却</div>
          <ul class="audit-list">
            <li
              v-for="row in focusUsage"
              :key="row.entry_id"
              class="audit-item"
              :class="row.overused ? 'is-overused' : ''"
              data-testid="acceptance-focus-usage"
              :data-overused="row.overused ? 'true' : 'false'"
              :data-repeat-only="row.repeat_only ? 'true' : 'false'"
            >
              <div class="item-head">
                <strong>{{ row.entry_id }}</strong>
                <span v-if="row.kind" class="faint">{{ row.kind }}</span>
                <span class="badge" :class="row.used ? 'st-satisfied' : 'st-uncertain'">{{ row.used ? "已使用" : "未使用" }}</span>
                <span class="faint">{{ focusChangeLabel(row.changed_since_last) }}</span>
                <span v-if="row.overused" class="badge overused" data-testid="acceptance-focus-overused">母题超限（overused）</span>
                <span v-if="row.repeat_only" class="badge repeat-only" data-testid="acceptance-focus-repeat-only">仅复读（repeat_only）</span>
              </div>
              <p v-if="focusMentionText(row)" class="item-text focus-mention" data-testid="acceptance-focus-mentions">{{ focusMentionText(row) }}</p>
              <p v-if="row.change_note" class="item-text">{{ row.change_note }}</p>
              <p v-if="row.evidence" class="quote">
                原文证据：「{{ row.evidence }}」<span class="verify" :class="row.evidence_verified ? 'ok' : 'warn'">{{ row.evidence_verified ? "已核验" : "未核验" }}</span>
              </p>
              <p v-if="row.reason" class="reason">原因：{{ row.reason }}</p>
            </li>
          </ul>
        </div>
      </details>

      <details v-if="audit.warnings?.length" class="audit-section acceptance-extra" data-testid="acceptance-warnings">
        <summary>验收备注（{{ audit.warnings.length }}）</summary>
        <ul class="warning-list">
          <li v-for="(warning, index) in audit.warnings" :key="index">{{ warning }}</li>
        </ul>
      </details>
    </template>
  </section>
</template>

<style scoped>
.acceptance-report {
  border: 1px solid var(--border, #dde);
  border-radius: var(--radius-md, 8px);
  padding: 10px 12px;
  margin: 8px 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  font-size: var(--fs-sm, 13px);
  color: var(--fg);
  background: var(--bg-elev, transparent);
}
.acceptance-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.acceptance-title { font-size: var(--fs-md, 14px); }
.verdict {
  display: flex; align-items: flex-start; gap: 8px;
  padding: 8px 10px; border-radius: var(--radius-md, 8px);
  border: 1px solid var(--border, #dde);
}
.verdict.tone-pass { background: var(--ok-soft, #e2f2eb); color: var(--ok, #36785f); border-color: var(--ok, #36785f); }
.verdict.tone-fail { background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54); border-color: var(--danger, #b14f54); }
.verdict.tone-warn { background: var(--warn-soft, #f8eedc); color: var(--warn, #9b6b2d); border-color: var(--warn, #9b6b2d); }
.verdict.tone-neutral { background: var(--bg-sunken, #f1f2f4); color: var(--fg-muted, #667); }
.verdict-copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.verdict-copy strong { font-size: var(--fs-md, 14px); line-height: 1.4; }
.verdict-sub { font-size: var(--fs-xs, 12px); line-height: 1.5; }
.acceptance-explainer, .acceptance-note, .acceptance-missing, .meta-line {
  margin: 0; font-size: var(--fs-xs, 12px); color: var(--fg-muted, #667);
  line-height: 1.6; overflow-wrap: anywhere;
}
.acceptance-missing { color: var(--danger, #b14f54); font-weight: 600; }
.audit-unfinished {
  padding: 8px 10px; border-radius: var(--radius-md, 8px);
  background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54);
  border: 1px solid var(--danger, #b14f54);
  font-size: var(--fs-xs, 12px); line-height: 1.55; overflow-wrap: anywhere;
}
.audit-unfinished strong { display: block; font-size: var(--fs-sm, 13px); }
.audit-error { display: block; opacity: .85; }
.layers { display: grid; gap: 4px; }
.layer-row {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 5px 8px; border: 1px solid var(--border, #dde); border-left-width: 3px;
  border-radius: 6px; background: var(--bg-sunken, #f7f8f7);
  font-size: var(--fs-xs, 12px); min-width: 0;
}
.layer-row.tone-pass { border-left-color: var(--ok, #36785f); }
.layer-row.tone-fail { border-left-color: var(--danger, #b14f54); background: var(--danger-soft, #fae6e6); }
.layer-row.tone-warn { border-left-color: var(--warn, #9b6b2d); background: var(--warn-soft, #f8eedc); }
.layer-row.tone-neutral { border-left-color: var(--border-strong, #bdc9c4); }
.layer-name { font-weight: 600; white-space: nowrap; }
.layer-state { font-weight: 600; text-align: right; overflow-wrap: anywhere; }
.layer-row.tone-pass .layer-state { color: var(--ok, #36785f); }
.layer-row.tone-fail .layer-state { color: var(--danger, #b14f54); }
.layer-row.tone-warn .layer-state { color: var(--warn, #9b6b2d); }
.layer-row.tone-neutral .layer-state { color: var(--fg-muted, #667); font-weight: 500; }
.audit-section {
  border-top: 1px dashed var(--border, #dde); padding-top: 8px;
  display: flex; flex-direction: column; gap: 6px; min-width: 0;
}
.audit-section > summary { cursor: pointer; font-weight: 600; font-size: var(--fs-sm, 13px); }
.section-head {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  flex-wrap: wrap; font-size: var(--fs-sm, 13px);
}
.audit-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
.audit-item {
  border: 1px solid var(--border, #dde); border-left: 3px solid var(--border-strong, #bdc9c4);
  border-radius: 6px; padding: 6px 8px; background: var(--bg-elev, transparent);
  min-width: 0; overflow-wrap: anywhere;
}
.audit-item.st-satisfied, .audit-item.st-consistent,
.audit-item.st-reacquired, .audit-item.st-passed { border-left-color: var(--ok, #36785f); }
.audit-item.st-violated, .audit-item.st-failed { border-left-color: var(--danger, #b14f54); background: var(--danger-soft, #fae6e6); }
.audit-item.st-uncertain { border-left-color: var(--warn, #9b6b2d); }
.audit-item.st-contradicted { border-left-color: var(--danger, #b14f54); background: var(--danger-soft, #fae6e6); }
.audit-item.st-updated { border-left-color: var(--ok, #36785f); }
.audit-item.st-not_referenced { border-left-color: var(--border-strong, #bdc9c4); }
.audit-item.is-overused { border-left-color: var(--danger, #b14f54); background: var(--danger-soft, #fae6e6); }
.audit-item.st-not_applicable { border-left-color: var(--border-strong, #bdc9c4); }
.item-head { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; font-size: var(--fs-xs, 12px); }
.item-id, code { font-family: var(--font-mono, monospace); font-size: var(--fs-2xs, 11px); overflow-wrap: anywhere; }
.item-text { margin: 3px 0 0; font-size: var(--fs-sm, 13px); line-height: 1.55; overflow-wrap: anywhere; }
.item-action { color: var(--fg-muted, #667); }
.quote { margin: 3px 0 0; font-size: var(--fs-xs, 12px); line-height: 1.55; color: var(--fg-muted, #667); overflow-wrap: anywhere; }
.quote.prior { border-left: 2px solid var(--border, #dde); padding-left: 6px; }
.reason { margin: 2px 0 0; font-size: var(--fs-xs, 12px); color: var(--fg-muted, #667); overflow-wrap: anywhere; }
.faint { color: var(--fg-faint, #667); font-size: var(--fs-xs, 12px); }
.empty { margin: 0; }
.verify { margin-left: 4px; font-size: var(--fs-2xs, 11px); padding: 1px 5px; border-radius: 8px; white-space: nowrap; }
.verify.ok { background: var(--ok-soft, #e2f2eb); color: var(--ok, #36785f); }
.verify.warn { background: var(--warn-soft, #f8eedc); color: var(--warn, #9b6b2d); }
.badge {
  display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 9px;
  font-size: var(--fs-2xs, 11px); background: var(--bg-sunken, #f1f2f4);
  color: var(--fg-muted, #667); white-space: nowrap;
}
.badge.st-satisfied, .badge.st-consistent, .badge.st-reacquired,
.badge.st-passed, .badge.tone-pass { background: var(--ok-soft, #e2f2eb); color: var(--ok, #36785f); }
.badge.st-violated, .badge.st-failed, .badge.tone-fail { background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54); }
.badge.st-uncertain, .badge.tone-warn { background: var(--warn-soft, #f8eedc); color: var(--warn, #9b6b2d); }
.badge.st-contradicted { background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54); }
.badge.st-updated { background: var(--ok-soft, #e2f2eb); color: var(--ok, #36785f); }
.badge.st-not_referenced { background: var(--bg-sunken, #f1f2f4); color: var(--fg-muted, #667); }
.badge.st-not_applicable, .badge.tone-neutral { background: var(--bg-sunken, #f1f2f4); color: var(--fg-muted, #667); }
.badge.irreversible { background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54); }
.badge.overused {
  background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54);
  border: 1px solid var(--danger, #b14f54); font-weight: 600;
}
.badge.repeat-only { background: var(--warn-soft, #f8eedc); color: var(--warn, #9b6b2d); }
.badge.fact-category { background: var(--bg-sunken, #f1f2f4); color: var(--fg-muted, #667); }
.blocking-section > summary { color: var(--danger, #b14f54); }
.blocking-item { border-left-color: var(--danger, #b14f54); }
.layer-badge { background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54); }
.last-paragraph summary { cursor: pointer; font-size: var(--fs-xs, 12px); color: var(--fg-muted, #667); }
.last-paragraph blockquote {
  margin: 4px 0 0; padding: 6px 8px; border-left: 2px solid var(--border, #dde);
  background: var(--bg-sunken, #f7f8f7); font-size: var(--fs-xs, 12px);
  line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere;
}
.extra-block { display: grid; gap: 4px; }
.extra-title { font-size: var(--fs-xs, 12px); font-weight: 600; color: var(--fg-muted, #667); }
.fact-continuity-alert {
  padding: 7px 9px; border-radius: 6px;
  border: 1px solid var(--danger, #b14f54);
  background: var(--danger-soft, #fae6e6); color: var(--danger, #b14f54);
  font-size: var(--fs-xs, 12px); line-height: 1.55; overflow-wrap: anywhere;
}
.fact-continuity-alert strong { display: block; font-size: var(--fs-sm, 13px); }
.fact-block { display: grid; gap: 4px; }
.fact-ledger-details > summary {
  cursor: pointer; font-size: var(--fs-xs, 12px);
  color: var(--fg-muted, #667); font-weight: 600;
}
.fact-ledger-details[open] > summary { margin-bottom: 4px; }
.focus-mention { font-weight: 600; }
.warning-list {
  margin: 0; padding-left: 18px; font-size: var(--fs-xs, 12px);
  color: var(--fg-muted, #667); line-height: 1.6; overflow-wrap: anywhere;
}
@media (max-width: 720px) {
  .acceptance-report { padding: 8px; }
  .layer-row { align-items: flex-start; }
}
</style>
