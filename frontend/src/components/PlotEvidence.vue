<script setup lang="ts">
import type { GenerationQuality } from "@/api/types";

defineProps<{ items: NonNullable<NonNullable<GenerationQuality["plot_progress"]>["evidence"]> }>();
</script>

<template>
  <details class="plot-evidence">
    <summary>对照三章原文</summary>
    <ol>
      <li v-for="item in items" :key="item.chapter">
        <strong>第{{ item.chapter }}章</strong>
        <blockquote>{{ item.quote }}</blockquote>
        <span>{{ item.state }}</span>
      </li>
    </ol>
  </details>
</template>

<style scoped>
.plot-evidence { margin-top: 8px; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--accent-ink); }
ol { padding: 0; margin: 12px 0 0 5px; list-style: none; }
li { position: relative; padding: 0 0 14px 14px; border-left: 1px solid var(--border-strong); }
li:last-child { padding-bottom: 0; border-left-color: transparent; }
li::before { content: ""; position: absolute; left: -4px; top: .55em; width: 7px; height: 7px;
  border-radius: 50%; background: var(--accent); }
strong { color: var(--accent-ink); font-size: 12px; }
blockquote { margin: 4px 0; color: var(--fg); font-family: "Songti SC", SimSun, serif; }
span { color: var(--fg-muted); font-size: 12px; }
</style>
