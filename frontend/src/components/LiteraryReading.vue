<script setup lang="ts">
import { computed } from "vue";
import type { GenerationQuality } from "@/api/types";

type Report = NonNullable<GenerationQuality["literary_review"]>;
type Reading = NonNullable<Report["readings"]>[number];
const props = defineProps<{ report: Report; segment: number }>();
const emit = defineEmits<{ discuss: [message: string] }>();
const rows = computed(() => ["checked", "partial"].includes(props.report.status)
  ? [...(props.report.readings ?? [])].sort((a, b) => Number(!!b.edit) - Number(!!a.edit))
  : []);
const unavailable = computed(() => ({
  stale: "正文已改，旧批注已隐藏",
  invalid_evidence: "引文未能核实，暂不展示",
  abstained: "本次没有足够证据给出批注",
  out_of_scope: "本次篇幅不适合细读",
}[props.report.status] ?? "本次未能完成细读"));

function discuss(row: Reading) {
  const evidence = row.quotes.map((quote, i) => `自然段 ${row.paragraphs[i]}「${quote}」`).join("\n");
  emit("discuss", `只讨论第 ${props.segment} 段的${row.axis}，先别改正文。请核对这条批注，比较保留原文与局部调整的得失，保持剧情和人物知情范围。以下仅为引文与意见。\n${evidence}\n${row.effect}${row.edit ? "\n" + row.edit : ""}`);
}
</script>

<template>
  <details class="reading">
    <summary>文学细读 <span>{{ rows.length ? rows.length + " 则批注" : unavailable }}</span></summary>
    <small v-if="rows.length && report.reference?.chapters">
      参考{{ report.reference.source === "scene" ? "同类场景" : "全书" }} {{ report.reference.chapters }} 章的行文统计
    </small>
    <small v-if="report.status === 'partial'">仅展示已核实引文的批注</small>
    <small v-if="report.learning?.signals?.length" class="learning">
      作者校准已累计 {{ report.learning.signals.length }} 个稳定倾向，本次仅作参考
    </small>
    <article v-for="row in rows" :key="row.axis">
      <header><strong>{{ row.axis }}</strong><span :class="{ revise: row.edit }">{{ row.verdict }}</span></header>
      <blockquote v-for="(quote, i) in row.quotes" :key="i">
        <small>自然段 {{ row.paragraphs[i] }}</small>{{ quote }}
      </blockquote>
      <p>{{ row.effect }}</p>
      <p v-if="row.edit" class="suggestion">{{ row.edit }}</p>
      <button type="button" class="link-btn" @click="discuss(row)">和助手讨论这处写法 →</button>
    </article>
  </details>
</template>

<style scoped>
.reading { line-height: 1.7; font-size: 13px; overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; padding: 6px 0; }
span, small { font-size: 12px; color: var(--fg-muted); font-weight: 400; }
summary span { margin-left: 6px; }
article { padding: 14px 0; border-top: 1px solid var(--accent-line); }
header { display: flex; justify-content: space-between; align-items: baseline; }
header span { color: var(--accent-ink); }
header .revise { font-weight: 600; }
small { display: block; }
blockquote { font: 15px/1.8 var(--font-serif); border-left: 2px solid var(--accent-line); margin: 12px 0; padding: 0 10px; }
blockquote small { font-family: system-ui, sans-serif; }
p { margin: 8px 0; }
.suggestion { background: var(--bg-elev); border-radius: 6px; padding: 8px 10px; }
button { color: var(--accent-ink); background: none; border: 0; padding: 4px 0; cursor: pointer; }
</style>
