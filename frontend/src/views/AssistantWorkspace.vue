<script setup lang="ts">
defineOptions({ name: "AssistantWorkspace" });
import {useStoryCheck} from "@/composables/useStoryCheck";
/**
 * 助手工作台（Assistant Workspace）—— 只有一条对话流。
 *
 * 路由：/projects/:id/assistant（项目级资源，与 /projects/:id 并列）。
 *
 * 形态（2026-10-14 产品决策）：
 *   助手**只提供问答框**。诊断 / 日志分析 / 三类审核不是六个并排的操作
 *   面板，而是 agent 自己判断「这次需要」时调用的只读能力 —— 让用户去
 *   手动点「跑诊断」等于把调度权交回给人，助手就退化成了遥控器。
 *   所以后端把这些能力注册成 read_only 工具，前端只负责把它们跑出来的
 *   issues 展示在回答里（复用 AssistantIssueList）。
 *
 * 唯一的例外是**写操作**。agent 不得自行 apply 提案或触发生成，但它可以
 * 「提出」：回答里附一张 pending_actions 卡片，由用户点确认才执行。
 * 这是本文件除问答之外唯一的一处交互 —— 没有第二套表单。
 *
 * 三条产品红线在界面上的落点：
 *   1. 写操作必须人确认：卡片只有「确认 / 取消」两个按钮，服务端下发什么
 *      endpoint + body，前端就原样发什么（见 api/client.ts
 *      `assistantRunPendingAction`），前端不参与请求构造。
 *   2. 危险程度必须可见：覆盖型动作（重写已有段）与追加型动作（新建提案、
 *      续写）用**文字 + 色标双编码**区分，不能只靠颜色。
 *   3. 漂移即失效：确认时撞 409(stale) 明确说「目标已被改动」，而不是笼统
 *      弹一句「操作失败」。
 *
 * 与后端的契约：POST /api/assistant/qa。诊断 / 日志 / 审核结果通过响应里的
 * `issues` 回来（agent 自主调的只读工具），待确认写操作通过
 * `pending_actions` 回来。
 */
import { computed, provide, nextTick, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ApiError, api, WritingCancelled } from "@/api/client";
import { consentForCurrentPage } from "@/utils/ensembleConsent";
import type { ExecEvent, ExecPhase, ExecStep } from "@/api/types";
import { applyExecEvent, emptyExecState, settleExecState, type ExecState } from "@/utils/execEvents";
import ExecActivity from "@/components/ExecActivity.vue";
import AssistantActionCard from "@/components/AssistantActionCard.vue";
import AuthorialProposalChatCards from "@/components/AuthorialProposalChatCards.vue";
import AssistantDataChips from "@/components/AssistantDataChips.vue";
import AssistantDataDetail from "@/components/AssistantDataDetail.vue";
import AssistantGenerationCard from "@/components/AssistantGenerationCard.vue";
import type { DataChip, DataChipKind } from "@/components/assistantDataTypes";
import AssistantComposer from "@/components/AssistantComposer.vue";
import AssistantContextPanel from "@/components/AssistantContextPanel.vue";
import AssistantMemoryDrawer from "@/components/AssistantMemoryDrawer.vue";
import AssistantIssueList from "@/components/AssistantIssueList.vue";
import { creativeFeedbackKey, generationTarget, useCreativeFeedback, type FeedbackTarget } from "@/composables/useCreativeFeedback";
import CreativeFeedbackPanel from "@/components/CreativeFeedbackPanel.vue";
import {
  PanelLeft, PanelRight, Menu, Plus, Ellipsis, Feather, ArrowUpRight, ArrowDown,
  BookOpenText, Check, Copy, Quote, Search, X, Trash2, MessagesSquare,
  ChevronRight, PencilLine, LoaderCircle, Settings2, History,
} from "@lucide/vue";
import AssistantWizardResult from "@/components/AssistantWizardResult.vue";
import ChapterOpeningPicker from "@/components/ChapterOpeningPicker.vue";
import InlineChapterCard from "@/components/InlineChapterCard.vue";
import AssistantDistillProgress from "@/components/AssistantDistillProgress.vue";
import WizardStepCard from "@/components/WizardStepCard.vue";
import WizardPlanDebug from "@/components/WizardPlanDebug.vue";
import WritingProgressAside from "@/components/WritingProgressAside.vue";
import WritingPanel from "@/components/WritingPanel.vue";
import ThinkingQuickSelect from "@/components/ThinkingQuickSelect.vue";
import ProjectNav from "@/components/ProjectNav.vue";
import { useLlmConfig } from "@/composables/useLlmConfig";
import { useDistillPolling } from "@/composables/useDistillPolling";
import { useProposalApproval } from "@/composables/useProposalApproval";
import { createAttachmentDraft } from "@/utils/assistantAttachments";
import {
  claimKindLabel,
  ingestAttachmentResultText,
  toolFallbackNoticeText,
  wizardActionLabel,
  wizardTargetLabel,
} from "@/utils/assistantDisplay";
import { canAutoRunCreativeAction } from "@/utils/creativeExecution";
import { errorText as textOf } from "@/utils/errors";
import { renderMarkdown } from "@/utils/markdown";
import { useSidebarCollapse } from "@/utils/sidebarCollapse";
import { buildHistorySubAgentEvents, buildSubAgentEvents, mergeSubAgentEvents, type SubAgentEvent } from "@/utils/subAgentEvents";
// import removed: 阶段卡不再用线性进度条
import { useModalResize } from "@/utils/useModalResize";
import {
  HISTORY_MAX_TURNS,
  MAX_SESSIONS,
  activeSessionKeyFor,
  collapseRepeatedBlocks,
  historyKeyFor,
  migrateLegacyHistory,
  newSessionId,
  nextActiveAfterDelete,
  readStoredSessions,
  sessionPreview,
  sessionTimeLabel,
  sessionTitleFromTurns,
  sessionsKeyFor,
  trimEvidence,
  type ChatSession,
  type StoredExecSnapshot,
  type StoredTurn,
} from "./assistantChatHistory";
import {
  ASSISTANT_MODE_META,
  hasAssistantPrefs,
  loadAssistantPrefs,
  saveAssistantPrefs,
  shouldStartWizard,
  type AssistantMode,
} from "@/utils/assistantMode";
import type {
  AssistantEvidence,
  AssistantIssue,
  AssistantMemory,
  AssistantPendingAction,
  AssistantQaRequest,
  AssistantQaResponse,
  AssistantQaStagnation,
  AssistantAttachmentPlan,
  AssistantThinking,
  AssistantToolTraceItem,
  AssistantUnsupportedClaim,
  AssistantWebSearchMeta,
  AssistantWebSource,
  AttachmentCleaningPreview,
  ChapterOpeningOption,
  DistillPlanResponse,
  GenerationOut,
  GenerationSentence,
  GenrePackDraft,
  ProjectOut,
  ProjectSummary,
  WritingProgress,
  WizardActionEcho,
  WizardCard,
  WizardCommitResult,
  WizardMessage,
  WizardNotice,
  WizardNoticePayload,
  WizardQuestion,
  WizardSayResponse,
  WizardSessionView,
  WorkflowState,
} from "@/api/types";

const route = useRoute();
const router = useRouter();
const projectId = Number(route.params.id);
const {status:storyCheckStatus,afterChapter}=useStoryCheck(projectId);
const badId = !Number.isInteger(projectId) || projectId <= 0;

// 协作模式与 AI 接管：按项目存本机，刷新/重开页面后保持上次选择。
const savedPrefs = loadAssistantPrefs(projectId);
//: 用户显式选过模式/接管时，本机偏好优先；后端会话里的旧值不能覆盖它。
const hasSavedPrefs = hasAssistantPrefs(projectId);
const assistantMode = ref<AssistantMode>(savedPrefs.mode);
const autoPilot = ref(savedPrefs.autoPilot);
//: AI 接管只自动推进单张安全续写或蒸馏卡，覆盖正文与其他写入保留用户确认。
const MODE_OPTIONS = (Object.keys(ASSISTANT_MODE_META) as AssistantMode[]).map(
  (key) => ({ key, ...ASSISTANT_MODE_META[key] }),
);
watch([assistantMode, autoPilot], () => {
  saveAssistantPrefs(projectId, {
    mode: assistantMode.value,
    autoPilot: autoPilot.value,
  });
});

// 页头：项目名 + 三个模型的生效徽标（一眼看出生成 / 助手 / 蒸馏是三件事）
const project = ref<ProjectOut | null>(null);
//: 项目 404：主区域也要明确报错并禁用输入，不能只剩右栏一条提示。
const projectMissing = ref(false);
// 写作台的「当前作品」切换器：只做导航，不在这里改项目数据。
const bookOptions = ref<ProjectSummary[]>([]);
const bookSwitcherVisible = computed(
  () => bookOptions.value.length > 1
    && bookOptions.value.some((b) => b.id === projectId),
);

async function loadBookOptions(): Promise<void> {
  try {
    bookOptions.value = await api.listProjects();
  } catch {
    bookOptions.value = [];
  }
}

function switchBook(event: Event): void {
  const id = Number((event.target as HTMLSelectElement).value);
  if (!Number.isFinite(id) || id === projectId) return;
  router.push(`/projects/${id}/assistant`);
}
const { rolesReady, roleConfig, load: loadLlm } = useLlmConfig();

const writerCfg = computed(() => roleConfig("writer"));
const assistantCfg = computed(() => roleConfig("assistant"));
const distillerCfg = computed(() => roleConfig("distiller"));

/** 「打开设置」直达唯一的模型设置入口（/settings）；此前是开一个全局弹窗。 */
function openModelSettings(): void {
  void router.push("/settings");
}

/** 页头「⋯ 更多」菜单：点任一项就收起，避免遮挡对话。 */
function closeChatMore(event: MouseEvent): void {
  const details = (event.currentTarget as HTMLElement | null)?.closest("details");
  if (details) details.open = false;
}

// ==================================================================
// 对话流的数据形状
// ==================================================================

/** 一张待确认卡片在**本地**的生命周期（服务端只管内容，不管这个）。 */
type CardState = "pending" | "running" | "confirmed" | "failed";

/** 卡片执行轨迹的一行（本地时间轴，不落库）。 */
interface TraceStep {
  at: number;
  text: string;
  tone: "info" | "ok" | "err";
}

interface ActionCard {
  /** 卡片在本次会话内的稳定 key（不用数组下标：删卡片不会让 key 串位）。 */
  key: string;
  action: AssistantPendingAction;
  state: CardState;
  /** detail 摊平后的展示行（收到时就摊好，避免模板里每次渲染重算）。 */
  rows: DetailRow[];
  /** 执行结果 / 失败原因（给人看的一句话）。 */
  notice: string;
  /** 执行成功后拿到的响应体，原样存下便于对账。 */
  result: Record<string, unknown> | null;
  /** 提案类卡片：是否已经「批准并写入」（写入后按钮收起）。 */
  applied?: boolean;
  /** 执行轨迹：确认时刻起按真实事件追加（见 pollCardTrace）。 */
  trace: TraceStep[];
  /** 点下确认的时刻（毫秒）；未执行为 null，用于算「已等待」。 */
  startedAt: number | null;
  /** 确认后第一次读到的已落库段数；之后变大 = 本次正文落库。 */
  baseCount: number | null;
  /** 已经记过「正文落库」步，避免每 2 秒重复追加。 */
  sawLanding: boolean;
  /** 后端是否提供进度端点；旧后端 404 时为 false，停止轮询。 */
  traceSupported: boolean;
  /** 写作卡片：生成/定位到的段号（点开面板时直接跳过去）。 */
  segmentNo?: number | null;
  generationId?: number | null;
  textVersion?: string | null;
  feedbackIndex?: number;
  /** 写作卡片：正文开头预览（只用于卡片展示，完整正文在写作面板）。 */
  preview?: string;
  /** 写作卡片进度：已收到字数 / 已等待秒数 / 目标字数。 */
  progressChars?: number;
  progressSeconds?: number;
  progressTarget?: number;
  progressReasoning?: number;
  /** 作者 Agent 当前阶段标签（旧后端不发 stage 时为 undefined）。 */
  progressStage?: string;
  /** 真实进度 0–100（写作面板按阶段+字数算好后回传）。 */
  progressPercent?: number;
  /** 从本机历史恢复的卡片：点开只查看，不自动重新生成。 */
  restored?: boolean;
}

interface Turn {
  /** 消息唯一 key。 */
  key: string;
  role: "user" | "assistant";
  text: string;
  /** user 侧：这条消息带上的附件（只回显文件名，不参与请求构造）。 */
  attachments?: { key: number; filename: string }[];
  /** assistant 侧：本次调用的出参（user 消息为 null）。 */
  answer: string;
  evidence: AssistantEvidence[];
  /** 联网检索来源（Phase 1：Tavily）。 */
  webSources?: AssistantWebSource[];
  /** 本轮联网检索的元信息（含清洗掉多少条低质结果）。 */
  webSearch?: AssistantWebSearchMeta | null;
  /** 本轮模型在正文前的推理留痕（只有真实发生推理才有值）。 */
  thinking?: AssistantThinking | null;
  issues: AssistantIssue[];
  rulesEvaluated: string[];
  confidence: number;
  agentRunId: number;
  cards: ActionCard[];
  autonomy?: AssistantQaResponse["autonomy"];
  /** 本次取证的执行方式（旧后端不返回 → 空串，不显示相关提示）。 */
  toolMode: "model" | "deterministic" | "chat" | "";
  /** 模型自主调用的工具轨迹（确定性路径为空数组）。 */
  toolTrace: AssistantToolTraceItem[];
  /** 工具循环实际步数（0 = 旧后端未返回 / 未走模型工具路径）。 */
  toolSteps: number;
  /** 收尾是否靠最后一步强制完成（true = 步数用满）。 */
  forcedWrapUp: boolean;
  /** 工具名 → 结果体（只用来给人看「拿到了什么」，不参与任何请求构造）。 */
  toolResults: Record<string, unknown>;
  /** 回落原因（仅确定性路径非空）。 */
  toolFallbackReason: string;
  /** 打转检测汇总（旧后端不返回 → null，不显示相关提示）。 */
  stagnation: AssistantQaStagnation | null;
  /** 无据断言（旧后端不返回 → 空数组，不显示警示）。 */
  unsupportedClaims: AssistantUnsupportedClaim[];
  /**
   * assistant 侧：本次问答读了哪些附件、是否由模型规划。
   *
   * 与 user 侧的 `attachments`（用户带上来的文件名）不是一回事：那个是
   * 本地草稿回显，这个是后端 `attachment_chat.run_attachment_tools` 的
   * 规划结果（公开元数据，不含 preview）。旧后端不返回 → null。
   */
  attachmentPlan?: AssistantAttachmentPlan | null;
  error: string | null;
  loading: boolean;
  /** 正在接收流式回答：正文逐字追加，光标闪烁，不显示「展开全文」。 */
  streaming?: boolean;
  /** 上次刷新/关页时仍在流式：恢复后标注「内容不完整」，不伪装成完整回答。 */
  interrupted?: boolean;
  /** 后端在正文前下发的读取步骤（检索过程）；比 evidence 反推更及时。 */
  liveSteps?: AgentStep[];
  /** 本轮真实执行步数（`exec_event.tool`，按 seq 去重排序；upgrade2 / U-A）。 */
  execSteps?: ExecStep[];
  /** 本轮执行阶段（`exec_event.phase`）。 */
  phase?: ExecPhase;
  /** 已收到的 `exec_event.seq`：同一 seq 重复到达丢弃（VA5）。 */
  execSeen?: Record<number, boolean>;
  /** 最近一条带 thinking 的 `exec_event`（心跳）。 */
  execThinking?: { chars: number; elapsed_ms: number } | null;
  /** 本轮耗时（ms）：取最后一次 `exec_event.at_ms`。 */
  durationMs?: number | null;
  /** 最近一条 `exec_event.message`（真实阶段说明 / 降级原因）。 */
  execMessage?: string | null;
  /** 收尾事件携带的待确认数；done 后仍可读。 */
  pendingCount?: number | null;
  /** 正文开始前拿到的证据条数：用于提前显示证据徽标。 */
  liveEvidenceCount?: number;
  /** 创作引导的一步（卡片）；与普通问答互斥。 */
  wizard?: WizardStepState | null;
  /**
   * 系统追加的过程消息（如生成完主动问「哪里要改」）：只承载文字，
   * 不参与「最新正常回答」的判定（计划卡不应挂到它下面）。
   */
  synthetic?: boolean;
  /** 引导里的一次「追问/没听懂」：只有解释文字，没有卡片，也不推进流程。 */
  note?: boolean;
  /** 引导里助理真的改了一次配置（mode=action）：回执前后值 + 可撤销。 */
  action?: WizardActionEcho | null;
  /** 撤销这次写操作用的审计 id；null = 不可撤销或已撤销。 */
  undoId?: number | null;
  /** 后端声明的可撤销性（触发蒸馏等为 false）。 */
  undoable?: boolean;
  undoBusy?: boolean;
  undoDone?: boolean;
  /** 引导提交后的执行结果（大纲 / 已就绪 / 已写完 / 角色模式）。 */
  wizardResult?: WizardCommitResult | null;
  /**
   * 一条持久化通知（完成回执 / 疑似卡住提醒）。
   *
   * 与 `wizard` 互斥：通知是后端在任务结束时写进 `wizard_notices` 的，
   * 前端轮询到就变成一条助手气泡，然后 ack 标掉。
   */
  notice?: WizardNotice | null;
  /**
   * 自动调研出的流派方法包草稿（尚未启用）。
   *
   * 后端在「题材答完且没有专属方法包」时后台联网研究，存成 draft 并写一条
   * `genre_pack_draft` 对话消息。这里渲染成一张「启用 / 先不用」气泡：
   * 点启用才真正参与构思/排纲/写正文。
   */
  packDraft?: GenrePackDraft | null;
  /** 从本地历史恢复的消息：只读文本，不挂任何可交互卡片。 */
  historical?: boolean;
  /** 对话内联章节卡：只存生成段引用，正文从 generations 读。 */
  chapter?: {
    generationId: number;
    segmentNo: number;
    chapterRange: string | null;
    chars: number;
  };
}

interface WizardStepState {
  question: WizardQuestion;
  /** 已作答的选项文案；有值时卡片收起成一行。 */
  answeredLabel: string | null;
  busy: boolean;
  /** 已翻页/已回退的历史卡片：只读，防止重复提交。 */
  disabled: boolean;
  /** 用户主动退出引导：题卡保留只做记录，不再提供任何操作。 */
  cancelled?: boolean;
}

// ==================================================================
// 会话状态
// ==================================================================

const turns = ref<Turn[]>([]);
const progressVisible = ref(false);
const restoringConversation = ref(true);
const sessionFilter = ref("");

/** 右栏「子 Agent」事件：把每轮模型调用过的工具摊平成一条条对话记录。 */
/** 落库的子 Agent 执行记录：刷新/重开页面后仍能看到历史输出。 */
const historySubAgents = ref<SubAgentEvent[]>([]);

async function loadSubAgentHistory(): Promise<void> {
  try {
    const res = await api.listToolInvocations(projectId, 30);
    historySubAgents.value = buildHistorySubAgentEvents(res.items);
  } catch {
    // 历史读取失败不影响当前对话；本地实时的子 Agent 仍然可见。
    historySubAgents.value = [];
  }
}

const subAgentEvents = computed(() =>
  mergeSubAgentEvents(
    buildSubAgentEvents(turns.value),
    historySubAgents.value,
  ),
);

// 每轮问答结束后记录才落库：等 loading 全部结束再刷新一次历史，
// 避免与实时事件重复（key 已按 run_id:seq 对齐）。
watch(
  () => turns.value.some((turn) => turn.loading),
  (loading, wasLoading) => {
    if (wasLoading && !loading) void loadSubAgentHistory();
  },
);
/** 请求进行中禁止重复提交；卡片执行中的按钮单独由各自 state 控制。 */
const sending = ref(false);
const streamEl = ref<HTMLElement | null>(null);

/**
 * 附件草稿区。
 *
 * 上传只落到项目暂存区（`POST /api/assistant/attachments`），**不写库**；
 * 真正的「投放」必须由问答返回的待确认卡在用户点确认后触发 —— 本组件
 * 从不直接调投放端点，也不替用户决定「剔除混书」。
 */
const composerRef = ref<InstanceType<typeof AssistantComposer> | null>(null);

/** 阶段卡「和助理深化」：只把预填提示词写进输入框并聚焦，不自动发送。 */
function onStageDeepen(hint: string): void {
  const text = (hint || "").trim();
  if (!text) return;
  appendToComposer(text);
}
// 草稿只留在当前工作台内存。切换会话时保留各自的上传任务和未发送文本。
function newComposerDraft() {
  const files = createAttachmentDraft(api.uploadAssistantAttachment, textOf);
  files.reset(projectId);
  return reactive({ text: "", discussOnly: false, files, pending: [] as { text: string; discussOnly: boolean }[] });
}
const composerDrafts = new Map<string, ReturnType<typeof newComposerDraft>>();
function sessionDraft(key: string) {
  if (!composerDrafts.has(key)) composerDrafts.set(key, newComposerDraft());
  return composerDrafts.get(key)!;
}
const discussionDraft = computed(() => sessionDraft(activeSessionId.value));
const reviewHeld = computed(() =>
  !!discussionDraft.value.pending.length || !!discussionDraft.value.text.trim(),
);
const currentDraft = computed(() => {
  if (roleMode.value) return sessionDraft(activeSessionId.value + "/role/" + roleMode.value.character);
  if (wizardActive.value && shouldStartWizard(assistantMode.value)) {
    return sessionDraft(activeSessionId.value + "/wizard/" + wizard.value?.id);
  }
  return discussionDraft.value;
});
const query = computed({
  get: () => currentDraft.value.text,
  set: (value: string) => {
    currentDraft.value.text = value;
    if (!value.trim()) currentDraft.value.discussOnly = false;
  },
});
const draft = computed(() => currentDraft.value.files);
const reviewing = computed(() => currentDraft.value.discussOnly);
function toggleDiscussion() {
  if (currentDraft.value !== discussionDraft.value) return;
  currentDraft.value.discussOnly = !reviewing.value;
  void nextTick(() => composerRef.value?.focus());
}
const canSend = computed(() =>
  !sending.value && !wizardBusy.value && !restoringConversation.value && !badId &&
  !projectMissing.value && draft.value.request(query.value) !== null,
);
function appendToComposer(text: string) {
  query.value = [query.value, text].filter(Boolean).join("\n");
  void nextTick(() => composerRef.value?.focus());
}
function queueDraft(text: string, discussOnly: boolean) {
  const slot = discussionDraft.value;
  if (slot.text === text) {
    if (discussOnly) slot.discussOnly = true;
    return;
  }
  if (slot.text.trim() || slot.files.items.length || slot.pending.length || currentDraft.value !== slot) {
    if (!slot.pending.some(item => item.text === text && item.discussOnly === discussOnly)) {
      slot.pending.push({ text, discussOnly });
    }
    return;
  }
  slot.text = text;
  slot.discussOnly ||= discussOnly;
  void nextTick(() => composerRef.value?.focus());
}
function appendPendingDraft() {
  if (currentDraft.value !== discussionDraft.value) return;
  const pending = discussionDraft.value.pending.shift();
  if (!pending) return;
  appendToComposer(pending.text);
  discussionDraft.value.discussOnly ||= pending.discussOnly;
}
function discardComposerDrafts(id: string) {
  for (const [key, value] of composerDrafts) {
    if (key === id || key.startsWith(id + "/")) {
      value.files.reset(0);
      composerDrafts.delete(key);
    }
  }
}

interface PreviewState {
  loading: boolean;
  error: string;
  data: AttachmentCleaningPreview | null;
}
const EMPTY_PREVIEW: PreviewState = { loading: false, error: "", data: null };
/** 每张草稿的清洗预览（按 attachment_id 缓存；只读，不落库）。 */
const previews = reactive<Record<string, PreviewState>>({});

function previewOf(attachmentId: string): PreviewState {
  return previews[attachmentId] ?? EMPTY_PREVIEW;
}

function addFiles(files: File[]): void {
  if (sending.value || badId) return;
  if (currentDraft.value === discussionDraft.value) void draft.value.add(files);
}

/** 展开 / 收起清洗预览：展开时才请求（避免每次上传都跑一遍扫描）。 */
async function togglePreview(attachmentId: string): Promise<void> {
  if (previews[attachmentId]?.loading) return;
  if (previews[attachmentId]?.data) {
    delete previews[attachmentId];
    return;
  }
  previews[attachmentId] = { loading: true, error: "", data: null };
  try {
    const data = await api.previewAssistantAttachment(projectId, attachmentId);
    if (previews[attachmentId]) previews[attachmentId] = { loading: false, error: "", data };
  } catch (err) {
    if (previews[attachmentId]) previews[attachmentId] = { loading: false, error: textOf(err), data: null };
  }
}

function resetAttachments(): void {
  draft.value.items = [];
  for (const id of Object.keys(previews)) delete previews[id];
}

let seq = 0;
function nextKey(prefix: string): string {
  seq += 1;
  return `${prefix}-${seq}`;
}

function makeUserTurn(text: string): Turn {
  return {
    key: nextKey("u"),
    role: "user",
    text,
    answer: "",
    evidence: [],
    issues: [],
    rulesEvaluated: [],
    confidence: 0,
    agentRunId: 0,
    cards: [],
    autonomy: undefined,
    toolMode: "",
    toolTrace: [],
    toolSteps: 0,
    forcedWrapUp: false,
    toolResults: {},
    toolFallbackReason: "",
    stagnation: null,
    unsupportedClaims: [],
    attachmentPlan: null,
    error: null,
    loading: false,
  };
}

/** 把 turn 上已折叠的 exec 状态取出（供 `applyExecEvent` 折叠）。 */
function turnExecState(turn: Turn): ExecState {
  return {
    phase: turn.phase ?? "queued",
    steps: turn.execSteps ?? [],
    seen: turn.execSeen ?? {},
    thinking: turn.execThinking ?? null,
    durationMs: turn.durationMs ?? null,
    maxSeq: Math.max(0, ...Object.keys(turn.execSeen ?? {}).map(Number)),
    message: turn.execMessage ?? null,
    pendingCount: turn.pendingCount ?? null,
  };
}

function writeExecState(turn: Turn, state: ExecState): void {
  turn.phase = state.phase;
  turn.execSteps = state.steps;
  turn.execSeen = state.seen;
  turn.execThinking = state.thinking;
  turn.durationMs = state.durationMs;
  turn.execMessage = state.message;
  turn.pendingCount = state.pendingCount;
}

/** 真正产出过执行事件才需要收尾对账；没有 exec 帧的旧后端不凭空显示空面板。 */
function hasExecFrames(turn: Turn): boolean {
  return Object.keys(turn.execSeen ?? {}).length > 0;
}

function makeAssistantTurn(): Turn {
  return {
    key: nextKey("a"),
    role: "assistant",
    text: "",
    answer: "",
    evidence: [],
    webSources: [],
    webSearch: null,
    thinking: null,
    issues: [],
    rulesEvaluated: [],
    confidence: 0,
    agentRunId: 0,
    cards: [],
    autonomy: undefined,
    toolMode: "",
    toolTrace: [],
    toolSteps: 0,
    forcedWrapUp: false,
    toolResults: {},
    toolFallbackReason: "",
    stagnation: null,
    unsupportedClaims: [],
    attachmentPlan: null,
    error: null,
    loading: true,
    streaming: false,
    execSteps: [],
    phase: "queued",
    execSeen: {},
    execThinking: null,
    durationMs: null,
    execMessage: null,
    pendingCount: null,
  };
}

/**
 * 是否跟随流式内容滚到底。
 *
 * 用户往上翻看前文时不能强行把他拽回底部；只有他本来就在底部附近，
 * 新 delta 才继续跟随。滚回底部后自动恢复跟随。
 */
const stickToBottom = ref(true);
/**
 * 最后一次真实读到的滚动位置。
 *
 * keep-alive 停用会把对话 DOM 移出文档，离场后 `el.scrollTop` 往往被浏览器
 * 重置成 0；如果在 onDeactivated 里直接读元素，就会把「停在中间」覆盖成 0，
 * 回来自然回到顶部。所以滚动时先记在内存里，离场时写这一份。
 */
let lastStreamScrollTop = 0;

function rememberScroll(top: number): void {
  lastStreamScrollTop = Math.max(0, top);
  const session = chatSessions.value.find((s) => s.id === activeSessionId.value);
  if (session) session.scrollTop = lastStreamScrollTop;
}

function onStreamScroll(e: Event): void {
  const el = e.currentTarget as HTMLElement | null;
  if (!el) return;
  stickToBottom.value =
    el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  // 记住当前会话停在哪：切走/刷新/从别的页面回来时按这个位置恢复，
  // 而不是每次都把用户扔回底部。
  rememberScroll(el.scrollTop);
}

/** 新内容进来后滚到底部；`force` 用于「刚发出一条新消息」。 */
async function scrollToBottom(force = false): Promise<void> {
  await nextTick();
  if (!force && !stickToBottom.value) return;
  const el = streamEl.value;
  if (el) {
    el.scrollTop = el.scrollHeight;
    rememberScroll(el.scrollTop);
  }
}

/**
 * 恢复到某个滚动位置；没有记录时才落到顶部/底部。
 *
 * 恢复在 nextTick 之后做：turns 刚换掉时 DOM 还没量出新的 scrollHeight，
 * 早一步赋值会被浏览器夹到 0。
 */
async function restoreScroll(pos?: number): Promise<void> {
  await nextTick();
  const el = streamEl.value;
  if (!el) return;
  if (typeof pos === "number" && Number.isFinite(pos)) {
    el.scrollTop = Math.min(Math.max(0, pos), el.scrollHeight);
    rememberScroll(el.scrollTop);
    stickToBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  } else {
    el.scrollTop = el.scrollHeight;
    rememberScroll(el.scrollTop);
    stickToBottom.value = true;
  }
}

// ==================================================================
// 历史持久化（localStorage，按项目隔离）
// ==================================================================
//
// 只存「能变成一段文字」的内容：问答正文、证据摘要、错误、附件文件名。
// 待确认卡片 / 引导卡 / 通知按钮一律不恢复 —— 它们背后的任务早已结束，
// 恢复成可点状态只会制造一个必然 409 的假按钮；历史里它们只作为文字出现。
//
// 为什么不走后端会话表：普通问答不写库是产品红线（助手可以看，但不能
// 因为聊天就改项目数据）。本地持久化只解决「刷新别丢」，不引入新的写路径。

const chatSessions = ref<ChatSession[]>([]);
const activeSessionId = ref("");
/** 窄屏时会话列表变成抽屉。 */
const sessionsOpen = ref(false);
/** 中窄屏时右侧上下文变成抽屉。 */
const ctxOpen = ref(false);
/** 宽屏左右栏收起（窄屏仍走 sessionsOpen / ctxOpen 抽屉）。 */
const {
  sessionsCollapsed,
  ctxCollapsed,
  toggleSessions,
  toggleContext,
} = useSidebarCollapse();
ctxCollapsed.value = true;
/** 右栏面板：卡片确认后要让它重算工序链。 */
const ctxPanelRef = ref<InstanceType<typeof AssistantContextPanel> | null>(null);

function historyKey(): string {
  return historyKeyFor(projectId);
}

function sessionsKey(): string {
  return sessionsKeyFor(projectId);
}

function activeSessionKey(): string {
  return activeSessionKeyFor(projectId);
}

function serializeTurn(turn: Turn, force = false): StoredTurn | null {
  // 普通保存跳过还在等首字的占位轮；强制落盘（刷新/关页）要保留，
  // 否则「刚发出就刷新」会连「被中断」的痕迹都不剩。
  if (turn.loading && !force) return null;
  const isUser = turn.role === "user";
  // 引导 / 通知 / 回执类消息没有 answer，正文在 text 里；统一落成文字记录。
  const answer = (turn.answer || turn.text || "").trim();
  // 强制落盘时仍在流式（刷新/关页）：标记中断，恢复后不再把半句当完整回答。
  // 已恢复的中断标记继续保留，避免下一次自动保存把它抹掉。
  const interrupted = !isUser && Boolean(
    turn.streaming || turn.interrupted || (force && turn.loading),
  );
  // 只有卡片、没有文字的回答也要落盘，否则刷新后卡片会跟着整轮消失。
  // 中断轮即使一个字都没收到也要留一条：否则用户刷新后连「被中断」都看不到。
  if (!isUser && !answer && !turn.error && !turn.cards.length && !turn.chapter && !interrupted) return null;
  const item: StoredTurn = {
    role: turn.role,
    text: isUser ? turn.text : "",
    answer,
    error: turn.error,
    confidence: turn.confidence,
    agentRunId: turn.agentRunId,
  };
  if (turn.chapter) item.chapter = { ...turn.chapter };
  if (!isUser && turn.synthetic) {
    item.synthetic = true;
  }
  if (interrupted) {
    item.interrupted = true;
  }
  if (isUser && turn.attachments?.length) {
    item.attachments = turn.attachments.map((a) => ({ filename: a.filename }));
  }
  if (!isUser && turn.evidence.length) {
    item.evidence = trimEvidence(turn.evidence);
  }
  if (!isUser && turn.liveSteps?.length) {
    // 用户口径（2026-12-07）：不做截断，全部放宽——步骤明细完整落盘。
    item.steps = turn.liveSteps.map((s) => ({
      name: s.name,
      meta: s.meta ?? "",
      detail: s.detail ?? "",
    }));
  }
  if (!isUser && turn.thinking) {
    item.thinking = {
      chars: turn.thinking.chars,
      duration_ms: turn.thinking.duration_ms ?? null,
    };
  }
  if (!isUser && (Object.keys(turn.execSeen ?? {}).length > 0 || (turn.execSteps?.length ?? 0) > 0)) {
    // 流式执行快照只保存在本机；恢复后不续跑，也不把旧阶段当作正在执行。
    // 步骤上限与组件一致保留 60 条，超出时仍有总步数需另存，现阶段后端事件
    // 本身上限 192 条，为 localStorage 体积在这里保留前 60 条并在阶段上可读。
    const steps = (turn.execSteps ?? []).slice(0, 60).map((step) => ({ ...step }));
    item.exec = {
      phase: turn.phase ?? "queued",
      durationMs: turn.durationMs ?? null,
      thinking: turn.execThinking ? { ...turn.execThinking } : null,
      message: turn.execMessage ?? null,
      pendingCount: turn.pendingCount ?? null,
      steps,
      ...(interrupted ? { interrupted: true } : {}),
    };
  }
  if (!isUser && turn.webSearch) {
    item.webSearch = turn.webSearch;
  }
  if (!isUser && turn.webSources?.length) {
    // 用户口径（2026-12-07）：不做截断，全部放宽——来源与摘要完整落盘。
    item.webSources = turn.webSources.map((s) => ({
      index: s.index,
      title: s.title,
      url: s.url,
      snippet: s.snippet ?? "",
      provider: s.provider,
      published_at: s.published_at ?? null,
    }));
  }
  if (!isUser) {
    // 生成卡全部保留：已完成 → 只读卡片；失败 / 刷新时还没跑完 → 失败态，
    // 点开可以重新发起。只存 pending/running 会让「刷新后卡片消失」重现，
    // 所以这里把「没跑完」显式降级成 failed，而不是整张丢掉。
    const cards = turn.cards.filter(isGenerationCard);
    if (cards.length) {
      item.cards = cards.map((c) => {
        const confirmed = c.state === "confirmed";
        let notice = c.notice;
        if (c.state === "running") {
          notice = "刷新前生成被中断；点开可查看最新正文并决定是否重试。";
        } else if (c.state === "pending") {
          notice = "刷新前未执行；点开可查看最新正文并决定是否重试。";
        }
        const bodySeg = c.action.body?.segment_no;
        return {
          action: c.action,
          state: confirmed ? "confirmed" : "failed",
          notice,
          segmentNo:
            c.segmentNo ?? (typeof bodySeg === "number" ? bodySeg : null),
          generationId: c.generationId ?? null,
          textVersion: c.textVersion ?? null,
          feedbackIndex: c.feedbackIndex,
          preview: c.preview ?? "",
        };
      });
    }
  }
  return item;
}

let historyReady = false;
let historyTimer: number | null = null;

/**
 * 是否还有一轮在流式/加载中。
 *
 * 流式回答每个 delta 都会触发 turns 的深度 watch；若每次都全量
 * `JSON.stringify(chatSessions)` 再写 localStorage，长回答期间主线程会被
 * 反复拖住。流式期间只保持内存，收尾（loading/streaming 变 false）时由
 * watch 再触发一次落盘；关页时 `flushHistory(force)` 仍会同步写一次。
 */
function historyBusy(): boolean {
  return turns.value.some((t) => Boolean(t.loading || t.streaming));
}

function saveHistory(force = false): void {
  if (!historyReady || badId) return;
  if (!force && historyBusy()) return;
  let slice = turns.value.slice(-HISTORY_MAX_TURNS);
  // 截断后如果从一条助手消息开场，往前对齐到用户消息，别留下没头没尾的回答。
  while (slice.length && slice[0].role === "assistant" && !slice[0].chapter) slice = slice.slice(1);
  const payload: StoredTurn[] = [];
  for (const turn of slice) {
    const item = serializeTurn(turn, force);
    if (item) payload.push(item);
  }

  const session = chatSessions.value.find((s) => s.id === activeSessionId.value);
  const now = Date.now();
  if (!session) {
    // 首次发送前还没有会话：补一条，避免消息只存在内存里。
    const id = activeSessionId.value || newSessionId();
    activeSessionId.value = id;
    chatSessions.value.push({
      id,
      title: sessionTitleFromTurns(payload),
      createdAt: now,
      updatedAt: now,
      turns: payload,
    });
  } else {
    session.turns = payload;
    session.updatedAt = now;
    if (!payload.length) session.title = "新对话";
    else if (session.title === "新对话" || !session.title) {
      session.title = sessionTitleFromTurns(payload);
    }
  }
  if (chatSessions.value.length > MAX_SESSIONS) {
    chatSessions.value = chatSessions.value.slice(-MAX_SESSIONS);
  }
  try {
    localStorage.setItem(sessionsKey(), JSON.stringify(chatSessions.value));
    localStorage.setItem(activeSessionKey(), activeSessionId.value);
    historyStorageWarning.value = "";
  } catch {
    // 配额满 / 隐私模式：先尝试「瘦身」再写一次。
    // 用户口径（2026-12-07）：不做截断——瘦身只丢**最旧的会话**，
    // 不裁当前会话的轮次、不裁回答正文，避免「刷新后回答缺一块」。
    try {
      const active = chatSessions.value.find((s) => s.id === activeSessionId.value);
      const compact = active ? [active] : chatSessions.value.slice(-1);
      localStorage.setItem(sessionsKey(), JSON.stringify(compact));
      localStorage.setItem(activeSessionKey(), activeSessionId.value);
      historyStorageWarning.value = "历史记录空间不足，已仅保留当前对话。";
    } catch {
      historyStorageWarning.value = "本机历史暂时无法保存，当前对话仍可继续。";
    }
  }
}

function scheduleHistorySave(): void {
  if (!historyReady || badId) return;
  // 流式期间不排定时器：收尾那一次状态变化会重新触发，避免每 delta 重置计时器。
  if (historyBusy()) return;
  if (historyTimer !== null) window.clearTimeout(historyTimer);
  historyTimer = window.setTimeout(() => {
    historyTimer = null;
    saveHistory();
  }, 400);
}

/**
 * 立即落盘。
 *
 * 刷新/关页时浏览器不会等防抖计时器，也不会跑 onUnmounted —— 不在这里
 * 同步写一次，最后一条回答（尤其是刚失败的那条）就会丢。
 */
function flushHistory(): void {
  if (historyTimer !== null) {
    window.clearTimeout(historyTimer);
    historyTimer = null;
  }
  // 关页/切路由：即使还在流式也强制写一次（进行中的那一轮本身会被
  // serializeTurn 的 loading 守卫跳过，但用户提问与已完成轮次不会丢）。
  saveHistory(true);
}

/**
 * 发消息前确保有一个本机会话 id。
 *
 * 后端按它隔离「最近对话」：没有 id 时新会话会继承旧会话上文，旧会话里
 * 说错的话也会跟着进新对话。这里只补 id、不建会话对象——落盘仍由
 * saveHistory 负责（它会给没有对象的 id 补一条记录）。
 */
function ensureChatSessionId(): string {
  if (activeSessionId.value) return activeSessionId.value;
  const id = newSessionId();
  activeSessionId.value = id;
  return id;
}

/** 把落盘的轮次还原成气泡：只还原文字，所有可交互字段保持空值。 */
function restoreTurnsFromStored(parsed: StoredTurn[]): Turn[] {
  const restored: Turn[] = [];
  let index = 0;
  // 旧版本把本地历史与服务端记录各回放一次，重复块已经被写进存档；
  // 读出来时先合并，避免这次打开又把它原样写回去。
  for (const raw of collapseRepeatedBlocks(parsed)) {
    if (!raw || typeof raw !== "object") continue;
    if (raw.role !== "user" && raw.role !== "assistant") continue;
    index += 1;
    const turn = raw.role === "user" ? makeUserTurn(String(raw.text ?? "")) : makeAssistantTurn();
    turn.key = `h-${index}`;
    turn.loading = false;
    turn.historical = true;
    // 兼容加字段前的存档：旧追问没有 synthetic，按固定文案认回来。
    turn.synthetic =
      raw.synthetic === true ||
      (typeof raw.answer === "string" && raw.answer.includes("有哪里需要修改吗？"));
    if (raw.role === "user") {
      const names = Array.isArray(raw.attachments) ? raw.attachments : [];
      const attachments = names
        .filter((a) => a && typeof a.filename === "string")
        .map((a, i) => ({ key: i, filename: a.filename as string }));
      if (attachments.length) turn.attachments = attachments;
    } else {
      turn.answer = typeof raw.answer === "string" ? raw.answer : "";
      turn.error = typeof raw.error === "string" ? raw.error : null;
      turn.interrupted = raw.interrupted === true;
      turn.confidence = Number(raw.confidence) || 0;
      turn.agentRunId = Number(raw.agentRunId) || 0;
      if (raw.chapter?.generationId) {
        turn.chapter = { ...raw.chapter };
        void loadSentencesFor(turn.chapter.generationId);
      }
      turn.evidence = Array.isArray(raw.evidence)
        ? (raw.evidence.filter(
            (ev) => ev && typeof ev === "object",
          ) as AssistantEvidence[])
        : [];
      turn.liveSteps = Array.isArray(raw.steps)
        ? raw.steps
            .filter((s) => s && typeof s === "object" && typeof s.name === "string")
            .map((s) => ({ name: s.name, meta: s.meta ?? "", detail: s.detail ?? "" }))
        : [];
      const thinking = raw.thinking;
      turn.thinking =
        thinking && typeof thinking === "object" && Number(thinking.chars) > 0
          ? {
              chars: Number(thinking.chars),
              duration_ms:
                typeof thinking.duration_ms === "number" ? thinking.duration_ms : null,
            }
          : null;
      // 执行快照（可缺席）：旧存档不伪造，新存档只读回放。
      const storedExec = raw.exec as StoredExecSnapshot | undefined;
      if (storedExec && typeof storedExec === "object" && typeof storedExec.phase === "string") {
        const phases: ExecPhase[] = [
          "queued", "retrieving", "thinking", "tool", "writing",
          "finalizing", "done", "error", "needs_human",
        ];
        const phase = phases.includes(storedExec.phase) ? storedExec.phase : "done";
        const steps = Array.isArray(storedExec.steps)
          ? storedExec.steps
              .filter((step) => step && typeof step === "object" && typeof step.name === "string")
              .map((step) => ({
                ...step,
                ...((step.status === "running") ? { status: "interrupted" } : {}),
              }))
          : [];
        const seen: Record<number, boolean> = {};
        for (let i = 1; i <= Math.max(1, steps.length * 2); i += 1) seen[i] = true;
        turn.phase = phase;
        turn.execSteps = steps;
        turn.execSeen = seen;
        turn.durationMs = typeof storedExec.durationMs === "number" ? storedExec.durationMs : null;
        turn.execThinking = storedExec.thinking && typeof storedExec.thinking === "object"
          ? { ...storedExec.thinking } : null;
        turn.execMessage = typeof storedExec.message === "string" ? storedExec.message : null;
        turn.pendingCount = typeof storedExec.pendingCount === "number" ? storedExec.pendingCount : null;
      }
      turn.webSearch =
        raw.webSearch && typeof raw.webSearch === "object" ? raw.webSearch : null;
      turn.webSources = Array.isArray(raw.webSources)
        ? raw.webSources.filter(
            (s) =>
              s &&
              typeof s === "object" &&
              typeof s.url === "string" &&
              typeof s.title === "string",
          )
        : [];
      // 写作卡片：只恢复「已完成/失败」的生成卡，且保持只读；
      // 点开仍然去写作面板定位到该段，不会在这里直接重跑。
      const storedCards = Array.isArray(raw.cards) ? raw.cards : [];
      turn.cards = storedCards
        .filter((c) => c && typeof c === "object" && c.action)
        .map((c, i) => ({
          key: `hc-${index}-${i}`,
          action: c.action,
          state: c.state === "failed" ? "failed" : "confirmed",
          rows: detailRows(c.action),
          notice: typeof c.notice === "string" ? c.notice : "",
          result: null,
          trace: [],
          startedAt: null,
          baseCount: null,
          sawLanding: false,
          traceSupported: false,
          segmentNo: typeof c.segmentNo === "number" ? c.segmentNo : null,
          generationId: typeof c.generationId === "number" ? c.generationId : null,
          textVersion: typeof c.textVersion === "string" ? c.textVersion : null,
          preview: typeof c.preview === "string" ? c.preview : "",
          feedbackIndex: c.feedbackIndex,
          restored: true,
        }));
    }
    restored.push(turn);
  }
  return restored;
}

/** 恢复本机会话列表与当前会话（首次使用会把旧单会话迁移进来）。 */
function restoreHistory(): void {
  if (badId) return;
  let sessions = readStoredSessions(projectId);
  if (!sessions.length) {
    const migrated = migrateLegacyHistory(projectId);
    if (migrated) sessions = [migrated];
  }
  if (!sessions.length) {
    const now = Date.now();
    sessions = [{
      id: newSessionId(),
      title: "新对话",
      createdAt: now,
      updatedAt: now,
      turns: [],
    }];
  }
  chatSessions.value = sessions;
  let storedActive = "";
  try { storedActive = localStorage.getItem(activeSessionKey()) || ""; }
  catch { /* 无本地存储时使用内存会话 */ }
  const active =
    chatSessions.value.find((s) => s.id === storedActive) ||
    chatSessions.value[chatSessions.value.length - 1];
  activeSessionId.value = active.id;
  turns.value = restoreTurnsFromStored(active.turns);
  // 停在刷新前那一屏，而不是无条件滚到底。
  void restoreScroll(active.scrollTop);
  // 迁移/新建后的列表立即落盘：下一次刷新必须拿到同一个会话 id。
  try {
    localStorage.setItem(sessionsKey(), JSON.stringify(chatSessions.value));
    localStorage.setItem(activeSessionKey(), active.id);
  } catch {
    /* 本地存储不可用时只影响刷新后的恢复 */
  }
}

/** 切换本机会话：先把当前会话落盘，再载入目标会话的文字记录。 */
function switchSession(id: string): void {
  sessionsOpen.value = false;
  if (id === activeSessionId.value) return;
  // 引导/角色对话是服务端状态，切走会与当前题卡错位；引导结束后再切。
  if (restoringConversation.value || wizardActive.value || roleMode.value) return;
  // 回答还在流式时切走，这一轮的 turn 会挂在旧会话上、看起来像回答丢了。
  if (sending.value) return;
  flushHistory();
  const target = chatSessions.value.find((s) => s.id === id);
  if (!target) return;
  activeSessionId.value = id;
  turns.value = restoreTurnsFromStored(target.turns);
  try {
    localStorage.setItem(activeSessionKey(), id);
  } catch {
    /* 本地存储不可用不影响本次切换 */
  }
  // 每个会话各自记住上次停的位置；首次进入的会话才兜底滚底。
  void restoreScroll(target.scrollTop);
}

/** 新建一条本机会话（不清服务端引导；引导进行中不允许切走）。 */
function newChatSession(): void {
  if (restoringConversation.value || wizardActive.value || roleMode.value) return;
  sessionFilter.value = "";
  // 流式回答中新建会话会把这一轮的答案留在旧会话的孤儿 turn 上，等于丢了。
  if (sending.value) return;
  flushHistory();
  const now = Date.now();
  const session: ChatSession = {
    id: newSessionId(),
    title: "新对话",
    createdAt: now,
    updatedAt: now,
    turns: [],
  };
  chatSessions.value.push(session);
  activeSessionId.value = session.id;
  turns.value = [];
  lastStreamScrollTop = 0;
  stickToBottom.value = true;
  sessionsOpen.value = false;
  try {
    localStorage.setItem(activeSessionKey(), session.id);
    localStorage.setItem(sessionsKey(), JSON.stringify(chatSessions.value));
  } catch {
    /* 写不进去只影响刷新后的恢复 */
  }
  nextTick(() => composerRef.value?.focus());
}

/**
 * 删除一条本机会话。
 *
 * 只删本机 localStorage 里的记录，不删后端 `assistant_messages`——那是项目
 * 的历史证据，不属于本机 UI 状态。删除当前会话时落到原位置的下一条；
 * 删空了就补一条空会话，界面不会进入「没有会话」的中间态。
 */
function deleteSession(id: string): void {
  // 正在流式回答时不许删：这一轮的 turn 还挂在被删的会话上，删了就等于把回答丢掉。
  if (restoringConversation.value || wizardActive.value || roleMode.value || sending.value) return;
  const ordered = sortedSessions.value;
  const index = ordered.findIndex((s) => s.id === id);
  if (index < 0) return;
  const target = ordered[index];
  const label = target.title && target.title !== "新对话" ? `「${target.title}」` : "这条对话";
  if (!window.confirm(`删除${label}？只删本机记录，不影响正文和设定。`)) return;

  const nextId = nextActiveAfterDelete(
    ordered,
    index,
    id,
    activeSessionId.value,
  );
  chatSessions.value = chatSessions.value.filter((s) => s.id !== id);
  discardComposerDrafts(id);
  if (chatSessions.value.length <= 1) sessionFilter.value = "";

  if (nextId === null) {
    const now = Date.now();
    const session: ChatSession = {
      id: newSessionId(),
      title: "新对话",
      createdAt: now,
      updatedAt: now,
      turns: [],
    };
    chatSessions.value.push(session);
    activeSessionId.value = session.id;
    turns.value = [];
    lastStreamScrollTop = 0;
    stickToBottom.value = true;
  } else if (nextId !== activeSessionId.value) {
    // 删掉的是当前会话：切到邻居，别让界面停在一条已不存在的会话上。
    const next = chatSessions.value.find((s) => s.id === nextId);
    activeSessionId.value = nextId;
    turns.value = next ? restoreTurnsFromStored(next.turns) : [];
  }

  try {
    localStorage.setItem(sessionsKey(), JSON.stringify(chatSessions.value));
    localStorage.setItem(activeSessionKey(), activeSessionId.value);
    historyStorageWarning.value = "";
  } catch {
    /* 写不进去只影响刷新后的恢复 */
  }
}

const activeSession = computed<ChatSession | null>(
  () => chatSessions.value.find((s) => s.id === activeSessionId.value) ?? null,
);

/** 最近有动静的会话排前面（与 Qoder 的会话列表一致）。 */
const sortedSessions = computed<ChatSession[]>(() =>
  [...chatSessions.value].sort((a, b) => b.updatedAt - a.updatedAt),
);

const filteredSessions = computed(() => {
  const word = sessionFilter.value.trim().toLocaleLowerCase();
  if (!word) return sortedSessions.value;
  return sortedSessions.value.filter(s =>
    s.title.toLocaleLowerCase().includes(word) ||
    s.turns.some(t => [t.text, t.answer].some(v => v?.toLocaleLowerCase().includes(word))),
  );
});
watch(turns, scheduleHistorySave, { deep: true });

// ==================================================================
// 错误解析（ApiError 的结构化 detail）
// ==================================================================

interface DetailObject {
  error?: string;
  message?: string;
  hint?: string;
  expected_hash?: string;
  current_hash?: string;
}

/** 取出 ApiError 的结构化 detail（漂移 409 带 {error:"stale", ...}）。 */
function detailOf(err: unknown): DetailObject | null {
  if (!(err instanceof ApiError)) return null;
  const d = err.detail;
  return d && typeof d === "object" ? (d as DetailObject) : null;
}

function statusOf(err: unknown): number | null {
  return err instanceof ApiError ? err.status : null;
}

// textOf（展示文案）统一走 utils/errors.ts，避免各页面口径分叉。

// ==================================================================
// 创作引导（对话式一步步生成）
// ==================================================================

/** 当前引导会话（服务端落库，刷新可续）。 */
const wizard = ref<WizardSessionView | null>(null);
/**
 * agent 编排决策调试面板：**不设常规入口**，只在 URL 带 `?debug=1` 时显示。
 * 这是排查用信息，普通作者不需要看到「规划器为什么跳过了某题」。
 */
const showPlanDebug = computed(
  () => String(route.query.debug ?? "") === "1",
);
const wizardBusy = ref(false);
const runBusy = ref(false);
/** 角色卡生成中的 key：all / missing / 具体角色名；null = 空闲。 */
const cardsBusyName = ref<string | null>(null);
/** 正在就地编辑的角色名 + 表单草稿。 */
const cardEditName = ref<string | null>(null);
const cardEditTurn = ref<Turn | null>(null);
const cardEditModalEl = ref<HTMLElement | null>(null);
const {
  style: cardEditModalStyle,
  start: startCardEditResize,
  reset: resetCardEditResize,
} = useModalResize(cardEditModalEl);
const cardDraft = ref<Record<string, string>>({});
const cardSaving = ref(false);
const cardEditError = ref<string | null>(null);
const cardDeleting = ref(false);
const characterRemoving = ref(false);
/** 角色对话模式：进入后 composer 的每句话都发给角色，而不是问答 agent。 */
const roleMode = ref<{ character: string; scene: string } | null>(null);

const wizardActive = computed(() => wizard.value?.status === "active");

// ------------------------------------------------------------------
// 蒸馏进度与看护（引导卡片里的一句话进度 + 完成/卡住通知）
// ------------------------------------------------------------------
//
// ## 数据来源
//
// 进度**不靠前端自己算**：`progress_current / progress_total / stage /
// progress_at / health` 全部来自 `DistillRun` 行。前端只做两件事：
//   1. 每 3 秒拉一次 `GET .../notices`（同时返回最近一条任务 + 未消费通知）；
//   2. 把未消费通知渲染成助手气泡并 ack。
//
// 这样刷新、断线重连、甚至服务重启后回来，看到的都是同一份 DB 事实：
// 任务在跑就继续显示实时进度，已经跑完了就把未消费的回执补发出来。

/** 本页已经展示过的通知 id（ack 失败时下一轮会重试，成功后也不会重复弹）。 */
const seenNotices = new Set<number>();
/** 本页已经展示过的流派方法包草稿（历史回放与轮询两边去重）。 */
const seenPackDrafts = new Set<string>();
let pageAlive = true;

// 进度轮询与展示状态由 composable 负责；页面只提供「怎么拉、通知怎么落」。
const {
  distillJob,
  distillActive,
  distillPercent,
  distillTag,
  distillSentence,
  schedule: scheduleDistillPoll,
  poll: pollDistill,
  onVisibilityChange,
  stop: stopDistillPolling,
} = useDistillPolling({
  fetchNotices: () => api.listWizardNotices(projectId),
  onNotices: async (items) => {
    for (const n of items) await consumeNotice(n);
  },
  onPackDrafts: (items) => {
    for (const d of items) consumePackDraft(d);
  },
  isAlive: () => pageAlive,
});

/**
 * 自动调研出的方法包草稿 → 一张「启用 / 先不用」气泡。
 *
 * 与通知不同，草稿**不 ack**：它要一直留在对话里，直到用户启用或忽略。
 * 去重靠 `pack_id`（历史回放与轮询都会给同一份）。
 */
function consumePackDraft(d: GenrePackDraft): void {
  if (!d?.pack_id || seenPackDrafts.has(d.pack_id)) return;
  seenPackDrafts.add(d.pack_id);
  const t = makeAssistantTurn();
  t.loading = false;
  t.text = d.message;
  t.packDraft = d;
  turns.value.push(t);
  void scrollToBottom();
}

/** 启用一份自动调研出的方法包（启用后 loader 立刻合并进提示词）。 */
const packDraftBusy = ref<string | null>(null);
async function enablePackDraft(turn: Turn): Promise<void> {
  const draft = turn.packDraft;
  if (!draft || packDraftBusy.value) return;
  packDraftBusy.value = draft.pack_id;
  try {
    await api.setGenrePackStatus(draft.pack_id, "active");
    const t = makeAssistantTurn();
    t.loading = false;
    t.text = `已启用「${draft.title}」方法包：之后的构思、排纲、写正文都会按它来。`;
    turns.value.push(t);
    turn.packDraft = null;
    await scrollToBottom();
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `启用方法包失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    packDraftBusy.value = null;
  }
}

/** 先不用：把这张气泡收起来，并记到后端（刷新后不再弹同一张卡）。 */
async function dismissPackDraft(turn: Turn): Promise<void> {
  const draft = turn.packDraft;
  turn.packDraft = null;
  if (!draft) return;
  try {
    await api.dismissGenrePackDraft(projectId, draft.pack_id);
  } catch {
    // 标记失败不影响本次收起；下一轮轮询会重新出现，用户可再点一次。
    seenPackDrafts.delete(draft.pack_id);
  }
}

/**
 * 草稿小节展开状态：`pack_id::小节名` → 是否展开。
 *
 * 默认全收起：一个包 7-8 节、每节几百字，全展开会把对话流撑得很长。
 * 用 `pack_id` 而不是 turn.key 做键，刷新回放后展开状态仍能对上同一份草稿。
 */
const openPackSections = ref<Set<string>>(new Set());

function _packSectionKey(turn: Turn, name: string): string {
  return `${turn.packDraft?.pack_id || ""}::${name}`;
}

function isPackSectionOpen(turn: Turn, name: string): boolean {
  return openPackSections.value.has(_packSectionKey(turn, name));
}

function togglePackSection(turn: Turn, name: string): void {
  const key = _packSectionKey(turn, name);
  const next = new Set(openPackSections.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  openPackSections.value = next;
}

/** 把一条通知变成助手气泡（内容由后端渲染好，前端不拼数字）。 */
async function consumeNotice(n: WizardNotice): Promise<void> {
  if (seenNotices.has(n.id)) return;
  seenNotices.add(n.id);
  const t = makeAssistantTurn();
  t.loading = false;
  t.text = n.payload.message || "";
  t.notice = n;
  turns.value.push(t);
  void scrollToBottom();
  // 中断回执带「继续提炼」按钮：顺手拉一份只读预演，点之前先看到账。
  if (n.payload.resumable) void loadResumePlan();
  try {
    await api.ackWizardNotice(projectId, n.id);
  } catch {
    // ack 失败就下一轮重试：宁可重复补一次，也不能让回执静默消失。
    seenNotices.delete(n.id);
  }
}

/**
 * 中断回执上的「继续蒸馏」：从已落库的片接着跑，不用从头再来。
 *
 * 为什么必须点一下而不是重启自动接上：自动续跑等于无人值守烧模型费用；
 * 若是「某片必炸」的确定性中断，还会变成重启→续跑→再崩的死循环。
 */
const resumeBusy = ref(false);

/**
 * 「继续提炼」的预演数字：复用/重跑/预计调用，来自只读计划端点。
 *
 * 中断回执出现时拉一次（零模型调用），用户点按钮前就能看到这次要花多少；
 * 拉不到就不显示，绝不挡续跑本身。
 */
const resumePlan = ref<DistillPlanResponse | null>(null);
let resumePlanBusy = false;
async function loadResumePlan(): Promise<void> {
  if (resumePlanBusy) return;
  resumePlanBusy = true;
  try {
    resumePlan.value = await api.previewDistillPlan(projectId);
  } catch {
    resumePlan.value = null;
  } finally {
    resumePlanBusy = false;
  }
}

async function resumeDistill(turn: Turn): Promise<void> {
  if (resumeBusy.value) return;
  resumeBusy.value = true;
  try {
    await api.resumeDistill(projectId);
    // 按钮是一次性入口：提交成功就收回，进度条接手。
    if (turn.notice) turn.notice.payload.resumable = false;
    resumePlan.value = null;
    await pollDistill();
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `继续提炼没提交成功：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    resumeBusy.value = false;
  }
}

/** 把当前滚动位置写进会话对象（离开页面/切会话前调用）。 */
function recordScrollNow(): void {
  const session = chatSessions.value.find((s) => s.id === activeSessionId.value);
  if (!session) return;
  const el = streamEl.value;
  // 元素已被 keep-alive 摘出文档时 scrollTop 不可信（通常是 0），
  // 用滚动过程中记下的最后位置兜底。
  if (el && el.isConnected) {
    lastStreamScrollTop = el.scrollTop;
  }
  session.scrollTop = lastStreamScrollTop;
}

onUnmounted(() => {
  pageAlive = false;
  stopProgressPolling();
  recordScrollNow();
  stopDistillPolling();
  if (traceClock !== null) {
    window.clearInterval(traceClock);
    traceClock = null;
  }
  for (const id of traceTimers.values()) window.clearTimeout(id);
  traceTimers.clear();
  // 组件被 keep-alive 淘汰 / 真正卸载时，把最后一次改动落盘。
  window.removeEventListener("pagehide", flushHistory);
  window.removeEventListener("keydown", onGlobalKeydown);
  document.removeEventListener("visibilitychange", onVisibilityChange);
  flushHistory();
  for (const entry of composerDrafts.values()) entry.files.reset(0);
  composerDrafts.clear();
});

// keep-alive 停用时停掉轮询/计时器；回来时若蒸馏任务仍在跑，继续轮询。
onDeactivated(() => {
  pageAlive = false;
  stopProgressPolling();
  // 离开路由前记下停在那一屏并立刻落盘：keep-alive 回来时恢复，
  // 同时避免组件稍后被缓存淘汰时丢掉最后的滚动位置。
  recordScrollNow();
  flushHistory();
  railOpen.value = false;
  // 写作面板是 Teleport 到 body 的抽屉：停用不会带走它，不关会盖住新页面。
  writingOpen.value = false;
  // 其余浮层（资料小窗 / 窄屏会话抽屉 / 上下文抽屉）留在缓存实例里，
  // 回到页面时会突然展开；离开即收起，回来是干净的对话页。
  detailView.value = null;
  sessionsOpen.value = false;
  ctxOpen.value = false;
  stopDistillPolling();
  if (traceClock !== null) {
    window.clearInterval(traceClock);
    traceClock = null;
  }
  for (const id of traceTimers.values()) window.clearTimeout(id);
  traceTimers.clear();
});
onActivated(() => {
  pageAlive = true;
  // 从工作台/设置页回到对话时，停在离开前的位置；只有没记录过才落到底部。
  // 激活瞬间 DOM 刚插回容器，布局高度可能还没算完，延到下一帧再赋值，
  // 否则浏览器会把 scrollTop 夹成 0（看起来就是「又回到顶部」）。
  const pos = activeSession.value?.scrollTop;
  void nextTick(() => {
    window.requestAnimationFrame(() => void restoreScroll(pos));
  });
  // keep-alive 复用同一个 fullPath 时 onMounted 不会再跑：第二次点同一个
  // 「交给助手」入口也要把问题填回输入框。
  consumeAskQuery();
  void feedbackStore.load();
  if (!restoringConversation.value) {
    void loadGenerationsForChat();
    void loadDesk();
    startProgressPolling();
  }
  if (distillActive.value) void pollDistill();
});


/**
 * 「我想生成一本小说」这类说法直接进引导，不用用户去找按钮。
 *
 * 量词与语气都放宽：一本 / 一篇 / 一部 / 个，以及「能不能 / 可不可以」开头；
 * 量词与「小说」之间允许夹一小段题材词（「创作一篇无限流小说」），但限长，
 * 避免把整段梗概当成开书意图。题材本身是开放集合，交给引导去问。
 */
const WIZARD_INTENT =
  /(我想|我要|帮我|想|能不能|可不可以|可以)?\s*(生成|写|创作|开|做)\s*(一|1)?\s*(本|篇|部|个)?\s*[\u4e00-\u9fa5]{0,10}?(小说|故事|书)/;

/** 「接着写小说」「写一段小说里的对话」不是开新书：交给后端按续写/对话处理。 */
const NOT_NEW_BOOK = /(续写|接着写|往下写|继续写|对话|聊天|扮演)/;

function looksLikeWizardIntent(text: string): boolean {
  return WIZARD_INTENT.test(text) && !NOT_NEW_BOOK.test(text);
}

function makeWizardTurn(text: string): Turn {
  const t = makeAssistantTurn();
  t.loading = false;
  t.text = text;
  return t;
}

function pushWizardTurn(
  question: WizardQuestion,
  intro = "",
  preview?: WizardCommitResult | null,
): Turn {
  // 一条回复 = 解释正文 + 卡片；正文里可能已经带了上一题的回执。
  const parts = [intro, question.message].filter((s) => s && s.trim());
  const t = makeWizardTurn(parts.join("\n\n"));
  t.wizard = { question, answeredLabel: null, busy: false, disabled: false };
  // 角色卡步骤：同一轮里挂上刚生成的卡预览，复用结果气泡的卡编辑 UI。
  if (preview) t.wizardResult = preview;
  turns.value.push(t);
  void scrollToBottom();
  return t;
}

function pushResultTurn(result: WizardCommitResult, intro = ""): Turn {
  const t = makeWizardTurn(intro);
  t.wizardResult = result;
  turns.value.push(t);
  void scrollToBottom();
  return t;
}

function applyCommitResult(result: WizardCommitResult): void {
  if (result.kind === "role_chat" && result.character) {
    roleMode.value = {
      character: result.character,
      scene: result.scene || "当前剧情时间线",
    };
  }
  pushResultTurn(result);
}

/** 开始（或恢复）引导；restart=true 放弃旧会话从头问。 */
async function startWizardFlow(intro = "", restart = false): Promise<void> {
  if (wizardBusy.value) return;
  wizardBusy.value = true;
  try {
    const st = await api.startWizard(projectId, restart, {
      mode: assistantMode.value,
      auto_pilot: autoPilot.value,
    });
    wizard.value = st.session;
    if (st.question) pushWizardTurn(st.question, intro, st.cards_preview);
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `无法开始引导：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    wizardBusy.value = false;
  }
}

/**
 * 放弃当前引导（带二次确认）。
 *
 * 只释放服务端会话，不写任何项目字段；成功返回 true。题卡上的「退出引导」
 * 和「切到自由模式」共用这一条路径，避免两套实现出现状态不一致。
 */
async function abortWizardSession(confirmText: string): Promise<boolean> {
  if (wizardBusy.value) return false;
  if (!window.confirm(confirmText)) return false;
  wizardBusy.value = true;
  try {
    await api.abortWizard(projectId);
    wizard.value = null;
    for (const t of turns.value) {
      if (t.wizard && !t.wizard.answeredLabel) {
        t.wizard.disabled = true;
        t.wizard.cancelled = true;
      }
    }
    const note = makeAssistantTurn();
    note.loading = false;
    note.note = true;
    note.text = "已退出引导，本次选择没有写入项目。可以继续自由问答，之后也能重新开始引导。";
    turns.value.push(note);
    void scrollToBottom();
    return true;
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `退出引导失败：${textOf(err)}`;
    turns.value.push(t);
    return false;
  } finally {
    wizardBusy.value = false;
  }
}

/** 点题卡上的「退出引导」：放弃当前会话，解锁新建/切换/删除。 */
async function exitWizard(): Promise<void> {
  await abortWizardSession(
    "退出引导？本次已填的选择不会写入项目，之后可以重新开始。",
  );
}

/**
 * 切换协作模式。
 *
 * 引导进行中切到「自由」等于放弃逐题确认：先退出引导，否则会留下
 * 「自由模式提示 + 流程题卡仍在 + 会话仍被锁」的混合态。用户取消或
 * 退出失败时保持流程模式，不静默丢已填答案。
 */
async function setAssistantMode(mode: AssistantMode): Promise<void> {
  if (assistantMode.value === mode) return;
  if (mode === "free" && wizardActive.value) {
    const ok = await abortWizardSession(
      "切换到自由模式会退出当前引导，已填的选择不会写入项目。继续？",
    );
    if (!ok) return;
  }
  assistantMode.value = mode;
}

/**
 * 角色对话快捷入口：直接进引导的「角色对话」分支，省去在首题里再点一次。
 *
 * 三种现状：
 * - 没有进行中的引导：新建并直接选「角色对话」，弹角色选择；
 * - 引导停在首题：直接替用户选「角色对话」；
 * - 已有其他创作引导：不覆盖用户答案，只提示先完成或重新开始。
 */
async function startRoleChat(): Promise<void> {
  if (badId || wizardBusy.value || sending.value) return;
  wizardBusy.value = true;
  // 角色对话属于流程模式：切回流程并关闭接管，避免自动代答跳过角色/情境。
  assistantMode.value = "flow";
  autoPilot.value = false;
  try {
    const st = await api.getWizard(projectId);
    wizard.value = st.session;
    if (st.session?.status === "active" && st.question) {
      const step = st.question.step;
      if (step === "branch") {
        await answerRoleChatBranch();
        return;
      }
      if (st.session.kind === "role_chat") {
        const already = turns.value.some(
          (t) => t.wizard && !t.wizard.disabled && t.wizard.question.step === step,
        );
        if (!already) pushWizardTurn(st.question, "继续角色对话设置。");
        else void scrollToBottom();
        return;
      }
      const busy = makeAssistantTurn();
      busy.loading = false;
      busy.note = true;
      busy.text = "当前有进行中的创作引导。先完成它，或在输入区说「重新开始」后再进角色对话。";
      turns.value.push(busy);
      void scrollToBottom();
      return;
    }
    const started = await api.startWizard(projectId, false, {
      mode: "flow",
      auto_pilot: false,
    });
    wizard.value = started.session;
    if (started.question?.step === "branch") {
      await answerRoleChatBranch();
      return;
    }
    if (started.question) {
      pushWizardTurn(started.question, "先完成当前引导，随后可以再开角色对话。");
    }
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `无法开始角色对话：${textOf(err)}`;
    turns.value.push(t);
    void scrollToBottom();
  } finally {
    wizardBusy.value = false;
  }
}

/** 把首题直接答成「角色对话」，并收起页面上可能已存在的首题卡。 */
async function answerRoleChatBranch(): Promise<void> {
  turns.value.push(makeUserTurn("和书里的角色聊几句"));
  const last = [...turns.value].reverse().find((t) => t.wizard && !t.wizard.disabled);
  if (last?.wizard) {
    last.wizard.busy = false;
    last.wizard.disabled = true;
    last.wizard.answeredLabel = "角色对话";
  }
  const res = await api.answerWizard(projectId, {
    step_key: "branch",
    value: "role_chat",
    mode: "flow",
    auto_pilot: false,
  });
  wizard.value = res.session;
  if (res.question) pushWizardTurn(res.question, "好，先选要和哪个角色聊。");
}

function onAutoPilotChange(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked;
  void toggleAutoPilot(checked);
}

/**
 * AI 接管。
 *
 * - 流程模式：立刻让后端代答当前题之后的非关键项，停在下一个关键问题
 *   （题材/字数/段数）；关闭时只恢复「逐题问」，已代答的答案保留。
 * - 自由模式：只切换「非破坏性卡片是否自动执行」，不做代答。
 */
async function toggleAutoPilot(next: boolean): Promise<void> {
  autoPilot.value = next;
  // 自由模式的接管只影响「卡片是否自动执行」，不需要后端代答；
  // 流程模式才需要立刻把非关键项补齐。
  if (assistantMode.value !== "flow" || !wizardActive.value) return;
  const current = [...turns.value].reverse().find((t) => t.wizard && !t.wizard.disabled);
  const currentStep = current?.wizard?.question.step ?? "";
  try {
    const res = await api.autoFillWizard(projectId, {
      auto_pilot: next,
      mode: "flow",
    });
    wizard.value = res.session;
    const nextStep = res.question?.step ?? "";
    if (next && current?.wizard && nextStep && nextStep !== currentStep) {
      // 当前题已被代答：旧卡收起，追加后端推进后的新题。
      current.wizard.busy = false;
      current.wizard.disabled = true;
      current.wizard.answeredLabel = "AI 接管";
      if (res.question) pushWizardTurn(res.question, res.ack || "");
      return;
    }
    if (next && res.ack) {
      // 正停在关键问题上：题卡保持可点，只补一句接管回执。
      const t = makeAssistantTurn();
      t.loading = false;
      t.note = true;
      t.text = res.ack;
      turns.value.push(t);
    }
    await scrollToBottom();
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `${next ? "打开" : "关闭"} AI 接管失败：${textOf(err)}`;
    turns.value.push(t);
    await scrollToBottom();
  }
}

/**
 * 旧存档里的用户气泡可能存的是内部枚举（original / serial / outline / cards）。
 *
 * 那时后端直接把 `value` 写进了对话记录，回放就会把英文键摊给作者看。
 * 这里按当前卡片的选项表反查中文文案；查不到再走一张固定的旧枚举表
 * （这些键的文案是稳定的，不会随卡片改版漂移）；仍查不到就原样返回。
 */
const LEGACY_ANSWER_LABELS: Record<string, string> = {
  original: "原创小说",
  continuation: "续写",
  role_chat: "角色对话",
  serial: "连载长篇",
  short: "短篇",
  outline: "章纲",
  cards: "角色卡",
  confirm: "确认",
  reuse: "复用已有档案",
};

function legacyAnswerLabel(card: WizardCard | undefined, raw: string): string {
  const text = (raw ?? "").trim();
  if (!text) return text;
  const hit = (card?.options || []).find((o) => String(o.value) === text);
  if (hit?.label) return hit.label;
  return LEGACY_ANSWER_LABELS[text] ?? text;
}

/**
 * 把服务端对话记录里的**结构化内容**合并回本机气泡。
 *
 * 本地历史已经存了这条会话的完整文字；服务端记录只补本地不存的东西：
 * 引导题卡、执行结果、蒸馏回执、方法包草稿、章节卡。旧实现把服务端消息
 * 再追加一遍，刷新一次就多一份，而且重复内容被 `saveHistory` 写回
 * localStorage，越刷越多。这里只做「匹配 + 合并」，不再新造文字气泡；
 * 服务端记录是全项目、跨本机会话的，找不到对应气泡也不该搬进当前会话。
 *
 * 匹配按角色 + 归一化正文：引导题的本地正文是「引导语 + 题目正文」，
 * 服务端只存题目正文，所以题卡/结果允许包含关系。
 *
 * 返回是否合并过「执行结果」——`loadWizard` 据此避免重复画一次。
 */
function restoreTurns(items: WizardMessage[]): boolean {
  const used = new Set<number>();
  let cursor = 0;
  let pendingQuestion: Turn | null = null;
  //: 待答题卡属于哪一次引导会话：只有同一会话里的用户消息才算它的作答。
  let pendingSessionId: number | null = null;
  let restoredResult = false;

  const norm = (text: string) => text.replace(/\s+/g, " ").trim();
  const findTurn = (
    role: "user" | "assistant",
    raw: string,
    fuzzy: boolean,
  ): number => {
    const target = norm(raw);
    if (!target) return -1;
    for (let i = cursor; i < turns.value.length; i += 1) {
      if (used.has(i)) continue;
      const t = turns.value[i];
      if (t.role !== role) continue;
      const local = norm(t.role === "user" ? t.text : t.answer || t.text);
      if (!local) continue;
      if (local === target || (fuzzy && (local.includes(target) || target.includes(local)))) {
        return i;
      }
    }
    return -1;
  };
  /** 本地存档把助手正文放在 answer；引导气泡读的是 text。 */
  const ensureWizardText = (t: Turn) => {
    if (!t.text && t.answer) {
      t.text = t.answer;
      t.answer = "";
    }
  };

  for (const m of items) {
    if (m.role === "user") {
      const idx = findTurn("user", m.text, false);
      if (idx >= 0) {
        used.add(idx);
        cursor = idx + 1;
      }
      // 旧记录里角色卡 / 确认这类题存的是占位符「（已选择）」：回放时换成
      // 那张卡片的按钮文案，别让作者在历史里读到占位符。
      const card = pendingQuestion?.wizard?.question.card;
      const text =
        m.text === "（已选择）"
          ? String(card?.action_label || "").trim() || "已确认"
          : legacyAnswerLabel(card, m.text);
      // 只有同一引导会话里的用户消息才是这张题的作答：退出引导后继续的
      // 普通问答（session_id 为空）不能被错认成选了某个选项。
      if (
        pendingQuestion?.wizard
        && m.session_id !== null
        && m.session_id === pendingSessionId
      ) {
        // 用户这句话就是对上一张卡片的作答：把它收成一行已答状态，
        // 而不是让卡片停在「待选择」——历史卡片不该看起来还能点。
        pendingQuestion.wizard.answeredLabel = text;
        pendingQuestion.wizard.disabled = true;
      }
      pendingQuestion = null;
      pendingSessionId = null;
      continue;
    }

    const idx = findTurn(
      "assistant",
      m.text,
      m.kind === "wizard_question" || m.kind === "wizard_result",
    );
    // 找不到对应气泡：不新造（见函数头注释）。
    if (idx < 0) continue;
    used.add(idx);
    cursor = idx + 1;
    const t = turns.value[idx];

    if (m.kind === "wizard_question" && m.payload?.question) {
      ensureWizardText(t);
      t.wizard = {
        question: m.payload.question,
        answeredLabel: null,
        busy: false,
        disabled: true,
      };
      pendingQuestion = t;
      pendingSessionId = m.session_id;
    } else if (m.kind === "wizard_result" && m.payload?.result) {
      ensureWizardText(t);
      t.wizardResult = m.payload.result;
      restoredResult = true;
    } else if (m.kind === "notice") {
      const p = (m.payload || {}) as Record<string, unknown>;
      const noticeId = Number(p.notice_id ?? 0);
      ensureWizardText(t);
      // 记进 seenNotices：这条回执已经以历史气泡出现，轮询不要再补一遍。
      if (noticeId) seenNotices.add(noticeId);
      t.notice = {
        id: noticeId,
        kind: (p.notice_kind as WizardNotice["kind"]) || "distill_done",
        job_id: Number(p.job_id ?? 0),
        payload: p as WizardNoticePayload,
        created_at: m.created_at,
      };
      // 这条回执已经在历史里展示过了：顺手标掉，避免它永远以「未消费」的身份
      // 跟着每次历史回放重复出现。标失败无所谓，下次进来还会再标一次。
      if (noticeId) void api.ackWizardNotice(projectId, noticeId).catch(() => {});
    } else if (m.kind === "genre_pack_draft") {
      const p = (m.payload || {}) as Record<string, unknown>;
      if (p.dismissed) continue; // 用户点过「先不用」：历史回放也不再画这张卡
      const packId = String(p.pack_id || "").trim();
      if (packId && seenPackDrafts.has(packId)) {
        // 轮询已经画过这张草稿卡：历史回放不重复画第二条。
        continue;
      }
      if (packId) {
        ensureWizardText(t);
        seenPackDrafts.add(packId);
        t.packDraft = {
          pack_id: packId,
          title: String(p.title || packId),
          sections: Array.isArray(p.sections) ? (p.sections as string[]) : [],
          bodies: (p.bodies && typeof p.bodies === "object")
            ? (p.bodies as Record<string, string>)
            : undefined,
          source_urls: Array.isArray(p.source_urls) ? (p.source_urls as string[]) : [],
          message: m.text,
        };
      }
    } else if (m.kind === "chapter") {
      const p = (m.payload || {}) as Record<string, unknown>;
      const gid = Number(p.generation_id ?? 0);
      ensureWizardText(t);
      t.chapter = {
        generationId: gid,
        segmentNo: Number(p.segment_no ?? 0),
        chapterRange: (p.chapter_range as string) || null,
        chars: Number(p.chars ?? 0),
      };
      if (gid) void loadSentencesFor(gid);
    }
  }
  const last = turns.value[turns.value.length - 1];
  void scrollToBottom(Boolean(last?.chapter));
  return restoredResult;
}

/** 进入页面时恢复上次进度：先回放历史对话，再画「现在停在哪一步」。 */
async function loadWizard(): Promise<void> {
  // 历史与当前状态是两次读：历史要「说过什么」，state 要「停在哪一题」。
  // 历史读失败不该挡住当前题——两者互不依赖，失败就只少一段回放。
  let restoredResult = false;
  // 章节卡只存 generation_id：先取正文，再回放历史，刷新后章节才能直接展开。
  await loadGenerationsForChat();
  try {
    const hist = await api.listWizardMessages(projectId);
    if (hist.items.length) restoredResult = restoreTurns(hist.items);
  } catch {
    /* 忽略：没有历史不影响继续问 */
  }
  // 消息里的 bible 是提交那一刻的快照；角色卡/角色删除是之后才写回项目的。
  // 用项目当前圣经刷新最后一张大纲结果，否则刷新页面会看到「角色卡 0 张」。
  const liveBible = project.value?.plot_bible as Record<string, unknown> | null | undefined;
  if (liveBible) {
    const latest = [...turns.value]
      .reverse()
      .find((t) => t.wizardResult?.stage === "outline" || t.wizardResult?.stage === "cards");
    if (latest?.wizardResult) latest.wizardResult.bible = liveBible;
  }
  try {
    const st = await api.getWizard(projectId);
    wizard.value = st.session;
    // 会话里的偏好是「这次引导实际在用的」：仅在用户从未显式选择时采用，
    // 否则刷新会把本机刚切好的「自由 / 接管」又拉回旧值。
    if (!hasSavedPrefs && (st.session?.mode === "flow" || st.session?.mode === "free")) {
      assistantMode.value = st.session.mode;
    }
    if (!hasSavedPrefs && typeof st.session?.auto_pilot === "boolean") {
      autoPilot.value = st.session.auto_pilot;
    }
    // 刷新后立即恢复蒸馏进度（不用等第一次轮询）。
    if (st.distill) distillJob.value = st.distill;
    if (!st.session) {
      // 上次引导已退出（aborted）或从未开始：历史里的题卡不再是「待答」，
      // 统一收成已退出状态，避免刷新后出现一排全 disabled 的死按钮。
      for (const t of turns.value) {
        if (t.wizard && !t.wizard.answeredLabel) {
          t.wizard.disabled = true;
          t.wizard.cancelled = true;
        }
      }
      return;
    }
    if (st.session.status === "active" && st.question) {
      const last = turns.value[turns.value.length - 1];
      const isCurrent =
        !!last?.wizard &&
        last.wizard.question.step === st.question.step &&
        !last.wizard.answeredLabel;
      if (isCurrent && last.wizard) {
        // 历史最后一条就是当前题：解除只读，让用户接着答，别再画一张重复的。
        last.wizard.disabled = false;
        // 角色卡步骤：刷新后重新接上后端刚返回的卡预览（历史消息里不存卡）。
        if (st.cards_preview) last.wizardResult = st.cards_preview;
      } else {
        pushWizardTurn(st.question, "上次问到这一步，接着来。", st.cards_preview);
      }
    } else if (
      st.session.status === "committed" &&
      st.session.result &&
      !restoredResult
    ) {
      // 只补回「本来就在这条对话里」的结果：用户刚点「新建对话」时
      // turns 是空的，不能把上一轮引导的结果搬进新会话。
      if (turns.value.length) applyCommitResult(st.session.result);
    }
  } catch {
    /* 忽略：引导不可用不影响问答 */
  }
}

async function answerStep(turn: Turn, value: unknown, label: string): Promise<void> {
  const ws = turn.wizard;
  if (!ws || ws.busy) return;
  ws.busy = true;
  const question = ws.question;
  turns.value.push(makeUserTurn(label));
  await scrollToBottom();
  try {
    const res = await api.answerWizard(projectId, {
      step_key: question.step,
      value,
      mode: assistantMode.value,
      auto_pilot: autoPilot.value,
    });
    ws.busy = false;
    ws.disabled = true;
    ws.answeredLabel = label;
    wizard.value = res.session;
    if (res.done && res.result) applyCommitResult(res.result);
    else if (res.question) pushWizardTurn(res.question, "", res.cards_preview);
  } catch (err) {
    ws.busy = false;
    turn.error = `这一步没提交成功：${textOf(err)}`;
  }
}

async function skipStep(turn: Turn): Promise<void> {
  const ws = turn.wizard;
  if (!ws || ws.busy) return;
  ws.busy = true;
  turns.value.push(makeUserTurn("使用默认值"));
  try {
    const res = await api.answerWizard(projectId, {
      step_key: ws.question.step,
      skip: true,
      mode: assistantMode.value,
      auto_pilot: autoPilot.value,
    });
    ws.busy = false;
    ws.disabled = true;
    ws.answeredLabel = "使用默认值";
    wizard.value = res.session;
    if (res.done && res.result) applyCommitResult(res.result);
    else if (res.question) pushWizardTurn(res.question, "", res.cards_preview);
  } catch (err) {
    ws.busy = false;
    turn.error = `跳过失败：${textOf(err)}`;
  }
}

/** 上一步 / 点汇总行跳回：都走同一个「重新画当前题」的路径。 */
async function revisitStep(
  turn: Turn,
  fetcher: () => Promise<{
    session: WizardSessionView | null;
    question: WizardQuestion | null;
    cards_preview?: WizardCommitResult | null;
  }>,
  intro: string,
): Promise<void> {
  const ws = turn.wizard;
  if (!ws || ws.busy) return;
  ws.busy = true;
  try {
    const st = await fetcher();
    ws.busy = false;
    ws.disabled = true;
    wizard.value = st.session;
    if (st.question) pushWizardTurn(st.question, intro, st.cards_preview);
  } catch (err) {
    ws.busy = false;
    turn.error = `无法回到上一步：${textOf(err)}`;
  }
}

function backStep(turn: Turn): void {
  void revisitStep(turn, () => api.backWizard(projectId), "回到上一步，改完继续。");
}

/**
 * 引导进行中的一句话：交给后端的引导解析器。
 *
 * 四种结局（mode）：
 *   answered —— 真在作答：收起当前卡片，下一条回复开头带回执；
 *   explain / clarify —— 追问或没听懂：**不推进**，当前卡片保持可点，
 *     只追加一条解释气泡。这是「对话流」和「一问一卡」的核心差别；
 *   action —— 助理改了一次配置（档位 / 采样章数 / 字数 / 流程）：不推进
 *     作答语义，回执里带「旧值 → 新值 + 影响」，并给出可撤销 id。
 */
async function sayInWizard(text: string): Promise<void> {
  if (wizardBusy.value) return;
  const current = [...turns.value].reverse().find((t) => t.wizard && !t.wizard.disabled);
  const ws = current?.wizard ?? null;
  if (ws) ws.busy = true;
  wizardBusy.value = true;
  turns.value.push(makeUserTurn(text));
  await scrollToBottom();
  try {
    const res = await api.sayWizard(projectId, text, {
      mode: assistantMode.value,
      auto_pilot: autoPilot.value,
    });
    wizard.value = res.session;
    if (res.mode === "answered") {
      if (ws) {
        ws.busy = false;
        ws.disabled = true;
        ws.answeredLabel = res.echo || res.ack || text;
      }
      if (res.done && res.result) applyCommitResult(res.result);
      else if (res.question) pushWizardTurn(res.question, "", res.cards_preview);
    } else if (res.mode === "action") {
      if (ws) ws.busy = false;
      const t = makeAssistantTurn();
      t.loading = false;
      t.note = true;
      t.text = res.message || "";
      t.action = res.action ?? null;
      t.undoId = res.undo_id ?? null;
      t.undoable = res.undoable === true;
      turns.value.push(t);
      refreshQuestionAfterAction(ws, res);
    } else {
      if (ws) ws.busy = false;
      const t = makeAssistantTurn();
      t.loading = false;
      t.note = true;
      t.text = res.message || "";
      turns.value.push(t);
    }
  } catch (err) {
    if (ws) ws.busy = false;
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `发送失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    wizardBusy.value = false;
    await scrollToBottom();
  }
}

/**
 * 写操作之后刷新卡片。
 *
 * 动作**不推进作答**，但可能改掉当前题的内容（例如采样章数改了，蒸馏卡的
 * 章数/耗时都要重算），也可能把当前题跳走（skip_step）。所以：
 *   - 还是同一题 → 就地换掉 question（卡片保持可点）；
 *   - 换题了 → 旧卡收起成只读，追加新卡。
 */
function refreshQuestionAfterAction(
  ws: WizardStepState | null,
  res: WizardSayResponse,
): void {
  const nextQ = res.question;
  if (!nextQ) return;
  if (ws && ws.question.step === nextQ.step) {
    ws.question = nextQ;
    ws.answeredLabel = null;
    return;
  }
  if (ws) {
    ws.busy = false;
    ws.disabled = true;
  }
  pushWizardTurn(nextQ);
}

/** 撤销上一次写操作（审计 id 来自 action 回执）。 */
async function undoAction(turn: Turn): Promise<void> {
  if (turn.undoBusy || !turn.undoId) return;
  turn.undoBusy = true;
  try {
    const res = await api.undoWizard(projectId, turn.undoId);
    turn.undoBusy = false;
    turn.undoDone = true;
    turn.undoId = null;
    wizard.value = res.session;
    const t = makeAssistantTurn();
    t.loading = false;
    t.note = true;
    t.text = res.message || "已撤销。";
    turns.value.push(t);
    const current = [...turns.value].reverse().find((x) => x.wizard && !x.wizard.disabled);
    refreshQuestionAfterAction(current?.wizard ?? null, res);
  } catch (err) {
    turn.undoBusy = false;
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `撤销失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    await scrollToBottom();
  }
}

function gotoStep(turn: Turn, step: string): void {
  void revisitStep(
    turn,
    () => api.gotoWizard(projectId, step),
    "跳回这一项，改完继续。",
  );
}

function canRun(result: WizardCommitResult | null | undefined): boolean {
  if (!result) return false;
  if (result.kind === "role_chat") return false;
  return result.stage === "ready" || result.stage === "outline";
}

async function runGeneration(turn: Turn): Promise<void> {
  if (runBusy.value) return;
  runBusy.value = true;
  try {
    const res = await api.runWizard(projectId);
    if (turn.wizardResult) turn.wizardResult = res.result;
    pushResultTurn(res.result, "写好了，下面是本次落笔的段落。");
    askRevisionForWizardResult(res.result);
    // 正文已落库，侧栏「已写正文 / 剧情圣经」与工序链必须跟着刷新，
    // 否则会停在开写前的 0 段 · 0 字。
    void loadDesk();
    void loadWorkflow();
    refreshProject();
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `开写失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    runBusy.value = false;
    await scrollToBottom();
  }
}

// 蒸馏完成后的「用档案重建角色卡」：只重建卡，不动剧情圣经/世界观。
const rebuildCardsBusy = ref(false);
async function rebuildCardsWithArchive(): Promise<void> {
  if (rebuildCardsBusy.value) return;
  rebuildCardsBusy.value = true;
  try {
    const res = await api.rebuildWizardCardsWithArchive(projectId);
    const t = makeAssistantTurn();
    t.loading = false;
    t.answer = res.message;
    turns.value.push(t);
    await scrollToBottom();
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `重建角色卡失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    rebuildCardsBusy.value = false;
  }
}

type BibleCharacterView = {
  name: string;
  role: string;
  card: Record<string, unknown> | null;
};

function asText(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

/** 从剧情圣经里取角色（带卡），供角色卡面板渲染。 */
function bibleCharacters(result: WizardCommitResult): BibleCharacterView[] {
  const bible = result.bible as Record<string, unknown> | null | undefined;
  const raw = bible && Array.isArray(bible.characters) ? bible.characters : [];
  const out: BibleCharacterView[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const c = item as Record<string, unknown>;
    const name = asText(c.name).trim();
    if (!name) continue;
    out.push({
      name,
      role: asText(c.role),
      card: c.card && typeof c.card === "object"
        ? (c.card as Record<string, unknown>)
        : null,
    });
  }
  return out;
}

async function regenerateCards(
  turn: Turn,
  names: string[] = [],
  key = "all",
): Promise<void> {
  const result = turn.wizardResult;
  if (cardsBusyName.value || !result) return;
  cardsBusyName.value = key;
  try {
    const res = await api.regenerateWizardCards(projectId, names);
    result.bible = res.bible;
    result.character_cards = res.character_cards;
    result.message = [result.message, res.message].filter(Boolean).join("");
  } catch (err) {
    const t = makeAssistantTurn();
    t.loading = false;
    t.error = `角色卡生成失败：${textOf(err)}`;
    turns.value.push(t);
  } finally {
    cardsBusyName.value = null;
    await scrollToBottom();
  }
}

/** 就地编辑的字段（与 character_card 的 身份/声纹 分组一一对应）。 */
const CARD_FIELDS: Array<{ key: string; label: string; hint: string }> = [
  { key: "性别", label: "性别", hint: "男 / 女" },
  { key: "年龄", label: "年龄", hint: "27岁" },
  { key: "身份职业", label: "身份职业", hint: "夜班观测员" },
  { key: "外貌", label: "外貌", hint: "标志性细节" },
  { key: "出身背景", label: "出身背景", hint: "从哪来、经历过什么" },
  { key: "自称", label: "自称", hint: "我 / 在下 / 本人" },
  { key: "称呼他人", label: "称呼他人", hint: "顿号分隔：小满、周主管" },
  { key: "句长", label: "句长", hint: "极短 / 短 / 中 / 长" },
  { key: "句末", label: "句末", hint: "直陈收尾 / 常用「呢」「吧」" },
  { key: "口头禅", label: "口头禅", hint: "顿号分隔" },
  { key: "禁用词", label: "禁用词", hint: "顿号分隔" },
  { key: "语气底色", label: "语气底色", hint: "压着说话 / 居高临下" },
];

function cardListText(value: unknown): string {
  return Array.isArray(value)
    ? value.map(asText).filter(Boolean).join("、")
    : asText(value);
}

function splitCardList(value: string): string[] {
  return value
    .split(/[、,，;；\s]+/)
    .map((x) => x.trim())
    .filter(Boolean)
    .slice(0, 6);
}

function compactCardGroup(group: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(group)) {
    if (Array.isArray(value)) {
      if (value.length) out[key] = value;
    } else if (typeof value === "string" && value.trim()) {
      out[key] = value.trim();
    }
  }
  return out;
}

function beginCardEdit(c: BibleCharacterView, turn: Turn): void {
  const card = c.card || {};
  const ident = (card["身份"] as Record<string, unknown>) || {};
  const voice = (card["声纹"] as Record<string, unknown>) || {};
  cardDraft.value = {
    性别: asText(ident["性别"]),
    年龄: asText(ident["年龄"]),
    身份职业: asText(ident["身份职业"]),
    外貌: asText(ident["外貌"]),
    出身背景: asText(ident["出身背景"]),
    自称: asText(voice["自称"]),
    称呼他人: cardListText(voice["称呼他人"]),
    句长: asText(voice["句长"]),
    句末: asText(voice["句末"]),
    口头禅: cardListText(voice["口头禅"]),
    禁用词: cardListText(voice["禁用词"]),
    语气底色: asText(voice["语气底色"]),
  };
  cardEditTurn.value = turn;
  cardEditName.value = c.name;
  cardEditError.value = null;
  resetCardEditResize();
}

function cancelCardEdit(): void {
  cardEditName.value = null;
  cardEditTurn.value = null;
  cardEditError.value = null;
}

async function saveCard(): Promise<void> {
  const turn = cardEditTurn.value;
  const name = cardEditName.value;
  const result = turn?.wizardResult;
  if (!turn || !name || !result || cardSaving.value) return;
  cardSaving.value = true;
  cardEditError.value = null;
  try {
    const d = cardDraft.value;
    const identity = compactCardGroup({
      性别: d.性别, 年龄: d.年龄, 身份职业: d.身份职业,
      外貌: d.外貌, 出身背景: d.出身背景,
    });
    const voice = compactCardGroup({
      自称: d.自称, 称呼他人: splitCardList(d.称呼他人),
      句长: d.句长, 句末: d.句末,
      口头禅: splitCardList(d.口头禅), 禁用词: splitCardList(d.禁用词),
      语气底色: d.语气底色,
    });
    if (!Object.keys(identity).length && !Object.keys(voice).length) {
      cardEditError.value = "至少填写一项再保存。";
      return;
    }
    // 只改身份/声纹两组，能力、关系、量级原样保留（否则编辑一次就丢）。
    const existing = bibleCharacters(result).find((x) => x.name === name)?.card || {};
    const res = await api.updateWizardCard(projectId, name, {
      ...existing,
      身份: identity,
      声纹: voice,
    });
    result.bible = res.bible;
    result.character_cards = res.character_cards;
    result.message = [result.message, res.message].filter(Boolean).join("");
    // 保存成功后关闭弹窗；失败则保留窗口与错误提示。
    cancelCardEdit();
  } catch (err) {
    cardEditError.value = textOf(err);
  } finally {
    cardSaving.value = false;
  }
}

async function deleteCard(turn: Turn, name: string): Promise<void> {
  const result = turn.wizardResult;
  if (!result || cardDeleting.value) return;
  cardDeleting.value = true;
  cardEditError.value = null;
  try {
    const res = await api.deleteWizardCard(projectId, name);
    result.bible = res.bible;
    result.character_cards = res.character_cards;
    result.message = [result.message, res.message].filter(Boolean).join("");
    if (cardEditName.value === name) cardEditName.value = null;
  } catch (err) {
    cardEditError.value = textOf(err);
  } finally {
    cardDeleting.value = false;
  }
}

async function removeCharacter(turn: Turn, name: string): Promise<void> {
  const result = turn.wizardResult;
  if (!result || characterRemoving.value) return;
  characterRemoving.value = true;
  cardEditError.value = null;
  try {
    const res = await api.removeWizardCharacter(projectId, name);
    result.bible = res.bible;
    result.message = [result.message, res.message].filter(Boolean).join("");
    if (cardEditName.value === name) cardEditName.value = null;
  } catch (err) {
    cardEditError.value = textOf(err);
  } finally {
    characterRemoving.value = false;
  }
}

function exitRole(): void {
  roleMode.value = null;
  const t = makeAssistantTurn();
  t.loading = false;
  t.answer = "已退出角色对话，回到普通问答。想再聊，点输入框上方的「角色对话」。";
  turns.value.push(t);
  void scrollToBottom();
}

/** 角色对话的历史只带最近 8 句，避免提示词无限膨胀。 */
function recentRoleHistory(): { role: string; content: string }[] {
  return turns.value
    .slice(-9, -1)
    .filter((t) => t.role === "user" || t.answer)
    .map((t) => ({
      role: t.role,
      content: t.role === "user" ? t.text : t.answer,
    }));
}

// ==================================================================
// 问答
// ==================================================================

/** 把一次问答响应（流式 done 或一次性 /qa）落到气泡上。 */
function applyAssistantResult(turn: Turn, res: AssistantQaResponse, discussion: boolean): void {
  // 流式已经逐字写在 turn.answer 上；done 里的完整回答只用于「一个字都没收到」
  // 的兜底。无条件覆盖会让整段正文在收尾瞬间重排（看起来像闪一下/被替换）。
  if (!turn.answer) turn.answer = res.answer || "";
  turn.evidence = res.evidence ?? [];
  turn.webSources = res.web_sources ?? [];
  turn.webSearch = res.web_search ?? null;
  turn.thinking = res.thinking ?? null;
  turn.confidence = res.confidence ?? 0;
  turn.agentRunId = res.agent_run_id ?? 0;
  // agent 自主调的诊断 / 日志 / 审核结果：新后端会给 issues + rules_evaluated，
  // 旧后端不给 → 空数组 → 整段不渲染（不留空态）。
  turn.issues = res.issues ?? res.findings ?? [];
  turn.rulesEvaluated = res.rules_evaluated ?? [];
  // 工具调用轨迹：旧后端不返回 tool_mode / tool_trace → 空值 → 整块不渲染。
  turn.toolMode = res.tool_mode ?? "";
  turn.toolTrace = res.tool_trace ?? [];
  turn.toolSteps = res.tool_steps ?? 0;
  turn.forcedWrapUp = res.forced_wrap_up ?? false;
  turn.toolResults = res.tool_results ?? {};
  turn.toolFallbackReason = res.tool_fallback_reason ?? "";
  // 打转检测 / 无据断言 / 可信度：旧后端不返回 → null / [] / undefined，
  // 界面整块不渲染（不留空态）。
  turn.stagnation = res.stagnation ?? null;
  turn.unsupportedClaims = res.unsupported_claims ?? [];
  // 本次读了哪些附件、是否由模型规划（旧后端不返回 → null，不渲染）。
  turn.attachmentPlan = res.attachments ?? null;
  turn.cards = (discussion ? [] : res.pending_actions ?? []).map((action, feedbackIndex) => ({
    feedbackIndex,
    key: nextKey("card"),
    action,
    state: "pending" as CardState,
    rows: detailRows(action),
    notice: "",
    result: null,
    applied: false,
    trace: [],
    startedAt: null,
    baseCount: null,
    sawLanding: false,
    traceSupported: true,
  }));
  turn.autonomy = res.autonomy;
  // 说「记住…」/「忘掉…」时后端直接回了处理结果：抽屉与计数跟着刷新。
  if (res.memory_changed) memories.value = res.memories ?? [];
  // 自由模式 + AI 接管：只有安全条件通过的单张动作会自动执行。
  const autonomyFailed = res.autonomy?.decisions?.some((item) => item.status === "failed") ?? false;
  if (!discussion && assistantMode.value === "free" && autoPilot.value && !res.autonomy?.executed?.length && !autonomyFailed) {
    // 同一轮多张卡可能相互依赖，等待用户逐项确认。
    const pending = turn.cards.filter((card) => card.state === "pending");
    const card = pending[0];
    if (pending.length === 1 && card && canAutoRunCreativeAction(card.action)) {
      void confirmCard(card);
    }
  }
}

async function send(): Promise<void> {
  if (!canSend.value) return;
  const input = query.value.trim() || "请检查附件文本";
  const discussion = reviewing.value || input.startsWith("只讨论");
  const q = discussion && !input.startsWith("只讨论") ? "只讨论，先别改正文。\n" + input : input;

  // 「我想生成一本小说」= 流程模式下的引导入口：不丢给问答 agent，直接开状态机。
  // 自由模式则相反：交给 agent 自主推进，遇到关键抉择才问。
  if (
    shouldStartWizard(assistantMode.value)
    && !wizardActive.value
    && !roleMode.value
    && !discussion && !draft.value.items.length
    && looksLikeWizardIntent(q)
  ) {
    turns.value.push(makeUserTurn(q));
    query.value = "";
    await startWizardFlow("好，我一步一步问你。先定这次要做哪一种作品。");
    await scrollToBottom();
    return;
  }

  // 引导进行中：这句话先交给引导解析——可能是作答，也可能是追问（不推进）。
  if (
    shouldStartWizard(assistantMode.value)
    && wizardActive.value
    && !roleMode.value
  ) {
    if (wizardBusy.value) return;
    query.value = "";
    await sayInWizard(q);
    return;
  }

  // 先把 user 气泡插进去，assistant 占位气泡同时置 loading：
  // 否则「提问 → 等待 → 出结果」之间界面是空的，用户会以为没点上。
  // 附件只随**普通问答**走；上传中/失败的草稿绝不能被静默丢掉。
  const body = draft.value.request(q);
  if (draft.value.items.length && !body) {
    const notice = makeAssistantTurn();
    notice.loading = false;
    notice.answer = "附件还在上传中或上传失败，请先处理附件草稿再发送。";
    turns.value.push(notice);
    await scrollToBottom();
    return;
  }
  const userTurn = makeUserTurn(q);
  userTurn.attachments = draft.value.items.map((item) => ({
    key: item.key,
    filename: item.metadata!.filename,
  }));
  turns.value.push(userTurn);
  // 必须是 reactive 代理：流式 delta 直接改这个对象；若只把原始对象 push
  // 进 ref 数组，后续 `turn.answer += delta` 不会触发视图更新，看起来就像
  // 「生成完了才一次性出现」。
  const turn = reactive(makeAssistantTurn());
  turns.value.push(turn);
  query.value = "";
  sending.value = true;
  await scrollToBottom(true);

  try {
    if (roleMode.value) {
      // 角色对话：只读角色卡 + 助手模型，不触发问答 agent 的检索/工具。
      const res = await api.wizardRoleChat(projectId, q, recentRoleHistory());
      turn.answer = res.answer;
      turn.loading = false;
      return;
    }
    const request: AssistantQaRequest = {
      ...(body ?? { project_id: projectId, query: q }),
      // 后端按会话取「最近对话」：带上当前本机会话 id，新建会话就不续旧上下文。
      chat_session_id: ensureChatSessionId(),
      mode: assistantMode.value,
      auto_pilot: discussion ? false : autoPilot.value,
    };
    let res: AssistantQaResponse | null = null;
    turn.streaming = true;
    try {
      // 剧情讨论走 SSE：先出资料、再逐字吐答案。
      res = await api.assistantChatStream(
        request,
        (delta) => {
          turn.answer += delta;
          // 首字一到就收掉「正在读资料」，让正文直接占位。
          turn.loading = false;
          void scrollToBottom();
        },
        (meta) => {
          turn.agentRunId = meta.agent_run_id;
          if (typeof meta.confidence === "number") turn.confidence = meta.confidence;
          if (typeof meta.evidence_count === "number") {
            turn.liveEvidenceCount = meta.evidence_count;
          }
        },
        (steps, append) => {
          const mapped = steps.map((step) => ({
            name: step.name,
            meta: step.meta ?? "",
            detail: step.detail ?? "",
          }));
          if (append) {
            // 增量进度：逐条追加（占位已改为 exec_event，见 onExec 回调）。
            turn.liveSteps = [...(turn.liveSteps ?? []), ...mapped];
          } else {
            // 整轮覆盖：后端最后会发一次完整列表，用于校正增量结果。
            turn.liveSteps = mapped;
          }
          void scrollToBottom();
        },
        (ev) => {
          // exec_event（upgrade2 / U-A）：同 seq 重复到达丢弃、steps 按 tool.seq 排序（VA5）。
          const next = applyExecEvent(turnExecState(turn), ev);
          writeExecState(turn, next);
          void scrollToBottom();
        },
      );
    } catch (streamErr) {
      // 一个字都没收到时回落到一次性问答（旧能力不丢）；已出字则保留正文报错。
      if (!turn.answer) {
        // 失败流的旧 phase / 步骤属于「失败的那次尝试」，不能与回退结果拼在
        // 同一条气泡里（否则成功回答旁边挂着红色出错和旧工具计数）。
        writeExecState(turn, emptyExecState());
        try {
          res = await api.assistantQa(request);
        } catch (fallbackErr) {
          writeExecState(turn, settleExecState(
            emptyExecState(), "error", `执行失败：${textOf(fallbackErr)}`));
          throw fallbackErr;
        }
        writeExecState(turn, settleExecState(
          emptyExecState(), "done", "已切换为一次性回答并完成"));
      } else {
        throw streamErr;
      }
    }
    if (res) applyAssistantResult(turn, res, discussion);
    // 老后端或丢帧：已有真实执行帧但一直没收到 done / error → 用实际成功响应
    // 做一条本地收尾（seq 严格递增），不让状态永远停在「思考」。
    if (hasExecFrames(turn) && turn.phase !== "done" && turn.phase !== "error") {
      const settled = settleExecState(turnExecState(turn), "done", "回答已完成");
      if (settled.pendingCount === null && turn.cards.length > 0) {
        settled.pendingCount = turn.cards.length;
      }
      writeExecState(turn, settled);
    }
    turn.loading = false;
    // 请求已把附件 id 交给后端（答疑/提卡都在服务端完成），草稿可以清空；
    // 真正的写库仍要用户在上方卡片上点确认。
    resetAttachments();
  } catch (err) {
    turn.error = `问答失败：${textOf(err)}`;
    if (turn.phase !== "error") {
      writeExecState(turn, settleExecState(
        turnExecState(turn), "error", `问答失败：${textOf(err)}`));
    }
    turn.loading = false;
  } finally {
    turn.streaming = false;
    sending.value = false;
    // 这一轮可能推进了工序（生成/提案/改设定），计划卡要跟着刷新。
    void loadWorkflow();
    await scrollToBottom();
  }
}

/** Enter 发送、Shift+Enter 换行由输入区组件处理（含输入法组合态保护）。 */

/**
 * 刷新中断的半截回答：把上一条用户提问填回输入框并聚焦，
 * 让作者按一次 Enter 就能重发，不用自己翻历史复制。
 */
function refillInterrupted(turn: Turn): void {
  const idx = turns.value.indexOf(turn);
  for (let i = idx - 1; i >= 0; i -= 1) {
    const prev = turns.value[i];
    if (prev.role === "user" && prev.text.trim()) {
      appendToComposer(prev.text);
      return;
    }
  }
}

// ==================================================================
// 待确认卡片：确认 / 取消
// ==================================================================

// ------------------------------------------------------------------
// 执行轨迹：确认 → 请求发出 → 正文落库 → 完成/失败
// ------------------------------------------------------------------
//
// 为什么要有：卡片执行是**同步 HTTP**，生成一段动辄几分钟，期间只有一句
// 「执行中…」，用户无法判断是在写、卡住了、还是后端根本没跑。
//
// 轨迹只记**可验证的事实**：确认时刻、请求已发出、库里段数有没有长、最后
// 返回什么。不猜「正在组装上下文」这种前端看不见的阶段，也不画假进度条。

/** 每秒走一次，只为刷新「已等待 N 秒」；没有执行中的卡片就不动。 */
const traceNow = ref(Date.now());
const TRACE_POLL_MS = 2000;
const traceTimers = new Map<string, number>();
let traceClock: number | null = null;

function anyCardRunning(): boolean {
  return turns.value.some((t) => t.cards.some((c) => c.state === "running"));
}

function ensureTraceClock(): void {
  if (traceClock !== null) return;
  traceClock = window.setInterval(() => {
    // 后台标签页只更新一个时间戳也没意义：直接跳过，省掉无谓的渲染触发。
    if (document.hidden) return;
    if (anyCardRunning()) traceNow.value = Date.now();
  }, 1000);
}

function pushTrace(card: ActionCard, text: string, tone: TraceStep["tone"] = "info"): void {
  card.trace.push({ at: Date.now(), text, tone });
}

/** 已等待时长（「42 秒」/「3 分 05 秒」）。 */
function elapsedText(card: ActionCard): string {
  if (card.startedAt === null) return "";
  const total = Math.max(0, Math.round((traceNow.value - card.startedAt) / 1000));
  if (total < 60) return `${total} 秒`;
  return `${Math.floor(total / 60)} 分 ${String(total % 60).padStart(2, "0")} 秒`;
}

function stopTrace(card: ActionCard): void {
  const id = traceTimers.get(card.key);
  if (id !== undefined) {
    window.clearTimeout(id);
    traceTimers.delete(card.key);
  }
}

function scheduleTrace(card: ActionCard): void {
  stopTrace(card);
  traceTimers.set(
    card.key,
    window.setTimeout(() => {
      traceTimers.delete(card.key);
      void pollCardTrace(card);
    }, TRACE_POLL_MS),
  );
}

/**
 * 读一次库里的段数，判断本次生成是否已落库。
 *
 * 只调 `/generation-status`（四个字段），不碰 `/generations/{id}`
 * ——后者连全部正文一起返回，轮询它等于每 2 秒搬一次整本书。
 */
async function pollCardTrace(card: ActionCard): Promise<void> {
  if (card.state !== "running" || !card.traceSupported) return;
  // 后台标签页不请求进度：保留定时器但跳过 API，回到前台后自然续上。
  if (document.hidden) {
    scheduleTrace(card);
    return;
  }
  try {
    const st = await api.generationStatus(projectId);
    if (card.state !== "running") return;
    if (card.baseCount === null) {
      // 第一次读到的是**本次生成之前**的基线（确认后立刻读，不等 2 秒）。
      card.baseCount = st.count;
      if (st.last_segment_no !== null) {
        pushTrace(card, `基线：已有 ${st.count} 段（最新第 ${st.last_segment_no} 段）`);
      }
    } else if (st.count > card.baseCount && !card.sawLanding) {
      card.sawLanding = true;
      const chapter = st.last_chapter ? ` · ${st.last_chapter}` : "";
      pushTrace(card, `正文已写入：第 ${st.last_segment_no} 段${chapter}`, "ok");
    }
  } catch (err) {
    if (statusOf(err) === 404) {
      // 旧后端还没有这个端点：停轮询，但不把「查不到进度」当成执行失败。
      card.traceSupported = false;
      pushTrace(card, "暂时查不到进度，只显示等待时长");
      return;
    }
    // 网络闪断：下一轮继续，不往轨迹里灌噪音。
  }
  if (card.state === "running") scheduleTrace(card);
}

/**
 * 附件投放卡上的「剔除混书块」勾选（按 card.key 存）。
 *
 * 这是**唯一**一处前端会改服务端下发的 body：`drop_foreign_blocks` 本来就是
 * 给用户选的开关（服务端默认 False = 只报不删），勾选框在卡上，值只能由
 * 用户点出来。其余字段仍然原样回传，不在这里拼。
 */
const dropForeignBlocks = reactive<Record<string, boolean>>({});

/**
 * 执行卡片。
 *
 * 关键约定：这里**不构造任何请求字段**。endpoint / method / body 全部来自
 * 服务端下发的 action，请求由 `api.assistantRunPendingAction` 原样发出。
 * 前端一旦开始「拼」body（比如补 project_id、填 after_text），契约就变成
 * 两份各改一半，漂移时表现为运行期 422 且极难定位。
 *
 * 唯一例外是附件投放的 `drop_foreign_blocks`：它是服务端显式留给用户选的
 * 开关（默认 False），勾选框就在卡上，见 `dropForeignBlocks`。
 */
async function confirmCard(card: ActionCard): Promise<void> {
  if (card.state !== "pending" && card.state !== "failed") return;
  card.state = "running";
  card.notice = "";
  card.result = null;
  card.trace = [];
  card.startedAt = Date.now();
  card.baseCount = null;
  card.sawLanding = false;
  card.traceSupported = true;
  traceNow.value = card.startedAt;
  ensureTraceClock();
  pushTrace(card, "已确认，开始执行");
  pushTrace(card, "请求已发出，等待生成器返回（正文写入后才回话）");
  // 立刻取一次基线，再把「落库」判断留给 2 秒一次的轮询。
  void pollCardTrace(card);
  try {
    const body =
      card.action.kind === "ingest_attachment" && dropForeignBlocks[card.key]
        ? { ...card.action.body, drop_foreign_blocks: true }
        : card.action.body;
    const res = await api.assistantRunPendingAction(
      card.action.endpoint,
      card.action.method,
      body,
    );
    card.state = "confirmed";
    card.result = res;
    if (isGenerationCard(card) && res.segment && typeof res.segment === "object") {
      const seg = res.segment as Partial<GenerationOut>;
      if (seg.id && seg.segment_no) {
        card.segmentNo = seg.segment_no;
        card.generationId = seg.id;
        card.textVersion = seg.text_version;
        card.preview = seg.text?.slice(0, 150);
      }
    }
    card.notice = describeResult(res, card.action.kind);
    pushTrace(card, `完成，总耗时 ${elapsedText(card)}`, "ok");
    // 正文可能刚落库：目录和字数跟着刷新（失败也不影响卡片结论）。
    void loadDesk();
    // 生成/提案会推进工序链，计划卡跟着重算。
    void loadWorkflow();
    // 动作提案确认后要立刻出现在「等着你批准的动作」里，不让用户自己点刷新。
    if (card.action.kind === "action_proposal") {
      void ctxPanelRef.value?.reloadWorkflow();
    }
    // 批次二：图谱类操作会改变工序链的判据（有无图谱 / 抽取状态），
    // 让右栏重算，避免还显示「待建图谱」。
    if (
      card.action.kind === "kg_rebuild"
      || card.action.kind === "kg_worker_requeue"
      || card.action.kind === "kg_worker_recover"
      || card.action.kind === "kg_worker_backfill"
    ) {
      void ctxPanelRef.value?.reloadWorkflow();
    }
  } catch (err) {
    const status = statusOf(err);
    const detail = detailOf(err);
    card.state = "failed";
    card.result = null;
    if (status === 409 && detail?.error === "stale") {
      card.notice =
        "执行被拒：目标内容已被改动，请基于最新内容重新发起。" +
        `（提示：${detail.hint ?? detail.message ?? "内容已过期"}）`;
    } else if (status === 409) {
      card.notice = `执行被拒绝：${textOf(err)}`;
    } else if (status === 400) {
      card.notice = `请求被拒绝：${textOf(err)}`;
    } else {
      card.notice = status == null
        ? `执行失败：${textOf(err)}`
        : `执行失败（${status}）：${textOf(err)}`;
    }
    pushTrace(card, `失败，持续 ${elapsedText(card)}`, "err");
  } finally {
    stopTrace(card);
  }
}

/** 取消：把卡片从这一轮里摘掉。不发任何请求。 */
function cancelCard(turn: Turn, card: ActionCard): void {
  if (card.state === "running" || card.state === "confirmed") return;
  const i = turn.cards.indexOf(card);
  if (i >= 0) turn.cards.splice(i, 1);
}

// ==================================================================
// 写作面板：正文生成从聊天里拆出去
// ==================================================================
//
// 卡片上点「在写作面板生成」后，聊天只保留一张状态卡，真正的流式正文
// 在右侧面板里写、看、改。这样对话流不会被几百字正文撑开，也不会让人
// 误以为「聊天 = 稿子」。

const writingOpen = ref(false);
const writingSegmentNo = ref<number | null>(null);
const writingInstruction = ref("");
const writingMode = ref<"view" | "continue" | "regenerate">("view");
/** 同一面板再次从卡片打开时递增，触发面板开始新一轮生成。 */
const writingRunKey = ref(0);
/** 当前由哪张卡片调起（只用于把生成结果写回那张卡）。 */
const writingCardKey = ref<string | null>(null);

const writingCard = computed<ActionCard | null>(() => {
  const key = writingCardKey.value;
  if (!key) return null;
  for (const turn of turns.value) {
    const found = turn.cards.find((c) => c.key === key);
    if (found) return found;
  }
  return null;
});

/** 生成类卡片：正文交给写作面板，不走 /assistant/invoke-generation 同步接口。 */
function isGenerationCard(card: ActionCard): boolean {
  if (card.action.kind === "invoke_generation") return true;
  const action = card.action.body?.action;
  return action === "generate_next" || action === "regenerate_segment";
}

const feedbackStore = useCreativeFeedback(projectId, () => activeSessionId.value, (draft) => {
  if (query.value.trim()) return "已保留输入框里的草稿。清空后可点“继续讨论”。";
  if (roleMode.value || wizardActive.value || sending.value) {
    return "请等当前对话结束后再点“继续讨论”。";
  }
  queueDraft(draft, true);
  memoryOpen.value = false;
  if (writingOpen.value) closeWritingPanel();
  void nextTick(() => composerRef.value?.focus());
  return "已拟好讨论稿，确认后再发送。";
});
provide(creativeFeedbackKey, feedbackStore);
const { history: feedbackHistory, error: feedbackError, loading: feedbackLoading } = feedbackStore;

function cardFeedbackTarget(turn: Turn, card: ActionCard): FeedbackTarget | undefined {
  if (card.state === "running" || turn.error || turn.interrupted) return;
  if (isGenerationCard(card) && card.state === "confirmed") {
    if (!card.generationId || !card.segmentNo) return;
    return generationTarget({
      id: card.generationId, segment_no: card.segmentNo, text_version: card.textVersion || undefined,
    }, turn.agentRunId);
  }
  if (!turn.agentRunId || card.feedbackIndex == null) return;
  return {
    target_key: `card:${turn.agentRunId}:${card.feedbackIndex}`,
    target_kind: "action_card",
    agent_run_id: turn.agentRunId,
  };
}

/** 主按钮文案：生成类卡片明确写「在写作面板」，避免以为点了就当场出正文。 */
function primaryLabel(card: ActionCard): string {
  if (isGenerationCard(card)) {
    if (card.state === "running") return "写作面板生成中…";
    if (card.state === "confirmed") return "已在写作面板完成";
    if (card.state === "failed") return "在写作面板重试";
    return "在写作面板生成";
  }
  if (card.state === "running") return "执行中…";
  if (card.state === "confirmed") return "已确认";
  if (card.state === "failed") return "重试";
  return "确认执行";
}

/**
 * 打开写作面板并接一张生成卡。
 *
 * 卡片进入 running 是「已转交」而不是「已完成」：真正的结果由面板的
 * generated / failed 事件写回。这样即使面板生成失败，卡片也不会显示成功。
 */
function openWritingPanel(card: ActionCard): void {
  const body = card.action.body ?? {};
  writingInstruction.value = typeof body.instruction === "string" ? body.instruction : "";
  const action = typeof body.action === "string" ? body.action : "generate_next";
  writingMode.value = action === "regenerate_segment" ? "regenerate" : "continue";
  writingSegmentNo.value = typeof body.segment_no === "number" ? body.segment_no : null;
  card.segmentNo = writingSegmentNo.value;
  writingCardKey.value = card.key;

  card.state = "running";
  card.notice = "";
  card.result = null;
  card.trace = [];
  card.startedAt = Date.now();
  card.baseCount = null;
  card.sawLanding = false;
  card.traceSupported = true;
  card.progressChars = 0;
  card.progressSeconds = 0;
  card.progressTarget = undefined;
  card.progressReasoning = 0;
  card.progressStage = undefined;
  traceNow.value = card.startedAt;
  ensureTraceClock();
  pushTrace(card, "已转交写作面板：正文在右侧面板内流式生成，聊天里不再展开");

  writingOpen.value = true;
  writingRunKey.value += 1;
}

/** 页头入口：只查看 / 修改，不自动生成。 */
function openWritingPanelPlain(): void {
  writingInstruction.value = "";
  writingMode.value = "view";
  writingSegmentNo.value = null;
  // 有生成在跑时保留卡片绑定，否则关掉再打开会让卡片停在「生成中」。
  if (writingCard.value?.state !== "running") writingCardKey.value = null;
  writingOpen.value = true;
}

/**
 * 点写作卡片：
 * - 未执行/失败 → 转交面板并开始生成；
 * - 已生成/执行中 → 只打开面板定位到该段（view），不再重复生成。
 */
function openCardPanel(card: ActionCard): void {
  // 历史恢复的卡片只查看：刷新前那次生成可能已经在后台落库，
  // 直接重跑会覆盖掉它。
  if (card.restored) {
    writingCardKey.value = card.key;
    writingInstruction.value = "";
    writingMode.value = "view";
    writingSegmentNo.value = card.segmentNo ?? null;
    writingOpen.value = true;
    return;
  }
  if (card.state === "pending" || card.state === "failed") {
    if (card.action.body?.action === "regenerate_segment"
      && !window.confirm(`将覆盖第 ${card.action.body.segment_no} 段已有正文。确认按卡片要求重写？`)) return;
    openWritingPanel(card);
    return;
  }
  writingCardKey.value = card.key;
  writingInstruction.value = "";
  writingMode.value = "view";
  writingSegmentNo.value = card.segmentNo ?? null;
  writingOpen.value = true;
}

/** 卡片预览：只取正文开头，完整正文留在写作面板里。 */
async function loadCardPreview(card: ActionCard, segmentNo: number): Promise<void> {
  try {
    // 只要 150 字预览：服务端截断，长书不必把整本正文拉回前端。
    const list = await api.listGenerations(projectId, { preview: 300 });
    const seg = list.find((s) => s.id === card.generationId && s.segment_no === segmentNo
      && s.text_version === card.textVersion);
    const text = (seg?.text ?? "").trim();
    if (text) card.preview = text.length > 150 ? `${text.slice(0, 150)}…` : text;
  } catch {
    /* 预览失败不影响卡片结论 */
  }
}

function closeWritingPanel(): void {
  // 只收起抽屉，不中断生成：面板组件保持挂载，流式进度继续回写卡片。
  writingOpen.value = false;
}

/**
 * 每生成完一次都主动问「哪里要改」：把用户从「看完」推进到「提修改」，
 * 不用他自己组织措辞。这里只追加一条提问气泡，不发任何请求、不改库。
 */
function askWhatToRevise(summary: string): void {
  const turn = makeAssistantTurn();
  turn.loading = false;
  turn.streaming = false;
  turn.synthetic = true;
  turn.answer =
    `${summary}\n\n` +
    "有哪里需要修改吗？直接说就行，例如：\n" +
    "- 「这段节奏太慢，压缩一下」\n" +
    "- 「把结尾改得更克制」\n" +
    "- 「第 3 句的对话不像这个角色」\n\n" +
    "涉及改正文时，我会先给你确认卡片，点了确认才会动。";
  turns.value.push(turn);
  void scrollToBottom();
}

/** 引导「开始写」一次可能落多段：按段落数给一句准确的提问前缀。 */
function askRevisionForWizardResult(result: WizardCommitResult): void {
  const segments = Array.isArray(result.segments) ? result.segments : [];
  if (!segments.length) return;
  const warnings = Array.isArray(result.warnings) ? result.warnings : [];
  const warningBlock = warnings.length
    ? `\n\n提醒：${warnings.slice(0, 3).join("；")}` +
      (warnings.length > 3 ? `（另有 ${warnings.length - 3} 条）` : "")
    : "";
  if (segments.length === 1) {
    const seg = segments[0];
    askWhatToRevise(
      (seg.segment_no
        ? `第 ${seg.segment_no} 段已生成并写入正文（${seg.chars} 字）。`
        : `本次已生成并写入正文（${seg.chars} 字）。`) + warningBlock,
    );
    return;
  }
  const total = segments.reduce((sum, s) => sum + (Number(s.chars) || 0), 0);
  const lastNo =
    [...segments].reverse().find((s) => s.segment_no)?.segment_no ?? null;
  askWhatToRevise(
    `本次共生成 ${segments.length} 段（合计 ${total} 字）` +
      (lastNo ? `，最后落在第 ${lastNo} 段。` : "。") +
      warningBlock,
  );
}

function onWritingGenerated(payload: { id: number; text_version?: string; segment_no: number; chars: number }): void {
  const card = writingCard.value;
  if (card?.state === "running") {
    card.state = "confirmed";
    card.segmentNo = payload.segment_no;
    card.generationId = payload.id;
    card.textVersion = payload.text_version ?? null;
    card.notice = `已在写作面板生成第 ${payload.segment_no} 段（${payload.chars} 字）。`;
    pushTrace(card, `正文已写入：第 ${payload.segment_no} 段`, "ok");
    stopTrace(card);
    void loadCardPreview(card, payload.segment_no);
  }
  // 生成完即问「哪里要改」：用户不用先想好怎么开口。
  askWhatToRevise(
    `第 ${payload.segment_no} 段已生成并写入正文（${payload.chars} 字）。`,
  );
  void loadDesk();
  void loadWorkflow();
  refreshProject();
}

function onWritingFailed(message: string): void {
  const card = writingCard.value;
  if (card?.state === "running") {
    card.state = "failed";
    card.notice = message;
    pushTrace(card, "写作面板生成失败", "err");
    stopTrace(card);
  }
}

/** 写作面板每秒回报一次进度：卡片上的进度条只吃这一份数据。 */
function onWritingProgress(payload: {
  chars: number;
  seconds: number;
  target: number;
  reasoning: number;
  stage?: string;
  stageLabel?: string;
  percent: number;
}): void {
  const card = writingCard.value;
  if (!card || card.state !== "running") return;
  card.progressChars = payload.chars;
  card.progressSeconds = payload.seconds;
  card.progressTarget = payload.target;
  card.progressReasoning = payload.reasoning;
  card.progressStage = payload.stageLabel;
  card.progressPercent = payload.percent;
}

function onWritingUpdated(): void {
  if (turns.value.some((t) => t.chapter)) void loadGenerationsForChat();
  void loadDesk();
  void loadWorkflow();
  refreshProject();
}

/** 设定可能被保存/生成改动：刷新项目，右侧上下文跟着更新。 */
function refreshProject(): void {
  api
    .getProject(projectId)
    .then((p) => {
      project.value = p;
    })
    .catch(() => {
      /* 刷新失败不影响正文结论 */
    });
}

// ==================================================================
// 对话内联写作：章前选择 + 正文进对话 + 右侧进度
// ==================================================================

const inline = reactive({
  open: false,
  loading: false,
  busy: false,
  error: "",
  chapter: 0,
  isFirst: false,
  source: "" as "" | "model" | "fallback",
  options: [] as ChapterOpeningOption[],
  opening: "",
  label: "",
  stage: "",
  chars: 0,
  target: 0,
  text: "",
  segmentNo: null as number | null,
});

const generationMap = ref<Record<number, GenerationOut>>({});

/**
 * 右栏「产物」预览用的最新一段正文。
 *
 * 只用于读回结果：不提供编辑，改正文仍走写作面板或卡片确认。
 * 段号缺失时按 0 兜底排序，保证不会因为脏数据把整块打崩。
 */
const latestSegment = computed<GenerationOut | null>(() => {
  const list = Object.values(generationMap.value);
  if (!list.length) return null;
  return [...list].sort(
    (a, b) => (a.segment_no ?? 0) - (b.segment_no ?? 0),
  )[list.length - 1];
});
const closingParagraph = computed(() => {
  const last = latestSegment.value?.text?.trim().split("\n").pop()?.trim() || "";
  const chars = Array.from(last);
  return chars.length > 110 ? "…" + chars.slice(-110).join("") : last;
});
const sentenceMap = ref<Record<number, GenerationSentence[]>>({});
const chapterNotes = reactive<Record<number, string>>({});
const writingProgress = ref<WritingProgress | null>(null);
const progressLoading = ref(false);
let progressTimer: number | null = null;

async function loadGenerationsForChat(): Promise<void> {
  try {
    const list = await api.listGenerations(projectId);
    const map: Record<number, GenerationOut> = {};
    for (const g of list) {
      map[g.id] = g;
      const old = generationMap.value[g.id];
      if (old && old.text_version !== g.text_version) {
        delete sentenceMap.value[g.id];
        if (turns.value.some((t) => t.chapter?.generationId === g.id)) void loadSentencesFor(g.id);
      }
    }
    generationMap.value = map;
  } catch {
    /* 正文读失败时章节卡显示加载中，不影响对话 */
  }
}

async function loadSentencesFor(genId: number): Promise<void> {
  if (!genId || sentenceMap.value[genId]) return;
  try {
    const res = await api.listGenerationSentences(projectId, genId);
    sentenceMap.value = { ...sentenceMap.value, [genId]: res.items };
  } catch {
    /* 切句失败时仍可整段显示 */
  }
}

async function loadWritingProgress(): Promise<void> {
  progressLoading.value = true;
  try {
    writingProgress.value = await api.writingProgress(projectId);
  } catch {
    /* 进度失败不阻塞写作 */
  } finally {
    progressLoading.value = false;
  }
}

function startProgressPolling(): void {
  stopProgressPolling();
  void loadWritingProgress();
  progressTimer = window.setInterval(() => {
    if (!pageAlive) return;
    void loadWritingProgress();
  }, 5000);
}

function stopProgressPolling(): void {
  if (progressTimer !== null) {
    window.clearInterval(progressTimer);
    progressTimer = null;
  }
}

/** 章前「这一章怎么开头」：取建议并展开选择卡。 */
async function openInlineWriter(): Promise<void> {
  if (inline.busy) return;
  inline.open = true;
  inline.loading = true;
  inline.error = "";
  inline.options = [];
  void scrollToBottom(true);
  try {
    const res = await api.chapterOpeningOptions(projectId, {});
    inline.chapter = res.chapter;
    inline.isFirst = res.is_first_chapter;
    inline.source = res.source;
    inline.options = res.options;
  } catch (err) {
    inline.error = textOf(err);
  } finally {
    inline.loading = false;
  }
}

async function pickOpening(payload: { opening: string; label: string }): Promise<void> {
  inline.opening = payload.opening;
  inline.label = payload.label;
  inline.open = false;
  await startInlineGeneration();
}

/** 在对话里直接生成下一章（与写作面板同一条 generate-stream）。 */
async function startInlineGeneration(): Promise<void> {
  if (inline.busy) return;
  inline.busy = true;
  inline.error = "";
  inline.text = "";
  inline.chars = 0;
  inline.target = 0;
  inline.stage = "装配上下文";
  void scrollToBottom(true);
  let landedRef: { value: { id: number; segment_no: number; chars: number } | null } = {
    value: null,
  };
  try {
    await api.generateStream(
      projectId,
      null,
      (chunk) => {
        inline.text += chunk;
        inline.chars = inline.text.length;
        void scrollToBottom();
      },
      (meta) => {
        landedRef.value = {
          id: meta.id,
          segment_no: meta.segment_no,
          chars: meta.chars,
        };
        inline.target = meta.chars;
      },
      undefined,
      undefined,
      (stage) => {
        inline.stage = stage.label || stage.stage || "生成中";
      },
      inline.opening || null,
      null, false, null, null, null,
      consentForCurrentPage(),
    );
  } catch (err) {
    if (err instanceof WritingCancelled) return;
    inline.error = textOf(err);
  } finally {
    inline.busy = false;
  }
  await loadGenerationsForChat();
  await loadWritingProgress();
  const landed = landedRef.value;
  if (landed) {
    const gen = generationMap.value[landed.id];
    if (gen) {
      await loadSentencesFor(gen.id);
      addChapterTurn(gen);
      void afterChapter(gen.chapter_range);
      // 生成完即问「哪里要改」（与写作面板同一条口径）。
      askWhatToRevise(
        `第 ${gen.segment_no} 段已生成并写入正文（${(gen.text || "").length} 字）。`,
      );
      void api
        .appendWizardMessage(projectId, {
          role: "assistant",
          kind: "chapter",
          payload: {
            generation_id: gen.id,
            segment_no: gen.segment_no,
            chapter_range: gen.chapter_range,
            chars: (gen.text || "").length,
          },
          dedupe_key: `chapter:${gen.id}`,
        })
        .catch(() => {
          /* 历史落库失败不影响本次正文 */
        });
    }
    inline.text = "";
    await scrollToBottom();
  }
  void loadDesk();
  void loadWorkflow();
  refreshProject();
}

function addChapterTurn(gen: GenerationOut): void {
  if (turns.value.some((t) => t.chapter?.generationId === gen.id)) return;
  const turn = makeAssistantTurn();
  turn.loading = false;
  turn.answer = "";
  turn.text = "";
  turn.chapter = {
    generationId: gen.id,
    segmentNo: gen.segment_no,
    chapterRange: gen.chapter_range,
    chars: (gen.text || "").length,
  };
  turns.value.push(turn);
}

function chapterText(turn: Turn): string {
  const id = turn.chapter?.generationId;
  return id ? generationMap.value[id]?.text || "" : "";
}

function chapterSentences(turn: Turn): GenerationSentence[] {
  const id = turn.chapter?.generationId;
  return id ? sentenceMap.value[id] || [] : [];
}

function chapterNote(turn: Turn): string {
  const id = turn.chapter?.generationId;
  if (!id) return "";
  if (!generationMap.value[id]) return "正文加载中…";
  return chapterNotes[id] || "";
}

function onChapterSave(turn: Turn, text: string): void {
  if (turn.chapter) void saveChapterText(turn.chapter.generationId, text);
}

function onChapterRewrite(turn: Turn, payload: { index: number; problem: string }): void {
  if (!turn.chapter) return;
  const id = turn.chapter.generationId;
  const sentence = chapterSentences(turn).find(s => s.index === payload.index);
  if (!sentence || !generationMap.value[id]?.text_version) {
    chapterNotes[id] = "句子或正文版本已变化，请刷新本段。";
    return;
  }
  const excerpt = sentence.text.slice(0, 600);
  toStudio(id, `只改写第 ${payload.index} 句「${excerpt}」，其他文字原样保留。\n${payload.problem}`);
}

function onChapterPanel(turn: Turn): void {
  if (turn.chapter) openPanelForChapter(turn.chapter.segmentNo);
}

/** 直接改一句：拼回整段后走 PATCH，后端重算摘要/图谱。 */
async function saveChapterText(genId: number, next: string): Promise<void> {
  const gen = generationMap.value[genId];
  if (!gen) return;
  chapterNotes[genId] = "正在保存…";
  try {
    const updated = await api.updateGenerationText(projectId, genId, next, gen.text_version);
    generationMap.value = { ...generationMap.value, [genId]: updated };
    delete sentenceMap.value[genId];
    await loadSentencesFor(genId);
    chapterNotes[genId] = "这一句已保存。";
    await loadWritingProgress();
    void loadDesk();
    void loadWorkflow();
  } catch (err) {
    chapterNotes[genId] = `保存失败：${textOf(err)}`;
  }
}

const destinations = computed(() => Object.values(generationMap.value)
  .filter(g => g.text_version && g.text?.trim()).sort((a, b) => b.segment_no - a.segment_no));
const transfer = ref<{ key: string; instruction: string; id: number | null }>();
watch(activeSessionId, () => { transfer.value = undefined; });
function prepareRevision(turn: Turn, event: MouseEvent) {
  const answer = (event.currentTarget as HTMLElement).closest(".turn")?.querySelector(".md-body");
  const selection = window.getSelection();
  const quote = selection && answer?.contains(selection.anchorNode) && answer.contains(selection.focusNode)
    ? selection.toString().trim() : "";
  const index = turns.value.indexOf(turn);
  const question = turns.value[index - 1];
  const match = question?.role === "user" && question.text.match(/^(?:只讨论，先别改正文。\s*)?只讨论第\s*(\d+)\s*段/);
  const target = match ? destinations.value.find(g => g.segment_no === Number(match[1]))
    : destinations.value.length === 1 ? destinations.value[0] : null;
  transfer.value = { key: turn.key, instruction: quote || turn.answer.trim(), id: target?.id ?? null };
}
function toStudio(id: number, instruction: string) {
  const segment = generationMap.value[id];
  if (!segment?.text_version || !instruction.trim() || instruction.length > 4000) return;
  void router.push({ path: `/projects/${projectId}`, state: {
    revisionDraft: { projectId, id, version: segment.text_version, instruction: instruction.trim() },
  } });
}

function openPanelForChapter(segmentNo: number): void {
  writingInstruction.value = "";
  writingMode.value = "view";
  writingSegmentNo.value = segmentNo;
  writingCardKey.value = null;
  writingOpen.value = true;
}

// 「批准 → 写入」的忙态、两步顺序与失败回执由 composable 负责；
// 页面只提供「写入成功后刷新什么、失败留什么痕」这两个回调。
const { promoteBusy, proposalIdOf, approveAndApplyCard } =
  useProposalApproval<ActionCard>({
    projectId,
    setProject: (p) => {
      project.value = p;
    },
    onApplied: (card) => {
      pushTrace(card, "已批准并写入项目", "ok");
      void loadDesk();
      void loadWorkflow();
    },
    onFailed: (card, message) => {
      pushTrace(card, `写入失败：${message}`, "err");
    },
    statusOf,
    textOf,
  });

/**
 * 把执行结果压成一句话。
 *
 * 只取后端明确回的字段（proposal.status / segment.segment_no / note），**不编造**
 * 「已生效」「已完成」这类界面自造的状态 —— 到底写没写库，数据库说了算。
 *
 * `kind` 决定读哪一组字段：附件投放回的是 `UploadResult`（novel_id / chapters /
 * chunks / check_status），与提案、生成完全不同。不按 kind 分派的话，投放成功
 * 也会落到「没拿到可读摘要」——用户看不出到底投进去没有。
 */
function describeResult(
  res: Record<string, unknown>,
  kind?: AssistantPendingAction["kind"],
): string {
  if (kind === "ingest_attachment") {
    const text = ingestAttachmentResultText(res);
    if (text) return text;
  }
  const parts: string[] = [];
  const proposal = res.proposal;
  if (proposal && typeof proposal === "object") {
    const p = proposal as Record<string, unknown>;
    parts.push("已创建一条待批提案");
    if (typeof p.status === "string") parts.push(`状态：${proposalStatusLabel(p.status)}`);
  }
  const versionId = res.version_id;
  if (typeof versionId === "number") parts.push("已生成新版本");
  const segment = res.segment;
  if (segment && typeof segment === "object") {
    const s = segment as Record<string, unknown>;
    const no = typeof s.segment_no === "number" ? `第 ${s.segment_no} 段` : "正文";
    const chars = typeof res.chars === "number" ? ` ${res.chars} 字` : "";
    parts.push(`已写入${no}${chars}`);
  }
  const note = res.note;
  if (typeof note === "string" && note) parts.push(note);
  if (!parts.length && kind && OPERATION_DONE_LABELS[kind]) {
    // 批次二的写操作：响应结构各不相同，统一给一句「做成了什么」，
    // 能读到的数字化成括号补充；读不到就不编造具体数量。
    const extra: string[] = [];
    if (typeof res.chars === "number") extra.push(`当前 ${res.chars} 字`);
    if (typeof res.count === "number") extra.push(`共 ${res.count} 项`);
    if (typeof res.segments === "number") extra.push(`${res.segments} 段`);
    if (typeof res.job_id === "number") extra.push(`任务 #${res.job_id}`);
    return extra.length
      ? `${OPERATION_DONE_LABELS[kind]}（${extra.join("，")}）。`
      : `${OPERATION_DONE_LABELS[kind]}。`;
  }
  if (!parts.length) {
    // 没给可读字段时不编造：原样说明「已受理，但没拿到可读摘要」。
    return "请求已成功送达，但没拿到可读摘要。";
  }
  return `${parts.join("；")}。`;
}

/** 批次二写操作的成功回执（只描述「做成了什么」，不描述后端没回的细节）。 */
const OPERATION_DONE_LABELS: Partial<Record<AssistantPendingAction["kind"], string>> = {
  snapshot_rollback: "已回滚该段正文",
  snapshot_rollback_group: "已整组回滚",
  version_restore: "已恢复到该历史版本",
  proposal_apply: "已应用提案",
  proposal_apply_selected: "已批量应用提案",
  distill_start: "已启动文风提炼；这是后台任务，进度会在对话里更新",
  distill_resume: "已从断点继续提炼；已完成的片会复用，进度会在对话里更新",
  lens_distill_start: "已启动镜头蒸馏；这是后台任务，进度会在对话里更新",
  rule_induction_start: "已提交规则归纳；这是后台任务，完成后可在项目页查看规则卡",
  persona_save: "已保存该角色个性",
  voice_cards_build: "已构建人物声纹卡",
  style_narrative_repair: "已修复该文风档案冲突",
  distill_apply: "已把该文风档案应用到本项目",
  kg_rebuild: "已按正文重建图谱",
  kg_worker_requeue: "已重新排队批抽任务",
  kg_worker_recover: "已恢复卡住的批抽任务",
  kg_worker_backfill: "已补建缺失的批抽任务",
  kg_exemption_delete: "已撤销该条图谱豁免",
  bible_character_remove: "已从设定表删除该角色",
  corpus_clean: "已扫描语料并产出待批修正提案",
  genre_pack_research: "已生成流派方法包草稿，确认后才会启用",
  chapter_outline_put: "已更新该章章纲",
  chapter_outline_remove: "已把该章章纲清空",
  material_add: "已往素材包新增一条",
  material_update: "已更新该条素材",
  material_delete: "已从素材包删除该条",
  story_card_add: "已新增一张设定卡",
  story_card_update: "已更新这张设定卡",
  story_card_delete: "已删除这张设定卡",
  power_system_save: "已保存力量体系与档位分层",
  power_system_clear: "已清空力量体系与档位分层",
  dungeons_save: "已保存副本结构",
  dungeons_clear: "已清空副本结构",
  character_template_apply: "已应用这份人物模板",
  character_template_clear: "已取消应用人物模板",
  character_card_save: "已保存角色卡",
  book_digest_start: "已提交全书摘要任务；这是后台任务，进度可在对话里问",
  genre_pack_save: "已保存流派方法包",
  genre_pack_toggle: "已调整方法包状态",
  genre_pack_delete: "已删除流派方法包",
};

/** 提案状态 → 人话（后端 status 是 pending / applied / rejected 这类枚举）。 */
function proposalStatusLabel(status: string): string {
  if (status === "pending") return "待批准";
  if (status === "applied") return "已写入";
  if (status === "rejected") return "已驳回";
  return "已受理";
}

// ==================================================================
// 卡片 detail 的通用渲染（键值对；前端不解释业务语义）
// ==================================================================

/**
 * 把 detail 摊平成若干「标签 / 值」行。
 *
 * 服务端只保证 detail 是渲染用的对象、不保证字段集合（它可以随 agent
 * 版本增加诊断细节），所以这里按 key 排序通用渲染：已知的几个键给中文
 * 标签，其余原样显示 key —— 不认识就如实显示，不丢弃也不编造。
 */
/**
 * detail 摊平后的展示行（收到时就摊好，避免模板里每次渲染重算）。
 */
const DETAIL_LABELS: Record<string, string> = {
  // 调动生成（服务端 pending_actions.propose_invoke_generation 下发）
  action: "动作",
  segment_no: "段号",
  instruction: "指令",
  destructive: "是否覆盖已有正文",
  risk_hint: "风险说明",
  // 提案
  type: "提案类型",
  target_kind: "目标类型",
  risk_level: "风险等级",
  reason: "理由",
  from_issue: "关联问题",
  // 通用
  max_chars: "字数上限",
  // 附件投放（服务端 attachments.propose_ingest 下发）
  filename: "文件名",
  description: "说明",
  // 改设定卡片（对话里【写设定】标记折叠成的提案）
  character: "角色",
  field: "字段",
  old_value: "原值",
  new_value: "新值",
  diff_summary: "差异校验",
  changed_fields: "改动字段数",
  requires_confirmation: "需要确认",
};

/** 内部主键 / 契约字段：对作者没有信息量，不摊到卡片上。 */
const DETAIL_HIDDEN_KEYS = new Set([
  "project_id",
  "target_id",
  "draft_field",
  "draft_editable",
  // 附件投放：附件编号是内部主键；混书体检由 ForeignBlocksNotice 专门渲染
  // （带逐块证据与剔除勾选），摊成一行 JSON 反而看不清。
  "attachment_id",
  "foreign_blocks",
]);

/** 枚举值 → 人话（只对已知键翻译，指令原文等自由文本原样保留）。 */
const DETAIL_VALUE_LABELS: Record<string, Record<string, string>> = {
  action: {
    regenerate_segment: "重写指定段",
    generate_next: "续写下一段",
  },
  type: {
    text_edit: "改正文",
    prompt_edit: "改系统提示词",
    fact_resolution: "改故事设定",
    corpus_text_edit: "改参考语料",
  },
  target_kind: {
    generation_text: "正文",
    project_plot_bible: "故事设定",
    prompt_override: "系统提示词",
    novel_chunk_text: "参考语料",
  },
  risk_level: {
    low: "改动小",
    medium: "改动中等",
    high: "改动大",
  },
  destructive: { true: "会覆盖", false: "不覆盖" },
  requires_confirmation: { true: "需要", false: "不需要" },
};

interface DetailRow {
  key: string;
  label: string;
  value: string;
}

function detailRows(action: AssistantPendingAction): DetailRow[] {
  const detail = action.detail;
  if (!detail || typeof detail !== "object") return [];
  const rows: DetailRow[] = [];
  for (const key of Object.keys(detail).sort()) {
    if (DETAIL_HIDDEN_KEYS.has(key)) continue;
    const raw = (detail as Record<string, unknown>)[key];
    if (raw === null || raw === undefined) continue;
    const mapped = DETAIL_VALUE_LABELS[key]?.[String(raw)];
    rows.push({
      key,
      label: DETAIL_LABELS[key] ?? "补充信息",
      value: mapped ?? formatDetailValue(raw),
    });
  }
  return rows;
}

/** detail 里的值统一成一行字符串；对象 / 数组走 JSON（不丢信息）。 */
function formatDetailValue(raw: unknown): string {
  if (typeof raw === "string") return raw || "（这一项是空的）";
  if (typeof raw === "number" || typeof raw === "boolean") return String(raw);
  try {
    return JSON.stringify(raw);
  } catch {
    return String(raw);
  }
}

/** 写操作回执里的旧值/新值：null 明确显示「还没设置」，不渲染成空行。 */
function echoValue(raw: unknown): string {
  if (raw === null || raw === undefined || raw === "") return "（还没设置）";
  return formatDetailValue(raw);
}

// ==================================================================
// 长文本展开态（回答 / 证据 / detail 复用同一套）
// ==================================================================

const expanded = reactive<Record<string, boolean>>({});
function isOpen(key: string): boolean {
  return expanded[key] === true;
}
function toggle(key: string): void {
  expanded[key] = !expanded[key];
}

// ==================================================================
// 派生展示
// ==================================================================

function confidenceTag(c: number): string {
  if (c >= 0.7) return "ok";
  if (c >= 0.4) return "warn";
  return "err";
}

function confidenceLabel(c: number): string {
  if (c >= 0.7) return "高把握";
  if (c >= 0.4) return "中等把握";
  return "低把握";
}

/**
 * 工具结果预览：按工具名从 `tool_results` 取结果体，序列化后**完整**返回。
 *
 * 用户口径（2026-12-07）：不做截断，全部放宽。展开轨迹时看到的就是完整结果。
 */
function toolResultText(turn: Turn, name: string): string {
  if (!(name in turn.toolResults)) return "";
  const value = turn.toolResults[name];
  try {
    return JSON.stringify(value) ?? "";
  } catch {
    return String(value);
  }
}

/** 本轮工具结果里是否有作者性提议（有才挂对话内确认卡，普通问答不渲染）。 */
function hasAuthorialProposalResults(turn: { toolResults: Record<string, unknown> }): boolean {
  return Object.keys(turn.toolResults || {}).some(
    (key) => String(key).split(":")[0] === "propose_authorial_contract",
  );
}

const hasHistory = computed(() => turns.value.length > 0);

/**
 * 最后一张「引导卡」的 key：进度条只画在它下面。
 *
 * 不这么限制的话，同一句实时进度会出现在历史里每一张引导卡上——既吵，
 * 又会让用户以为有多个任务在跑。
 */
const lastWizardTurnKey = computed(() => {
  for (let i = turns.value.length - 1; i >= 0; i -= 1) {
    const t = turns.value[i];
    if (t.wizard || t.wizardResult) return t.key;
  }
  return "";
});

// ------------------------------------------------------------------
// 写作台：左侧章节目录 + 顶部字数/进度
// ------------------------------------------------------------------
//
// 数据来自两个只读端点：章节目录用 `chapter-outline`（逐章 status/written，
// 不含正文），字数用 `generation-status` 的 `total_chars`（SQL 求和）。
// 都不碰 `/generations/{id}` —— 那个会把整本书正文搬过来。
// 两块信息都是装饰性辅助：取不到就整块不渲染，不影响问答与生成。

interface ChapterRow {
  chapter: number;
  title: string;
  written: boolean;
}

const chapterRail = ref<ChapterRow[]>([]);
const bookChars = ref<number | null>(null);
const bookSegments = ref<number | null>(null);

/** 短篇是「整篇一段」，没有章的概念：章纲/章节目录/章进度都不该出现在侧栏。 */
const isShortWork = computed(() => project.value?.work_type === "short");

/** 已写章数（按章去重，不是段数：一章可能落多段）。 */
const writtenChapterCount = computed(
  () => chapterRail.value.filter((c) => c.written).length,
);

/** 最新已写章：侧栏高亮它，一眼看出「写到哪了」。 */
const latestWrittenChapter = computed(() => {
  const written = chapterRail.value.filter((c) => c.written);
  return written.length ? written[written.length - 1].chapter : null;
});

/** 目录里选中的章（再点一次取消）。选中只影响本地展示与提问模板，不写库。 */
const selectedChapter = ref<number | null>(null);
/** 章节目录抽屉：默认收起，避免常驻占掉正文宽度。 */
const railOpen = ref(false);

const selectedChapterRow = computed<ChapterRow | null>(
  () => chapterRail.value.find((c) => c.chapter === selectedChapter.value) ?? null,
);

function selectChapter(ch: ChapterRow): void {
  selectedChapter.value = selectedChapter.value === ch.chapter ? null : ch.chapter;
  railOpen.value = false;
}

/** 选中章后「就这章提问」：把章号填进输入框并聚焦，不替用户发送。 */
function askAboutChapter(): void {
  const row = selectedChapterRow.value;
  if (!row) return;
  appendToComposer(`第 ${row.chapter} 章《${row.title}》`);
  railOpen.value = false;
  void nextTick(() => composerRef.value?.focus());
}

// ==================================================================
// Qoder 风格对话页：快捷指令、引用菜单、上下文与 Agent 读取步骤
// ==================================================================

/**
 * 入口建议（批次三，2026-12-08）：不再写死四句固定文案。
 *
 * 取 `GET /api/assistant/suggestions`：后端先查库拿项目事实（有没有正文 /
 * 大纲 / 文风档案 / 失败任务），再让 assistant 模型据此生成 3–4 条用户
 * 会自然说出口的话。取不到就**空着**，只显示输入框 —— 不回落固定模板，
 * 否则「动态」只是换了个地方写死。
 */
const QUICK_PROMPTS = ref<{ label: string; text: string }[]>([]);

async function loadSuggestions(): Promise<void> {
  try {
    const res = await api.assistantSuggestions(projectId);
    QUICK_PROMPTS.value = res.suggestions ?? [];
  } catch {
    QUICK_PROMPTS.value = [];
  }
}

/** 输入区上面的「@ 引用 / / 指令」弹层由输入区组件自己管理。 */

const quoteItems = computed<{ label: string; token: string; kind: string }[]>(() => {
  const items: { label: string; token: string; kind: string }[] = [];
  if (bookSegments.value) {
    items.push({
      label: `第 ${bookSegments.value} 段正文`,
      token: `@第${bookSegments.value}段`,
      kind: "正文",
    });
  }
  for (const c of bibleCharacterList.value.slice(0, 3)) {
    items.push({ label: `角色 · ${c.name}`, token: `@${c.name}`, kind: "角色" });
  }
  if ((bible.value?.foreshadowing ?? []).length) {
    items.push({ label: "未填坑 / 伏笔", token: "@伏笔", kind: "设定" });
  }
  items.push({ label: "剧情圣经 · 后续走向", token: "@后续走向", kind: "圣经" });
  return items;
});

const commandItems = computed(() =>
  QUICK_PROMPTS.value.map((p) => ({
    label: p.label,
    token: p.text,
    kind: "指令",
  })),
);

function useQuickPrompt(text: string): void {
  appendToComposer(text);
}

/* ---- 右栏上下文：全部来自项目真实数据，不编造 ---- */
const bible = computed(() => project.value?.plot_bible ?? null);

const bibleCharacterList = computed(() =>
  (bible.value?.characters ?? []).filter(
    (c): c is { name: string; role?: string; motivation?: string } =>
      !!c && typeof c.name === "string" && c.name.trim() !== "",
  ),
);

const bibleRelations = computed(() =>
  (bible.value?.relationships ?? []).filter((r) => !!r && !!(r.a || r.b)),
);

/** 最近一轮带证据的回答：右栏「证据」卡展示它。 */
const latestEvidence = computed<AssistantEvidence[]>(() => {
  for (let i = turns.value.length - 1; i >= 0; i -= 1) {
    const t = turns.value[i];
    if (t.role === "assistant" && t.evidence.length) return t.evidence;
  }
  return [];
});

/**
 * 右栏「本次上下文」的补充 chip。
 *
 * 只放上面 ctx-row 没表达的信息：段数 / 字数 / 角色数 / 关系数 / 章纲数
 * 都已经在行里了，再列一遍 chip 等于同一件事说两遍。
 */
const contextChips = computed<{ label: string; accent?: boolean }[]>(() => {
  const chips: { label: string; accent?: boolean }[] = [];
  const foreshadowing = bible.value?.foreshadowing ?? [];
  if (foreshadowing.length) {
    chips.push({ label: `未填伏笔 ${foreshadowing.length} 条`, accent: true });
  }
  return chips;
});

/** 右栏「模型」卡：三个角色各自生效的模型（兜底单独标出来）。 */
const modelRows = computed<{ label: string; value: string }[]>(() => [
  { label: "生成", value: writerCfg.value?.is_fallback ? "本地模板" : writerCfg.value?.label || "未配置" },
  { label: "助手", value: assistantCfg.value?.is_fallback ? "本地模板" : assistantCfg.value?.label || "未配置" },
  { label: "提炼", value: distillerCfg.value?.is_fallback ? "本地模板" : distillerCfg.value?.label || "未配置" },
]);

interface AgentStep {
  name: string;
  meta: string;
  detail: string;
}

const EVIDENCE_KIND_LABEL: Record<string, string> = {
  generation: "读取正文",
  chunk: "检索参考语料",
  reminder: "读取未填坑 / 角色约束",
  tool: "读取作品资料",
  run: "分析调用日志",
};

/** 把本轮 evidence 按类型压成「已读取 N 项资料」的时间线。 */
function agentSteps(turn: Turn): AgentStep[] {
  const groups = new Map<string, AssistantEvidence[]>();
  for (const ev of turn.evidence) {
    const list = groups.get(ev.kind) ?? [];
    list.push(ev);
    groups.set(ev.kind, list);
  }
  return [...groups.entries()].map(([kind, rows]) => ({
    name: EVIDENCE_KIND_LABEL[kind] ?? "读取资料",
    meta: `${rows.length} 条`,
    detail: rows
      .map((r) => r.snippet)
      .join("\n\n"),
  }));
}

/** 优先用后端实时下发的读取步骤；历史消息退回 evidence 反推。 */
function displaySteps(turn: Turn): AgentStep[] {
  return turn.liveSteps?.length ? turn.liveSteps : agentSteps(turn);
}

/** 还在取资料（正文未开始）：chip 显示「读取中」与扫光。 */
function isRetrieving(turn: Turn): boolean {
  return Boolean(turn.streaming && !turn.answer);
}

// ------------------------------------------------------------------
// 本轮数据块的小窗口（资料 / 证据 / 工具调用 / 联网来源）
// ------------------------------------------------------------------
//
// 这些块原来全部平铺在正文下面，一条长回答之后要翻很久才能回到输入框。
// 现在折叠成一行 chip，点开才在自带滚动的小窗口里看明细。

type DetailKind = DataChipKind;

const detailView = ref<{ turnKey: string; kind: DetailKind } | null>(null);

const detailTurn = computed<Turn | null>(() => {
  const view = detailView.value;
  if (!view) return null;
  return turns.value.find((t) => t.key === view.turnKey) ?? null;
});

const DETAIL_TITLES: Record<DetailKind, string> = {
  steps: "本轮读取的资料",
  evidence: "证据原文",
  tools: "工具调用轨迹",
  web: "联网检索来源",
};

const detailTitle = computed(() =>
  detailView.value ? DETAIL_TITLES[detailView.value.kind] : "",
);

const detailSubtitle = computed(() => {
  const view = detailView.value;
  const turn = detailTurn.value;
  if (!view || !turn) return "";
  if (view.kind === "steps") return `${displaySteps(turn).length} 项 · 只读`;
  if (view.kind === "evidence") return `${turn.evidence.length} 条`;
  if (view.kind === "tools") {
    const steps = turn.toolSteps ? `${turn.toolSteps} 步 · ` : "";
    const wrap = turn.forcedWrapUp ? " · 步数用满（已停止继续检索）" : "";
    return `${steps}${turn.toolTrace.length} 次调用${wrap}`;
  }
  const dropped = turn.webSearch?.dropped ?? 0;
  return `${turn.webSources?.length ?? 0} 条${dropped ? ` · 已过滤 ${dropped} 条低质结果` : ""}`;
});

// 窗口内容从 detailTurn 派生：模板里不必再对可空对象做类型收窄。
const detailSteps = computed(() =>
  detailTurn.value ? displaySteps(detailTurn.value) : [],
);
const detailEvidence = computed(() => detailTurn.value?.evidence ?? []);
const detailTools = computed(() => detailTurn.value?.toolTrace ?? []);
const detailWeb = computed(() => detailTurn.value?.webSources ?? []);

function detailToolResult(name: string): string {
  const turn = detailTurn.value;
  return turn ? toolResultText(turn, name) : "";
}

/** 本轮的 chip 列表：没有内容的类型不出现。 */
function turnChips(turn: Turn): DataChip[] {
  const chips: DataChip[] = [];
  const stepCount = displaySteps(turn).length;
  if (stepCount) {
    chips.push({
      kind: "steps",
      label: isRetrieving(turn)
        ? `正在读取资料 · ${stepCount} 项`
        : `已读取 ${stepCount} 项资料`,
      live: isRetrieving(turn),
    });
  }
  // 流式期间 evidence 还没落地，用后端先下发的条数兜底，避免 chip 晚一步出现。
  const evidenceCount = turn.evidence.length || (turn.liveEvidenceCount ?? 0);
  if (evidenceCount) {
    chips.push({ kind: "evidence", label: `证据 ${evidenceCount} 条`, live: false });
  }
  if (turn.toolTrace.length) {
    // tool_steps 是后端工具循环的实际步数（旧后端不返回 → 0 → 只显示调用次数）。
    const steps = turn.toolSteps ? ` · ${turn.toolSteps} 步` : "";
    chips.push({
      kind: "tools",
      label: `工具调用 ${turn.toolTrace.length} 次${steps}`,
      live: false,
    });
  }
  if (turn.webSources?.length) {
    chips.push({ kind: "web", label: `联网来源 ${turn.webSources.length} 条`, live: false });
  }
  return chips;
}

function openDetail(turn: Turn, kind: DetailKind): void {
  detailView.value = { turnKey: turn.key, kind };
}

function closeDetail(): void {
  detailView.value = null;
}

/** 小窗口打开时 Esc 关闭（不抢输入框的键盘事件：只在有窗口时生效）。 */
function onGlobalKeydown(e: KeyboardEvent): void {
  if (e.key === "Escape" && detailView.value) closeDetail();
}

/** 推理耗时文案：「3 秒」；渠道拿不到分段耗时时退回字数。 */
function thinkingText(thinking: AssistantThinking): string {
  if (typeof thinking.duration_ms === "number") {
    const seconds = Math.max(1, Math.round(thinking.duration_ms / 1000));
    return `${seconds} 秒`;
  }
  return `${thinking.chars} 字`;
}

const copyStatus = ref<{ key: string; text: string } | null>(null);
let copyTimer: number | undefined;
async function copyMessage(turn: Turn) {
  const key = activeSessionId.value + turn.key;
  try {
    await navigator.clipboard.writeText(turn.role === "user" ? turn.text : turn.answer);
    copyStatus.value = { key, text: "已复制" };
  } catch {
    copyStatus.value = { key, text: "请选中文字复制" };
  }
  window.clearTimeout(copyTimer);
  copyTimer = window.setTimeout(() => { copyStatus.value = null; }, 2200);
}
onUnmounted(() => window.clearTimeout(copyTimer));

function quoteAnswer(turn: Turn) {
  const quote = turn.answer.trim().split("\n").map(line => "> " + line).join("\n");
  appendToComposer("只讨论以下内容，先别改正文。\n" + quote + "\n\n");
  discussionDraft.value.discussOnly = true;
}

function answerHtml(turn: Turn): string {
  return renderMarkdown(
    turn.answer || "（助手未返回文字回答，请直接看下方证据）",
  );
}


/**
 * 目录里只放「标题」，不放整条章纲。
 *
 * 章纲条目实际形态是「第N章《标题》：一段几百字的正文大纲」，整条塞进
 * 236px 的侧栏只会变成一列省略号；这里按优先级取一件事：
 * 书名号标题 → 第一个分句 → 截断。
 */
function railTitle(entry: string | null, chapter: number): string {
  const text = (entry ?? "").trim();
  if (!text) return "章纲还没写";
  const stripped = text.replace(/^第\s*\d+\s*章[\s:：、.．-]*/, "");
  const title = stripped.match(/^《[^》]{1,40}》/);
  if (title) return title[0];
  const head = stripped.split(/[。：:，,；;]/)[0].trim();
  if (!head) return `第 ${chapter} 章`;
  return head.length > 18 ? `${head.slice(0, 18)}…` : head;
}

async function loadDesk(): Promise<void> {
  try {
    const [outline, status] = await Promise.all([
      api.listChapterOutline(projectId),
      api.generationStatus(projectId),
    ]);
    chapterRail.value = outline.entries.map((e) => ({
      chapter: e.chapter,
      title: railTitle(e.entry, e.chapter),
      written: e.written,
    }));
    bookChars.value = status.total_chars;
    bookSegments.value = status.count;
  } catch {
    /* 侧栏与字数只是辅助：后端旧版本或缺端点时不显示 */
  }
}

// ------------------------------------------------------------------
// 记忆（项目级长期记忆）
// ------------------------------------------------------------------
//
// 记忆内容由**助手在问答后自动抽取**（陈述句才跑，问句跳过），用户不手写。
// 前端只做两件事：显示条数、给用户一个「删掉抽错了的」的出口。
// 读取是自动的：每次问答后端会把记忆拼进提示词，前端不需要参与。

const memories = ref<AssistantMemory[]>([]);
const memoryLimit = ref(60);
const memoryOpen = ref(false);
const memoryLoading = ref(false);
const memoryError = ref("");
const memoryBusy = ref(false);
const historyStorageWarning = ref("");

async function loadMemories(): Promise<void> {
  if (badId) return;
  memoryLoading.value = true;
  memoryError.value = "";
  try {
    const res = await api.listAssistantMemories(projectId);
    memories.value = res.items;
    memoryLimit.value = res.limit;
  } catch (err) {
    memoryError.value = textOf(err);
  } finally {
    memoryLoading.value = false;
  }
}

function toggleMemory(): void {
  memoryOpen.value = !memoryOpen.value;
  if (memoryOpen.value) {
    void loadMemories();
    void feedbackStore.load();
  }
}

async function removeMemory(item: AssistantMemory): Promise<void> {
  if (memoryBusy.value || badId) return;
  memoryBusy.value = true;
  memoryError.value = "";
  try {
    const res = await api.deleteAssistantMemory(projectId, item.id);
    memories.value = res.items;
    memoryLimit.value = res.limit;
  } catch (err) {
    memoryError.value = textOf(err);
  } finally {
    memoryBusy.value = false;
  }
}

// ==================================================================
// 本次推进计划（服务端重新评估的工序链，只读展示）
// ==================================================================
//
// 数据来自 GET /projects/{id}/workflow：服务端查库 + 只读规则算出来的
// 「走到哪一步」，不是前端编的进度。只画在最新一条回答下面，避免每轮都重复。

const workflow = ref<WorkflowState | null>(null);

async function loadWorkflow(): Promise<void> {
  if (badId) return;
  try {
    workflow.value = await api.getWorkflow(projectId);
  } catch {
    /* 工序链是辅助展示：取不到就不画卡片 */
  }
}

/** 章纲原文（ProjectOut.outline 既可能是字符串，也可能是逐条数组）。 */
const outlineText = computed<string | null>(() => {
  const o = project.value?.outline;
  if (!o) return null;
  return Array.isArray(o) ? o.join("\n") : o;
});

/**
 * 当前焦点阶段：服务端按产物算好的第一张未完成阶段卡。
 *
 * 这里只显示「当前阶段」一行，不再画固定顺序的百分比进度条 ——
 * 完整阶段卡在右侧上下文面板里。
 */
const focusStage = computed(
  () => (workflow.value?.stages ?? []).find((s) => s.focus) ?? null,
);

const lastAssistantKey = computed(() => {
  for (let i = turns.value.length - 1; i >= 0; i -= 1) {
    // 合成过程消息（生成后追问）不算「最新正常回答」：计划卡仍挂在真正的
    // 问答/章节消息下面，不会被一条系统提问带偏。
    if (turns.value[i].role === "assistant" && !turns.value[i].synthetic) {
      return turns.value[i].key;
    }
  }
  return "";
});

/** 计划卡挂在最新一条正常问答下面（引导卡/通知卡不带）。 */
function showPlanCard(turn: Turn): boolean {
  return (
    turn.key === lastAssistantKey.value &&
    !turn.loading && !turn.streaming && !turn.error && !turn.cards.length && !turn.chapter &&
    !turn.wizard &&
    !turn.note &&
    !turn.notice &&
    !!focusStage.value
  );
}

/**
 * 「交给助手」带 ?ask=：预填问题并聚焦，**不自动发送**。
 *
 * 自动发送会跳过「用户确认自己要问什么」这一步，也容易带上过期上下文。
 * onMounted 与 keep-alive 的 onActivated 都要跑：同一个快捷入口第二次点击
 * 会复用缓存实例，onMounted 不再执行；旧写法看起来就是「点了没反应」。
 * 已有草稿时把问题暂存，等作者主动追加。
 */
function consumeAskQuery(): void {
  if (!pageAlive || badId || projectId !== Number(route.params.id) || !historyReady) return;
  // 审稿摘录只在本次导航中传递，避免把原文和意见放入 URL。
  const draft = window.history.state?.manuscriptDraft;
  if (typeof draft === "string" && draft.trim()) {
    const { manuscriptDraft, ...state } = window.history.state;
    window.history.replaceState(state, "");
    queueDraft(draft, true);
    return;
  }
  const ask = route.query.ask;
  if (typeof ask !== "string" || !ask.trim()) return;
  queueDraft(ask.trim(), ask.trim().startsWith("只讨论"));
  void nextTick(() => composerRef.value?.focus());
}

watch(() => route.query.ask, () => {
  if (route.path === `/projects/${projectId}/assistant`) consumeAskQuery();
});

onMounted(async () => {
  if (badId) return;
  // 历史子 Agent 记录：与本地对话历史并行加载，刷新后仍能看到历史输出。
  void loadSubAgentHistory();
  // 先恢复本地历史，再让引导卡/通知入列，保证消息顺序自然。
  // （只还原文字；卡片类内容不恢复，见上方 history 小节。）
  restoreHistory();
  historyReady = true;
  consumeAskQuery();
  // 刷新/关页时同步落盘：pagehide 是浏览器保证会跑的最后时机。
  window.addEventListener("pagehide", flushHistory);
  window.addEventListener("keydown", onGlobalKeydown);
  document.addEventListener("visibilitychange", onVisibilityChange);
  // 三条读取互相独立：任何一条失败都不能把后面的目录/轮询一起带走
  // （旧写法串行 await，后端重启窗口里一次失败会让整页停在空壳状态）。
  await Promise.all([
    loadLlm().catch(() => {
      /* 模型配置取不到时徽标显示兜底文案 */
    }),
    loadBookOptions(),
    api
      .getProject(projectId)
      .then((p) => {
        project.value = p;
        projectMissing.value = false;
      })
      .catch((err) => {
        // 只把「项目确实不存在」当缺失；网络抖动仍允许重试。
        if (err instanceof ApiError && err.status === 404) projectMissing.value = true;
      }),
  ]);
  try {
    // 恢复未完成的创作引导（会话在服务端，刷新/关页不丢）。
    void feedbackStore.load();
    await loadWizard();
  } catch {
    /* 引导恢复失败不影响问答 */
  } finally {
    restoringConversation.value = false;
  }
  // 章节目录 / 字数：装饰性辅助，慢一点不影响首屏可聊。
  void loadDesk();
  // 入口建议：动态生成，取不到就空着（不回落固定模板）。
  void loadSuggestions();
  // 本次推进计划：服务端算好的工序链，只读展示。
  void loadWorkflow();
  // 记忆条数要显示在页头按钮上：先读一次（读不到就显示 0）。
  void loadMemories();
  // 引导卡先入列，再开始轮询：回执/卡住提醒是「之后发生的事」，必须排在卡片后面。
  if (pageAlive) {
    void pollDistill();
    startProgressPolling();
  }
});
</script>

<template>
  <div class="asst-root">
  <ProjectNav :project-id="projectId" />
  <div
    class="desk"
    :class="{ 'sessions-collapsed': sessionsCollapsed, 'ctx-collapsed': ctxCollapsed }"
  >
    <!-- 窄屏：会话列表是抽屉，点遮罩关闭 -->
    <Transition name="rail-fade">
      <div
        v-if="sessionsOpen"
        class="rail-backdrop sessions-backdrop"
        aria-hidden="true"
        @click="sessionsOpen = false"
      />
    </Transition>
    <Transition name="rail-fade">
      <div
        v-if="ctxOpen"
        class="rail-backdrop ctx-backdrop"
        aria-hidden="true"
        @click="ctxOpen = false"
      />
    </Transition>
    <!-- 左栏目录已收进抽屉：默认不占宽，点抬头「目录」打开。 -->
    <Transition name="rail-fade">
      <div
        v-if="railOpen"
        class="rail-backdrop"
        aria-hidden="true"
        @click="railOpen = false"
      />
    </Transition>
    <aside
      v-if="!badId && chapterRail.length"
      class="desk-rail"
      :class="{ open: railOpen }"
      :inert="!railOpen"
      aria-label="章节目录"
    >
      <div class="rail-head">
        <span class="rail-title">目录</span>
        <span class="rail-count">{{ writtenChapterCount }} / {{ chapterRail.length }} 章</span>
        <button
          type="button"
          class="rail-close"
          aria-label="关闭目录"
          @click="railOpen = false"
        >×</button>
      </div>
      <ol class="rail-list">
        <li v-for="ch in chapterRail" :key="ch.chapter">
          <button
            type="button"
            class="rail-row"
            :class="{
              written: ch.written,
              latest: ch.chapter === latestWrittenChapter,
              selected: ch.chapter === selectedChapter,
            }"
            :aria-pressed="ch.chapter === selectedChapter"
            :title="`第 ${ch.chapter} 章 · ${ch.title}`"
            @click="selectChapter(ch)"
          >
            <span class="rail-no">{{ String(ch.chapter).padStart(2, "0") }}</span>
            <span class="rail-name">{{ ch.title }}</span>
          </button>
        </li>
      </ol>
      <div v-if="selectedChapterRow" class="rail-selected">
        <div class="rail-selected-title">
          第 {{ selectedChapterRow.chapter }} 章
          <span class="faint">{{ selectedChapterRow.written ? "已写" : "还没写" }}</span>
        </div>
        <div class="rail-selected-actions">
          <button type="button" class="link-btn" @click="askAboutChapter">
            就这章提问
          </button>
          <router-link class="link-btn" :to="`/projects/${projectId}/outline`">
            编辑章纲
          </router-link>
        </div>
      </div>
      <router-link v-else class="rail-foot" :to="`/projects/${projectId}/outline`">
        编辑章纲 →
      </router-link>
    </aside>

    <!-- 左：本机会话列表（引导进行中锁定，避免与服务端题卡错位） -->
    <aside class="sessions-rail" :class="{ open: sessionsOpen }" aria-label="对话会话">
      <div class="sr-head">
        <!-- 标题只出现一次；有多本书时在标题右侧放一个「切换」小按钮，
             不再用下拉把书名重复一遍。 -->
        <div class="sr-title-row">
          <h1 class="sr-title">{{ project ? project.title : "未命名作品" }}</h1>
          <div v-if="bookSwitcherVisible" class="sr-switch" title="切换作品">
            <select
              class="sr-switch-select"
              :value="projectId"
              aria-label="切换当前小说项目"
              @change="switchBook"
            >
              <option v-for="b in bookOptions" :key="b.id" :value="b.id">
                {{ b.title }}{{ b.segment_count ? `（${b.segment_count} 段）` : "" }}
              </option>
            </select>
            <span class="sr-switch-icon" aria-hidden="true">⇄</span>
          </div>
        </div>
      </div>

      <button
        class="new-chat"
        type="button"
        :disabled="restoringConversation || wizardActive || !!roleMode || sending"
        :title="sending
          ? '正在回答，结束后再新建会话'
          : (wizardActive
            ? '引导进行中，先在题卡里点「退出引导」再新建'
            : (roleMode ? '角色对话进行中，先结束角色对话再新建' : '新建一条本机对话'))"
        @click="newChatSession"
      >
        <Plus :size="16" /> 新建对话
      </button>

      <label v-if="chatSessions.length > 1" class="session-filter">
        <Search :size="15" />
        <input type="search" v-model="sessionFilter" aria-label="搜索本书对话" placeholder="搜索本书对话" />
      </label>
      <div class="sr-group"><History :size="14" />对话记录</div>
      <div class="session-list">
        <p v-if="!filteredSessions.length" class="no-session">没有匹配的对话</p>
        <div
          v-for="s in filteredSessions"
          :key="s.id"
          class="session-item"
          :class="{ on: s.id === activeSessionId }"
        >
          <button
            type="button"
            class="session-pick"
            :disabled="restoringConversation || wizardActive || !!roleMode || sending"
            :title="wizardActive
              ? '引导进行中，先在题卡里点「退出引导」再切换会话'
              : (roleMode ? '角色对话进行中，先结束角色对话再切换会话' : '')"
            @click="switchSession(s.id)"
          >
            <span class="session-row">
              <span class="session-title">{{ s.title }}</span>
              <span class="session-time">{{ sessionTimeLabel(s) }}</span>
            </span>
            <span class="session-preview">{{ sessionPreview(s) }}</span>
          </button>
          <button
            type="button"
            class="session-del"
            :title="wizardActive || roleMode
              ? '引导 / 角色对话进行中，暂时不能删除会话'
              : '删除这条本机会话'"
            aria-label="删除会话"
            :disabled="restoringConversation || wizardActive || !!roleMode || sending"
            @click.stop="deleteSession(s.id)"
          ><Trash2 :size="14" /></button>
        </div>
      </div>

      <div class="sr-foot">
        <button class="link-btn" :class="{ on: memoryOpen }" @click="toggleMemory">
          记忆与反馈 <span class="memory-count">{{ memories.length + feedbackHistory.length }}</span>
        </button>
        <button v-if="chapterRail.length && !isShortWork" class="link-btn" @click="railOpen = true">
          目录 {{ writtenChapterCount }}/{{ chapterRail.length }}
        </button>
        <!-- 「模型」不再放这里：抬头右侧的模型徽标就是设置入口，避免两个入口。 -->
        <!-- 「回工作台」已在顶部项目导航里，这里不再重复 -->
        <span v-if="!rolesReady" class="sr-warn" title="还有角色没读到配置">配置未齐全</span>
      </div>
    </aside>

    <div class="desk-body" :class="{ 'ctx-open': ctxOpen }">
      <header class="chat-top">
        <!-- 宽屏：左栏收起 / 展开；窄屏仍用右侧的 ☰ 打开抽屉 -->
        <button
          class="icon-btn sessions-collapse"
          type="button"
          :aria-label="sessionsCollapsed ? '展开会话列表' : '收起会话列表'"
          :title="sessionsCollapsed ? '展开会话列表' : '收起会话列表'"
          @click="toggleSessions"
        ><PanelLeft :size="17" /></button>
        <button
          class="icon-btn sessions-toggle"
          type="button"
          aria-label="打开会话列表"
          @click="sessionsOpen = true"
        ><Menu :size="17" /></button>
        <div class="chat-top-main">
          <LoaderCircle v-if="sending" class="responding" :size="15" aria-label="正在回复" />
          <span class="chat-book">{{ project?.title || "未命名作品" }}</span>
          <span class="chat-slash" aria-hidden="true">/</span>
          <span class="chat-mode">{{ roleMode?.character || (wizardActive ? "创作引导" : activeSession?.title || "新对话") }}</span>
        </div>
        <div class="chat-top-meta">
          <!-- 宽屏：右栏收起 / 展开；窄屏右栏是抽屉，入口在「⋯ 更多 → 上下文」 -->
          <span v-if="bookSegments" class="tag mono">
            {{ bookSegments }} 段 · {{ bookChars === null ? "字数未知" : `${bookChars.toLocaleString()} 字` }}
          </span>
          <span v-else-if="bookSegments === 0" class="tag mono">还没写正文</span>
          <!-- 对话框内快捷切换助手思考档位（模型设置页之外的入口；无思考开关的渠道不渲染）。 -->
          <ThinkingQuickSelect role="assistant" :config="assistantCfg" :reload="loadLlm" />
          <!-- 模型徽标同时是设置入口：三页形态下模型设置不再占全局导航，
               助手页右上角是它的规范入口（显示当前模型 + 点开配置）。 -->
          <button
            type="button"
            class="model-chip model-chip-btn"
            :class="{ fallback: assistantCfg?.is_fallback }"
            :title="`助手当前使用的模型：${assistantCfg?.label || '未配置'}（点开模型设置）`"
            aria-label="模型设置"
            @click="openModelSettings"
          >
            <Settings2 :size="14" /><span>{{ assistantCfg?.is_fallback ? "本地模式" : assistantCfg?.label || "模型设置" }}</span>
          </button>
          <!-- 页头只留必要入口：写下一章是主操作，其余收进「⋯ 更多」，
               避免一排按钮和对话抢注意力。上下文 / 记忆是窄屏才需要的，
               放进菜单后仍随断点出现，不再各占一个按钮。 -->
          <router-link class="link-btn" :to="`/projects/${projectId}/play`">文游</router-link>
          <button
            class="link-btn"
            :title="isShortWork
              ? '先选这一段的开头方式，然后在对话里直接写出来'
              : '先选这一章的开头方式，然后在对话里直接写出来'"
            @click="openInlineWriter"
          >{{ isShortWork ? "写下一段" : "写下一章" }}</button>
          <details class="chat-more">
            <summary class="link-btn secondary" aria-label="更多操作" title="更多操作"><Ellipsis :size="18" /></summary>
            <div class="chat-more-menu" @click="closeChatMore">
              <button type="button" class="chat-more-item" @click="progressVisible = !progressVisible">
                {{ progressVisible ? '收起写作进度' : '写作进度' }}
              </button>
              <button
                type="button"
                class="chat-more-item"
                title="打开右侧写作面板：看全文、就地修改、调整生成参数"
                @click="openWritingPanelPlain"
              >写作面板</button>
              <button
                type="button"
                class="chat-more-item ctx-toggle"
                @click="ctxOpen = true"
              >上下文</button>
              <button
                type="button"
                class="chat-more-item memory-toggle"
                @click="toggleMemory"
              >记忆与反馈 {{ memories.length + feedbackHistory.length }}</button>
            </div>
          </details>
          <!-- 右栏折叠按钮放在信息组末尾：贴近右栏边缘，方向与左栏按钮对称 -->
          <button
            class="icon-btn ctx-collapse"
            type="button"
            :aria-label="ctxCollapsed ? '展开右侧栏' : '收起右侧栏'"
            :title="ctxCollapsed ? '展开右侧栏（含子 Agent）' : '收起右侧栏'"
            @click="toggleContext"
          ><PanelRight :size="17" /></button>
        </div>
      </header>

      <div v-if="badId" class="notice err">页面地址里没有有效的项目编号，请从项目列表重新进入。</div>
      <div v-else-if="projectMissing" class="notice err">
        这个项目不存在（可能已被删除），请从书架重新进入。
      </div>

  <div class="chat-row">
  <section class="card assistant chat-card">
    <!-- ==================== 对话流 ==================== -->
    <div class="discussion-body">
    <router-link v-if="storyCheckStatus" role="status" class="notice" :to="`/projects/${projectId}/story-plan?view=threads`">{{storyCheckStatus}} · 查看伏笔</router-link>
    <div ref="streamEl" class="stream" @scroll.passive="onStreamScroll">
      <div v-if="!hasHistory" class="stream-empty">
        <div class="opening-label"><Feather :size="20" />{{ project?.title || "创作讨论" }}</div>
        <h2>{{ reviewing ? "一起推敲故事" : bookSegments ? "接下来，故事往哪走？" : "这个故事，从哪里开始？" }}</h2>
        <blockquote v-if="latestSegment && closingParagraph && !reviewing" class="opening-excerpt">
          {{ closingParagraph }}
          <cite>第 {{ latestSegment.segment_no }} 段 · 末尾</cite>
        </blockquote>
        <p v-if="reviewing" class="opening-note">这轮可以聊剧情、人物和写法，确认方向后再动笔。</p>
        <div v-else-if="QUICK_PROMPTS.length" class="stream-prompts">
          <button
            v-for="p in QUICK_PROMPTS"
            :key="p.label"
            type="button"
            class="prompt-card"
            :title="p.text"
            @click="useQuickPrompt(p.text)"
          >
            <b>{{ p.label }}</b>
            <ArrowUpRight :size="15" />
          </button>
        </div>
        <button
          v-if="assistantMode === 'flow' && !reviewing && !bookSegments"
          class="btn primary sm"
          :disabled="restoringConversation || wizardBusy || badId || projectMissing"
          @click="startWizardFlow('好，我一步一步问你。先定这次要做哪一种作品。')"
        >
          {{ wizardBusy ? "准备中…" : "开始创作引导" }}
        </button>

      </div>

      <div v-for="turn in turns" :key="activeSessionId + turn.key" class="turn" :class="turn.role">
        <!-- 用户消息：紧凑靠右，不用大头像 -->
        <div v-if="turn.role === 'user'" class="msg-entry user">

          <div class="bubble user">
            <div>{{ turn.text }}</div>
            <div v-if="turn.attachments?.length" class="file-list sent">
              <span v-for="file in turn.attachments" :key="file.key" class="file-chip">
                {{ file.filename }}
              </span>
            </div>
          </div>
          <div class="message-actions">
            <span v-if="copyStatus?.key === activeSessionId + turn.key" role="status">{{ copyStatus.text }}</span>
            <button type="button" aria-label="复制提问" title="复制提问" @click="copyMessage(turn)"><Copy :size="14" /></button>
            <button type="button" aria-label="重新编辑提问" title="重新编辑提问" @click="appendToComposer(turn.text)"><PencilLine :size="14" /></button>
          </div>
        </div>

        <!-- 助手气泡：创作引导（解释正文 + 卡片 / 结果） -->
        <div
          v-else-if="turn.wizard || turn.wizardResult || turn.note || turn.notice || turn.packDraft"
          class="bubble assistant wizard-bubble"
        >
          <div class="msg-head">
            <BookOpenText :size="16" /><span class="msg-name">{{ turn.notice ? "进度更新" : turn.packDraft ? "创作方法" : "创作引导" }}</span>
          </div>
          <div v-if="turn.error" class="notice err">{{ turn.error }}</div>
          <p v-if="turn.text" class="wz-prose" :class="{ note: turn.note }">{{ turn.text }}</p>

          <!--
            提炼进度：只一行结论 + 百分比（没有探明总片数就不显示百分比）。
            挂在最后一张引导卡下面，刷新后由 GET /wizard 的 distill 字段恢复。
          -->
          <AssistantDistillProgress
            v-if="turn.key === lastWizardTurnKey && distillJob && distillActive"
            :job="distillJob"
            :tag="distillTag(distillJob)"
            :sentence="distillSentence(distillJob)"
            :percent="distillPercent"
          />

          <!-- 完成回执 / 疑似卡住提醒（持久化通知，ack 后不再重复） -->
          <div v-if="turn.notice" class="wz-notice" :class="turn.notice.kind">
            <p v-if="turn.notice.payload.next" class="wz-notice-next">
              {{ turn.notice.payload.next }}
            </p>
            <p
              v-if="turn.notice.payload.resumable && resumePlan"
              class="wz-notice-next faint"
            >
              这次将复用 {{ resumePlan.reusable_chunks ?? 0 }} 片、重跑
              {{ resumePlan.pending_chunks ?? 0 }} 片，预计
              {{ resumePlan.estimated_total_calls
                ?? resumePlan.estimated_calls ?? 0 }} 次模型调用（片级
              {{ resumePlan.estimated_calls ?? 0
              }}<template v-if="resumePlan.deep_fill_calls"
              >，含补维 {{ resumePlan.deep_dims_missing }} 项</template><template
                v-if="resumePlan.background_calls"
              >，后台增强 {{ resumePlan.background_calls }} 次</template>）。
            </p>
            <div class="row tight">
              <button
                v-if="turn.notice.payload.resumable"
                class="btn primary sm"
                :disabled="resumeBusy || distillActive"
                @click="resumeDistill(turn)"
              >
                {{ resumeBusy || distillActive ? "正在接着跑…" : "继续提炼" }}
              </button>
              <button
                v-if="turn.notice.kind === 'distill_done' && canRun(wizard?.result)"
                class="btn primary sm"
                :disabled="runBusy"
                @click="runGeneration(turn)"
              >
                {{ runBusy ? "正在写，别关页面…" : "开始写" }}
              </button>
              <button
                v-if="turn.notice.kind === 'distill_done' && wizard?.result?.bible"
                class="btn sm"
                :disabled="rebuildCardsBusy"
                @click="rebuildCardsWithArchive()"
              >
                {{ rebuildCardsBusy ? "重建中…" : "用档案重建角色卡" }}
              </button>
              <button class="btn ghost sm" @click="router.push(`/projects/${projectId}`)">
                去项目工作台 →
              </button>
            </div>
          </div>

          <!-- 自动调研出的流派方法包草稿：可展开读全文，再决定启用 -->
          <div v-if="turn.packDraft" class="wz-notice genre_pack_draft">
            <p class="wz-notice-next">
              方法包草稿：{{ turn.packDraft.title }}
              <span class="faint" style="font-size: var(--fs-xs)">
                （{{ turn.packDraft.sections.length }} 个小节<template
                  v-if="turn.packDraft.source_urls.length"
                >，{{ turn.packDraft.source_urls.length }} 条来源</template>）
              </span>
            </p>
            <div v-if="turn.packDraft.sections.length" class="wz-pack-sections">
              <div
                v-for="name in turn.packDraft.sections"
                :key="name"
                class="wz-pack-section"
              >
                <button
                  class="wz-pack-toggle"
                  :aria-expanded="isPackSectionOpen(turn, name)"
                  @click="togglePackSection(turn, name)"
                >
                  <span class="wz-pack-caret">{{ isPackSectionOpen(turn, name) ? "▾" : "▸" }}</span>
                  {{ name }}
                </button>
                <p v-if="isPackSectionOpen(turn, name)" class="wz-pack-body">
                  {{ turn.packDraft.bodies?.[name] || "（这一节没有正文）" }}
                </p>
              </div>
            </div>
            <p v-if="turn.packDraft.source_urls.length" class="faint" style="font-size: var(--fs-xs)">
              来源：
              <a
                v-for="(u, i) in turn.packDraft.source_urls"
                :key="u"
                :href="u"
                target="_blank"
                rel="noopener noreferrer"
                class="wz-pack-src"
              >[{{ i + 1 }}]</a>
            </p>
            <div class="row tight">
              <button
                class="btn primary sm"
                :disabled="packDraftBusy === turn.packDraft.pack_id"
                @click="enablePackDraft(turn)"
              >
                {{ packDraftBusy === turn.packDraft.pack_id ? "启用中…" : "启用这份方法包" }}
              </button>
              <button class="btn ghost sm" @click="dismissPackDraft(turn)">先不用</button>
              <button
                class="btn ghost sm"
                @click="router.push(`/projects/${projectId}/genre-packs`)"
              >
                查看全部方法包 →
              </button>
            </div>
          </div>

          <!-- 写操作回执：改了什么、从什么改成什么、影响是什么，可撤销 -->
          <div v-if="turn.action" class="wz-action">
            <div class="row tight" style="align-items: center">
              <span class="tag accent">{{ wizardActionLabel(turn.action.action) }}</span>
              <span class="tag">{{ wizardTargetLabel(turn.action.target) }}</span>
            </div>
            <div class="wz-action-diff">
              <div>
                <span class="blk-head">旧值</span>
                <span class="mono">{{ echoValue(turn.action.old) }}</span>
              </div>
              <div>
                <span class="blk-head">新值</span>
                <span class="mono">{{ echoValue(turn.action.new) }}</span>
              </div>
              <div v-if="turn.action.impact">
                <span class="blk-head">影响</span>
                <span>{{ turn.action.impact }}</span>
              </div>
            </div>
            <div class="row tight" style="align-items: center">
              <button
                v-if="turn.undoId && !turn.undoDone"
                class="btn sm"
                :disabled="turn.undoBusy"
                @click="undoAction(turn)"
              >
                {{ turn.undoBusy ? "撤销中…" : "撤销这次修改" }}
              </button>
              <span v-else-if="turn.undoDone" class="tag ok">已撤销</span>
              <span
                v-else-if="turn.undoable === false"
                class="faint"
                style="font-size: var(--fs-xs)"
              >
                这一步不可撤销（已提交后台任务）
              </span>
            </div>
          </div>

          <AssistantWizardResult
            v-if="turn.wizardResult"
            :result="turn.wizardResult"
            :characters="bibleCharacters(turn.wizardResult)"
            :busy-name="cardsBusyName"
            :card-saving="cardSaving"
            :card-deleting="cardDeleting"
            :character-removing="characterRemoving"
            :card-edit-error="cardEditError"
            :run-busy="runBusy"
            :can-run="canRun(turn.wizardResult)"
            @regenerate="(p) => regenerateCards(turn, p.names, p.mode)"
            @edit="(c) => beginCardEdit(c, turn)"
            @delete-card="(name) => deleteCard(turn, name)"
            @remove-character="(name) => removeCharacter(turn, name)"
            @run="runGeneration(turn)"
            @exit-role="exitRole"
            @open-project="router.push(`/projects/${projectId}`)"
          />

          <WizardStepCard
            v-if="turn.wizard"
            :question="turn.wizard.question"
            :busy="turn.wizard.busy"
            :disabled="turn.wizard.disabled"
            :answered-label="turn.wizard.answeredLabel"
            :cancelled="turn.wizard.cancelled"
            @answer="(v, l) => answerStep(turn, v, l)"
            @skip="skipStep(turn)"
            @back="backStep(turn)"
            @goto="(step) => gotoStep(turn, step)"
            @cancel="exitWizard"
          />

          <!-- agent 编排决策：只读调试面板，仅 URL 带 ?debug=1 时渲染 -->
          <WizardPlanDebug
            v-if="showPlanDebug && turn.wizard && turn.key === lastWizardTurnKey"
            :plan="wizard?.plan || null"
            :current-step="wizard?.step_key || ''"
          />
        </div>

        <!-- 助手回答：扁平消息 + Markdown + 本轮读取步骤 -->
        <div v-else class="bubble assistant flat">
          <div class="msg-head">
            <Feather :size="17" /><span class="msg-name">创作助手</span>
            <span v-if="turn.historical" class="restored" title="从本机历史恢复"><History :size="13" />历史</span>
          </div>
          <AssistantDataChips v-if="turn.loading || turn.streaming"
            :chips="turnChips(turn)" @open="(kind) => openDetail(turn, kind)" />

          <!-- 三层收敛的「真实执行」活动条（upgrade2 / U-A / UA4：L1 一行 → L2 步骤 → L3 单步） -->
          <ExecActivity
            v-if="turn.streaming || (turn.execSteps?.length ?? 0) > 0 || turn.phase === 'error' || (turn.pendingCount ?? 0) > 0"
            :phase="turn.phase ?? 'queued'"
            :steps="turn.execSteps ?? []"
            :thinking="turn.execThinking ?? null"
            :duration-ms="turn.durationMs ?? null"
            :streaming="!!turn.streaming"
            :message="turn.execMessage ?? null"
            :pending-count="turn.pendingCount ?? null"
          />

          <div
            v-if="turn.loading && !turn.answer && !displaySteps(turn).length"
            class="loading-line"
          >助手正在读资料…</div>

          <div v-if="turn.error" class="notice err" role="alert">{{ turn.error }}</div>
          <!-- 工具轮失败/未调用工具：明示本次未启用工具，避免把文字承诺当已提卡 -->
          <div
            v-if="!turn.loading && !turn.streaming && turn.toolFallbackReason"
            class="notice warn tool-off-notice"
            role="status"
            data-testid="tool-off-notice"
          >
            {{ toolFallbackNoticeText(turn.toolFallbackReason) }}
          </div>
          <!-- 刷新时还在流式：明确标注不完整，并提供「重新填入上一条」 -->
          <div v-if="turn.interrupted && !turn.streaming" class="notice warn interrupted">
            <span>{{ turn.answer
              ? "这条回复在刷新时中断，内容可能不完整。"
              : "刷新时还没收到正文，这条回复没有保存下来。" }}</span>
            <button type="button" class="link-btn" @click="refillInterrupted(turn)">
              重新填入上一条
            </button>
          </div>

          <!-- Markdown 正文：流式时逐字出现，所以不放在 !loading 分支里 -->
          <div
            v-if="turn.answer || (!turn.loading && !turn.interrupted && !turn.error && !turn.chapter && !turn.cards.length)"
            class="md-body"
            v-html="answerHtml(turn)"
          ></div>
          <span v-if="turn.streaming" class="stream-cursor">▍</span>
          <div v-if="!turn.loading && !turn.streaming && turn.answer" class="message-actions">
            <button type="button" aria-label="复制回答" title="复制回答" @click="copyMessage(turn)">
              <Check v-if="copyStatus?.key === activeSessionId + turn.key && copyStatus.text === '已复制'" :size="14" />
              <Copy v-else :size="14" />复制
            </button>
            <button v-if="!wizardActive && !roleMode" type="button" @click="quoteAnswer(turn)">
              <Quote :size="14" />引用讨论
            </button>
            <button v-if="!isShortWork && !wizardActive && !roleMode && !turn.interrupted && !turn.error && !turn.synthetic"
              type="button" @click="router.push({path: `/projects/${projectId}/story-plan`, state: {storyIdea: turn.answer}})">
              <BookOpenText :size="14" />带去构思全书
            </button>
            <button v-if="!isShortWork && !wizardActive && !roleMode && !turn.interrupted && !turn.error && !turn.synthetic"
              type="button" @click="router.push({path: `/projects/${projectId}/outline-room`, state: {outlineIdea: turn.answer}})">
              <BookOpenText :size="14" />带去排纲
            </button>
            <button v-if="destinations.length && !wizardActive && !roleMode && !turn.synthetic && !turn.interrupted && !turn.error"
              type="button" @mousedown.prevent @click="prepareRevision(turn, $event)" title="可选中回答中的一部分再试改">
              <PencilLine :size="14" />带去试改
            </button>
            <span v-if="copyStatus?.key === activeSessionId + turn.key" role="status">{{ copyStatus.text }}</span>
          </div>
          <form v-if="transfer && transfer.key === turn.key" class="transfer"
            @submit.prevent="transfer.id && toStudio(transfer.id, transfer.instruction)">
            <label>试改哪一段
              <select v-model="transfer.id" class="input">
                <option :value="null" disabled>选择正文段落</option>
                <option v-for="g in destinations" :key="g.id" :value="g.id">第 {{ g.segment_no }} 段 · {{ g.text?.trim().slice(0,24) }}</option>
              </select>
            </label>
            <label>保留想采用的建议
              <textarea v-model="transfer.instruction" class="input" rows="4"></textarea>
            </label>
            <div>
              <span v-if="transfer.instruction.length > 4000" role="alert">请精简到 4000 字以内</span>
              <span v-else>打开比稿后再决定是否生成</span>
              <button type="button" class="btn ghost sm" @click="transfer = undefined">取消</button>
              <button class="btn primary sm" :disabled="!transfer.id || !transfer.instruction.trim() || transfer.instruction.length > 4000">打开比稿</button>
            </div>
          </form>
          <div v-if="turn.execThinking && turn.streaming" class="reply-meta exec-thinking">
            <span>思考 {{ (turn.execThinking.elapsed_ms / 1000).toFixed(1) }}s · {{ turn.execThinking.chars }} 字</span>
          </div>
          <details v-if="!turn.loading && !turn.streaming && (turnChips(turn).length || turn.thinking || turn.agentRunId || turn.toolMode === 'deterministic')" class="reply-details">
            <summary><ChevronRight :size="14" />回答依据<span v-if="turn.evidence.length"> · {{ turn.evidence.length }} 条证据</span></summary>
            <AssistantDataChips :chips="turnChips(turn)" @open="(kind) => openDetail(turn, kind)" />
            <div class="reply-meta">
              <span v-if="turn.agentRunId" :title="confidenceLabel(turn.confidence)">参考置信度 {{ Math.round(turn.confidence * 100) }}%</span>
              <span v-if="turn.thinking">思考 {{ thinkingText(turn.thinking) }}</span>
              <span v-if="turn.toolMode === 'deterministic'">本轮按规则检索资料</span>
            </div>
          </details>
          <div v-if="!turn.loading && turn.autonomy?.enabled && (turn.autonomy.executed.length || turn.autonomy.deferred.length)" class="autonomy-note">
            <span class="autonomy-dot" aria-hidden="true"></span>
            <span v-if="turn.autonomy.executed.length">接管 Agent 已完成 {{ turn.autonomy.executed.length }} 项安全动作。</span>
            <span v-if="turn.autonomy.deferred.length">{{ turn.autonomy.deferred.length }} 项高风险动作仍等你确认。</span>
          </div>
          <CreativeFeedbackPanel
            v-if="turn.agentRunId > 0 && !turn.synthetic && !turn.error && !turn.loading && !turn.streaming && !turn.interrupted && turn.answer && !turn.chapter"
            :target="{ target_key: `run:${turn.agentRunId}`, target_kind: 'plan', agent_run_id: turn.agentRunId }"
          />

          <!-- 章节正文直接展开在对话里：选句、改句、指出问题都在这张卡上 -->
          <InlineChapterCard
            v-if="turn.chapter"
            :chapter-range="turn.chapter.chapterRange"
            :chars="generationMap[turn.chapter.generationId]?.text?.length ?? turn.chapter.chars"
            :text="chapterText(turn)"
            :sentences="chapterSentences(turn)"
            :note="chapterNote(turn)"
            @save="(text) => onChapterSave(turn, text)"
            @rewrite="(payload) => onChapterRewrite(turn, payload)"
            @open-panel="onChapterPanel(turn)"
          />

          <CreativeFeedbackPanel v-if="turn.chapter" :target="generationTarget(generationMap[turn.chapter.generationId])" />

          <!-- 本次推进计划：只显示当前阶段一行；完整阶段卡在右侧上下文面板 -->
          <details v-if="showPlanCard(turn) && focusStage" class="plan-card">
            <summary class="plan-head">
              <span class="plan-title">当前阶段</span>
              <span class="plan-count">{{ focusStage.title }} · {{ focusStage.state_label }}</span>
            </summary>
            <p class="plan-note">
              {{ focusStage.artifact.summary }}
            </p>
            <p class="plan-reason">{{ focusStage.reason }}</p>
          </details>

          <template v-if="!turn.loading">
            <!-- agent 自主跑出的 issues：复用统一渲染器（文字 + 色标双编码）。
                 不传 answer：上面刚渲染过同一段回答，重复一遍只会让人以为是两件事。 -->
            <AssistantIssueList
              v-if="turn.issues.length"
              :issues="turn.issues"
              :rules-evaluated="turn.rulesEvaluated"
            />

            <!-- 无据断言：答案里声称做过没做过的事（后端 claim_guard 判定）。
                 答案本身已带「⚠ 未经核对」前缀，这里补「具体哪几条」，
                 否则用户只看到一句笼统的警示，不知道该信哪部分。 -->
            <div v-if="turn.unsupportedClaims.length" class="claim-warning" role="alert">
              <div class="claim-warning-head">
                这条回答有 {{ turn.unsupportedClaims.length }} 处未经核对
              </div>
              <ul>
                <li v-for="(c, i) in turn.unsupportedClaims" :key="i">
                  <span class="claim-kind">{{ claimKindLabel(c) }}</span>
                  <span class="claim-phrase">「{{ c.phrase }}」</span>
                </li>
              </ul>
            </div>

            <!-- 打转：模型在同一个地方反复调同一个工具，要求换思路后仍未改变。
                 这时答案通常是空的，必须说清「为什么空」，否则用户会以为助手坏了。 -->
            <div v-if="turn.stagnation?.redirected" class="stagnation-warning" role="alert">
              <div class="stagnation-head">工具循环在同一个地方打转</div>
              <div class="stagnation-body">
                已连续 {{ turn.stagnation.threshold }} 次用相同参数调用
                <code>{{ turn.stagnation.hits[0]?.tool || "同一工具" }}</code>，
                要求换思路后仍未改变，本次已停止检索。
              </div>
              <div class="stagnation-hint">
                可以换个问法，或把问题拆小一点（例如指定段号 / 角色名）。
              </div>
            </div>

            <!-- 本次读了哪些附件：后端注释明确要求「前端据此显示本次读了哪些
                 附件、是否由模型规划」，此前完全没接。附件是**不可信资料**，
                 用户需要知道助手到底读了什么、是不是模型自己选的。 -->
            <div v-if="turn.attachmentPlan?.metadata?.length" class="attachment-plan">
              <div class="attachment-plan-head">
                本次读取的附件
                <span class="attachment-plan-mode">
                  {{
                    turn.attachmentPlan.planner_model_participated
                      ? "由模型规划工具"
                      : "按问句关键词确定性编排"
                  }}
                </span>
              </div>
              <div class="attachment-plan-list">
                <span
                  v-for="a in turn.attachmentPlan.metadata"
                  :key="a.attachment_id"
                  class="attachment-plan-chip"
                  :title="`${a.filename} · ${a.size} 字节 · ${a.encoding}`"
                >
                  {{ a.filename }}
                </span>
              </div>
            </div>

            <!-- 待确认卡片：pending_actions 为空时这块整个不渲染 -->
            <div v-if="turn.cards.length" class="cards">
              <div v-if="turn.cards.some(card => isGenerationCard(card) && card.state === 'pending')" class="cards-hint">
                启动写作会生成并保存正文。
              </div>
              <template v-for="card in turn.cards" :key="card.key">
                <AssistantGenerationCard
                  v-if="isGenerationCard(card)"
                  :card="card"
                  @open="openCardPanel(card)"
                />
                <AssistantActionCard
                  v-else
                  :card="card"
                  :elapsed="elapsedText(card)"
                  :approving="!!promoteBusy[card.key]"
                  :primary-label="primaryLabel(card)"
                  :proposal-id="proposalIdOf(card)"
                  :is-open="isOpen"
                  :drop-foreign-blocks="!!dropForeignBlocks[card.key]"
                  @confirm="confirmCard(card)"
                  @cancel="cancelCard(turn, card)"
                  @approve="approveAndApplyCard(card)"
                  @toggle="toggle"
                  @drop-foreign-blocks="dropForeignBlocks[card.key] = $event"
                />
                <CreativeFeedbackPanel :target="cardFeedbackTarget(turn, card)" />
              </template>
            </div>
            <!-- 作者性合约（Round 9 P0）：Agent 提议留在对话内让作者确认；
                 只有本工具真的产出 added 候选时才出现，不占用普通问答。 -->
            <AuthorialProposalChatCards
              v-if="hasAuthorialProposalResults(turn)"
              :key="turn.key + '-authorial'"
              :project-id="projectId"
              :tool-results="turn.toolResults"
            />
          </template>
        </div>
      </div>

      <!--
        没有引导卡可挂时的常驻进度（例如用户在项目工作台提交提炼后切回助手）。
        有的卡就不重复画：同一份进度在一屏里出现两次会让人以为有两个任务。
      -->
      <div v-if="distillActive && !lastWizardTurnKey" class="turn assistant">
        <div class="bubble assistant wizard-bubble">
          <AssistantDistillProgress
            :job="distillJob"
            :tag="distillTag(distillJob)"
            :sentence="distillSentence(distillJob)"
            :percent="distillPercent"
          />
        </div>
      </div>

      <!-- 章前「这一章怎么开头」：模型 3 条 + 规则兜底 -->
      <ChapterOpeningPicker
        v-if="inline.open"
        :chapter="inline.chapter"
        :is-first="inline.isFirst"
        :is-short="isShortWork"
        :source="inline.source"
        :options="inline.options"
        :loading="inline.loading"
        :busy="inline.busy"
        :error="inline.error"
        @pick="pickOpening"
        @refresh="openInlineWriter"
        @cancel="inline.open = false"
      />

      <!-- 正在生成的章节：正文逐字进对话，不再只在写作抽屉里 -->
      <div v-if="inline.busy" class="turn assistant">
        <div class="bubble assistant">
          <div class="row tight">
            <span class="tag">{{
              isShortWork
                ? "正在写下一段"
                : inline.chapter
                  ? `正在写第 ${inline.chapter} 章`
                  : "正在写下一章"
            }}</span>
            <span class="faint">{{ inline.stage }}</span>
            <span class="faint mono">{{ inline.chars }} 字</span>
          </div>
          <div class="inline-stream">
            {{ inline.text || "等待首字…" }}<span class="stream-cursor">▍</span>
          </div>
        </div>
      </div>
      <p v-if="inline.error" class="notice err stream-inline-error">{{ inline.error }}</p>
    </div>

    <button v-if="!stickToBottom && hasHistory" class="jump-latest" aria-label="回到最新消息" title="回到最新消息" @click="scrollToBottom(true)"><ArrowDown :size="17" /></button>
    </div>

    <div v-if="historyStorageWarning" class="notice warn history-storage-warning">
      {{ historyStorageWarning }}
    </div>

    <!-- ==================== 输入 ==================== -->
    <div v-if="currentDraft !== discussionDraft && reviewHeld" class="draft-choice" role="status">
      讨论稿已暂存，{{ roleMode ? "结束角色对话" : "退出引导" }}后可继续讨论。
    </div>
    <div v-else-if="discussionDraft.pending.length" class="draft-choice" role="status">
      <span class="pending-title" :title="discussionDraft.pending[0].text">{{ discussionDraft.pending.length }} 条待合并 · {{ discussionDraft.pending[0].text }}</span>
      <button class="link-btn" @click="appendPendingDraft">追加到输入框</button>
      <button class="link-btn" @click="discussionDraft.pending.shift()">忽略此条</button>
    </div>
    <div v-if="!roleMode" class="assistant-modes">
      <template v-if="reviewing">
        <span class="discuss-only"><MessagesSquare :size="15" />本轮只讨论</span>
        <span class="discussion-scope">不自动执行写作</span>
        <button type="button" class="link-btn exit-discussion" @click="toggleDiscussion">退出讨论模式</button>
      </template>
      <div v-else class="mode-switch" role="group" aria-label="协作模式">
        <button
          v-for="option in MODE_OPTIONS"
          :key="option.key"
          type="button"
          class="mode-option"
          :disabled="restoringConversation || sending || wizardBusy"
          :class="{ active: assistantMode === option.key }"
          :aria-pressed="assistantMode === option.key"
          :title="option.hint"
          @click="setAssistantMode(option.key)"
        >
          {{ option.label }}
        </button>
      </div>

      <label v-if="!reviewing"
        class="auto-pilot"
        :title="assistantMode === 'flow'
          ? '只问方向、题材、字数、段数，其余自动定'
          : '仅自动执行单张安全续写或蒸馏卡，覆盖正文仍需确认'"
      >
        <input
          type="checkbox"
          :checked="autoPilot"
          :disabled="restoringConversation || sending || wizardBusy"
          @change="onAutoPilotChange"
        />
        <span>AI 接管</span>
      </label>
      <button
        v-if="!reviewing && !wizardActive"
        type="button"
        class="start-discussion"
        :disabled="badId || wizardBusy || sending || restoringConversation"
        title="只讨论这一轮，不自动执行写作"
        @click="toggleDiscussion"
      ><MessagesSquare :size="15" />只讨论</button>
      <button
        v-if="!reviewing"
        type="button"
        class="role-chat-btn"
        :disabled="badId || wizardBusy || sending || restoringConversation"
        title="和书里的角色聊几句"
        @click="startRoleChat"
      >角色对话</button>
    </div>
    <AssistantComposer
      ref="composerRef"
      v-model:query="query"
      :sending="sending"
      :can-send="canSend"
      :bad-id="badId || projectMissing"
      :wizard-active="assistantMode === 'flow' && wizardActive"
      :role-mode="roleMode"
      :draft-items="draft.items"
      :preview-of="previewOf"
      :quick-prompts="hasHistory && !reviewing ? QUICK_PROMPTS : []"
      :quote-items="quoteItems"
      :command-items="commandItems"
      @send="send"
      @files-selected="addFiles"
      @retry-file="(key) => draft.retry(key)"
      @remove-file="(key) => draft.remove(key)"
      @toggle-preview="togglePreview"
      @quick-prompt="useQuickPrompt"
      @insert-token="(token) => { query = (query ? query + ' ' : '') + token + ' '; }"
      @restart-wizard="startWizardFlow('重新开始，先定方向。', true)"
      @exit-role="exitRole"
    />
  </section>
  <WritingProgressAside v-if="progressVisible"
    :progress="writingProgress"
    :loading="progressLoading"
    :generating="inline.busy"
    :stage="inline.stage"
  />
  </div>
    </div>

    <!-- 右：本轮上下文（全部来自项目真实数据） -->
    <AssistantContextPanel
      ref="ctxPanelRef"
      class="ctx-slot"
      :open="ctxOpen"
      :project-id="projectId"
      :bad-id="badId"
      :project-title="project ? project.title : '未命名作品'"
      :project-meta="[project?.genre, project?.style].filter(Boolean).join(' · ') || '题材未定'"
      :book-segments="bookSegments"
      :book-chars="bookChars"
      :chapter-count="chapterRail.length"
      :is-short-work="isShortWork"
      :bible-characters="bibleCharacterList.length"
      :bible-relations="bibleRelations.length"
      :chips="contextChips"
      :evidence="latestEvidence"
      :memories="memories"
      :models="modelRows"
      :written-chapters="writtenChapterCount"
      :latest-written-chapter="latestWrittenChapter"
      :latest-segment-text="latestSegment?.text ?? null"
      :latest-segment-no="latestSegment?.segment_no ?? null"
      :outline-text="outlineText"
      :sub-agents="subAgentEvents"
      @close="ctxOpen = false"
      @deepen="onStageDeepen"
      @manage-memory="toggleMemory"
      @open-model-settings="openModelSettings"
      @open-rail="railOpen = true"
    />
  </div>

  <!-- 写作面板：正文生成 / 查看 / 就地修改都在这里，聊天只留一张状态卡。 -->
  <WritingPanel
    v-if="!badId"
    :open="writingOpen"
    :project-id="projectId"
    :initial-segment-no="writingSegmentNo"
    :mode="writingMode"
    :instruction="writingInstruction"
    :run-key="writingRunKey"
    @close="closeWritingPanel"
    @generated="onWritingGenerated"
    @failed="onWritingFailed"
    @progress="onWritingProgress"
    @updated="onWritingUpdated"
  >
    <template #feedback="{ segment }">
      <CreativeFeedbackPanel :target="generationTarget(segment)" />
    </template>
  </WritingPanel>

  <!-- 本书反馈和自动记忆分开展示。 -->
  <AssistantMemoryDrawer
    :open="memoryOpen"
    :memories="memories"
    :limit="memoryLimit"
    :loading="memoryLoading"
    :error="memoryError"
    :busy="memoryBusy"
    @close="memoryOpen = false"
    @remove="removeMemory"
  >
    <section class="feedback-history">
      <strong>作者反馈 · {{ feedbackHistory.length }}</strong>
      <p>最近的意见供讨论参考。只有确认的偏好会交给写手，每本书最多启用 6 条。</p>
      <div v-if="feedbackError" role="alert">读取失败，{{ feedbackError }}
        <button type="button" class="link-btn" @click="feedbackStore.load()">重试</button>
      </div>
      <span v-else-if="feedbackLoading">正在读取反馈…</span>
      <span v-else-if="!feedbackHistory.length">可以在助手回复、方案卡或已保存的正文下方评价。</span>
      <CreativeFeedbackPanel v-for="item in feedbackHistory" :key="item.id" :target="item" history />
    </section>
  </AssistantMemoryDrawer>

  <!-- 角色卡编辑：居中模态卡片，保存成功后自动关闭。 -->
  <div v-if="cardEditName" class="card-edit-mask" @click.self="cancelCardEdit">
    <div
      ref="cardEditModalEl"
      class="card-edit-modal"
      role="dialog"
      aria-modal="true"
      aria-label="编辑角色卡"
      :style="cardEditModalStyle"
    >
      <header class="card-edit-head">
        <div>
          <div class="card-edit-kicker">角色卡</div>
          <h3>{{ cardEditName }}</h3>
        </div>
        <button class="link-btn" type="button" @click="cancelCardEdit">关闭</button>
      </header>
      <form class="card-edit-form" @submit.prevent="saveCard">
        <div class="card-edit-grid">
          <label v-for="f in CARD_FIELDS" :key="f.key" class="field">
            <span>{{ f.label }}</span>
            <input v-model="cardDraft[f.key]" class="input" :placeholder="f.hint" />
          </label>
        </div>
        <div v-if="cardEditError" class="notice err">{{ cardEditError }}</div>
        <footer class="card-edit-actions">
          <button class="btn ghost" type="button" @click="cancelCardEdit">取消</button>
          <button class="btn primary" type="submit" :disabled="cardSaving">
            {{ cardSaving ? "保存中…" : "保存" }}
          </button>
        </footer>
      </form>
      <span
        class="modal-resize-handle"
        title="拖动调整大小"
        @pointerdown="startCardEditResize"
      />
    </div>
  </div>
  <AssistantDataDetail
    v-if="detailView && detailTurn"
    :kind="detailView.kind"
    :title="detailTitle"
    :subtitle="detailSubtitle"
    :steps="detailSteps"
    :evidence="detailEvidence"
    :tools="detailTools"
    :web="detailWeb"
    :tool-result-for="detailToolResult"
    @close="closeDetail"
  />
  </div>
</template>

<style scoped>
/* ---- 写作台布局：目录抽屉 + 主区 ---- */
.desk {
  display: block;
}
.desk-body {
  width: 100%;
  max-width: 880px;
  margin: 0 auto;
  min-width: 0;
}
.rail-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.rail-toggle-count {
  color: var(--fg-faint);
  font-family: var(--mono, monospace);
  font-size: var(--fs-3xs);
  font-variant-numeric: tabular-nums;
}
.rail-backdrop {
  position: absolute;
  inset: 0;
  z-index: 40;
  background: rgba(28, 22, 16, .32);
  opacity: 1;
  /* 离场稍快：关抽屉要跟手，不能拖住下一次点击 */
  transition: opacity .18s cubic-bezier(.4, 0, 1, 1);
}
.rail-fade-enter-active {
  transition: opacity .26s cubic-bezier(.16, 1, .3, 1);
}
.rail-fade-leave-active {
  pointer-events: none;
}
.rail-fade-enter-from,
.rail-fade-leave-to {
  opacity: 0;
}
.desk-rail {
  position: absolute;
  top: 0;
  left: 0;
  bottom: 0;
  z-index: 50;
  width: min(86vw, 340px);
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--border-strong);
  background: var(--bg-elev);
  overflow: hidden;
  transform: translateX(-100%);
  /* 关闭：加速离场，不给收抽屉拖泥带水的感觉 */
  transition: transform .2s cubic-bezier(.4, 0, 1, 1);
}
.desk-rail.open {
  box-shadow: 12px 0 40px rgba(28, 22, 16, .18);
  transform: translateX(0);
  /* 打开：快起步、慢收尾，滑到位时有轻微「落定」感 */
  transition: transform .3s cubic-bezier(.16, 1, .3, 1);
}
/* 内容比面板晚半拍到位：整体滑动之外多一层层次，不至于像一块板子平移 */
.desk-rail > * {
  transition: opacity .18s linear, transform .26s cubic-bezier(.16, 1, .3, 1);
}
.desk-rail:not(.open) > * {
  opacity: 0;
  transform: translateX(-12px);
}
@media (prefers-reduced-motion: reduce) {
  .desk-rail,
  .desk-rail > *,
  .rail-backdrop {
    transition: none;
  }
}
.rail-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 16px 10px;
  border-bottom: 1px solid var(--border);
}
.rail-close {
  margin-left: 6px;
  padding: 0 2px;
  border: 0;
  background: none;
  color: var(--fg-muted);
  font-size: var(--fs-xl);
  line-height: 1;
  cursor: pointer;
}
.rail-close:hover { color: var(--fg); }
.rail-title {
  font-family: var(--font-display);
  font-size: var(--fs-lg);
  font-weight: 700;
  letter-spacing: 0.02em;
}
.rail-count {
  margin-left: auto;
  color: var(--fg-faint);
  font-size: var(--fs-xs);
  font-variant-numeric: tabular-nums;
}
.rail-list {
  list-style: none;
  margin: 0;
  padding: 8px;
  overflow-y: auto;
  flex: 1;
}
.rail-list li {
  /* 行内容交给 .rail-row（button），li 只负责排布：整行可点才像目录 */
  padding: 0;
}
.rail-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: var(--radius-md);
  background: none;
  color: var(--fg-faint);
  font: inherit;
  font-size: var(--fs-sm);
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
  transition: background 0.12s ease, color 0.12s ease;
}
.rail-row:hover {
  background: var(--bg-sunken);
  color: var(--fg);
}
/* 已写章节用正文色：目录本身就承载「写到哪」的信息，不另加图标 */
.rail-row.written {
  color: var(--fg);
}
.rail-row.latest .rail-name {
  font-weight: 600;
}
/* 选中态：底色 + 左侧色条，和「最新章」的加粗区分开（一个是位置，一个是选择） */
.rail-row.selected {
  background: var(--accent-soft);
  color: var(--accent-ink);
  box-shadow: inset 2px 0 0 var(--accent);
}
.rail-no {
  flex: none;
  width: 2.2em;
  font-variant-numeric: tabular-nums;
  opacity: 0.65;
}
.rail-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rail-selected {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 16px 12px;
  border-top: 1px solid var(--border);
  background: var(--accent-soft);
}
.rail-selected-title {
  color: var(--accent-ink);
  font-size: var(--fs-xs);
  font-weight: 600;
}
.rail-selected-actions {
  display: flex;
  gap: 12px;
  font-size: var(--fs-xs);
}
.rail-foot {
  display: block;
  padding: 10px 16px 12px;
  border-top: 1px solid var(--border);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.rail-foot:hover {
  color: var(--accent-ink);
}

/* ---- 写作台抬头：书名 + 进度 ---- */
.book-stats {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 20px;
  margin: 2px 0 4px;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
}
.book-stats b {
  color: var(--fg);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

/* 只作用于对话区外层卡片；此前写成 .assistant，连带 .turn.assistant 和
   .bubble.assistant 也吃到了 24px 大阴影，整段对话看起来像一个浮起来的框。 */
.card.assistant {
  margin-top: 4px;
  padding: 24px;
  border-color: var(--border);
  box-shadow: var(--shadow-md);
  display: flex;
  flex-direction: column;
  gap: var(--gap);
}
/* 对话区不再套一层「控制台卡片」：居中一列、无外框，像常规 agent 会话。 */
.card.assistant {
  max-width: 860px;
  margin: 8px auto 0;
  padding: 0 4px;
  border: none;
  box-shadow: none;
  background: transparent;
}
.asst-head {
  display: flex;
  align-items: baseline;
  gap: var(--gap);
  flex-wrap: wrap;
}
.book-switcher {
  max-width: 220px;
  padding: 3px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-elev);
  color: var(--fg-muted);
  font: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
}
.book-switcher:hover {
  color: var(--fg);
  border-color: var(--border-strong);
}
.asst-head h1 {
  font-family: var(--font-display);
  font-size: var(--fs-5xl);
  font-weight: 700;
  letter-spacing: 0.01em;
  margin-top: 6px;
}
.back-link {
  font-size: var(--fs-sm);
}

/* ---- 记忆入口（抽屉本体已拆到 AssistantMemoryDrawer.vue） ---- */
.memory-count {
  display: inline-grid;
  place-items: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-variant-numeric: tabular-nums;
}

.asst-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-sm);
  margin-top: 10px;
}
.asst-project {
  font-size: var(--fs-sm);
}
.model-badge {
  cursor: default;
}
.bubble-meta {
  gap: 8px;
  margin-bottom: 6px;
}

/* 对话流：像常规 agent 会话一样——中间一列、消息间留白、滚到底。 */
.stream {
  display: flex;
  flex-direction: column;
  gap: 22px;
  min-height: 20em;
  max-height: 66vh;
  overflow-y: auto;
  padding: 10px 6px 18px 0;
  scroll-behavior: smooth;
}
.stream-hint {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 56px 20px;
  color: var(--fg-muted);
  text-align: center;
  border: none;
  background: transparent;
}
.stream-hint p { margin: 0; max-width: 48ch; line-height: 1.8; }
.stream-hint .row { justify-content: center; }
.turn {
  display: flex;
  flex-direction: column;
  gap: 6px;
  animation: turn-in .3s cubic-bezier(.16, 1, .3, 1) both;
}
@keyframes turn-in {
  from { opacity: 0; transform: translateY(7px); }
  to { opacity: 1; transform: none; }
}
.bubble {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 0;
  border-radius: 0;
  /* 消息本身永远不带外框和阴影 */
  border: 0;
  background: transparent;
  box-shadow: none;
}
/* 用户靠右 + 主色气泡；助手靠左 + 无边框正文。 */
.bubble.user {
  align-self: flex-end;
  max-width: 78%;
  padding: 10px 14px;
  border-radius: 16px 16px 4px 16px;
  background: var(--accent);
  color: var(--accent-fg);
  white-space: pre-wrap;
  box-shadow: var(--shadow-sm, 0 1px 2px rgba(28, 22, 16, .12));
}
.bubble.assistant {
  align-self: stretch;
  padding: 0 4px;
  border: none;
  background: transparent;
}
.msg-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 2px;
}
.msg-avatar {
  display: grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--accent);
  color: var(--accent-fg);
  font-size: var(--fs-3xs);
  font-weight: 700;
}
.msg-name {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 700;
}
.bubble-meta { margin-left: auto; gap: 8px; margin-bottom: 0; }
.loading-line {
  color: var(--fg-faint);
  font-size: var(--fs-sm);
}
/* 流式回答的尾部光标：告诉用户「还在写」，不是卡住了。 */
.stream-cursor {
  display: inline-block;
  margin-left: 2px;
  color: var(--accent-ink);
  animation: stream-blink 1s steps(2, start) infinite;
}
@keyframes stream-blink {
  to {
    opacity: 0.15;
  }
}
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
/* .link-btn 基础观感已提到全局 style/base.css，这里只保留本组件需要的对齐修正
   （本组件的 link-btn 都挂在 flex 列里，需要顶对齐）。 */
.link-btn {
  align-self: flex-start;
}
.btn.sm {
  font-size: var(--fs-xs);
  padding: 5px 10px;
}
.ev-list {
  display: flex;
  flex-direction: column;
  gap: var(--gap-md);
}
.ev {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  /* 证据卡是内嵌块，统一走下沉底色（与 AssistantIssueList.vue 的 .ev 一致） */
  background: var(--bg-sunken);
}
/* 长文本默认限高可展开：既不撑爆面板，也不把内容憋在小框里。 */
.snippet {
  max-height: 7.5em;
  overflow: hidden;
}

/* 工具调用轨迹：参数原文与回落说明都走弱化色，避免抢正文的视觉层级。 */
.tool-args {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  word-break: break-all;
}
.tool-mode-hint {
  color: var(--fg-faint);
  font-size: var(--fs-xs);
}

/* ---- 无据断言 / 打转：都是「这条回答不能全信」的警示，用同一套视觉语言 ---- */
.claim-warning,
.stagnation-warning {
  padding: 10px 12px;
  border: 1px solid var(--warn-line, var(--border-strong));
  border-left: 3px solid var(--warn, #b54708);
  border-radius: var(--radius-sm, 4px);
  background: var(--warn-soft, rgba(181, 71, 8, .06));
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.claim-warning-head,
.stagnation-head {
  font-weight: 650;
  color: var(--warn-ink, var(--fg));
}
.claim-warning ul {
  margin: 6px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.claim-kind { color: var(--fg-muted); }
.claim-phrase { color: var(--fg); }
.stagnation-body { margin-top: 6px; color: var(--fg-muted); }
.stagnation-body code {
  padding: 1px 4px;
  border-radius: 3px;
  background: var(--bg-sunken, rgba(0, 0, 0, .05));
  font-family: var(--font-mono);
  font-size: .95em;
}
.stagnation-hint { margin-top: 6px; color: var(--fg-faint); }

/* ---- 本次读取的附件：中性信息，不用警示色（附件本身不是问题） ---- */
.attachment-plan {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm, 4px);
  background: var(--bg-sunken, rgba(0, 0, 0, .02));
  font-size: var(--fs-xs);
}
.attachment-plan-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--fg-muted);
}
.attachment-plan-mode { color: var(--fg-faint); }
.attachment-plan-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.attachment-plan-chip {
  padding: 2px 8px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-elev);
  color: var(--fg);
  font-size: var(--fs-2xs, 11px);
}
.snippet.expanded {
  max-height: none;
}

/* ---- 待确认卡片：具体卡片样式已拆到 AssistantActionCard 组件 ---- */
.cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 4px;
  border-top: 1px solid var(--border-strong);
}
.cards > .cards-hint {
  animation: card-hint-in .28s ease both;
}
.cards > :is(.gen-card, .card-pending) {
  animation: card-in .32s cubic-bezier(.16, 1, .3, 1) backwards;
}
.cards > :nth-child(2) { animation-delay: .04s; }
.cards > :nth-child(3) { animation-delay: .08s; }
@keyframes card-in {
  from { opacity: 0; transform: translateY(6px) scale(.99); }
  to { opacity: 1; transform: translateY(0) scale(1); }
}
@keyframes card-hint-in {
  from { opacity: 0; transform: translateX(-4px); }
  to { opacity: 1; transform: translateX(0); }
}
.cards-hint {
  color: var(--fg-faint);
  font-size: var(--fs-xs);
}

/* ---- 执行轨迹 / 提案行 / 卡片标题：已随卡片拆到 AssistantActionCard ---- */

/* .diffbox / .blk / .snippet 仍被引导结果复用；卡片组件里有同名副本。 */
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

/* ---- 已发送附件（聊天气泡里回显用；草稿区样式在 AssistantComposer） ---- */
.file-list { display: flex; flex-direction: column; gap: 6px; }
.file-list.sent { flex-direction: row; flex-wrap: wrap; margin-top: 6px; }
.file-chip {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-elev);
  font-size: var(--fs-xs);
}
.file-list.sent .file-chip { padding: 2px 8px; }
.file-chip.failed { border-color: var(--danger); }
.file-row { display: flex; align-items: center; gap: var(--gap-sm); flex-wrap: wrap; }
.file-name { font-weight: 600; }
.file-error { color: var(--danger); }
.file-preview {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
}
.file-changes { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; }
.file-diff {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-family: var(--font-mono);
  white-space: pre-wrap;
  word-break: break-all;
}
.file-diff del { color: var(--danger); }
.file-diff ins { color: var(--ok); text-decoration: none; }

/* ---- 创作引导 ---- */
.asst-intro {
  margin: 0;
  max-width: 720px;
  font-size: var(--fs-sm);
  line-height: 1.7;
  color: var(--fg-muted);
}
.wizard-bubble {
  max-width: min(720px, 92%);
}
.wz-intro {
  margin: 0 0 var(--gap-sm);
  font-size: var(--fs-sm);
  line-height: 1.7;
  color: var(--fg);
}
/* 引导正文是「对话」：保留段落换行，别压成一坨 */
.wz-prose {
  margin: 0 0 var(--gap-sm);
  font-size: var(--fs-sm);
  line-height: 1.78;
  color: var(--fg);
  white-space: pre-wrap;
  max-width: 62ch;
}
.wz-prose.note {
  color: var(--fg-muted);
}
/* 蒸馏进度块已拆到 DistillProgress 组件 */
/* 完成回执 / 疑似卡住提醒 */
.wz-notice {
  margin: var(--gap-sm) 0;
  padding: 9px 11px;
  border: var(--border-w) solid var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-sm);
}
.wz-notice.distill_stalled {
  border-left: 3px solid var(--warn, #c98a1b);
}
.wz-notice.distill_done {
  border-left: 3px solid var(--ok, #2f8f5b);
}
.wz-notice.distill_failed {
  border-left: 3px solid var(--danger, #c0392b);
}
.wz-notice.genre_pack_draft {
  border-left: 3px solid var(--accent);
}
/* 草稿小节：默认收起，点标题展开读全文 */
.wz-pack-sections {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: var(--gap-sm) 0;
}
.wz-pack-section {
  border-radius: var(--radius-sm);
  background: var(--bg);
}
.wz-pack-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 4px 6px;
  border: 0;
  background: transparent;
  color: var(--fg);
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}
.wz-pack-toggle:hover {
  background: var(--bg-hover, rgba(0, 0, 0, 0.04));
}
.wz-pack-caret {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.wz-pack-body {
  margin: 0;
  padding: 2px 6px 8px 20px;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.7;
  white-space: pre-wrap;
}
.wz-pack-src {
  margin-right: 4px;
  color: var(--accent);
  text-decoration: none;
}
.wz-notice-next {
  margin: 0 0 var(--gap-sm);
  color: var(--fg);
}

.wz-action {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  margin: var(--gap-sm) 0;
  padding: 10px 12px;
  border: var(--border-w) solid var(--border-strong);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
}
.wz-action-diff {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--fs-sm);
  line-height: 1.7;
}
.wz-action-diff > div {
  display: flex;
  gap: var(--gap-sm);
  flex-wrap: wrap;
}
.wz-done {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  margin-top: var(--gap-sm);
}
.wz-seg .prose {
  margin-top: 4px;
}
/* 角色卡列表与确认块已拆到 AssistantWizardCards 组件 */
.wz-card-form {
  margin-top: 8px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.wz-card-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.wz-card-actions-row {
  grid-column: 1 / -1;
  align-items: center;
}
@media (max-width: 720px) {
  .wz-card-form {
    grid-template-columns: 1fr;
  }
}
/* .wz-card-meta / .wz-danger / .wz-card-confirm 已随卡片列表拆到 AssistantWizardCards */
@media (max-width: 720px) {
  .meta-grid {
    grid-template-columns: 1fr;
  }
  .stream {
    max-height: 70vh;
  }
}

/*
 * 宽屏一屏布局：抬头 + 对话流 + 输入区正好占满视口，只有对话流内部滚动。
 * 高度 = 视口 − 顶栏 60px − .main 上下内边距（默认 30 + 56）。
 * 窄屏（≤880px）不锁定高度：手机上横向导航会额外占高，锁死反而挤掉对话区。
 *
 * 必须放在样式表末尾：这里覆盖的 .stream/.card.assistant/.asst-head h1
 * 等规则定义在上方，同优先级下后写的才生效。
 */
@media (min-width: 881px) {
  /* 高度与列布局由末尾的 .asst-root / .desk 规则统一管理，这里只管内部伸缩 */
  .desk-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
  .desk-body > .page-head {
    flex: none;
    margin-bottom: 12px;
  }
  /* 工序卡按内容高度占位，不参与对话区的伸缩，避免被压扁 */
  .desk-body :deep(.wf-strip) {
    flex: none;
  }
  .card.assistant {
    flex: 1;
    min-height: 0;
    margin-top: 0;
  }
  .stream {
    flex: 1;
    min-height: 0;
    max-height: none;
    padding-bottom: 10px;
  }
  /* 工序卡只留「进度条 + 一句话」，把高度让给对话；摘要单行省略，完整内容在 title 里 */
  .desk-body :deep(.wf-strip:first-of-type) {
    padding: 12px 16px;
    margin-bottom: 10px;
  }
  .desk-body :deep(.wf-strip:first-of-type .wf-progress) {
    gap: 6px;
  }
  .desk-body :deep(.wf-strip:first-of-type .wf-progress-note) {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* 抬头收紧一档：省下的高度全给对话流 */
  .asst-head h1 {
    font-size: var(--fs-3xl);
    margin-top: 2px;
  }
  .book-stats {
    margin: 0;
  }
  .asst-meta {
    margin-top: 6px;
  }
  .asst-intro {
    margin-top: 8px;
  }
}
@media (min-width: 881px) and (max-width: 1100px) {
  /* .main 内边距变成 26 + 48 */
  .desk {
    height: calc(100vh - 134px);
    height: calc(100dvh - 134px);
  }
}
/* 常规笔记本高度优先保对话：说明文字让位，减少一屏里的固定占高 */
@media (min-width: 881px) and (max-height: 900px) {
  .asst-intro {
    display: none;
  }
}

/* ---- 角色卡编辑弹窗：居中卡片，保存后自动关闭 ---- */
.card-edit-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(0, 0, 0, 0.42);
}
.card-edit-modal {
  position: relative;
  width: min(760px, 100%);
  max-height: 86vh;
  overflow: auto;
  padding: 22px 24px;
  border: 1px solid var(--border);
  background: var(--bg-elev);
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.28);
}
.card-edit-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}
.card-edit-kicker {
  color: var(--fg-muted);
  font-family: var(--font-mono);
  font-size: var(--fs-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
.card-edit-head h3 {
  margin-top: 4px;
  font-family: var(--font-display);
  font-size: var(--fs-2xl);
  font-weight: 600;
}
.card-edit-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.card-edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
}
@media (max-width: 680px) {
  .card-edit-grid {
    grid-template-columns: 1fr;
  }
}
/* ================================================================
   Qoder 风格对话页（2026-11-20）
   三栏：会话 / 对话 / 上下文；消息扁平化 + Markdown + 读取步骤。
   下面这组规则放在样式表末尾，覆盖上面旧的居中气泡布局。
   ================================================================ */
/* 助手页整体：导航 + 对话工作面。高度由外层 flex 分配，不再手算顶栏与页面留白。 */
.asst-root {
  display: flex;
  flex-direction: column;
  height: calc(100dvh - 146px);
  min-height: 420px;
}
.asst-root > .project-nav { flex: none; margin: 8px 0 6px 10px; }
@media (max-width: 640px) {
  .asst-root > .project-nav { margin: 6px 0 5px 8px; }
}

.desk {
  display: grid;
  /* 侧栏宽度走变量：收起时只改变量，不用为每个断点重写整套列定义。 */
  --rail-left: 232px;
  --rail-right: 292px;
  grid-template-columns: var(--rail-left) minmax(0, 1fr) var(--rail-right);
  /* 收起 / 展开时让列宽连续变化，而不是瞬间跳位 */
  transition: grid-template-columns .3s cubic-bezier(.16, 1, .3, 1);
  flex: 1;
  min-height: 0;
  /* 高度交给外层 flex：上方还有导航，手算 100dvh - 146px 会溢出 */
  height: auto;
  /* 抽屉 / 遮罩以工作面为定位参照，天然不会盖住顶栏与项目导航 */
  position: relative;
  /* 无框：整个对话工作面直接铺在页面上，不画外框、不铺底色 */
  overflow: hidden;
}
.desk-body {
  width: auto;
  max-width: none;
  margin: 0;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: transparent;
}

/* ---------- 左：会话 ---------- */
.sessions-rail {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  visibility: visible;
  transition:
    opacity .22s ease,
    transform .3s cubic-bezier(.16, 1, .3, 1),
    visibility 0s;
  /* 无框：会话列表只靠留白与选中态区分，不铺底、不画分隔线 */
}
.sr-head { padding: 15px 13px 8px; }
.sr-kicker {
  font-size: var(--fs-3xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--fg-faint);
}
.sr-title {
  margin: 5px 0 8px;
  font-family: var(--font-display);
  font-size: var(--fs-xl);
  line-height: 1.3;
  color: var(--fg);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sr-head .book-switcher { width: 100%; }
/* 标题行：标题 + 切换作品小按钮（原生 select 透明覆盖在图标上） */
.sr-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.sr-title-row .sr-title {
  flex: 1;
  min-width: 0;
}
.sr-switch {
  position: relative;
  flex: none;
  width: 22px;
  height: 22px;
}
.sr-switch-select {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  opacity: 0;
  cursor: pointer;
}
.sr-switch-icon {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  pointer-events: none;
  transition: color 0.14s ease, border-color 0.14s ease;
}
.sr-switch:hover .sr-switch-icon {
  color: var(--accent-ink);
  border-color: var(--accent-line);
}
.new-chat {
  margin: 0 12px 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 8px 10px;
  border: 1px solid var(--accent-line);
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: var(--fs-xs);
  font-weight: 600;
  cursor: pointer;
  transition: background 0.14s ease;
}
.new-chat:hover:not(:disabled) {
  background: color-mix(in srgb, var(--accent-soft) 60%, var(--accent) 10%);
}
.new-chat:disabled { opacity: 0.45; cursor: not-allowed; }
.sr-group {
  padding: 9px 15px 4px;
  font-size: var(--fs-3xs);
  letter-spacing: 0.12em;
  color: var(--fg-faint);
}
.session-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 0 8px 10px;
}
.session-item {
  position: relative;
  display: flex;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  transition: background 0.14s ease, transform 0.16s ease;
}
/* 选中条：从细短到完整的高度过渡，切换会话时有个「落位」感 */
.session-item::before {
  content: "";
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 2px;
  border-radius: 2px;
  background: var(--accent);
  opacity: 0;
  transform: scaleY(.35);
  transform-origin: center;
  transition: opacity .16s ease, transform .2s cubic-bezier(.16, 1, .3, 1);
}
.session-item:hover {
  background: color-mix(in srgb, var(--bg-elev) 55%, transparent);
}
.session-item.on {
  background: var(--accent-soft);
  border-color: transparent;
  box-shadow: none;
}
.session-item.on::before {
  opacity: 1;
  transform: scaleY(1);
}
.session-pick {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  /* 右侧给删除按钮留位：标题与时间不会钻到 × 下面 */
  padding: 8px 28px 9px 11px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.session-pick:disabled { cursor: not-allowed; opacity: 0.6; }
/* 删除：悬停/聚焦时才出现，避免列表看起来到处是叉。 */
.session-del {
  position: absolute;
  top: 6px;
  right: 6px;
  width: 26px;
  height: 26px;
  display: grid;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--fg-faint);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.12s ease, background 0.12s ease, color 0.12s ease;
}
.session-item:hover .session-del,
.session-item:focus-within .session-del { opacity: 1; }
.session-del:hover:not(:disabled) { background: var(--bg-sunken); color: var(--fg); }
.session-del:disabled { display: none; }
/* 触屏没有 hover：删除按钮常显，并给够触摸面积。 */
@media (hover: none) {
  .session-del { opacity: 0.75; width: 32px; height: 32px; }
  .session-pick { padding-right: 36px; }
}
.session-row { display: flex; align-items: center; gap: 6px; }
.session-title {
  font-family: var(--font-display);
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--fg);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.session-time {
  margin-left: auto;
  font-size: var(--fs-3xs);
  color: var(--fg-faint);
  white-space: nowrap;
}
.session-preview {
  font-size: var(--fs-3xs);
  color: var(--fg-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sr-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  padding: 9px 14px 12px;
  border-top: 1px solid var(--border);
  font-size: var(--fs-2xs);
}
.sr-foot .link-btn { font-size: var(--fs-2xs); }
.sr-foot .link-btn.on { color: var(--accent-ink); }
.sr-warn { flex-basis: 100%; font-size: var(--fs-3xs); color: var(--warn); }

/* ---------- 中：顶部条 / 对话 / 输入 ---------- */
.chat-top {
  flex: none;
  height: 46px;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 16px;
  /* 抬头与对话之间用一条极淡的分隔线收住，避免消息流「浮」在标题下 */
  border-bottom: 1px solid color-mix(in srgb, var(--border) 55%, transparent);
  /* 无框：抬头只是页面上的一行信息，不再做成带底色的条 */
  background: transparent;
}
.chat-top-main { display: flex; align-items: center; gap: 8px; min-width: 0; }
.chat-book {
  font-family: var(--font-display);
  font-size: var(--fs-sm);
  color: var(--fg);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.chat-slash { color: var(--fg-faint); }
.chat-mode {
  min-width: 0;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--fg);
  font-size: var(--fs-sm);
}
.model-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  white-space: nowrap;
}
.model-chip-btn {
  font: inherit;
  font-size: var(--fs-3xs);
  cursor: pointer;
  transition: border-color 0.14s ease, color 0.14s ease, background 0.14s ease;
}
.model-chip-btn:hover {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.chat-top-meta {
  margin-left: auto;
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 7px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
}
.chat-top-meta > * { flex: none; }
.chat-top-meta .link-btn { white-space: nowrap; }
/* 抬头里的主次：写下一章是主操作（accent），其余入口降为次要色 */
.chat-top-meta .link-btn.secondary { color: var(--fg-muted); }
.chat-top-meta .link-btn.secondary:hover { color: var(--accent-ink); }
/* 编排说明开关打开时保持高亮，让人知道面板已显示 */
.chat-top-meta .link-btn.secondary.on { color: var(--accent-ink); }
/* 页头「⋯ 更多」：次要入口收进下拉，点任一项即收起 */
.chat-more { position: relative; display: inline-block; }
.chat-more summary { list-style: none; cursor: pointer; }
.chat-more summary::-webkit-details-marker { display: none; }
/* 作者样式把菜单设成 flex，会盖掉浏览器「details 收起时隐藏内容」的默认规则，
   必须显式补一条，否则菜单永远展开、页头看起来还是一排按钮。 */
.chat-more:not([open]) > .chat-more-menu { display: none; }
.chat-more-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 30;
  min-width: 168px;
  display: flex;
  flex-direction: column;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
  box-shadow: var(--shadow-lg, 0 12px 32px rgba(0, 0, 0, 0.18));
  text-align: left;
}
button.chat-more-item {
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--fg-muted);
  font: inherit;
  font-size: var(--fs-sm);
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
}
button.chat-more-item:hover { background: var(--bg-sunken); color: var(--fg); }
button.chat-more-item.on { color: var(--accent-ink); }
/* 窄屏优先保住抬头主信息：会话标题与字数标签让位，避免「上下文」被挤成两行 */
@media (max-width: 1200px) {
  .chat-top .chat-session { display: none; }
  .chat-top-meta > .tag.mono { display: none; }
}
.sessions-toggle { display: none; }

.chat-card {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
/* 对话 + 右侧写作进度：宽屏并排，窄屏由进度组件自己隐藏 */
.chat-row {
  display: flex;
  flex: 1;
  min-height: 0;
  width: 100%;
}
.chat-row > .chat-card {
  flex: 1;
  min-width: 0;
}
.inline-stream {
  margin-top: 8px;
  white-space: pre-wrap;
  line-height: 1.9;
  max-height: 420px;
  overflow: auto;
}
.stream-inline-error {
  margin: 10px 0;
}
/* 旧布局给 .card.assistant 限了 860px；对话页要占满中栏，消息本身再用 1000px 居中。 */
.card.assistant.chat-card {
  max-width: none;
  margin: 0;
  padding: 0;
}
.discussion-body {
  position: relative;
  flex: 1;
  display: flex;
  min-height: 0;
  min-width: 0;
}
.chat-card .stream {
  min-width: 0;
  flex: 1;
  min-height: 0;
  max-height: none;
  display: block;
  overflow-y: auto;
  /* 滚动条常驻槽位：消息长短变化时正文宽度不左右跳 */
  scrollbar-gutter: stable;
  padding: 18px 16px 16px;
  gap: 0;
}
.chat-card .stream > .turn,
.stream-empty {
  width: 100%;
  max-width: 808px;
  margin-left: auto;
  margin-right: auto;
}
.chat-card .stream > .turn + .turn { margin-top: 28px; }

.stream-empty {
  margin-top: 7vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 9px;
  text-align: center;
}
.stream-empty h2 {
  margin: 4px 0 0;
  font-family: var(--font-display);
  font-size: var(--fs-2xl);
  font-weight: 600;
}
.stream-empty p { margin: 0 0 8px; color: var(--fg-faint); font-size: var(--fs-xs); }
.stream-prompts {
  width: 100%;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-bottom: 4px;
  text-align: left;
}
.prompt-card {
  position: relative;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
  cursor: pointer;
  text-align: left;
  box-shadow: var(--shadow-sm);
  transform: translateZ(0);
  transition:
    border-color 0.18s ease,
    background 0.18s ease,
    box-shadow 0.18s ease,
    transform 0.18s ease;
}
.prompt-card::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
  border-radius: var(--radius-full);
  background: linear-gradient(90deg, var(--accent), transparent 78%);
  opacity: 0;
  transform: scaleX(0.35);
  transform-origin: left;
  transition: opacity 0.18s ease, transform 0.24s var(--ease-out-quart);
}
.prompt-card:hover {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}
.prompt-card:hover::after,
.prompt-card:focus-visible::after { opacity: 0.8; transform: scaleX(1); }
.prompt-card:active { transform: translateY(0) scale(0.99); }
.stream-prompts .prompt-card { animation: prompt-in 0.44s var(--ease-out-quart) backwards; }
.stream-prompts .prompt-card:nth-child(2) { animation-delay: 0.05s; }
.stream-prompts .prompt-card:nth-child(3) { animation-delay: 0.1s; }
.stream-prompts .prompt-card:nth-child(4) { animation-delay: 0.15s; }
@keyframes prompt-in {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}
.prompt-card b { font-size: var(--fs-xs); color: var(--fg); }
.prompt-card span { font-size: var(--fs-3xs); line-height: 1.55; color: var(--fg-faint); }

/* 消息：用户靠右、助手平铺；没有气泡、边框和底色 */
.msg-entry.user {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 5px;
}
.msg-meta { display: flex; align-items: center; gap: 6px; color: var(--fg-faint); font-size: var(--fs-3xs); }
.msg-who { font-weight: 600; color: var(--fg-muted); }
.msg-entry.user .msg-who { color: var(--accent-ink); }
.bubble.user {
  max-width: min(620px, 86%);
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--fg);
  font-size: var(--fs-sm);
  line-height: 1.75;
  white-space: pre-wrap;
  box-shadow: none;
}
.bubble.assistant.flat {
  padding: 0;
  border: 0;
  background: transparent;
  gap: 6px;
}
.msg-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 4px;
}
.msg-name { font-size: var(--fs-2xs); letter-spacing: 0.04em; color: var(--fg-muted); }
.bubble-meta { margin-left: auto; gap: 6px; margin-bottom: 0; }
.bubble .msg-avatar { width: 18px; height: 18px; font-size: var(--fs-3xs); }

/* ---------- 本轮数据 chip：一行收纳，明细进小窗口 ---------- */
/* chip 与明细窗口已拆到 AssistantDataChips / AssistantDataDetail 组件 */

/* ---------- 本次推进计划（工序链只读卡） ---------- */
.plan-card {
  margin: 6px 0 8px;
  padding: 10px 12px 8px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-elev);
}
.plan-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.plan-title {
  color: var(--fg);
  font-size: var(--fs-2xs);
  font-weight: 600;
  letter-spacing: 0.02em;
}
.plan-count {
  color: var(--fg-faint);
  font-family: var(--font-mono);
  font-size: var(--fs-3xs);
}
.plan-note {
  margin: 6px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
}
.plan-reason {
  margin: 3px 0 0;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  line-height: 1.55;
}

/* ---------- 明细小窗口：已拆到 AssistantDataDetail 组件 ---------- */
/* Markdown 正文 */
.md-body {
  margin: 2px 0 4px;
  font-family: var(--font-serif);
  font-size: var(--fs-lg);
  line-height: 1.9;
  letter-spacing: 0.01em;
  color: var(--fg);
}
/* v-html 渲染出来的元素没有 scoped 的 data-v 属性，子元素样式必须走 :deep()，
   否则标题 / 列表 / 表格全部退回浏览器默认样式（表格会没有边框、挤成一团）。 */
.md-body :deep(> :first-child) { margin-top: 0; }
.md-body :deep(> :last-child) { margin-bottom: 0; }
.md-body :deep(h1),
.md-body :deep(h2),
.md-body :deep(h3),
.md-body :deep(h4) {
  margin: 16px 0 7px;
  font-family: var(--font-display);
  font-weight: 600;
  line-height: 1.45;
  letter-spacing: 0.02em;
}
.md-body :deep(h1) { font-size: var(--fs-2xl); }
.md-body :deep(h2) { font-size: var(--fs-xl); }
.md-body :deep(h3) { font-size: var(--fs-lg); }
.md-body :deep(h4) { font-size: var(--fs-md); color: var(--fg-muted); }
.md-body :deep(p) { margin: 8px 0; }
.md-body :deep(strong) { font-weight: 700; color: var(--fg); }
.md-body :deep(em) { color: var(--fg-muted); }
.md-body :deep(ul),
.md-body :deep(ol) { margin: 7px 0; padding-left: 22px; }
.md-body :deep(li) { margin: 4px 0; }
.md-body :deep(li::marker) { color: var(--accent); font-family: var(--font-mono); font-size: var(--fs-xs); }
.md-body :deep(blockquote) {
  margin: 11px 0;
  padding: 8px 13px;
  border-left: 2px solid var(--accent-line);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  background: var(--accent-soft);
  color: var(--fg-muted);
  font-size: var(--fs-sm);
}
.md-body :deep(blockquote p) { margin: 3px 0; }
.md-body :deep(code) {
  padding: 1.5px 5px;
  border: 1px solid var(--border);
  border-radius: 3px;
  background: var(--bg-sunken);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
}
.md-body :deep(pre) {
  margin: 11px 0;
  padding: 11px 13px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.md-body :deep(pre code) {
  padding: 0;
  border: 0;
  background: none;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  line-height: 1.7;
}
/* 表格：外层横向滚动，内层边框 + 斑马纹；宽表不会把每列挤成一列字。 */
.md-body :deep(.md-table-wrap) {
  margin: 11px 0;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}
.md-body :deep(table) {
  width: 100%;
  min-width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);
}
.md-body :deep(th),
.md-body :deep(td) {
  padding: 7px 10px;
  border-right: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}
.md-body :deep(th:last-child),
.md-body :deep(td:last-child) { border-right: 0; }
.md-body :deep(thead th) {
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  white-space: nowrap;
}
.md-body :deep(tbody tr:last-child td) { border-bottom: 0; }
.md-body :deep(tbody tr:nth-child(even) td) {
  background: color-mix(in srgb, var(--bg-sunken) 55%, transparent);
}
.md-body :deep(hr) { margin: 16px 0; border: 0; border-top: 1px dashed var(--border); }

/* 输入区样式已随 composer 拆到 AssistantComposer.vue */

/* ---------- 右：上下文 ---------- */
/* 面板本体已拆到 AssistantContextPanel.vue；这里只留抬头上的「上下文」开关。 */
.ctx-toggle { display: none; }
/* 记忆入口：宽屏在左栏底部，窄屏左栏变抽屉后挪到抬头，避免多一步开抽屉。 */
.memory-toggle { display: none; }

/* 宽屏侧栏收起：列宽归零并隐藏面板；窄屏仍走 sessionsOpen / ctxOpen 抽屉。 */
.sessions-collapse,
.ctx-collapse { display: none; }
@media (min-width: 901px) {
  /* 显式列位：左栏 display:none 后，Grid 自动流会把中间列/右栏顶到第 1 列，
     导致对话区被右栏盖住、收起按钮被遮挡。三块各自钉死在列上。 */
  .sessions-rail { grid-column: 1; }
  .desk-body { grid-column: 2; }
  .sessions-collapse { display: grid; }
  .desk.sessions-collapsed { --rail-left: 0px; }
  /* 不再 display:none：让列宽动画走完，面板再淡出并向左让位 */
  .desk.sessions-collapsed .sessions-rail {
    opacity: 0;
    transform: translateX(-10px);
    visibility: hidden;
    pointer-events: none;
    transition:
      opacity .2s ease,
      transform .3s cubic-bezier(.16, 1, .3, 1),
      visibility 0s .2s;
  }
}
@media (min-width: 1361px) {
  .ctx-slot {
    grid-column: 3;
    min-width: 0;
    overflow: hidden;
    visibility: visible;
    transition:
      opacity .22s ease,
      transform .3s cubic-bezier(.16, 1, .3, 1),
      visibility 0s;
  }
  .ctx-collapse { display: grid; }
  .desk.ctx-collapsed { --rail-right: 0px; }
  .desk.ctx-collapsed .ctx-slot {
    opacity: 0;
    transform: translateX(10px);
    visibility: hidden;
    pointer-events: none;
    transition:
      opacity .2s ease,
      transform .3s cubic-bezier(.16, 1, .3, 1),
      visibility 0s .2s;
  }
}

/* ---------- 响应式 ---------- */
/* 1360 以下右栏收成抽屉（保留对话宽度），但抽屉从顶栏下沿开始，
   顶栏（面包屑 / 主题开关）始终可见可点。 */
@media (max-width: 1360px) {
  .desk {
    --rail-left: 220px;
    --rail-right: 0px;
    grid-template-columns: var(--rail-left) minmax(0, 1fr);
  }
  .ctx-toggle { display: inline-flex; }
  .ctx-backdrop { z-index: 55; }
  /* 抽屉盖住页面抬头右侧时把那排信息收起，避免露出半截文字。 */
  .desk-body.ctx-open .chat-top-meta { visibility: hidden; }
}
/* 超宽屏：会话栏与上下文栏一起加宽，避免中间正文被拉成长条、两侧挤成细缝 */
@media (min-width: 1800px) {
  .desk { --rail-left: 264px; --rail-right: 360px; }

}
@media (min-width: 2400px) {
  .desk { --rail-left: 300px; --rail-right: 420px; }
}
@media (min-width: 1361px) {
  .ctx-backdrop { display: none; }
}
@media (max-width: 900px) {
  .desk { grid-template-columns: minmax(0, 1fr); }
  .sessions-rail {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
    z-index: 60;
    width: 280px;
    transform: translateX(-100%);
    transition: transform 0.22s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: var(--shadow-md);
  }
  .sessions-rail.open { transform: none; }
  .sessions-toggle { display: grid; }
  .memory-toggle { display: inline-flex; }
  .sessions-backdrop { z-index: 55; }
}
@media (min-width: 901px) {
  .sessions-backdrop { display: none; }
  /* 宽屏左栏常驻，书名已在左栏；抬头只留「助手 + 会话名」，避免书名出现两次 */
  .chat-top .chat-book,
  .chat-top .chat-slash { display: none; }
}
@media (max-width: 880px) {
  /* 窄屏不锁高度：横向导航 + 导航条都在文档流里，锁死会挤掉对话区 */
  .asst-root { height: auto; min-height: 0; }
  .desk { flex: none; height: calc(100dvh - 230px); min-height: 380px; border-radius: 0; }
  .chat-card .stream { padding: 18px 14px; }
  .chat-top-meta .tag { display: none; }
  .stream-prompts { grid-template-columns: 1fr; }
  /* 窄屏顶栏不吸顶，抽屉占满整高 */
  .rail-backdrop,
  .desk-rail,
  .sessions-rail { top: 0; }
}

/* ================================================================
   质感层：对话页专属的「暗色工作台」与细节打磨
   ----------------------------------------------------------------
   不覆盖 token，也不自建明暗状态；只在全局 [data-theme="ink"]
   生效时叠加氛围背景。明暗完全由 tokens.css 决定，组件零改动。
   ================================================================ */
/* 暗色氛围只在**全局 token 真正是 ink** 时叠加。
   页面不再自建 surface 状态：那种写法一旦和 <html data-theme> 不同步，
   就会出现「浅色 token + 深色桌面 + 暗字」的不可读混搭。 */
:global(html[data-theme="ink"]) .asst-root .desk {
  background:
    radial-gradient(1000px 460px at 18% -10%, rgba(224, 101, 74, 0.16), transparent 62%),
    radial-gradient(820px 420px at 108% 4%, rgba(120, 145, 170, 0.10), transparent 58%),
    #101013;
}
:global(html[data-theme="ink"]) .asst-root .sessions-rail {
  background: transparent;
}
:global(html[data-theme="ink"]) .asst-root .ctx-panel {
  background: transparent;
}
:global(html[data-theme="ink"]) .asst-root .chat-top {
  background: transparent;
}
:global(html[data-theme="ink"]) .asst-root .rail-backdrop {
  background: rgba(0, 0, 0, 0.55);
}

/* 无论明暗都生效的细节：去掉外层大卡片，让对话更像一块完整工作面 */
.asst-root .desk {
  border: 0;
  border-radius: 0;
  box-shadow: none;
  background: transparent;
}
.asst-root .sessions-rail {
  background: transparent;
}
.asst-root .sr-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.asst-root .sr-kicker {
  display: flex;
  align-items: center;
  gap: 7px;
}
.asst-root .sr-mark {
  width: 22px;
  height: 22px;
  border-radius: 7px;
  display: grid;
  place-items: center;
  font-family: var(--font-display);
  font-size: var(--fs-2xs);
  color: var(--accent-fg);
  background: linear-gradient(145deg, var(--accent), var(--accent-hover));
  box-shadow: 0 4px 12px rgba(224, 101, 74, 0.28);
}
.asst-root .chat-top { height: 50px; }
.asst-root .md-body { font-size: var(--fs-lg); line-height: 1.92; }
.asst-root .md-body p { margin: 9px 0; }
.asst-root .chat-card .stream::-webkit-scrollbar,
.asst-root .session-list::-webkit-scrollbar,
.asst-root .ctx-panel::-webkit-scrollbar {
  width: 9px;
}
.asst-root .chat-card .stream::-webkit-scrollbar-thumb,
.asst-root .session-list::-webkit-scrollbar-thumb,
.asst-root .ctx-panel::-webkit-scrollbar-thumb {
  border: 2px solid transparent;
  border-radius: 9px;
  background: var(--border-strong);
  background-clip: content-box;
}
.asst-root .chat-card .stream::-webkit-scrollbar-thumb:hover,
.asst-root .session-list::-webkit-scrollbar-thumb:hover,
.asst-root .ctx-panel::-webkit-scrollbar-thumb:hover {
  background: var(--fg-faint);
  background-clip: content-box;
}

/* 桌面端侧栏透明；一旦变成抽屉，必须有实底，否则会透出背后的对话。 */
@media (max-width: 900px) {
  .asst-root .desk .sessions-rail {
    background: var(--bg-elev);
  }
}
@media (max-width: 1360px) {
  .asst-root .desk .ctx-panel {
    background: var(--bg-elev);
  }
}
/* 协作模式：自由 / 流程 + AI 接管。 */
.assistant-modes {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 2px 6px;
  border-top: 1px solid var(--border);
  background: linear-gradient(180deg, color-mix(in srgb, var(--bg-elev) 55%, transparent), transparent);
}
.mode-switch {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
}
.mode-option {
  border: 0;
  background: transparent;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  padding: 4px 12px;
  border-radius: var(--radius-full);
  cursor: pointer;
  transition: background 0.14s ease, color 0.14s ease;
}
.mode-option:hover { color: var(--fg); }
.mode-option.active {
  background: var(--accent-soft);
  color: var(--accent-ink);
  box-shadow: inset 0 0 0 1px var(--accent-line);
  transform: translateY(-1px);
}
.mode-hint {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.auto-pilot {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  padding: 4px 7px;
  border: 1px solid transparent;
  border-radius: var(--radius-full);
  transition: color 0.16s ease, background 0.16s ease, border-color 0.16s ease;
}
.auto-pilot:hover,
.auto-pilot:has(input:checked) {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.auto-pilot input { accent-color: var(--accent-ink); }
.role-chat-btn {
  flex: none;
  padding: 4px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.14s ease, border-color 0.14s ease, background 0.14s ease;
}
.role-chat-btn:hover {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.role-chat-btn:disabled { opacity: 0.5; cursor: not-allowed; }
@media (max-width: 640px) {
  .mode-hint { display: none; }
}
.notice.interrupted {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.notice.interrupted .link-btn {
  margin-left: auto;
  flex: none;
  color: var(--warn);
  font-size: var(--fs-xs);
}
.tool-off-notice {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: baseline;
  margin: 8px 0;
  padding: 8px 11px;
  font-size: var(--fs-xs);
  line-height: 1.65;
}
.tool-off-notice strong {
  color: var(--warn);
  white-space: nowrap;
}
.feedback-history { font-size: var(--fs-sm); }
.feedback-history p { color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
@media (prefers-reduced-motion: reduce) {
  .turn,
  .cards > .cards-hint,
  .cards > :is(.gen-card, .card-pending),
  .stream-prompts .prompt-card {
    animation: none;
  }
  .prompt-card,
  .cards > .cards-hint,
  .cards > :is(.gen-card, .card-pending),
  .mode-option,
  .auto-pilot {
    transition: none;
  }
  .desk,
  .sessions-rail,
  .ctx-slot,
  .session-item,
  .session-item::before {
    transition: none;
  }
}
.asst-root { height: calc(100dvh - 58px); min-height: 350px; }
.asst-root .desk { overflow: clip; }
.asst-root .desk { height: 100%; min-height: 0; background: var(--bg-elev); }
.asst-root .sessions-rail { background: var(--bg); border-right: 1px solid var(--border); }
.asst-root .chat-top { border-bottom: 1px solid var(--border); padding-inline: 20px; }
.asst-root .new-chat { border-radius: 6px; box-shadow: none; }
.asst-root .stream-empty { max-width: 600px; margin: auto; padding: clamp(12px, 6dvh, 88px) 16px 12px; }
.asst-root .stream-empty h2 { font: bold 26px/1.5 var(--font-serif); letter-spacing: 0; }
.asst-root .stream-prompts { display: flex; flex-wrap: wrap; gap: 8px; width: 100%; margin: 20px auto; justify-content: center; }
.asst-root .chat-top .icon-btn { border: 0; cursor: pointer; background: transparent; color: var(--fg-muted); border-radius: 5px; padding: 7px; }
.asst-root .chat-top .icon-btn:hover { background: var(--bg-sunken); }
.asst-root .draft-choice { align-self: center; font-size: 13px; padding: 8px 12px; color: var(--fg-muted); }
.asst-root .sessions-rail:not(.open), .asst-root .ctx-slot:not(.open) { box-shadow: none; }
.asst-root .chat-row { position: relative; }
.asst-root .chat-row > .writing-progress { align-content: start; }
@media (max-width: 900px) {
  .asst-root .chat-row > .writing-progress { position: absolute; display: grid; top: 0; right: 0; z-index: 4; box-shadow: var(--shadow-md); }
}
.asst-root .prompt-card { flex: 1 1 148px; flex-direction: row; display: flex; align-items: center; justify-content: space-between; min-height: 44px; padding: 12px; border-radius: 6px; background: transparent; box-shadow: none; color: var(--fg-muted); border: 1px solid var(--border); }
.asst-root .prompt-card b { font-weight: 500; font-size: 14px; }
.asst-root .prompt-card:hover { background: var(--bg); border-color: var(--accent-line); }
.asst-root .assistant-modes { width: min(100%, 840px); padding: 8px 16px; margin: auto auto 0; background: none; border: 0; }
.asst-root .mode-switch, .asst-root .mode-option, .asst-root .auto-pilot, .asst-root .role-chat-btn { border-radius: 5px; }
.asst-root .mode-option, .asst-root .auto-pilot, .asst-root .role-chat-btn { font-size: 12px; }
@media(max-width: 640px) {
  .asst-root .chat-top { padding-inline: 8px; gap: 4px; }
  .asst-root .stream-empty { padding: 4vh 0 20px; }
  .asst-root .stream-empty h2 { font-size: 21px; }
  .asst-root .stream-prompts { gap: 6px; margin: 15px auto; }
  .asst-root .assistant-modes { gap: 5px; padding-inline: 10px; }
}

/* 会话、讨论和正文共用同一行宽，视线从回答自然落回输入框。 */
.asst-root .chat-card { position: relative; }
.asst-root .session-filter { display: flex; align-items: center; gap: 8px; margin: 8px 12px; background: var(--bg-elev); border: 1px solid var(--border); color: var(--fg-muted); padding: 7px 9px; border-radius: 6px; }
.session-filter input { min-width: 0; width: 100%; background: none; border: 0; outline: none; color: var(--fg); }
.session-filter:focus-within { border-color: var(--accent); }
.asst-root .sr-group, .no-session { display: flex; align-items: center; gap: 6px; letter-spacing: 0; font-size: 12px; color: var(--fg-muted); margin: 8px 0; }
.no-session { justify-content: center; }
.asst-root .session-title { font-family: var(--font-sans); font-size: 13px; }
.asst-root .session-preview { font-size: 12px; }
.asst-root .session-time { font-size: 11px; }
.asst-root .session-row, .asst-root .session-preview { width: 100%; }
.asst-root .session-pick { overflow: hidden; }
.asst-root .model-chip { padding: 5px 8px; border-radius: 5px; font-size: 12px; }
.model-chip span { max-width: 190px; overflow: hidden; text-overflow: ellipsis; }
.asst-root .opening-label { display: flex; align-items: center; gap: 8px; color: var(--accent); font-size: 14px; overflow-wrap: anywhere; }
.asst-root .opening-excerpt { margin: 18px 0 0; padding: 0 0 0 18px; text-align: left; border-left: 2px solid var(--accent-line); color: var(--fg-muted); font: 16px/1.88 var(--font-serif); overflow-wrap: anywhere; }
.opening-excerpt cite { margin-top: 6px; display: block; color: var(--fg-faint); font: 12px var(--font-sans); }
.asst-root .opening-note { font-size: 14px; color: var(--fg-muted); }
.asst-root .chat-card .stream > .turn + .turn { margin-top: 16px; }
.asst-root .chat-card .stream > .assistant + .user { margin-top: 32px; }
.asst-root .bubble.user { color: var(--fg); background: var(--accent-soft); border-radius: 8px 8px 2px 8px; padding: 10px 15px; font-size: 15px; overflow-wrap: anywhere; }
.asst-root .msg-head { color: var(--accent); }
.asst-root .msg-name { color: var(--fg); font-weight: 600; font-size: 14px; letter-spacing: 0; }
.restored, .message-actions, .message-actions button, .reply-details summary, .discuss-only { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; }
.restored, .message-actions, .reply-details, .discussion-scope { color: var(--fg-muted); }
.message-actions button, .jump-latest { cursor: pointer; color: inherit; border: none; background: transparent; border-radius: 5px; padding: 6px; font: inherit; }
.message-actions { flex-wrap: wrap; }
.message-actions button:hover, .message-actions button:focus-visible { color: var(--accent); background: var(--bg-sunken); }
.transfer, .transfer label { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; }
.transfer { margin: 8px 0; padding: 14px; border: 1px solid var(--accent-line); border-radius: 8px; background: var(--bg-elev); font-size: 13px; }
.transfer .input { width: 100%; min-width: 0; font-size: 14px; line-height: 1.6; }
.transfer > div { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.transfer span { font-size: 12px; margin-right: auto; color: var(--fg-muted); }
.transfer span[role="alert"] { color: var(--danger); }
.asst-root .md-body { margin: 0; line-height: 1.88; overflow-wrap: anywhere; font-family: var(--font-sans); font-size: 15px; }
.asst-root .md-body :deep(p:first-child) { margin-top: 0; }
.asst-root .md-body :deep(blockquote) { font: 16px/1.9 var(--font-serif); overflow-wrap: anywhere; }
.reply-details { font-size: 12px; }
.reply-details summary { cursor: pointer; }
.reply-details[open] summary svg { transform: rotate(90deg); }
.autonomy-note { display: flex; align-items: center; gap: 8px; margin: 8px 0 12px; padding: 9px 12px; border: 1px solid color-mix(in srgb, var(--accent) 28%, var(--border)); border-radius: 10px; color: var(--fg-muted); font-size: 12px; background: color-mix(in srgb, var(--accent-soft) 42%, transparent); }
.autonomy-dot { width: 7px; height: 7px; flex: 0 0 auto; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent) 14%, transparent); }
.reply-meta { display: flex; flex-wrap: wrap; gap: 10px; padding-top: 6px; }
.asst-root .plan-card { background: transparent; margin: 6px 0; padding: 8px 0; border: 0; border-top: 1px solid var(--border); border-radius: 0; }
.plan-card summary { cursor: pointer; }
.asst-root .plan-card[open] .plan-title { color: var(--accent); }
.asst-root .discuss-only { color: var(--accent); font-size: 13px; font-weight: 600; }
.discussion-scope { font-size: 12px; }
.start-discussion { cursor: pointer; border: 0; background: transparent; color: var(--fg-muted); display: inline-flex; align-items: center; gap: 4px; font-size: 12px; padding: 6px; }
.start-discussion:hover { color: var(--accent); }
.pending-title { flex: 1 1 120px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.exit-discussion, .asst-root .role-chat-btn { margin-left: auto; }
@media(max-width: 380px) {
  .transfer > div { justify-content: flex-end; }
  .transfer span { width: 100%; }
  .asst-root .mode-option, .asst-root .role-chat-btn { padding-inline: 6px; }
  .asst-root .auto-pilot, .start-discussion { padding-inline: 2px; }
  .asst-root .auto-pilot input { margin: 0; }
  .start-discussion svg { display: none; }
}
.asst-root .draft-choice { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; width: min(808px, 96%); background: var(--accent-soft); border-radius: 6px; }
.jump-latest { position: absolute; right: 18px; bottom: 10px; display: grid; place-items: center; min-width: 36px; min-height: 36px; color: var(--fg); background: var(--bg-elev); border: 1px solid var(--border); box-shadow: var(--shadow-sm); z-index: 2; }
@media(hover:hover) {
  .msg-entry.user:not(:hover,:focus-within) .message-actions { opacity: 0; }
}
@media(prefers-reduced-motion:no-preference) {
  .message-actions, .message-actions button { transition: opacity .14s, color .14s, background .14s; }
  .responding { animation: spin-reply .9s linear infinite; }
}
@keyframes spin-reply { to { transform: rotate(360deg); } }
@media(max-width: 900px) {
  .asst-root .chat-top .chat-mode, .asst-root .chat-top .chat-slash { display: none; }
  .asst-root .chat-top .chat-book { font-size: 15px; }
}
@media(max-width: 640px) {
  .asst-root .model-chip span { display: none; }
  .asst-root .model-chip { padding: 8px; border: 0; }
  .asst-root .bubble.user { max-width: 93%; }
  .asst-root .opening-excerpt { font-size: 15px; }
  .asst-root .chat-card .stream { scrollbar-gutter: auto; }
  .asst-root .stream-prompts .prompt-card { flex-basis: 100%; }
  .message-actions button { min-height: 32px; }
  .jump-latest { right: 10px; }
  .asst-root .session-title { font-size: 14px; }
  .asst-root .discussion-scope { display: none; }
}
</style>
