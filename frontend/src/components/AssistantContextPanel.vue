<script setup lang="ts">
import { ref } from "vue";
import type { AssistantEvidence, AssistantMemory } from "@/api/types";
import { sourceLabel } from "@/utils/assistantDisplay";
import WorkflowStrip from "@/components/WorkflowStrip.vue";
import WritingPackGuide from "@/components/WritingPackGuide.vue";

/**
 * 助手页右栏「本次上下文」。
 *
 * 纯展示：所有数据由页面传入，面板自己只做两件事 ——
 *   1. 把工序链（WorkflowStrip）挂进来，并对外暴露 reloadWorkflow()，
 *      让页面在卡片确认后能让它重算；
 *   2. 窄屏抽屉的关闭按钮 emit 给页面，抽屉开关仍由页面持有。
 */
const props = defineProps<{
  open: boolean;
  projectId: number;
  badId: boolean;
  projectTitle: string;
  projectMeta: string;
  bookSegments: number | null;
  bookChars: number | null;
  chapterCount: number;
  /** 短篇：整篇一段、不分章，章纲/章进度一律不展示。 */
  isShortWork: boolean;
  bibleCharacters: number;
  bibleRelations: number;
  chips: { label: string; accent?: boolean }[];
  evidence: AssistantEvidence[];
  memories: AssistantMemory[];
  models: { label: string; value: string }[];
  writtenChapters: number;
  latestWrittenChapter: number | null;
  /** 产物预览（最新一段正文 / 章纲原文）；null = 还没有，不渲染该块。 */
  latestSegmentText?: string | null;
  latestSegmentNo?: number | null;
  outlineText?: string | null;
  /** 子 Agent 事件：助手每轮调用过的工具名、参数、状态与输出。 */
  subAgents: Array<{
    key: string;
    name: string;
    status: string;
    latency: number;
    args: string;
    result: string;
    answer: string;
  }>;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "manage-memory"): void;
  (e: "open-model-settings"): void;
  (e: "open-rail"): void;
  /** 阶段卡「和助理深化」：页面只预填输入框，不自动发送。 */
  (e: "deepen", hint: string): void;
}>();

const workflowStripRef = ref<{ load: () => Promise<void> } | null>(null);

function reloadWorkflow(): Promise<void> {
  return workflowStripRef.value?.load() ?? Promise.resolve();
}

defineExpose({ reloadWorkflow });
</script>

<template>
  <aside class="ctx-panel" :class="{ open: props.open }" aria-label="本次上下文">
    <div class="ctx-title">
      <span>本次上下文</span>
      <button class="link-btn ctx-close" @click="emit('close')">关闭</button>
    </div>

    <!-- 子 Agent：把每轮模型调用过的工具摊开，能看到每个子 Agent 的输入/输出。 -->
    <details class="ctx-agents">
      <summary class="ctx-agents-title" style="cursor:pointer">子 Agent · 工具调用 {{ props.subAgents.length }}</summary>
      <p v-if="!props.subAgents.length" class="ctx-agents-empty">还没有启动子 Agent</p>
      <div
        v-for="agent in props.subAgents"
        :key="agent.key"
        class="agent-bubble"
        :class="agent.status"
      >
        <div class="agent-bubble-head">
          <b>{{ agent.name }}</b>
          <span class="mini">
            {{ agent.status }}<template v-if="agent.latency"> · {{ agent.latency }}ms</template>
          </span>
        </div>
        <p v-if="agent.args" class="agent-bubble-args">{{ agent.args }}</p>
        <pre v-if="agent.result" class="agent-bubble-result">{{ agent.result }}</pre>
        <p v-if="agent.answer" class="agent-bubble-answer">{{ agent.answer }}</p>
      </div>
    </details>

    <!-- 创作工坊（写作包）：已在本作品启用的写作工作流只读清单；未启用任何包时不渲染。
         放在工序链之前，避免长流程把作者定制的清单压到右栏折叠线以下。 -->
    <WritingPackGuide v-if="!props.badId" :project-id="props.projectId" />

    <!-- 工序链：全流程走到哪一步、卡在哪、哪条改动等你批（服务端每次重新评估）。
         WorkflowStrip 是多根组件（进度 + 提案 + 动作 + 历史），class 无法自动继承，
         所以外面套一层容器承载右栏的收窄样式。 -->
    <div v-if="!props.badId" class="ctx-workflow">
      <WorkflowStrip
        ref="workflowStripRef"
        :project-id="props.projectId"
        @deepen="emit('deepen', $event)"
      />
    </div>
    <div class="ctx-card">
      <h3>
        {{ props.projectTitle }}
        <span class="mini">{{ props.projectMeta }}</span>
      </h3>
      <div class="ctx-row">
        <span>已写正文</span>
        <b v-if="props.bookSegments">{{ props.bookSegments }} 段 · {{ props.bookChars === null ? "字数未知" : `${props.bookChars.toLocaleString()} 字` }}</b>
        <b v-else-if="props.bookSegments === 0">还没写正文</b>
        <b v-else>段数未知</b>
      </div>
      <!-- 章纲总数不在这里重复：下面「章节进度」已经用「已写 / 总数」表达同一件事。 -->
      <div class="ctx-row">
        <span>剧情圣经</span>
        <b>{{ props.bibleCharacters }} 角色 · {{ props.bibleRelations }} 关系</b>
      </div>
      <div class="ctx-chips">
        <span
          v-for="chip in props.chips"
          :key="chip.label"
          class="chip"
          :class="{ accent: chip.accent }"
        >{{ chip.label }}</span>
      </div>
    </div>

    <!--
      产物：不跳页就能读回结果。
      正文与章纲都放在可折叠块里（默认收起），避免右栏被几百字撑开；
      这里只展示，不提供编辑 —— 改正文仍走写作面板 / 卡片确认。
    -->
    <div
      v-if="props.latestSegmentText || props.outlineText"
      class="ctx-card"
    >
      <h3>产物 <span class="mini">正文 / 章纲</span></h3>
      <details v-if="props.latestSegmentText" class="ctx-artifact">
        <summary>
          {{ props.latestSegmentNo ? `第 ${props.latestSegmentNo} 段正文` : "最新正文" }}
          <span class="mini">{{ props.latestSegmentText.length.toLocaleString() }} 字</span>
        </summary>
        <p class="ctx-artifact-text">{{ props.latestSegmentText }}</p>
      </details>
      <details v-if="props.outlineText" class="ctx-artifact">
        <summary>章纲 <span class="mini">{{ props.outlineText.length.toLocaleString() }} 字</span></summary>
        <p class="ctx-artifact-text">{{ props.outlineText }}</p>
      </details>
    </div>

    <div class="ctx-card">
      <h3>证据 <span class="mini">{{ props.evidence.length }}</span></h3>
      <p v-if="!props.evidence.length" class="ctx-empty">
        这一轮还没有检索证据；问正文或设定类问题时会自动读取。
      </p>
      <div v-for="(ev, i) in props.evidence" :key="i" class="ctx-ev">
        <div class="ctx-ev-head">
          <span class="src">{{ sourceLabel(ev.source) }}</span>
        </div>
        <p>{{ ev.snippet }}</p>
      </div>
    </div>

    <div class="ctx-card">
      <h3>长期记忆 <span class="mini">{{ props.memories.length }}</span></h3>
      <div v-for="m in props.memories" :key="m.id" class="ctx-mem">{{ m.text }}</div>
      <p v-if="!props.memories.length" class="ctx-empty">
        聊几句后，助手会自动记住你的写作偏好。
      </p>
      <button class="link-btn" @click="emit('manage-memory')">管理记忆</button>
    </div>

    <div class="ctx-card">
      <h3>模型</h3>
      <div v-for="m in props.models" :key="m.label" class="ctx-row">
        <span>{{ m.label }}</span><b>{{ m.value }}</b>
      </div>
      <button class="link-btn" @click="emit('open-model-settings')">模型设置</button>
    </div>

    <div v-if="!props.isShortWork" class="ctx-card">
      <h3>章节进度</h3>
      <div class="ctx-row">
        <span>已写</span><b>{{ props.writtenChapters }} / {{ props.chapterCount || "总数未知" }} 章</b>
      </div>
      <div v-if="props.latestWrittenChapter" class="ctx-row">
        <span>最新</span><b>第 {{ props.latestWrittenChapter }} 章</b>
      </div>
      <button v-if="props.chapterCount" class="link-btn" @click="emit('open-rail')">打开目录</button>
    </div>
  </aside>
</template>

<style scoped>
/* ---------- 右：上下文 ---------- */
.ctx-panel {
  min-height: 0;
  overflow-y: auto;
  /* 滚动条常驻槽位：子 Agent 结果长短变化时不挤动整栏文字 */
  scrollbar-gutter: stable;
  padding: 16px 13px 20px;
  /* 无框：上下文是一列信息，不是一张侧边卡片 */
  background: transparent;
}
.ctx-title {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  /* 负 margin 把标题拉进面板上内边距；滚动时以毛玻璃底压住下方内容 */
  margin: -16px 0 9px;
  padding: 16px 0 9px;
  background: color-mix(in srgb, var(--bg) 90%, transparent);
  backdrop-filter: blur(10px);
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.ctx-close { display: none; }
.ctx-card {
  margin-bottom: 0;
  padding: 12px 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  transition: background-color 0.18s ease, color 0.18s ease;
}
.ctx-card:hover { background-color: var(--bg-sunken); }
.ctx-card + .ctx-card {
  border-top: 1px solid var(--border);
}
/* 产物预览：可折叠，默认收起，长文不撑开右栏 */
.ctx-artifact {
  margin-top: 4px;
  font-size: var(--fs-xs);
}
.ctx-artifact summary {
  cursor: pointer;
  color: var(--fg-muted);
  font-weight: 600;
  line-height: 1.8;
}
.ctx-artifact summary:hover { color: var(--accent-ink); }
.ctx-artifact-text {
  margin: 6px 0 0;
  max-height: 220px;
  overflow: auto;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  color: var(--fg);
  font-size: var(--fs-xs);
  line-height: 1.9;
  white-space: pre-wrap;
  word-break: break-word;
}
.ctx-card h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 6px;
  font-family: var(--font-display);
  font-size: var(--fs-xs);
  font-weight: 600;
}
.ctx-card h3 .mini {
  margin-left: auto;
  color: var(--fg-faint);
  font-family: var(--font-sans);
  font-size: var(--fs-3xs);
  font-weight: 400;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 60%;
}
.ctx-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 2px 0;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
}
.ctx-row b { color: var(--fg-muted); font-weight: 500; text-align: right; }
.ctx-chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
.chip {
  padding: 2px 7px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
}
.chip.accent {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.ctx-empty { margin: 0 0 6px; color: var(--fg-faint); font-size: var(--fs-3xs); line-height: 1.6; }
.ctx-ev { margin-top: 7px; padding-top: 7px; border-top: 1px solid var(--border); }
.ctx-ev:first-of-type { margin-top: 0; padding-top: 0; border-top: 0; }
.ctx-ev-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: var(--fg-faint);
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
}
.ctx-ev p {
  margin: 3px 0 0;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  line-height: 1.6;
}
.ctx-mem {
  position: relative;
  padding: 3px 0 3px 10px;
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  line-height: 1.6;
}
.ctx-mem::before {
  content: "·";
  position: absolute;
  left: 0;
  color: var(--accent);
}

/* 工序链收进右栏：外层容器只管间距与分隔线，主卡去掉卡片感。 */
.ctx-workflow {
  margin: 0 0 4px;
  padding: 2px 0 12px;
  border-bottom: 1px solid var(--border);
}
/* 主进度卡（第一个 .wf-strip）在右栏不收边框，避免侧栏变成卡片堆；
   提案 / 动作 / 历史三块仍保留各自卡片样式。 */
.ctx-workflow :deep(.wf-strip:first-of-type) {
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
.ctx-workflow :deep(.card-title) {
  margin-bottom: 5px;
  font-size: var(--fs-2xs);
}
.ctx-workflow :deep(.wf-progress-note) {
  margin-top: 5px;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: var(--fs-3xs);
  line-height: 1.5;
}
.ctx-workflow :deep(.wf-progress-bar) { height: 3px; }

/* ---------- 子 Agent：右栏里的对话效果 ---------- */
.ctx-agents { margin: 10px 0 14px; }
.ctx-agents-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  letter-spacing: 0.08em;
}
.ctx-agents-empty {
  margin: 6px 0 0;
  font-size: var(--fs-xs);
  color: var(--fg-faint);
  line-height: 1.6;
}
.agent-bubble {
  margin-top: 8px;
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-sunken);
}
.agent-bubble.error,
.agent-bubble.denied {
  border-color: color-mix(in srgb, var(--danger, #b34) 45%, var(--border));
}
.agent-bubble-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--fs-xs);
}
.agent-bubble-args {
  margin: 5px 0 0;
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
  color: var(--fg-muted);
  word-break: break-all;
}
.agent-bubble-result {
  margin: 6px 0 0;
  padding: 6px 7px;
  max-height: 150px;
  overflow: auto;
  background: var(--bg-elev);
  border-radius: 6px;
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}
.agent-bubble-answer {
  margin: 6px 0 0;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  line-height: 1.6;
}

/* ---------- 窄屏：上下文变成右侧抽屉 ---------- */
/* 以对话工作面（.desk，已设 position: relative）为定位参照：
   抽屉只在工作面内滑出，天然不会盖住全局顶栏与项目导航。 */
@media (max-width: 1360px) {
  .ctx-close { display: inline-flex; }
  .ctx-panel {
    position: absolute;
    top: 0;
    bottom: 0;
    right: 0;
    z-index: 60;
    width: 300px;
    transform: translateX(100%);
    transition: transform 0.22s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: var(--shadow-md);
  }
  .ctx-panel.open { transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .ctx-card { transition: none; }
}
</style>
