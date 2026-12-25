<script setup lang="ts">
/**
 * L3 质量报告 · 「文风引擎」折叠节（A8 / A9 / A10 前端）。
 *
 * ## 三条纪律
 *
 * 1. **不常驻**：整块包在 `<details>` 里，默认关闭。正文卡片上的常驻元素仍然
 *    只有「1 行文字 + 1 个开关」（`WritingPanel.vue` 的 `deslop-line` /
 *    `deslop-switch`）。
 * 2. **不显示 rule_id / 阈值 / 正则**：只渲染 `label`（`hint` 作为 `title`）。
 *    豁免按钮把它当闭包变量用，**不写进可见文本**。
 * 3. **diff 复用既有 util**（`compareManuscripts`），不新写算法。
 */
import { computed, ref } from "vue";
import { api } from "@/api/client";
import type { GenerationQuality } from "@/api/types";
import { deslopLine } from "@/utils/manuscriptReview";
import { compareManuscripts } from "@/utils/revisionDiff";
import { errorText as textOf } from "@/utils/errors";

const props = defineProps<{
  projectId: number;
  generationId: number;
  /** 空串 → 两个 CAS 按钮禁用（没有版本就别发 CAS）。 */
  textVersion: string;
  /** 当前正文（diff 的 after 侧）。 */
  text: string;
  deslop?: GenerationQuality["deslop"] | null;
  implicit?: GenerationQuality["implicit_ai_detection"] | null;
}>();

const emit = defineEmits<{ (e: "restored" | "rerun"): void }>();

const busy = ref("");
const note = ref("");

const summaryLine = computed(() =>
  deslopLine({ deslop: props.deslop ?? undefined } as GenerationQuality));

const rules = computed(() => props.deslop?.rules ?? []);
const passes = computed(() => props.deslop?.rounds_detail ?? []);
const rejects = computed(() => passes.value.filter(item => item.applied === false && item.reason));
const restored = computed(() => props.deslop?.restored === true);
const original = computed(() => props.deslop?.original_text || "");
const diff = computed(() =>
  original.value ? compareManuscripts(original.value, props.text || "") : []);
const canAct = computed(() => !!props.textVersion && !busy.value);

const implicit = computed(() => props.implicit ?? null);
const implicitText = computed(() => {
  const data = implicit.value;
  if (!data) return "";
  const level = data.risk_level === "high" ? "偏高"
    : data.risk_level === "review" ? "需留意" : "正常";
  const score = typeof data.overall_score === "number"
    ? Math.round(data.overall_score * 100) : 0;
  return `隐性文风偏离 ${score}%（${level}）· 仅作参考，不参与重写触发`;
});

async function restore(): Promise<void> {
  if (!canAct.value) return;
  busy.value = "restore";
  note.value = "";
  try {
    await api.restoreDeslop(props.projectId, props.generationId, props.textVersion);
    note.value = "已还原为原稿。";
    emit("restored");
  } catch (err) {
    note.value = `还原失败：${textOf(err)}`;
  } finally {
    busy.value = "";
  }
}

async function rerun(): Promise<void> {
  if (!canAct.value) return;
  busy.value = "rerun";
  note.value = "";
  try {
    const result = await api.deslopRerun(props.projectId, props.generationId, props.textVersion);
    note.value = result.applied
      ? (result.summary_stale ? "已再跑一次。摘要未同步，可重生成本段摘要。" : "已再跑一次。")
      : "这一段的 AI 味已经在阈值内，没有再做改动。";
    emit("rerun");
  } catch (err) {
    note.value = `再跑一次失败：${textOf(err)}`;
  } finally {
    busy.value = "";
  }
}

async function exempt(ruleId: string): Promise<void> {
  if (busy.value) return;
  busy.value = `exempt:${ruleId}`;
  note.value = "";
  try {
    const current = await api.deslopExemptions(props.projectId);
    if (current.exemptions.includes(ruleId)) {
      note.value = "这条规则已经豁免过了。";
      return;
    }
    await api.setDeslopExemptions(props.projectId, [...current.exemptions, ruleId]);
    note.value = "已豁免这条规则；豁免后建议再跑一次（不会自动跑）。";
    emit("rerun");
  } catch (err) {
    note.value = `豁免失败：${textOf(err)}`;
  } finally {
    busy.value = "";
  }
}
</script>

<template>
  <details class="deslop-report" data-testid="deslop-report">
    <summary>文风引擎 · {{ summaryLine.replace("文风引擎：", "") }}</summary>

    <p v-if="note" class="deslop-note" data-testid="deslop-note">{{ note }}</p>
    <p v-if="deslop?.summary_stale" class="deslop-stale" data-testid="deslop-summary-stale">
      摘要未同步，可在写作面板重生成本段摘要。
    </p>

    <div v-if="rules.length" class="deslop-rules" data-testid="deslop-rules">
      <small>触发规则</small>
      <span v-for="rule in rules" :key="rule.label" class="deslop-chip" :title="rule.hint">
        {{ rule.label }}（{{ rule.count }} 处）
        <button type="button" class="link-btn" :disabled="!!busy"
                data-testid="deslop-exempt" @click="exempt(rule.id)">豁免</button>
      </span>
    </div>

    <table v-if="passes.length" class="deslop-rounds" data-testid="deslop-rounds">
      <thead><tr><th>轮次</th><th>改写前</th><th>改写后</th><th>采纳</th><th>原因</th></tr></thead>
      <tbody>
        <tr v-for="pass in passes" :key="pass.round">
          <td>第 {{ pass.round }} 轮</td>
          <td>{{ pass.before_score }}</td>
          <td>{{ pass.after_score }}</td>
          <td>{{ pass.applied ? "已采纳" : "未采纳" }}</td>
          <td>{{ pass.reason || "—" }}</td>
        </tr>
      </tbody>
    </table>

    <div v-if="rejects.length" class="deslop-rejects" data-testid="deslop-rejects">
      <small>护栏拒绝</small>
      <ul><li v-for="item in rejects" :key="item.round">第 {{ item.round }} 轮：{{ item.reason }}</li></ul>
    </div>

    <div v-if="diff.length" class="deslop-diff" data-testid="deslop-diff">
      <small>原文 / 改写对照</small>
      <p v-for="(part, index) in diff" :key="index"
         :class="{ removed: part.removed, added: part.added }">{{ part.value }}</p>
    </div>

    <p v-if="implicitText" class="deslop-implicit" data-testid="deslop-implicit">{{ implicitText }}</p>

    <div class="deslop-actions">
      <button type="button" class="btn ghost" data-testid="deslop-restore"
              :disabled="!canAct || restored" @click="restore">
        {{ restored ? "已还原为原稿" : "还原这一段" }}
      </button>
      <button type="button" class="btn ghost" data-testid="deslop-rerun"
              :disabled="!canAct" @click="rerun">再跑一次</button>
    </div>
  </details>
</template>

<style scoped>
.deslop-report { border: 1px solid var(--line, #dde); border-radius: 10px; padding: 8px 12px; margin: 8px 0; }
.deslop-report summary { cursor: pointer; font-weight: 600; }
.deslop-rules { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 8px 0; }
.deslop-chip { display: inline-flex; gap: 4px; align-items: center; padding: 2px 8px;
  border-radius: 12px; background: var(--bg-sunken, #f3f4f6); font-size: 12px; }
.deslop-rounds { width: 100%; border-collapse: collapse; font-size: 12px; margin: 6px 0; }
.deslop-rounds th, .deslop-rounds td { border: 1px solid var(--line, #dde); padding: 3px 6px; text-align: left; }
.deslop-diff p { margin: 2px 0; white-space: pre-wrap; font-size: 12px; }
.deslop-diff .removed { background: #fde8e8; text-decoration: line-through; }
.deslop-diff .added { background: #e6f6e6; }
.deslop-stale { color: #a15c00; font-size: 12px; }
.deslop-implicit { color: var(--fg-muted, #667); font-size: 12px; }
.deslop-actions { display: flex; gap: 8px; margin-top: 8px; }
</style>
