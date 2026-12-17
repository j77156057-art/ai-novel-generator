<script setup lang="ts">
import { ref, watch } from "vue";
import { api } from "@/api/client";
import type { GenerationImpactPreview } from "@/api/types";
import { errorText } from "@/utils/errors";

const props = defineProps<{ projectId: number; generationId: number; version?: string; text: string }>();
const preview = ref<GenerationImpactPreview>();
const error = ref("");
const retry = ref(0);
const states: Record<string, string> = {
  pending: "待履行", fulfilled: "已履约", broken: "已失约", suspected: "存疑",
  confirmed: "已证实", cleared: "已澄清", closer: "亲近", distant: "疏远",
};
const matches = { changed: "原句已改或删除", retained: "原句仍在", ambiguous: "原句重复" };
const kinds = { promise: "承诺", belief: "判断", relationship: "关系" };

watch(() => [props.text, props.generationId, props.projectId, props.version, retry.value], (_, __, cleanup) => {
  preview.value = undefined;
  error.value = "";
  if (!props.text.trim()) return;
  const controller = new AbortController();
  const timer = window.setTimeout(async () => {
    try {
      const result = await api.previewGenerationImpact(
        props.projectId, props.generationId, props.text, props.version, controller.signal,
      );
      if (!controller.signal.aborted) preview.value = result;
    } catch (e) {
      if (!controller.signal.aborted) error.value = errorText(e);
    }
  }, 650);
  cleanup(() => { window.clearTimeout(timer); controller.abort(); });
}, { immediate: true });
</script>

<template>
  <aside v-if="text.trim()" class="impact" aria-label="改稿影响" aria-live="polite">
    <div v-if="error">影响预览不可用 · {{ error }} <button type="button" class="btn sm" @click="retry++">重试</button></div>
    <span v-else-if="!preview">正在核对人物选择与伏笔…</span>
    <span v-else-if="!preview.changed">整理换行和首尾空白后，正文没有变化。</span>
    <span v-else-if="preview.coverage === 'ambiguous'">无法唯一定位本章，暂不能判断后文影响。</span>
    <template v-else>
      <details v-if="preview.chains.length || preview.foreshadows.length">
        <summary>
          <strong>改稿影响</strong>
          {{ preview.affected_count ? preview.affected_count + " 个后续段落需复核" : "未定位到后续正文" }}
          <span>人物记录 {{ preview.chains.length }} · 伏笔 {{ preview.foreshadows.length }}</span>
        </summary>
        <p>保存会清除本段旧索引，即使原句仍在，关联记录也需重新核对。后文不会被改写。</p>
        <section v-for="chain in preview.chains" :key="chain.source.ref">
          <b>{{ chain.owner }} · {{ kinds[chain.kind] }}</b>　{{ matches[chain.match] }}
          <blockquote>{{ chain.source.quote }}</blockquote>
          <div v-for="step in chain.affected" :key="step.ref" class="step">
            <b>第{{ step.chapter }}章 · {{ states[step.state] }}</b>　{{ step.quote }}
          </div>
        </section>
        <section v-for="hook in preview.foreshadows" :key="hook.id">
          <b>伏笔 · {{ hook.title }}</b>　{{ hook.status === "resolved" ? "已在" : "计划在" }}第{{ hook.chapter }}章回收
          <span v-if="!hook.segment">（未定位到唯一后文）</span>
        </section>
      </details>
      <span v-else>本章没有可追溯的人物选择或后续回收点，无法据此排除其他影响。</span>
    </template>
  </aside>
</template>

<style scoped>
.impact { flex: none; max-height: 30vh; overflow: auto; padding: 8px 12px; border: 1px solid var(--border);
  background: var(--bg-elev); border-radius: 10px; color: var(--fg-muted); font-size: var(--fs-2xs); overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--fg); }
strong { margin-right: 8px; color: var(--accent); }
summary span { display: inline-block; margin-left: 8px; color: var(--fg-faint); }
section { padding: 8px 0; border-top: 1px solid var(--border); line-height: 1.7; }
b { color: var(--fg); }
blockquote { margin: 6px 0; background: var(--accent-soft); padding: 6px 10px; border-radius: 6px; }
.step { padding-left: 10px; margin: 4px; border-left: 2px solid var(--accent-line); }
</style>
