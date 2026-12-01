<script setup lang="ts">
/**
 * agent 编排决策调试面板。
 *
 * 向导是「agent 在护栏内编排」：顺序/跳过由模型决定，但受白名单约束，
 * 失败回落确定性序列。这些决策此前只写进 `session.plan`，界面看不到，
 * 排查「为什么这题没问」「为什么顺序变了」只能翻库。
 *
 * 边界：**只读展示**。不提供「改回去」「强制重排」按钮——流程控制仍归
 * 后端状态机所有，面板只负责让人看懂它做了什么。
 */
import { computed } from "vue";
import type { WizardPlanDebug } from "@/api/types";

defineOptions({ name: "WizardPlanDebug" });

const props = defineProps<{
  plan: WizardPlanDebug | null;
  /** 当前停在哪一步（用于解释「现在问的是不是计划里的第一项」）。 */
  currentStep?: string;
}>();

const MODE_LABEL: Record<string, string> = {
  agent: "agent 编排",
  deterministic: "确定性序列（已熔断）",
  "": "尚未编排",
};

const modeLabel = computed(() => MODE_LABEL[props.plan?.mode || ""] ?? props.plan?.mode ?? "");

const modeClass = computed(() => {
  const mode = props.plan?.mode || "";
  if (mode === "agent") return "ok";
  if (mode === "deterministic") return "warn";
  return "";
});

const last = computed(() => props.plan?.last || null);

const opLabel = computed(() => {
  const op = last.value?.op || "";
  if (op === "ask") return "重排追问顺序";
  if (op === "custom") return "插入自定义问题";
  if (op === "done") return "宣告信息足够";
  return op || "—";
});

const routeText = computed(() => {
  const route = last.value?.route || [];
  return route.length ? route.join(" → ") : "—";
});

const skipText = computed(() => {
  const skip = last.value?.skip || [];
  return skip.length ? skip.join("、") : "无";
});

const traceText = computed(() => {
  const trace = props.plan?.trace;
  if (!trace) return "";
  try {
    return JSON.stringify(trace, null, 2);
  } catch {
    return String(trace);
  }
});

const hasAny = computed(() => {
  const plan = props.plan;
  if (!plan) return false;
  return Boolean(
    plan.mode || plan.calls || (plan.order && plan.order.length) || (plan.skip && plan.skip.length)
  );
});
</script>

<template>
  <details v-if="plan && hasAny" class="wz-plan">
    <summary class="wz-plan-summary">
      <span class="tag" :class="modeClass">{{ modeLabel }}</span>
      <span class="faint">
        调用 {{ plan.calls }} 次<template v-if="plan.failures"> · 失败 {{ plan.failures }} 次</template>
      </span>
    </summary>

    <div class="wz-plan-body">
      <p v-if="!plan.enabled" class="faint">
        规划器开关已关闭（wizard_planner_mode=off），全程走确定性序列。
      </p>

      <template v-else>
        <div class="wz-plan-row">
          <span class="wz-plan-key">最近决策</span>
          <span>{{ opLabel }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">理由</span>
          <span>{{ last?.reason || "—" }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">计划顺序</span>
          <span class="mono">{{ routeText }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">跳过步骤</span>
          <span class="mono">{{ skipText }}</span>
        </div>
        <div v-if="plan.order.length" class="wz-plan-row">
          <span class="wz-plan-key">当前生效</span>
          <span class="mono">{{ plan.order.join(" → ") }}</span>
        </div>
        <div v-if="currentStep" class="wz-plan-row">
          <span class="wz-plan-key">当前这一步</span>
          <span class="mono">{{ currentStep }}</span>
        </div>
        <div v-if="plan.custom.length" class="wz-plan-row">
          <span class="wz-plan-key">自定义问题</span>
          <span>
            <span v-for="c in plan.custom" :key="c.key" class="wz-plan-custom">
              「{{ c.question }}」→ {{ c.field }}
            </span>
          </span>
        </div>
        <details v-if="traceText" class="wz-plan-trace">
          <summary class="faint">原始 trace</summary>
          <pre>{{ traceText }}</pre>
        </details>
      </template>
    </div>
  </details>
</template>

<style scoped>
.wz-plan {
  margin-top: var(--gap-sm);
  border: 1px dashed var(--border-strong, #ccc);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-xs);
}
.wz-plan-summary {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 6px 10px;
  cursor: pointer;
  list-style: none;
}
.wz-plan-summary::-webkit-details-marker {
  display: none;
}
.wz-plan-body {
  padding: 0 10px 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.wz-plan-row {
  display: flex;
  gap: 8px;
  line-height: 1.6;
}
.wz-plan-key {
  flex: 0 0 72px;
  color: var(--fg-muted);
}
.wz-plan-custom {
  display: inline-block;
  margin-right: 8px;
}
.wz-plan-trace pre {
  margin: 4px 0 0;
  padding: 6px;
  max-height: 220px;
  overflow: auto;
  background: var(--bg);
  border-radius: var(--radius-sm);
  font-size: var(--fs-xs);
  white-space: pre-wrap;
  word-break: break-all;
}
.tag.ok {
  color: var(--ok, #2f8f5b);
}
.tag.warn {
  color: var(--warn, #c98a1b);
}
</style>
