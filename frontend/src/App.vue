<script setup lang="ts">
import { Feather, Library, PenLine, MessagesSquare, Gamepad2, ChevronLeft, Moon, Sun, Activity, Coins, FlaskConical } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "@/api/client";
import type { ProjectSummary } from "@/api/types";
import { lastProjectId, rememberProject } from "@/utils/lastProject";
import { useAppTheme } from "./theme";
import EnsembleConsent from "@/components/EnsembleConsent.vue";

const route = useRoute();
const router = useRouter();
const { theme, toggleInkTheme } = useAppTheme();

// 只缓存「重」的工作台页面：项目工作台、助手工作台、知识图谱、章纲。
// 列表页 / 设置页不缓存，保证新建项目、改配置后回来一定是新数据。
const cachedViews = [
  "ProjectWorkspace",
  "AssistantWorkspace",
  "KgWorkspace",
  "ChapterOutlineView",
];

const assistantTo = computed(() => {
  const id = route.params.id;
  if (typeof id === "string" && /^\d+$/.test(id)) return `/projects/${id}/assistant`;
  // 列表页 / 设置页没有项目 id：优先回「最后打开的作品」，别落到自动挑选的
  // 那一本（记忆、会话都是按项目隔离的，落错项目看起来就像数据丢了）。
  // 项目列表已加载时顺手校验存在性，避免作品被删后点进空页。
  const last = lastProjectId();
  if (
    last &&
    (projects.value.length === 0 || projects.value.some((p) => p.id === last))
  ) {
    return `/projects/${last}/assistant`;
  }
  return "/assistant";
});

/**
 * 「写作」入口：与助手同一条回落链，只是终点换成正文字面页。
 *
 * 无项目时回 `/projects`（书架）而不是猜一本：写作页必须落在真实存在的
 * 书上，猜错比停在书架更糟。
 */
const workspaceTo = computed(() => {
  const id = route.params.id;
  if (typeof id === "string" && /^\d+$/.test(id)) return `/projects/${id}`;
  const last = lastProjectId();
  if (
    last &&
    (projects.value.length === 0 || projects.value.some((p) => p.id === last))
  ) {
    return `/projects/${last}`;
  }
  return "/projects";
});

const playTo = computed(() => {
  const id = route.params.id;
  if (typeof id === "string" && /^\d+$/.test(id)) return `/projects/${id}/play`;
  const last = lastProjectId();
  if (last && (projects.value.length === 0 || projects.value.some((p) => p.id === last))) {
    return `/projects/${last}/play`;
  }
  return "/projects";
});

/**
 * 全局导航只放书架、写作、文游、助手。诊断和主题属于全局工具。
 *
 * 章纲 / 知识图谱 / 素材包 / 项目资产等页面不再出现在导航里：
 * - 写作页「⋯ 更多」保留过渡期入口（隐藏页仍可直达）；
 * - 长期由助手对话按需调起，作者不需要记页面在哪。
 * 模型设置收进助手页齿轮，参考语料库收进书架页页头。
 */

// 任何项目级页面打开过，就记下来（工作台 / 助手 / 图谱 / 章纲都带 :id）。
watch(
  () => route.params.id,
  (id) => {
    if (typeof id === "string" && /^\d+$/.test(id)) rememberProject(Number(id));
  },
  { immediate: true },
);

const links = computed(() => [
  { label: "书架", to: "/projects", icon: Library },
  { label: "写作", to: workspaceTo.value, icon: PenLine },
  { label: "文游", to: playTo.value, icon: Gamepad2 },
  { label: "助手", to: assistantTo.value, icon: MessagesSquare },
]);
const active = computed(() => route.path === "/diagnostics" ? "诊断" : route.path === "/usage" ? "成本" : route.path === "/eval" ? "评测" : route.path.endsWith("/assistant") ? "助手" : (route.path.endsWith("/play") || route.path.includes("/play/") || route.path.endsWith("/theatre") || route.path.includes("/pack-play/") || route.path.endsWith("/workshop") || route.path.endsWith("/engine-workshop")) ? "文游" : route.params.id ? "写作" : "书架");
// ---- 返回上一页 ----
//
// 为什么要有：三页形态下隐藏页（章纲 / 图谱 / 素材 / 资产…）仍可直达，
// 作者点进去以后没有任何「回去」的入口，只能再去找侧栏或重新选书。
//
// 两种落点：
// - 站内有历史 → `router.back()`，回到真正的上一页；
// - 直接打开链接 / 刷新后没有历史 → 回本项目的写作页（不在项目内就回书架），
//   绝不留在原地让按钮看起来没反应。
const hasBackHistory = ref(false);

/** 书架是首页，没有上一页时不显示返回按钮。 */
const showBack = computed(() => route.path !== "/projects" || hasBackHistory.value);

const backFallback = computed(() => {
  const id = route.params.id;
  if (typeof id === "string" && /^\d+$/.test(id)) return `/projects/${id}`;
  return "/projects";
});

const backHint = computed(() =>
  hasBackHistory.value
    ? "返回上一页"
    : route.params.id
      ? "回到这本作品的写作页"
      : "回到书架",
);

watch(
  () => route.path,
  () => {
    // vue-router 把上一个地址写在 history.state.back；空值 = 没有站内历史。
    const state = (typeof window === "undefined"
      ? null
      : window.history.state) as { back?: unknown } | null;
    hasBackHistory.value = Boolean(
      state && typeof state.back === "string" && state.back,
    );
  },
  { immediate: true },
);

function goBack(): void {
  if (hasBackHistory.value && typeof router.back === "function") {
    router.back();
    return;
  }
  void router.push(backFallback.value);
}

// 书架有增删时更新导航目标。
const projects = ref<ProjectSummary[]>([]);
const currentProject = ref<ProjectSummary | null>(null);
watch(() => route.path, async () => {
  if (route.params.id) return;
  try {
    projects.value = await api.listProjects();
  } catch {
    /* 离线时继续使用上次的导航目标。 */
  }
}, { immediate: true });

watch(() => route.params.id, async (id) => {
  if (typeof id !== "string" || !/^\d+$/.test(id)) {
    currentProject.value = null;
    return;
  }
  try {
    const project = await api.getProject(Number(id));
    currentProject.value = project;
  } catch {
    currentProject.value = null;
  }
}, { immediate: true });
</script>

<template>
  <div class="app-shell">
    <header class="mast">
      <div class="identity">
        <router-link class="wordmark" to="/projects" aria-label="小说生成器首页">
          <Feather :size="23" /><span>小说生成器</span>
        </router-link>
        <button v-if="showBack" class="back-btn" type="button" :title="backHint" :aria-label="backHint" @click="goBack">
          <ChevronLeft :size="17" /><span>返回</span>
        </button>
      </div>
      <nav class="nav" aria-label="主导航">
        <router-link v-for="link in links" :key="link.label" :to="link.to" :class="{ current: active === link.label }">
          <component :is="link.icon" :size="17" />{{ link.label }}
        </router-link>
      </nav>
      <div class="utilities">
        <span v-if="currentProject" class="project-context" :title="currentProject.title">
          <span class="context-dot" aria-hidden="true"></span><span>{{ currentProject.title }}</span><small>{{ currentProject.segment_count || 0 }} 段</small>
        </span>
        <router-link to="/diagnostics" title="运行诊断" aria-label="运行诊断" :class="{ current: active === '诊断' }">
          <Activity :size="18" aria-hidden="true" />
        </router-link>
        <router-link to="/usage" title="成本看板" aria-label="成本看板" :class="{ current: active === '成本' }">
          <Coins :size="18" aria-hidden="true" />
        </router-link>
        <router-link to="/eval" title="评测看板" aria-label="评测看板" :class="{ current: active === '评测' }">
          <FlaskConical :size="18" aria-hidden="true" />
        </router-link>
        <button class="theme-switch" type="button" :title="theme === 'ink' ? '切换到纸色主题' : '切换到暗色工作台'"
          :aria-label="theme === 'ink' ? '切换到纸色主题' : '切换到暗色工作台'" @click="toggleInkTheme">
          <component :is="theme === 'ink' ? Sun : Moon" :size="18" />
        </button>
      </div>
    </header>
    <main class="main">
      <router-view v-slot="{ Component }">
        <keep-alive :include="cachedViews" :max="6">
          <component :is="Component" :key="route.path.endsWith('/assistant') ? route.path : route.fullPath" />
        </keep-alive>
      </router-view>
    </main>
    <EnsembleConsent />
  </div>
</template>

<style scoped>
.mast { height: 58px; display: grid; align-items: center; grid-template-columns: 1fr auto 1fr; padding: 0 3%;
  position: sticky; top: 0; z-index: 20; background: color-mix(in srgb, var(--bg-elev) 92%, transparent); backdrop-filter: blur(14px); border-bottom: 1px solid var(--border); }
.identity, .wordmark, .nav, .nav a, .mast button { display: flex; align-items: center; gap: 9px; }
.wordmark { color: var(--fg); font: bold 18px var(--font-serif); }
.wordmark svg { color: var(--accent); }
.mast button { border: 0; cursor: pointer; background: transparent; color: var(--fg-muted); padding: 8px; border-radius: 6px; }
.mast button:hover, .nav a:hover { background: var(--bg-sunken); color: var(--fg); }
.mast .back-btn { gap: 3px; margin-left: 12px; }
.utilities { display: flex; justify-self: end; align-items: center; }
.project-context { display: inline-flex; align-items: center; gap: 7px; max-width: 210px; margin-right: 7px; padding: 5px 9px; border: 1px solid var(--border); border-radius: 99px; color: var(--fg-muted); font-size: 11px; }
.project-context > span:not(.context-dot) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.project-context small { color: var(--fg-faint); white-space: nowrap; }
.context-dot { width: 6px; height: 6px; flex: none; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.utilities a { display: flex; color: var(--fg-muted); padding: 8px; border-radius: 6px; }
.utilities a:is(:hover, .current) { color: var(--accent); background: var(--accent-soft); }
.nav { height: 100%; gap: 14px; }
.nav a { position: relative; color: var(--fg-muted); padding: 0 18px; height: 100%; font-weight: 500; text-decoration: none; }
.nav a.current { color: var(--accent); font-weight: 650; }
.nav a.current::after { content: ""; position: absolute; inset: auto 12px 0; height: 2px; background: currentColor; }
@media(max-width: 760px) {
  /*
   * 窄屏改为「项目工具行 + 主导航行」两层：
   * 子页面（文游/助手/章纲/图谱）顶栏元素多，如果仍挤在一行，
   * 四个中文导航会被压成竖排换行。导航单独占整行后保持单行可点。
   */
  .mast {
    height: auto;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: "identity utilities" "nav nav";
    row-gap: 0;
    padding: 6px 8px 0;
  }
  .identity { grid-area: identity; gap: 2px; min-width: 0; }
  .identity span { display: none; }
  .utilities { grid-area: utilities; min-width: 0; gap: 0; }
  .project-context { max-width: 130px; margin-right: 3px; }
  .project-context small { display: none; }
  .nav {
    grid-area: nav;
    width: 100%;
    height: 40px;
    gap: 0;
    justify-content: space-between;
    margin-top: 4px;
    border-top: 1px solid color-mix(in srgb, var(--border) 72%, transparent);
  }
  .mast .back-btn { margin: 0; }
  .nav a {
    flex: 1 1 0;
    min-width: 0;
    height: 100%;
    justify-content: center;
    gap: 5px;
    padding: 0 6px;
    font-size: var(--fs-sm);
    white-space: nowrap;
  }
  .nav svg { display: block; width: 15px; height: 15px; }
  .nav a.current::after { inset: auto 22% 0; border-radius: 2px 2px 0 0; }
}
@media(max-width: 420px) {
  .mast { padding: 6px 6px 0; }
  .project-context { max-width: 108px; }
  .nav a { gap: 4px; padding: 0 4px; font-size: var(--fs-xs); }
  .mast button, .utilities a { padding: 6px; }
}
</style>
