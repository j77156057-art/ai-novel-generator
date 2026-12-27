<script setup lang="ts">
/**
 * 写作包 · 工作流清单辅助卡：助手右栏（默认完整卡）与写作面板（collapsible 折叠卡）共用。
 *
 * 自取 `GET /api/projects/{pid}/writing-packs/runtime`；没有启用的工作流包时不渲染任何东西
 * （旧界面完全不变）。纯只读展示，不改工序链状态、不改提示词；取不到时静默不打扰主流程。
 */
import { computed, onMounted, ref, watch } from "vue";
import { api } from "@/api/client";
import type { WritingPackRuntime, WritingPackWorkflowPreview } from "@/api/writingPacks";

const props = withDefaults(defineProps<{
  projectId: number;
  /** true：渲染为可折叠 <details>（写作面板里默认收起，点开对照检查项）；false：完整 card。 */
  collapsible?: boolean;
}>(), { collapsible: false });

const runtime = ref<WritingPackRuntime | null>(null);
const packs = computed<WritingPackWorkflowPreview[]>(() => runtime.value?.workflow ?? []);

async function load(): Promise<void> {
  const loader = (api as unknown as {
    writingPackRuntime?: (pid: number) => Promise<WritingPackRuntime>;
  }).writingPackRuntime;
  if (typeof loader !== "function") return; // 旧测试/降级注入的 api 没有该方法：视为无写作包
  try {
    runtime.value = await loader(props.projectId);
  } catch {
    runtime.value = null; // 辅助展示失败不影响助手主流程
  }
}

watch(() => props.projectId, () => { void load(); });
onMounted(() => { void load(); });
defineExpose({ reload: load });
</script>

<template>
  <component
    :is="collapsible ? 'details' : 'section'" v-if="packs.length" class="wp-guide"
    :class="{ 'wp-guide-fold': collapsible }" aria-label="写作包工作流清单" data-testid="wp-guide"
  >
    <summary v-if="collapsible" class="wp-guide-summary">
      <span class="wp-guide-summary-title">
        写作包检查清单
        <em>{{ packs.length }}</em>
        <span>{{ packs.map(p => p.title).join(" / ") }}</span>
      </span>
      <span class="wp-guide-summary-hint">开写前对照 · 展开 / 收起</span>
    </summary>
    <div class="wp-guide-body">
      <div class="wp-guide-head">
        <h3>写作包清单</h3>
        <router-link class="wp-guide-link" :to="`/projects/${props.projectId}/writing-workshop`">
          创作工坊 →
        </router-link>
      </div>
      <p class="wp-guide-hint">只读清单，不改变工序链与生成管线；可在创作工坊修改或停用。</p>
      <article v-for="pack in packs" :key="pack.pack_id" class="wp-guide-pack">
        <div class="wp-guide-packhead">
          <span class="wp-guide-glyph" aria-hidden="true">{{ pack.glyph || "包" }}</span>
          <div>
            <strong>{{ pack.title }}</strong>
            <span v-if="pack.subtitle">{{ pack.subtitle }}</span>
          </div>
        </div>
        <ol class="wp-guide-steps">
          <li v-for="step in pack.steps" :key="step.id">
            <b>{{ step.label }}</b>
            <ul>
              <li v-for="item in step.checklist" :key="item.id">{{ item.text }}</li>
            </ul>
          </li>
        </ol>
      </article>
    </div>
  </component>
</template>

<style scoped>
.wp-guide { margin-top: 10px; padding: 0; border: 1px solid var(--border); border-radius: 11px; background: var(--bg-elev); }
.wp-guide-body { padding: 10px 11px; }
.wp-guide-summary { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 9px 11px; cursor: pointer; list-style: none; user-select: none; }
.wp-guide-summary::-webkit-details-marker { display: none; }
.wp-guide-fold[open] > .wp-guide-summary { border-bottom: 1px dashed var(--border); }
.wp-guide-summary-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 6px; min-width: 0; color: var(--fg); font-size: var(--fs-xs); font-weight: 700; line-height: 1.5; }
.wp-guide-summary-title em { display: inline-grid; place-items: center; min-width: 17px; height: 17px; padding: 0 4px; border-radius: var(--radius-full); background: var(--accent-soft); color: var(--accent-ink); font-family: var(--font-mono); font-size: 10px; font-style: normal; }
.wp-guide-summary-title > span { color: var(--fg-muted); font-size: 10px; font-weight: 400; overflow-wrap: anywhere; }
.wp-guide-summary-hint { flex: none; color: var(--fg-faint); font-size: 10px; line-height: 1.5; white-space: nowrap; }
.wp-guide-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.wp-guide-head h3 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-md); font-weight: 600; }
.wp-guide-link { color: var(--accent-ink); font-size: 11px; text-decoration: none; white-space: nowrap; }
.wp-guide-link:hover { text-decoration: underline; }
.wp-guide-hint { margin: 3px 0 6px; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }
.wp-guide-pack + .wp-guide-pack { margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--border); }
.wp-guide-packhead { display: flex; align-items: flex-start; gap: 6px; }
.wp-guide-glyph { display: inline-grid; place-items: center; width: 21px; height: 21px; flex: none; border-radius: 6px; background: var(--accent-soft); color: var(--accent-ink); font-size: 11px; font-weight: 700; }
.wp-guide-packhead div { display: flex; flex-direction: column; min-width: 0; }
.wp-guide-packhead strong { color: var(--fg); font-size: var(--fs-xs); line-height: 1.45; }
.wp-guide-packhead span { color: var(--fg-muted); font-size: 10px; line-height: 1.5; }
.wp-guide-steps { margin: 6px 0 0; padding-left: 17px; display: flex; flex-direction: column; gap: 6px; color: var(--fg-muted); font-size: 11px; line-height: 1.55; }
.wp-guide-steps b { color: var(--fg); font-size: 11px; }
.wp-guide-steps ul { margin: 2px 0 0; padding-left: 14px; display: flex; flex-direction: column; gap: 2px; }
.wp-guide-steps li { overflow-wrap: anywhere; }
</style>
