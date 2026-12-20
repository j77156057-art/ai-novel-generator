<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref } from "vue";
import { BookMarked, ChevronDown, CornerUpLeft, RefreshCw, UsersRound } from "@lucide/vue";
import { api, ApiError } from "@/api/client";
import type { ChapterEvent, GenerationOut } from "@/api/types";

type Chapter = Pick<GenerationOut, "id" | "segment_no" | "text_version" | "quality"> & { chapter_range?: string | null };
const props = defineProps<{ projectId: number; segment: Chapter; manuscript: Chapter[] }>();
const emit = defineEmits<{ refresh: []; open: [number] }>();
const state = computed(() => props.segment.quality?.chapter_state);
const team = computed(() => props.segment.quality?.ensemble);
const draw = computed(() => props.segment.quality?.opening_seeds);
function chapterOf(row: Chapter) {
  const match = /第\s*(\d{1,4})\s*(?:[-–—~]\s*(\d{1,4}))?\s*章/.exec(row.chapter_range ?? "");
  return match && (!match[2] || Number(match[1]) === Number(match[2])) ? Number(match[1]) : 0;
}
const canRebuild = computed(() => !!props.segment.text_version && chapterOf(props.segment) > 0);
const recovery = computed(() => {
  const queue: Chapter[] = [];
  const target = chapterOf(props.segment);
  if (!target) return queue;
  // 重复、区间和缺章都无法确立唯一的先后关系。不能按段号猜测缺失的章号。
  let last = 0;
  for (const row of props.manuscript) {
    const no = chapterOf(row);
    if (no !== last + 1 || !row.text_version || row.quality?.chapter_state?.status === "too_long") return [];
    last = no;
    if (queue.length || row.quality?.chapter_state?.status !== "recorded") queue.push(row);
    if (no === target) return row.id === props.segment.id ? queue : [];
  }
  return [];
});
const busy = ref(false);
const error = ref("");
const conflictRef = ref("");
const progress = ref("");
const stopping = ref(false);
let detached = false;
onBeforeUnmount(() => { detached = true; stopping.value = true; });
onDeactivated(() => { stopping.value = true; });
const usage = computed(() => {
  const calls = team.value?.calls ?? [];
  const covered = calls.filter(c => c.input_tokens != null && c.output_tokens != null);
  if (!covered.length) return "未返回用量";
  const total = covered.reduce((sum, c) => sum + (c.input_tokens ?? 0) + (c.output_tokens ?? 0), 0);
  return total.toLocaleString() + " token" + (covered.length < calls.length ? "（部分回报）" : "");
});
const explanation = computed(() => {
  switch (state.value?.status) {
    case "recorded": return state.value.events?.length ? "" : "未发现需要带入后文的变化。";
    case "conflict": return state.value.reason ? state.value.reason + "。请先核对正文。"
      : "本章存在连续性疑点，已暂停沿用这些状态。请先核对正文。";
    case "invalid_evidence": return "证据不足，暂未记入后文。";
    case "unavailable": return "模型未完成状态提取。";
    case "skipped": return "快速写作跳过了状态提取。";
    case "too_long": return "单章超过 32,000 字，暂未提取。";
    case "stale": return "前文或本章版本已变化。请从最早改动的章节开始补录。";
    default: return "本章还没有状态记录。";
  }
});
function describe(e: ChapterEvent) {
  const states: Record<string, string> = {
    欲求: e.state === "resolved" ? "已满足或放下" : "仍期待",
    顾虑: e.state === "resolved" ? "已放下顾虑" : "仍担心",
    隐瞒: e.state === "resolved" ? "已不再隐瞒" : "尚未告知",
    误解: e.state === "resolved" ? "误会已纠正" : "仍有误会",
  };
  if (e.kind === "欲求" || e.kind === "顾虑" || e.kind === "隐瞒" || e.kind === "误解") {
    const target = e.other ? "「" + e.other + "」" : "对方";
    return e.actor + " → " + target + " · " + states[e.kind] + (e.topic ? " · " + e.topic : "");
  }
  if (e.kind === "关系变化") return e.actor + " → " + (e.other ?? "对方") + " · " + e.value;
  if (e.kind === "称呼") return e.previous
    ? e.actor + "对" + e.other + "的称呼从「" + e.previous + "」变成了「" + e.value + "」"
    : e.actor + "称" + e.other + "为「" + e.value + "」";
  if (e.kind === "交给") return e.actor + "把" + e.value + "交给" + e.other;
  if (e.kind === "放置") return e.actor + "将" + e.value + "放在" + e.other;
  if (e.kind === "告知") return e.actor + "告诉" + e.other + "「" + e.value + "」";
  if (e.kind === "约定") return e.actor + (e.other ? "与" + e.other : "") + "约定「" + e.value + "」";
  if (e.kind === "持有") return e.actor + "持有" + e.value;
  if (e.kind === "耗尽") return e.value + "在" + e.actor + "手中耗尽或毁坏";
  if (e.kind === "到达") return e.actor + "抵达" + e.value;
  if (e.kind === "获知") return e.actor + "得知「" + e.value + "」";
  return e.actor + " · " + e.value;
}
const prior = computed(() => {
  const index = new Map<string, { no: number; label: string; event: ChapterEvent }>();
  for (const row of props.manuscript) {
    const memory = row.quality?.chapter_state;
    if (memory?.status !== "recorded" || row.segment_no > props.segment.segment_no) continue;
    for (const event of memory.events ?? []) {
      index.set(event.id, { no: row.segment_no, label: row.chapter_range || "第 " + row.segment_no + " 段", event });
    }
  }
  return index;
});
const conflict = computed(() => prior.value.get(conflictRef.value || state.value?.previous_event || ""));
function pathTo(event: ChapterEvent) {
  const trail = [];
  let key = event.parent;
  const seen = new Set([event.id]);
  while (key && !seen.has(key)) {
    const origin = prior.value.get(key);
    if (!origin) break;
    seen.add(key);
    trail.push(origin);
    key = origin.event.parent;
  }
  return trail;
}
const paths = computed(() => (state.value?.events ?? []).map(event => ({ event, trail: pathTo(event) })));
async function rebuild(continuous = false) {
  if (busy.value || detached) return;
  const queue = continuous ? recovery.value : [props.segment];
  const book = props.projectId;
  if (!queue.length) return;
  busy.value = true;
  stopping.value = false;
  error.value = "";
  conflictRef.value = "";
  let done = 0;
  try {
    for (const row of queue) {
      if (stopping.value || detached || book !== props.projectId || !row.text_version) break;
      const chapter = chapterOf(row);
      progress.value = "正在核对第 " + chapter + " 章 · " + (done + 1) + " / " + queue.length;
      const result = await api.rebuildChapterState(book, row.id, row.text_version, continuous ? chapter : undefined);
      if (result.status !== "recorded") throw new Error("未能确认当前版本，请刷新本章。");
      done++;
    }
    progress.value = (done < queue.length ? "已停止后续补录，" : "") + "已核对 " + done + " 章。";
  } catch (e) {
    const detail = e instanceof ApiError ? e.detail as { previous_event?: unknown } | null : null;
    if (typeof detail?.previous_event === "string") conflictRef.value = detail.previous_event;
    progress.value = done ? "本次已核对并保留 " + done + " 章的记录。" : "";
    error.value = "第 " + chapterOf(queue[done]) + " 章未补录。" + (e instanceof Error ? e.message : "请稍后再试。");
  } finally {
    busy.value = false;
    if (!detached && book === props.projectId && (done || conflictRef.value)) emit("refresh");
  }
}
</script>

<template>
  <details v-if="state || team || draw || canRebuild" class="chapter-ledger">
    <summary class="head">
      <BookMarked :size="15" aria-hidden="true" />本章记忆
      <span v-if="conflict || state?.status === 'conflict'" class="attention">有冲突</span>
      <span v-else-if="state?.status === 'recorded'">{{ state.events?.length || 0 }} 条变化</span>
      <span v-else-if="state" class="attention">未核实</span>
      <span v-if="team"><UsersRound :size="13" aria-hidden="true" />{{ team.actors.length }} 人合演</span>
      <ChevronDown class="expand" :size="14" aria-hidden="true" />
    </summary>
    <div class="content">
      <p v-if="explanation && !error">{{ explanation }}</p>
      <p v-if="state?.last_gap" class="attention">第 {{ state.last_gap }} 章的状态未核实，仅沿用其后的连续记录。</p>
      <p v-if="state?.omitted" class="attention">{{ state.omitted }} 条人物记忆缺少证据，已排除。</p>
      <p v-if="progress" role="status">{{ progress }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <div v-if="conflict" class="conflict">
        <small>上一次记录</small>
        <blockquote v-for="src in conflict.event.sources" :key="src.start">{{ src.quote }}</blockquote>
        <button class="link-btn" type="button" @click="emit('open', conflict.no)">
          <CornerUpLeft :size="14" />回看{{ conflict.label }}
        </button>
      </div>
      <details v-for="{ event, trail } in paths" :key="event.id" class="event">
        <summary><b>{{ event.kind }}</b> {{ describe(event) }}</summary>
        <p v-if="event.cause && !event.cause.startsWith('#')">起因 · {{ event.cause }}</p>
        <blockquote v-for="src in event.sources" :key="src.start"><small>第 {{ src.paragraph }} 段</small>{{ src.quote }}</blockquote>
        <div v-if="trail.length" class="trail">
          <button class="link-btn parent" type="button" @click="emit('open', trail[0].no)">
            <CornerUpLeft :size="13" />{{ trail[0].label }} · {{ describe(trail[0].event) }}
          </button>
          <details v-if="trail.length > 1">
            <summary>再往前追溯 {{ trail.length - 1 }} 条</summary>
            <button v-for="origin in trail.slice(1)" :key="origin.event.id" type="button"
              class="link-btn earlier" @click="emit('open', origin.no)">
              {{ origin.label }} · {{ describe(origin.event) }}
            </button>
          </details>
        </div>
      </details>
      <div v-if="canRebuild && state?.status !== 'recorded' && state?.status !== 'too_long'" class="rebuild">
        <button class="link-btn" type="button" :disabled="busy" @click="rebuild()">
          <RefreshCw :size="13" :class="{ spinning: busy }" />{{ busy ? "核对终稿中…" : "补录本章记忆" }}
        </button>
        <small>保留原文，最多调用模型 4 次。后续章需按顺序核对。</small>
      </div>
      <details v-if="recovery.length > 1" class="receipt">
        <summary>从第 {{ chapterOf(recovery[0]) }} 章连续补录至本章</summary>
        <p>共 {{ recovery.length }} 章，最多调用模型 {{ recovery.length * 4 }} 次。逐章保存，已有有效记录会跳过。遇到冲突或离开本章即停止后续请求。</p>
        <button v-if="!busy" class="btn" type="button" @click="rebuild(true)">开始连续补录</button>
        <button v-else class="link-btn" type="button" :disabled="stopping" @click="stopping = true">
          {{ stopping ? "等待本章完成…" : "本章完成后停止" }}
        </button>
      </details>
      <details v-if="team" class="receipt">
        <summary>合演记录 · {{ team.status === 'completed' ? '完成' : team.status === 'partial' ? '部分完成' : '回到普通写作' }}</summary>
        <p>{{ team.actors.join("、") }} · {{ team.turns }} 次回应<span v-if="team.retained != null">，交给写手 {{ team.retained }} 段</span></p>
        <p v-if="team.responded_actors?.length">实际回应 · {{ team.responded_actors.join("、") }}</p>
        <p>真正发言 · {{ team.speaking_actors?.length ? team.speaking_actors.join("、") : "无人出声" }}
          <span v-if="team.silent_turns"> · 沉默 {{ team.silent_turns }} 次</span>
          <span v-if="team.directed_replies"> · 接话 {{ team.directed_replies }} 次</span>
          <span v-if="team.object_actions"> · 物件操作 {{ team.object_actions }} 次</span>
        </p>
        <p v-if="team.retained_actors?.length">采用到正文 · {{ team.retained_actors.join("、") }}</p>
        <div v-if="team.agents?.length" class="agent-roster">
          <small>角色代理 · 每人独立记忆与决策</small>
          <div v-for="agent in team.agents" :key="agent.id" class="agent-chip">
            <b>{{ agent.name }}</b><span>{{ agent.last_intent || "观察" }}</span>
            <small>{{ agent.turns }} 次回应 · {{ agent.last_mode === "silent" || agent.last_mode === "observe" ? "保留沉默" : "已发言" }}</small>
            <small v-if="agent.last_public?.line || agent.last_public?.action" class="agent-choice">
              上次公开选择 · {{ agent.last_public?.line || agent.last_public?.action }}
            </small>
          </div>
        </div>
        <p>{{ team.calls.length }} 次额外请求 · {{ usage }}</p>
        <p v-if="team.current_stage" class="agent-stage">运行锚点 · {{ team.current_stage }}</p>
        <p v-if="team.resume_available" class="agent-stage">已保留 {{ team.resume_calls ?? 0 }} 个安全阶段快照，可在诊断中心继续处理。</p>
        <p v-for="failure in team.failure_details ?? []" :key="failure.task + failure.error_type" class="attention">
          未采用 · {{ failure.task }} · {{ failure.reason ?? failure.error_type }}
        </p>
        <p v-if="team.failed_tasks.length && !team.failure_details?.length" class="attention">
          未采用 · {{ team.failed_tasks.join("、") }}
        </p>
        <p v-if="team.draft_source">入选初稿 · {{ team.draft_source === 'standard' ? '普通写作' : '分角色合演' }}</p>
        <small v-if="team.calls.length">{{ team.calls[0].model }}</small>
        <div v-for="(call, i) in team.calls" :key="i" class="call">
          <span>{{ call.actor || call.task }}{{ call.status !== "ok" ? " · 失败" : "" }}</span>
          <small>{{ (call.ms / 1000).toFixed(1) }} s · {{ call.input_tokens ?? "?" }} 入 / {{ call.output_tokens ?? "?" }} 出</small>
        </div>
      </details>
      <details v-if="draw" class="receipt">
        <summary>开篇种子 · {{ draw.status === "drawn" ? draw.seed : "未能抽取" }}</summary>
        <template v-if="draw.picked">
          <p>要办的事 · {{ draw.picked.business }}</p>
          <p>阻碍 · {{ draw.picked.snag }}</p>
          <p>代价 · {{ draw.picked.price }}</p>
          <small>仅供构思，实际发生的事以终稿为准。</small>
        </template>
      </details>
    </div>
  </details>
</template>

<style scoped>
.chapter-ledger { font: 13px/1.65 var(--font-sans); color: var(--fg-muted); overflow-wrap: anywhere; min-width: 0; }
.chapter-ledger[open] { padding: 0 11px 5px; background: var(--bg-elev); border-radius: 12px;
  box-shadow: inset 0 0 0 1px var(--border); }
summary { cursor: pointer; }
.head { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; padding: 8px 0; color: var(--fg); font-weight: 600; }
.head::-webkit-details-marker { display: none; }
.head > svg { color: var(--accent-ink); }
.expand { margin-left: auto; }
.chapter-ledger[open] .expand { transform: rotate(180deg); }
summary span { display: inline-flex; align-items: center; gap: 4px; font: 12px/1.65 var(--font-sans);
  padding: 0 5px; border-radius: 5px; background: var(--accent-soft); color: var(--accent-ink); }
summary span.attention { background: var(--warn-soft); }
.content { padding: 0 0 6px; max-height: min(430px, 50vh); overflow: auto; overscroll-behavior: contain; }
p { margin: 5px 0; }
b, .event[open] > summary { color: var(--accent-ink); }
.event { border-top: 1px solid var(--border); padding: 8px 0; color: var(--fg); }
.event > summary::marker { color: var(--fg-faint); font-size: 10px; }
b { padding-right: 5px; font-size: 12px; }
blockquote { margin: 8px 0; padding-left: 12px; border-left: 2px solid var(--accent-line);
  font: 14px/1.8 var(--font-serif); color: var(--fg); white-space: pre-wrap; }
.conflict { margin: 8px 0 12px; background: var(--warn-soft); padding: 10px; border-radius: 8px; }
.conflict blockquote { border-left-color: var(--warn); }
.trail details { padding-left: 18px; color: var(--fg-muted); font-size: 12px; }
.trail .earlier { border-left: 1px solid var(--accent-line); padding: 4px 9px; border-radius: 0; display: block; }
.rebuild { margin: 8px 0; }
.agent-roster { margin: 10px 0; padding: 9px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-sunken); }
.agent-roster > small { display: block; margin-bottom: 5px; color: var(--accent-ink); }
.agent-chip { display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px 9px; padding: 5px 0; border-top: 1px solid var(--border); }
.agent-chip:first-of-type { border-top: 0; }
.agent-chip b { min-width: 3em; color: var(--fg); }
.agent-chip span { color: var(--accent-ink); }
.agent-chip small { margin-left: auto; }
.agent-chip .agent-choice { flex-basis: 100%; margin-left: 0; color: var(--fg-muted); font-family: var(--font-serif); }
.agent-stage { color: var(--accent-ink); }
small { display: block; font: 12px/1.65 var(--font-sans); color: var(--fg-faint); }
.receipt { border-top: 1px solid var(--border); padding: 8px 0; margin-top: 6px; }
button { display: inline-flex; gap: 5px; align-items: center; text-align: left; white-space: normal; }
button svg { flex: none; }
.call { display: flex; gap: 8px; flex-wrap: wrap; justify-content: space-between; padding: 3px 0; }
.attention { color: var(--warn); }
[role=alert] { color: var(--danger); }
@media (prefers-reduced-motion: no-preference) {
  .expand { transition: transform .18s ease-out; }
  .spinning { animation: turn 1.6s linear infinite; }
  @keyframes turn { to { transform: rotate(1turn); } }
}
</style>
