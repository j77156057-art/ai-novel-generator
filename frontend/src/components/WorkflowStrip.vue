<script setup lang="ts">
/**
 * 工序链进度条：助理 agent 编排的全流程走到哪一步、卡在哪儿。
 *
 * 数据来自 `GET /api/projects/{id}/workflow` —— 服务端**重新评估**出来的状态
 * （查库 + 只读规则），不是日志里的一句话：正文改过、蒸馏重跑过、提案批了，
 * 状态都会跟着变。
 *
 * 面板只做两件事：
 *   1. **显示**工序走到哪、卡在哪（两条轨：先备提示词，再写正文）；
 *   2. **处理等着你的改动**（批准 / 写进正文）—— 走的是既有的审批闸门，
 *      刻意**分两步**：先批准，再写进正文。合成一个「一键生效」就等于
 *      取消了「先看清楚改了哪儿再决定」这一步。
 *
 * 需要用户决断的地方（蒸馏用哪一档、一次几章）由对话流里的「选择框」承接，
 * 面板不重复造交互。
 */
import { computed, onMounted, ref, watch } from "vue";
import { ApiError, api } from "@/api/client";
import type {
  ActionProposalOut,
  AssistantProposal,
  WorkflowPendingProposal,
  WorkflowState,
} from "@/api/types";
import {
  actionKindLabel,
  actionProposalState,
  actionRiskLabel,
  pendingProposalTone,
  proposalStateLabel as stateLabel,
  proposalTargetLabel as targetLabel,
  workflowStages,
  workflowTracks,
} from "@/utils/workflowDisplay";
import WorkflowStageCard from "@/components/WorkflowStageCard.vue";
import { fmtDateTime } from "@/utils/datetime";

const props = defineProps<{ projectId: number }>();

const emit = defineEmits<{
  /** 阶段卡「和助理深化」：把预填提示词交给页面，不自动发送。 */
  (e: "deepen", hint: string): void;
}>();

const state = ref<WorkflowState | null>(null);
/** 等着你批准/执行的动作（agent 提的「做什么事」）。 */
const actions = ref<ActionProposalOut[]>([]);
/** 已经落定/被否掉的提案（改过什么的历史）。 */
const history = ref<AssistantProposal[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);

/** 阶段卡：按产物聚合，替代原来的固定进度条。 */
const stageViews = computed(() => workflowStages(state.value));

/** 旧后端没有 stages 时的兜底：仍按两轨展示步骤，不让面板整块空掉。 */
const tracks = computed(() =>
  state.value ? workflowTracks(state.value.steps, state.value.current_step) : [],
);

/** 等着你处理的改动。 */
const openProposals = computed<WorkflowPendingProposal[]>(
  () => state.value?.open_proposals ?? [],
);

/** 正在处理的提案 id（按钮禁用 + 转圈）。 */
const busyId = ref<number | null>(null);
/** 一句人话反馈（做完之后说什么 / 失败为什么）。 */
const notice = ref<string | null>(null);

/** 「写了正文但缺段契约」的修复状态（与提案提示分开，互不覆盖）。 */
const backfilling = ref(false);
const backfillNotice = ref<string | null>(null);

/**
 * 工序链里有没有「有正文、没段契约」的阻塞。
 *
 * 旧项目 / 先写正文后补章纲的项目会出现：契约只在落库那一刻冻结，没有修复
 * 入口时，写正文与正文审查会一直卡在「第 N 段没有对应的段契约」。
 */
const contractsMissing = computed(() =>
  (state.value?.steps ?? []).some(
    (s) =>
      s.state === "blocked" &&
      // 兼容旧后端文案（段契约）与新文案（段落基准）。
      /段契约|段落基准/.test(s.reason || ""),
  ),
);

/** 按当前时间线补齐缺的段契约：只补规划指针，不改正文。 */
async function backfillContracts(): Promise<void> {
  if (!props.projectId || backfilling.value) return;
  backfilling.value = true;
  backfillNotice.value = null;
  try {
    const res = await api.backfillSegmentContracts(props.projectId);
    if (res.filled.length) {
      const segs = res.filled.map((x) => `第 ${x.segment_no} 段`).join("、");
      backfillNotice.value = `已补段落基准：${segs}（正文未改动）。`;
    } else if (res.reason === "no_timeline") {
      backfillNotice.value = "还没有可用的时间线节点：先规划世界线，再补段落基准。";
    } else if (res.reason === "short_work") {
      backfillNotice.value = "短篇没有段落基准，这步不适用。";
    } else {
      backfillNotice.value = "没有需要补的段落基准。";
    }
    await load();
  } catch (err) {
    backfillNotice.value = errorText(err);
  } finally {
    backfilling.value = false;
  }
}
/** 展开了改动细节的提案 id。 */
const openDiffId = ref<number | null>(null);
/** 改动细节（按提案 id 存 diff 文本）。 */
const diffs = ref<Record<number, string>>({});

/** 改哪儿 + 什么状态（人话；不出现 target_kind / status 这类内部名）。 */
function proposalTargetLabel(targetKind: string): string {
  return targetLabel(targetKind);
}

function proposalStateLabel(status: string): string {
  return stateLabel(status);
}

/** 展开了哪条历史改动的 diff。 */
const openHistoryDiffId = ref<number | null>(null);

/** 改动历史默认收起：它只是「查账用」的，展开会把下面的对话框顶下去。 */
const showHistory = ref(false);

function toggleHistoryDiff(proposal: AssistantProposal): void {
  openHistoryDiffId.value = openHistoryDiffId.value === proposal.id ? null : proposal.id;
}

/** 时间：只到分钟（够人认「什么时候改的」），按中文习惯显示。 */
const fmtWhen = fmtDateTime;

async function load(): Promise<void> {
  if (!props.projectId) return;
  loading.value = true;
  try {
    state.value = await api.getWorkflow(props.projectId);
    // 动作提案与文本提案**分两张表**：一个说「改哪儿」，一个说「做什么事」。
    const list = await api.listActionProposals(props.projectId);
    actions.value = list.proposals.filter(
      (p) => p.status === "pending" || p.status === "approved",
    );
    // 改动历史：已落定/被否掉的提案。上面那节只列「还等你处理」的，
    // 批完就没影了 —— 改过什么、为什么改，得留得住。
    const done = await api.listProposals(props.projectId, null, 20);
    history.value = (done.proposals ?? []).filter(
      (p) => p.status !== "pending" && p.status !== "approved",
    );
    error.value = null;
  } catch (err) {
    error.value = errorText(err);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
watch(() => props.projectId, load);
defineExpose({ load });

/** 把后端的报错翻成人话。 */
function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    const detail = err.detail;
    if (err.status === 409) {
      if (detail && typeof detail === "object") {
        const message = (detail as Record<string, unknown>).message;
        if (typeof message === "string" && message) return message;
      }
      return "要改的内容已经被改动过了，这条建议需要重新提一次。";
    }
    if (typeof detail === "string" && detail) return detail;
    return `没办成（${err.status}）。`;
  }
  return err instanceof Error ? err.message : String(err);
}

/** 展开/收起改动细节（只读：拉提案详情，不动任何东西）。 */
async function toggleDiff(proposal: WorkflowPendingProposal): Promise<void> {
  if (openDiffId.value === proposal.id) {
    openDiffId.value = null;
    return;
  }
  openDiffId.value = proposal.id;
  if (diffs.value[proposal.id] !== undefined) return;
  try {
    const detail = await api.getProposal(proposal.id);
    diffs.value = { ...diffs.value, [proposal.id]: detail.proposal.diff || "没有改动细节" };
  } catch (err) {
    diffs.value = { ...diffs.value, [proposal.id]: errorText(err) };
  }
}

/**
 * 处理一条改动。三步各自独立，不合并：
 *   approve —— 批准（只改状态，正文一个字不动）
 *   apply   —— 写进正文（唯一会改业务表的一步）
 *   reject  —— 拒绝（终态）
 */
async function act(
  proposal: WorkflowPendingProposal,
  action: "approve" | "apply" | "reject",
): Promise<void> {
  busyId.value = proposal.id;
  notice.value = null;
  try {
    if (action === "approve") {
      const res = await api.approveProposal(proposal.id);
      notice.value = res.note ?? "已批准。正文还没改 —— 要写进去再点一次「写进正文」。";
    } else if (action === "apply") {
      const res = await api.applyProposal(proposal.id);
      notice.value = "已写进正文。";
    } else {
      const res = await api.rejectProposal(proposal.id);
      notice.value = res.note ?? "已拒绝，这条不会再动。";
    }
    await load();
  } catch (err) {
    notice.value = errorText(err);
  } finally {
    busyId.value = null;
  }
}

/** 这条改动现在该点什么按钮（由状态决定，不由前端自由发挥）。 */
function actionFor(proposal: WorkflowPendingProposal): "approve" | "apply" {
  return proposal.status === "approved" ? "apply" : "approve";
}

/**
 * 这条动作现在该点什么按钮（由状态决定，不由前端自由发挥）。
 *
 * 单独一个函数是为了类型安全：状态里的 "none"（没有可点的动作）不能直接
 * 传给执行函数 —— 模板里的 v-if 不做类型收窄。
 */
function primaryAction(proposal: ActionProposalOut): "approve" | "apply" {
  return actionProposalState(proposal).action === "apply" ? "apply" : "approve";
}

/**
 * 处理一个**动作**提案（agent 提的「做什么事」）。
 *
 * 同样分两步：批准 → 执行。批准**不执行**那个动作（审批是人的判断，
 * 执行是系统的动作）；合成一步就取消了「先看清楚要做什么再决定」。
 */
async function actAction(
  proposal: ActionProposalOut,
  action: "approve" | "apply" | "reject",
): Promise<void> {
  busyId.value = proposal.id;
  notice.value = null;
  try {
    if (action === "approve") {
      const res = await api.approveActionProposal(proposal.id);
      notice.value = res.note ?? "已批准。动作还没执行 —— 要执行再点一次。";
    } else if (action === "apply") {
      const res = await api.applyActionProposal(proposal.id);
      notice.value = res.note ?? "已执行。";
    } else {
      const res = await api.rejectActionProposal(proposal.id);
      notice.value = res.note ?? "已拒绝，这条不会再动。";
    }
    await load();
  } catch (err) {
    notice.value = errorText(err);
  } finally {
    busyId.value = null;
  }
}
</script>

<template>
  <section class="card wf-strip">
    <div class="card-title">
      作品阶段
      <span class="row tight">
        <button class="link-btn" :disabled="loading" @click="load">
          {{ loading ? "刷新中…" : "刷新" }}
        </button>
      </span>
    </div>

    <div v-if="error" class="notice err">{{ error }}</div>
    <div v-else-if="!state" class="muted">读取工序状态…</div>

    <template v-else>
      <p class="wf-progress-note" :title="state.summary">{{ state.summary }}</p>

      <!-- 阶段卡：按产物聚合，不再是固定排序的百分比进度条。 -->
      <div v-if="stageViews.length" class="wf-stages">
        <WorkflowStageCard
          v-for="view in stageViews"
          :key="view.stage.id"
          :view="view"
          :project-id="props.projectId"
          @deepen="emit('deepen', $event)"
        />
      </div>

      <!-- 旧后端没有 stages：回退成紧凑步骤列表，不伪造阶段。 -->
      <div v-else class="wf-legacy">
        <div v-for="track in tracks" :key="track.id" class="wf-legacy-track">
          <span class="faint">{{ track.title }}</span>
          <span
            v-for="item in track.steps"
            :key="item.step.id"
            class="wf-step"
            :class="[item.tone, { 'wf-current': item.current }]"
            :title="`${item.step.title}｜${item.step.reason}`"
          >{{ item.step.title }} · {{ item.label }}</span>
        </div>
      </div>

      <!-- 有正文缺段落基准：给一个明确的修复入口，补的是规划指针，不动正文。 -->
      <div v-if="contractsMissing" class="row tight" style="margin-top: 6px">
        <span class="faint">有正文缺段落基准，正文审查没有对照依据。</span>
        <button class="link-btn" :disabled="backfilling" @click="backfillContracts">
          {{ backfilling ? "补段落基准中…" : "补段落基准（不改正文）" }}
        </button>
      </div>
      <p v-if="backfillNotice" class="notice info">{{ backfillNotice }}</p>

      <div v-if="state.needs_decision" class="notice info">
        需要你定：{{ state.needs_decision.title }} —— {{ state.needs_decision.question }}
      </div>
    </template>
  </section>

  <!-- 等着你处理的改动：批准与「写进正文」刻意分两步，
       先看清楚改了哪儿，再决定要不要生效。 -->
  <section v-if="openProposals.length" class="card wf-strip">
    <div class="card-title">等着你处理的改动（{{ openProposals.length }}）</div>

    <div v-for="p in openProposals" :key="p.id" class="wf-proposal">
      <div class="wf-proposal-head">
        <span class="wf-proposal-target">{{ p.target }}</span>
        <span class="wf-proposal-risk" :class="pendingProposalTone(p)">{{ p.risk }}</span>
        <span v-if="p.status === 'approved'" class="wf-proposal-risk warn">已批准，待写进正文</span>
      </div>
      <div v-if="p.reason" class="wf-proposal-reason">{{ p.reason }}</div>

      <div class="row tight wf-proposal-actions">
        <button class="link-btn" @click="toggleDiff(p)">
          {{ openDiffId === p.id ? "收起改动" : "看改动" }}
        </button>
        <button
          class="link-btn"
          :disabled="busyId === p.id"
          @click="act(p, actionFor(p))"
        >
          {{ busyId === p.id
            ? "处理中…"
            : actionFor(p) === "approve" ? "批准" : "写进正文" }}
        </button>
        <button
          v-if="p.status === 'pending'"
          class="link-btn"
          :disabled="busyId === p.id"
          @click="act(p, 'reject')"
        >
          拒绝
        </button>
      </div>

      <pre v-if="openDiffId === p.id" class="wf-diff">{{ diffs[p.id] ?? "读取中…" }}</pre>
    </div>

    <div v-if="notice" class="notice info">{{ notice }}</div>
  </section>

  <!-- 等着你批准的动作（agent 提的「做什么事」）。
       与上面那节是**两回事**：那节是「改哪些字」，这节是「做什么事」；
       措辞也不同（这里说「批准 / 执行」，不说「写进正文」）。 -->
  <section v-if="actions.length" class="card wf-strip">
    <div class="card-title">等着你批准的动作（{{ actions.length }}）</div>

    <div v-for="a in actions" :key="a.id" class="wf-proposal">
      <div class="wf-proposal-head">
        <span class="wf-proposal-target">{{ actionKindLabel(a.kind) }}</span>
        <span class="wf-proposal-risk">{{ actionRiskLabel(a.risk_level) }}</span>
        <span class="wf-proposal-risk warn">{{ actionProposalState(a).label }}</span>
      </div>
      <div class="wf-proposal-reason">{{ a.title }}</div>
      <div v-if="a.precondition_note" class="wf-proposal-reason muted">
        前提：{{ a.precondition_note }}
      </div>

      <div class="row tight wf-proposal-actions">
        <button
          v-if="actionProposalState(a).action !== 'none'"
          class="link-btn"
          :disabled="busyId === a.id"
          @click="actAction(a, primaryAction(a))"
        >
          {{ busyId === a.id
            ? "处理中…"
            : actionProposalState(a).action === "approve" ? "批准" : "执行" }}
        </button>
        <button
          v-if="a.status === 'pending'"
          class="link-btn"
          :disabled="busyId === a.id"
          @click="actAction(a, 'reject')"
        >
          拒绝
        </button>
      </div>
    </div>

    <div v-if="notice" class="notice info">{{ notice }}</div>
  </section>

  <!-- 改动历史：批完/否掉的提案留个底 —— 改过什么、为什么改、什么时候改的。
       默认收起：它只是「查账用」的，展开会把下面的对话框顶下去。 -->
  <section v-if="history.length" class="card wf-strip">
    <div class="card-title">
      改动历史（{{ history.length }}）
      <button class="link-btn" @click="showHistory = !showHistory">
        {{ showHistory ? "收起" : "展开" }}
      </button>
    </div>

    <template v-if="showHistory">
    <div v-for="p in history" :key="p.id" class="wf-proposal">
      <div class="wf-proposal-head">
        <span class="wf-proposal-target">{{ proposalTargetLabel(p.target_kind) }}</span>
        <span class="wf-proposal-risk">{{ proposalStateLabel(p.status) }}</span>
        <span v-if="p.created_at" class="faint" style="font-size: var(--fs-xs)">
          {{ fmtWhen(p.created_at) }}
        </span>
      </div>
      <div v-if="p.reason" class="wf-proposal-reason">{{ p.reason }}</div>

      <div class="row tight wf-proposal-actions">
        <button
          v-if="p.diff"
          class="link-btn"
          @click="toggleHistoryDiff(p)"
        >
          {{ openHistoryDiffId === p.id ? "收起改动" : "看改了什么" }}
        </button>
      </div>

      <pre v-if="openHistoryDiffId === p.id" class="wf-diff">{{ p.diff }}</pre>
    </div>
    </template>
  </section>
</template>

<style scoped>
.wf-strip {
  margin-bottom: 16px;
}

/* 阶段卡：按产物展示，不再有固定排序的进度条。 */
.wf-stages {
  margin-top: 8px;
}
/* 旧后端回退：紧凑步骤列表，至少还能看「走到哪、卡在哪」。 */
.wf-legacy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}
.wf-legacy-track {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

/* ---------- 写作进度：总进度条 + 两条轨的分段细条 ---------- */
.wf-progress {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wf-progress-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.wf-progress-label {
  font-family: var(--font-display);
  font-size: var(--fs-md);
  font-weight: 700;
  letter-spacing: 0.02em;
}
.wf-progress-pct {
  color: var(--accent-ink);
  font-size: var(--fs-sm);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.wf-pct-compact {
  color: var(--accent-ink);
  font-family: var(--font-mono, monospace);
  font-size: var(--fs-2xs);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.wf-progress-bar {
  height: 8px;
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  border: var(--border-w) solid var(--border);
  overflow: hidden;
}
.wf-progress-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--accent) 0%, var(--accent-hover) 100%);
  transition: width 0.4s var(--ease-out-quart);
}
/* 卡住时不改整条的颜色：朱砂本身就是品牌色，再变红会让人分不清
   「正常在写」和「出问题了」。卡点只标在对应那一段，并写进下面那句话。 */
.wf-blocked-flow .wf-progress-pct {
  color: var(--danger);
}

.wf-lanes {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wf-lane {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.wf-lane-title {
  flex: none;
  width: 6.4em;
  white-space: nowrap;
}
.wf-lane-segs {
  flex: 1 1 auto;
  display: flex;
  gap: 3px;
  min-width: 0;
}
/* 一段 = 一道工序。比一排圆点更像「阅读进度」，也更容易看出还剩几段。
   未做的段也要有形状（浅底 + 细描边），否则在米色卡片上会被读成「空隙」。 */
.wf-seg {
  flex: 1 1 0;
  height: 8px;
  border-radius: 3px;
  background: var(--bg-sunken);
  border: 1px solid var(--border);
}
.wf-seg.wf-done {
  background: var(--accent);
  border-color: var(--accent);
}
.wf-seg.wf-pending {
  background: var(--bg-sunken);
  border-color: var(--border-strong);
}
.wf-seg.wf-blocked {
  background: var(--danger);
  border-color: var(--danger);
}
.wf-seg.wf-skip {
  background: transparent;
  border-color: var(--border-strong);
  border-style: dashed;
}
/* 当前该动的那一段：描边而不是换色，色相仍表示状态。 */
.wf-seg-current {
  outline: 2px solid var(--accent-line);
  outline-offset: 1px;
}
.wf-lane-count {
  flex: none;
  color: var(--fg-faint);
  font-variant-numeric: tabular-nums;
}
.wf-progress-note {
  margin: 0;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.6;
}
.wf-blocked-flow .wf-progress-note {
  color: var(--danger);
}

.wf-track-row + .wf-track-row {
  margin-top: 10px;
}

.wf-track-title {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  margin-bottom: 4px;
}

.wf-steps {
  flex-wrap: wrap;
  gap: 6px;
}

.wf-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-full);
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--fg-muted);
}

.wf-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border-strong);
}

.wf-done .wf-dot {
  background: var(--ok);
}

.wf-pending .wf-dot {
  background: var(--accent);
}

.wf-blocked .wf-dot {
  background: var(--danger);
}

.wf-skip {
  opacity: 0.5;
}

/* 当前该动的那一步：描边 + 底色，不只靠颜色区分。 */
.wf-current {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-weight: 600;
}

.wf-state {
  opacity: 0.75;
  font-size: var(--fs-xs);
}

.wf-summary {
  margin-top: 10px;
  font-size: var(--fs-sm);
  color: var(--muted, rgba(127, 127, 127, 0.95));
}

/* ——— 等着你处理的改动 ——— */
.wf-proposal {
  padding: 10px 0;
  border-top: 1px solid var(--line, rgba(127, 127, 127, 0.18));
}

.wf-proposal:first-of-type {
  border-top: none;
  padding-top: 2px;
}

.wf-proposal-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.wf-proposal-target {
  font-weight: 600;
}

.wf-proposal-risk {
  font-size: var(--fs-xs);
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid var(--line, rgba(127, 127, 127, 0.25));
}

.wf-proposal-risk.err {
  border-color: var(--err, #d4574f);
  color: var(--err, #d4574f);
}

.wf-proposal-risk.warn {
  border-color: var(--warn, #c08a2e);
  color: var(--warn, #c08a2e);
}

.wf-proposal-reason {
  margin-top: 4px;
  font-size: var(--fs-sm);
}

.wf-proposal-actions {
  margin-top: 6px;
}

.wf-diff {
  margin-top: 6px;
  padding: 8px 10px;
  max-height: 260px;
  overflow: auto;
  background: rgba(127, 127, 127, 0.08);
  border-radius: 6px;
  font-size: var(--fs-xs);
  white-space: pre-wrap;
}
</style>
