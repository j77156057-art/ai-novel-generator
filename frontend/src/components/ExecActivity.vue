<script setup lang="ts">
/**
 * 三层收敛的「真实执行」活动条（upgrade2 / U-A；upgrade3 可观测强化）。
 *
 * L1 当前动作：阶段、真实工具名/参数、活动中的耗时；
 * L2 阶段轨 + 步骤列表（默认折叠，按 tool.seq 排序去重）；
 * L3 单步详情（Pretty / JSON 双视角，键盘可达）。
 *
 * 显示的时间来自 server `at_ms`，事件间隔里由本组件按单调时钟补间；不伪造步骤
 * 或百分比。`denied` 是「模型想调但不能调/本轮仅讨论」，用中性色，不是错误。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { ExecPhase, ExecStep } from "@/api/types";

const props = withDefaults(
  defineProps<{
    phase: ExecPhase;
    steps: ExecStep[];
    thinking?: { chars: number; elapsed_ms: number } | null;
    durationMs?: number | null;
    streaming?: boolean;
    /** 后端事件里的真实说明（如「正在执行 read_outline」或降级原因）。 */
    message?: string | null;
    /** 收尾时仍未确认的待确认卡片数（来自 done 事件）。 */
    pendingCount?: number | null;
  }>(),
  { thinking: null, durationMs: null, streaming: false, message: null, pendingCount: null },
);

const openStep = ref<number | null>(null);
const viewMode = ref<"pretty" | "json">("pretty");
const showAll = ref(false);
const STEP_LIMIT = 24;

const PHASE_TEXT: Record<ExecPhase, string> = {
  queued: "排队中",
  retrieving: "读资料",
  thinking: "思考",
  tool: "调工具",
  writing: "写正文",
  finalizing: "收尾",
  done: "完成",
  error: "出错",
  needs_human: "等你确认",
};

const PHASE_HEADLINE: Record<ExecPhase, string> = {
  queued: "已进入队列",
  retrieving: "正在检索真实资料",
  thinking: "模型正在推演",
  tool: "正在调用工具",
  writing: "正在写回答",
  finalizing: "正在整理结果",
  done: "本轮已完成",
  error: "本轮执行中断",
  needs_human: "需要你确认",
};

const PHASE_RAIL: { key: ExecPhase; label: string }[] = [
  { key: "queued", label: "排队" },
  { key: "retrieving", label: "资料" },
  { key: "thinking", label: "推演" },
  { key: "tool", label: "工具" },
  { key: "writing", label: "成文" },
  { key: "finalizing", label: "收尾" },
];

const sortedSteps = computed(() =>
  [...props.steps].sort((left, right) => (left.seq ?? 0) - (right.seq ?? 0)));

const visibleSteps = computed(() =>
  showAll.value ? sortedSteps.value : sortedSteps.value.slice(0, STEP_LIMIT));

const runningStep = computed(() =>
  sortedSteps.value.find((step) => step.status === "running") ?? null);

const counts = computed(() => {
  const out = { ok: 0, denied: 0, error: 0, running: 0, interrupted: 0, cached: 0 };
  for (const step of sortedSteps.value) {
    const status = (step.status || "ok").toLowerCase();
    if (status === "ok") {
      out.ok += 1;
      if (step.cached) out.cached += 1;
    } else if (status === "denied") out.denied += 1;
    else if (status === "error") out.error += 1;
    else if (status === "running") out.running += 1;
    else if (status === "interrupted") out.interrupted += 1;
    else out.ok += 1;
  }
  return out;
});

const summary = computed(() => {
  const parts: string[] = [];
  const total = sortedSteps.value.length;
  if (total) {
    const c = counts.value;
    const allOk = c.ok === total;
    if (allOk) {
      // 兼容既有 L1 口径；只有全部成功/缓存命中（或正在执行的 ok）才称「读资料」。
      parts.push(`读资料 ${total} 项`);
    } else {
      parts.push(`工具 ${total} 次`);
      const detail: string[] = [];
      if (c.ok) detail.push(`成功 ${c.ok}`);
      if (c.error) detail.push(`失败 ${c.error}`);
      if (c.denied) detail.push(`未执行 ${c.denied}`);
      if (c.running) detail.push(`进行中 ${c.running}`);
      if (c.interrupted) detail.push(`中断 ${c.interrupted}`);
      if (detail.length) parts.push(detail.join(" · "));
      if (c.cached) parts.push(`缓存 ${c.cached}`);
    }
  }
  if (props.phase === "thinking" && props.thinking) {
    const elapsed = props.thinking.elapsed_ms ?? 0;
    parts.push(`思考 ${(elapsed / 1000).toFixed(1)}s`);
  } else if (props.thinking && props.thinking.chars > 0) {
    // 写作/收尾阶段的心跳仍会带累计推理字数，但不能把当前阶段耗时叫作「思考 N 秒」。
    parts.push(`已推理 ${props.thinking.chars} 字`);
  }
  if (props.pendingCount && props.pendingCount > 0 && !props.streaming) {
    parts.push(`待确认 ${props.pendingCount} 项`);
  }
  parts.push(PHASE_TEXT[props.phase] ?? props.phase);
  return parts.join(" · ");
});

const active = computed(() => props.streaming
  && props.phase !== "needs_human"
  && props.phase !== "done"
  && props.phase !== "error");

const headline = computed(() => {
  if (props.streaming && runningStep.value) return `正在执行 ${runningStep.value.name || "工具"}`;
  if (props.phase === "done" && (props.pendingCount ?? 0) > 0) {
    return `已收尾 · 等你确认 ${props.pendingCount} 项`;
  }
  return PHASE_HEADLINE[props.phase] ?? props.phase;
});

function shortArgs(step: ExecStep): string {
  const text = (step.args_preview ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.length > 96 ? `${text.slice(0, 96)}…` : text;
}

const statusLine = computed(() => {
  const step = runningStep.value;
  if (step) {
    const args = shortArgs(step);
    return args ? `${step.name} · ${args}` : step.name;
  }
  if (props.message) return props.message;
  if (props.phase === "error") return "流未正常收尾，已保留收到的执行记录";
  return "";
});

const activeIndex = computed(() => {
  if (props.phase === "done" || props.phase === "error" || props.phase === "needs_human") {
    return PHASE_RAIL.length;
  }
  const index = PHASE_RAIL.findIndex((item) => item.key === props.phase);
  return index < 0 ? 0 : index;
});

const rail = computed(() => PHASE_RAIL.map((item, index) => {
  let state = "todo";
  if (props.phase === "error") {
    state = index < activeIndex.value ? "done" : index === activeIndex.value ? "failed" : "todo";
  } else if (props.phase === "done" || props.phase === "needs_human") {
    state = "done";
  } else if (index < activeIndex.value) state = "done";
  else if (index === activeIndex.value) state = "active";
  return { ...item, state };
}));

const progressPct = computed(() => {
  if (props.phase === "done" || props.phase === "needs_human") return 100;
  if (props.phase === "error") return 100;
  return Math.round((activeIndex.value / PHASE_RAIL.length) * 100);
});

// —— 实时计时：server at_ms 是基准，静默间隔用本地单调增量补齐 ———
const nowMs = ref(Date.now());
const anchorAt = ref(Date.now());
watch(() => props.durationMs, () => { anchorAt.value = Date.now(); nowMs.value = Date.now(); });
let ticker: ReturnType<typeof setInterval> | null = null;
function stopTicker(): void {
  if (ticker !== null) {
    clearInterval(ticker);
    ticker = null;
  }
}
function startTicker(): void {
  stopTicker();
  if (typeof window === "undefined") return;
  nowMs.value = Date.now();
  ticker = setInterval(() => { nowMs.value = Date.now(); }, 250);
}
watch(active, (value) => { if (value) startTicker(); else { stopTicker(); nowMs.value = Date.now(); } }, { immediate: true });
onMounted(() => { if (active.value) startTicker(); });
onBeforeUnmount(stopTicker);

const liveElapsedMs = computed(() => {
  const base = props.durationMs ?? 0;
  if (!active.value) return base;
  return Math.max(base, base + Math.max(0, nowMs.value - anchorAt.value));
});

function formatDuration(ms: number): string {
  return `${(Math.max(0, ms) / 1000).toFixed(1)} s`;
}

const durationText = computed(() => {
  if (!active.value && (props.durationMs === null || props.durationMs === undefined)) return "";
  if (props.phase === "queued" && sortedSteps.value.length === 0
      && !props.streaming && !props.durationMs) return "";
  if (active.value) {
    return `${formatDuration(liveElapsedMs.value)} · 已用`;
  }
  const base = `${formatDuration(props.durationMs ?? 0)} · 工具 ${sortedSteps.value.length} 次`;
  return (props.pendingCount ?? 0) > 0 ? `${base} · 待确认 ${props.pendingCount} 项` : base;
});

const omittedSteps = computed(() =>
  Math.max(0, sortedSteps.value.length - visibleSteps.value.length));

function statusLabel(step: ExecStep): string {
  const status = (step.status || "ok").toLowerCase();
  if (status === "ok") return step.cached ? "缓存命中" : "完成";
  if (status === "running") return "执行中";
  if (status === "denied") return "未执行";
  if (status === "error") return "失败";
  if (status === "interrupted") return "已中断";
  return status || "完成";
}

function rawStatus(step: ExecStep): string {
  return (step.status || "ok").toLowerCase();
}

function prettyArgs(step: ExecStep): string {
  const text = (step.args_preview ?? "").trim();
  if (!text) return "（无参数）";
  // 完整 JSON 参数先格式化，避免把值里的逗号/等号拆坏。
  if ((text.startsWith("{") && text.endsWith("}")) || (text.startsWith("[") && text.endsWith("]"))) {
    try {
      return JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      /* 被后端截断的 JSON 走普通文本展示 */
    }
  }
  // 只按顶层 & / ; 分参数；值内的逗号、等号保持原样。
  const parts = text.split(/[&;]\s*(?=[\w\u4e00-\u9fff.-]+\s*=)/).filter((part) => part.trim());
  return parts.map((part) => {
    const index = part.indexOf("=");
    if (index <= 0) return part.trim();
    const key = part.slice(0, index).trim();
    const value = part.slice(index + 1).trim();
    // 富文本展示保持 `key: value` 的既有口径；含 '=' 的值不再切第二次。
    return key && value ? `${key}: ${value}` : part.trim();
  }).join("\n");
}

function toggleStep(step: ExecStep): void {
  openStep.value = openStep.value === step.seq ? null : step.seq;
  if (openStep.value !== null) viewMode.value = "pretty";
}

function stepDetailId(step: ExecStep): string {
  return `exec-step-detail-${step.seq}`;
}
</script>

<template>
  <div class="exec-activity-wrap" :class="[`phase-${phase}`, { 'is-active': active }]">
    <div class="exec-console" role="group" aria-label="创作助手执行过程" :aria-busy="active">
      <div class="exec-activity" data-testid="exec-activity" role="status" aria-live="polite" aria-atomic="true">
        <span class="live-dot" aria-hidden="true"><i></i></span>
        <div class="exec-main">
          <div class="exec-headline">
            <strong class="exec-live-label">{{ headline }}</strong>
            <span class="exec-summary">{{ summary }}</span>
          </div>
          <p v-if="statusLine" class="exec-message" data-testid="exec-message">{{ statusLine }}</p>
        </div>
        <span v-if="durationText" class="exec-duration">{{ durationText }}</span>
      </div>

      <div class="exec-progress" aria-hidden="true">
        <span :class="{ live: active }" :style="{ width: progressPct + '%' }"></span>
      </div>

      <ol class="exec-rail" aria-label="本轮执行阶段">
        <li v-for="item in rail" :key="item.key" :class="`rail-${item.state}`" :aria-current="item.state === 'active' ? 'step' : undefined">
          <i aria-hidden="true"></i><span>{{ item.label }}</span>
        </li>
      </ol>

      <details v-if="sortedSteps.length" class="exec-steps" data-testid="exec-steps">
        <summary>
          执行步骤（{{ sortedSteps.length }}）
          <span v-if="counts.cached" class="exec-cache-note">· 缓存命中 {{ counts.cached }}</span>
          <span v-if="counts.running" class="exec-running-note">· 执行中 {{ counts.running }}</span>
        </summary>
        <ol class="exec-step-list">
          <li
            v-for="step in visibleSteps"
            :key="step.seq"
            class="exec-step"
            :class="[`status-${rawStatus(step)}`, { 'is-denied': step.status === 'denied' }]"
            :data-status="rawStatus(step)"
            data-testid="exec-step"
          >
            <button
              type="button"
              class="exec-step-head"
              :aria-expanded="openStep === step.seq"
              :aria-controls="stepDetailId(step)"
              :aria-label="`${step.name}，${statusLabel(step)}，耗时 ${step.latency_ms} ms`"
              @click="toggleStep(step)"
            >
              <span class="exec-step-dot" aria-hidden="true"></span>
              <span class="exec-step-name">{{ step.name }}</span>
              <span v-if="step.cached" class="exec-step-cached">缓存</span>
              <span class="exec-step-status">{{ statusLabel(step) }}<small class="exec-step-raw" aria-hidden="true">{{ rawStatus(step) }}</small></span>
              <span class="exec-step-latency">{{ step.latency_ms }} ms</span>
              <span class="exec-chevron" aria-hidden="true">{{ openStep === step.seq ? "−" : "+" }}</span>
            </button>
            <div
              v-if="openStep === step.seq"
              :id="stepDetailId(step)"
              class="exec-step-detail"
              role="region"
              :aria-label="`${step.name} 调用详情`"
            >
              <div class="exec-detail-tabs" role="tablist" aria-label="详情视图">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="viewMode === 'pretty'"
                  :class="{ on: viewMode === 'pretty' }"
                  @click="viewMode = 'pretty'"
                >Pretty</button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="viewMode === 'json'"
                  :class="{ on: viewMode === 'json' }"
                  @click="viewMode = 'json'"
                >JSON</button>
              </div>
              <pre v-if="viewMode === 'pretty'" data-testid="exec-step-pretty" role="tabpanel">{{
                prettyArgs(step)
              }}</pre>
              <pre v-else data-testid="exec-step-json" role="tabpanel">{{
                JSON.stringify(step, null, 2)
              }}</pre>
              <p v-if="step.message" class="exec-step-message">{{ step.message }}</p>
            </div>
          </li>
        </ol>
        <div v-if="sortedSteps.length > STEP_LIMIT" class="exec-more">
          <button v-if="!showAll" type="button" class="exec-more-btn" @click="showAll = true">
            显示全部步骤（另有 {{ omittedSteps }} 项）
          </button>
          <button v-else type="button" class="exec-more-btn" @click="showAll = false">收起较早步骤</button>
        </div>
      </details>

      <p v-if="phase === 'error' && message" class="exec-error-detail" role="alert">{{ message }}</p>
    </div>
  </div>
</template>

<style scoped>
.exec-activity-wrap {
  --exec-ink: var(--fg);
  --exec-line: var(--border);
  display: block;
  margin: 8px 0 12px;
}
.exec-console {
  position: relative;
  overflow: hidden;
  border: 1px solid color-mix(in srgb, var(--accent-line) 58%, var(--border));
  border-radius: 14px;
  padding: 12px 14px 10px;
  background:
    radial-gradient(120% 120% at 100% 0%, color-mix(in srgb, var(--accent-soft) 72%, transparent) 0%, transparent 52%),
    linear-gradient(135deg, color-mix(in srgb, var(--bg-elev) 88%, var(--accent-soft)), var(--bg-elev));
  box-shadow: 0 12px 30px -24px color-mix(in srgb, var(--accent) 52%, transparent), inset 0 1px 0 color-mix(in srgb, #fff 42%, transparent);
  transition: border-color var(--dur-3) var(--ease-standard), box-shadow var(--dur-3) var(--ease-standard);
}
.exec-activity-wrap.is-active .exec-console {
  border-color: color-mix(in srgb, var(--accent) 48%, var(--border));
  box-shadow: 0 14px 34px -24px color-mix(in srgb, var(--accent) 60%, transparent), inset 0 1px 0 color-mix(in srgb, #fff 42%, transparent);
}
.exec-activity-wrap.phase-error .exec-console {
  border-color: color-mix(in srgb, var(--danger) 46%, var(--border));
}
.exec-activity-wrap.phase-needs_human .exec-console {
  border-color: color-mix(in srgb, var(--warn) 48%, var(--border));
}
.exec-activity {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 10px 12px;
  color: var(--exec-ink);
  font-size: var(--fs-sm);
}
.live-dot {
  position: relative;
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  margin-top: 1px;
  display: inline-grid;
  place-items: center;
  border-radius: 50%;
  background: color-mix(in srgb, var(--accent-soft) 82%, var(--bg-elev));
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
}
.live-dot::before {
  content: "";
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: conic-gradient(from 220deg, var(--accent) 0deg, color-mix(in srgb, var(--accent) 25%, transparent) 170deg, transparent 270deg);
  opacity: 0.7;
}
.live-dot i {
  position: absolute;
  inset: 7px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent) 32%, transparent);
}
.phase-done .live-dot::before {
  display: none;
}
.phase-done .live-dot i {
  box-shadow: none;
  background: var(--ok, var(--accent));
}
.phase-error .live-dot {
  border-color: color-mix(in srgb, var(--danger) 42%, transparent);
}
.phase-error .live-dot i {
  background: var(--danger);
}
.phase-needs_human .live-dot {
  border-color: color-mix(in srgb, var(--warn) 44%, transparent);
}
.phase-needs_human .live-dot i {
  background: var(--warn);
}
.is-active .live-dot::before {
  animation: exec-orbit 1.6s linear infinite;
}
.is-active .live-dot i {
  animation: exec-breathe 1.25s var(--ease-standard) infinite alternate;
}
.exec-main {
  flex: 1 1 220px;
  min-width: 0;
}
.exec-headline {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
  min-width: 0;
}
.exec-live-label {
  font-size: var(--fs-md);
  font-weight: 650;
  letter-spacing: 0.01em;
  color: var(--fg);
}
.exec-summary {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.5;
}
.exec-message {
  margin: 4px 0 0;
  min-width: 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.55;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.exec-duration {
  flex: 0 0 auto;
  margin-left: auto;
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--border) 82%, transparent);
  border-radius: 999px;
  background: color-mix(in srgb, var(--bg-elev) 72%, transparent);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.exec-progress {
  height: 3px;
  margin: 9px 0 8px 36px;
  border-radius: 99px;
  overflow: hidden;
  background: color-mix(in srgb, var(--border) 68%, transparent);
}
.exec-progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--accent), color-mix(in srgb, var(--accent) 55%, var(--fg)));
  transition: width var(--dur-3) var(--ease-out);
}
.exec-progress span.live {
  background-size: 200% 100%;
  animation: exec-flow 1.6s linear infinite;
}
.phase-error .exec-progress span {
  background: var(--danger);
}
.exec-rail {
  list-style: none;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin: 0 0 2px 36px;
  padding: 0;
}
.exec-rail li {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--fg-faint, var(--fg-muted));
  font-size: var(--fs-2xs);
  line-height: 1.4;
  opacity: 0.72;
}
.exec-rail i {
  display: inline-block;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.55;
}
.exec-rail .rail-done {
  color: var(--fg-muted);
  opacity: 1;
}
.exec-rail .rail-done i {
  background: var(--accent);
  opacity: 1;
}
.exec-rail .rail-active {
  color: var(--accent-ink, var(--accent));
  font-weight: 650;
  opacity: 1;
}
.exec-rail .rail-active i {
  background: var(--accent);
  opacity: 1;
  animation: rail-pulse 0.9s var(--ease-standard) infinite alternate;
}
.exec-rail .rail-failed {
  color: var(--danger);
  font-weight: 650;
  opacity: 1;
}
.exec-rail .rail-failed i {
  background: var(--danger);
  opacity: 1;
}
.exec-steps {
  border-top: 1px dashed color-mix(in srgb, var(--border) 82%, transparent);
  margin-top: 9px;
  padding-top: 0;
}
.exec-steps > summary {
  cursor: pointer;
  list-style: none;
  padding: 8px 0 2px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  user-select: none;
}
.exec-steps > summary::-webkit-details-marker { display: none; }
.exec-steps > summary::before {
  content: "▸";
  display: inline-block;
  margin-right: 5px;
  color: var(--accent-ink, var(--accent));
  transition: transform var(--dur-2) var(--ease-standard);
}
.exec-steps[open] > summary::before { transform: rotate(90deg); }
.exec-cache-note, .exec-running-note { color: var(--fg-faint, var(--fg-muted)); margin-left: 4px; }
.exec-step-list {
  margin: 5px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.exec-step {
  border-radius: 9px;
}
.exec-step-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;
  min-height: 36px;
  padding: 6px 9px;
  border: 1px solid color-mix(in srgb, var(--border) 86%, transparent);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg-elev) 64%, transparent);
  color: var(--fg);
  font: inherit;
  font-size: var(--fs-xs);
  text-align: left;
  cursor: pointer;
  transition: transform var(--dur-1) var(--ease-standard), background var(--dur-2) var(--ease-standard), border-color var(--dur-2) var(--ease-standard);
}
.exec-step-head:hover {
  background: var(--bg-elev);
  border-color: color-mix(in srgb, var(--accent) 36%, var(--border));
  transform: translateY(-1px);
}
.exec-step-head:active { transform: scale(0.99); }
.exec-step-head:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.exec-step-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 6px;
  border-radius: 50%;
  background: var(--ok, var(--accent));
}
.exec-step.status-running .exec-step-dot {
  background: var(--accent);
  animation: rail-pulse 0.8s var(--ease-standard) infinite alternate;
}
.exec-step.status-error .exec-step-dot { background: var(--danger); }
.exec-step.status-denied .exec-step-dot { background: var(--fg-faint, var(--fg-muted)); }
.exec-step.status-interrupted .exec-step-dot { background: var(--warn); }
.exec-step-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 600;
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--fs-2xs);
  letter-spacing: 0.01em;
}
.exec-step-latency {
  flex: 0 0 auto;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.exec-step-status {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--fg);
  font-size: var(--fs-2xs);
  white-space: nowrap;
}
.exec-step-raw {
  color: var(--fg-faint, var(--fg-muted));
  font-size: 0.58rem;
  font-family: var(--font-mono, ui-monospace, monospace);
  opacity: 0.72;
}
.exec-step.is-denied .exec-step-status { color: var(--fg); opacity: 0.72; }
.exec-step.is-denied .exec-step-dot { opacity: 0.6; }
.exec-step-cached {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent-ink, var(--accent));
  font-size: 0.58rem;
  white-space: nowrap;
}
.exec-chevron {
  flex: 0 0 14px;
  text-align: center;
  color: var(--fg-faint, var(--fg-muted));
  font-size: var(--fs-md);
  line-height: 1;
}
.exec-step-detail {
  margin: 4px 0 2px 13px;
  padding: 6px 8px 8px 12px;
  border-left: 2px solid color-mix(in srgb, var(--accent) 38%, var(--border));
  animation: exec-detail-in var(--dur-2) var(--ease-out) 1;
}
.exec-detail-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 4px;
}
.exec-detail-tabs button {
  border: 1px solid transparent;
  border-radius: 6px;
  padding: 3px 8px;
  background: transparent;
  color: var(--fg-muted);
  font: inherit;
  font-size: var(--fs-2xs);
  cursor: pointer;
}
.exec-detail-tabs button.on {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink, var(--accent));
  font-weight: 650;
}
.exec-detail-tabs button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.exec-step-detail pre {
  margin: 4px 0;
  padding: 8px 10px;
  max-height: 220px;
  overflow: auto;
  overscroll-behavior: contain;
  border-radius: 8px;
  border: 1px solid color-mix(in srgb, var(--border) 75%, transparent);
  background: var(--bg-sunken);
  color: var(--fg);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--fs-2xs);
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.exec-step-message {
  margin: 4px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.exec-more { margin-top: 6px; }
.exec-more-btn {
  border: 0;
  background: transparent;
  padding: 4px 0;
  color: var(--accent-ink, var(--accent));
  font: inherit;
  font-size: var(--fs-2xs);
  cursor: pointer;
}
.exec-error-detail {
  margin: 8px 0 0 36px;
  padding: 7px 10px;
  border-left: 2px solid var(--danger);
  border-radius: 0 6px 6px 0;
  background: color-mix(in srgb, var(--danger-soft, var(--bg-sunken)) 72%, transparent);
  color: var(--fg);
  font-size: var(--fs-xs);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
@keyframes exec-orbit { to { transform: rotate(360deg); } }
@keyframes exec-breathe { from { transform: scale(0.75); opacity: 0.6; } to { transform: scale(1.08); opacity: 1; } }
@keyframes exec-flow { from { background-position: 200% 0; } to { background-position: -200% 0; } }
@keyframes rail-pulse { from { opacity: 0.45; transform: scale(0.82); } to { opacity: 1; transform: scale(1.08); } }
@keyframes exec-detail-in { from { opacity: 0; transform: translateY(-3px); } to { opacity: 1; transform: translateY(0); } }
@media (max-width: 560px) {
  .exec-console { padding: 10px 10px 8px; border-radius: 12px; }
  .exec-headline { gap: 2px 8px; }
  .exec-duration { margin-left: 0; }
  .exec-progress, .exec-rail { margin-left: 34px; }
  .exec-step-head { flex-wrap: wrap; min-height: 44px; gap: 4px 8px; padding: 8px 9px; }
  .exec-step-name { flex-basis: calc(100% - 24px); font-size: var(--fs-xs); }
  .exec-step-status { margin-left: 14px; }
  .exec-chevron { margin-left: auto; }
  .exec-error-detail { margin-left: 0; }
}
@media (prefers-reduced-motion: reduce) {
  .is-active .live-dot::before, .is-active .live-dot i, .exec-progress span.live,
  .exec-rail .rail-active i, .exec-step.status-running .exec-step-dot { animation: none; }
}
</style>
