<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { ArrowRight, Check, Columns2, FilePenLine, History, LoaderCircle, MessagesSquare, PenLine, RefreshCw, Sparkles, Trash2, X } from "@lucide/vue";
import { api } from "@/api/client";
import type { GenerationOut, RevisionCandidate } from "@/api/types";
import { errorText } from "@/utils/errors";
import { fmtDateTime } from "@/utils/datetime";
import { changeLocations, compareManuscripts, revisionExcerpt } from "@/utils/revisionDiff";

const props = defineProps<{
  projectId: number;
  segment: Pick<GenerationOut, "id" | "text" | "text_version" | "segment_no">;
  manuscript?: Pick<GenerationOut, "id" | "text" | "text_version" | "segment_no">[];
  suggestion: string;
}>();
const emit = defineEmits<{
  applied: [errors: string[]];
  discuss: [question: string];
  refresh: [];
}>();
const dialog = ref<HTMLDialogElement>();
const left = ref<HTMLElement>();
const right = ref<HTMLElement>();
const linked = ref(true);
const expectedScroll = new WeakMap<HTMLElement, number>();
function align(from?: HTMLElement, to?: HTMLElement) {
  if (!linked.value || !from || !to) return;
  const last = expectedScroll.get(from);
  expectedScroll.delete(from);
  if (last === from.scrollTop || from.scrollHeight <= from.clientHeight) return;
  const progress = from.scrollTop / (from.scrollHeight - from.clientHeight);
  to.scrollTop = progress * (to.scrollHeight - to.clientHeight);
  expectedScroll.set(to, to.scrollTop);
}
const rows = ref<RevisionCandidate[]>([]);
const selected = ref<RevisionCandidate>();
const before = ref<number | null>(null);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const note = ref("");
const draft = ref("");
const mode = ref<"compose" | "compare" | "edit">("compose");
const confirm = ref<"apply" | "discard" | null>(null);
const source = computed(() => props.segment.text ?? "");
const diff = computed(() => compareManuscripts(source.value, selected.value?.text ?? ""));
const changes = computed(() => changeLocations(diff.value));
const cursor = ref(-1);
const current = computed(() => changes.value[cursor.value]);
function jump(step: number) {
  const count = changes.value.length;
  if (!count) return;
  cursor.value = cursor.value < 0 ? (step > 0 ? 0 : count - 1) : (cursor.value + count + step) % count;
  const index = current.value.start;
  for (const pane of [left.value, right.value]) {
    const mark = pane?.querySelector<HTMLElement>(`[data-part="${index}"]`);
    if (!pane || !mark) continue;
    pane.scrollTop += mark.getBoundingClientRect().top - pane.getBoundingClientRect().top - pane.clientHeight / 3;
    expectedScroll.set(pane, pane.scrollTop);
  }
}
const references = computed(() => {
  const row = selected.value;
  if (!row) return [];
  const book = props.manuscript;
  const index = book?.findIndex(g => g.id === props.segment.id) ?? -1;
  return (["previous", "following"] as const).flatMap(side => {
    const saved = row.neighbors[side];
    const neighbor = index < 0 ? undefined : book?.[index + (side === "previous" ? -1 : 1)];
    if (!saved && !neighbor) return [];
    const changed = index >= 0 && (!saved || !neighbor || neighbor.id !== saved.id ||
      neighbor.segment_no !== saved.segment_no || neighbor.text_version !== saved.version);
    const text = neighbor?.text || "";
    return [{
      side, changed, number: saved?.segment_no ?? neighbor?.segment_no,
      label: !saved ? "新插入" : !neighbor && index >= 0 ? "已移出" :
        changed ? "已变化" : neighbor ? "与拟稿时一致" : "版本待核对",
      excerpt: !changed && neighbor ? (side === "previous" ? text.slice(-800) : text.slice(0, 800)) : "",
    }];
  });
});
const staleReason = computed(() => {
  const row = selected.value;
  if (!row) return "";
  if (row.base_version !== props.segment.text_version) return "本段原稿已更新";
  const changed = references.value.filter(n => n.changed);
  if (changed.length) return changed.map(n => `第 ${n.number} 段${n.label}`).join("，");
  return row.context_change_reason || (row.context_changed ? "写作依据已变化" : "");
});
const stale = computed(() => !!staleReason.value);
const labels = { pending: "待选择", applied: "已采纳", discarded: "已放弃", failed: "未完成", generating: "拟稿中" };
const cards = computed(() => rows.value.filter(r => r.status === "pending"));
let request = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let alive = true;
let retry: {signature: string; id: string} | undefined;

const dirty = computed(() => mode.value !== "compare" && (
  note.value !== (selected.value?.instruction ?? props.suggestion)
  || draft.value !== (selected.value?.text || source.value)
));
// 未发手稿仅限当前浏览器标签页。恢复时必须核对底稿版本，不能把旧文当成当前正文。
type LocalDraft = { base: string; note: string; text: string | null };
const draftKey = `studio:draft:${props.projectId}:${props.segment.id}`;
const recovery = ref<LocalDraft>();
const storageWarning = ref(false);
let saveTimer: ReturnType<typeof setTimeout> | undefined;
let initialized = false;
function readDraft() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(draftKey) || "null");
    if (saved && typeof saved.base === "string" && typeof saved.note === "string"
        && (saved.text === null || typeof saved.text === "string")) recovery.value = saved;
  } catch { storageWarning.value = true; }
}
readDraft();
function forgetDraft() {
  clearTimeout(saveTimer);
  recovery.value = undefined;
  try { sessionStorage.removeItem(draftKey); } catch { storageWarning.value = true; }
}
function preserveDraft() {
  clearTimeout(saveTimer);
  if (!initialized || recovery.value || mode.value === "compare") return;
  if (!dirty.value) { forgetDraft(); return; }
  try {
    sessionStorage.setItem(draftKey, JSON.stringify({
      base: props.segment.text_version, note: note.value, text: mode.value === "edit" ? draft.value : null,
    }));
    storageWarning.value = false;
  } catch { storageWarning.value = true; }
}
watch([note, draft, mode], () => {
  clearTimeout(saveTimer);
  if (initialized && mode.value !== "compare") saveTimer = setTimeout(preserveDraft, 250);
});
function recoverDraft() {
  const saved = recovery.value;
  if (!saved || saved.base !== props.segment.text_version) return;
  recovery.value = undefined;
  choose();
  note.value = saved.note;
  if (saved.text !== null) {
    mode.value = "edit";
    draft.value = saved.text;
  }
}
window.addEventListener("pagehide", preserveDraft);
const switching = ref<{item?: RevisionCandidate; instruction?: string}>();
function fromDiscussion(instruction: string) {
  if (!instruction.trim() || instruction.length > 4000) return;
  if (!dialog.value?.open) dialog.value?.showModal();
  if (busy.value || (dirty.value && (draft.value || mode.value === "edit"))) {
    switching.value = { instruction };
    return;
  }
  choose();
  note.value = instruction;
  void load();
}
defineExpose({ fromDiscussion });
function confirmSwitch() {
  const target = switching.value;
  if (!target) return;
  forgetDraft();
  choose(target.item);
  if (target.instruction) {
    note.value = target.instruction;
    void load();
  }
}
function switchTo(item?: RevisionCandidate) {
  if (dirty.value) {
    switching.value = { item };
    return;
  }
  choose(item);
}
function choose(item?: RevisionCandidate) {
  initialized = true;
  cursor.value = -1;
  switching.value = undefined;
  selected.value = item;
  void nextTick(() => {
    if (left.value) left.value.scrollTop = 0;
    if (right.value) right.value.scrollTop = 0;
  });
  note.value = item?.instruction ?? props.suggestion;
  draft.value = item?.text || source.value;
  mode.value = item?.text ? "compare" : "compose";
  confirm.value = null;
  error.value = "";
}
function close() {
  preserveDraft();
  clearTimeout(timer);
  request++;
  loading.value = false;
  confirm.value = null;
  switching.value = undefined;
  dialog.value?.close();
}
onDeactivated(close);
onBeforeUnmount(() => { alive = false; close(); window.removeEventListener("pagehide", preserveDraft); });
watch(() => props.segment.text_version, () => {
  initialized = false;
  close();
  rows.value = [];
  selected.value = undefined;
  mode.value = "compose";
  draft.value = note.value = "";
  readDraft();
});

async function load(more = false, initial = false) {
  const id = ++request;
  loading.value = true;
  error.value = "";
  clearTimeout(timer);
  try {
    const page = await api.listRevisions(props.projectId, props.segment.id, more ? before.value ?? undefined : undefined);
    if (id !== request) return;
    rows.value = more ? [...rows.value, ...page.items] : page.items;
    before.value = page.before_id;
    if (initial && !recovery.value && !dirty.value && mode.value === "compose" && !selected.value) choose(cards.value.find(r => r.base_version === props.segment.text_version && !r.context_changed));
    else if (selected.value) {
      const updated = rows.value.find(r => r.id === selected.value?.id);
      if (updated && updated.status !== selected.value.status && !dirty.value && mode.value !== "edit") choose(updated);
      else if (updated) selected.value = updated;
    }
    if (rows.value.some(r => r.status === "generating") && dialog.value?.open) {
      timer = setTimeout(() => void load(), 5000);
    }
  } catch (err) {
    if (id === request) error.value = errorText(err);
  } finally {
    if (id === request) loading.value = false;
  }
}

function open() {
  dialog.value?.showModal();
  if (busy.value) return;
  if (mode.value === "edit" || (mode.value === "compose" && dirty.value && draft.value)) {
    void load();
    return;
  }
  choose();
  void load(false, true);
}
function editText() {
  draft.value = selected.value?.text || source.value;
  mode.value = "edit";
  confirm.value = null;
}
async function create(manual: boolean) {
  const base = props.segment.text_version;
  if (busy.value || recovery.value || !base || !note.value.trim()) return;
  const signature = JSON.stringify([base, note.value, manual ? draft.value : null]);
  if (signature !== retry?.signature) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    retry = {signature, id: Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("")};
  }
  busy.value = true;
  error.value = "";
  try {
    const response = await api.proposeRevision(props.projectId, props.segment.id, {
      base_version: base, request_id: retry.id, instruction: note.value.trim(),
      text: manual ? draft.value : undefined,
    });
    retry = undefined;
    if (!alive || props.segment.text_version !== base) return;
    if (response.item.status !== "pending") throw new Error("该请求已结束，请刷新列表后重新拟稿。");
    forgetDraft();
    choose(response.item);
    await load();
  } catch (err) {
    if (!alive || props.segment.text_version !== base) return;
    if (err instanceof Error && "status" in err && [422, 502, 503].includes(Number(err.status))) retry = undefined;
    error.value = errorText(err);
  } finally { busy.value = false; }
}

async function decide(decision: "apply" | "discard") {
  const row = selected.value;
  if (!row || busy.value || (decision === "apply" && (stale.value || row.status !== "pending"))) return;
  if (confirm.value !== decision) { confirm.value = decision; return; }
  busy.value = true;
  error.value = "";
  try {
    const response = await api.decideRevision(props.projectId, props.segment.id, row.id, decision);
    if (decision === "apply") {
      close();
      emit("applied", response.cascade?.errors ?? []);
    } else {
      choose();
      await load(false, true);
    }
  } catch (err) {
    error.value = errorText(err);
  } finally {
    confirm.value = null;
    busy.value = false;
  }
}
async function discuss() {
  const row = selected.value;
  if (!row) return;
  const location = current.value ?? changes.value[0];
  close();
  await nextTick();
  emit("discuss", [
    `只讨论第 ${props.segment.segment_no} 段的两种写法，不执行改稿。比较人物动机、节奏和前后衔接，给出取舍理由。`,
    "改稿要求：" + row.instruction.slice(0, 600),
    "当前正文摘录：" + revisionExcerpt(source.value, location?.left ?? 0),
    "候选稿摘录：" + revisionExcerpt(row.text, location?.right ?? 0),
  ].join("\n"));
}
</script>

<template>
  <button class="btn studio-entry" @click="open"><Columns2 :size="16" />{{ suggestion ? "按意见试改" : "试改与比稿" }}</button>
  <dialog ref="dialog" aria-labelledby="studio-title" @cancel.prevent="close">
    <div class="studio">
      <header>
        <Columns2 :size="19" /><h2 id="studio-title">第 {{ segment.segment_no }} 段 · 试改与比稿</h2>
        <button aria-label="关闭比稿" class="icon" @click="close"><X :size="19" /></button>
      </header>
      <div class="workspace">
        <aside>
          <div class="history-head"><History :size="15" />改稿记录
            <button class="icon" aria-label="刷新候选" :disabled="loading || busy" @click="load()"><RefreshCw :size="15" /></button>
          </div>
          <button class="entry" :class="{on: !selected}" :disabled="busy" @click="switchTo()"><FilePenLine :size="16" />新建候选</button>
          <button v-for="row in rows" :key="row.id" class="entry past" :class="{on: selected?.id === row.id}"
            :disabled="busy" @click="switchTo(row)" :title="row.instruction">
            <strong>{{ row.instruction }}</strong>
            <span>{{ row.source === 'author' ? '手写' : '助手' }} · {{ labels[row.status] }}</span>
            <span v-if="row.status === 'pending' && row.context_changed" class="warning">
              已过期 · {{ row.context_change_reason || '写作依据已变化' }}
            </span>
            <time>{{ fmtDateTime(row.created_at) }}</time>
          </button>
          <button v-if="before" class="link-btn" :disabled="busy || loading" @click="load(true)">更早的记录</button>
        </aside>
        <section class="content">
          <div v-if="recovery" class="recovery">
            <strong>此标签页有一份未保存的草稿</strong>
            <span v-if="recovery.base !== segment.text_version">正文已更新，请复制需要保留的内容后再继续。</span>
            <details>
              <summary>查看草稿</summary>
              <p>{{ recovery.note }}</p><p>{{ recovery.text }}</p>
            </details>
            <button v-if="recovery.base === segment.text_version" class="btn sm" @click="recoverDraft">恢复草稿</button>
            <button class="btn ghost sm" @click="forgetDraft">丢弃草稿</button>
          </div>
          <div v-else-if="storageWarning" class="notice warn">此浏览器无法暂存草稿，请在离开前保存候选。</div>
          <div v-if="error" class="notice err" role="alert">{{ error }}
            <button class="link-btn" @click="emit('refresh'); close()">刷新正文</button>
          </div>
          <div v-if="selected && mode === 'compare'" class="brief">
            <div v-if="changes.length" class="changes">
              <button @click="jump(-1)" aria-label="上一处改动">↑</button>
              <span aria-live="polite">{{ current ? (cursor+1) + ' / ' + changes.length : changes.length + ' 处改动' }}</span>
              <button @click="jump(1)" aria-label="下一处改动">↓</button>
            </div>
            <div><b>{{ selected.instruction }}</b></div>
            <span v-if="stale && selected.status === 'pending'" class="warning">{{ staleReason }}，仅供对照。请重新拟稿。</span>
            <span v-for="warning in selected.warnings" :key="warning" class="warning">{{ warning }}</span>
            <details v-if="references.length" :key="selected.id" class="sources">
              <summary>核对衔接<span v-for="n in references" :key="n.side"> · 第 {{ n.number }} 段</span></summary>
              <div v-for="n in references" :key="n.side">
                <strong :class="{warning:n.changed}">{{ n.side === "previous" ? "前段结尾" : "后段开头" }} · {{ n.label }}</strong>
                <p v-if="n.excerpt">{{ n.excerpt }}</p>
              </div>
            </details>
          </div>
          <div v-else class="brief">
            <label for="rev-note">本次改稿要求</label>
            <textarea id="rev-note" v-model="note" rows="2" maxlength="4000" :disabled="!!recovery || busy || selected?.status === 'generating'"
              placeholder="例如，保留邮戳的日期，把紧张藏在拆信前的动作里。" />
          </div>
          <div class="panes" :class="{single: mode === 'compose'}">
            <div class="pane">
              <h3>当前正文 <span>{{ source.length }} 字</span></h3>
              <p v-if="mode === 'compare'" ref="left" @scroll.passive="align(left, right)"><template v-for="(part,i) in diff" :key="i"><i v-if="part.removed || part.added" :data-part="i" :class="{here: current?.start === i}"></i><del v-if="part.removed">{{ part.value }}</del><template v-else-if="!part.added">{{ part.value }}</template></template></p>
              <p v-else ref="left" @scroll.passive="align(left, right)">{{ source }}</p>
            </div>
            <div v-if="mode !== 'compose'" class="pane">
              <h3>候选稿 <label class="sync"><input type="checkbox" v-model="linked" @change="align(left,right)" />同步滚动</label><span>{{ mode === "edit" ? draft.length : selected?.text.length }} 字</span></h3>
              <textarea v-if="mode === 'edit'" ref="right" @scroll.passive="align(right, left)" v-model="draft" aria-label="手写候选正文" :disabled="busy" maxlength="200000" />
              <p v-else ref="right" @scroll.passive="align(right, left)"><template v-for="(part,i) in diff" :key="i"><i v-if="part.removed || part.added" :data-part="i" :class="{here: current?.start === i}"></i><ins v-if="part.added">{{ part.value }}</ins><template v-else-if="!part.removed">{{ part.value }}</template></template></p>
            </div>
          </div>
          <footer>
            <span v-if="busy" role="status"><LoaderCircle class="spin" :size="16" />正在处理…</span>
            <span v-else-if="recovery">请先处理未保存的草稿</span>
            <template v-else-if="switching">
              <span role="alert">切换后会丢失未保存的修改</span>
              <button class="btn" @click="switching = undefined">继续编辑</button>
              <button class="btn primary" @click="confirmSwitch">放弃修改并切换</button>
            </template>
            <template v-else-if="confirm">
              <span>{{ confirm === 'apply' ? '将替换本段正文并保存撤销快照' : '放弃候选，保留当前正文' }}</span>
              <button class="btn" @click="confirm = null">取消</button>
              <button class="btn primary" @click="decide(confirm)">{{ confirm === 'apply' ? '确认替换本段' : '确认放弃' }}</button>
            </template>
            <template v-else-if="mode === 'compare' && selected">
              <button class="btn ghost" @click="discuss"><MessagesSquare :size="15" />讨论差异</button>
              <button v-if="stale" class="btn" @click="fromDiscussion(selected.instruction)"><PenLine :size="15" />基于现稿重拟</button>
              <button v-else class="btn" @click="editText"><PenLine :size="15" />另改一版</button>
              <template v-if="selected.status === 'pending'">
                <button class="btn ghost" @click="decide('discard')"><Trash2 :size="15" />放弃</button>
                <button class="btn primary" :disabled="stale" @click="decide('apply')"><Check :size="16" />采纳这版</button>
              </template>
            </template>
            <template v-else-if="mode === 'edit'">
              <button class="btn" @click="switchTo(selected)">取消编辑</button>
              <button class="btn primary" :disabled="!draft.trim() || draft === source || !note.trim()" @click="create(true)">保存候选<ArrowRight :size="16" /></button>
            </template>
            <template v-else-if="selected?.status === 'generating'">
              <span>拟稿中，可关闭后回来查看</span>
              <button class="btn" @click="decide('discard')">取消候选</button>
            </template>
            <template v-else>
              <button class="btn" @click="editText"><PenLine :size="15" />自己改</button>
              <button class="btn primary" :disabled="!note.trim() || loading" @click="create(false)"><Sparkles :size="15" />生成候选稿</button>
            </template>
          </footer>
        </section>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.studio-entry { width: 100%; margin-bottom: 12px; background: var(--accent-soft); border: 1px solid var(--accent-line); color: var(--accent-ink); }
dialog { padding: 0; border: 1px solid var(--border); border-radius: 8px; color: var(--fg); background: var(--bg-elev); width: min(1240px,96vw); max-width: none; height: min(880px,92dvh); max-height: none; box-shadow: var(--shadow-lg); }
dialog::backdrop { background: #0b211d73; backdrop-filter: blur(3px); }
.studio, .content, .pane { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
.studio { height: 100%; }
header, footer, .history-head, .entry, footer span, .icon { display: flex; align-items: center; gap: 9px; }
header, footer { padding: 13px 22px; border-bottom: 1px solid var(--border); }
h2 { font-size: 17px; }
header svg, .history-head svg { color: var(--accent); }
.icon { background: none; border: 0; cursor: pointer; margin-left: auto; padding: 7px; border-radius: 5px; }
.icon:hover, .entry:hover { background: var(--bg-sunken); }
.workspace { flex: 1; min-height: 0; display: grid; grid-template-columns: 208px minmax(0,1fr); }
aside { overflow: auto; padding: 16px 12px; background: var(--bg); border-right: 1px solid var(--border); }
.history-head { margin-bottom: 10px; padding-left: 9px; color: var(--fg-muted); font-size: 13px; }
.entry { width: 100%; background: transparent; color: var(--fg); text-align: left; padding: 11px; border-radius: 6px; border: 0; margin-bottom: 6px; font: inherit; cursor: pointer; }
.entry.on { background: var(--accent-soft); color: var(--accent-ink); }
.past { display: grid; gap: 3px; grid-template-columns: minmax(0,1fr); }
.entry strong { font-size: 13px; font-weight: 550; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.entry span, time, small { color: var(--fg-muted); font-size: 12px; }
.brief { display: grid; gap: 5px; padding: 14px 24px; max-height: 26%; overflow: auto; overflow-wrap: anywhere; font-size: 14px; border-bottom: 1px solid var(--border); }
.brief:has(.changes) { grid-template-columns: minmax(0,1fr) auto; }
.brief:has(.changes) > :not(.changes) { grid-column: 1; }
.changes { grid-column: 2; grid-row: 1 / span 2; display: flex; align-self: start; align-items: center; gap: 6px; font-size: 12px; color: var(--fg-muted); position: sticky; top: 0; }
.changes button { width: 30px; height: 30px; color: var(--accent-ink); background: var(--bg-sunken); border-radius: 5px; border: none; cursor: pointer; font-size: 16px; }
.changes button:hover { background: var(--accent-soft); }
.pane .here { box-shadow: 0 0 0 2px var(--accent); }
textarea { font: inherit; background: var(--bg-elev); color: var(--fg); resize: vertical; padding: 8px 10px; border-radius: 5px; border: 1px solid var(--border-strong); }
.warning { color: var(--warn); }
.recovery { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; background: var(--warn-soft); padding: 10px 16px; font-size: 13px; max-height: 35%; overflow: auto; }
.recovery summary { cursor: pointer; }
.recovery details[open] { width: 100%; }
.recovery p { white-space: pre-wrap; overflow-wrap: anywhere; }
.sources { color: var(--fg-muted); font-size: 12px; }
.sources summary { cursor: pointer; color: var(--accent-ink); }
.sources > div { border-left: 2px solid var(--accent-line); margin: 10px 0 0; padding-left: 12px; }
.sources p { margin: 3px 0; white-space: pre-wrap; font: 15px/1.8 var(--font-serif); }
.panes { min-height: 0; display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); flex: 1; }
.panes.single { grid-template-columns: 1fr; }
.pane + .pane { border-left: 1px solid var(--border); }
.pane h3 { display: flex; justify-content: space-between; font-size: 13px; font-weight: 600; color: var(--fg-muted); margin: 20px 24px 0; }
.sync { display: flex; gap: 6px; align-items: center; cursor: pointer; font-weight: 400; font-size: 12px; }
.sync input { margin: 0; accent-color: var(--accent); }
.pane h3 span { font-weight: normal; }
.pane p, .pane textarea { overflow: auto; font: 17px/1.95 var(--font-serif); margin: 14px 24px; white-space: pre-wrap; overflow-wrap: anywhere; flex: 1; }
.pane textarea { resize: none; padding: 12px; }
ins, del { border-radius: 2px; padding: 1px 0; }
ins { background: var(--ok-soft); color: var(--ok); text-decoration: none; border-bottom: 1px solid currentColor; }
del { background: var(--danger-soft); color: var(--danger); }
footer { border: 0; border-top: 1px solid var(--border); justify-content: flex-end; flex-wrap: wrap; }
footer span { margin-right: auto; color: var(--fg-muted); font-size: 13px; }
@media (max-width: 800px) {
  dialog { width: 100vw; height: 100dvh; border: 0; border-radius: 0; }
  header, footer, .brief { padding: 10px 14px; }
  .workspace { grid-template-columns: minmax(0,1fr); grid-template-rows: auto minmax(0,1fr); }
  aside { display: flex; align-items: center; gap: 8px; padding: 6px 12px; border-bottom: 1px solid var(--border); }
  .entry, .history-head { white-space: nowrap; flex: none; width: auto; padding: 6px; margin: 0; font-size: 12px; }
  .history-head { font-size: 0; gap: 0; }
  .past { max-width: 140px; }
  time { display: none; }
  .panes { grid-template-columns: minmax(0,1fr); grid-auto-rows: minmax(0,1fr); }
  .pane h3 { margin: 10px 14px 0; }
  .pane p, .pane textarea { margin: 8px 14px; font-size: 16px; }
  .pane + .pane { border: 0; border-top: 1px solid var(--border); }
  footer .btn { padding-inline: 7px; }
}
@media(prefers-reduced-motion:no-preference) {
  dialog[open] { animation: unfold .2s ease-out; }
  .spin { animation: rotate 1s linear infinite; }
}
@keyframes unfold { from { transform: translateY(10px); opacity: 0; } }
@keyframes rotate { to { transform: rotate(360deg); } }
</style>
