<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { api } from "@/api/client";
import type { EditReviewResult, EditReviewTarget, GenerationOut } from "@/api/types";
import { errorText } from "@/utils/errors";
import { compareManuscripts } from "@/utils/revisionDiff";

const props = defineProps<{ projectId: number; sourceId: number; version: string;
  targets: EditReviewTarget[]; segments: GenerationOut[] }>();
const emit = defineEmits<{ applied: [errors: string[]] }>();
const results = ref<Record<number, EditReviewResult>>({});
const errors = ref<Record<number, string>>({});
const busy = ref<number>();
const stopped = ref(false);
const labels = { pending: "待决定", applied: "已采纳", discarded: "已放弃", disputed: "判断有分歧",
  clear: "未发现直接矛盾", unresolved: "仍有矛盾，未通过验收", generating: "复核中", failed: "复核失败" };
const original = (target: EditReviewTarget) => props.segments.find(
  s => s.id === target.id && s.text_version === target.version)?.text;
let disposed = false;
onBeforeUnmount(() => { disposed = true; });

async function review(targets: EditReviewTarget[]) {
  if (busy.value) return;
  stopped.value = false;
  for (const target of targets) {
    if (disposed || stopped.value) break;
    if (!original(target) || ["pending", "discarded", "clear", "applied"].includes(results.value[target.id]?.status)) continue;
    busy.value = target.id;
    errors.value[target.id] = "";
    try {
      const response = await api.reviewEdit(props.projectId, props.sourceId, props.version, target.id);
      results.value[target.id] = response.item;
    } catch (e) {
      errors.value[target.id] = errorText(e);
    } finally { busy.value = undefined; }
  }
}

async function decide(target: EditReviewTarget, decision: "discard" | "apply") {
  if (busy.value || !original(target)) return;
  busy.value = target.id;
  errors.value[target.id] = "";
  try {
    const result = await api.decideRevision(props.projectId, target.id, results.value[target.id].id, decision);
    results.value[target.id] = result.item;
    if (decision === "apply") emit("applied", result.cascade?.errors ?? []);
  } catch (e) { errors.value[target.id] = errorText(e); }
  finally { busy.value = undefined; }
}
</script>

<template>
  <section class="linked" aria-label="关联复审">
    <header>
      <strong>关联复审 · {{ targets.length }} 段</strong>
      <button v-if="busy" class="btn sm" type="button" :disabled="stopped" @click="stopped = true">
        {{ stopped ? "完成当前段后停止" : "停止后续复审" }}
      </button>
      <button v-else type="button" class="btn sm" @click="review(targets)">逐段复审</button>
    </header>
    <p>使用写作模型核对前后章。发现矛盾时生成候选稿，采纳后才替换后文。</p>
    <article v-for="t in targets" :key="t.id">
      <header>
        <b>第{{ t.chapter }}章 · {{ t.topics.join("、") }}</b>
        <span v-if="busy === t.id">处理中…</span>
        <span v-else-if="results[t.id]?.status === 'applied'">已采纳</span>
        <span v-else-if="!original(t)">后文已变化，需重新核对</span>
        <button v-else-if="!results[t.id] || ['disputed', 'unresolved', 'failed'].includes(results[t.id].status)"
          type="button" class="btn sm" :disabled="!!busy" @click="review([t])">{{ results[t.id] || errors[t.id] ? "重试" : "单独复审" }}</button>
        <span v-else>{{ labels[results[t.id].status] }}</span>
      </header>
      <p v-if="errors[t.id]" role="alert">{{ errors[t.id] }}</p>
      <template v-if="results[t.id] && original(t)">
        <p v-if="['disputed', 'unresolved'].includes(results[t.id].status)">{{ labels[results[t.id].status] }}</p>
        <p v-if="results[t.id].conflict">{{ results[t.id].conflict?.basis }}</p>
        <details v-if="results[t.id].status === 'pending'">
          <summary>对照原稿与候选稿</summary>
          <div class="diff"><span v-for="(part, i) in compareManuscripts(original(t) ?? '', results[t.id].text)" :key="i"
            :class="{ removed: part.removed, added: part.added }">{{ part.value }}</span></div>
          <header>
            <button type="button" class="btn sm" :disabled="!!busy" @click="decide(t, 'discard')">放弃候选</button>
            <button type="button" class="btn primary sm" :disabled="!!busy" @click="decide(t, 'apply')">采纳并替换第{{ t.chapter }}章</button>
          </header>
        </details>
      </template>
    </article>
  </section>
</template>

<style scoped>
.linked { max-height: 42vh; overflow: auto; flex: none; padding: 12px; border: 1px solid var(--border); border-radius: 12px; font-size: var(--fs-2xs); }
header { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
article { padding: 8px 0; border-top: 1px solid var(--border); }
p { color: var(--fg-muted); margin: 6px 0; }
summary { color: var(--accent); cursor: pointer; }
.diff { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 15px; line-height: 1.9; margin: 12px 0; }
.removed { text-decoration: line-through; background: var(--warn-soft); }
.added { text-decoration: underline; background: var(--accent-soft); }
</style>
