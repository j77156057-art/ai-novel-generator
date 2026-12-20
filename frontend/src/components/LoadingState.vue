<script setup lang="ts">
withDefaults(defineProps<{
  label?: string;
  detail?: string;
  variant?: "inline" | "panel" | "page";
  rows?: number;
}>(), {
  label: "正在加载",
  detail: "请稍候，正在同步真实状态",
  variant: "panel",
  rows: 3,
});
</script>

<template>
  <div class="loading-state" :class="`loading-${variant}`" role="status" aria-live="polite" aria-busy="true">
    <div class="loading-mark" aria-hidden="true"><span></span><span></span><span></span></div>
    <div class="loading-copy"><strong>{{ label }}</strong><span>{{ detail }}</span></div>
    <div v-if="variant !== 'inline'" class="loading-skeleton" aria-hidden="true">
      <i v-for="row in rows" :key="row" :class="{ short: row === rows }"></i>
    </div>
  </div>
</template>

<style scoped>
.loading-state { display: grid; gap: 12px; color: var(--fg-muted); }
.loading-panel { padding: 34px 24px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.loading-page { min-height: 280px; place-content: center; justify-items: center; text-align: center; }
.loading-inline { display: inline-flex; grid-template-columns: auto auto; align-items: center; gap: 8px; }
.loading-copy { display: grid; gap: 2px; }
.loading-copy strong { color: var(--fg); font-size: 14px; font-weight: 650; }
.loading-copy span { font-size: 12px; color: var(--fg-faint); }
.loading-page .loading-copy { justify-items: center; }
.loading-mark { display: flex; align-items: center; gap: 4px; height: 18px; }
.loading-mark span { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); animation: loading-bounce 1.1s ease-in-out infinite; }
.loading-mark span:nth-child(2) { animation-delay: .14s; }
.loading-mark span:nth-child(3) { animation-delay: .28s; }
.loading-skeleton { display: grid; gap: 9px; width: min(100%, 420px); margin-top: 4px; }
.loading-skeleton i { display: block; height: 10px; border-radius: 99px; background: linear-gradient(100deg, var(--bg-sunken) 20%, color-mix(in srgb, var(--bg-sunken) 45%, var(--bg-elev)) 40%, var(--bg-sunken) 60%); background-size: 220% 100%; animation: loading-shimmer 1.5s linear infinite; }
.loading-skeleton i.short { width: 62%; }
@keyframes loading-bounce { 0%, 60%, 100% { opacity: .35; transform: translateY(0); } 30% { opacity: 1; transform: translateY(-5px); } }
@keyframes loading-shimmer { to { background-position: -220% 0; } }
@media (prefers-reduced-motion: reduce) { .loading-mark span, .loading-skeleton i { animation: none; } }
</style>
