<script setup lang="ts">
import { computed } from "vue";
import type { GenerationQuality } from "@/api/types";

type Selection = NonNullable<GenerationQuality["candidate_selection"]>;
type Report = NonNullable<Selection["literary_adjudication"]>;
type Score = NonNullable<Report["scores"]>[number];

const props = defineProps<{ selection: Selection }>();
const adjudication = computed<Report | null>(() => props.selection.literary_adjudication ?? null);
const scores = computed<Score[]>(() => [...(adjudication.value?.scores ?? [])].sort(
  (a, b) => Number(a.source_index ?? 0) - Number(b.source_index ?? 0),
));
const statusText = computed(() => {
  const status = adjudication.value?.status;
  return {
    checked: adjudication.value?.changed ? "文学编辑已改选" : "文学编辑已核对",
    no_contest: "可比较的合格稿不足两份",
    disabled: "文学仲裁未启用",
    unsupported: "当前模型不支持文学仲裁",
    too_long: "候选稿过长，未完成文学仲裁",
    invalid_evidence: "引文证据未通过核验",
    unavailable: "文学仲裁暂不可用",
  }[status ?? ""] ?? "文学仲裁未完成";
});
const isChecked = computed(() => adjudication.value?.status === "checked");
const tie = computed(() => props.selection.first_pass_tie);
const tieText = computed(() => ({
  complete: "优先保留未被截断的稿件",
  continuity: "优先保留结构与连续性疑点较少的稿件",
  identical: "初稿内容相同",
  stable: "现有证据难分高下，按正文指纹固定选择",
})[tie.value?.basis ?? "stable"]);
const axes = computed(() => ["人物声音", "人物互动", "潜台词", "视角", "信息", "情绪", "留白", "细节"]
  .filter(axis => scores.value.some(item => typeof item.axes?.[axis] === "number")));

function scoreFor(item: Score, axis: string) {
  const value = item.axes?.[axis];
  return typeof value === "number" ? value : "—";
}
</script>

<template>
  <details v-if="adjudication" class="candidate-adjudication">
    <summary>
      <span>文学仲裁</span>
      <span class="status" :class="{ checked: isChecked, changed: adjudication.changed }">{{ statusText }}</span>
    </summary>
    <p v-if="tie" class="summary">
      第 {{ tie.sources.join("、") }} 稿初筛同分。{{ tieText }}，暂选第 {{ tie.picked }} 稿。
    </p>
    <p class="summary">
      <template v-if="isChecked">
        <template v-if="adjudication.blind">评审时已隐藏初稿来源。</template>
        {{ adjudication.changed ? "文学编辑改选了候选稿。" : "文学编辑核对后保留了原选稿。" }}
        <template v-if="adjudication.confirmation === 'causal_risk'">改选稿的行动因果存疑。</template>
        <template v-else-if="adjudication.confirmation && adjudication.confirmation !== 'confirmed'">改选稿未通过因果复核。</template>
        <template v-if="scores.length">以下引文来自初稿。</template>
      </template>
      <template v-else>{{ statusText }}，本轮保留结构筛选的结果。</template>
    </p>
    <p v-if="isChecked && adjudication.preference_axes?.length" class="preference">
      本次参考作者倾向：{{ adjudication.preference_axes.join("、") }}
    </p>
    <div v-if="isChecked && scores.length" class="score-list" role="group" aria-label="候选稿文学评分">
      <details v-for="item in scores" :key="item.source_index" class="score-item">
        <summary>
          第 {{ item.source_index }} 稿
          <span v-if="item.source_index === selection.selected_source_index" class="chosen">入选</span>
          <b>{{ item.score?.toFixed(2) ?? "—" }} / 3</b>
        </summary>
        <dl>
          <div v-for="axis in axes" :key="axis">
            <dt>{{ axis }}</dt><dd>{{ scoreFor(item, axis) }}</dd>
          </div>
        </dl>
        <div class="evidence">
          <p v-if="item.dialogue_evidence === 0">缺少可核对的对白，人物声音和互动均取中性分。</p>
          <p v-else-if="item.dialogue_evidence === 1">引文不足以确认两人接话，人物互动取中性分。</p>
          <p v-if="item.reason">{{ item.reason }}</p>
          <blockquote v-for="quote in item.quotes ?? []" :key="quote">{{ quote }}</blockquote>
        </div>
      </details>
    </div>
  </details>
</template>

<style scoped>
.candidate-adjudication { line-height: 1.65; font-size: 13px; overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; padding: 6px 0; }
summary > span:first-child { margin-right: 7px; }
.status { color: var(--fg-muted); font-size: 12px; font-weight: 400; }
.status.checked { color: var(--accent-ink); }
.status.changed { font-weight: 600; }
.summary, .preference { margin: 6px 0; color: var(--fg-muted); }
.preference { color: var(--accent-ink); }
.score-list { margin-top: 10px; border: 1px solid var(--accent-line); border-radius: 7px; }
.score-item + .score-item { border-top: 1px solid var(--accent-line); }
.score-item summary { padding: 8px 10px; font-size: 12px; }
.score-item summary b { float: right; font-variant-numeric: tabular-nums; color: var(--accent-ink); }
.chosen { font-size: 11px; margin-left: 6px; color: var(--accent-ink); }
dl { margin: 0 10px 8px; display: grid; grid-template-columns: repeat(auto-fit, minmax(92px, 1fr)); gap: 4px; }
dl div { display: flex; justify-content: space-between; padding: 4px 7px; background: var(--bg-elev); border-radius: 4px; }
dt { color: var(--fg-muted); font-size: 12px; }
dd { margin: 0; font-weight: 600; }
.evidence { padding: 0 10px 10px; color: var(--fg-muted); }
.evidence p { margin: 4px 0 7px; }
blockquote { border-left: 2px solid var(--accent-line); margin: 5px 0; padding-left: 8px; font: 13px/1.7 var(--font-serif); color: var(--fg); }
</style>
