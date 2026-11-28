<script setup lang="ts">
import type {
  AssistantEvidence,
  AssistantToolTraceItem,
  AssistantWebSource,
} from "@/api/types";
import { sourceLabel } from "@/utils/assistantDisplay";
import type { DataChipKind, DetailStep } from "./assistantDataTypes";

defineProps<{
  kind: DataChipKind;
  title: string;
  subtitle: string;
  steps: DetailStep[];
  evidence: AssistantEvidence[];
  tools: AssistantToolTraceItem[];
  web: AssistantWebSource[];
  toolResultFor: (name: string) => string;
}>();

const emit = defineEmits<{ (e: "close"): void }>();

/** 工具调用状态 → 面向用户的文字 + 色标（文字为主，颜色只做辅助）。 */
function toolStatusMeta(status: string): { label: string; tag: string } {
  if (status === "ok") return { label: "已执行", tag: "ok" };
  if (status === "denied") return { label: "已拒绝（未执行）", tag: "err" };
  return { label: "执行失败", tag: "warn" };
}

/** 工具名 → 人话：工具名是内部标识，不直接摆给用户看。 */
const TOOL_LABELS: Record<string, string> = {
  search_novel_chunks: "检索参考语料",
  web_search: "联网搜索",
  read_generation_segments: "读取正文段落",
  get_character_profile: "读取角色人设",
  get_plot_timeline: "读取剧情时间线",
  get_fact_ledger: "读取事实记录",
  get_reminders: "读取生成前提醒",
  summarize_bible: "读取剧情圣经",
  get_kg_worldview: "读取世界观设定",
  get_kg_timeline: "读取图谱时间线",
  get_story_context: "读取故事上下文",
  get_style_distill_detail: "读取文风档案",
  get_text_gate_no_generation: "查缺正文的段",
  run_diagnosis: "运行诊断",
  list_diagnostic_skills: "列出诊断项",
  run_diagnostic_task: "运行诊断项",
  prepare_body_repair: "准备正文修复",
  list_assistant_runs: "查看助手运行记录",
  list_proposals: "查看待批提案",
  list_versions: "查看版本历史",
  get_active_prompts: "读取当前提示词",
  list_snapshots: "查看快照",
  audit_corpus: "审查参考语料",
  audit_kg: "审查知识图谱",
  audit_generation: "审查正文",
  audit_text_quality: "审查文字质量",
  analyze_logs: "分析运行日志",
  query_ai_flavor_memory: "查 AI 味记忆",
  browse: "浏览网页",
  search: "搜索",
  rule: "查写作规则",
  anchor: "查锚点",
  similar: "查相似片段",
  inspect_retrieval_trace: "查看检索过程",
  list_actions: "查看可执行动作",
  get_workflow_state: "读取工序状态",
  record_workflow_step: "记录工序进度",
  propose_action: "提出待批动作",
  propose_text_edit: "提出正文修改",
  propose_text_fix: "提出文字修正",
  read_attachment: "读取附件",
  preview_attachment_cleaning: "预览附件清洗",
  check_attachment_cleaning: "检查附件清洗",
  ingest_attachment: "导入附件",
  preview_ingest_clean: "预览导入清洗",
  check_ingest_clean: "检查导入清洗",
  material_pack_toc: "查看素材包目录",
  material_pack_search: "检索素材包",
  material_pack_get: "读取素材条目",
  material_pack_by_use: "按用途查素材",
};

function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? "未识别的工具";
}

/**
 * 读取步骤的名字：后端工具轮下发的是工具名（`search_novel_chunks`），
 * 固定上下文那几条本来就是中文（「读取剧情圣经」）。含中文的原样显示，
 * 纯英文标识符走工具名映射，不把内部工具名摊给作者。
 */
function stepNameLabel(name: string): string {
  const raw = (name || "").trim();
  if (!raw) return "读取资料";
  if (/[\u4e00-\u9fa5]/.test(raw)) return raw;
  return TOOL_LABELS[raw] ?? "读取资料";
}
</script>

<template>
  <!--
    本轮数据块的明细小窗口：自带滚动，不占对话流的高度。
    资料 / 证据 / 工具调用 / 联网来源共用这一个窗口，按 kind 换内容。
  -->
  <div class="detail-mask" @click.self="emit('close')">
    <section
      class="detail-window"
      role="dialog"
      aria-modal="true"
      :aria-label="title"
    >
      <header class="detail-head">
        <div class="detail-head-main">
          <div class="detail-kicker">{{ subtitle }}</div>
          <h3>{{ title }}</h3>
        </div>
        <button class="link-btn" type="button" @click="emit('close')">关闭</button>
      </header>

      <div class="detail-body">
        <!-- 读取步骤 -->
        <template v-if="kind === 'steps'">
          <div
            v-for="(step, si) in steps"
            :key="`ds-${si}`"
            class="detail-item"
          >
            <div class="detail-item-head">
              <span class="detail-item-name">{{ stepNameLabel(step.name) }}</span>
              <span v-if="step.meta" class="detail-item-meta">{{ step.meta }}</span>
            </div>
            <pre v-if="step.detail" class="detail-pre">{{ step.detail }}</pre>
          </div>
          <p v-if="!steps.length" class="faint">本轮没有读取资料。</p>
        </template>

        <!-- 证据原文 -->
        <template v-else-if="kind === 'evidence'">
          <div
            v-for="(ev, i) in evidence"
            :key="`de-${i}`"
            class="detail-item"
          >
            <div class="detail-item-head">
              <span class="tag accent">{{ sourceLabel(ev.source) }}</span>
            </div>
            <pre class="detail-pre">{{ ev.snippet }}</pre>
          </div>
          <p v-if="!evidence.length" class="faint">本轮没有证据。</p>
        </template>

        <!-- 工具调用轨迹 -->
        <template v-else-if="kind === 'tools'">
          <div
            v-for="t in tools"
            :key="`dt-${t.seq}`"
            class="detail-item"
          >
            <div class="detail-item-head">
              <span class="tag accent">{{ toolLabel(t.name) }}</span>
              <span class="tag" :class="toolStatusMeta(t.status).tag">
                {{ toolStatusMeta(t.status).label }}
              </span>
              <span class="detail-item-meta mono">{{ t.latency_ms }} 毫秒</span>
            </div>
            <div class="detail-line mono">参数：{{ t.arguments }}</div>
            <div
              v-if="t.status === 'ok' && toolResultFor(t.name)"
              class="detail-line mono"
            >
              结果：{{ toolResultFor(t.name) }}
            </div>
          </div>
          <p v-if="!tools.length" class="faint">本轮没有工具调用。</p>
        </template>

        <!-- 联网检索来源 -->
        <template v-else>
          <a
            v-for="s in web"
            :key="`dw-${s.index}`"
            class="detail-web"
            :href="s.url"
            target="_blank"
            rel="noopener noreferrer"
          >
            <span class="detail-web-index">[{{ s.index }}]</span>
            <span class="detail-web-main">
              <span class="detail-web-title">{{ s.title }}</span>
              <span class="detail-web-url">{{ s.url }}</span>
              <span class="detail-web-snippet">{{ s.snippet }}</span>
            </span>
          </a>
          <p v-if="!web.length" class="faint">本轮没有联网来源。</p>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.detail-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: color-mix(in srgb, var(--bg) 55%, transparent);
  backdrop-filter: blur(3px);
  animation: detailMaskIn 0.14s ease both;
}
.detail-window {
  width: min(680px, 100%);
  max-height: min(72vh, 640px);
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border);
  border-radius: 14px;
  background: var(--bg-elev);
  box-shadow: var(--shadow-lg);
  overflow: hidden;
  animation: detailWindowIn 0.18s ease both;
}
.detail-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--border);
}
.detail-head-main { min-width: 0; flex: 1; }
.detail-kicker {
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  letter-spacing: 0.06em;
}
.detail-head h3 {
  margin: 2px 0 0;
  font-family: var(--font-display);
  font-size: var(--fs-lg);
  font-weight: 600;
}
.detail-body {
  padding: 12px 16px 16px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.detail-item {
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-sunken);
}
.detail-item-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.detail-item-name { font-size: var(--fs-xs); font-weight: 600; color: var(--fg); }
.detail-item-meta { color: var(--fg-faint); font-size: var(--fs-3xs); }
.detail-pre {
  margin: 6px 0 0;
  color: var(--fg-muted);
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}
.detail-line {
  margin-top: 6px;
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  word-break: break-word;
}
.detail-web {
  display: flex;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-sunken);
  text-decoration: none;
}
.detail-web:hover { border-color: var(--accent-line); }
.detail-web-index {
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
}
.detail-web-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.detail-web-title { color: var(--fg); font-size: var(--fs-xs); }
.detail-web-url {
  color: var(--fg-faint);
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
  word-break: break-all;
}
.detail-web-snippet { color: var(--fg-muted); font-size: var(--fs-3xs); line-height: 1.6; }
@keyframes detailMaskIn {
  from { opacity: 0; }
  to { opacity: 1; }
}
@keyframes detailWindowIn {
  from { opacity: 0; transform: translateY(6px) scale(0.99); }
  to { opacity: 1; transform: none; }
}
</style>
