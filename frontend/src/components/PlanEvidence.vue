<script setup lang="ts">
import type { PlanProgressItem } from "@/api/types";

defineProps<{ items: PlanProgressItem[] }>();

function timing(item: PlanProgressItem): string {
  if (item.status === "uncertain") return "证据不足";
  if (item.status === "blocked") return "仍受阻";
  const delta = (item.chapter ?? item.due) - item.due;
  if (!delta) return "按期兑现";
  return delta > 0 ? `晚 ${delta} 章` : `早 ${-delta} 章`;
}
</script>

<template>
  <details class="plan-evidence">
    <summary>逐项核对计划与原文</summary>
    <ol>
      <li v-for="item in items" :key="item.id">
        <header>
          <span>第{{ item.due }}章 · {{ item.kind }}</span>
          <strong :class="item.status">{{ timing(item) }}</strong>
        </header>
        <p>{{ item.goal }}</p>
        <blockquote v-if="item.quote">第{{ item.chapter }}章「{{ item.quote }}」</blockquote>
        <small>{{ item.reason }}</small>
      </li>
    </ol>
  </details>
</template>

<style scoped>
.plan-evidence { margin-top: 8px; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--accent-ink); }
ol { padding: 0; margin: 0; list-style: none; }
li { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); }
header { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 4px; }
header, small { font-size: 12px; color: var(--fg-muted); }
.met { color: var(--accent-ink); }
.blocked { color: var(--warn); }
p { color: var(--fg); margin: 5px 0; }
blockquote { border-left: 2px solid var(--accent-line); padding-left: 10px; margin: 8px 0;
  font-family: var(--font-serif); color: var(--fg); }
</style>
