<script setup lang="ts">
import { computed, ref } from "vue";
import type { WizardCommitResult } from "@/api/types";
import AssistantWizardCards from "./AssistantWizardCards.vue";

interface WizardCharacter {
  name: string;
  role: string;
  card: Record<string, unknown> | null;
}

const props = defineProps<{
  result: WizardCommitResult;
  characters: WizardCharacter[];
  busyName: string | null;
  cardSaving: boolean;
  cardDeleting: boolean;
  characterRemoving: boolean;
  cardEditError: string | null;
  runBusy: boolean;
  canRun: boolean;
}>();

const emit = defineEmits<{
  (e: "regenerate", payload: { names: string[]; mode: string }): void;
  (e: "edit", character: WizardCharacter): void;
  (e: "delete-card", name: string): void;
  (e: "remove-character", name: string): void;
  (e: "run"): void;
  (e: "exit-role"): void;
  (e: "open-project"): void;
}>();

/** 大纲展开是纯本地 UI：只在这个结果块里用，不需要页面级展开表。 */
const bibleOpen = ref(false);

/** 剧情圣经 → 可读条目：不把原始 JSON（英文键）摊给作者看。 */
const bibleView = computed(() => {
  const b = (props.result.bible ?? {}) as Record<string, unknown>;
  const text = (v: unknown) => (typeof v === "string" ? v.trim() : "");
  const chars = Array.isArray(b.characters) ? b.characters : [];
  const rels = Array.isArray(b.relationships) ? b.relationships : [];
  const conflicts = Array.isArray(b.conflicts) ? b.conflicts : [];
  const fores = Array.isArray(b.foreshadowing) ? b.foreshadowing : [];
  return {
    synopsis: text(b.synopsis),
    direction: text(b.direction),
    characters: chars
      .map((c) => {
        const row = (c ?? {}) as Record<string, unknown>;
        const name = text(row.name);
        const role = text(row.role);
        const motive = text(row.motivation);
        return [name, role, motive].filter(Boolean).join(" · ");
      })
      .filter(Boolean),
    relationships: rels
      .map((r) => {
        const row = (r ?? {}) as Record<string, unknown>;
        const a = text(row.a);
        const bb = text(row.b);
        const rel = text(row.relation);
        return a && bb ? `${a} — ${bb}：${rel || "关系未写明"}` : "";
      })
      .filter(Boolean),
    conflicts: conflicts.map((c) => text(c)).filter(Boolean),
    foreshadowing: fores
      .map((f) => {
        if (typeof f === "string") return f.trim();
        const row = (f ?? {}) as Record<string, unknown>;
        return text(row.name);
      })
      .filter(Boolean),
  };
});

const bibleEmpty = computed(() => {
  const v = bibleView.value;
  return !v.synopsis && !v.direction && !v.characters.length
    && !v.relationships.length && !v.conflicts.length && !v.foreshadowing.length;
});
</script>

<template>
  <p v-if="props.result.message" class="wz-prose">{{ props.result.message }}</p>

  <div
    v-if="(props.result.stage === 'outline' || props.result.stage === 'cards') && props.result.bible"
    class="blk"
  >
    <button class="link-btn" @click="bibleOpen = !bibleOpen">
      {{ bibleOpen ? "收起大纲" : "查看生成的大纲" }}
    </button>
    <div v-if="bibleOpen" class="bible-view">
      <p v-if="bibleView.synopsis" class="bible-line">
        <span class="bible-key">梗概</span>{{ bibleView.synopsis }}
      </p>
      <p v-if="bibleView.direction" class="bible-line">
        <span class="bible-key">走向</span>{{ bibleView.direction }}
      </p>
      <div v-if="bibleView.characters.length" class="bible-line">
        <span class="bible-key">角色</span>
        <ul class="bible-list">
          <li v-for="(c, i) in bibleView.characters" :key="`bc-${i}`">{{ c }}</li>
        </ul>
      </div>
      <div v-if="bibleView.relationships.length" class="bible-line">
        <span class="bible-key">关系</span>
        <ul class="bible-list">
          <li v-for="(r, i) in bibleView.relationships" :key="`br-${i}`">{{ r }}</li>
        </ul>
      </div>
      <div v-if="bibleView.conflicts.length" class="bible-line">
        <span class="bible-key">冲突</span>
        <ul class="bible-list">
          <li v-for="(c, i) in bibleView.conflicts" :key="`bcf-${i}`">{{ c }}</li>
        </ul>
      </div>
      <div v-if="bibleView.foreshadowing.length" class="bible-line">
        <span class="bible-key">伏笔</span>
        <ul class="bible-list">
          <li v-for="(f, i) in bibleView.foreshadowing" :key="`bf-${i}`">{{ f }}</li>
        </ul>
      </div>
      <p v-if="bibleEmpty" class="faint">这次没有生成可读的大纲内容。</p>
    </div>
  </div>

  <!-- 以剧情圣经为准渲染：历史会话没有 character_cards 字段，也要能看到卡/角色。 -->
  <AssistantWizardCards
    v-if="(props.result.stage === 'outline' || props.result.stage === 'cards') && props.characters.length"
    :result="props.result"
    :characters="props.characters"
    :busy-name="props.busyName"
    :card-saving="props.cardSaving"
    :card-deleting="props.cardDeleting"
    :character-removing="props.characterRemoving"
    :card-edit-error="props.cardEditError"
    @regenerate="(p) => emit('regenerate', p)"
    @edit="(c) => emit('edit', c)"
    @delete-card="(name) => emit('delete-card', name)"
    @remove-character="(name) => emit('remove-character', name)"
  />

  <div v-if="props.result.segments?.length" class="wz-done">
    <div
      v-for="seg in props.result.segments"
      :key="String(seg.segment_no)"
      class="wz-seg"
    >
      <span class="tag mono">第 {{ seg.segment_no }} 段 · {{ seg.chars }} 字</span>
      <div class="prose snippet expanded">{{ seg.excerpt }}…</div>
    </div>
  </div>

  <div class="row tight" style="margin-top: var(--sp-2)">
    <button
      v-if="props.canRun"
      class="btn primary sm"
      :disabled="props.runBusy"
      @click="emit('run')"
    >
      {{ props.runBusy ? "正在写，别关页面…" : "开始写" }}
    </button>
    <button
      v-if="props.result.stage === 'role'"
      class="btn sm"
      @click="emit('exit-role')"
    >
      结束角色对话
    </button>
    <button class="btn ghost sm" @click="emit('open-project')">
      {{ props.result.stage === "done" ? "看全文 →" : "去项目工作台 →" }}
    </button>
  </div>
</template>

<style scoped>
/* 与页面同名工具类保持一致（页面还有 note 等其他地方使用这些规则）。 */
.wz-prose {
  margin: 0 0 var(--gap-sm);
  font-size: var(--fs-sm);
  line-height: 1.78;
  color: var(--fg);
  white-space: pre-wrap;
  max-width: 62ch;
}
.wz-done {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  margin-top: var(--gap-sm);
}
.wz-seg .prose {
  margin-top: 4px;
}
.blk {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.snippet {
  max-height: 7.5em;
  overflow: hidden;
}
.snippet.expanded {
  max-height: none;
}
.diffbox {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--bg-sunken);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  margin: 0;
  color: var(--fg);
}
/* 大纲可读视图：键名做左侧小标签，内容按行铺开，不摊原始 JSON。 */
.bible-view {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.bible-line {
  display: flex;
  gap: 8px;
  margin: 0;
  color: var(--fg);
}
.bible-key {
  flex: none;
  min-width: 2.6em;
  color: var(--fg-faint);
  font-weight: 700;
}
.bible-list {
  margin: 0;
  padding-left: 1.1em;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
</style>
