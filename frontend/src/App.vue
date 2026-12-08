<script setup lang="ts">
/**
 * 应用外壳：左侧「书架」，右侧工作区。
 *
 * 视觉方向（2026-12-08 收敛为三页）：像写作软件，而不是工程控制台——
 * - 左侧第一屏先给「当前作品」一张书卡（封面块 + 书名 + 题材），
 *   而不是一串功能入口；
 * - 全局只保留三个入口：书架 / 写作 / 助手。章纲、知识图谱、素材包等
 *   长尾页面不再出现在导航里（路由保留，可由写作页「⋯ 更多」或助手
 *   对话进入），避免作者在三层入口之间自己找功能；
 * - 模型设置收进助手页右上角齿轮；参考语料库收进书架页页头；
 * - 顶部只保留面包屑与状态说明，不放任何操作按钮。
 *
 * 书卡数据来自 `GET /api/projects`（与项目列表同源）。当前路由带项目 id
 * 时高亮对应作品；取不到就整块不渲染，不影响任何页面功能。
 */
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { api } from "@/api/client";
import type { ProjectOut } from "@/api/types";
import { lastProjectId, rememberProject } from "@/utils/lastProject";
import { useAppTheme } from "./theme";

const route = useRoute();
const { theme, toggleInkTheme } = useAppTheme();

// 只缓存「重」的工作台页面：项目工作台、助手工作台、知识图谱、章纲。
// 列表页 / 设置页不缓存，保证新建项目、改配置后回来一定是新数据。
const cachedViews = [
  "ProjectWorkspace",
  "AssistantWorkspace",
  "KgWorkspace",
  "ChapterOutlineView",
];

interface NavLink {
  to: string;
  label: string;
  icon: string;
}

interface NavGroup {
  label: string;
  links: NavLink[];
}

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

/**
 * 全局导航只放**三个**入口（2026-12-08 产品决策）。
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

const groups = computed<NavGroup[]>(() => [
  {
    label: "创作",
    links: [
      {
        to: "/projects",
        label: "书架",
        icon: "M4 7.5h6l2-3h8v15H4v-12ZM4 10h16M8 14h8",
      },
      {
        to: workspaceTo.value,
        label: "写作",
        icon: "M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z",
      },
      {
        to: assistantTo.value,
        label: "助手",
        icon: "M20 15a3 3 0 0 1-3 3H9l-5 3v-6a3 3 0 0 1-1-2V7a3 3 0 0 1 3-3h11a3 3 0 0 1 3 3v8ZM8 9h8M8 13h5",
      },
    ],
  },
]);

const crumb = computed(() => route.meta.title ?? "");

// ---- 当前作品书卡 ----
const projects = ref<ProjectOut[]>([]);
const currentBook = computed<ProjectOut | null>(() => {
  const id = Number(route.params.id);
  if (!Number.isInteger(id) || id <= 0) return null;
  return projects.value.find((p) => p.id === id) ?? null;
});

const coverChar = computed(() => (currentBook.value?.title ?? "").trim().slice(0, 1) || "书");
const bookSub = computed(() => {
  const book = currentBook.value;
  if (!book) return "";
  const kind = book.continuation_novel_id ? "续写" : (book.genre || "原创");
  return book.segment_count ? `${kind} · 已写 ${book.segment_count} 段` : `${kind} · 还没写正文`;
});

onMounted(async () => {
  try {
    projects.value = await api.listProjects();
  } catch {
    /* 书卡是导航点缀：取不到就只显示导航，不报错 */
  }
});
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar">
      <router-link class="brand" to="/projects" aria-label="小说生成器首页">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="M5 3h11a3 3 0 0 1 3 3v15H8a3 3 0 0 1-3-3V3Zm0 15a3 3 0 0 1 3-3h11M9 8h6" /></svg>
        </span>
        <span>小说生成器</span>
      </router-link>

      <!-- 当前作品：写作软件的第一屏先回答「我在写哪本」 -->
      <router-link
        v-if="currentBook"
        class="side-book"
        :to="`/projects/${currentBook.id}`"
        :title="`《${currentBook.title}》`"
      >
        <span class="side-book-cover" aria-hidden="true">{{ coverChar }}</span>
        <span class="side-book-meta">
          <span class="side-book-title">{{ currentBook.title }}</span>
          <span class="side-book-sub">{{ bookSub }}</span>
        </span>
      </router-link>

      <nav class="nav" aria-label="主导航">
        <template v-for="g in groups" :key="g.label">
          <div class="nav-group">{{ g.label }}</div>
          <router-link v-for="l in g.links" :key="l.to" :to="l.to">
            <svg class="nav-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="l.icon" /></svg>
            <span>{{ l.label }}</span>
          </router-link>
        </template>
      </nav>

      <div class="sidebar-foot">本地工作区 · 数据仅存本机</div>
    </aside>
    <div class="main-shell">
      <header class="topbar">
        <div class="breadcrumbs">工作台 <span aria-hidden="true">/</span> <strong>{{ crumb || "概览" }}</strong></div>
        <div class="topbar-right">
          <span class="topbar-note">长篇创作与校样</span>
          <button
            class="theme-switch"
            type="button"
            :title="theme === 'ink' ? '切换到纸色主题' : '切换到暗色工作台'"
            :aria-label="theme === 'ink' ? '切换到纸色主题' : '切换到暗色工作台'"
            @click="toggleInkTheme"
          >
            <svg
              v-if="theme === 'ink'"
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
            >
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" />
            </svg>
            <svg
              v-else
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
            >
              <path d="M21 12.8A8.5 8.5 0 1 1 11.2 3a6.5 6.5 0 0 0 9.8 9.8Z" />
            </svg>
          </button>
        </div>
      </header>
      <main class="main">
        <router-view v-slot="{ Component }">
          <keep-alive :include="cachedViews" :max="6">
            <component :is="Component" :key="route.fullPath" />
          </keep-alive>
        </router-view>
      </main>
    </div>
  </div>
</template>

<style scoped>
.topbar-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.theme-switch {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  cursor: pointer;
  transition: color 0.14s ease, border-color 0.14s ease, background 0.14s ease, transform 0.2s var(--ease-out-quart);
}
.theme-switch:hover {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
  transform: rotate(12deg);
}
@media (max-width: 880px) {
  .topbar-note { display: none; }
}
</style>
