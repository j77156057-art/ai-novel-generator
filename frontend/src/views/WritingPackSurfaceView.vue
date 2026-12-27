<script setup lang="ts">
/**
 * 写作包只读页面：章节视图 / 设定面板。
 *
 * 把创作工坊里启用的 WritingPack 运行视图从「工坊 tabs」提升为写作台的一等只读页面：
 * - `/projects/:id/chapter-view`：按已启用的 chapter_view 包渲染真实章纲/草稿/正文字数与进度；
 * - `/projects/:id/setting-panel`：按已启用的 setting_panel 包渲染真实剧情圣经/关系/伏笔/启用设定卡。
 *
 * 只读：数据只来自 GET `/projects/:id/writing-packs/runtime`；不写库、不改提示词、不替换既有编辑入口。
 * 未启用任何同类写作包时显示空态与去工坊启用的入口，旧页面行为完全不变。
 */
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  ArrowLeft, BookOpen, CircleAlert, CircleCheck, Feather, List, LoaderCircle,
  RefreshCw, Sparkles,
} from "@lucide/vue";
import { api } from "@/api/client";
import type {
  WritingPackChapterViewPreview, WritingPackPreview, WritingPackRuntime,
  WritingPackSettingPanelPreview, WritingPackSurface,
} from "@/api/writingPacks";
import ProjectNav from "@/components/ProjectNav.vue";
import WritingPackRenderer from "@/components/WritingPackRenderer.vue";
import { errorText } from "@/utils/errors";

const props = defineProps<{ surface: WritingPackSurface }>();

interface SurfaceInfo {
  title: string;
  kicker: string;
  lead: string;
  badge: string;
  emptyTitle: string;
  emptyBody: string;
  readonlyNote: string;
  editorLabel: string;
  editorTo: string;
  editorHint: string;
}

const INFOS: Record<WritingPackSurface, SurfaceInfo> = {
  workflow: {
    title: "写作工作流", kicker: "写作工作流", badge: "只读清单",
    lead: "写作工作流清单在助手右栏与写作面板中展示。",
    emptyTitle: "还没有启用写作工作流", emptyBody: "", readonlyNote: "",
    editorLabel: "打开助手", editorTo: "/assistant", editorHint: "",
  },
  chapter_view: {
    title: "章节视图",
    kicker: "章节视图",
    lead: "把当前作品的章纲、进度与正文字数排成一张只读章节表：看得见哪章已列章纲、哪章已写正文、字数走到哪里。列由创作工坊里启用的章节视图写作包声明，数据只读当前作品，不改章纲、草稿或正文。",
    badge: "只读视图",
    emptyTitle: "还没有为当前作品启用章节视图写作包",
    emptyBody: "到创作工坊启用内置「悬疑章板」，或先用一句需求生成自己的章节视图写作包。启用后这里会用真实的章纲 / 草稿 / 正文计算进度与字数；未启用时写作台与章纲编辑保持原样。",
    readonlyNote: "章节表由已启用的章节视图写作包声明列，由当前作品的章纲、草稿与已生成正文计算；不修改任何正文、章纲或草稿。",
    editorLabel: "打开章纲编辑",
    editorTo: "/outline",
    editorHint: "需要修改章纲？去章纲页（写作包不写章纲）",
  },
  setting_panel: {
    title: "设定面板",
    kicker: "设定面板",
    lead: "把当前作品的剧情圣经、人物欲望与动机、关系、待回收伏笔和启用中的设定卡，排成一块块只读设定面板。分组与版式由创作工坊里启用的设定面板写作包声明，只展示已有数据，不回写任何设定。",
    badge: "只读设定",
    emptyTitle: "还没有为当前作品启用设定面板写作包",
    emptyBody: "到创作工坊启用内置「人物动机板」，或先用一句需求生成自己的设定面板写作包。启用后这里会读取真实的剧情圣经、关系、伏笔与启用中的设定卡；未启用时项目设置与素材库保持原样。",
    readonlyNote: "设定面板只展示已有剧情圣经、启用中的设定卡与项目信息；不改设定、不启用/停用设定卡，也不写数据库。",
    editorLabel: "打开素材库",
    editorTo: "/materials",
    editorHint: "需要修改设定？去素材库或项目设置（写作包不写设定）",
  },
};

const info = computed<SurfaceInfo>(() => INFOS[props.surface] ?? INFOS.chapter_view);
const route = useRoute();
const pid = computed(() => Number(route.params.id));

const runtime = ref<WritingPackRuntime | null>(null);
const loading = ref(true);
const error = ref("");

const packs = computed<WritingPackPreview[]>(() => {
  const rt = runtime.value;
  if (!rt) return [];
  if (props.surface === "chapter_view") return rt.chapter_views as WritingPackChapterViewPreview[];
  if (props.surface === "setting_panel") return rt.setting_panels as WritingPackSettingPanelPreview[];
  return rt.workflow as WritingPackPreview[];
});
const summary = computed(() => runtime.value?.context_summary ?? null);
const projectTitle = computed(() => runtime.value?.project_title || "当前作品");
const otherSurface = computed<{ label: string; to: string; count: number } | null>(() => {
  const rt = runtime.value;
  if (!rt) return null;
  if (props.surface === "chapter_view" && rt.setting_panels.length) {
    return { label: "设定面板", to: `/projects/${pid.value}/setting-panel`, count: rt.setting_panels.length };
  }
  if (props.surface === "setting_panel" && rt.chapter_views.length) {
    return { label: "章节视图", to: `/projects/${pid.value}/chapter-view`, count: rt.chapter_views.length };
  }
  return null;
});
const workshopPath = computed(() => `/projects/${pid.value}/writing-workshop`);

async function load(silent = false): Promise<void> {
  if (!silent) loading.value = true;
  error.value = "";
  try {
    runtime.value = await api.writingPackRuntime(pid.value);
  } catch (err) {
    error.value = errorText(err);
  } finally {
    loading.value = false;
  }
}

watch(pid, () => { void load(); });
onMounted(() => { void load(); });
</script>

<template>
  <div class="wps-page" :data-surface="props.surface" data-testid="wps-page">
    <ProjectNav :project-id="pid" />

    <header class="wps-hero">
      <div class="wps-hero-copy">
        <div class="wps-eyebrow"><span class="wps-dot"></span>写作分区 · {{ info.kicker }}</div>
        <div class="wps-title-row">
          <span class="wps-mark" aria-hidden="true"><List v-if="props.surface === 'chapter_view'" :size="18" /><BookOpen v-else :size="18" /></span>
          <h1>{{ info.title }}</h1>
          <span class="wps-schema">WritingPack v1 · {{ info.badge }}</span>
        </div>
        <p class="wps-lead">{{ info.lead }}</p>
        <div class="wps-flow" aria-label="章节视图与设定面板说明">
          <span><Sparkles :size="13" />由创作工坊启用写作包</span>
          <span><CircleCheck :size="13" />真实作品数据只读计算</span>
          <span><Feather :size="13" />不写库、不改提示词</span>
        </div>
      </div>
      <div class="wps-hero-side">
        <router-link class="btn" :to="`/projects/${pid}`"><ArrowLeft :size="15" /> 返回写作台</router-link>
        <router-link class="btn primary" :to="workshopPath" data-testid="wps-workshop-link"><Sparkles :size="15" /> 创作工坊</router-link>
      </div>
    </header>

    <div v-if="error" class="wps-alert bad" role="alert" data-testid="wps-error">
      <CircleAlert :size="16" />
      <span>读取写作包运行视图失败：{{ error }}</span>
      <button class="btn ghost" type="button" data-testid="wps-retry" @click="load()">重试</button>
    </div>

    <div v-if="loading && !runtime" class="wps-loading" role="status" data-testid="wps-loading">
      <LoaderCircle :size="18" class="wps-spin" /> 正在读取当前作品与已启用写作包…
    </div>

    <template v-else-if="runtime">
      <div class="wps-summarybar">
        <span class="wps-summary-main"><BookOpen :size="14" /> 当前作品 <strong>{{ projectTitle }}</strong></span>
        <span v-if="summary" class="wps-summary-facts">
          章纲 {{ summary.outline_chapters }} 章 · 已写正文 {{ summary.written_chapters }} 章 · 角色 {{ summary.characters }} · 伏笔 {{ summary.foreshadowing }} · 设定卡 {{ summary.story_cards }}
        </span>
        <span class="wps-summary-active">
          本页已启用 <strong data-testid="wps-active-count">{{ packs.length }}</strong> 个{{ props.surface === "chapter_view" ? "章节视图" : "设定面板" }}包
          <template v-if="otherSurface"> · <router-link class="wps-cross-link" :to="otherSurface.to" data-testid="wps-cross-link">查看{{ otherSurface.label }}（{{ otherSurface.count }}）</router-link></template>
        </span>
        <button class="btn ghost wps-refresh" type="button" :disabled="loading" title="刷新只读运行视图" data-testid="wps-refresh" @click="load(true)">
          <RefreshCw :size="13" :class="{ 'wps-spin': loading }" /> 刷新
        </button>
      </div>

      <div v-if="error" class="wps-alert bad" role="alert" data-testid="wps-error">
        <CircleAlert :size="16" /><span>刷新失败：{{ error }}</span>
        <button class="btn ghost" type="button" @click="load()">重试</button>
      </div>

      <section v-if="!packs.length" class="card wps-empty" data-testid="wps-empty">
        <span class="wps-mark big" aria-hidden="true"><BookOpen :size="22" /></span>
        <div class="wps-empty-copy">
          <div class="wps-kicker">尚未启用 · 页面保持只读空态</div>
          <h2>{{ info.emptyTitle }}</h2>
          <p>{{ info.emptyBody }}</p>
          <ol class="wps-steps">
            <li><strong>去创作工坊</strong>：选内置模板或写一句需求生成{{ props.surface === "chapter_view" ? "章节视图" : "设定面板" }}写作包，并校验预览。</li>
            <li><strong>按本作品启用</strong>：启用后，当前作品的真实{{ props.surface === "chapter_view" ? "章纲 / 草稿 / 正文" : "剧情圣经 / 伏笔 / 设定卡" }}才会出现在这里。</li>
            <li><strong>只读对照</strong>：本页不提供编辑；需要改内容请去{{ info.editorLabel.replace("打开", "") }}。</li>
          </ol>
          <div class="wps-empty-actions">
            <router-link class="btn primary" :to="workshopPath" data-testid="wps-go-workshop"><Sparkles :size="15" /> 去创作工坊启用写作包</router-link>
            <router-link class="btn ghost" :to="`/projects/${pid}${info.editorTo}`" :title="info.editorHint">{{ info.editorLabel }}</router-link>
          </div>
        </div>
      </section>

      <template v-else>
        <div class="wps-list" :data-testid="`wps-list-${props.surface}`">
          <article
            v-for="pack in packs" :key="`${pack.pack_id}-${pack.revision}`"
            class="card wps-card" :data-testid="`wps-card-${props.surface}`"
          >
            <WritingPackRenderer :preview="pack" show-pack-meta />
          </article>
        </div>
        <div class="wps-footrow">
          <p class="wps-note">
            <strong>只读边界：</strong>{{ info.readonlyNote }} 修改列 / 分组或停用写作包，请到
            <router-link :to="workshopPath">创作工坊</router-link>；停用后本页立即回到空态，既有写作台、{{ props.surface === "chapter_view" ? "章纲与正文" : "设定与素材库" }}不受影响。
          </p>
          <router-link class="btn ghost wps-editor-link" :to="`/projects/${pid}${info.editorTo}`" :title="info.editorHint">{{ info.editorLabel }} →</router-link>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
.wps-page { --wps-accent: #166953; --wps-red: #a13030; min-width: 0; }
.wps-hero { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; margin-bottom: 12px; }
.wps-hero-copy { min-width: 0; }
.wps-eyebrow { display: inline-flex; align-items: center; gap: 7px; color: var(--accent-ink); font-size: var(--fs-2xs); font-weight: 700; line-height: 1.4; letter-spacing: .13em; text-transform: uppercase; }
.wps-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.wps-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 3px; }
.wps-mark { display: inline-grid; place-items: center; width: 34px; height: 34px; flex: none; border: 1px solid var(--accent-line); border-radius: 10px; background: var(--accent-soft); color: var(--accent-ink); }
.wps-mark.big { width: 44px; height: 44px; border-radius: 12px; }
.wps-hero h1 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-5xl); font-weight: 600; line-height: 1.15; letter-spacing: -.02em; }
.wps-schema { padding: 3px 9px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-family: var(--font-mono); font-size: 10px; line-height: 1.6; }
.wps-lead { max-width: 92ch; margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.68; }
.wps-flow { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.wps-flow span { display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.6; }
.wps-hero-side { display: flex; flex: none; flex-wrap: wrap; gap: 8px; padding-bottom: 2px; }
.wps-hero-side .btn { white-space: nowrap; }

.wps-alert { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; padding: 9px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg); font-size: var(--fs-xs); line-height: 1.65; }
.wps-alert > svg { flex: none; margin-top: 2px; }
.wps-alert > span { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; }
.wps-alert.bad { border-color: color-mix(in srgb, var(--wps-red) 38%, var(--border)); background: color-mix(in srgb, var(--wps-red) 7%, var(--bg-elev)); color: var(--wps-red); }
.wps-alert .btn { margin-left: auto; }
.wps-loading { display: flex; align-items: center; gap: 8px; padding: 28px 8px; color: var(--fg-muted); font-size: var(--fs-sm); }
@keyframes wps-rot { to { transform: rotate(360deg); } }
.wps-spin { animation: wps-rot 1.1s linear infinite; }

.wps-summarybar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; margin-bottom: 11px; padding: 8px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.wps-summary-main { display: inline-flex; align-items: center; gap: 5px; color: var(--fg); }
.wps-summary-facts { color: var(--fg-muted); }
.wps-summary-active { margin-left: auto; color: var(--fg-muted); }
.wps-summary-active strong { color: var(--accent-ink); font-family: var(--font-mono); }
.wps-cross-link { color: var(--accent-ink); font-weight: 600; text-decoration: none; }
.wps-cross-link:hover { text-decoration: underline; }
.wps-refresh { padding: 4px 8px !important; margin-left: 2px; white-space: nowrap; }

.wps-empty { display: flex; align-items: flex-start; gap: 14px; padding: 22px 20px; }
.wps-empty-copy { min-width: 0; }
.wps-kicker { color: var(--fg-faint); font-size: 10px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
.wps-empty h2 { margin: 3px 0 5px; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; line-height: 1.35; }
.wps-empty p { margin: 0; max-width: 78ch; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.7; }
.wps-steps { margin: 10px 0 0; padding-left: 20px; display: flex; flex-direction: column; gap: 4px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.wps-steps strong { color: var(--fg); }
.wps-empty-actions { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 12px; }
.wps-empty-actions .btn { white-space: nowrap; }

.wps-list { display: flex; flex-direction: column; gap: 12px; }
.wps-card { padding: 16px; border-radius: var(--radius-md, 12px); min-width: 0; }
.wps-footrow { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin-top: 11px; }
.wps-note { flex: 1 1 420px; margin: 0; padding: 8px 11px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.65; }
.wps-note strong { color: var(--fg); }
.wps-note a { color: var(--accent-ink); font-weight: 600; text-decoration: none; }
.wps-note a:hover { text-decoration: underline; }
.wps-editor-link { white-space: nowrap; }

@media (max-width: 900px) {
  .wps-hero { align-items: flex-start; flex-direction: column; gap: 9px; }
  .wps-hero h1 { font-size: var(--fs-4xl); }
  .wps-hero-side { width: 100%; }
  .wps-hero-side .btn { flex: 1 1 auto; justify-content: center; }
  .wps-summary-active { margin-left: 0; }
}
@media (max-width: 560px) {
  .wps-empty { flex-direction: column; padding: 15px 13px; gap: 9px; }
  .wps-card { padding: 12px; }
  .wps-summarybar { font-size: 11px; }
  .wps-empty-actions .btn { flex: 1 1 100%; justify-content: center; }
  .wps-footrow { align-items: flex-start; }
  .wps-editor-link { white-space: normal; }
}
</style>
