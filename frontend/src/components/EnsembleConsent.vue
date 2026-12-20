<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { UsersRound, X } from "@lucide/vue";
import { ensemblePrompt } from "@/utils/ensembleConsent";

const modal = ref<HTMLDialogElement>();
const route = useRoute();
const current = computed(() => ensemblePrompt.value?.offer);
const cancel = () => ensemblePrompt.value?.finish("cancel");
watch(() => route.fullPath, cancel);
onBeforeUnmount(cancel);
watch(current, async offer => {
  if (!offer) {
    modal.value?.close();
    return;
  }
  await nextTick();
  if (current.value !== offer) return;
  if (!modal.value?.showModal) return cancel();
  modal.value.showModal();
});
</script>

<template>
  <dialog ref="modal" aria-labelledby="ensemble-title" aria-describedby="ensemble-why"
    @cancel.prevent="cancel" @keydown.stop @close="cancel">
    <div class="sheet" v-if="current">
      <header>
        <span><UsersRound :size="16" />第 {{ current.chapter }} 章 · 写前建议</span>
        <button type="button" class="close" aria-label="取消本次写作" @click="cancel" autofocus><X :size="18" /></button>
      </header>
      <h2 id="ensemble-title">让人物先演一场？</h2>
      <p id="ensemble-why">{{ current.reason }}</p>
      <div class="cast">
        <span v-for="(name, i) in current.actors" :key="name"><i>{{ String(i + 1).padStart(2, "0") }}</i>{{ name }}</span>
      </div>
      <p>{{ current.budget.actors }} 位角色各有独立演员。角色先按现场需要回应，之后由点名、递物和对话对象触发接话；没有必要时可以保持沉默。写手再结合现场和章节记忆整合成章。</p>
      <section>
        <b>额外消耗</b><strong>最多 {{ current.budget.calls }} 次请求</strong>
        <small>包括每位角色各自判断，以及最多 {{ current.budget.follow_up_calls }} 次由现场回应触发的接话机会。</small>
        <small>{{ current.model }} · 合计输入不超过 {{ current.budget.max_input_chars.toLocaleString() }} 字符，输出上限 {{ current.budget.max_output_tokens.toLocaleString() }} token。</small>
        <small>仅本章一次。现场未被场记保留的反应不会强塞进正文。普通写作另计，合演中止仍可能计费。</small>
      </section>
      <footer>
        <button class="link-btn" type="button" @click="cancel">取消写作</button>
        <button class="btn" type="button" @click="ensemblePrompt?.finish('standard')">普通写作</button>
        <button class="btn primary" type="button" @click="ensemblePrompt?.finish('approve_once')">仅本次同意合演</button>
      </footer>
    </div>
  </dialog>
</template>

<style scoped>
dialog { width: min(500px, calc(100% - 28px)); padding: 0; max-height: calc(100dvh - 36px); margin: auto;
  border: 1px solid var(--border); border-radius: 20px; color: var(--fg); background: var(--bg-elev);
  box-shadow: 0 24px 95px #081d1b38; overflow-y: auto; overscroll-behavior: contain; }
dialog::backdrop { background: #0c181880; backdrop-filter: blur(4px); }
.sheet { padding: clamp(18px, 4vw, 30px); }
header, header span, footer, .cast, .cast span { display: flex; align-items: center; gap: 8px; }
header { justify-content: space-between; font-size: 13px; color: var(--accent-ink); }
.close { width: 32px; height: 32px; padding: 0; display: grid; place-items: center; border: 0;
  background: var(--bg-sunken); color: var(--fg-muted); border-radius: 50%; cursor: pointer; }
h2 { font: 600 clamp(23px, 5vw, 28px)/1.3 var(--font-serif); margin: 16px 0 10px; }
p, small { line-height: 1.75; color: var(--fg-muted); overflow-wrap: anywhere; }
p { font-size: 14px; margin: 0; }
.cast { margin: 18px 0 12px; flex-wrap: wrap; }
.cast span { font: 600 16px var(--font-serif); border-bottom: 2px solid var(--accent-line); padding: 6px 6px 6px 0; overflow-wrap: anywhere; }
i { color: var(--accent-ink); font: 11px var(--font-mono); }
section { background: var(--bg-sunken); padding: 14px 16px; margin: 20px 0; border-radius: 12px;
  font-size: 13px; display: grid; grid-template-columns: auto auto; gap: 4px; }
strong { text-align: right; color: var(--accent-ink); }
small { font-size: 12px; grid-column: 1 / -1; }
footer { flex-wrap: wrap; justify-content: flex-end; }
footer .link-btn { margin-right: auto; }
@media (max-width: 460px) {
  footer { display: grid; grid-template-columns: 1fr; }
  footer button { width: 100%; min-height: 40px; justify-content: center; }
}
@media (prefers-reduced-motion: no-preference) {
  dialog[open] { animation: enter .2s ease-out; }
  @keyframes enter { from { opacity: 0; transform: translateY(8px); } }
}
</style>
