<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "@/api/client";
import type { ProjectSummary } from "@/api/types";
import { errorText } from "@/utils/errors";
import { fmtDateTime } from "@/utils/datetime";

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

const activeCount = computed(() => projects.value.filter((p) => p.status !== "completed").length);
const segmentCount = computed(() => projects.value.reduce((sum, p) => sum + (p.segment_count || 0), 0));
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
  } catch (err) {
    loadError.value = `项目列表加载失败：${errorText(err)}`;
  } finally {
    loading.value = false;
  }
}

onMounted(refresh);

async function create() {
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
    router.push(`/projects/${p.id}`);
  } catch (err) {
    formError.value = `创建失败：${errorText(err)}`;
  } finally {
    submitting.value = false;
  }
}

function focusCreate() {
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
  deleteErr.value = null;
}

function closeDelete() {
  if (deleteBusy.value) return;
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
    deleteTarget.value = null;
    const tableCount = Object.keys(r.tables || {}).length;
    deleteReceipt.value = `已删除《${r.title}》${tableCount ? `，清理 ${tableCount} 张表` : ""}。`;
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

function formatIndex(index: number) {
  return String(index + 1).padStart(2, "0");
}
</script>

<template>
  <header class="page-head project-head">
    <div>
      <div class="eyebrow">书稿库</div>
      <h1>书稿工作台</h1>
      <p>每一部小说都是一份持续生长的书稿。回到目录，接着上次的段落继续。</p>
    </div>
    <div class="head-actions">
      <router-link class="corpus-link" to="/corpus">参考语料库 →</router-link>
      <button class="btn primary head-action" @click="focusCreate">新建书稿</button>
    </div>
  </header>

  <div class="projects-layout">
    <section class="project-list-card" aria-labelledby="project-list-title">
      <div class="section-heading">
        <div>
          <span class="section-kicker">书稿目录</span>
          <h2 id="project-list-title">全部创作</h2>
        </div>
        <span class="section-count">{{ filteredProjects.length }} / {{ projects.length }} 部</span>
      </div>

      <div v-if="deleteReceipt" class="notice ok delete-receipt" role="status">
        {{ deleteReceipt }}
        <button class="delete-receipt-close" type="button" aria-label="关闭提示" @click="deleteReceipt = null">×</button>
      </div>

      <div v-if="projects.length" class="list-tools">
        <div class="field search-field">
          <label for="project-search">检索目录</label>
          <input id="project-search" v-model="query" class="input" type="search" placeholder="搜索书名、类型或风格" />
        </div>
        <div class="field status-field">
          <label for="project-status">创作状态</label>
          <select id="project-status" v-model="statusFilter" class="input">
            <option value="all">全部状态</option>
            <option value="active">创作中</option>
            <option value="completed">已完成</option>
          </select>
        </div>
      </div>

      <div v-if="loading" class="project-ledger" aria-label="正在加载项目" aria-busy="true">
        <div v-for="i in 4" :key="i" class="project-skeleton">
          <span class="skeleton-line short" />
          <span class="skeleton-line" />
          <span class="skeleton-line medium" />
        </div>
      </div>
      <div v-else-if="loadError" class="state-panel ledger-state" role="alert">
        <span class="state-folio">读取中断</span>
        <strong class="state-title">暂时无法展开书稿目录</strong>
        <span class="state-description">{{ loadError }}</span>
        <div class="state-actions"><button class="btn" @click="refresh">重新加载</button></div>
      </div>
      <div v-else-if="!projects.length" class="state-panel ledger-state">
        <span class="state-folio">第一页</span>
        <strong class="state-title">书稿目录还是空白</strong>
        <span class="state-description">从右侧写下第一部作品的名称，再逐步完善设定与正文。</span>
        <div class="state-actions"><button class="btn primary" @click="focusCreate">新建第一部书稿</button></div>
      </div>
      <div v-else-if="!filteredProjects.length" class="state-panel ledger-state">
        <span class="state-folio">检索完毕</span>
        <strong class="state-title">目录中没有匹配的书稿</strong>
        <span class="state-description">当前检索词或状态筛选没有结果，可清除条件后查看完整目录。</span>
        <div class="state-actions"><button class="btn" @click="resetFilters">清除筛选</button></div>
      </div>
      <div v-else class="project-ledger">
        <article v-for="(p, index) in filteredProjects" :key="p.id" class="project-card" :class="{ featured: index === 0 }">
          <router-link class="project-card-link" :to="`/projects/${p.id}`" :aria-label="`打开书稿 ${p.title}`">
            <span class="project-number">{{ formatIndex(index) }}</span>
            <div class="project-main">
              <div class="project-card-top">
                <span v-if="index === 0" class="lead-label">最近书稿</span>
                <span class="tag" :class="p.status === 'completed' ? 'ok' : 'accent'">{{ p.status === 'completed' ? "已完成" : "创作中" }}</span>
                <time class="project-date" :datetime="p.created_at || undefined">{{ formatDate(p.created_at) }}</time>
              </div>
              <h3 :title="p.title">{{ p.title }}</h3>
              <p v-if="p.premise" class="project-premise" :title="p.premise">{{ p.premise }}</p>
              <p class="project-meta"><span>{{ p.genre || "类型未定" }}</span><span>{{ p.style || "风格未定" }}</span></p>
            </div>
            <div class="project-progress">
              <template v-if="p.segment_count"><strong>{{ p.segment_count }}</strong><span>生成段落</span></template>
              <span v-else class="faint">还没写正文</span>
            </div>
          </router-link>
          <div class="project-card-foot">
            <span class="project-mode">{{ p.mode === "expert" ? "专家构思" : "快速构思" }}</span>
            <div class="project-card-actions">
              <router-link class="assistant-link" :to="`/projects/${p.id}/assistant`">进入助手</router-link>
              <button
                class="project-delete"
                type="button"
                :aria-label="`删除书稿 ${p.title}`"
                @click="openDelete(p)"
              >删除</button>
            </div>
          </div>
        </article>
      </div>
    </section>

    <aside class="project-rail">
      <section class="create-panel" aria-labelledby="create-title">
        <span class="rail-kicker">起笔</span>
        <h2 id="create-title">开一部新书</h2>
        <p>先写下书名。类型、风格与世界观，留到工作台里慢慢展开。</p>
        <form class="create-form" @submit.prevent="create">
          <div class="field">
            <label for="new-title">书稿名称</label>
            <input
              id="new-title"
              ref="titleInput"
              v-model="form.title"
              class="input"
              maxlength="120"
              placeholder="输入书稿名称"
              :disabled="submitting"
              @input="formError = null"
            />
          </div>
          <button class="btn primary" type="submit" :disabled="submitting">
            <span v-if="submitting" class="spinner" aria-hidden="true" />
            {{ submitting ? "正在创建" : "创建并进入工作台" }}
          </button>
        </form>
        <div v-if="formError" class="notice err" role="alert">{{ formError }}</div>
      </section>

      <section class="project-summary" aria-label="项目概览">
        <span class="rail-kicker">本工作区</span>
        <div><span>全部书稿</span><strong>{{ loading && !projects.length ? "统计中" : projects.length }}</strong></div>
        <div><span>正在创作</span><strong>{{ loading && !projects.length ? "统计中" : activeCount }}</strong></div>
        <div><span>已生成段落</span><strong>{{ loading && !projects.length ? "统计中" : segmentCount }}</strong></div>
      </section>
    </aside>
  </div>

  <!-- ===== 删除书稿确认弹层 ===== -->
  <div v-if="deleteTarget" class="delete-mask" @click.self="closeDelete">
    <div class="delete-modal" role="dialog" aria-modal="true" aria-labelledby="delete-title">
      <div class="card-title" id="delete-title">删除书稿</div>
      <p>
        确定删除 <strong>《{{ deleteTarget.title }}》</strong>？
      </p>
      <p class="hint delete-hint">
        正文、草稿、知识图谱、素材与助手会话会一并删除，且没有回收站，删除后无法恢复。
        文风档案库与人物模板库里的公共产物会保留。
      </p>
      <div v-if="deleteErr" class="notice err" style="margin-top: 12px">{{ deleteErr }}</div>
      <div class="row delete-actions">
        <button class="btn ghost" :disabled="deleteBusy" @click="closeDelete">取消</button>
        <button class="btn danger" :disabled="deleteBusy" @click="submitDelete">
          {{ deleteBusy ? "删除中…" : "确认删除" }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.project-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; padding-bottom: 24px; border-bottom: 1px solid var(--border); }
.project-head h1 { font-size: var(--fs-6xl); }
.project-head p { max-width: 58ch; font-size: var(--fs-md); }
.head-action { flex: none; margin-bottom: 4px; }
/* 语料库是全局资源，不再占侧栏入口；书架页头保留一个次级链接。 */
.head-actions { display: flex; align-items: center; gap: 18px; flex: none; }
.corpus-link { font-size: var(--fs-sm); color: var(--fg-muted); white-space: nowrap; }
.corpus-link:hover { color: var(--accent-ink); }
.projects-layout { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 44px; align-items: start; }
.project-list-card { min-width: 0; }
.section-heading { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; padding: 4px 0 14px; border-bottom: 1px solid var(--border-strong); }
.section-kicker, .rail-kicker, .state-folio { display: block; color: var(--accent-ink); font-size: var(--fs-3xs); font-weight: 700; letter-spacing: .16em; text-transform: uppercase; }
.section-heading h2 { margin-top: 4px; font-family: var(--font-display); font-size: var(--fs-3xl); font-weight: 600; }
.section-count { color: var(--fg-muted); font-family: var(--font-mono); font-size: var(--fs-2xs); white-space: nowrap; }
.list-tools { display: flex; align-items: flex-end; gap: 12px; padding: 16px 0; border-bottom: 1px solid var(--border); }
.search-field { flex: 1; }
.status-field { width: 148px; flex: none; }
.project-ledger { min-width: 0; }
.project-card {
  min-width: 0;
  margin: 0 -12px;
  padding: 0 12px;
  border-bottom: 1px solid var(--border);
  border-radius: var(--radius-md);
  transition: background 180ms var(--ease-out-quart), box-shadow 180ms var(--ease-out-quart);
}
.project-card:not(.featured):hover { background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.project-card-link { min-width: 0; display: grid; grid-template-columns: 54px minmax(0, 1fr) 70px; gap: 16px; align-items: center; padding: 16px 0 10px; }
.project-card-link:focus-visible { outline-offset: 3px; }
.project-number { align-self: start; padding-top: 3px; color: var(--fg-faint); font-family: Georgia, serif; font-size: var(--fs-3xl); line-height: 1; font-variant-numeric: tabular-nums; }
.project-main { min-width: 0; }
.project-card-top { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.project-date { margin-left: auto; color: var(--fg-faint); font-size: var(--fs-2xs); white-space: nowrap; }
.project-card h3 { margin-top: 10px; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; line-height: 1.4; overflow-wrap: anywhere; }
/* 故事梗概：只露两行，完整内容靠 title 悬浮查看（卡片高度统一，不因梗概长短参差）。 */
.project-premise { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.7; overflow-wrap: anywhere; }
.project-meta { display: flex; flex-wrap: wrap; gap: 5px 16px; margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); }
.project-meta span + span { position: relative; }
.project-meta span + span::before { content: ""; position: absolute; left: -9px; top: .7em; width: 3px; height: 1px; background: var(--fg-faint); }
.project-progress { display: flex; flex-direction: column; align-items: flex-end; color: var(--fg-muted); }
.project-progress strong { color: var(--fg); font-family: Georgia, serif; font-size: var(--fs-4xl); font-weight: 400; line-height: 1; font-variant-numeric: tabular-nums; }
.project-progress span { margin-top: 6px; font-size: var(--fs-3xs); white-space: nowrap; }
.project-card-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 0 0 14px 70px; font-size: var(--fs-xs); }
.project-mode { color: var(--fg-faint); }
.assistant-link { color: var(--accent-ink); font-weight: 650; }
.assistant-link:hover { text-decoration: underline; text-underline-offset: 3px; }
.project-card-actions { display: flex; align-items: center; gap: 14px; }
.project-delete {
  margin: -4px -6px;
  padding: 4px 6px;
  border: 0;
  background: none;
  color: var(--fg-faint);
  font: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
  transition: color .15s ease;
}
.project-delete:hover { color: var(--danger); text-decoration: underline; text-underline-offset: 3px; }
.project-delete:focus-visible { outline: 2px solid var(--accent-line); outline-offset: 3px; border-radius: 2px; }
.featured .project-delete { color: var(--paper-muted); }
.featured .project-delete:hover { color: var(--paper); }
.delete-receipt { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 16px 0 0; }
.delete-receipt-close { border: 0; background: none; color: inherit; font-size: var(--fs-lg); line-height: 1; cursor: pointer; opacity: .6; }
.delete-receipt-close:hover { opacity: 1; }
.delete-mask { position: fixed; inset: 0; z-index: 100; display: flex; align-items: flex-start; justify-content: center; padding: 12vh 20px 20px; background: rgba(28, 26, 23, .5); }
.delete-modal { width: 100%; max-width: 480px; padding: 24px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-md); }
.delete-modal p { margin: 10px 0 0; font-size: var(--fs-sm); line-height: 1.75; }
.delete-hint { color: var(--fg-muted); }
.delete-actions { justify-content: flex-end; margin-top: var(--gap); }
.btn.danger { border-color: var(--danger); color: var(--danger); }
.btn.danger:hover:not(:disabled) { background: var(--danger-soft); border-color: var(--danger); color: var(--danger); }
.project-card.featured { margin: 18px 0; padding: 0; border: 0; border-left: 3px solid var(--accent); border-radius: var(--radius-lg); background: linear-gradient(145deg, var(--ink) 0%, color-mix(in srgb, var(--ink) 82%, var(--accent) 18%) 100%); color: var(--paper); box-shadow: var(--shadow-md); overflow: hidden; }
.project-card.featured .project-card-link { grid-template-columns: 58px minmax(0, 1fr) 76px; padding: 26px 24px 14px 20px; }
.featured .project-number { color: var(--paper-muted); font-size: var(--fs-5xl); }
.project-card.featured h3 { color: var(--paper); font-size: var(--fs-5xl); line-height: 1.3; }
.featured .project-meta, .featured .project-date, .featured .project-mode, .featured .project-premise { color: var(--paper-muted); }
.featured .project-progress strong { color: var(--paper); font-size: var(--fs-6xl); }
.featured .project-progress span { color: var(--paper-muted); }
.featured .project-card-foot { padding: 0 24px 20px 98px; }
.featured .assistant-link { color: var(--paper); }
.featured .tag { border-color: var(--ink-line); background: transparent; color: var(--paper); }
.lead-label { color: var(--paper-muted); font-size: var(--fs-3xs); font-weight: 700; letter-spacing: .14em; }
.project-rail { display: flex; flex-direction: column; gap: 20px; position: sticky; top: 84px; }
.create-panel { padding: 22px; border: 1px solid var(--border); border-top: 2px solid var(--accent); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.create-panel h2 { margin-top: 7px; font-family: var(--font-display); font-size: var(--fs-4xl); font-weight: 600; }
.create-panel > p { margin: 8px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.75; }
.create-form { display: flex; flex-direction: column; gap: 12px; margin-top: 20px; }
.create-form .btn { width: 100%; }
.create-panel .notice { margin-top: 12px; }
.project-summary { display: flex; flex-direction: column; padding: 18px 20px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.project-summary > div { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding: 13px 0; border-bottom: 1px solid var(--border); }
.project-summary > div:last-child { border-bottom: 0; padding-bottom: 2px; }
.project-summary .rail-kicker { margin-bottom: 4px; }
.project-summary > div span { color: var(--fg-muted); font-size: var(--fs-sm); }
.project-summary strong { font-family: Georgia, serif; font-size: var(--fs-4xl); font-weight: 400; line-height: 1; font-variant-numeric: tabular-nums; }
.ledger-state { margin: 20px 0; box-shadow: none; }
.ledger-state .state-title { margin-top: 4px; font-size: var(--fs-3xl); }
.project-skeleton { display: grid; grid-template-columns: 54px minmax(0, 1fr) 70px; gap: 16px; align-items: center; min-height: 112px; border-bottom: 1px solid var(--border); }
.project-skeleton .short { width: 32px; height: 26px; }
.project-skeleton .medium { width: 48px; justify-self: end; }
@media (max-width: 1120px) {
  .projects-layout { grid-template-columns: minmax(0, 1fr) 268px; gap: 30px; }
  .project-card.featured h3 { font-size: var(--fs-3xl); }
}
@media (max-width: 940px) {
  .projects-layout { grid-template-columns: 1fr; }
  .project-rail { position: static; }
  /* 窄屏时把「开一部新书 + 概览」提到目录前面：否则新建入口要滚过
     全部项目卡片才看得到，首次进入几乎找不到。 */
  .project-rail { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; order: -1; }
}
@media (max-width: 720px) {
  .project-head { align-items: flex-start; flex-direction: column; }
  .project-head h1 { font-size: var(--fs-6xl); }
  .list-tools { align-items: stretch; flex-direction: column; }
  .status-field { width: 100%; }
  .project-rail { grid-template-columns: 1fr; }
  .project-card { margin: 0; padding: 0; }
  .project-card-link, .project-card.featured .project-card-link { grid-template-columns: 42px minmax(0, 1fr); padding-right: 0; }
  .project-progress { display: none; }
  .project-card-foot, .featured .project-card-foot { padding-left: 58px; }
  .project-card.featured .project-card-link { padding-right: 18px; }
}
</style>
