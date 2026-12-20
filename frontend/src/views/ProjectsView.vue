<script setup lang="ts">
import { Search, Plus, LibraryBig, LayoutGrid, List, MessagesSquare, Trash2, X, Ellipsis, ArrowRight, Bookmark, Check, PenLine, Sparkles, BookOpen, Clock3 } from "@lucide/vue";
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "@/api/client";
import type { ProjectSummary } from "@/api/types";
import { errorText } from "@/utils/errors";
import { fmtDateTime } from "@/utils/datetime";
import { bindings, coverKey } from "@/utils/bookBindings";
import { lastProjectId, rememberProject } from "@/utils/lastProject";
import LoadingState from "@/components/LoadingState.vue";

const router = useRouter();
const projects = ref<ProjectSummary[]>([]);
const loading = ref(true);
const loadError = ref<string | null>(null);
const formError = ref<string | null>(null);
const submitting = ref(false);
const query = ref("");
const statusFilter = ref<"all" | "active" | "completed">("all");
const titleInput = ref<HTMLInputElement | null>(null);
const form = reactive({ title: "" });
const creator = ref<HTMLDialogElement>();
const removal = ref<HTMLDialogElement>();
const compact = ref(false);
try { compact.value = localStorage.getItem("bookshelf:layout") === "list"; } catch { /* 本次会话 */ }
function layout(list: boolean) {
  compact.value = list;
  try { localStorage.setItem("bookshelf:layout", list ? "list" : "grid"); } catch { /* 本次会话 */ }
}
const recentProjectId = ref<number | null>(lastProjectId());

const coverDialog = ref<HTMLDialogElement>();
const coverBook = ref<ProjectSummary | null>(null);
const coverChoices = reactive<Record<number, string>>({});
const selectedCover = ref("");
const saveWarning = ref(false);

function coverOf(p: ProjectSummary) {
  return bindings.find(item => item.name === coverChoices[p.id]) ?? bindings[p.id % bindings.length];
}

async function chooseCover(book: ProjectSummary) {
  coverBook.value = book;
  selectedCover.value = coverOf(book).name;
  await nextTick();
  coverDialog.value?.showModal();
}

function saveCover() {
  const book = coverBook.value;
  if (!book) return;
  saveWarning.value = false;
  coverChoices[book.id] = selectedCover.value;
  try {
    localStorage.setItem(coverKey(book), selectedCover.value);
  } catch {
    saveWarning.value = true;
  }
  coverDialog.value?.close();
}

const recent = computed(() => {
  if (statusFilter.value !== "all" || query.value.trim() || loading.value || loadError.value) return;
  return projects.value.find(p => p.id === recentProjectId.value);
});

function progress(book: ProjectSummary) {
  return [book.genre, book.style, book.status === "completed" ? "已完成" : "创作中",
    book.segment_count ? `已写 ${book.segment_count} 段` : "未写正文"].filter(Boolean).join(" · ");
}

const activeCount = computed(() => projects.value.filter((p) => p.status !== "completed").length);
const completedCount = computed(() => projects.value.filter((p) => p.status === "completed").length);
const segmentCount = computed(() => projects.value.reduce((sum, p) => sum + (p.segment_count || 0), 0));
const referencedCount = computed(() => projects.value.filter((p) => (p.reference_novel_ids?.length ?? 0) > 0).length);
const latestProject = computed(() => [...projects.value].sort((a, b) => {
  const left = a.created_at ? Date.parse(a.created_at) : 0;
  const right = b.created_at ? Date.parse(b.created_at) : 0;
  return right - left;
})[0] ?? null);
const filteredProjects = computed(() => {
  const keyword = query.value.trim().toLocaleLowerCase();
  return projects.value.filter((p) => {
    const matchesStatus = statusFilter.value === "all"
      || (statusFilter.value === "completed" ? p.status === "completed" : p.status !== "completed");
    if (!matchesStatus) return false;
    if (!keyword) return true;
    return [p.title, p.genre, p.style].some((value) => value?.toLocaleLowerCase().includes(keyword));
  });
});

async function refresh() {
  loading.value = true;
  loadError.value = null;
  try {
    projects.value = await api.listProjects();
    for (const book of projects.value) {
      try {
        const name = localStorage.getItem(coverKey(book));
        if (name) coverChoices[book.id] = name;
      } catch { /* 本次会话仍可选择封面。 */ }
    }
  } catch (err) {
    loadError.value = `项目列表加载失败：${errorText(err)}`;
  } finally {
    loading.value = false;
  }
}

onMounted(refresh);

async function create(plan = false) {
  if (submitting.value) return;
  const title = form.title.trim();
  if (!title) {
    formError.value = "请输入项目名称。";
    titleInput.value?.focus();
    return;
  }
  submitting.value = true;
  formError.value = null;
  try {
    const p = await api.createProject({ title, mode: "quick", target_length: 5000 });
    form.title = "";
    creator.value?.close();
    rememberProject(p.id);
    router.push(`/projects/${p.id}${plan ? "/story-plan" : ""}`);
  } catch (err) {
    formError.value = `创建失败：${errorText(err)}`;
  } finally {
    submitting.value = false;
  }
}

function focusCreate() {
  creator.value?.showModal();
  titleInput.value?.focus();
}

// ===== 删除书稿（二次确认）=====
// 服务端没有回收站：正文、草稿、图谱、素材、助手会话会一并清掉。
// 所以这里不做「点一下就删」，必须走确认弹层，且弹层里写明不可撤销。
const deleteTarget = ref<ProjectSummary | null>(null);
const deleteBusy = ref(false);
const deleteErr = ref<string | null>(null);
const deleteReceipt = ref<string | null>(null);

function openDelete(p: ProjectSummary) {
  deleteTarget.value = p;
  removal.value?.showModal();
  deleteErr.value = null;
}

function closeDelete() {
  if (deleteBusy.value) return;
  removal.value?.close();
  deleteTarget.value = null;
  deleteErr.value = null;
}

async function submitDelete() {
  const target = deleteTarget.value;
  if (!target || deleteBusy.value) return;
  deleteBusy.value = true;
  deleteErr.value = null;
  try {
    const r = await api.deleteProject(target.id);
    removal.value?.close();
    coverDialog.value?.close();
    try { localStorage.removeItem(coverKey(target)); } catch { /* 偏好无法访问 */ }
    deleteTarget.value = null;
    deleteReceipt.value = `已删除《${r.title}》。`;
    await refresh();
  } catch (err) {
    deleteErr.value = `删除失败：${errorText(err)}`;
  } finally {
    deleteBusy.value = false;
  }
}

function resetFilters() {
  query.value = "";
  statusFilter.value = "all";
}

function formatDate(value: string | null) {
  return fmtDateTime(value, "创建时间未知");
}

function stateLabel(book: ProjectSummary) {
  return book.status === "completed" ? "已完成" : book.segment_count ? "创作中" : "准备中";
}

function stateClass(book: ProjectSummary) {
  return book.status === "completed" ? "done" : book.segment_count ? "active" : "draft";
}

</script>

<template>
  <section class="shelf">
    <header class="shelf-head">
      <div>
        <p class="eyebrow"><Sparkles :size="13" />创作总览</p>
        <h1>我的书架</h1>
        <p class="shelf-lede">从一个想法开始，把正文、角色和世界设定放在同一条创作主线上。</p>
      </div>
      <div class="head-actions">
        <router-link class="corpus btn ghost" to="/corpus"><LibraryBig :size="16" />参考语料</router-link>
        <button class="btn primary" @click="focusCreate"><Plus :size="17" />新建书稿</button>
      </div>
    </header>
    <section v-if="!loading && !loadError && projects.length" class="overview-grid" aria-label="作品概览">
      <article class="overview-card overview-primary">
        <div class="overview-icon"><BookOpen :size="18" /></div>
        <div><span>正在创作</span><strong>{{ activeCount }}</strong><small>{{ completedCount }} 部已完成</small></div>
      </article>
      <article class="overview-card">
        <div class="overview-icon muted-icon"><PenLine :size="18" /></div>
        <div><span>已写段落</span><strong>{{ segmentCount }}</strong><small>来自 {{ projects.length }} 部作品</small></div>
      </article>
      <article class="overview-card">
        <div class="overview-icon muted-icon"><LibraryBig :size="18" /></div>
        <div><span>已接入语料</span><strong>{{ referencedCount }}</strong><small>作品已绑定参考语料</small></div>
      </article>
      <article v-if="latestProject" class="overview-card latest-card">
        <div class="overview-icon muted-icon"><Clock3 :size="18" /></div>
        <div><span>最近创建</span><strong class="latest-title" :title="latestProject.title">{{ latestProject.title }}</strong><small>{{ latestProject.created_at ? formatDate(latestProject.created_at) : "时间未知" }}</small></div>
      </article>
    </section>
    <div v-if="deleteReceipt" class="notice ok" role="status">
      {{ deleteReceipt }} <button aria-label="关闭提示" @click="deleteReceipt = null"><X :size="15" /></button>
    </div>
    <section v-if="recent" class="return-book" aria-label="最近打开的书稿">
      <div class="return-label"><Bookmark :size="15" />最近打开</div>
      <h2 :title="recent.title">{{ recent.title }}</h2>
      <p>{{ progress(recent) }}</p>
      <div class="return-actions">
        <router-link class="btn primary" :to="`/projects/${recent.id}`">
          {{ recent.status === "completed" ? "回看正文" : recent.segment_count ? "继续写作" : "进入写作台" }}
          <ArrowRight :size="16" />
        </router-link>
        <router-link class="btn" :to="`/projects/${recent.id}/assistant`"><MessagesSquare :size="15" />与助手讨论</router-link>
      </div>
    </section>
    <div v-if="saveWarning" class="notice warn" role="status">
      浏览器未能保存封面偏好，刷新后可能恢复原封面。
      <button aria-label="关闭封面提示" @click="saveWarning = false"><X :size="15" /></button>
    </div>
    <div v-if="projects.length" class="tools">
      <div class="filters" role="group" aria-label="创作状态">
        <button v-for="(label,key) in {all:'全部', active:'创作中', completed:'已完成'}" :key="key"
          :aria-pressed="statusFilter === key" @click="statusFilter = key">{{ label }}
          <span>{{ key === 'all' ? projects.length : key === 'active' ? activeCount : projects.length - activeCount }}</span>
        </button>
      </div>
      <label class="search"><Search :size="16" />
        <input id="project-search" v-model="query" type="search" aria-label="搜索书名、类型或风格" placeholder="书名、类型或风格" />
      </label>
      <div class="view">
        <button title="封面视图" aria-label="封面视图" :aria-pressed="!compact" @click="layout(false)"><LayoutGrid :size="17" /></button>
        <button title="列表视图" aria-label="列表视图" :aria-pressed="compact" @click="layout(true)"><List :size="18" /></button>
      </div>
    </div>
    <LoadingState v-if="loading" variant="page" label="正在读取书架" detail="正在同步作品、段落和创作状态" :rows="4" />
    <div v-else-if="loadError" class="empty" role="alert">{{ loadError }}<button class="btn" @click="refresh">重新加载</button></div>
    <div v-else-if="!projects.length" class="first-book">
      <h2>书架上还没有作品</h2>
      <button class="btn primary" @click="focusCreate">新建第一部书稿</button>
    </div>
    <div v-else-if="!filteredProjects.length" class="empty">没有匹配的书稿<button class="btn" @click="resetFilters">清除筛选</button></div>
    <div v-else class="books" :class="{ compact }">
      <article v-for="p in filteredProjects" :key="p.id" class="project-card" :class="`state-${stateClass(p)}`">
        <router-link class="book" :to="`/projects/${p.id}`" :aria-label="`打开书稿 ${p.title}`" :title="p.title">
          <div class="binding" :class="{ light: coverOf(p).paper }" aria-hidden="true">
            <img :src="`/bindings/${coverOf(p).name}.webp`" alt="" loading="lazy" />
            <strong :class="{ long: p.title.length > 7 }">{{ p.title }}</strong>
            <small v-if="p.genre && p.title.length <= 14">{{ p.genre }}</small>
          </div>
          <div class="info">
            <h2>{{ p.title }}</h2>
            <p v-if="compact && p.premise" :title="p.premise">{{ p.premise }}</p>
            <p><span v-if="p.id === recentProjectId" class="recent">最近打开 · </span>{{ stateLabel(p) }} · {{ p.segment_count || 0 }} 段</p>
            <div v-if="!compact" class="card-meta">
              <span v-if="p.genre">{{ p.genre }}</span><span v-if="p.style">{{ p.style }}</span><span v-if="p.reference_novel_ids?.length">已接入语料</span>
            </div>
          </div>
          <time v-if="compact && p.created_at">{{ formatDate(p.created_at) }} 创建</time>
        </router-link>
        <button class="manage" type="button" :aria-label="`管理书稿 ${p.title}`" title="更换封面与管理书稿"
          aria-haspopup="dialog" @click="chooseCover(p)"><Ellipsis :size="19" /></button>
      </article>
    </div>
    <footer v-if="projects.length"><span>{{ filteredProjects.length }} 部作品</span><span>全书架共 {{ segmentCount }} 段</span><span class="footer-next">继续创作时，正文会优先保持在中心位置</span></footer>

    <dialog ref="coverDialog" class="cover-dialog" aria-labelledby="cover-title" @close="coverBook = null">
      <form v-if="coverBook" @submit.prevent="saveCover">
        <div class="dialog-head">
          <h2 id="cover-title">{{ coverBook.title }}</h2>
          <button type="button" aria-label="关闭书稿管理" @click="coverDialog?.close()"><X :size="18" /></button>
        </div>
        <div class="book-links">
          <router-link :to="`/projects/${coverBook.id}`"><PenLine :size="16" />打开写作台</router-link>
          <router-link :to="`/projects/${coverBook.id}/assistant`"><MessagesSquare :size="16" />与助手讨论</router-link>
        </div>
        <fieldset>
          <legend>更换封面 <small>仅在当前浏览器生效</small></legend>
          <div class="swatches">
            <label v-for="binding in bindings" :key="binding.name">
              <input type="radio" name="cover" :value="binding.name" v-model="selectedCover" />
              <img :src="`/bindings/${binding.name}.webp`" alt="" />
              <Check v-if="selectedCover === binding.name" :size="19" aria-hidden="true" />
              {{ binding.label }}
            </label>
          </div>
        </fieldset>
        <div class="row">
          <button class="btn ghost delete" type="button" @click="openDelete(coverBook)"><Trash2 :size="15" />删除书稿</button>
          <button class="btn primary" type="submit">保存封面</button>
        </div>
      </form>
    </dialog>
    <dialog ref="creator" aria-labelledby="create-title" @cancel="submitting && $event.preventDefault()">
      <h2 id="create-title">新建书稿</h2>
      <form @submit.prevent="create()">
        <label for="new-title">书稿名称</label>
        <input id="new-title" ref="titleInput" v-model="form.title" class="input" maxlength="120"
          placeholder="输入书稿名称" :disabled="submitting" @input="formError = null" />
        <div v-if="formError" class="notice err" role="alert">{{ formError }}</div>
        <button type="button" class="plan-start" :disabled="submitting" @click="create(true)">
          <strong>先和助手构思全书 →</strong>
          <span>从一句想法开始，聊人物、结局和贯穿全书的伏笔</span>
        </button>
        <div class="row">
          <button class="btn ghost" type="button" :disabled="submitting" @click="creator?.close()">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting"><span v-if="submitting" class="button-spinner" aria-hidden="true"></span>{{ submitting ? "正在创建" : "创建并进入写作台" }}</button>
        </div>
      </form>
    </dialog>
    <dialog ref="removal" aria-labelledby="delete-title" @cancel="deleteBusy && $event.preventDefault()" @close="closeDelete">
      <h2 id="delete-title">删除《{{ deleteTarget?.title }}》？</h2>
      <p>正文、草稿、知识图谱、素材与助手会话将永久删除，无法恢复。公共文风档案与人物模板会保留。</p>
      <div v-if="deleteErr" class="notice err" role="alert">{{ deleteErr }}</div>
      <div class="row">
        <button class="btn ghost" autofocus :disabled="deleteBusy" @click="closeDelete">取消</button>
        <button class="btn danger" :disabled="deleteBusy" @click="submitDelete"><span v-if="deleteBusy" class="button-spinner" aria-hidden="true"></span>{{ deleteBusy ? "正在删除" : "确认删除" }}</button>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
.plan-start { display:grid; gap:6px; width:100%; margin:16px 0; padding:16px; text-align:left; color:var(--accent-ink); background:var(--accent-soft); border:1px solid var(--accent-line); border-radius:var(--radius); cursor:pointer }
.plan-start:hover { border-color:var(--accent) }
.button-spinner { width: 13px; height: 13px; border: 2px solid currentColor; border-right-color: transparent; border-radius: 50%; animation: button-spin .7s linear infinite; }
@keyframes button-spin { to { transform: rotate(360deg); } }
.plan-start span { font-size:13px; line-height:1.6 }
.shelf { max-width: 1240px; margin: 6px auto; }
header, .tools, .filters, .view, .corpus, .search, .return-label, .return-actions, .book-links, .dialog-head, .book-links a {
  display: flex; align-items: center; gap: 12px;
}
.shelf-head { justify-content: space-between; align-items: flex-end; gap: 30px; padding: 12px 0 26px; border-bottom: 1px solid var(--border); }
.shelf-head h1 { margin-top: 4px; font: bold clamp(32px, 5vw, 48px)/1.1 var(--font-display); letter-spacing: -.035em; }
.eyebrow { display: flex; align-items: center; gap: 6px; margin: 0; color: var(--accent-ink); font-size: 11px; font-weight: 750; letter-spacing: .15em; text-transform: uppercase; }
.shelf-lede { max-width: 520px; margin: 10px 0 0; color: var(--fg-muted); font-size: 14px; }
.head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.head-actions .corpus { margin: 0; }
.overview-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 22px 0 28px; }
.overview-card { display: flex; align-items: center; gap: 12px; min-width: 0; padding: 15px 16px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.overview-card > div:last-child { min-width: 0; }
.overview-card span, .overview-card small { display: block; color: var(--fg-muted); font-size: 11px; }
.overview-card strong { display: block; margin-top: 2px; color: var(--fg); font: 650 25px/1.2 var(--font-display); }
.overview-card small { margin-top: 3px; color: var(--fg-faint); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.overview-icon { display: grid; place-items: center; width: 34px; height: 34px; flex: none; border-radius: 10px; color: var(--accent-ink); background: var(--accent-soft); }
.muted-icon { color: var(--fg-muted); background: var(--bg-sunken); }
.latest-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 17px !important; }
.corpus { gap: 6px; font-size: 14px; color: var(--fg-muted); margin-right: 10px; }
.corpus:hover, .book-links a:hover { color: var(--accent); }
button:not(.btn) {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  border: 0; background: transparent; cursor: pointer; color: var(--fg-muted);
  padding: 8px; border-radius: 5px; font: inherit;
}
.return-book, .first-book {
  background: #ecefe6 url("/bindings/lake.webp") no-repeat center right / cover;
  color: #143a32; margin: 26px 0; padding: 24px 32px; border-radius: 8px; overflow: hidden;
}
.return-label { font-size: 13px; color: #30574c; gap: 6px; }
.return-book h2 { font: 700 27px/1.4 var(--font-display); margin: 8px 0 2px; }
.return-book h2, .return-book p { max-width: 49%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.return-book p { font-size: 13px; color: #435c55; margin: 0; }
.return-actions { margin-top: 17px; }
.return-actions .btn:not(.primary) { border-color: #bacdc3; color: #153b35; background: #ffffff8c; }
.return-actions .btn:not(.primary):hover { background: white; }
.tools { margin: 0 0 24px; padding: 12px 0 10px; border-bottom: 1px solid var(--border); }
.filters { margin-right: auto; gap: 24px; }
.filters button { padding-inline: 0; position: relative; }
.filters span { color: var(--fg-faint); font-size: 12px; }
.filters button[aria-pressed=true] { color: var(--accent); font-weight: 650; }
.filters [aria-pressed=true]::after { content: ""; position: absolute; inset: auto 0 -11px; height: 2px; background: var(--accent); }
.view { gap: 2px; }
.view button[aria-pressed=true], .view button:hover, .manage:hover, .dialog-head button:hover { background: var(--bg-sunken); color: var(--accent); }
.search { gap: 7px; padding: 7px 10px; background: var(--bg-elev); border: 1px solid var(--border); border-radius: 6px; color: var(--fg-muted); }
.search:focus-within { border-color: var(--accent); }
.search input { width: 195px; background: transparent; color: var(--fg); outline: none; border: 0; }
.books { display: grid; gap: 34px clamp(24px, 3.6vw, 56px); grid-template-columns: repeat(auto-fill, minmax(178px, 1fr)); }
.project-card, .book, .info { min-width: 0; position: relative; }
.book { display: block; color: var(--fg); text-decoration: none; }
.binding {
  container-type: inline-size; position: relative; overflow: hidden;
  background: #2b4146; color: #fffaeb; aspect-ratio: 420/576; border-radius: 3px 5px 5px 3px;
  box-shadow: 0 1px 2px #0003, 1px 9px 16px -8px #172c2a66;
}
.binding::after {
  content: ""; position: absolute; inset: 0;
  background: linear-gradient(90deg,#0005, #fff1 1.5%,#0002 3.7%, transparent 6%), linear-gradient(180deg,#12191e25,transparent 47%);
  box-shadow: inset 0 0 0 1px #1111;
}
.binding.light { background: #efe4c9; color: #182e2a; }
.binding.light::after { background: linear-gradient(90deg,#0003, #fff1 1.5%,#0002 3.7%, transparent 6%); }
.binding img { position: absolute; width: 100%; height: 100%; inset: 0; }
.binding strong, .binding small {
  position: relative; z-index: 1; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2;
  overflow: hidden; overflow-wrap: anywhere; margin: 13% 8% 0 12%;
  font: bold 10.5cqw/1.38 var(--font-display); text-shadow: 0 1px 4px #0004;
}
.binding.light :is(strong,small) { text-shadow: none; }
.binding strong.long { font-size: 8.4cqw; -webkit-line-clamp: 3; }
.binding small { margin-top: 5%; font: 5.7cqw var(--font-sans); letter-spacing: .18em; -webkit-line-clamp: 1; }
.info { margin-top: 14px; }
.info h2 { margin-right: 37px; font-size: 16px; }
.info h2, .info p { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.info p, time, footer { color: var(--fg-muted); font-size: 12px; margin: 5px 0 0; }
.card-meta { display: flex; gap: 6px; margin-top: 9px; overflow: hidden; }
.card-meta span { padding: 3px 7px; border-radius: 99px; color: var(--fg-muted); background: var(--bg-sunken); font-size: 10px; white-space: nowrap; }
.state-done .binding { filter: saturate(.72); }
.recent { color: var(--accent); }
.project-card .manage { position: absolute; bottom: 17px; right: -5px; min-width: 38px; height: 36px; padding: 0; }
.danger, .cover-dialog .delete { color: var(--danger); }
.compact { display: block; }
.compact article, .compact .book { display: flex; align-items: center; gap: 20px; }
.compact article { padding: 13px 0; border-bottom: 1px solid var(--border); }
.compact .book { flex: 1; }
.compact .binding { width: 52px; flex: none; }
.compact .info { flex: 1; margin: 0; }
.compact .info h2 { margin-right: 0; }
.compact .manage { position: static; }
footer { display: flex; gap: 16px; align-items: center; margin-top: 38px; }
footer .footer-next { margin-left: auto; color: var(--fg-faint); }
dialog { background: var(--bg-elev); color: var(--fg); border: 1px solid var(--border); border-radius: 8px; width: min(440px, 92%); padding: 26px; box-shadow: var(--shadow-lg); }
dialog::backdrop { background: #071e1a66; }
dialog h2 { margin-bottom: 20px; font-size: 19px; }
dialog .row { margin-top: 22px; justify-content: end; align-items: center; }
dialog .input { margin-top: 6px; }
.cover-dialog { width: min(600px,94%); }
.dialog-head { justify-content: space-between; }
.dialog-head h2 { margin: 0; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.book-links { gap: 20px; margin: 12px 0 20px; font-size: 13px; color: var(--fg-muted); }
.book-links a { gap: 7px; padding-block: 6px; }
fieldset { margin: 0; padding: 0; border: none; min-width: 0; }
legend { border-top: 1px solid var(--border); width: 100%; padding: 20px 0 12px; font-weight: 600; }
legend small { margin-left: 6px; font-weight: 400; color: var(--fg-muted); }
.swatches { display: grid; grid-template-columns: repeat(6,minmax(0,1fr)); gap: 12px; }
.swatches label { position: relative; cursor: pointer; display: grid; gap: 5px; text-align: center; font-size: 12px; color: var(--fg-muted); }
.swatches input { position: absolute; inset: 0; margin: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.swatches img { width: 100%; aspect-ratio: 420/576; border-radius: 3px; }
.swatches input:checked + img { outline: 2px solid var(--accent); outline-offset: 2px; }
.swatches input:focus-visible + img { outline: 2px dashed var(--fg); outline-offset: 3px; }
.swatches svg { position: absolute; right: 4px; top: 4px; color: var(--accent-fg); background: var(--accent); border-radius: 50%; padding: 2px; stroke-width: 2.5; }
.cover-dialog .delete { margin-right: auto; padding-inline: 4px; }
.empty { display: grid; justify-items: center; gap: 20px; padding: 14vh 0; color: var(--fg-muted); }
.first-book { padding-block: clamp(40px,10vh,110px); }
.first-book h2 { font: bold 25px var(--font-display); margin-bottom: 24px; }
html[data-theme="ink"] .shelf .return-book, html[data-theme="ink"] .shelf .first-book {
  background-color: #1b2421; background-image: linear-gradient(90deg,#192421 15%,#192421dd 40%,#19242155), url("/bindings/lake.webp"); color: #f3f5f1;
}
html[data-theme="ink"] .shelf :is(.return-label,.return-book p) { color: #cfdbd0; }
@media (prefers-reduced-motion:no-preference) {
  .binding { transition: transform .22s ease, box-shadow .22s ease; }
  .book:hover .binding { transform: translateY(-4px); box-shadow: 0 1px 3px #0004, 2px 13px 22px -8px #172c2a66; }
  dialog[open] { animation: reveal .18s ease-out; }
}
@keyframes reveal { from { transform: translateY(10px); opacity: 0; } }
@media(max-width: 840px) {
  .overview-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .return-book, .first-book {
    background-image: linear-gradient(90deg,#ecefe6 16%,#ecefe6d9 47%,transparent 82%),url("/bindings/lake.webp");
    background-position: 0 0, 90% center;
    padding-inline: 22px;
  }
  .return-book h2, .return-book p { max-width: 65%; }
}
@media(max-width: 720px) {
  .shelf { margin: 0 auto; }
  .shelf-head { align-items: flex-start; flex-direction: column; padding-bottom: 18px; }
  .head-actions { width: 100%; justify-content: flex-start; }
  .overview-grid { gap: 8px; margin-block: 16px 20px; }
  .overview-card { padding: 12px; }
  .overview-icon { width: 30px; height: 30px; }
  .overview-card strong { font-size: 22px; }
  header { gap: 8px; }
  h1 { font-size: 22px; }
  .corpus { margin: 0; font-size: 13px; }
  .corpus svg { display: none; }
  .return-book, .first-book { padding: 18px; margin-top: 18px; background-size: cover, auto 100%; background-position: 0 0, 85% center; }
  .return-book h2 { font-size: 23px; }
  .return-book p { text-shadow: 0 0 2px var(--bg); max-width: 78%; }
  .view button, .dialog-head button, .corpus, .book-links a, .filters button { min-height: 42px; }
  .view button { min-width: 42px; }
  .search { min-height: 42px; }
  .return-book h2, .return-book p { max-width: 85%; }
  .return-actions { gap: 8px; }
  .return-actions .btn { padding-inline: 10px; }
  .tools { flex-wrap: wrap; margin: 18px 0 22px; }
  .filters { order: 3; width: 100%; }
  .search { flex: 1; min-width: 0; }
  .search input { width: 100%; min-width: 0; }
  .books { grid-template-columns: repeat(2,minmax(0,1fr)); gap: 26px 18px; }
  .compact .book, .compact article { gap: 10px; }
  .compact time { display: none; }
  .project-card .manage { min-width: 44px; height: 44px; bottom: 6px; right: -6px; }
  .info { margin-top: 13px; }
  .books:not(.compact) .info { padding-right: 39px; }
  .books:not(.compact) .recent { display: none; }
  .info h2 { margin-right: 0; }
  .info p { font-size: 12px; }
  .swatches { gap: 12px; grid-template-columns: repeat(4,minmax(0,1fr)); }
  .cover-dialog { padding: 16px; }
  .first-book h2 { font-size: 20px; }
}
@media(min-width: 565px) and (max-width: 720px) {
  .books { grid-template-columns: repeat(3,minmax(0,1fr)); }
}
@media(max-width: 360px) {
  .overview-grid { grid-template-columns: 1fr; }
  .return-actions .btn svg { display: none; }
  .return-book h2 { max-width: 100%; }
  header .btn { padding-inline: 8px; }
}
</style>
