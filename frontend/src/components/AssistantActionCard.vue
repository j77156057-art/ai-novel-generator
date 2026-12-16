<script setup lang="ts">
import type { AssistantPendingAction, ForeignBlocksReport } from "@/api/types";
import { computed, ref } from "vue";
import {
  pendingActionKindLabel,
  pendingActionRiskMeta,
} from "@/utils/assistantDisplay";
import ForeignBlocksNotice from "@/components/ForeignBlocksNotice.vue";

interface CardRow {
  key: string;
  label: string;
  value: string;
}

interface TraceRow {
  at: number;
  text: string;
  tone: "info" | "ok" | "err";
}

/** 动作卡片只依赖这些字段；父组件的 ActionCard 结构上兼容。 */
interface ActionCardView {
  key: string;
  action: AssistantPendingAction;
  state: "pending" | "running" | "confirmed" | "failed";
  rows: CardRow[];
  notice: string;
  result: Record<string, unknown> | null;
  applied?: boolean;
  trace: TraceRow[];
}

const props = defineProps<{
  card: ActionCardView;
  /** 已等待时长（由父组件每秒重算，避免组件里再养一个时钟）。 */
  elapsed: string;
  /** 「批准并写入」的忙态（父组件按 card.key 维护）。 */
  approving: boolean;
  /** 主按钮文案（父组件按卡片类型/状态统一计算）。 */
  primaryLabel: string;
  /** 结果里待批准提案的 id；null = 无提案。 */
  proposalId: number | null;
  /** 展开态查询（与父组件的明细展开共用一份状态）。 */
  isOpen: (key: string) => boolean;
  /** 附件投放：是否剔除检出的混书块（默认 false，只报不删）。 */
  dropForeignBlocks?: boolean;
}>();

const emit = defineEmits<{
  (e: "confirm"): void;
  (e: "cancel"): void;
  (e: "approve"): void;
  (e: "toggle", key: string): void;
  (e: "drop-foreign-blocks", value: boolean): void;
}>();

function riskMetaOf(card: ActionCardView): { label: string; tag: string; hint: string } {
  return pendingActionRiskMeta(card.action);
}

function clockText(at: number): string {
  const d = new Date(at);
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

/** 结果响应里值得展开看的字段（正文 / diff），其余已在 notice 里说完。 */
function resultExtras(
  res: Record<string, unknown> | null,
): { label: string; text: string }[] {
  if (!res) return [];
  const out: { label: string; text: string }[] = [];
  const proposal = res.proposal;
  if (proposal && typeof proposal === "object") {
    const p = proposal as Record<string, unknown>;
    if (typeof p.diff === "string" && p.diff) out.push({ label: "改动差异", text: p.diff });
    if (typeof p.after_text === "string" && p.after_text) {
      out.push({ label: "改后全文", text: p.after_text });
    }
  }
  const segment = res.segment;
  if (segment && typeof segment === "object") {
    const s = segment as Record<string, unknown>;
    if (typeof s.text === "string" && s.text) out.push({ label: "生成正文", text: s.text });
  }
  return out;
}

function rowKey(index: number): string {
  return `rx-${props.card.key}-${index}`;
}

/**
 * 破坏性操作的二次确认词（批次二）。
 *
 * 服务端对 destructive 卡写死 `detail.confirm_phrase`；用户必须原样输入
 * 才能点确认。这**不是**装饰：回滚 / 版本恢复 / 重建图谱 / 删角色一旦执行
 * 不可撤销，一次误点就要走版本恢复。
 */
const confirmText = ref("");
const confirmPhrase = computed(() => {
  const detail = props.card.action.detail || {};
  if (detail.destructive !== true) return "";
  return typeof detail.confirm_phrase === "string"
    ? detail.confirm_phrase.trim()
    : "确认执行";
});
const confirmReady = computed(
  () => !confirmPhrase.value || confirmText.value.trim() === confirmPhrase.value,
);

/**
 * 附件投放卡上的混书体检结论（没检出 → null，界面上不出现这段噪音）。
 *
 * 服务端在 `detail.foreign_blocks` 里下发（`attachments.propose_ingest` 现算），
 * 用户点确认前就该看到「这份 txt 里混进了别的书」—— 而不是投进去之后
 * 才在语料页发现。
 */
const foreignReport = computed<ForeignBlocksReport | null>(() => {
  if (props.card.action.kind !== "ingest_attachment") return null;
  const raw = props.card.action.detail?.foreign_blocks;
  if (!raw || typeof raw !== "object") return null;
  const report = raw as ForeignBlocksReport;
  return report.detected ? report : null;
});
</script>

<template>
  <div class="card-pending" :class="props.card.state">
    <div class="row tight" style="align-items: center">
      <span class="tag accent">{{ pendingActionKindLabel(props.card.action.kind) }}</span>
      <span class="tag" :class="riskMetaOf(props.card).tag">
        {{ riskMetaOf(props.card).label }}
      </span>
    </div>

    <div class="card-title">{{ props.card.action.title }}</div>
    <div class="card-hint">{{ riskMetaOf(props.card).hint }}</div>

    <div v-if="props.card.rows.length" class="meta-grid">
      <div v-for="row in props.card.rows" :key="row.key">
        <span class="blk-head">{{ row.label }}</span>
        <div class="mono" style="font-size: var(--fs-xs)">{{ row.value }}</div>
      </div>
    </div>

    <!--
      附件投放：混书体检结论（检出才出现）。
      只报不删是默认 —— 勾选框默认不勾，要删得人主动点。
    -->
    <ForeignBlocksNotice
      v-if="foreignReport"
      :report="foreignReport"
      selectable
      :model-value="dropForeignBlocks"
      @update:model-value="emit('drop-foreign-blocks', $event)"
    />

    <!-- 待确认时明确告知按下去会发生什么：用户有权知道后果 -->
    <div v-if="props.card.state === 'pending'" class="faint endpoint">
      点确认后才会真正执行；执行前不会改动任何内容。
    </div>

    <!-- 破坏性操作：必须原样输入确认词，才允许点确认（二次确认）。 -->
    <div
      v-if="confirmPhrase && (props.card.state === 'pending' || props.card.state === 'failed')"
      class="danger-confirm"
    >
      <label :for="`confirm-${props.card.key}`">
        这个操作不可撤销。请输入「<strong>{{ confirmPhrase }}</strong>」以启用确认按钮。
      </label>
      <input
        :id="`confirm-${props.card.key}`"
        v-model="confirmText"
        class="input sm"
        :placeholder="confirmPhrase"
        autocomplete="off"
        @keyup.enter="confirmReady && emit('confirm')"
      />
    </div>

    <div v-if="props.card.state === 'running'" class="notice info">
      执行中 · 已等待 {{ props.elapsed }}
    </div>

    <div v-if="props.card.state === 'confirmed'" class="notice ok confirm-box">
      <div>{{ props.card.notice }}</div>
      <div
        v-for="(x, i) in resultExtras(props.card.result)"
        :key="`x-${props.card.key}-${i}`"
        class="blk"
      >
        <span class="blk-head">{{ x.label }}</span>
        <pre
          class="diffbox snippet"
          :class="{ expanded: props.isOpen(rowKey(i)) }"
        >{{ x.text }}</pre>
        <button class="link-btn" @click="emit('toggle', rowKey(i))">
          {{ props.isOpen(rowKey(i)) ? "收起" : "展开完整内容" }}
        </button>
      </div>

      <!--
        提案类卡片：确认只创建了待批提案，业务表还没动。
        在这里补上「批准 → 写入」，用户不必再跳去项目页找。
      -->
      <!-- 文本提案（kind=proposal）才走 /proposals 的批准+写入；
           动作提案（kind=action_proposal）是另一张表、另一组端点，
           误用这里会拿错 id 去批文本提案，必须在右侧工序链里处理。 -->
      <div
        v-if="props.card.action.kind === 'proposal' && props.proposalId !== null && !props.card.applied"
        class="promote-row"
      >
        <span class="faint">提案已创建，项目数据还没改。</span>
        <button
          class="btn primary sm"
          :disabled="props.approving"
          @click="emit('approve')"
        >
          {{ props.approving ? "写入中…" : "批准并写入" }}
        </button>
      </div>
      <div
        v-else-if="props.card.action.kind === 'action_proposal' && props.proposalId !== null"
        class="faint"
      >
        动作提案已创建，项目数据还没改；请在右侧「等着你批准的动作」里批准并执行。
      </div>
      <div v-else-if="props.card.applied" class="faint">已写入项目。</div>
    </div>

    <div v-if="props.card.state === 'failed'" class="notice err confirm-box">
      <div>{{ props.card.notice }}</div>
    </div>

    <!-- 执行轨迹：确认 / 请求发出 / 写入 / 完成，各行都带本地时刻 -->
    <ol v-if="props.card.trace.length" class="trace">
      <li
        v-for="(s, i) in props.card.trace"
        :key="`t-${props.card.key}-${i}`"
        :class="s.tone"
      >
        <span class="trace-time mono">{{ clockText(s.at) }}</span>
        <span class="trace-text">{{ s.text }}</span>
      </li>
    </ol>

    <div class="row tight">
      <button
        class="btn primary"
        :disabled="(props.card.state !== 'pending' && props.card.state !== 'failed') || !confirmReady"
        @click="emit('confirm')"
      >
        {{ props.primaryLabel }}
      </button>
      <button
        class="btn"
        :disabled="props.card.state === 'running' || props.card.state === 'confirmed'"
        @click="emit('cancel')"
      >
        取消
      </button>
    </div>
  </div>
</template>

<style scoped>
.card-pending {
  position: relative;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  padding: 12px 14px;
  border: var(--border-w) solid var(--border-strong);
  /* 左侧色条只是辅助：真正的等级判断靠上面的文字标签。 */
  border-left: 3px solid var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--bg);
  box-shadow: var(--shadow-sm);
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
}
.card-pending::after {
  content: "";
  position: absolute;
  inset: 0 0 auto;
  height: 1px;
  background: linear-gradient(90deg, var(--accent-line), transparent 72%);
  opacity: 0.55;
}
.card-pending:hover {
  border-color: var(--accent-line);
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}
.card-pending.running { border-left-color: var(--info); }
.card-pending.confirmed { border-left-color: var(--ok); }
.card-pending.failed { border-left-color: var(--danger); }
.card-title {
  font-weight: 700;
  font-size: var(--fs-md);
  line-height: 1.6;
}
.card-hint {
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.6;
}
.endpoint {
  font-size: var(--fs-xs);
  line-height: 1.6;
}
/* 破坏性操作的二次确认：文字说明 + 输入框（不靠颜色单独承载危险）。 */
.danger-confirm {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--danger, #c0392b);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px 16px;
  font-size: var(--fs-sm);
}
.confirm-box {
  display: flex;
  flex-direction: column;
  gap: var(--gap-md);
  line-height: 1.7;
}
/* 提案确认后的「批准并写入」行：与上面的回执分开，动作更醒目 */
.promote-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: var(--gap-md);
  border-top: 1px dashed var(--border);
}
.promote-row .btn { flex: none; }
/* ---- 执行轨迹（确认 → 请求发出 → 落库 → 完成） ---- */
.trace {
  list-style: none;
  margin: 0;
  padding: 0 0 0 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  border-left: 2px solid var(--border-strong);
}
.trace li {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--fg-muted);
}
.trace-time {
  flex: 0 0 auto;
  color: var(--fg-faint);
}
.trace-text {
  word-break: break-word;
}
.trace li.ok .trace-text {
  color: var(--ok);
}
.trace li.err .trace-text {
  color: var(--danger);
}
/* 与父组件同名工具类保持一致（父组件还有别处用到这些规则）。 */
.blk {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.blk-head {
  color: var(--fg-faint);
  font-weight: 700;
  font-size: var(--fs-xs);
}
.snippet {
  max-height: 7.5em;
  overflow: hidden;
}
.snippet.expanded {
  max-height: none;
}
.diffbox {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--bg-sunken);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  margin: 0;
  color: var(--fg);
}
@media (prefers-reduced-motion: reduce) {
  .card-pending { transition: none; }
}
</style>
