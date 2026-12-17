<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "@/api/client";
import type { PlanChoice, PlanProgressItem, PlanProposal, PlanStrategy } from "@/api/types";
import { errorText } from "@/utils/errors";

const props = defineProps<{
  projectId: number; generationId: number; latest?: boolean;
  item: PlanProgressItem; proposal: PlanProposal;
}>();
const emit = defineEmits<{ refresh: []; discuss: [draft: string]; revise: [item: PlanProgressItem] }>();
const titles = { revise: "回修原章", bridge: "调整后续", keep: "保留转折" };
const strategies: PlanStrategy[] = ["revise", "bridge", "keep"];
const selected = computed(() => props.proposal.choice === "auto" || props.proposal.choice === "pause"
  ? props.proposal.recommend : props.proposal.choice);
const preview = ref<PlanStrategy>(selected.value);
const busy = ref(false);
const error = ref("");
watch(() => props.proposal.revision, () => {
  preview.value = selected.value;
  error.value = "";
});

async function choose(choice: PlanChoice) {
  if (busy.value || !props.latest) return;
  busy.value = true;
  error.value = "";
  try {
    await api.choosePlanDirection(props.projectId, props.generationId, props.item.id, props.proposal.revision, choice);
    emit("refresh");
  } catch (err) {
    error.value = errorText(err);
  } finally {
    busy.value = false;
  }
}

function discuss() {
  const { item, proposal } = props;
  const idea = proposal[preview.value];
  emit("discuss", [
    "先讨论这个剧情分歧，不改正文或总纲。请评估人物动机、后续因果和代价，并给一个可替代的场景。",
    `原定第${item.due}章「${item.goal}」。第${item.chapter}章原文「${item.quote}」。`,
    `我正在考虑「${titles[preview.value]}」。${idea.action} 取舍是${idea.cost}`,
  ].join("\n"));
}
</script>

<template>
  <section class="directions" aria-label="剧情方向">
    <header>
      <strong>建议{{ titles[proposal.recommend] }}</strong>
      <span v-if="!latest">历史建议</span>
      <span v-else-if="proposal.choice === 'auto'">自动参考</span>
      <span v-else-if="proposal.choice === 'pause'">已暂停</span>
      <span v-else>已选{{ titles[selected] }}</span>
    </header>
    <p>{{ proposal.why }}</p>
    <div class="options" role="group" aria-label="预览方向">
      <button v-for="key in strategies" :key="key" type="button" :aria-pressed="key === preview"
        @click="preview = key">{{ titles[key] }}</button>
    </div>
    <p class="idea">{{ proposal[preview].action }}</p>
    <small>取舍 · {{ proposal[preview].cost }}</small>
    <div class="actions">
      <button v-if="latest && preview !== proposal.choice" type="button" class="apply" :disabled="busy"
        @click="choose(preview)">{{ preview === "revise" ? "标为待回修" : "下一章采用" }}</button>
      <button v-if="latest && preview === 'revise' && item.source_id" type="button" :disabled="busy"
        @click="emit('revise', item)">打开原章试改</button>
      <button type="button" @click="discuss">讨论这版</button>
      <button v-if="latest && proposal.choice !== 'pause'" type="button" :disabled="busy" @click="choose('pause')">暂停提醒</button>
      <button v-if="latest && proposal.choice !== 'auto'" type="button" :disabled="busy" @click="choose('auto')">恢复自动</button>
    </div>
    <small v-if="latest">仅影响下一章提示，原稿和总纲保持不变。</small>
    <div v-if="error" role="alert">{{ error }} <button type="button" @click="emit('refresh')">刷新</button></div>
  </section>
</template>

<style scoped>
.directions { padding: 12px; margin-top: 12px; border-radius: 9px; background: var(--bg-elev); border: 1px solid var(--border); }
header, .actions, .options { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
header { justify-content: space-between; color: var(--accent-ink); }
small, header span { color: var(--fg-muted); font-size: 12px; }
p { margin: 6px 0; color: var(--fg); }
.idea { font-family: var(--font-serif); font-size: 14px; line-height: 1.8; }
.options { background: var(--bg-sunken); border-radius: 6px; padding: 3px; gap: 2px; margin: 12px 0 8px; }
button { border: 0; background: transparent; border-radius: 5px; font-size: 12px; cursor: pointer; color: var(--accent-ink); padding: 5px 4px; }
button:hover { text-decoration: underline; }
button:disabled { cursor: wait; opacity: .6; }
.options button { flex: 1 0 auto; }
.options button[aria-pressed="true"] { background: var(--bg-elev); box-shadow: 0 1px 3px #0002; font-weight: 600; }
.actions { margin: 10px 0 5px; }
.apply { color: var(--accent-fg); background: var(--accent); padding-inline: 9px; }
[role="alert"] { color: var(--danger); }
</style>
