<script setup lang="ts">
/**
 * 数值面板（upgrade2 / U-C / UC1）。
 *
 * 数值**一律来自后端**（`world_state.objects.character[name].after.attributes`
 * / `.skills`），组件只做渲染与条宽映射，不自己算任何数值。
 */
import { computed } from "vue";

const props = withDefaults(
  defineProps<{
    character: string;
    attributes: Record<string, number>;
    skills: Record<string, number>;
    unlocked?: boolean;
    orientation?: "landscape" | "portrait";
  }>(),
  { unlocked: true, orientation: "landscape" },
);

const attrRows = computed(() =>
  Object.entries(props.attributes ?? {}).map(([key, value]) => ({
    key,
    value: Number(value),
  })));
const skillRows = computed(() =>
  Object.entries(props.skills ?? {}).map(([key, value]) => ({
    key,
    value: Number(value),
  })));

const maxValue = computed(() => {
  const values = [...attrRows.value, ...skillRows.value].map((row) => row.value);
  return Math.max(10, ...values);
});

function width(value: number): string {
  const ratio = Math.max(0, Math.min(1, value / maxValue.value));
  return `${(ratio * 100).toFixed(2)}%`;
}
</script>

<template>
  <section
    class="stat-panel"
    :class="[`orient-${orientation}`, { 'is-locked': !unlocked }]"
    :aria-disabled="unlocked ? undefined : 'true'"
    data-testid="stat-panel"
  >
    <header class="stat-head">
      <strong>{{ character }}</strong>
      <span v-if="!unlocked" class="stat-locked-note">未解锁</span>
    </header>
    <ul class="stat-list">
      <li v-for="row in attrRows" :key="`attr-${row.key}`" class="stat-row" data-testid="stat-row">
        <span class="stat-key">{{ row.key }}</span>
        <span class="stat-bar" aria-hidden="true">
          <i :style="{ width: width(row.value) }"></i>
        </span>
        <span class="stat-value" data-testid="stat-value">{{ row.value }}</span>
      </li>
    </ul>
    <ul v-if="skillRows.length" class="stat-list skills">
      <li v-for="row in skillRows" :key="`skill-${row.key}`" class="stat-row">
        <span class="stat-key">{{ row.key }}</span>
        <span class="stat-bar" aria-hidden="true">
          <i :style="{ width: width(row.value) }"></i>
        </span>
        <span class="stat-value">{{ row.value }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.stat-panel {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: var(--gap-sm);
  background: var(--bg-elev);
  transition: opacity var(--dur-3) var(--ease-standard);
}
.stat-panel.orient-portrait {
  max-width: 340px;
}
.stat-panel.is-locked {
  opacity: 0.55;
}
.stat-list {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.stat-row {
  display: grid;
  grid-template-columns: 5.5em 1fr 2.5em;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-sm);
}
.stat-bar {
  display: block;
  height: 6px;
  border-radius: 3px;
  background: var(--border);
  overflow: hidden;
}
.stat-bar i {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--accent);
  transition: width var(--dur-4) var(--ease-out);
}
.stat-value {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.stat-locked-note {
  font-size: var(--fs-sm);
  opacity: 0.7;
}
</style>
