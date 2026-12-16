<script setup lang="ts">
import { computed, inject, ref, watch } from "vue";
import type { CreativeFeedbackKind } from "@/api/types";
import {
  creativeFeedbackKey, discussionDraft, feedbackLabel, type FeedbackTarget,
} from "@/composables/useCreativeFeedback";
import { errorText } from "@/utils/errors";

const props = defineProps<{ target?: FeedbackTarget; history?: boolean }>();
const store = inject(creativeFeedbackKey, null);
const saved = computed(() => props.target && store?.byTarget.value[props.target.target_key]);
const choices = { accepted: "采纳", revise: "需要调整", rejected: "不采纳" };
const mode = ref<"case" | "preference" | null>(null);
const choice = ref<CreativeFeedbackKind>("accepted");
const draft = ref("");
const revision = ref(0);
const busy = ref(false);
const error = ref("");
const tip = ref("");
const stale = computed(() => mode.value && revision.value !== (saved.value?.revision ?? 0));

function reset() {
  mode.value = null;
  draft.value = "";
  error.value = "";
  tip.value = "";
}
watch(() => props.target?.target_key, reset);

function choose(kind: CreativeFeedbackKind) {
  if (mode.value !== "case") {
    revision.value = saved.value?.revision ?? 0;
    draft.value = saved.value?.instruction ?? "";
    mode.value = "case";
    error.value = "";
    tip.value = "";
  }
  choice.value = kind;
}

function editPreference() {
  const item = saved.value;
  if (!item) return;
  reset();
  mode.value = "preference";
  revision.value = item.revision;
  draft.value = item.preference || (item.instruction.length <= 120 ? item.instruction : "");
}

function discuss() {
  if (store && saved.value) tip.value = store.discuss(discussionDraft(saved.value));
}

async function save(revoke = false) {
  const target = props.target;
  if (!store || !target || busy.value || stale.value || !mode.value) return;
  const session = store.session();
  const current = () => session === store.session() && props.target?.target_key === target.target_key;
  busy.value = true;
  error.value = "";
  try {
    if (mode.value === "case") {
      const result = await store.record(target, revision.value, choice.value, draft.value);
      if (!current()) return;
      reset();
      if (result.feedback === "revise") tip.value = store.discuss(discussionDraft(result));
    } else if (saved.value && (revoke || draft.value.trim())) {
      await store.setPreference(saved.value.id, revision.value, revoke ? "" : draft.value);
      if (!current()) return;
      reset();
      tip.value = revoke ? "已撤销，保留本次反馈" : "已启用本书偏好";
    }
  } catch (err) {
    if (current()) error.value = errorText(err);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section v-if="store && target" class="creative-feedback" :aria-label="feedbackLabel(target) + '的作者反馈'"
    @click.stop @keydown.stop>
    <div v-if="history && saved" class="history">
      <div class="line"><strong>{{ feedbackLabel(target) }} · {{ choices[saved.feedback] }}</strong>
        <span v-if="saved.preference" class="saved">本书偏好</span>
      </div>
      <details>
        <summary>{{ saved.target_excerpt.slice(0, 38) || '查看摘录' }}</summary>
        <p>{{ saved.target_excerpt }}</p>
      </details>
      <p v-if="saved.instruction">{{ saved.instruction }}</p>
      <p v-if="saved.preference" class="rule">{{ saved.preference }}</p>
      <details v-if="saved.preference && saved.decisions">
        <summary>随稿参考 · 采纳 {{ saved.decisions.applied }} · 放弃 {{ saved.decisions.discarded }} · 撤销 {{ saved.decisions.undone }}</summary>
        <p>统计本书最近 100 份已处理的助手候选稿中，引用当前偏好且结果可核实的记录。多条偏好可以同时出现，单次采纳或放弃不能说明哪条偏好有效。</p>
      </details>
    </div>
    <div v-if="mode !== 'preference'" class="line">
      <span>{{ feedbackLabel(target) }}</span>
      <button v-for="(label, kind) in choices" :key="kind" type="button" :disabled="busy"
        :aria-pressed="(mode === 'case' ? choice : saved?.feedback) === kind"
        @click="choose(kind)">{{ label }}</button>
      <span v-if="saved && !mode" class="saved" role="status">已记录</span>
    </div>
    <div v-if="saved && !mode" class="line">
      <button type="button" @click="editPreference">{{ saved.preference ? '管理本书偏好' : '设为本书偏好' }}</button>
      <button type="button" @click="discuss">继续讨论</button>
    </div>
    <Transition name="expand">
      <div v-if="mode" class="editor">
        <label>
          {{ mode === 'case' ? '理由（选填）· 仅记录这次意见，不执行卡片' : '本书偏好 · 确认后用于后续讨论、续写和重写' }}
          <textarea v-model="draft" rows="2" :disabled="busy" :maxlength="mode === 'case' ? 4000 : 120"
            :placeholder="mode === 'case' ? '哪些地方值得保留，哪里想换个写法？' : '例如，用动作表现紧张，少写内心独白。'" />
        </label>
        <div class="line">
          <button type="button" class="primary" :disabled="busy || !!stale || (mode === 'preference' && !draft.trim())"
            @click="save()">{{ busy ? '保存中…' : mode === 'preference' ? '确认偏好' : choice === 'revise' ? '保存并拟讨论稿' : '保存反馈' }}</button>
          <button v-if="mode === 'preference' && saved?.preference" type="button" :disabled="busy || !!stale"
            @click="save(true)">撤销偏好</button>
          <button type="button" :disabled="busy" @click="reset">取消</button>
          <span v-if="mode === 'preference'">{{ draft.length }}/120</span>
        </div>
        <div v-if="!busy && stale" role="alert">此条反馈已有更新，请取消后重新编辑。</div>
        <div v-else-if="error" role="alert">未保存，{{ error }}
          <button type="button" @click="store.load()">刷新反馈</button>
        </div>
      </div>
    </Transition>
    <span v-if="tip" role="status">{{ tip }}</span>
  </section>
</template>

<style scoped>
.creative-feedback {
  display: grid;
  gap: 6px;
  min-width: 0;
  margin-top: 8px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.line { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
button {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 4px 10px;
  background: var(--bg-elev);
  color: var(--fg-muted);
  font: inherit;
  cursor: pointer;
  transition: background .16s ease, border-color .16s ease, color .16s ease;
}
button:hover:not(:disabled), button[aria-pressed="true"], .primary, .rule {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
button:disabled { opacity: .6; cursor: default; }
.editor, .history {
  background: var(--bg-sunken);
  border-radius: var(--radius-md);
  padding: 10px;
  min-width: 0;
}
.history summary { cursor: pointer; color: var(--fg-muted); }
.history p { margin: 4px 0; white-space: pre-wrap; }
.history strong { color: var(--fg); }
.rule { padding: 4px 8px; border-radius: var(--radius-sm); }
textarea {
  display: block;
  box-sizing: border-box;
  width: 100%;
  resize: vertical;
  margin: 6px 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  background: var(--bg-elev);
  color: var(--fg);
  font: inherit;
  font-size: var(--fs-sm);
}
.saved { color: var(--ok); }
[role="alert"] { color: var(--err); }
.expand-enter-active { transition: opacity .18s ease, transform .18s ease; }
.expand-enter-from { opacity: 0; transform: translateY(-4px); }
@media (prefers-reduced-motion: reduce) { button, .expand-enter-active { transition: none; } }
</style>
