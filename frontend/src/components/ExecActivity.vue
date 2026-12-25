<script setup lang="ts">
/**
 * 三层收敛的「真实执行」活动条（upgrade2 / U-A / UA4 + UA7 + UA8 + UA10）。
 *
 * L1 一行活动条（data-testid="exec-activity"）
 * L2 步骤列表（<details data-testid="exec-steps">，默认折叠）
 * L3 单步详情（Pretty / JSON 双视角）
 *
 * `denied` 是「模型想调但不能调」，**不是错误**：不得用 danger 色（VA6）。
 */
import { computed, ref } from "vue";
import type { ExecPhase, ExecStep } from "@/api/types";

const props = withDefaults(
  defineProps<{
    phase: ExecPhase;
    steps: ExecStep[];
    thinking?: { chars: number; elapsed_ms: number } | null;
    durationMs?: number | null;
    streaming?: boolean;
  }>(),
  { thinking: null, durationMs: null, streaming: false },
);

const openStep = ref<number | null>(null);
const viewMode = ref<"pretty" | "json">("pretty");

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

const summary = computed(() => {
  const parts: string[] = [];
  if (props.steps.length) parts.push(`读资料 ${props.steps.length} 项`);
  if (props.thinking && props.thinking.chars > 0) {
    parts.push(`思考 ${(props.thinking.elapsed_ms / 1000).toFixed(1)}s`);
  }
  parts.push(PHASE_TEXT[props.phase] ?? props.phase);
  return parts.join(" · ");
});

const durationText = computed(() => {
  if (props.durationMs === null || props.durationMs === undefined) return "";
  return `${(props.durationMs / 1000).toFixed(1)} s · 工具 ${props.steps.length} 次`;
});

const active = computed(() => props.streaming && props.phase !== "needs_human"
  && props.phase !== "done" && props.phase !== "error");

const sortedSteps = computed(() =>
  [...props.steps].sort((left, right) => (left.seq ?? 0) - (right.seq ?? 0)));

function prettyArgs(step: ExecStep): string {
  const text = (step.args_preview ?? "").trim();
  if (!text) return "（无参数）";
  return text
    .split(/[&,;]\s*/)
    .filter((part) => part.trim())
    .map((part) => {
      const index = part.indexOf("=");
      return index > 0
        ? `${part.slice(0, index)}: ${part.slice(index + 1)}`
        : part.trim();
    })
    .join("\n");
}

function toggleStep(step: ExecStep): void {
  openStep.value = openStep.value === step.seq ? null : step.seq;
}
</script>

<template>
  <div class="exec-activity-wrap" :class="[`phase-${phase}`, { 'is-active': active }]">
    <div class="exec-activity" data-testid="exec-activity">
      <span class="live-dot" aria-hidden="true"></span>
      <span class="exec-summary">{{ summary }}</span>
      <span v-if="durationText" class="exec-duration">{{ durationText }}</span>
    </div>

    <details v-if="sortedSteps.length" class="exec-steps" data-testid="exec-steps">
      <summary>执行步骤（{{ sortedSteps.length }}）</summary>
      <ol class="exec-step-list">
        <li
          v-for="step in sortedSteps"
          :key="`${step.seq}-${step.name}`"
          class="exec-step"
          :class="[`status-${step.status || 'ok'}`, { 'is-denied': step.status === 'denied' }]"
          data-testid="exec-step"
        >
          <button type="button" class="exec-step-head" @click="toggleStep(step)">
            <span class="exec-step-name">{{ step.name }}</span>
            <span class="exec-step-latency">{{ step.latency_ms }} ms</span>
            <span v-if="step.cached" class="exec-step-cached">命中缓存</span>
            <span class="exec-step-status">{{ step.status || "ok" }}</span>
          </button>
          <div v-if="openStep === step.seq" class="exec-step-detail">
            <div class="exec-detail-tabs">
              <button type="button" :class="{ on: viewMode === 'pretty' }"
                      @click="viewMode = 'pretty'">Pretty</button>
              <button type="button" :class="{ on: viewMode === 'json' }"
                      @click="viewMode = 'json'">JSON</button>
            </div>
            <pre v-if="viewMode === 'pretty'" data-testid="exec-step-pretty">{{
              prettyArgs(step)
            }}</pre>
            <pre v-else data-testid="exec-step-json">{{
              JSON.stringify(step, null, 2)
            }}</pre>
            <p v-if="step.message" class="exec-step-message">{{ step.message }}</p>
          </div>
        </li>
      </ol>
    </details>
  </div>
</template>

<style scoped>
.exec-activity-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--fs-sm);
}
.exec-activity {
  display: flex;
  align-items: center;
  gap: 8px;
}
.live-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  opacity: 0.9;
}
.phase-retrieving .live-dot,
.phase-queued .live-dot {
  animation: exec-shimmer var(--dur-2) var(--ease-standard) infinite alternate;
}
.phase-thinking .live-dot {
  animation: exec-shimmer var(--dur-4) var(--ease-standard) infinite alternate;
}
.phase-tool .live-dot {
  animation: spin 0.9s linear infinite;
}
.phase-needs_human .live-dot {
  background: #d9a441;
  animation: none;
}
@keyframes exec-shimmer {
  from { opacity: 0.35; }
  to { opacity: 1; }
}
.exec-duration {
  opacity: 0.7;
  animation: exec-fade var(--dur-3) var(--ease-out) 1;
}
@keyframes exec-fade {
  from { opacity: 0; }
  to { opacity: 0.7; }
}
.exec-step-list {
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.exec-step-head {
  display: flex;
  gap: 8px;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: transparent;
  padding: 4px 8px;
  font-size: var(--fs-sm);
  transition: transform var(--dur-1) var(--ease-standard);
}
.exec-step-head:hover {
  transform: translateY(-1px);
}
.exec-step-head:active {
  transform: scale(0.985);
}
.exec-step.is-denied .exec-step-status {
  /* denied 是「被规则拦下」，不是错误：用中性色，不用 danger 色（VA6）。 */
  color: var(--fg);
  opacity: 0.7;
}
.exec-step-detail pre {
  margin: 4px 0;
  padding: 8px;
  border-radius: 8px;
  background: var(--bg-sunken);
  overflow: auto;
  max-height: 200px;
}
.exec-detail-tabs button.on {
  font-weight: 600;
}
</style>
