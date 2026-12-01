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
  agent: "智能编排",
  deterministic: "固定顺序（自动编排已回退）",
  "": "尚未编排",
};

/**
 * 内部步骤名 → 作者看得懂的人话。
 *
 * 面板是给普通作者看的，不能直接摆 `world → premise → book_scope` 这种
 * 工程键名。这里与后端 `wizard_registry.STEP_SPECS` 的口径保持一致，
 * 只换成更口语的说法（例如 length 叫「单段字数」，不是「字数」）。
 */
const STEP_LABELS: Record<string, string> = {
  branch: "创作方向",
  work_type: "篇幅类型",
  corpus: "参考语料",
  book_scope: "事实来源书",
  distill: "文风提炼",
  genre: "题材",
  pov: "写法",
  premise: "核心冲突",
  protagonist: "主角",
  world: "世界观约束",
  power: "金手指边界",
  tone: "整体调性",
  scale: "篇幅与更新",
  system: "力量体系",
  style: "平台风格",
  length: "单段字数",
  chapters: "写几段",
  outline: "大纲",
  cards: "角色卡",
  confirm: "确认",
  continue_from: "续写起点",
  character: "角色",
  scene: "情境",
};

const FIELD_LABELS: Record<string, string> = {
  premise: "核心冲突",
  protagonist: "主角",
  world: "世界观约束",
  power: "金手指边界",
  tone: "整体调性",
  direction: "后续走向",
};

// 长键先替换，避免 `book_scope` 被 `book` 之类的短键截断（当前没有短键，
// 但保留顺序约束，后面加键不会踩坑）。
const SORTED_STEPS = Object.entries(STEP_LABELS).sort(
  (a, b) => b[0].length - a[0].length,
);

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** 把一段人话里夹带的内部键名换成中文（模型写的理由常混进 book_scope/distill）。 */
function humanizeStepText(text: string): string {
  let out = text || "";
  for (const [key, label] of SORTED_STEPS) {
    out = out.replace(new RegExp(`\\b${escapeRegExp(key)}\\b`, "g"), label);
  }
  return out;
}

function stepLabel(key: string): string {
  return STEP_LABELS[key] || humanizeStepText(key);
}

function joinSteps(keys?: string[] | null): string {
  return keys && keys.length ? keys.map(stepLabel).join(" → ") : "—";
}

const modeLabel = computed(() => MODE_LABEL[props.plan?.mode || ""] ?? "编排中");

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
  return "其他调整";
});

const reasonText = computed(() => {
  const reason = last.value?.reason || "";
  return reason ? humanizeStepText(reason) : "—";
});

const routeText = computed(() => joinSteps(last.value?.route));

const skipText = computed(() => {
  const skip = last.value?.skip || [];
  return skip.length ? skip.map(stepLabel).join("、") : "无";
});

const orderText = computed(() => joinSteps(props.plan?.order));

const currentStepText = computed(() =>
  props.currentStep ? stepLabel(props.currentStep) : "",
);

function fieldLabel(field: string | undefined): string {
  const key = field || "";
  return FIELD_LABELS[key] || humanizeStepText(key);
}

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
        自动决策 {{ plan.calls }} 次<template v-if="plan.failures"> · 异常 {{ plan.failures }} 次</template>
      </span>
    </summary>

    <div class="wz-plan-body">
      <p v-if="!plan.enabled" class="faint">
        自动编排没开启，当前按固定顺序提问。
      </p>

      <template v-else>
        <div class="wz-plan-row">
          <span class="wz-plan-key">上一次决定</span>
          <span>{{ opLabel }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">原因</span>
          <span>{{ reasonText }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">问题顺序</span>
          <span>{{ routeText }}</span>
        </div>
        <div class="wz-plan-row">
          <span class="wz-plan-key">不问的项</span>
          <span>{{ skipText }}</span>
        </div>
        <div v-if="plan.order.length" class="wz-plan-row">
          <span class="wz-plan-key">当前顺序</span>
          <span>{{ orderText }}</span>
        </div>
        <div v-if="currentStepText" class="wz-plan-row">
          <span class="wz-plan-key">正在问</span>
          <span>{{ currentStepText }}</span>
        </div>
        <div v-if="plan.custom.length" class="wz-plan-row">
          <span class="wz-plan-key">额外问题</span>
          <span>
            <span v-for="c in plan.custom" :key="c.key" class="wz-plan-custom">
              「{{ c.question }}」→ {{ fieldLabel(c.field) }}
            </span>
          </span>
        </div>
        <details v-if="traceText" class="wz-plan-trace">
          <summary class="faint">技术记录（排查用，普通写作不用看）</summary>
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
