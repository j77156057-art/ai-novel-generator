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
  if (path.startsWith(`${base.value}/play`) || path.startsWith(`${base.value}/theatre`)
      || path.startsWith(`${base.value}/pack-play`) || path.startsWith(`${base.value}/workshop`)
      || path.startsWith(`${base.value}/engine-workshop`)) return "play";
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
  width: fit-content;
  max-width: 100%;
  gap: 2px;
  overflow-x: auto;
  padding: 3px;
  margin-bottom: 14px;
  border: var(--border-w) solid color-mix(in srgb, var(--border) 82%, transparent);
  border-radius: var(--radius-full);
  background: color-mix(in srgb, var(--bg-sunken) 72%, var(--bg-elev));
  scrollbar-width: thin;
}
.project-nav-item {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 13px;
  border: var(--border-w) solid transparent;
  border-radius: var(--radius-full);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  white-space: nowrap;
  transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}
.project-nav-item:hover {
  background: color-mix(in srgb, var(--bg-elev) 74%, transparent);
  color: var(--fg);
}
.project-nav-item.active {
  background: var(--bg-elev);
  border-color: var(--border);
  color: var(--accent-ink);
  box-shadow: var(--shadow-sm);
}
.project-nav-item.featured {
  color: var(--accent-ink);
  background: color-mix(in srgb, var(--accent-soft) 72%, var(--bg-elev));
  border-color: transparent;
}
.project-nav-item.featured:hover,
.project-nav-item.featured.active {
  color: #fffaf0;
  background: linear-gradient(135deg, #245f5b, #173f43);
  border-color: #245f5b;
  box-shadow: 0 4px 14px rgba(23, 63, 67, .2);
}
.nav-sigil { flex: none; margin: 0; }
@media (max-width: 640px) {
  .project-nav { margin-bottom: 12px; }
  .project-nav-item { padding: 6px 11px; }
}
</style>
