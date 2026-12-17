<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { DecisionChain } from "../api/types";

const props = defineProps<{ chains: DecisionChain[]; locked: boolean }>();
defineEmits<{ open: [segment: number] }>();
const owner = ref("");
const selection = ref("");
const index = ref(0);
const states: Record<string, string> = {
  pending: "待履行", fulfilled: "已履约", broken: "已失约", suspected: "存疑",
  confirmed: "已证实", cleared: "已澄清", closer: "靠近", distant: "疏远",
};
const kinds = { promise: "承诺", belief: "判断", relationship: "关系" };
const owners = computed(() => [...new Set(props.chains.map(c => c.owner))]);
const choices = computed(() => props.chains.filter(c => c.steps.length && (!owner.value || owner.value === c.owner))
  .sort((a, b) => Number(b.steps.length > 1) - Number(a.steps.length > 1)));
const active = computed(() => choices.value.find(c => c.steps[0].ref === selection.value) ?? choices.value[0]);
const affected = computed(() => active.value?.steps.slice(index.value + 1).map(s => "第" + s.chapter + "章").join("、"));
watch(active, () => { index.value = 0; });
watch(owner, () => { selection.value = ""; });
watch(owners, names => { if (!names.includes(owner.value)) owner.value = ""; });
</script>

<template>
  <section v-if="chains.length" class="trace" aria-label="人物选择与后果">
    <header>
      <strong>人物选择与后果</strong>
      <select v-model="owner" aria-label="筛选人物">
        <option value="">全部人物</option>
        <option v-for="name in owners" :key="name">{{ name }}</option>
      </select>
    </header>
    <template v-if="active">
      <select :value="active.steps[0].ref" aria-label="选择事件" @change="selection = ($event.target as HTMLSelectElement).value">
        <option v-for="c in choices" :key="c.steps[0].ref" :value="c.steps[0].ref">
          {{ c.owner }} · {{ kinds[c.kind] }} · 第{{ c.steps[0].chapter }}章 · {{ c.steps[0].quote.slice(0, 28) }}
        </option>
      </select>
      <ol>
        <li v-for="(step, i) in active.steps" :key="step.ref" :class="{ chosen: i === index }">
          <button type="button" class="quote" :aria-pressed="index === i" @click="index = i">
            <b>第{{ step.chapter }}章　{{ states[step.state] }}</b>
            <span>{{ step.quote }}</span>
          </button>
          <button class="btn sm" type="button" :disabled="locked" @click="$emit('open', step.segment)">看正文</button>
        </li>
      </ol>
      <p aria-live="polite">{{ affected ? "改动所选原句后，需复核" + affected + "的关联记录。" : "当前范围内没有更晚的关联记录。" }}</p>
    </template>
  </section>
</template>

<style scoped>
.trace { padding: 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-elev); min-width: 0; }
header, li { display: flex; align-items: center; gap: 8px; justify-content: space-between; }
header { margin-bottom: 10px; flex-wrap: wrap; }
select { max-width: 100%; border-radius: 6px; padding: 6px; background: var(--bg-sunken); color: var(--fg); border: 1px solid var(--border); }
.trace > select { width: 100%; }
ol { padding: 0 0 0 12px; margin: 12px 0; list-style: none; max-height: 320px; overflow: auto; }
li { position: relative; padding: 6px 8px 6px 14px; border-left: 1px solid var(--accent-line); }
li::before { content: ""; position: absolute; left: -4px; top: 18px; width: 7px; height: 7px; border-radius: 50%; background: var(--accent-line); }
li.chosen { background: var(--accent-soft); border-radius: 0 8px 8px 0; }
li.chosen::before { background: var(--accent); }
.quote { flex: 1; min-width: 0; text-align: left; padding: 3px; border: 0; color: var(--fg); background: transparent; cursor: pointer; overflow-wrap: anywhere; }
b { color: var(--accent); display: block; font-size: var(--fs-2xs); }
span { line-height: 1.8; font-family: var(--font-display); }
p { margin: 0; font-size: var(--fs-2xs); color: var(--fg-muted); }
</style>
