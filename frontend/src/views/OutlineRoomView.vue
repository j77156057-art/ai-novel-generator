<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { onBeforeRouteLeave, useRoute } from "vue-router";
import { ArrowUp, ArrowRight, BookOpen, Bookmark, Check, ChevronLeft, GitBranch, History, MessagesSquare, PenLine, Feather, X, LoaderCircle, CornerDownRight } from "@lucide/vue";
import { api } from "@/api/client";
import { errorText } from "@/utils/errors";
import type { OutlineBeat, OutlineDiscussion, OutlineMode, OutlineRoom, OutlineRound } from "@/api/types";

const pid = Number(useRoute().params.id);
const room = ref<OutlineRoom>();
const branch = ref<OutlineDiscussion>();
const parent = ref<OutlineDiscussion>();
const pages = ref<HTMLElement>();
const checking = ref<HTMLElement>();
const turn = computed(() => branch.value?.turn);
const range = ref({start:1,count:3});
const proposed = ref({...range.value});
const restart = ref(false);
const stale = computed(() => !!turn.value && !restart.value && turn.value.base !== room.value?.base);
const beats = computed(() => (!restart.value && turn.value?.entries) || room.value?.entries || []);
const arc = computed(() => turn.value?.arc || "");
const focus = ref<number>();
const modal = ref<HTMLDialogElement>();
const sheet = ref<"history"|"edit"|"range"|"apply">("history");
const edits = ref<OutlineBeat[]>([]);
const memo = ref("");
const editMessage = ref("");
const initialEdit = ref("");
const mode = ref<Exclude<OutlineMode,"manual">>("discuss");
const labels = {discuss:"只讨论",refine:"细化章纲",hooks:"打磨钩子",manual:"作者手改"};
const choices = ["discuss","refine","hooks"] as const;
const seeds = [
  ["定主线", "主角最想得到什么？给我两个代价不同的主线方向，先聊人物选择和最后的兑现。"],
  ["加转折", "找出目前最容易被猜到的转折，给两种有因果依据的替代方案。"],
  ["埋悬念", "设计一个让读者想翻页的具体细节，分别说明读者此刻知道什么、误以为什么、何时回收。"],
];
const message = ref("");
const sending = ref(false);
const error = ref("");
const notice = ref("");
const checked = ref(false);
const mobile = ref<"board"|"chat">("board");
const feed = ref<HTMLElement>();
const composer = ref<HTMLTextAreaElement>();
const busy = ref(false);
const locked = computed(() => busy.value || sending.value);
const first = computed(() => range.value.start);
const last = computed(() => first.value + range.value.count - 1);
const preview = computed(() => restart.value ? undefined : turn.value?.preview);
const changes = computed(() => {
  const prior = parent.value?.turn;
  if (!prior || prior.id !== turn.value?.parent_id || restart.value || turn.value?.restart) return [];
  return beats.value.filter(b => textOf(b) !== textOf(prior.entries.find(p=>p.chapter===b.chapter)));
});
const openHooks = computed(() => beats.value.filter(b => b.hook && !beats.value.some(p => p.payoff_from === b.chapter)));
function planPayoff(b: OutlineBeat) {
  const available = beats.value.filter(p => p.chapter > b.chapter && !p.payoff_from && p.entry);
  const prompt = '第 '+b.chapter+' 章留下的悬念是「'+b.hook+'」。';
  if (!available.length) {
    suggest(prompt+'请给出两种后续回收时机和代价，说明中间需要哪些铺垫，先别改正文。',"discuss",b.chapter);
    return;
  }
  const target = available[available.length-1].chapter;
  suggest(prompt+'请在第 '+target+' 章回收，标明来源为第 '+b.chapter+' 章。通过具体行动兑现，让答案改变主角的下一步选择。保留本章其他悬念。',"hooks",target);
}
function goTo(n:number) {
  mobile.value="board";
  void nextTick(() => pages.value?.querySelector('#beat-'+n)?.scrollIntoView({block:'nearest'}));
}
function suggest(text:string, selected:typeof mode.value, n?:number) {
  message.value = [message.value.trim(),text].filter(Boolean).join("\n");
  mode.value = selected;
  ask(n);
}
function remedy() {
  const issues = preview.value?.errors || [];
  const chapter = Number(issues[0]?.match(/第\s*(\d+)\s*章/)?.[1]);
  const n = chapter && beats.value.some(b => b.chapter === chapter) ? chapter : undefined;
  suggest("请修正这处章纲校验问题，保留其他事件、视角与已确定的钩子。避免使用未经设定的专名和不必要的引号。\n"+issues[0], "refine", n);
}
const canApply = computed(() => !locked.value && !stale.value && !restart.value && turn.value &&
  turn.value.mode !== "discuss" && !turn.value.applied_at && !!preview.value?.changed.length && !preview.value.errors.length);
const newStart = computed(() => Math.min(10000, (room.value?.length ?? 0) + 1));
const summaries = ref<OutlineRound[]>([]);
const before = ref<number|null>(null);
const hasHooks = computed(() => beats.value.filter(b => b.hook).length);
const prompt = computed(() => ({
  discuss:"想推敲哪段剧情？可以只说一个模糊的想法。",
  refine:"例如，采用第二种走向，让主角主动做决定，保留结局。",
  hooks:"例如，把偶然发现改成一次主动试探，下一章再给出答案。",
})[mode.value]);
function draftChanged() {
  return sheet.value === "edit" && modal.value?.open && initialEdit.value !== JSON.stringify([edits.value,memo.value,editMessage.value]);
}
onBeforeRouteLeave(() => (!draftChanged() && !message.value.trim()) || window.confirm("离开将丢失尚未保存的文字，确定离开吗？"));
function close() {
  if (locked.value || (draftChanged() && !window.confirm("放弃这次未保存的编辑吗？"))) return;
  modal.value?.close();
  error.value = "";
}
function show(which: typeof sheet.value) {
  error.value = "";
  checked.value = false;
  sheet.value = which;
  proposed.value = {...range.value};
  if (which === "edit") {
    edits.value = beats.value.map(b => ({...b}));
    memo.value = arc.value;
    editMessage.value = "";
    initialEdit.value = JSON.stringify([edits.value,memo.value,""]);
  }
  modal.value?.showModal();
}
function setRoom(data: OutlineRoom) {
  room.value = data;
  summaries.value = data.history;
  before.value = data.before;
  range.value = {start:data.entries[0].chapter,count:data.entries.length};
}
async function scrollFeed() {
  await nextTick();
  if (feed.value) feed.value.scrollTop = feed.value.scrollHeight;
}
let theatreChapter: number | undefined;
async function load(id?: number, boot=false) {
  busy.value = true;
  error.value = notice.value = "";
  try {
    let data = await api.outlineRoom(pid, 1, 3);
    const chapter = boot ? theatreChapter : undefined;
    const target = id ?? (boot && !chapter ? data.history[0]?.id : undefined);
    if (chapter) {
      const start = Math.min(chapter,data.length+1);
      const count = Math.min(3,10001-start);
      if (start!==1) data = await api.outlineRoom(pid,start,count);
      if (chapter>start+count-1) notice.value="排演在第 "+chapter+" 章，章纲尚未排到这里。可先讨论，补齐中间章节后再落稿。";
    }
    if (target) {
      const detail = await api.outlineRound(pid,target);
      const t = detail.turn;
      if (t.start !== 1 || t.count !== 3) {
        data = await api.outlineRoom(pid, Math.min(t.start, data.length + 1), t.count);
      }
      parent.value = t.parent_id ? await api.outlineRound(pid,t.parent_id) : undefined;
      branch.value = detail;
      restart.value = !!(boot && t.applied_at);
    } else {
      branch.value = undefined;
      parent.value = undefined;
      restart.value = false;
    }
    setRoom(data);
    focus.value = data.entries.find(b=>b.chapter===chapter)?.chapter;
    mode.value = "discuss";
    if (pages.value) pages.value.scrollTop = 0;
    modal.value?.close();
    await scrollFeed();
  } catch (e) { error.value = errorText(e); }
  finally { busy.value = false; }
}
async function older() {
  if (!before.value) return;
  busy.value=true;
  try {
    const page = await api.outlineRoom(pid,first.value,range.value.count,before.value);
    summaries.value.push(...page.history);
    before.value = page.before;
  } catch(e) { error.value = errorText(e); }
  finally { busy.value=false; }
}
async function useCurrent(keep=true) {
  busy.value = true;
  error.value = notice.value = "";
  try {
    const data = await api.outlineRoom(pid,proposed.value.start,proposed.value.count);
    setRoom(data);
    if (!keep) branch.value = undefined;
    mode.value = "discuss";
    restart.value = !!turn.value;
    focus.value = undefined;
    mobile.value = "board";
    modal.value?.close();
  } catch(e) { error.value = errorText(e); }
  finally { busy.value = false; }
}
function ask(n?: number) {
  focus.value = n;
  mobile.value = "chat";
  void scrollFeed();
  void nextTick(() => composer.value?.focus());
}
let retry: {id:string;signature:string} | undefined;
async function submit(manual=false) {
  if (locked.value || !room.value || stale.value) return;
  const text = manual ? editMessage.value.trim() || "手动调整大纲" : message.value.trim();
  if (!text || text.length > 3000) return;
  const payload = {
    parent_id: turn.value?.id, base: room.value.base, ...range.value, restart: restart.value,
    mode: manual ? "manual" as const : mode.value, message:text, focus:manual ? undefined : focus.value,
    entries:manual ? edits.value : undefined, arc:manual ? memo.value : undefined,
  };
  const signature = JSON.stringify(payload);
  if (retry?.signature !== signature) {
    retry = {signature, id: Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,"0")).join("")};
  }
  sending.value = true;
  error.value = notice.value = "";
  try {
    const result = await api.discussOutline(pid, {...payload, request_id:retry.id});
    retry = undefined;
    parent.value = branch.value;
    branch.value = result;
    restart.value = false;
    summaries.value = [result.turn,...summaries.value.filter(r => r.id !== result.turn.id)];
    if (!manual) message.value = "";
    modal.value?.close();
    mobile.value = result.turn.mode === "discuss" ? "chat" : "board";
    if (manual) notice.value = "已保存手改版本，正式章纲未变。";
    await scrollFeed();
    if (focus.value && result.turn.mode !== "discuss" && !manual) goTo(focus.value);
  } catch(e) { error.value = errorText(e); }
  finally { sending.value = false; }
}
async function adopt() {
  if (!checked.value || !canApply.value || !turn.value || !branch.value) return;
  busy.value=true;
  error.value="";
  try {
    const result = await api.adoptOutline(pid,turn.value.id);
    branch.value.turn = result;
    modal.value?.close();
    notice.value = "已更新第 " + result.preview.changed.join("、") + " 章。正文保持原样。";
    setRoom(await api.outlineRoom(pid, first.value,range.value.count));
    restart.value = true;
  } catch(e) { error.value = errorText(e); }
  finally { busy.value=false; }
}
function previous(n:number) {
  return room.value?.entries.find(b => b.chapter === n);
}
function textOf(b?:OutlineBeat) {
  return b && [b.entry,b.payoff_from ? "回收第 "+b.payoff_from+" 章 · "+b.payoff : "",b.hook ? "章末 · "+b.hook : ""].filter(Boolean).join("\n") || "尚未排纲";
}
onMounted(async () => {
  const state = window.history.state;
  if (typeof state?.outlineIdea === "string") {
    const {outlineIdea, theatreChapter:chapter, ...rest} = state;
    if (Number.isInteger(chapter) && chapter>=1 && chapter<=9999) theatreChapter=chapter;
    message.value = outlineIdea;
    window.history.replaceState(rest,"");
    mobile.value = "chat";
  }
  await load(undefined,true);
});
</script>

<template>
  <div class="room">
    <header>
      <router-link class="back" :to="'/projects/'+pid"><ChevronLeft :size="16"/>{{ room?.title || "写作台" }}</router-link>
      <h1>大纲共创</h1>
      <div class="tools" v-if="room">
        <router-link class="btn" :to="'/projects/'+pid+'/story-plan'">全书总纲</router-link>
        <button class="btn" :disabled="locked" @click="show('history')"><History :size="15"/>讨论记录</button>
        <router-link class="btn" :to="'/projects/'+pid+'/outline'"><BookOpen :size="15"/>正式章纲</router-link>
      </div>
    </header>
    <div v-if="error && !modal?.open" class="notice err" role="alert">{{ error }}
      <button v-if="!room" class="link-btn" @click="load(undefined,true)">重新加载</button>
      <router-link v-if="error.includes('模型')" to="/settings">模型设置</router-link>
    </div>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <p v-if="!room && busy" role="status">正在打开大纲…</p>
    <template v-if="room">
      <nav class="switcher">
        <button :aria-pressed="mobile==='board'" @click="mobile='board'">剧情草稿</button>
        <button :aria-pressed="mobile==='chat'" @click="mobile='chat'; scrollFeed()">与助手讨论</button>
      </nav>
      <div v-if="stale" class="notice warn">这轮讨论的底稿已更新。可保留讨论，从最新正式稿接着推敲。
        <button class="link-btn" :disabled="locked" @click="proposed={...range}; useCurrent()">接续正式稿</button>
      </div>
      <div class="split" :class="mobile+'-tab'">
        <section class="board">
          <div class="bar">
            <h2>剧情草稿</h2>
            <button class="range" :disabled="locked" @click="show('range')">第 {{ first }}{{ first===last?'':' – '+last }} 章 <span>切换</span></button>
            <button class="link-btn" :disabled="locked || stale" @click="show('edit')"><PenLine :size="14"/>手动编辑</button>
          </div>
          <div class="pages" ref="pages">
            <details class="arc" :key="turn?.id" :open="!!arc && arc.length<240">
              <summary><Feather :size="17"/>全书构思 <span>{{ arc ? '讨论备忘' : '从一个想法开始' }}</span></summary>
              <p>{{ arc || '先和助手讨论主角想要什么、为什么现在必须行动、最后愿意付出什么。这里会保留每轮凝练的构思。' }}</p>
            </details>
            <div class="rail" v-if="hasHooks">
              <Bookmark :size="15"/>{{ hasHooks }} 处钩子
              <button v-for="b in beats.filter(x=>x.payoff_from)" :key="b.chapter" @click="goTo(b.chapter)">第 {{ b.payoff_from }} 章 <ArrowRight :size="12"/> 第 {{ b.chapter }} 章兑现</button>
              <button v-for="b in openHooks" :key="'open'+b.chapter" class="open-hook" @click="goTo(b.chapter)">第 {{ b.chapter }} 章 · 区间内未回收</button>
            </div>
            <article v-for="b in beats" :key="b.chapter" :id="'beat-'+b.chapter" :class="{chosen:focus===b.chapter}">
              <div class="num">{{ String(b.chapter).padStart(2,'0') }}</div>
              <div class="event">
                <div class="line">
                  <h3>第 {{ b.chapter }} 章</h3>
                  <span v-if="b.chapter<=room.written">已有正文</span>
                  <span v-if="changes.includes(b)" class="changed">本轮修改</span>
                  <span v-else-if="preview?.changed.includes(b.chapter)" class="changed">草稿</span>
                  <button class="link-btn" :disabled="locked" @click="ask(b.chapter)"><MessagesSquare :size="14"/>推敲这章</button>
                </div>
                <p v-if="b.entry">{{ b.entry }}</p>
                <p v-else class="empty">{{ b.chapter === first ? '这一章，谁先打破平静？' : '上一章的选择，带来了什么后果？' }}</p>
                <p v-if="b.payoff" class="pay"><CornerDownRight :size="15"/><b>回收第 {{ b.payoff_from }} 章</b>{{ b.payoff }}</p>
                <p v-if="b.hook" class="hook"><Bookmark :size="14"/><b>章末钩子</b>{{ b.hook }}</p>
                <div v-if="b.hook && !stale" class="hook-tools">
                  <button class="link-btn" :disabled="locked" @click="suggest('请保留事件和既定回收，只改第 '+b.chapter+' 章的章末钩子。把悬念藏在主角的主动选择里，避免突然出现陌生人或直接提问。','hooks',b.chapter)">换一种钩子</button>
                  <button v-if="openHooks.includes(b)" class="link-btn" :disabled="locked" @click="planPayoff(b)">推敲回收</button>
                </div>
                <details v-if="changes.includes(b)">
                  <summary>对照上一轮</summary>
                  <p>{{ textOf(parent?.turn.entries.find(p=>p.chapter===b.chapter)) }}</p>
                </details>
                <details v-if="preview?.changed.includes(b.chapter) && previous(b.chapter)?.entry">
                  <summary>对照正式稿</summary><p>{{ textOf(previous(b.chapter)) }}</p>
                </details>
              </div>
            </article>
            <div v-if="preview && turn?.mode!=='discuss'" ref="checking" class="checks">
              <p v-for="msg in preview.errors" :key="msg" class="bad">{{ msg }}</p>
              <button v-if="preview.errors.length" class="btn" :disabled="locked || stale" @click="remedy">按校验意见修订</button>
              <details v-if="preview.warnings.length">
                <summary>另有 {{ preview.warnings.length }} 条提醒，采纳前请核对</summary>
                <p v-for="msg in preview.warnings" :key="msg">{{ msg }}</p>
              </details>
            </div>
          </div>
          <footer>
            <span>{{ restart || !turn ? '正式章纲 · 共 '+room.length+' 章' : turn.applied_at ? '已采纳的历史版本' : '草稿 · 尚未写入' }}</span>
            <button v-if="turn?.mode==='discuss' && !restart" class="btn primary" :disabled="locked || stale" @click="suggest('依据刚才讨论的方向细化，保留已经确认的决定，尚未确定的部分列在备忘中。','refine',focus)">继续细化</button>
            <button v-else-if="preview?.errors.length" class="btn" @click="checking?.scrollIntoView({block:'start'})">{{ preview.errors.length }} 处待修正</button>
            <button v-else-if="!turn || restart" class="btn primary" :disabled="locked" @click="ask()">开始讨论</button>
            <button v-else class="btn primary" :disabled="!canApply" @click="show('apply')"><Check :size="16"/>核对并采纳</button>
          </footer>
        </section>
        <section class="discussion">
          <div class="bar"><MessagesSquare :size="18"/><h2>剧情讨论</h2>
            <button class="link-btn" :disabled="locked" @click="proposed={...range}; useCurrent(false)">新讨论</button>
          </div>
          <div ref="feed" class="feed">
            <div v-if="!branch" class="welcome">
              <Feather :size="26"/>
              <h3>这个故事，最想让人记住什么？</h3>
              <p>从一次选择、一封信，或一个你还没想好答案的问题开始。</p>
              <button v-for="seed in seeds" :key="seed[0]" :disabled="locked" @click="mode='discuss'; message=[message,seed[1]].filter(Boolean).join('\n'); ask(focus)">
                <strong>{{ seed[0] }}</strong>{{ seed[1] }}<ArrowRight :size="14"/>
              </button>
            </div>
            <div v-else v-for="r in branch.conversation" :key="r.id" class="round">
              <p class="author">{{ r.message }}</p>
              <strong><Feather :size="15"/>{{ r.mode==='manual'?'版本记录':'创作助手' }}<small>{{ labels[r.mode] }}</small></strong>
              <p>{{ r.answer }}</p>
              <button v-if="r.id !== turn?.id" class="link-btn" :disabled="locked" @click="load(r.id)"><GitBranch :size="13"/>从此轮继续</button>
            </div>
            <p v-if="restart" class="caption">保留讨论与构思，以下一轮选定的正式章纲为底稿。</p>
          </div>
          <form class="compose" @submit.prevent="submit()">
            <div class="modes">
              <button v-for="key in choices" :key="key" type="button" :aria-pressed="mode===key" :disabled="locked" @click="mode=key">{{ labels[key] }}</button>
            </div>
            <div class="inputbox">
              <textarea v-model="message" ref="composer" aria-label="本轮想法" maxlength="3000" :placeholder="prompt" rows="3" :disabled="locked" @keydown.ctrl.enter.prevent="submit()"></textarea>
              <div class="scope">
                <select v-model="focus" :disabled="locked" aria-label="推敲范围">
                  <option :value="undefined">当前区间</option>
                  <option v-for="b in beats" :key="b.chapter" :value="b.chapter">第 {{ b.chapter }} 章</option>
                </select>
                <span>{{ message.length>3000 ? '请精简到 3000 字' : sending?'正在推敲…': mode==='discuss'?'只聊想法，不改章纲':'仅生成新草稿' }}</span>
                <button class="btn primary" aria-label="发送想法" :disabled="locked || !message.trim() || stale || message.length>3000">
                  <LoaderCircle v-if="sending" class="spin" :size="17"/><ArrowUp v-else :size="19"/>
                </button>
              </div>
            </div>
          </form>
        </section>
      </div>
    </template>
    <dialog ref="modal" aria-labelledby="sheet-head" @cancel.prevent="close">
      <div class="bar"><h2 id="sheet-head">{{ {history:'讨论记录',edit:'手动编辑',range:'切换章节范围',apply:'核对正式章纲'}[sheet] }}</h2>
        <button class="link-btn" :disabled="locked" aria-label="关闭" @click="close"><X :size="18"/></button>
      </div>
      <div v-if="error" class="notice err" role="alert">{{ error }}</div>
      <div v-if="sheet==='history'" class="sheet">
        <p class="caption">选择任意一轮继续，后续版本仍可从这里找回。</p>
        <p v-if="!summaries.length">还没有讨论记录。</p>
        <button v-for="r in summaries" :key="r.id" class="history" :disabled="locked" @click="load(r.id)">
          <span>第 {{ r.start }} – {{ r.start+r.count-1 }} 章 · {{ labels[r.mode] }} {{ r.applied_at?' · 已采纳':'' }}</span>
          <b>{{ r.message }}</b><small>{{ r.parent_id ? '从 #'+r.parent_id+' 分出' : '新讨论' }} · #{{ r.id }}</small>
        </button>
        <button v-if="before" class="link-btn" :disabled="locked" @click="older">更早的讨论</button>
      </div>
      <form v-else-if="sheet==='range'" class="sheet" @submit.prevent="useCurrent()">
        <p>每轮最多推敲 8 章。切换后保留讨论与全书构思，草稿留在历史中，新区间从正式稿开始。</p>
        <label>从第几章开始<input type="number" required min="1" :max="newStart" v-model.number="proposed.start"/></label>
        <label>连续章数<input type="number" required min="1" max="8" v-model.number="proposed.count"/></label>
        <button type="button" class="link-btn" @click="proposed.start=newStart">接着第 {{ newStart }} 章往下排</button>
        <button class="btn primary" :disabled="locked">切换范围</button>
      </form>
      <form v-else-if="sheet==='edit'" @submit.prevent="submit(true)">
        <div class="sheet">
          <label>全书构思 · 仅用作讨论备忘<textarea v-model="memo" rows="4" maxlength="2500"/></label>
          <fieldset v-for="b in edits" :key="b.chapter">
            <legend>第 {{ b.chapter }} 章</legend>
            <label>章名与事件<textarea v-model="b.entry" rows="3" maxlength="12000" placeholder="第 N 章《章名》：角色、选择、后果"/></label>
            <label>章末钩子<textarea v-model="b.hook" rows="2" maxlength="800" placeholder="让读者看到什么？先不揭晓答案。"/></label>
            <template v-if="b.chapter>1">
              <label>回收哪一章的钩子（可选）<input type="number" min="1" :max="b.chapter-1" :value="b.payoff_from ?? ''"
                @input="b.payoff_from=Number(($event.target as HTMLInputElement).value)||null; if (!b.payoff_from) b.payoff=''"/></label>
              <label v-if="b.payoff_from">本章如何兑现<textarea required v-model="b.payoff" rows="2" maxlength="800"/></label>
            </template>
          </fieldset>
          <label>这一版的想法<input maxlength="3000" v-model="editMessage" placeholder="记录本轮取舍（可选）"/></label>
        </div>
        <footer><span>不修改正式章纲</span><button class="btn primary" :disabled="locked">保存为新一轮</button></footer>
      </form>
      <form v-else-if="sheet==='apply' && preview" @submit.prevent="adopt">
        <div class="sheet">
          <div v-for="n in preview.changed" :key="n" class="comparison">
            <h3>第 {{ n }} 章</h3><small>正式稿</small><p>{{ textOf(previous(n)) }}</p>
            <small>采纳后</small><p>{{ textOf(beats.find(x=>x.chapter===n)) }}</p>
          </div>
          <p v-for="msg in preview.warnings" :key="msg" class="checks">{{ msg }}</p>
          <details v-if="preview.skipped.length"><summary>未执行的校验</summary><p>{{ preview.skipped.join('\n') }}</p></details>
          <label class="agree"><input type="checkbox" required v-model="checked"/>确认替换这 {{ preview.changed.length }} 章的章纲，现有正文保持不变</label>
        </div>
        <footer><button class="btn" type="button" @click="close">再推敲一下</button>
          <button class="btn primary" :disabled="!checked || !canApply">写入正式章纲</button></footer>
      </form>
    </dialog>
  </div>
</template>
<style scoped>
:global(.main:has(> .room)) { max-width: 1600px; padding: 0 clamp(14px,3vw,55px); }
.room { height: calc(100dvh - 58px); min-height: 530px; display:flex; flex-direction:column; padding-bottom:22px; color:var(--fg); font-size:14px; }
header,.tools,.back,.bar,footer,.line,.modes,.scope,.rail,.rail span,.link-btn,.round strong { display:flex; align-items:center; gap:10px; }
header { padding:20px 0; flex-wrap:wrap; }
h1,h2,h3,p { margin:0; }
h1 { font: bold 24px var(--font-serif); border-left:1px solid var(--border-strong); padding-left:16px; }
h2 { font-size:16px; }
h3 { font-size:15px; }
.back { font: bold 18px var(--font-serif); color:var(--accent-ink); max-width:35%; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tools,.bar .link-btn,.line .link-btn,.scope button { margin-left:auto; }
.split { display:grid; grid-template-columns:minmax(0,1.24fr) minmax(365px,1fr); flex:1; min-height:0; gap:18px; }
.board,.discussion { min-width:0; overflow:hidden; background:var(--bg-elev); border:1px solid var(--border); border-radius:10px; display:flex; flex-direction:column; }
.bar,footer { min-height:62px; border-bottom:1px solid var(--border); padding:12px 24px; flex-shrink:0; }
.bar svg,.round strong svg,.welcome > svg { color:var(--accent); }
footer { border:0; border-top:1px solid var(--border); justify-content:space-between; color:var(--fg-muted); font-size:13px; }
.range,.modes button,.switcher button,.history,.welcome button { font:inherit; color:inherit; border:none; background:none; cursor:pointer; }
.range { color:var(--fg-muted); font-size:13px; padding:5px 8px; background:var(--bg-sunken); border-radius:5px; }
.range span { color:var(--accent-ink); margin-left:6px; }
.pages,.feed,.sheet { padding:22px 26px; flex:1; overflow:auto; min-height:0; overflow-wrap:anywhere; overscroll-behavior:contain; }
.arc { background:linear-gradient(90deg,#edf0e7 5%,#edf0e7bf 55%,transparent),url("/bindings/lake.webp") right center/cover; color:#1b4437; border-radius:7px; padding:20px; }
.arc[open] { background:var(--accent-soft); color:var(--accent-ink); }
.arc summary { display:flex; align-items:center; gap:9px; font:bold 18px var(--font-serif); }
.arc summary span { margin-left:auto; font:12px var(--font-sans); background:#ffffffc4; padding:4px 8px; border-radius:5px; color:#1b4437; }
.arc p { margin-bottom:0; }
.hook-tools { display:flex; align-items:center; gap:18px; margin:8px 0; }
.hook-tools button { font-size:12px; }
summary { cursor:pointer; font-size:13px; color:var(--accent-ink); }
.arc summary { color:inherit; }
.rail { padding-top:18px; font-size:12px; color:var(--fg-muted); flex-wrap:wrap; }
.rail button { display:inline-flex; align-items:center; background:var(--accent-soft); color:var(--accent-ink); padding:5px 8px; border-radius:4px; gap:4px; border:0; font:inherit; cursor:pointer; }
.rail .open-hook { color:var(--fg-muted); background:var(--bg-sunken); }
.rail button:hover { box-shadow:inset 0 0 0 1px var(--accent-line); }
article { display:grid; grid-template-columns:38px minmax(0,1fr); gap:12px; position:relative; padding-top:22px; }
article:not(:last-of-type)::before { content:""; position:absolute; left:18px; top:56px; bottom:-26px; border-left:1px solid var(--border-strong); }
.num { background:var(--bg-sunken); color:var(--accent-ink); width:37px; height:37px; border-radius:50%; display:grid; place-items:center; font:italic 18px Georgia,serif; }
.chosen .num { color:var(--accent-fg); background:var(--accent); }
.event { padding:6px 0 20px; border-bottom:1px solid var(--border); }
.line { flex-wrap:wrap; gap:7px; }
.line span,.caption,small,.empty,.scope span { font-size:12px; color:var(--fg-muted); }
.line .changed { color:var(--accent); }
p { white-space:pre-wrap; line-height:1.85; margin:10px 0; }
.event > p:first-of-type { font:16px/1.9 var(--font-serif); }
.event .hook,.event .pay { font-size:13px; padding:8px 12px; display:block; margin-bottom:0; border-radius:5px; color:var(--warn); background:var(--warn-soft); }
.event .pay { color:var(--accent-ink); background:var(--accent-soft); }
.event b { margin:0 8px 0 4px; }
.event svg { vertical-align:middle; display:inline-block; }
.event details { margin-top:10px; }
.checks { color:var(--warn); font-size:13px; }
.bad { color:var(--danger); }
.round { margin:0 0 26px; }
.round .author { background:var(--accent-soft); color:var(--accent-ink); border-radius:12px 12px 2px 12px; padding:10px 16px; max-width:89%; width:fit-content; margin:0 0 20px auto; }
.round strong { font-size:14px; }
.round small { font-weight:400; }
.welcome { max-width:470px; margin:6vh auto 0; }
.welcome h3 { font:bold 21px/1.5 var(--font-serif); margin-top:10px; }
.welcome p { color:var(--fg-muted); margin-bottom:20px; }
.welcome button { display:grid; align-items:center; grid-template-columns:auto 1fr auto; gap:12px; text-align:left; padding:14px 0; border-top:1px solid var(--border); color:var(--fg-muted); font-size:13px; line-height:1.65; width:100%; }
.welcome strong,.welcome button:hover { color:var(--accent-ink); }
.compose { padding:12px 20px 18px; }
.modes { gap:4px; font-size:13px; margin-bottom:9px; color:var(--fg-muted); }
.modes button,.switcher button { padding:6px 10px; border-radius:5px; }
button[aria-pressed="true"] { background:var(--accent-soft); color:var(--accent-ink); font-weight:bold; }
.inputbox { border-radius:10px; border:1px solid var(--border-strong); overflow:hidden; }
.inputbox:focus-within { border-color:var(--accent); box-shadow:0 0 0 2px var(--accent-soft); }
.inputbox textarea { width:100%; border:0; outline:0; background:none; resize:none; padding:12px 14px 0; font:15px/1.6 var(--font-sans); color:var(--fg); }
.scope { padding:4px 10px 10px; gap:6px; }
.scope select { font:inherit; font-size:13px; color:var(--accent-ink); background:var(--bg-sunken); border:0; border-radius:5px; padding:5px; }
.scope button { padding:7px; }
.switcher { display:none; }
dialog { padding:0; width:min(670px,96vw); max-height:92dvh; color:var(--fg); background:var(--bg-elev); border:1px solid var(--border); border-radius:10px; box-shadow:var(--shadow-lg); }
dialog::backdrop { background:#0a231e66; backdrop-filter:blur(4px); }
dialog .sheet { max-height:calc(90dvh - 156px); display:grid; grid-template-columns:minmax(0,1fr); gap:16px; }
dialog .bar { position:sticky; top:0; background:var(--bg-elev); }
.sheet label { display:grid; gap:7px; font-weight:500; font-size:13px; }
.sheet textarea,.sheet input:not([type=checkbox]) { width:100%; padding:9px 11px; font:14px/1.75 var(--font-sans); color:var(--fg); border:1px solid var(--border-strong); background:var(--bg-elev); border-radius:6px; resize:vertical; }
.sheet fieldset { min-width:0; display:grid; gap:12px; border:1px solid var(--border); border-radius:8px; padding:15px; margin:0; }
.sheet legend { font-weight:bold; padding:0 8px; }
.sheet .agree { display:flex; gap:8px; align-items:center; }
.history { display:grid; gap:5px; text-align:left; overflow-wrap:anywhere; padding:12px; border-radius:6px; background:var(--bg); }
.history b { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.history span { font-size:12px; color:var(--accent); }
.history:hover { background:var(--accent-soft); }
.comparison p { background:var(--bg-sunken); padding:10px 16px; border-radius:5px; }
.comparison p:last-child { background:var(--accent-soft); }
.notice { padding:10px; margin:0 0 10px; overflow-wrap:anywhere; }
@media(max-width:900px) {
  .split { grid-template-columns:minmax(0,1fr); }
  .split.board-tab .discussion,.split.chat-tab .board { display:none; }
  .split.board-tab { border:0; background:none; }
  .switcher { display:flex; gap:6px; margin-bottom:10px; }
  header { padding:14px 0; }
  h1 { font-size:19px; }
  .back { font-size:16px; max-width:45%; }
  .tools .btn { font-size:12px; padding:6px 8px; }
  .pages,.feed,.sheet { padding:14px; }
  .bar,footer { padding:10px 14px; min-height:50px; }
  .compose { padding:10px; }
  .welcome { margin-top:12px; }
}
@media(max-width:550px) {
  .tools { width:100%; }
  .room { padding-bottom:8px; }
  .bar { gap:6px; flex-wrap:wrap; }
  .range span,.num,article::before { display:none; }
  article { grid-template-columns:minmax(0,1fr); padding-top:10px; }
  .modes button { padding-inline:6px; }
  .arc { padding:14px; }
  .scope span { font-size:11px; }
  .inputbox textarea { font-size:16px; }
  .sheet fieldset { padding:10px; }
}
@media(prefers-reduced-motion:no-preference) {
  .spin { animation:spin 1s linear infinite; }
  .round:last-child,dialog[open] { animation:appear .18s ease-out; }
}
@keyframes spin { to { transform:rotate(360deg); } }
@keyframes appear { from { transform:translateY(6px); opacity:.3; } }
</style>
