<script setup lang="ts">
/**
 * 项目内统一导航：所有 `/projects/:id/*` 页面共用同一组入口。
 *
 * 2026-12-16 收敛为三项（写作 / 文游 / 助手）：章纲、知识图谱、素材包、项目资产
 * 不再出现在导航里。它们仍可通过写作页「⋯ 更多」或助手对话打开；隐藏页
 * 沿用「写作」高亮，靠顶栏面包屑显示真实页名，避免用户迷失。
 *
 * 组件保留而不是移除：11 个项目页都引用它，移除要逐页补替代入口。
 */
import { computed } from "vue";
import { Gamepad2 } from "@lucide/vue";
import { useRoute } from "vue-router";

const props = defineProps<{ projectId: number }>();
const route = useRoute();

const base = computed(() => `/projects/${props.projectId}`);

const items = computed(() => [
  { key: "assistant", label: "助手", to: `${base.value}/assistant`, hint: "对话式创作与续写" },
  { key: "workspace", label: "写作", to: base.value, hint: "正文、设定与生成" },
  { key: "play", label: "文游", to: `${base.value}/play`, hint: "角色、场景与模拟状态", featured: true },
]);

const activeKey = computed(() => {
  // 测试挂载、嵌入式预览和首次路由解析期间，route 可能暂时没有 path。
  // 缺少路径时默认落在写作，不能让项目导航阻断整页渲染。
  const path = typeof route.path === "string" ? route.path : "";
  if (path.startsWith(`${base.value}/assistant`)) return "assistant";
  if (path.startsWith(`${base.value}/play`) || path.startsWith(`${base.value}/theatre`)) return "play";
  // 隐藏页（章纲 / 图谱 / 素材 / 资产及其子页）统一归到「写作」：
  // 它们都是写作流程的一部分，只是入口不再常驻导航。
  return "workspace";
});
</script>

<template>
  <nav class="project-nav" aria-label="项目导航">
    <router-link
      v-for="item in items"
      :key="item.key"
      :to="item.to"
      class="project-nav-item"
      :class="{ active: activeKey === item.key, featured: item.featured }"
      :title="item.hint"
    >
      <Gamepad2 v-if="item.featured" :size="16" class="nav-sigil" aria-hidden="true" />{{ item.label }}
    </router-link>
  </nav>
</template>

<style scoped>
.project-nav {
  display: flex;
  flex-wrap: nowrap;
  gap: 4px;
  overflow-x: auto;
  padding: 4px;
  margin-bottom: var(--gap);
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
  scrollbar-width: thin;
}
.project-nav-item {
  flex: none;
  padding: 7px 13px;
  border: var(--border-w) solid transparent;
  border-radius: var(--radius-sm);
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  font-weight: 600;
  white-space: nowrap;
  transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}
.project-nav-item:hover {
  background: var(--bg-sunken);
  color: var(--fg);
}
.project-nav-item.active {
  background: var(--accent-soft);
  border-color: var(--accent-line);
  color: var(--accent-ink);
}
.project-nav-item.featured {
  color: var(--accent-ink);
  background: color-mix(in srgb, var(--accent-soft) 55%, var(--bg-elev));
  border-color: var(--accent-line);
}
.project-nav-item.featured:hover,
.project-nav-item.featured.active {
  color: #fffaf0;
  background: linear-gradient(135deg, #245f5b, #173f43);
  border-color: #245f5b;
  box-shadow: 0 4px 14px rgba(23, 63, 67, .2);
}
.nav-sigil { margin-right: 5px; vertical-align: -3px; }
</style>
