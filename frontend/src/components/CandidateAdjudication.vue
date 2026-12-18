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
    disabled: "文学仲裁未启用",
    unsupported: "当前模型不支持文学仲裁",
    too_long: "候选稿过长，未完成文学仲裁",
    invalid_evidence: "引文证据未通过核验",
    unavailable: "文学仲裁暂不可用",
  }[status ?? ""] ?? "文学仲裁未完成";
});
const isChecked = computed(() => adjudication.value?.status === "checked");
const axes = ["潜台词", "视角", "信息", "情绪", "留白", "细节"];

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
    <p class="summary">
      <template v-if="isChecked">
        {{ adjudication.changed ? "独立文学编辑根据六项表达维度改选了候选稿。" : "独立文学编辑核对了候选稿，沿用原排序。" }}
      </template>
      <template v-else>{{ statusText }}，本轮保留结构筛选的结果。</template>
    </p>
    <p v-if="adjudication.preference_axes?.length" class="preference">
      本次参考作者倾向：{{ adjudication.preference_axes.join("、") }}
    </p>
    <div v-if="scores.length" class="score-table" role="table" aria-label="候选稿文学评分">
      <div class="score-row score-head" role="row">
        <span>候选</span><span v-for="axis in axes" :key="axis">{{ axis }}</span><span>总分</span>
      </div>
      <details v-for="item in scores" :key="item.source_index" class="score-item">
        <summary class="score-row" role="row">
          <strong>第 {{ item.source_index }} 稿</strong>
          <span v-for="axis in axes" :key="axis">{{ scoreFor(item, axis) }}</span>
          <b>{{ item.score?.toFixed(2) ?? "—" }}</b>
        </summary>
        <div class="evidence">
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
.score-table { margin-top: 10px; border: 1px solid var(--accent-line); border-radius: 7px; overflow: hidden; }
.score-row { display: grid; grid-template-columns: 52px repeat(6, minmax(25px, 1fr)) 48px; gap: 4px; align-items: center; padding: 7px 8px; }
.score-head { background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; }
.score-item { border-top: 1px solid var(--accent-line); }
.score-item summary { padding: 0; font-size: 12px; font-weight: 400; }
.score-item summary strong { font-weight: 600; }
.score-item summary b { color: var(--accent-ink); }
.evidence { padding: 4px 10px 10px 60px; color: var(--fg-muted); }
.evidence p { margin: 4px 0 7px; }
blockquote { border-left: 2px solid var(--accent-line); margin: 5px 0; padding-left: 8px; font: 13px/1.7 var(--font-serif); color: var(--fg); }
@media (max-width: 760px) {
  .score-row { grid-template-columns: 48px repeat(6, minmax(20px, 1fr)) 42px; gap: 2px; padding: 6px 4px; font-size: 11px; }
  .evidence { padding-left: 10px; }
}
</style>
