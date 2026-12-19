<script setup lang="ts">
import type { WorldConflict, WorldReport } from "@/api/types";
defineProps<{ report: WorldReport }>();
defineEmits<{ revise: [issue: WorldConflict] }>();
const labels: Record<string, string> = {
  spec: "规格", quantity: "数量", location: "位置", time: "时间", knowledge: "知情范围", consequence: "行为后果",
};
const turns = { relationship: "关系与承诺", custody: "物件去向", cause: "行动后果", time: "时序与期限" };
const effects = { delegated: "独立托付", revoked: "收回授权" };
</script>

<template>
  <section class="world-evidence" aria-label="场记原文">
    <article v-if="report.status === 'reviewed' && report.rehearsal?.check === 'issue' && report.rehearsal.source">
      <header>动作前提待核实</header>
      <blockquote>
        <small>第{{ report.rehearsal.source.chapter }}章</small>{{ report.rehearsal.source.quote }}
      </blockquote>
      <p>核对当时的人物位置、物件归属和知情途径。本章场记已暂停供后续写作引用。</p>
    </article>
    <article v-for="(c, i) in report.conflicts" :key="i">
      <header>{{ labels[c.kind] }} · {{ c.subject }}</header>
      <blockquote v-for="side in [c.before, c.after]" :key="side.chapter + '-' + side.start">
        <small>第{{ side.chapter }}章</small>{{ side.quote }}
      </blockquote>
      <p>{{ c.reason }}</p>
      <button class="link-btn" type="button" @click="$emit('revise', c)">试改本章</button>
    </article>
    <details v-if="report.status === 'reviewed' && report.links?.length">
      <summary>追溯剧情转折 · {{ report.links.length }}</summary>
      <article v-for="(link, i) in report.links" :key="i">
        <header>{{ link.effect ? effects[link.effect] : turns[link.kind] }} · {{ link.subjects.join("与") }}</header>
        <blockquote><small>前因 · 第{{ link.before.chapter }}章</small>{{ link.before.quote }}</blockquote>
        <blockquote><small>后果 · 第{{ link.after.chapter }}章</small>{{ link.after.quote }}</blockquote>
      </article>
    </details>
    <details v-if="report.facts?.length">
      <summary>查看场记原文</summary>
      <blockquote v-for="(f, i) in report.facts" :key="i">
        <small>第{{ f.source.chapter }}章 · {{ labels[f.kind] }}</small>{{ f.source.quote }}
      </blockquote>
    </details>
  </section>
</template>

<style scoped>
.world-evidence { font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
article { padding: 12px; margin: 10px 0; border-radius: 8px; background: var(--bg-elev); }
header { color: var(--accent-ink); font-weight: 600; }
blockquote { margin: 10px 0; padding-left: 10px; border-left: 2px solid var(--accent-line); color: var(--fg); font-family: var(--font-serif); }
small { display: block; font: 12px/1.6 system-ui; color: var(--fg-muted); }
p { margin: 6px 0; }
summary { color: var(--accent-ink); cursor: pointer; }
details + details { margin-top: 6px; }
</style>
