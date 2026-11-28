<script setup lang="ts">
import type { WorkflowStageView } from "@/utils/workflowDisplay";

/**
 * 一张阶段卡：产物摘要 + 查看入口 + 和助理深化。
 *
 * 这里刻意**不算百分比**：阶段之间只有 `requires` 依赖，用户可以就地从
 * 任意已就绪的阶段进入查看或继续讨论，不被一条进度条推着走。
 */
const props = defineProps<{
  view: WorkflowStageView;
  projectId: number;
}>();

const emit = defineEmits<{
  (e: "deepen", hint: string): void;
}>();

function onDeepen(): void {
  if (!props.view.ready) return;
  emit("deepen", props.view.stage.deepen_hint);
}
</script>

<template>
  <article class="stage-card" :class="[view.tone, { 'is-focus': view.stage.focus }]">
    <header class="stage-head">
      <span class="stage-title">{{ view.stage.title }}</span>
      <span class="stage-state">{{ view.label }}</span>
    </header>

    <p class="stage-summary">{{ view.stage.artifact.summary }}</p>
    <p class="stage-reason">{{ view.stage.reason }}</p>

    <p v-if="!view.ready" class="stage-blockers">
      前置未完成：{{ view.blockers.join("、") }}
    </p>

    <div class="stage-actions">
      <router-link
        class="link-btn"
        :to="view.stage.artifact.view.route"
      >{{ view.stage.artifact.view.label || "查看产物" }}</router-link>
      <button
        class="link-btn"
        :disabled="!view.ready"
        :title="view.ready ? view.stage.deepen_hint : '先把前置阶段做完'"
        @click="onDeepen"
      >和助理深化</button>
    </div>
  </article>
</template>

<style scoped>
.stage-card {
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
}
.stage-card + .stage-card { margin-top: 7px; }
.stage-card.is-focus {
  border-color: var(--accent-line);
  box-shadow: inset 2px 0 0 var(--accent);
}
.stage-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.stage-title {
  font-family: var(--font-display);
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--fg);
}
.stage-state {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
}
.stage-card.wf-done .stage-state {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.stage-card.wf-blocked .stage-state {
  border-color: color-mix(in srgb, var(--err) 40%, var(--border));
  color: var(--err);
}
.stage-card.wf-pending .stage-state { color: var(--fg-muted); }
.stage-card.wf-skip .stage-state { color: var(--fg-faint); }
.stage-summary {
  margin: 5px 0 0;
  color: var(--fg);
  font-size: var(--fs-2xs);
}
.stage-reason {
  margin: 3px 0 0;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  line-height: 1.55;
}
.stage-blockers {
  margin: 4px 0 0;
  color: var(--warn, var(--fg-faint));
  font-size: var(--fs-3xs);
}
.stage-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 7px;
}
.stage-actions .link-btn { font-size: var(--fs-3xs); }
.stage-actions .link-btn:disabled {
  color: var(--fg-faint);
  cursor: not-allowed;
  text-decoration: none;
}
</style>
