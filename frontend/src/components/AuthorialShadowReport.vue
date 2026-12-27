<script setup lang="ts">
/**
 * Round 9 P0 · 作者性影子报告（只读、折叠、不常驻）。
 *
 * 纪律：
 * 1. 只报告：没有「应用 / 自动返修 / 改写」按钮；不阻断生成、不改正文；
 * 2. 每条指标必须能看到状态、置信度、原文证据、是否需要人工确认与局部建议；
 * 3. 旧后端缺接口（404 / 方法不存在）时**完全不渲染**，不阻塞阅读。
 */
import { computed, onMounted, ref, watch } from "vue";
import { api } from "@/api/client";
import { errorText } from "@/utils/errors";
import type { AuthorialShadowMetric, AuthorialShadowReport } from "@/api/types";

const props = defineProps<{ projectId: number; generationId: number }>();

const report = ref<AuthorialShadowReport | null>(null);
const available = ref(false);
const loading = ref(true);
const error = ref("");

const ROLE_LABELS: Record<string, string> = {
  normal: "常规推进", setup: "铺垫", transition: "过渡", aftermath: "余波",
  quiet: "安静 / 日常", build_up: "蓄势", climax: "高潮", finale: "终章",
};
const STATUS_LABELS: Record<string, string> = {
  clear: "未见明显信号",
  watch: "值得留意",
  flagged: "需人工复核",
  insufficient_data: "样本不足 / 暂不判断",
};

const attentionCount = computed(() => {
  const summary = report.value?.summary;
  if (!summary) return 0;
  return (summary.watch ?? 0) + (summary.flagged ?? 0);
});

const summaryLine = computed(() => {
  if (!report.value) return "作者性影子报告";
  if (attentionCount.value > 0) {
    return `作者性影子报告 · ${attentionCount.value} 项值得人工复核（只报告，不改稿）`;
  }
  return "作者性影子报告 · 5 项未见明显信号（只报告）";
});

function statusText(status: string): string {
  return STATUS_LABELS[status] ?? status;
}
function percent(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100)}%`;
}
function metricValue(metric: AuthorialShadowMetric): string {
  if (metric.unit === "rate") return `占比 ${percent(metric.value)}`;
  if (metric.unit === "index") return `均匀度指数 ${Number(metric.value).toFixed(2)}`;
  return String(metric.value);
}
function signalNumber(metric: AuthorialShadowMetric, key: string, digits = 2): string {
  const raw = metric.signals?.[key];
  return typeof raw === "number" && Number.isFinite(raw) ? raw.toFixed(digits) : "—";
}
function signalText(metric: AuthorialShadowMetric, key: string): string {
  const raw = metric.signals?.[key];
  return typeof raw === "number" || typeof raw === "string" ? String(raw) : "—";
}
function formatPercent(value: unknown): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${Math.round(n * 100)}%`;
}
function riskOf(err: unknown): number | null {
  const status = (err as { status?: number } | null)?.status;
  return typeof status === "number" ? status : null;
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  report.value = null;
  available.value = false;
  if (!props.generationId || typeof api.getAuthorialShadow !== "function") {
    loading.value = false;
    return;
  }
  try {
    const data = await api.getAuthorialShadow(props.projectId, props.generationId);
    if (data && Array.isArray(data.metrics) && data.metrics.length) {
      report.value = data;
      available.value = true;
    }
  } catch (err) {
    // 旧后端：没有这条 API（404）→ 静默不渲染；网络/5xx 才给轻量重试。
    if (riskOf(err) !== 404) {
      error.value = errorText(err);
    }
  } finally {
    loading.value = false;
  }
}

watch(() => props.generationId, () => { void load(); });
watch(() => props.projectId, () => { void load(); });
onMounted(load);
</script>

<template>
  <div v-if="available || error" class="authorial-shadow-wrap">
    <div v-if="error" class="authorial-shadow-error" role="status" data-testid="authorial-shadow-error">
      作者性影子报告暂不可用（{{ error }}）
      <button type="button" class="link-btn" @click="load">重试</button>
    </div>
    <details v-if="available && report" class="authorial-shadow" data-testid="authorial-shadow">
      <summary>
        {{ summaryLine }}
        <span v-if="report.human_review_required" class="shadow-hint" data-testid="authorial-shadow-human">
          含需人工确认项
        </span>
      </summary>

      <p class="shadow-lead" data-testid="authorial-shadow-readonly">
        只读影子报告：不阻断生成、不自动改写、也没有自动返修按钮。信号不是「AI 作者身份」判定，
        可能是有意为之；请结合原文证据判断。
      </p>
      <p class="shadow-context" data-testid="authorial-shadow-context">
        第 {{ report.chapter }} 章 · 章节策略 {{ ROLE_LABELS[report.chapter_policy.chapter_role] || report.chapter_policy.chapter_role }}
        （{{ report.chapter_policy.chapter_policy_source === "author" ? "作者设置" : "默认建议" }}）
        · 合约 revision {{ report.contract_revision }}
        <template v-if="report.contract_used.active_entries">
          · 本场适用已确认条目 {{ report.contract_used.active_entries }} 条
        </template>
      </p>

      <div class="shadow-metrics" data-testid="authorial-shadow-metrics">
        <article
          v-for="metric in report.metrics"
          :key="metric.id"
          class="shadow-metric"
          :class="`st-${metric.status}`"
          :data-testid="`authorial-shadow-metric-${metric.id}`"
          :data-status="metric.status"
        >
          <div class="metric-head">
            <strong>{{ metric.label }}</strong>
            <span class="status-badge" :class="`st-${metric.status}`" data-testid="metric-status">
              {{ statusText(metric.status) }}
            </span>
            <span class="metric-value">{{ metricValue(metric) }}</span>
            <span class="metric-meta">置信度 {{ percent(metric.confidence) }}</span>
            <span v-if="metric.needs_human_confirmation" class="confirm-badge" data-testid="metric-needs-confirm">
              需人工确认
            </span>
          </div>
          <p class="metric-summary">{{ metric.summary }}</p>

          <p v-if="metric.id === 'rhythm_uniformity' && metric.signals" class="metric-stats">
            句长 CV {{ signalNumber(metric, 'sentence_cv') }} · 段长 CV {{ signalNumber(metric, 'paragraph_cv') }}
            · {{ signalText(metric, 'sentences') }} 句 / {{ signalText(metric, 'eligible_paragraphs') }} 个合格段
            · 对白占比 {{ formatPercent(metric.signals.dialogue_ratio) }}
          </p>

          <div v-if="metric.evidence.length" class="metric-evidence" data-testid="authorial-shadow-evidence">
            <div class="evidence-title">原文证据</div>
            <blockquote v-for="ev in metric.evidence" :key="ev.id" class="evidence-row">
              <span v-if="ev.location" class="evidence-loc">{{ ev.location }}</span>
              <span class="evidence-quote">「{{ ev.quote }}」</span>
              <span class="evidence-note">{{ ev.note }}</span>
            </blockquote>
          </div>

          <p v-if="metric.suggestion" class="metric-suggestion" data-testid="metric-suggestion">
            <strong>局部建议：</strong>{{ metric.suggestion }}
          </p>
          <details v-if="metric.exemptions.length" class="metric-exemptions">
            <summary>可能是有意为之（人工确认时考虑）</summary>
            <ul>
              <li v-for="(item, index) in metric.exemptions" :key="index">{{ item }}</li>
            </ul>
          </details>
        </article>
      </div>

      <p class="shadow-disclaimer" data-testid="authorial-shadow-disclaimer">{{ report.disclaimer }}</p>
    </details>
  </div>
</template>

<style scoped>
.authorial-shadow-wrap { margin: 8px 0; }
.authorial-shadow { border: 1px solid var(--line, #dde); border-radius: 10px; padding: 8px 12px; }
.authorial-shadow summary { cursor: pointer; font-weight: 600; }
.shadow-hint { margin-left: 6px; font-size: 11px; color: #8a5a00; background: #fff2d6; padding: 1px 6px; border-radius: 9px; }
.shadow-lead { font-size: 12px; margin: 8px 0 4px; color: var(--fg-muted, #667); }
.shadow-context { font-size: 12px; margin: 0 0 8px; color: var(--fg-muted, #667); }
.shadow-metrics { display: grid; gap: 8px; margin: 8px 0; }
.shadow-metric { border: 1px solid var(--line, #dde); border-radius: 8px; padding: 7px 9px; border-left-width: 3px; }
.shadow-metric.st-clear { border-left-color: #2f7d57; }
.shadow-metric.st-watch { border-left-color: #c78a1a; }
.shadow-metric.st-flagged { border-left-color: #c23b3b; }
.shadow-metric.st-insufficient_data { border-left-color: #9aa3ad; }
.metric-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
.status-badge { padding: 1px 6px; border-radius: 9px; font-size: 11px; background: var(--bg-sunken, #f1f2f4); }
.status-badge.st-clear { background: #e2f4e9; color: #1b6542; }
.status-badge.st-watch { background: #fff2d6; color: #7a4b00; }
.status-badge.st-flagged { background: #fde4e4; color: #8c2020; }
.status-badge.st-insufficient_data { background: #eceef1; color: #5a6472; }
.metric-value { font-weight: 600; }
.metric-meta { color: var(--fg-muted, #667); }
.confirm-badge { padding: 1px 6px; border-radius: 9px; font-size: 11px; background: #fff2d6; color: #7a4b00; }
.metric-summary { margin: 4px 0; font-size: var(--fs-sm); line-height: 1.55; }
.metric-stats { margin: 2px 0 4px; font-size: 12px; color: var(--fg-muted, #667); }
.metric-evidence { margin: 4px 0; font-size: 12px; }
.evidence-title { font-weight: 600; color: var(--fg-muted, #667); margin-bottom: 2px; }
.evidence-row { margin: 3px 0; padding-left: 8px; border-left: 2px solid var(--line, #dde); }
.evidence-loc { color: var(--fg-muted, #667); margin-right: 4px; }
.evidence-quote { white-space: pre-wrap; overflow-wrap: anywhere; }
.evidence-note { display: block; color: var(--fg-muted, #667); margin-top: 1px; }
.metric-suggestion { margin: 4px 0 2px; font-size: var(--fs-sm); }
.metric-exemptions { font-size: 12px; color: var(--fg-muted, #667); margin-top: 3px; }
.metric-exemptions summary { cursor: pointer; }
.metric-exemptions ul { margin: 2px 0 0; padding-left: 18px; }
.shadow-disclaimer { font-size: 11px; color: var(--fg-muted, #667); margin: 6px 0 0; }
.authorial-shadow-error { font-size: 12px; color: var(--fg-muted, #667); padding: 4px 2px; }
</style>
