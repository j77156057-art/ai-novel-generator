<script setup lang="ts">
import { BookOpen } from "@lucide/vue";
import type { WorldRecall } from "@/api/types";
defineProps<{ recall: WorldRecall }>();
defineEmits<{ open: [sourceId: number] }>();
</script>

<template>
  <details class="memory">
    <summary>写作时参考的场记<span v-if="recall.items.length">{{ recall.items.length }} 条</span></summary>
    <button v-for="{ source_id, source } in recall.items" :key="source_id + '-' + source.start"
      type="button" @click="$emit('open', source_id)">
      <small><BookOpen :size="13" aria-hidden="true" /> 第{{ source.chapter }}章 · 查看原章</small>
      {{ source.quote }}
    </button>
    <p v-if="recall.expired">{{ recall.expired }} 条来源已失效，旧引文已隐藏。</p>
  </details>
</template>

<style scoped>
.memory { font-size: 13px; line-height: 1.65; color: var(--fg-muted); }
summary { cursor: pointer; }
span { margin-left: .6em; font-size: 12px; }
button { display: block; margin: 10px 0; width: 100%; padding: 4px 10px; text-align: left;
  cursor: pointer; background: transparent; border: none; border-left: 2px solid var(--accent-line);
  color: var(--fg); font: 14px/1.7 var(--font-serif); overflow-wrap: anywhere; }
button:hover, button:focus-visible { background: var(--bg-elev); border-color: var(--accent-ink); }
small { display: flex; align-items: center; gap: 5px; font: 12px/1.8 system-ui; color: var(--accent-ink); }
p { margin: 6px 0; }
</style>
