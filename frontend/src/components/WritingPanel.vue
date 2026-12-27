<script setup lang="ts">
/**
 * 写作面板（右侧抽屉）。
 *
 * ## 为什么要有它
 *
 * 此前「调动生成」的卡片点确认后，正文是在助手的同步接口里写完才回来的：
 * 聊天流里既看不到写作过程，生成结果又和对话混在一起。这里把**写作**从
 * **对话**里拆出来：聊天只留一张卡片，真正的正文在独立面板里流式生成、
 * 逐段查看、就地修改。
 *
 * ## 数据从哪来
 *
 * - 正文 / 段列表：`GET /generations/{project_id}`（真实落库的段）
 * - 设定 / 剧情：`GET /projects/{id}` 的 plot_bible 与 outline
 * - 世界线：`GET /projects/{id}/timeline`（引擎存档的节点，只读）
 * - 图谱：`GET /projects/{id}/kg`（只读概览）
 *
 * 面板不编造任何内容：接口取不到就显示可读错误，不画空白占位。
 *
 * ## 修改正文后的级联
 *
 * 保存走 `PATCH /generations/{project_id}/{id}`：后端会重算剧情总结、
 * 重建摘要树与图谱、把 v3 批抽重新入队。面板只如实展示 `cascade` 的
 * 执行结果（成功项 / 失败原因），失败也不掩盖「正文已保存」这个事实。
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import DraftEditor from "@/components/DraftEditor.vue";
import DecisionTrace from "@/components/DecisionTrace.vue";
import EditImpact from "@/components/EditImpact.vue";
import EditReview from "@/components/EditReview.vue";
import LoadingState from "@/components/LoadingState.vue";
import WritingPackGuide from "@/components/WritingPackGuide.vue";
import ThinkingQuickSelect from "@/components/ThinkingQuickSelect.vue";
import { api, planGateStatus, WritingCancelled } from "@/api/client";
import { consentForCurrentPage } from "@/utils/ensembleConsent";
import { deslopLine } from "@/utils/manuscriptReview";
import type { DeslopMode } from "@/api/types";
import ChapterLedger from "./ChapterLedger.vue";
import type { PlanGateStatus } from "@/api/client";
import { errorText as textOf } from "@/utils/errors";
import { kgNodeLabel as kgNodeLabelOf } from "@/utils/kgNode";
import {
  narrativeRuntimeRepairInstruction,
  narrativeRuntimeReview,
} from "@/utils/narrativeRuntimeReview";
import type {
  GeneratePlan,
  GenerationMaterialFootnote,
  GenerationOut,
  GenerationEditCascade,
  Graph,
  PlotBible,
  PlotTimelineState,
  ProjectOut,
  StoryGraphNode,
  StoryGraphResponse,
} from "@/api/types";
import type { TheatreRecord } from "@/api/theatre";

const props = withDefaults(
  defineProps<{
    projectId: number;
    /** 抽屉是否可见。关闭只是隐藏，不中断正在跑的生成。 */
    open?: boolean;
    /** 打开时定位到哪一段；null = 最新一段。 */
    initialSegmentNo?: number | null;
    /** B18：从文游「送入正文」带过来的回合 id（预填 theatreRoundId）。 */
    initialTheatreRound?: number | null;
    /** view = 只看；continue = 打开后立即续写；regenerate = 立即重生成定位段。 */
    mode?: "view" | "continue" | "regenerate";
    /** 单调递增：同一面板再次从卡片打开时用它触发新一轮生成。 */
    runKey?: number;
    instruction?: string;
    expectedChapter?: number | null;
    resumeRunId?: number | null;
  }>(),
  {
    open: true,
    initialSegmentNo: null,
    initialTheatreRound: null,
    mode: "view",
    runKey: 0,
    instruction: "",
    expectedChapter: null,
    resumeRunId: null,
  },
);

const emit = defineEmits<{
  (e: "close"): void;
  /** 正文 / 摘要 / 图谱可能已变化，调用方应刷新段数与工序链。 */
  (e: "updated"): void;
  (e: "generated", payload: { id: number; text_version?: string; segment_no: number; chars: number }): void;
  (e: "failed", message: string): void;
  /** 生成进度（聊天卡片画进度条用）：已收到字数 / 已等待秒数 / 目标字数 / 思考字数。 */
  (e: "progress", payload: {
    chars: number;
    seconds: number;
    target: number;
    reasoning: number;
    /** 作者 Agent 当前阶段（旧后端不发 stage 时为 undefined）。 */
    stage?: string;
    /** 当前阶段的人话标签，如「模型思考」。 */
    stageLabel?: string;
    /** 真实进度 0–100（优先用服务端给的 percent）。 */
    percent: number;
  }): void;
}>();

type TabKey = "text" | "draft" | "setting" | "plot" | "timeline" | "story-graph" | "kg" | "context";

const router = useRouter();

const TAB_LABELS: { key: TabKey; label: string }[] = [
  { key: "text", label: "正文" },
  { key: "draft", label: "我来写" },
  { key: "setting", label: "设定" },
  { key: "plot", label: "剧情" },
  { key: "timeline", label: "世界线" },
  { key: "story-graph", label: "故事图" },
  { key: "kg", label: "图谱" },
  { key: "context", label: "上下文" },
];

// ==================================================================
// 基础数据
// ==================================================================

const project = ref<ProjectOut | null>(null);
const segments = ref<GenerationOut[]>([]);
const loading = ref(true);
const loadError = ref("");

const tab = ref<TabKey>("text");

const currentSegmentNo = ref<number | null>(null);
const draftText = ref("");
const savedText = ref("");

const saving = ref(false);
const saveNote = ref("");
const saveError = ref("");

const generating = ref(false);
const genMode = ref<"continue" | "regenerate" | null>(null);

/** 伏笔节奏开关：off=不注入 / auto=按规划器现算 / manual=按台账作者设置。 */
type ForeshadowMode = "auto" | "manual" | "off";
const FORESHADOW_MODE_KEY = "writer.foreshadowMode";
//: 快速模式偏好：跳过文风/声纹等模型重写，只保留并段/字数/引号/闸门守卫。
const FAST_MODE_KEY = "writer.fastMode";
const foreshadowMode = ref<ForeshadowMode>(
  (() => {
    const saved = localStorage.getItem(FORESHADOW_MODE_KEY);
    return saved === "off" || saved === "manual" || saved === "auto" ? saved : "auto";
  })(),
);
function saveForeshadowMode(): void {
  localStorage.setItem(FORESHADOW_MODE_KEY, foreshadowMode.value);
}
/** 快速模式：默认关闭（普通模式质量更高）；勾选后只对「续写下一段」生效。 */
const fastMode = ref(localStorage.getItem(FAST_MODE_KEY) === "1");
function saveFastMode(): void {
  localStorage.setItem(FAST_MODE_KEY, fastMode.value ? "1" : "0");
}
const theatrePickerOpen = ref(false);
const theatreLoading = ref(false);
const theatreLoaded = ref(false);
const theatreBefore = ref<number | null>(null);
const theatreError = ref("");
const theatreRecords = ref<TheatreRecord[]>([]);
const theatreRoundId = ref("");
const selectedTheatreRound = computed(() =>
  theatreRecords.value.find((record) => record.id === Number(theatreRoundId.value)) ?? null,
);
async function toggleTheatrePicker(): Promise<void> {
  theatrePickerOpen.value = !theatrePickerOpen.value;
  if (!theatrePickerOpen.value || theatreLoaded.value || theatreLoading.value) return;
  theatreLoading.value = true;
  theatreError.value = "";
  try {
    const lobby = await api.theatre(props.projectId);
    theatreRecords.value = lobby.history;
    theatreBefore.value = lobby.before;
    theatreLoaded.value = true;
  } catch (err) {
    theatreError.value = textOf(err);
  } finally {
    theatreLoading.value = false;
  }
}
async function loadEarlierTheatre(): Promise<void> {
  if (!theatreBefore.value || theatreLoading.value) return;
  theatreLoading.value = true;
  theatreError.value = "";
  try {
    const lobby = await api.theatre(props.projectId, theatreBefore.value);
    const known = new Set(theatreRecords.value.map((record) => record.id));
    theatreRecords.value.push(...lobby.history.filter((record) => !known.has(record.id)));
    theatreBefore.value = lobby.before;
  } catch (err) {
    theatreError.value = textOf(err);
  } finally {
    theatreLoading.value = false;
  }
}
const streamText = ref("");
/** 模型思考增量：chars 用于解释「为什么还没出字」，text 供作者查看内容。 */
const reasoningChars = ref(0);
const reasoningText = ref("");

// ---- 装配上下文（只读预览） ------------------------------------------
const contextLoading = ref(false);
const contextError = ref("");
const contextPlan = ref<GeneratePlan | null>(null);

// ---- 作者 Agent 轨迹 -------------------------------------------------
// 后端在生成流的五个节点各发一次 `stage`：装配上下文 / 等待首字 / 模型思考 /
// 流式撰写 / 重算摘要与图谱。这里把它们排成一条可读的执行轨迹，替代旧版
// 「只有一个思考字数」的干等展示；每步都记真实起止时刻，耗时不编造。
type AgentStageKey = "prepare" | "model" | "thinking" | "writing" | "post";

interface AgentStep {
  key: AgentStageKey;
  label: string;
  detail: string;
  state: "idle" | "active" | "done" | "error";
  startedAt: number | null;
  endedAt: number | null;
}

const AGENT_STAGE_ORDER: AgentStageKey[] = [
  "prepare",
  "model",
  "thinking",
  "writing",
  "post",
];

const AGENT_STAGE_LABELS: Record<AgentStageKey, string> = {
  prepare: "装配上下文",
  model: "等待模型首字",
  thinking: "模型思考",
  writing: "流式撰写",
  post: "重算摘要与图谱",
};

const agentSteps = ref<AgentStep[]>([]);
const agentStage = ref<AgentStageKey | null>(null);
/** 服务端在阶段事件里给的百分比；旧后端不带时为 0，前端按阶段兜底。 */
const serverPercent = ref(0);

const agentHeadline = computed(() => {
  const active = agentSteps.value.find((step) => step.state === "active");
  if (active) return active.label;
  return generating.value ? "准备中" : "已完成";
});

function resetAgentSteps(): void {
  agentSteps.value = AGENT_STAGE_ORDER.map((key) => ({
    key,
    label: AGENT_STAGE_LABELS[key],
    detail: "",
    state: "idle",
    startedAt: null,
    endedAt: null,
  }));
  agentStage.value = null;
}

/** 收到一个阶段事件：之前的阶段收尾，本阶段开始计时。 */
function applyAgentStage(stage: string, label: string, percent?: number): void {
  if (typeof percent === "number" && Number.isFinite(percent)) {
    serverPercent.value = Math.max(serverPercent.value, Math.min(99, percent));
  }
  const key = (stage === "ensemble" ? "prepare" : stage) as AgentStageKey;
  const idx = AGENT_STAGE_ORDER.indexOf(key);
  if (idx < 0) return;
  if (!agentSteps.value.length) resetAgentSteps();
  const now = Date.now();
  agentSteps.value = agentSteps.value.map((step, i) => {
    if (i < idx) {
      if (step.state === "active") return { ...step, state: "done", endedAt: now };
      if (step.state === "idle") {
        return { ...step, state: "done", endedAt: now, detail: step.detail || "已跳过" };
      }
      return step;
    }
    if (i > idx) return step;
    if (step.state === "active") return { ...step, label: label || step.label };
    return {
      ...step,
      label: label || step.label,
      state: "active",
      startedAt: now,
      endedAt: null,
    };
  });
  agentStage.value = key;
  emitProgress();
}

/** 流结束（成功 / 失败）：收尾仍在进行中的那一步，不伪造未执行的步骤。 */
function finishAgentSteps(failed: boolean, note: string): void {
  const now = Date.now();
  agentSteps.value = agentSteps.value.map((step) => {
    if (step.state !== "active") return step;
    return {
      ...step,
      state: failed ? "error" : "done",
      endedAt: now,
      detail: step.detail || note,
    };
  });
  if (!failed) agentStage.value = null;
  if (!failed) serverPercent.value = 100;
  emitProgress();
}

/** 单步耗时：进行中的用本地时钟实时长，已结束的用真实起止差。 */
function stepSeconds(step: AgentStep): string {
  if (step.startedAt === null) return "";
  const end = step.endedAt ?? (generating.value ? genNow.value : step.startedAt);
  return `${Math.max(0, Math.round((end - step.startedAt) / 1000))}s`;
}

const genNote = ref("");
const genError = ref("");
/** 生成被时间线闸门拒绝时的状态；非空即渲染一键动作。 */
const genFix = ref<PlanGateStatus | null>(null);
const genFixBusy = ref(false);
/** 记住失败的是「续写」还是「重生成」，重规划成功后重试同一个动作。 */
const lastGenAction = ref<"continue" | "regenerate">("continue");
const confirmRegen = ref(false);
const lastRunInstruction = ref("");
const runtimeRepairInstruction = ref("");
/** 本次生成开始时刻 / 每秒刷新，用于「已等待 N 秒」而不是看起来卡死。 */
const genStartedAt = ref<number | null>(null);
const genNow = ref(Date.now());
let genClock: number | null = null;
/** 取消当前流：关闭面板或点「停止等待」时 abort。 */
let genController: AbortController | null = null;

const genWaitSeconds = computed(() =>
  genStartedAt.value === null
    ? 0
    : Math.max(0, Math.round((genNow.value - genStartedAt.value) / 1000)),
);

/** 进度条分母：续写用项目目标字数，重生成用被重写段落的原字数。 */
const genTargetChars = computed(() => {
  if (genMode.value === "regenerate") {
    const old = (currentSegment.value?.text ?? "").length;
    if (old > 0) return old;
  }
  return Math.max(300, Number(project.value?.generation_length) || 3000);
});

/** 各阶段的服务端兜底百分比（后端未带 percent 时用）。 */
const AGENT_STAGE_BASE: Record<AgentStageKey, number> = {
  prepare: 3,
  model: 7,
  thinking: 10,
  writing: 14,
  post: 55,
};

/**
 * 真实进度条：
 * - 有服务端 percent 就用它；
 * - 撰写阶段按「已收到字数 / 目标字数」在 14–54% 内推进；
 * - 后处理阶段很长，按当前步骤已耗时每分钟 +1%，封顶到 99%，等 done 再 100。
 * 不伪造未发生的步骤，也不会在正文没写完时先跑满。
 */
const genPercent = computed(() => {
  if (!generating.value) return 0;
  const stage = agentStage.value;
  const base = stage
    ? Math.max(serverPercent.value, AGENT_STAGE_BASE[stage])
    : serverPercent.value;
  if (stage === "writing") {
    const ratio =
      genTargetChars.value > 0 ? streamChars.value / genTargetChars.value : 0;
    return Math.min(54, Math.max(base, 14 + Math.round(40 * Math.min(1, ratio))));
  }
  if (stage === "post") {
    const active = agentSteps.value.find((step) => step.state === "active");
    const creep = active?.startedAt
      ? Math.min(8, Math.floor((genNow.value - active.startedAt) / 60000))
      : 0;
    return Math.min(99, base + creep);
  }
  return Math.min(99, base);
});

function emitProgress(): void {
  // 撰写阶段的步内细节就是实时字数：让轨迹与进度条读同一份数据。
  const writingStep = agentSteps.value.find((step) => step.key === "writing");
  if (writingStep && agentStage.value === "writing") {
    writingStep.detail = `${streamChars.value} 字`;
  }
  emit("progress", {
    chars: streamChars.value,
    seconds: genWaitSeconds.value,
    target: genTargetChars.value,
    reasoning: reasoningChars.value,
    stage: agentStage.value ?? undefined,
    stageLabel: agentHeadline.value,
    percent: genPercent.value,
  });
}

function startGenClock(): void {
  genStartedAt.value = Date.now();
  genNow.value = genStartedAt.value;
  emitProgress();
  if (genClock !== null) window.clearInterval(genClock);
  genClock = window.setInterval(() => {
    if (generating.value) {
      genNow.value = Date.now();
      emitProgress();
    }
  }, 1000);
}

function stopGenClock(): void {
  if (genClock !== null) {
    window.clearInterval(genClock);
    genClock = null;
  }
  genStartedAt.value = null;
}

/** 主动停止等待：连接断开后后端会在下一次 yield 时释放租约。 */
function cancelGeneration(): void {
  genController?.abort();
}

const timeline = ref<PlotTimelineState | null>(null);
const timelineLoading = ref(false);
const timelineError = ref("");
const timelinePlanning = ref(false);
const timelinePlanNote = ref("");

const kg = ref<Graph | null>(null);
const kgLoading = ref(false);
const kgError = ref("");
const kgRebuilding = ref(false);
const kgRebuildConfirm = ref(false);
const kgRebuildNote = ref("");

const storyGraph = ref<StoryGraphResponse | null>(null);
const storyGraphLoading = ref(false);
const storyGraphError = ref("");
const storyGraphFocus = ref<string | null>(null);
/**
 * 图谱来源：默认只看**生成正文**这一侧。
 * `/kg` 不带 source 时会把参考语料图谱一起并进来（几千个节点），
 * 看起来就像「抽的是原语料」；写作面板默认不应展示那份。
 */
const kgSource = ref<"generated" | "all">("generated");

const currentSegment = computed(
  () => segments.value.find((s) => s.segment_no === currentSegmentNo.value) ?? null,
);
const currentRuntimeReview = computed(() =>
  narrativeRuntimeReview(currentSegment.value?.quality?.narrative_runtime),
);
/** 草稿默认写「当前段」；还没有正文时写第 1 段，有正文时续下一段。 */
const draftSegmentNo = computed(() => {
  if (currentSegmentNo.value !== null) return currentSegmentNo.value;
  if (segments.value.length) {
    return Math.max(...segments.value.map((s) => s.segment_no)) + 1;
  }
  return 1;
});
const dirty = computed(() => draftText.value !== savedText.value);
const currentChars = computed(() => draftText.value.length);
const streamChars = computed(() => streamText.value.length);

// —— 章节素材脚注 ——
// 与工作台段落卡同源（`GenerationOut.materials`）：这段正文生成时真正拼进
// 提示词的具体素材。写作面板是作者真正读写正文的地方，脚注必须在这里也看得见。
const footnoteOpen = ref(false);
const footnoteItemOpen = ref<Record<number, boolean>>({});
function toggleFootnoteItem(id: number): void {
  footnoteItemOpen.value[id] = !footnoteItemOpen.value[id];
}
function footnoteYear(year: number | null): string {
  return year ? `${year} 年` : "年份未知";
}
function footnoteSource(item: GenerationMaterialFootnote): string {
  return [item.provider, item.category].filter(Boolean).join(" · ");
}
/** 跳到素材包页并按这条素材的标题筛选（与工作台同一入口）。 */
function openFootnoteMaterial(item: GenerationMaterialFootnote): void {
  void router.push({
    path: `/projects/${props.projectId}/materials`,
    query: item.title ? { q: item.title } : {},
  });
}

function isAbort(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

function segmentChars(seg: GenerationOut): number {
  return (seg.text ?? "").length;
}

function summaryText(summary: unknown): string {
  if (typeof summary === "string") return summary;
  if (summary && typeof summary === "object") {
    const text = (summary as Record<string, unknown>).text;
    if (typeof text === "string") return text;
    return JSON.stringify(summary);
  }
  return "";
}

// ==================================================================
// 读取
// ==================================================================

async function loadProject(): Promise<void> {
  project.value = await api.getProject(props.projectId);
}

async function loadSegments(): Promise<void> {
  const pid = props.projectId;
  const list = await api.listGenerations(pid);
  if (props.projectId !== pid) return;
  segments.value = [...list].sort((a, b) => a.segment_no - b.segment_no);
}

async function onLinkedApplied(errors: string[]): Promise<void> {
  const pid = props.projectId;
  invalidateKg();
  storyGraph.value = null;
  emit("updated");
  try {
    await loadSegments();
    if (props.projectId !== pid) return;
    saveNote.value = "已采纳后文修订，原稿已留存。";
    if (errors.length) saveError.value = errors.join("；");
  } catch (err) {
    if (props.projectId === pid) saveError.value = `修订已保存，重新读取失败：${textOf(err)}`;
  }
}

function selectSegment(no: number | null): void {
  const target =
    no !== null && segments.value.some((s) => s.segment_no === no)
      ? no
      : segments.value.length
        ? segments.value[segments.value.length - 1].segment_no
        : null;
  if (!generating.value && target !== currentSegmentNo.value) {
    genNote.value = "";
    genError.value = "";
    genFix.value = null;
  }
  currentSegmentNo.value = target;
  const seg = segments.value.find((s) => s.segment_no === target) ?? null;
  draftText.value = seg?.text ?? "";
  savedText.value = seg?.text ?? "";
  saveNote.value = "";
  saveError.value = "";
  confirmRegen.value = false;
  runtimeRepairInstruction.value = "";
  // 换段就收起脚注：上一段的展开状态套到新段上会让人以为「这段也展开了」。
  footnoteOpen.value = false;
  footnoteItemOpen.value = {};
}

/**
 * 文风引擎（去 AI 味）三态开关：关 / 只报告 / 自动改写。
 * L2：这是正文卡片上**唯一常驻的控件**；L1 只有一行文字；细节在质量报告折叠节里。
 */
const DESLOP_OPTIONS: { value: DeslopMode; label: string }[] = [
  { value: "off", label: "文风引擎：关" },
  { value: "report", label: "文风引擎：只报告" },
  { value: "rewrite", label: "文风引擎：自动改写" },
];
const deslopMode = ref<DeslopMode>("rewrite");
const deslopStatus = ref("");
const currentDeslopLine = computed(() => deslopLine(currentSegment.value?.quality));

async function loadDeslopMode(): Promise<void> {
  try {
    deslopMode.value = (await api.deslopMode(props.projectId)).mode;
  } catch {
    // 读不到开关不阻塞写作：保持默认值，状态行仍如实显示引擎留痕。
  }
}

async function changeDeslopMode(event: Event): Promise<void> {
  const next = (event.target as HTMLSelectElement).value as DeslopMode;
  const previous = deslopMode.value;
  deslopMode.value = next;
  deslopStatus.value = "";
  try {
    deslopMode.value = (await api.setDeslopMode(props.projectId, next)).mode;
  } catch (err) {
    deslopMode.value = previous;
    deslopStatus.value = `切换失败：${textOf(err)}`;
  }
}

/** 只拉一次文游大厅（B18 预填下拉要有记录，否则选择器是空的）。 */
async function loadTheatreOnce(): Promise<void> {
  if (theatreLoaded.value || theatreLoading.value) return;
  theatreLoading.value = true;
  theatreError.value = "";
  try {
    const lobby = await api.theatre(props.projectId);
    theatreRecords.value = lobby.history;
    theatreBefore.value = lobby.before;
    theatreLoaded.value = true;
  } catch (err) {
    theatreError.value = textOf(err);
  } finally {
    theatreLoading.value = false;
  }
}

async function bootstrap(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    await Promise.all([loadProject(), loadSegments(), loadDeslopMode()]);
    selectSegment(props.initialSegmentNo);
    if (props.initialTheatreRound) {
      theatreRoundId.value = String(props.initialTheatreRound);
      await loadTheatreOnce();
    }
  } catch (err) {
    loadError.value = `读取失败：${textOf(err)}`;
  } finally {
    loading.value = false;
  }
}

async function loadTimeline(): Promise<void> {
  if (timelineLoading.value) return;
  timelineLoading.value = true;
  timelineError.value = "";
  try {
    timeline.value = await api.getTimeline(props.projectId);
  } catch (err) {
    timelineError.value = `世界线读取失败：${textOf(err)}`;
  } finally {
    timelineLoading.value = false;
  }
}

async function loadKg(): Promise<void> {
  if (kgLoading.value) return;
  kgLoading.value = true;
  kgError.value = "";
  try {
    // source="all" 不是后端的合法来源值；「全部」= 不传 source。
    kg.value = await api.getKg(
      props.projectId,
      "all",
      kgSource.value === "generated" ? "generated" : undefined,
    );
  } catch (err) {
    kgError.value = `图谱读取失败：${textOf(err)}`;
  } finally {
    kgLoading.value = false;
  }
}

function openDecisionSegment(segment: number): void {
  if (dirty.value || generating.value || saving.value) return;
  if (!segments.value.some(s => s.segment_no === segment)) {
    storyGraphError.value = "正文列表已变化，请重新打开写作面板。";
    return;
  }
  selectSegment(segment);
  switchTab("text");
}

async function loadStoryGraph(): Promise<void> {
  if (storyGraphLoading.value) return;
  const projectId = props.projectId;
  storyGraphLoading.value = true;
  storyGraphError.value = "";
  try {
    const graph = await api.getStoryGraph(projectId, { limit: 240 });
    if (projectId !== props.projectId) return;
    storyGraph.value = graph;
    storyGraphFocus.value = null;
  } catch (err) {
    if (projectId === props.projectId) storyGraphError.value = `故事图读取失败：${textOf(err)}`;
  } finally {
    storyGraphLoading.value = false;
    if (projectId !== props.projectId && tab.value === "story-graph") void loadStoryGraph();
  }
}

/** 切换图谱来源：生成正文 / 全部（含参考语料）。 */
function switchKgSource(source: "generated" | "all"): void {
  if (kgSource.value === source) return;
  kgSource.value = source;
  kg.value = null;
  void loadKg();
}

/**
 * 读「下一次生成实际会发给模型的上下文」（只组装、不调模型）。
 *
 * 每次进入都重读：当前段一变，前情/世界线/检索都会变，缓存只会给出过期答案。
 */
async function loadContext(): Promise<void> {
  if (contextLoading.value) return;
  contextLoading.value = true;
  contextError.value = "";
  try {
    contextPlan.value = await api.generatePlan(props.projectId);
  } catch (err) {
    contextError.value = `上下文读取失败：${textOf(err)}`;
  } finally {
    contextLoading.value = false;
  }
}

function switchTab(key: TabKey): void {
  tab.value = key;
  if (key === "timeline" && timeline.value === null) void loadTimeline();
  if (key === "kg" && kg.value === null) void loadKg();
  if (key === "story-graph") void loadStoryGraph();
  if (key === "context") void loadContext();
}

/** 手写章节提交成功：重读段列表并定位到刚提交的那一段。 */
async function onDraftSubmitted(payload: { segment_no: number }): Promise<void> {
  await loadSegments();
  selectSegment(payload.segment_no);
  emit("updated");
}

/** 正文改了，图谱就可能变：丢掉旧快照，正停在图谱页时立刻重读。 */
function invalidateKg(): void {
  kg.value = null;
  if (tab.value === "kg") void loadKg();
}

/** 让模型把占位/不完整的世界线规划成真实剧情点。需要先有章纲。 */
async function planTimeline(): Promise<void> {
  if (timelinePlanning.value) return;
  timelinePlanning.value = true;
  timelineError.value = "";
  timelinePlanNote.value = "";
  try {
    const res = await api.planTimeline(props.projectId, true);
    timeline.value = res.timeline;
    timelinePlanNote.value = `已用模型规划 ${res.replaced} 个剧情点；人工追加的节点保留。`;
    emit("updated");
  } catch (err) {
    timelineError.value = `规划失败：${textOf(err)}`;
  } finally {
    timelinePlanning.value = false;
  }
}

const genFixLabel = computed(() => {
  if (genFix.value === "needs_planning") return "重新规划并重试";
  if (genFix.value === "needs_review") return "查看世界线";
  if (genFix.value === "plan_exhausted") return "去扩展章纲";
  return "";
});

/**
 * 时间线闸门的一键动作。
 *
 * - needs_planning：现场重规划，成功后**自动重试**刚才失败的那次生成；
 * - needs_review：切到世界线页，让人看见「预算用尽但退出条件未证实」；
 * - plan_exhausted：规划里的点写完了，去章纲页扩展故事范围。
 */
async function runGenFix(): Promise<void> {
  const fix = genFix.value;
  if (!fix || genFixBusy.value) return;
  if (fix === "needs_review") {
    switchTab("timeline");
    return;
  }
  if (fix === "plan_exhausted") {
    genFix.value = null;
    // 写作面板是 Teleport 到 body 的抽屉：只 push 路由的话，父页面被
    // keep-alive 停用后抽屉仍挂在 body 上，看起来就是「点了没反应」。
    // 先关面板再跳章纲页。
    emit("close");
    router.push(`/projects/${props.projectId}/outline`);
    return;
  }
  genFixBusy.value = true;
  try {
    await planTimeline();
    if (timelineError.value) {
      genError.value = timelineError.value;
      return;
    }
    genError.value = "";
    genFix.value = null;
    if (lastGenAction.value === "regenerate") await runRegenerate(lastRunInstruction.value);
    else await runContinue(lastRunInstruction.value);
  } finally {
    genFixBusy.value = false;
  }
}

/** 从已落库正文全量重建图谱（二次确认，避免误触覆盖现有图谱）。 */
async function rebuildKg(skipConfirm = false): Promise<void> {
  if (kgRebuilding.value) return;
  if (!skipConfirm && !kgRebuildConfirm.value) {
    kgRebuildConfirm.value = true;
    return;
  }
  kgRebuildConfirm.value = false;
  kgRebuilding.value = true;
  kgError.value = "";
  kgRebuildNote.value = "";
  try {
    const res = await api.buildKgFromGenerations(props.projectId);
    const segments = res.segments ?? res.replayed;
    const failed = res.failed?.length ?? 0;
    if (res.rebuilt === false) {
      kgError.value = `重建失败：${res.reason || "没拿到失败原因"}`;
    } else {
      kgRebuildNote.value =
        `已从正文重建图谱${segments != null ? `（${segments} 段）` : ""}` +
        (failed ? `，但有 ${failed} 段失败。` : "。");
      await loadKg();
      emit("updated");
    }
  } catch (err) {
    kgError.value = `重建失败：${textOf(err)}`;
  } finally {
    kgRebuilding.value = false;
  }
}

// ==================================================================
// 缺失项体检：助手先看缺什么，再把「补哪几项」交给用户勾选
// ==================================================================

type GapKind = "auto" | "jump" | "info";
type GapAutoAction =
  | "plan_timeline"
  | "rebuild_kg"
  | "sync_story_cards"
  | "import_foreshadows"
  | "import_foreshadows_kg";

interface GapItem {
  key: string;
  group: string;
  title: string;
  detail: string;
  /** auto = 面板内直接执行；jump = 去对应页面；info = 只提示、无自动动作。 */
  kind: GapKind;
  action?: GapAutoAction;
  path?: string;
  selected: boolean;
  disabled: boolean;
}

const gaps = ref<GapItem[]>([]);
const gapDialogOpen = ref(false);
const gapChecking = ref(false);
const gapRunning = ref(false);
const gapResults = ref<string[]>([]);
const gapSelectable = computed(
  () => gaps.value.filter((g) => g.selected && !g.disabled).length,
);

function gapStorageKey(): string {
  return `wp-gap-dismissed-${props.projectId}`;
}

/** 把一段体检结果按固定顺序落进列表；未勾选的 info 不显示复选框。 */
function pushGap(
  out: GapItem[],
  item: Omit<GapItem, "selected" | "disabled"> & { selected?: boolean },
): void {
  out.push({
    ...item,
    selected: item.selected ?? item.kind !== "info",
    disabled: item.kind === "info",
  });
}

/**
 * 全量体检：能查到的项目资产都查一遍，不只章纲/世界线/图谱。
 *
 * 判据只读真实数据；任何一个接口失败都按「未知」跳过该项，不制造假缺失。
 */
async function detectGaps(): Promise<GapItem[]> {
  gapChecking.value = true;
  try {
    const proj = project.value;
    const [t, k, cardsRes, foreRes, jobsRes, workerRes, scopeRes, bgRes, outlineRes] =
      await Promise.all([
        api.getTimeline(props.projectId).catch(() => null),
        // 体检只看生成正文这一侧：参考语料图谱不能用来判断「正文缺图谱」。
        api.getKg(props.projectId, "all", "generated").catch(() => null),
        api.listStoryCards(props.projectId).catch(() => null),
        api.listForeshadows(props.projectId).catch(() => null),
        api.listDistillJobs(props.projectId, 1).catch(() => null),
        api.kgV3WorkerStatus(props.projectId).catch(() => null),
        api.kgV3BookScope(props.projectId).catch(() => null),
        api.getBackground(props.projectId).catch(() => null),
        api.listChapterOutline(props.projectId).catch(() => null),
      ]);
    if (t) timeline.value = t;
    if (k && (kgSource.value === "generated" || !kg.value)) kg.value = k;

    const bible = proj?.plot_bible ?? null;
    const chars = bible?.characters ?? [];
    const relations = bible?.relationships ?? [];
    const conflicts = bible?.conflicts ?? [];
    const foreshadowing = bible?.foreshadowing ?? [];
    const projectPath = `/projects/${props.projectId}`;
    const outlinePath = `${projectPath}/outline`;
    const kgPath = `${projectPath}/kg`;
    const refs = proj?.reference_novel_ids ?? [];
    // 图谱有两套存储：旧版 kg_nodes/kg_edges 与 v3 kg_entities/kg_relations。
    // 正文关系边靠规则抽取（要求同句共现 + 关系词），前几章常常抽不出边；
    // v3 侧已有关联时不能据此判成「图谱缺关系边」。
    const v3Relations = scopeRes?.relations?.in_scope ?? 0;
    const v3Entities = scopeRes?.entities?.in_scope ?? 0;
    const hasV3Graph = v3Relations > 0 || v3Entities > 0;
    const out: GapItem[] = [];

    // ---------- 基础设定 ----------
    if (!proj?.genre) {
      pushGap(out, {
        key: "genre", group: "基础", title: "题材未定",
        detail: "项目没有题材，提示词无法注入题材约束。",
        kind: "jump", path: projectPath,
      });
    }
    if (!proj?.premise && !bible?.synopsis) {
      pushGap(out, {
        key: "premise", group: "基础", title: "故事梗概缺失",
        detail: "一句话设定和剧情梗概都为空；去项目页补一段核心故事。",
        kind: "jump", path: projectPath,
      });
    }
    if (refs.length && !proj?.style_narrative) {
      const job = jobsRes?.items?.[0];
      const running = job && (job.status === "pending" || job.status === "running");
      pushGap(out, {
        key: "style_narrative", group: "文风",
        title: running ? "文风档案提炼中" : "文风档案缺失",
        detail: running
          ? `已选 ${refs.length} 本参考书，提炼任务还在跑；完成前生成会被拦下。`
          : `已选 ${refs.length} 本参考书，但还没有文风档案；直接生成会被拦下。`,
        kind: "jump", path: projectPath,
      });
    }

    // ---------- 人物 ----------
    if (!chars.length) {
      pushGap(out, {
        key: "characters", group: "人物", title: "角色缺失",
        detail: "剧情圣经里没有任何角色，角色约束与关系图谱都无从生成。",
        kind: "jump", path: projectPath,
      });
    } else if (chars.length >= 2 && !relations.length) {
      pushGap(out, {
        key: "relationships", group: "人物", title: "人物关系缺失",
        detail: `已有 ${chars.length} 个角色，但关系清单为空。`,
        kind: "jump", path: projectPath,
      });
    }
    if (chars.length && cardsRes && !cardsRes.cards.length) {
      pushGap(out, {
        key: "story_cards", group: "人物", title: "角色设定卡未生成",
        detail: `剧情圣经有 ${chars.length} 个角色，但设定卡为空；可从圣经/图谱同步一次。`,
        kind: "auto", action: "sync_story_cards",
      });
    }

    // ---------- 世界观 ----------
    if (bgRes && !bgRes.background?.["一句话世界"]) {
      pushGap(out, {
        key: "background", group: "世界观", title: "世界背景缺失",
        detail: "一句话世界、硬规则、势力与地点都为空。",
        kind: "jump", path: projectPath,
      });
    }

    // ---------- 剧情 ----------
    if (!outlineEntries.value.length) {
      pushGap(out, {
        key: "outline", group: "剧情", title: "章纲缺失",
        detail: "世界线规划和按章生成都依赖章纲；先去写至少一章。",
        kind: "jump", path: outlinePath,
      });
    }
    if (!conflicts.length) {
      pushGap(out, {
        key: "conflicts", group: "剧情", title: "主线冲突缺失",
        detail: "剧情圣经的冲突清单为空，生成时缺少核心矛盾约束。",
        kind: "jump", path: projectPath,
      });
    }
    if (foreRes?.legacy?.length) {
      pushGap(out, {
        key: "foreshadow_legacy", group: "剧情", title: "旧伏笔未进台账",
        detail: `剧情圣经里有 ${foreRes.legacy.length} 条伏笔还没登记进台账。`,
        kind: "auto", action: "import_foreshadows",
      });
    } else if (foreRes?.kg?.importable?.length && !foreRes.entries.length) {
      pushGap(out, {
        key: "foreshadow_kg", group: "剧情", title: "图谱伏笔未登记",
        detail: `图谱里有 ${foreRes.kg.importable.length} 个未填坑，可一键登记进台账。`,
        kind: "auto", action: "import_foreshadows_kg",
      });
    }
    const missingOutline = outlineRes?.entries?.filter((e) => e.status === "missing").length ?? 0;
    if (missingOutline) {
      pushGap(out, {
        key: "chapter_outline_missing", group: "剧情",
        title: `已写章缺章纲（${missingOutline} 章）`,
        detail: "这些章已经写了正文却没有章纲，后续章节趋势会失真。",
        kind: "jump", path: outlinePath,
      });
    }
    if (foreshadowing.length === 0 && conflicts.length > 0 && !foreRes?.entries?.length) {
      pushGap(out, {
        key: "foreshadowing", group: "剧情", title: "伏笔缺失",
        detail: "剧情圣经没有伏笔，台账也为空；长线故事容易缺少可回收的钩子。",
        kind: "jump", path: projectPath,
      });
    }

    // ---------- 正文 ----------
    if (!segments.value.length) {
      pushGap(out, {
        key: "segments", group: "正文", title: "还没有正文",
        detail: "在「正文」标签点「续写下一段」开始写第一段。",
        kind: "info",
      });
    } else {
      const noSummary = segments.value.filter((s) => !summaryText(s.summary)).length;
      if (noSummary) {
        pushGap(out, {
          key: "summary_missing", group: "正文",
          title: `有 ${noSummary} 段缺剧情摘要`,
          detail: "摘要缺失会让后续续写接不上；保存该段正文可触发重算。",
          kind: "info",
        });
      }
    }

    // ---------- 派生数据 ----------
    if (outlineEntries.value.length && (!t || !t.exists || t.planning_incomplete)) {
      const stale = !!t?.exists;
      pushGap(out, {
        key: "timeline", group: "派生", title: stale ? "世界线尚未补全" : "世界线未规划",
        detail: stale
          ? "仍是占位节点；可让模型按现有章纲补全剧情点。"
          : "已有章纲，可以直接让模型规划主干剧情点。",
        kind: "auto", action: "plan_timeline",
      });
    }
    if (segments.value.length && k && !k.nodes.length && !k.edges.length && !hasV3Graph) {
      pushGap(out, {
        key: "kg", group: "派生", title: "图谱为空",
        detail: `已有 ${segments.value.length} 段正文，可从正文重建人物/关系/事件图谱。`,
        kind: "auto", action: "rebuild_kg",
      });
    } else if (segments.value.length >= 2 && k && k.nodes.length && !k.edges.length && !hasV3Graph) {
      pushGap(out, {
        key: "kg_edges", group: "派生", title: "图谱没有任何关系边",
        detail: `有 ${k.nodes.length} 个节点但 0 条边，多半是抽取不完整；可重建一次。`,
        kind: "auto", action: "rebuild_kg",
      });
    }
    const failedExtract =
      (workerRes?.summary?.failed ?? 0) + (workerRes?.summary?.stuck ?? 0);
    if (failedExtract > 0) {
      pushGap(out, {
        key: "kg_v3_failed", group: "派生",
        title: `图谱抽取有 ${failedExtract} 段失败/卡住`,
        detail: "去图谱页查看失败明细并重新排入；不处理会让后续一致性检查缺数据。",
        kind: "jump", path: kgPath,
      });
    }
    const job = jobsRes?.items?.[0];
    if (job && (job.status === "failed" || job.health === "stalled")) {
      pushGap(out, {
        key: "distill_failed", group: "文风", title: "上一次文风提炼未完成",
        detail: job.health_note || "提炼任务失败或疑似卡住；去项目页重试。",
        kind: "jump", path: projectPath,
      });
    }
    // 只有「接着参考书写」才需要原文边界；原创项目参考书只学写法，全书可见。
    if (
      refs.length &&
      proj?.continuation_novel_id &&
      !(proj?.reference_cutoffs?.length)
    ) {
      pushGap(out, {
        key: "reference_cutoffs", group: "文风", title: "参考书未设阅读边界",
        detail: "角色对话/续写会读到整本参考书，可能剧透；去项目页填写「故事进行到第几章」。",
        kind: "jump", path: projectPath,
      });
    }

    gaps.value = out;
    return out;
  } finally {
    gapChecking.value = false;
  }
}

/** 打开体检弹窗（会重新探测一次，避免用旧数据做决定）。 */
async function openGapDialog(): Promise<void> {
  gapResults.value = [];
  await detectGaps();
  gapDialogOpen.value = true;
}

/** 关闭：本次会话不再自动弹（用户已经看过并选择稍后）。 */
function dismissGapDialog(): void {
  gapDialogOpen.value = false;
  try {
    sessionStorage.setItem(gapStorageKey(), "1");
  } catch {
    /* 隐私模式禁用 sessionStorage 时忽略 */
  }
}

/** 执行勾选项：自动项顺序跑，跳转项在最后导航到对应页面。 */
async function runSelectedGaps(): Promise<void> {
  const picked = gaps.value.filter((g) => g.selected && !g.disabled);
  if (!picked.length || gapRunning.value) return;
  gapRunning.value = true;
  gapResults.value = [];
  try {
    for (const gap of picked) {
      if (gap.kind !== "auto" || !gap.action) continue;
      try {
        if (gap.action === "plan_timeline") {
          await planTimeline();
          gapResults.value.push(timelineError.value || timelinePlanNote.value || "世界线已处理。");
        } else if (gap.action === "rebuild_kg") {
          await rebuildKg(true);
          gapResults.value.push(kgError.value || kgRebuildNote.value || "图谱已处理。");
        } else if (gap.action === "sync_story_cards") {
          const res = await api.syncStoryCards(props.projectId);
          gapResults.value.push(`设定卡已同步：新增 ${res.created} 张。`);
        } else if (gap.action === "import_foreshadows") {
          const res = await api.importForeshadows(props.projectId);
          gapResults.value.push(`伏笔台账已导入：新增 ${res.created} 条。`);
        } else if (gap.action === "import_foreshadows_kg") {
          const res = await api.importForeshadowsFromKg(props.projectId);
          gapResults.value.push(`图谱伏笔已登记：新增 ${res.created} 条。`);
        }
        if (gap.action !== "plan_timeline" && gap.action !== "rebuild_kg") {
          emit("updated");
        }
      } catch (err) {
        gapResults.value.push(`${gap.title}：${textOf(err)}`);
      }
    }
    const jump = picked.find((g) => g.kind === "jump" && g.path);
    if (jump) {
      gapDialogOpen.value = false;
      router.push(jump.path!);
      return;
    }
    await detectGaps();
    if (!gaps.value.filter((g) => g.kind !== "info").length) {
      gapResults.value.push("可处理的缺失项已全部完成。");
    }
  } finally {
    gapRunning.value = false;
  }
}

/** 打开面板后自动体检一次：只在「纯查看」时弹，生成任务中不打断。 */
async function autoCheckGaps(): Promise<void> {
  if (props.mode !== "view") return;
  try {
    if (sessionStorage.getItem(gapStorageKey()) === "1") {
      await detectGaps();
      return;
    }
  } catch {
    /* 忽略 */
  }
  const found = await detectGaps();
  if (found.length) gapDialogOpen.value = true;
}

// ==================================================================
// 导航
// ==================================================================

const segmentIndex = computed(() =>
  segments.value.findIndex((s) => s.segment_no === currentSegmentNo.value),
);

function step(delta: number): void {
  const i = segmentIndex.value;
  if (i < 0) return;
  const next = segments.value[i + delta];
  if (next) selectSegment(next.segment_no);
}

// ==================================================================
// 保存（级联重算由后端完成）
// ==================================================================

function cascadeText(cascade: GenerationEditCascade): string {
  if (cascade.skipped) return "正文没有变化，未触发任何重算。";
  const done: string[] = [];
  if (cascade.summary) done.push("剧情总结");
  if (cascade.tree) done.push("摘要树");
  if (cascade.kg) done.push("图谱");
  if (cascade.v3_enqueued) done.push("图谱抽取（已排入）");
  const base = done.length
    ? `已保存；${done.join(" / ")} 已随之更新。`
    : "已保存；没有需要一并更新的内容。";
  if (cascade.errors?.length) {
    return `${base} 但有 ${cascade.errors.length} 项没跑成：${cascade.errors.join("；")}`;
  }
  return base;
}

async function save(): Promise<void> {
  const seg = currentSegment.value;
  if (!seg || saving.value || !dirty.value) return;
  saving.value = true;
  saveNote.value = "";
  saveError.value = "";
  try {
    const res = await api.updateGenerationText(
      props.projectId,
      seg.id,
      draftText.value,
      seg.text_version,
    );
    savedText.value = draftText.value;
    await loadSegments();
    // 摘要 / 段列表可能刚变：定位保持在同一段。
    selectSegment(seg.segment_no);
    saveNote.value = cascadeText(res.cascade);
    invalidateKg();
    emit("updated");
  } catch (err) {
    saveError.value = `保存失败：${textOf(err)}`;
  } finally {
    saving.value = false;
  }
}

// ==================================================================
// 生成（流式；正文只进本面板）
// ==================================================================

async function runContinue(instruction = ""): Promise<void> {
  if (generating.value) return;
  lastRunInstruction.value = instruction;
  tab.value = "text";
  generating.value = true;
  genMode.value = "continue";
  saveNote.value = "";
  streamText.value = "";
  reasoningChars.value = 0;
  reasoningText.value = "";
  genNote.value = "";
  genError.value = "";
  genFix.value = null;
  resetAgentSteps();
  serverPercent.value = 0;
  const landedRef = ref<{ id: number; text_version?: string; segment_no: number; chars: number } | null>(null);
  const controller = new AbortController();
  genController = controller;
  startGenClock();
  try {
    await api.generateStream(
      props.projectId,
      null,
      (text) => {
        streamText.value += text;
      },
      (meta) => {
        landedRef.value = { id: meta.id, text_version: meta.text_version, segment_no: meta.segment_no, chars: meta.chars };
        genNote.value = `第 ${meta.segment_no} 段已保存 · ${meta.chars} 字。`;
      },
      controller.signal,
      (chars, text) => {
        reasoningChars.value = chars;
        if (text) reasoningText.value += text;
      },
      (ev) => {
        applyAgentStage(ev.stage, ev.label, ev.percent);
      },
      // 第 8 个参数是 chapter_opening；之前把伏笔值错传到这里，
      // 导致「伏笔」下拉实际没生效、还把 "auto" 当成了开场方式。
      null,
      foreshadowMode.value,
      fastMode.value,
      instruction,
      props.expectedChapter,
      theatreRoundId.value ? Number(theatreRoundId.value) : null,
      consentForCurrentPage(),
      props.resumeRunId,
    );
    finishAgentSteps(false, genNote.value || "生成完成");
    const landed = landedRef.value;
    if (landed) {
      await loadSegments();
      selectSegment(landed.segment_no);
      saveNote.value = genNote.value;
      invalidateKg();
      emit("generated", landed);
      emit("updated");
    } else {
      genNote.value = "生成结束了，但没拿到保存的段号。";
    }
  } catch (err) {
    if (err instanceof WritingCancelled) {
      genNote.value = err.message;
      finishAgentSteps(false, err.message);
    } else if (isAbort(err)) {
      genError.value = "已停止等待；模型端可能仍在生成，稍后重新打开面板可看到最新段落。";
      finishAgentSteps(true, "已停止等待");
      emit("failed", genError.value);
    } else {
      genError.value = `生成失败：${textOf(err)}`;
      lastGenAction.value = "continue";
      genFix.value = planGateStatus(err);
      finishAgentSteps(true, genError.value);
      emit("failed", genError.value);
    }
  } finally {
    genController = null;
    stopGenClock();
    streamText.value = "";
    generating.value = false;
    genMode.value = null;
  }
}

async function runRegenerate(instruction = ""): Promise<void> {
  const seg = currentSegment.value;
  if (!seg || generating.value) {
    if (!seg) genError.value = "没有可重生成的段。";
    return;
  }
  lastRunInstruction.value = instruction;
  tab.value = "text";
  generating.value = true;
  genMode.value = "regenerate";
  streamText.value = "";
  reasoningChars.value = 0;
  reasoningText.value = "";
  genNote.value = "";
  genError.value = "";
  resetAgentSteps();
  serverPercent.value = 0;
  const landedRef = ref<{ id: number; text_version?: string; segment_no: number; chars: number } | null>(null);
  const controller = new AbortController();
  genController = controller;
  startGenClock();
  try {
    await api.regenerateStream(
      props.projectId,
      seg.segment_no,
      null,
      (text) => {
        streamText.value += text;
      },
      (meta) => {
        landedRef.value = { id: meta.id, text_version: meta.text_version, segment_no: meta.segment_no, chars: meta.chars };
        genNote.value = `第 ${meta.segment_no} 段已重生成并保存 · ${meta.chars} 字。`;
      },
      controller.signal,
      (chars, text) => {
        reasoningChars.value = chars;
        if (text) reasoningText.value += text;
      },
      (ev) => {
        applyAgentStage(ev.stage, ev.label, ev.percent);
      },
      foreshadowMode.value,
      fastMode.value,
      instruction,
      theatreRoundId.value ? Number(theatreRoundId.value) : null,
    );
    finishAgentSteps(false, genNote.value || "重生成完成");
    const landed = landedRef.value;
    if (landed) {
      await loadSegments();
      selectSegment(landed.segment_no);
      saveNote.value = genNote.value;
      invalidateKg();
      emit("generated", landed);
      emit("updated");
    } else {
      genNote.value = "生成结束了，但没拿到保存的段号。";
    }
  } catch (err) {
    if (isAbort(err)) {
      genError.value = "已停止等待；模型端可能仍在生成，稍后重新打开面板可看到最新段落。";
      finishAgentSteps(true, "已停止等待");
      emit("failed", genError.value);
    } else {
      genError.value = `重生成失败：${textOf(err)}`;
      lastGenAction.value = "regenerate";
      genFix.value = planGateStatus(err);
      finishAgentSteps(true, genError.value);
      emit("failed", genError.value);
    }
  } finally {
    genController = null;
    stopGenClock();
    streamText.value = "";
    generating.value = false;
    genMode.value = null;
    confirmRegen.value = false;
  }
}

/** 覆盖式操作二次确认：第一次点击只换文案，第二次才真的发请求。 */
function onRegenerateClick(): void {
  if (generating.value) return;
  if (!confirmRegen.value) {
    confirmRegen.value = true;
    return;
  }
  const instruction = runtimeRepairInstruction.value;
  runtimeRepairInstruction.value = "";
  void runRegenerate(instruction);
}

function prepareRuntimeRepair(): void {
  const instruction = narrativeRuntimeRepairInstruction(currentRuntimeReview.value);
  if (!instruction || generating.value) return;
  runtimeRepairInstruction.value = instruction;
  confirmRegen.value = true;
}

function cancelRuntimeRepair(): void {
  runtimeRepairInstruction.value = "";
  confirmRegen.value = false;
}

// ==================================================================
// 只读标签页的派生数据
// ==================================================================

const bible = computed<PlotBible | null>(() => project.value?.plot_bible ?? null);
const bibleCharacters = computed(() => bible.value?.characters ?? []);
const bibleRelationships = computed(() => bible.value?.relationships ?? []);
const bibleConflicts = computed(() => bible.value?.conflicts ?? []);
const bibleForeshadowing = computed(() => bible.value?.foreshadowing ?? []);

/** 伏笔可能是老字符串，也可能是分档对象；统一成可读的一行。 */
function bibleForeshadowText(item: unknown): string {
  if (typeof item === "string") return item;
  if (item && typeof item === "object") {
    const row = item as { name?: string; title?: string; tier?: string };
    const label =
      row.tier === "main" ? "主线" : row.tier === "arc" ? "卷级" : "小节级";
    const name = row.name || row.title || "";
    return name ? `[${label}] ${name}` : "";
  }
  return "";
}

const outlineEntries = computed<string[]>(() => {
  const outline = project.value?.outline;
  if (Array.isArray(outline)) return outline;
  if (typeof outline === "string") {
    return outline
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  }
  return [];
});

/** 段列表按章区间去重后的章节下拉项（同章多段时取第一段）。 */
const chapterOptions = computed(() => {
  const seen = new Set<string>();
  const out: { label: string; segment_no: number }[] = [];
  for (const seg of segments.value) {
    const chapter = seg.chapter_range?.trim();
    if (!chapter || seen.has(chapter)) continue;
    seen.add(chapter);
    out.push({ label: chapter, segment_no: seg.segment_no });
  }
  return out;
});

/** 章节下拉的选中值：同一章可能有多段，统一落到该章第一段上。 */
const chapterSelectValue = computed(() => {
  const chapter = currentSegment.value?.chapter_range?.trim();
  if (!chapter) return "";
  return chapterOptions.value.find((c) => c.label === chapter)?.segment_no ?? "";
});

const timelineNodes = computed(() => timeline.value?.nodes ?? []);
const currentTimelineNode = computed(() => {
  const id = timeline.value?.current_node;
  if (!id) return null;
  return timelineNodes.value.find((n) => n.id === id) ?? null;
});

/** 世界线节点的章号区间：两端都缺时说「章号未知」，不显示「—–— 章」。 */
function timelineRangeText(node: { chapter_start?: number | null; chapter_end?: number | null }): string {
  const start = node.chapter_start ?? null;
  const end = node.chapter_end ?? null;
  if (start == null && end == null) return "章号未知";
  if (start != null && end != null && start !== end) return `第 ${start}–${end} 章`;
  return `第 ${start ?? end} 章`;
}

/** 图谱节点类型 → 人话标题（界面不出现 character / plothole 这类内部名）。 */
const KG_TYPE_LABELS: Record<string, string> = {
  character: "角色",
  plothole: "未填坑",
  relationship: "关系",
  chapter: "章节",
  worlditem: "道具",
  event: "事件",
};

/**
 * 图谱节点取一个可读的名字。
 *
 * 清洗与兜底逻辑收在 `utils/kgNode.ts`：项目工作台也显示坑节点，
 * 两处各写一份必然漂移（同一个坑在两个页面显示不同）。
 */
const kgNodeLabel = kgNodeLabelOf;

const kgByType = computed<{ type: string; label: string; count: number; names: string[] }[]>(() => {
  const graph = kg.value;
  if (!graph) return [];
  const buckets = new Map<string, string[]>();
  for (const node of graph.nodes) {
    const name = kgNodeLabel(node);
    const list = buckets.get(node.type) ?? [];
    list.push(name);
    buckets.set(node.type, list);
  }
  return [...buckets.entries()]
    .map(([type, names]) => ({
      type,
      label: KG_TYPE_LABELS[type] ?? "类型未知",
      count: names.length,
      names,
    }))
    .sort((a, b) => b.count - a.count);
});

const kgEdgeCount = computed(() => kg.value?.edges.length ?? 0);

const storyGraphNodes = computed(() => storyGraph.value?.nodes ?? []);
const storyGraphEdges = computed(() => storyGraph.value?.edges ?? []);
const storyGraphKinds = computed(() => {
  const labels: Record<string, string> = {
    generation: "正文",
    event: "事件",
    foreshadow: "伏笔",
    version: "版本",
    timeline: "世界线",
  };
  const counts = new Map<string, number>();
  for (const node of storyGraphNodes.value) counts.set(node.kind, (counts.get(node.kind) ?? 0) + 1);
  return [...counts.entries()].map(([kind, count]) => ({ kind, label: labels[kind] ?? kind, count }));
});
const storyGraphColumns = computed(() => {
  const order = ["timeline", "generation", "event", "foreshadow", "version"];
  const groups = new Map<string, StoryGraphNode[]>();
  for (const node of storyGraphNodes.value) {
    const list = groups.get(node.kind) ?? [];
    list.push(node);
    groups.set(node.kind, list);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => (order.indexOf(a) < 0 ? 99 : order.indexOf(a)) - (order.indexOf(b) < 0 ? 99 : order.indexOf(b)))
    .map(([kind, nodes]) => ({ kind, nodes: nodes.slice(0, 32) }));
});
const storyGraphNodeClass = (node: StoryGraphNode): string => `story-graph-node kind-${node.kind}`;
const storyGraphNodeLabel = (node: StoryGraphNode): string => {
  const chapter = node.chapter == null ? "" : ` · 第${node.chapter}章`;
  return `${node.label}${chapter}`;
};
function storyGraphConnected(nodeId: string): boolean {
  if (!storyGraphFocus.value) return true;
  return nodeId === storyGraphFocus.value || storyGraphEdges.value.some(
    (edge) => (edge.source === storyGraphFocus.value && edge.target === nodeId)
      || (edge.target === storyGraphFocus.value && edge.source === nodeId),
  );
}
function storyGraphSelect(nodeId: string): void {
  storyGraphFocus.value = storyGraphFocus.value === nodeId ? null : nodeId;
}

// ==================================================================
// 生命周期
// ==================================================================

function onKeydown(e: KeyboardEvent): void {
  if (!props.open) return;
  if (e.key === "Escape") {
    // 弹窗优先关闭，避免一次 Esc 把整个写作面板也带走。
    if (gapDialogOpen.value) {
      dismissGapDialog();
      return;
    }
    emit("close");
  }
}

function autoRun(): void {
  if (generating.value) {
    // 同一面板上一个任务还没结束：不排队、不假装开始，明确回绝并回写卡片。
    genError.value = "面板正在生成中，请等当前任务结束后再发起新的生成。";
    emit("failed", genError.value);
    return;
  }
  if (props.mode === "continue") void runContinue(props.instruction);
  else if (props.mode === "regenerate") void runRegenerate(props.instruction);
}

onMounted(async () => {
  window.addEventListener("keydown", onKeydown);
  await bootstrap();
  if (props.open) {
    autoRun();
    // 纯查看模式：开面板就体检一次，有缺失才弹选择框。
    void autoCheckGaps();
  }
});

/** 抽屉从隐藏变可见时补一次体检；隐藏期间生成继续，不打断。 */
watch(
  () => props.open,
  (open) => {
    if (open) void autoCheckGaps();
  },
);

watch(
  () => props.initialTheatreRound,
  (round) => {
    if (!round) return;
    theatreRoundId.value = String(round);
    void loadTheatreOnce();
  },
);

watch(
  () => props.projectId,
  () => {
    storyGraph.value = null;
    storyGraphFocus.value = null;
    storyGraphError.value = "";
    if (tab.value === "story-graph") void loadStoryGraph();
    theatreRoundId.value = "";
    theatreRecords.value = [];
    theatreBefore.value = null;
    theatreLoaded.value = false;
    theatrePickerOpen.value = false;
    void bootstrap();
  },
);

onUnmounted(() => {
  window.removeEventListener("keydown", onKeydown);
  // 只有真正卸载（离开路由 / 切项目）才断开流：关闭抽屉只是 v-show 隐藏，
  // 生成会继续跑，卡片进度也继续更新。
  genController?.abort();
  if (genClock !== null) {
    window.clearInterval(genClock);
    genClock = null;
  }
});

/** 同一面板再次从卡片打开：换定位段并执行新的生成任务。 */
watch(
  () => props.runKey,
  (value, old) => {
    if (value === old) return;
    selectSegment(props.initialSegmentNo);
    autoRun();
  },
);
</script>

<template>
  <Teleport to="body">
    <div class="wp-mask" v-show="open" @click.self="emit('close')">
      <aside class="wp" role="dialog" aria-label="写作面板">
        <header class="wp-head">
          <div class="wp-head-main">
            <div class="wp-kicker">写作面板</div>
            <div class="wp-title">{{ project?.title || "未命名作品" }}</div>
          </div>
          <span class="tag mono">
            {{ segments.length }} 段
          </span>
          <span class="wp-deslop-line" data-testid="deslop-line">{{ currentDeslopLine }}</span>
          <select
            class="wp-select wp-deslop"
            data-testid="deslop-switch"
            aria-label="文风引擎"
            :value="deslopMode"
            @change="changeDeslopMode"
          >
            <option v-for="opt in DESLOP_OPTIONS" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
          <span v-if="deslopStatus" class="notice err">{{ deslopStatus }}</span>
          <button class="link-btn" type="button" @click="openGapDialog">
            缺失项{{ gaps.length ? ` ${gaps.length}` : "" }}
          </button>
          <button class="link-btn" type="button" @click="emit('close')">关闭</button>
        </header>

        <div v-if="loadError" class="notice err wp-load-error">{{ loadError }}</div>
        <LoadingState v-else-if="loading" variant="inline" label="正在读取正文与设定" detail="同步章节和写作上下文" />

        <template v-else>
          <!-- 段 / 章切换 -->
          <div class="wp-segbar">
            <button
              class="wp-step"
              type="button"
              :disabled="segmentIndex <= 0 || generating"
              aria-label="上一段"
              @click="step(-1)"
            >←</button>
            <select
              class="wp-select"
              :value="currentSegmentNo ?? ''"
              aria-label="选择段落"
              @change="selectSegment(Number(($event.target as HTMLSelectElement).value))"
            >
              <option v-if="!segments.length" value="">（还没有正文）</option>
              <option v-for="seg in segments" :key="seg.id" :value="seg.segment_no">
                第 {{ seg.segment_no }} 段{{ seg.chapter_range ? ` · ${seg.chapter_range}` : "" }}
                （{{ segmentChars(seg) }} 字）
              </option>
            </select>
            <button
              class="wp-step"
              type="button"
              :disabled="segmentIndex < 0 || segmentIndex >= segments.length - 1 || generating"
              aria-label="下一段"
              @click="step(1)"
            >→</button>
            <select
              v-if="chapterOptions.length"
              class="wp-select wp-chapter"
              :value="chapterSelectValue"
              aria-label="跳到章节"
              @change="selectSegment(Number(($event.target as HTMLSelectElement).value))"
            >
              <option value="" disabled>跳到章节…</option>
              <option
                v-for="ch in chapterOptions"
                :key="ch.label"
                :value="ch.segment_no"
              >{{ ch.label }}</option>
            </select>
          </div>

          <!-- 创作工坊：本作品启用中的写作工作流检查清单（只读参考；默认收起；不参与生成、不改状态/提示词）。 -->
          <WritingPackGuide :project-id="projectId" collapsible class="wp-pack-guide" />

          <!-- 操作 -->
          <div class="wp-actions">
            <button
              class="btn primary sm"
              type="button"
              :disabled="!currentSegment || !dirty || saving || generating"
              @click="save"
            >
              {{ saving ? "保存中…" : dirty ? "保存修改" : "无改动" }}
            </button>
            <button
              class="btn sm"
              type="button"
              :class="{ danger: confirmRegen }"
              :disabled="!currentSegment || generating || dirty"
              @click="onRegenerateClick"
            >
              {{ confirmRegen
                ? runtimeRepairInstruction ? `确认按建议改写第 ${currentSegmentNo} 段` : `确认覆盖第 ${currentSegmentNo} 段`
                : "重新生成本段" }}
            </button>
            <!-- 写作对话框内快捷切换正文生成模型（writer）的思考档位；无开关的渠道不渲染。 -->
            <ThinkingQuickSelect role="writer" />
            <label class="faint wp-foreshadow-mode">
              伏笔
              <select
                class="input"
                v-model="foreshadowMode"
                :disabled="generating"
                @change="saveForeshadowMode"
              >
                <option value="auto">AI 自动</option>
                <option value="manual">按我的节奏</option>
                <option value="off">不需要</option>
              </select>
            </label>
            <div class="wp-theatre-picker">
              <button
                class="btn sm"
                type="button"
                :aria-expanded="theatrePickerOpen"
                :disabled="generating"
                @click="toggleTheatrePicker"
              >
                {{ selectedTheatreRound ? `引用第 ${selectedTheatreRound.number} 回` : "排演参照" }}
                <span class="wp-theatre-chevron" :class="{ open: theatrePickerOpen }" aria-hidden="true">⌄</span>
              </button>
              <Transition name="wp-expand">
                <div v-if="theatrePickerOpen" class="wp-theatre-popover">
                  <div class="wp-theatre-head">
                    <strong>正文状态参照</strong>
                    <button class="link-btn" type="button" @click="theatreRoundId = ''">清除</button>
                  </div>
                  <label class="wp-theatre-label" for="wp-theatre-round">选择一条排演分支</label>
                  <select
                    id="wp-theatre-round"
                    v-model="theatreRoundId"
                    class="input wp-theatre-select"
                    :disabled="theatreLoading || !theatreRecords.length || generating"
                  >
                    <option value="">不引用排演状态</option>
                    <option v-for="record in theatreRecords" :key="record.id" :value="String(record.id)">
                      {{ record.chapter ? `第 ${record.chapter} 章 · ` : "" }}
                      {{ record.mode === "simulation" ? "模拟" : record.mode === "tabletop" ? "跑团" : record.mode === "tavern" ? "酒馆" : record.mode === "adventure" ? "冒险" : "场景" }}
                      · 第 {{ record.number }} 回 · {{ record.place }}
                    </option>
                  </select>
                  <p v-if="theatreLoading" class="faint wp-theatre-note">正在读取排演记录…</p>
                  <p v-else-if="theatreError" class="wp-theatre-error">{{ theatreError }}</p>
                  <p v-else-if="theatreLoaded && !theatreRecords.length" class="faint wp-theatre-note">这部作品还没有排演记录。</p>
                  <p v-else-if="selectedTheatreRound" class="faint wp-theatre-note">
                    {{ selectedTheatreRound.hook }}
                    <span>续写或重写正文时，只引用此分支已经发生的公开状态；私密记忆、幕后计划和未选行动不会进入正文。</span>
                  </p>
                  <p v-else class="faint wp-theatre-note">用于续写或重写正文的状态参照。排演私密记忆、幕后计划和未选行动不会进入正文上下文。</p>
                  <button
                    v-if="theatreBefore"
                    class="link-btn wp-theatre-more"
                    type="button"
                    :disabled="theatreLoading"
                    @click="loadEarlierTheatre"
                  >{{ theatreLoading ? "读取中…" : "加载更早的排演" }}</button>
                </div>
              </Transition>
            </div>
            <label
              class="faint wp-foreshadow-mode"
              :title="fastMode
                ? '快速模式：跳过文风/声纹等模型重写，重写轮限 1 次；保留并段/字数/引号/闸门守卫'
                : '普通模式：正文写完后会做文风/声纹校正，质量更高但更慢'"
            >
              快速
              <input
                type="checkbox"
                v-model="fastMode"
                :disabled="generating"
                @change="saveFastMode"
              />
            </label>
            <button
              class="btn sm"
              type="button"
              :disabled="generating"
              @click="runContinue()"
            >
              {{ generating && genMode === "continue" ? "生成中…" : "续写下一段" }}
            </button>
            <span v-if="generating" class="faint wp-gen-timer">
              写作流程 · {{ agentHeadline }} · {{ genWaitSeconds }} 秒 · {{ streamChars }} 字
            </span>
            <button
              v-if="generating"
              class="btn sm"
              type="button"
              @click="cancelGeneration"
            >
              停止等待
            </button>
          </div>

          <div v-if="saveNote" class="notice ok">{{ saveNote }}</div>
          <div v-if="saveError" class="notice err">{{ saveError }}</div>
          <div v-if="genNote && genNote !== saveNote && !generating" class="notice info">{{ genNote }}</div>
          <div v-if="genError" class="notice err">
            <span>{{ genError }}</span>
            <button
              v-if="genFix"
              class="link-btn"
              type="button"
              :disabled="genFixBusy"
              @click="runGenFix"
            >{{ genFixBusy ? "处理中…" : genFixLabel }}</button>
          </div>

          <!-- 标签页 -->
          <nav class="wp-tabs" aria-label="写作面板分类">
            <button
              v-for="t in TAB_LABELS"
              :key="t.key"
              type="button"
              class="wp-tab"
              :class="{ on: tab === t.key }"
              @click="switchTab(t.key)"
            >{{ t.label }}</button>
          </nav>

          <div class="wp-content">
            <!-- 我来写：作者手写 + 实时提醒 + 幽灵续写 -->
            <section v-if="tab === 'draft'" class="wp-pane">
              <DraftEditor
                :project-id="props.projectId"
                :segment-no="draftSegmentNo"
                @updated="onDraftSubmitted"
              />
            </section>

            <!-- 正文 -->
            <section v-if="tab === 'text'" class="wp-pane">
              <div v-if="!segments.length" class="wp-empty">
                还没有正文。点上方「续写下一段」开始写第一段。
              </div>
              <template v-else-if="currentSegment">
                <div class="wp-text-meta">
                  <span class="mono">第 {{ currentSegment.segment_no }} 段</span>
                  <span v-if="currentSegment.chapter_range" class="mono">
                    {{ currentSegment.chapter_range }}
                  </span>
                  <span class="faint">{{ currentChars }} 字</span>
                  <span v-if="dirty" class="tag warn">有未保存修改</span>
                </div>
                <EditImpact v-if="dirty && !saving && !generating && currentSegment.project_id === projectId"
                  :project-id="projectId" :generation-id="currentSegment.id"
                  :version="currentSegment.text_version" :text="draftText" />
                <EditReview v-if="!dirty && !saving && !generating && currentSegment.project_id === projectId
                    && currentSegment.text_version && currentSegment.review_targets?.length"
                  :key="`${projectId}-${currentSegment.id}-${currentSegment.text_version}`"
                  :project-id="projectId" :source-id="currentSegment.id" :version="currentSegment.text_version"
                  :targets="currentSegment.review_targets" :segments="segments" @applied="onLinkedApplied" />
                <textarea
                  v-model="draftText"
                  :readonly="saving"
                  class="wp-textarea"
                  spellcheck="false"
                  aria-label="正文编辑区"
                />
                <section
                  v-if="currentRuntimeReview"
                  class="wp-runtime-review"
                  :class="{ issue: currentRuntimeReview.findings.length || currentRuntimeReview.unavailable, blocked: currentRuntimeReview.blocked }"
                  aria-label="正文叙事预检"
                >
                  <header class="wp-runtime-head">
                    <div>
                      <span class="tag" :class="currentRuntimeReview.findings.length || currentRuntimeReview.unavailable ? 'warn' : 'ok'">写后预检</span>
                      <strong>{{ currentRuntimeReview.summary }}</strong>
                    </div>
                    <span v-if="currentRuntimeReview.checkedCharacters !== null" class="faint wp-runtime-count">
                      检查 {{ currentRuntimeReview.checkedCharacters }} 位角色
                    </span>
                  </header>
                  <p class="wp-runtime-note">{{ currentRuntimeReview.unavailable ? "本次复核未完成，请人工核对角色与场景连续性。" : "规则预检用于定位疑点，人物动机与场景含义仍需结合上下文确认。" }}</p>
                  <ul v-if="currentRuntimeReview.findings.length" class="wp-runtime-list">
                    <li v-for="finding in currentRuntimeReview.findings" :key="finding.key">
                      <b>{{ finding.label }}</b>
                      <span>{{ finding.reasons.join("；") || "建议结合上下文复核" }}</span>
                      <small v-for="(evidence, index) in finding.evidence" :key="`${finding.key}-${index}`">{{ evidence }}</small>
                    </li>
                  </ul>
                  <div v-if="currentRuntimeReview.findings.length" class="wp-runtime-actions">
                    <button
                      class="btn sm"
                      type="button"
                      :disabled="generating || dirty"
                      @click="prepareRuntimeRepair"
                    >带着建议重写本段</button>
                    <span v-if="dirty" class="faint">先保存手动修改，再运行重写</span>
                    <button
                      v-if="runtimeRepairInstruction"
                      class="link-btn"
                      type="button"
                      @click="cancelRuntimeRepair"
                    >取消</button>
                    <span v-if="runtimeRepairInstruction" class="faint">请再点上方确认按钮，正文才会被覆盖。</span>
                  </div>
                </section>
                <slot v-if="!dirty && !generating && !saving" name="feedback" :segment="currentSegment" />
                <ChapterLedger v-if="!dirty && !generating && !saving" :key="currentSegment.id" :project-id="projectId"
                  :segment="currentSegment" :manuscript="segments" @open="selectSegment" @refresh="loadSegments" />
                <!-- 章节素材脚注：这段正文参考了哪些素材。默认收起，不抢正文版面。 -->
                <div v-if="currentSegment.materials?.length" class="wp-footnote">
                  <button
                    type="button"
                    class="link-btn wp-footnote-toggle"
                    @click="footnoteOpen = !footnoteOpen"
                  >
                    {{ footnoteOpen ? "收起参考素材" : `参考素材 ${currentSegment.materials.length} 条` }}
                  </button>
                  <ul v-if="footnoteOpen" class="wp-footnote-list">
                    <li
                      v-for="m in currentSegment.materials"
                      :key="m.id"
                      class="wp-footnote-item"
                    >
                      <div class="wp-footnote-row">
                        <button
                          type="button"
                          class="link-btn wp-footnote-title"
                          :title="m.summary ? '展开摘要' : '这条素材没有摘要'"
                          @click="toggleFootnoteItem(m.id)"
                        >{{ m.title }}</button>
                        <span class="wp-footnote-meta mono">{{ footnoteYear(m.published_year) }}</span>
                        <span v-if="footnoteSource(m)" class="wp-footnote-meta">{{ footnoteSource(m) }}</span>
                        <span style="flex: 1"></span>
                        <button
                          type="button"
                          class="link-btn wp-footnote-jump"
                          title="到素材包按这条标题筛选"
                          @click="openFootnoteMaterial(m)"
                        >在素材包里看</button>
                        <a
                          v-if="m.url"
                          class="wp-footnote-link"
                          :href="m.url"
                          target="_blank"
                          rel="noopener noreferrer"
                        >来源</a>
                      </div>
                      <p v-if="footnoteItemOpen[m.id]" class="wp-footnote-summary">
                        {{ m.summary || "这条素材没有摘要。" }}
                      </p>
                      <p v-if="footnoteItemOpen[m.id] && m.source_evidence" class="wp-footnote-evidence">
                        网页证据已快照 · {{ m.source_evidence.fetched_at }} · SHA-256
                        <code :title="m.source_evidence.sha256">{{ m.source_evidence.sha256 }}</code>
                      </p>
                    </li>
                  </ul>
                </div>
                <div v-if="generating" class="wp-stream">
                  <div class="wp-agent">
                    <div class="wp-agent-head">
                      <span class="tag accent">写作流程</span>
                      <b class="wp-agent-title">{{ agentHeadline }}</b>
                      <span class="faint mono">{{ genWaitSeconds }} 秒</span>
                    </div>
                    <div
                      class="wp-progress"
                      role="progressbar"
                      :aria-valuenow="genPercent"
                      aria-valuemin="0"
                      aria-valuemax="100"
                    >
                      <div class="wp-progress-fill" :style="{ width: `${genPercent}%` }"></div>
                    </div>
                    <div class="wp-progress-meta">
                      <span class="mono">{{ genPercent }}%</span>
                      <span class="faint">{{ agentHeadline }}</span>
                    </div>
                    <ol class="wp-agent-steps" aria-label="写作流程执行轨迹">
                      <li
                        v-for="step in agentSteps"
                        :key="step.key"
                        class="wp-agent-step"
                        :class="step.state"
                      >
                        <span class="wp-agent-dot" aria-hidden="true" />
                        <span class="wp-agent-label">{{ step.label }}</span>
                        <span v-if="stepSeconds(step)" class="wp-agent-time mono">{{ stepSeconds(step) }}</span>
                        <span v-if="step.detail" class="wp-agent-detail">{{ step.detail }}</span>
                      </li>
                    </ol>
                    <div class="wp-agent-metrics">
                      <span>已收到 {{ streamChars }} 字</span>
                      <span v-if="reasoningChars > 0">模型思考 {{ reasoningChars }} 字</span>
                      <span>目标约 {{ genTargetChars }} 字</span>
                      <button class="link-btn" type="button" @click="switchTab('context')">
                        查看装配上下文
                      </button>
                    </div>
                    <details v-if="reasoningText" class="wp-thinking">
                      <summary>模型思考内容（{{ reasoningChars }} 字）</summary>
                      <pre>{{ reasoningText }}</pre>
                    </details>
                  </div>
                  <p v-if="streamChars === 0 && genWaitSeconds >= 30" class="faint wp-stream-hint">
                    首字还没到：不同供应商的首字排队时间差别很大，轨迹会如实停在「等待模型首字 / 模型思考」。超过 3 分钟仍无输出可以点「停止等待」。
                  </p>
                  <pre v-if="streamChars > 0" class="wp-stream-text">{{ streamText }}</pre>
                </div>
              </template>
            </section>

            <!-- 设定 -->
            <section v-else-if="tab === 'setting'" class="wp-pane">
              <div v-if="!bible" class="wp-empty">
                剧情圣经还是空的：先在引导或项目页建立设定。
              </div>
              <template v-else>
                <p v-if="project?.premise" class="wp-prose">{{ project.premise }}</p>
                <p v-if="bible.synopsis" class="wp-prose faint">{{ bible.synopsis }}</p>
                <div class="wp-block">
                  <h3>角色 <span class="mini">{{ bibleCharacters.length }}</span></h3>
                  <div
                    v-for="(c, i) in bibleCharacters"
                    :key="`c-${i}`"
                    class="wp-item"
                  >
                    <div class="wp-item-head">
                      <b>{{ c.name || "未命名" }}</b>
                      <span v-if="c.role" class="tag">{{ c.role }}</span>
                    </div>
                    <p v-if="c.motivation" class="faint">{{ c.motivation }}</p>
                  </div>
                </div>
                <div v-if="bibleRelationships.length" class="wp-block">
                  <h3>关系 <span class="mini">{{ bibleRelationships.length }}</span></h3>
                  <div
                    v-for="(r, i) in bibleRelationships"
                    :key="`r-${i}`"
                    class="wp-item"
                  >
                    <b>{{ r.a || "角色未知" }}</b>
                    <span class="faint"> —{{ r.relation || "关系未定" }}→ </span>
                    <b>{{ r.b || "角色未知" }}</b>
                  </div>
                </div>
                <div v-if="bibleConflicts.length" class="wp-block">
                  <h3>冲突</h3>
                  <ul class="wp-list">
                    <li v-for="(x, i) in bibleConflicts" :key="`cf-${i}`">{{ x }}</li>
                  </ul>
                </div>
                <div v-if="bibleForeshadowing.length" class="wp-block">
                  <h3>伏笔</h3>
                  <ul class="wp-list">
                    <li v-for="(x, i) in bibleForeshadowing" :key="`fs-${i}`">{{ bibleForeshadowText(x) }}</li>
                  </ul>
                </div>
              </template>
            </section>

            <!-- 剧情 -->
            <section v-else-if="tab === 'plot'" class="wp-pane">
              <div class="wp-block">
                <h3>
                  章纲 <span class="mini">{{ outlineEntries.length }}</span>
                  <router-link
                    class="link-btn wp-h3-action"
                    :to="`/projects/${projectId}/outline`"
                  >
                    {{ outlineEntries.length ? "编辑章纲" : "去写章纲" }}
                  </router-link>
                </h3>
                <p v-if="!outlineEntries.length" class="wp-empty">
                  还没有章纲。世界线依赖章纲，先写至少一章，世界线才能被规划。
                </p>
                <ol v-else class="wp-outline">
                  <li v-for="(entry, i) in outlineEntries" :key="`o-${i}`">
                    <span class="mono wp-outline-no">第 {{ i + 1 }} 章</span>
                    <span>{{ entry }}</span>
                  </li>
                </ol>
              </div>
              <div class="wp-block">
                <h3>已写段摘要 <span class="mini">{{ segments.length }}</span></h3>
                <p v-if="!segments.length" class="wp-empty">还没有已写的段。</p>
                <div v-for="seg in segments" :key="`s-${seg.id}`" class="wp-item">
                  <div class="wp-item-head">
                    <b>第 {{ seg.segment_no }} 段</b>
                    <span v-if="seg.chapter_range" class="mono faint">
                      {{ seg.chapter_range }}
                    </span>
                  </div>
                  <p class="faint">
                    {{ summaryText(seg.summary) || "这一段还没有摘要" }}
                  </p>
                </div>
              </div>
            </section>

            <!-- 统一故事图：把正文、事件、伏笔、版本和世界线放到一张可追溯图里。 -->
            <section v-else-if="tab === 'story-graph'" class="wp-pane story-graph-pane">
              <div class="wp-inline-actions">
                <button class="btn sm" type="button" :disabled="storyGraphLoading" @click="loadStoryGraph">
                  {{ storyGraphLoading ? "读取中…" : "刷新故事图" }}
                </button>
                <span class="faint">只读聚合 · 点击节点查看相邻因果</span>
              </div>
              <div v-if="storyGraphError" class="notice err">{{ storyGraphError }}</div>
              <div v-if="storyGraphLoading && !storyGraph" class="wp-loading faint">正在整理版本与因果…</div>
              <template v-else-if="storyGraph">
                <p v-if="storyGraph.meta.generation_truncated" class="faint">当前仅展示前 240 段的正文关联。</p>
                <DecisionTrace v-if="storyGraph.decision_chains?.length" :key="projectId"
                  :chains="storyGraph.decision_chains" :locked="dirty || generating || saving"
                  @open="openDecisionSegment" />
                <div class="story-graph-summary">
                  <span class="mono">{{ storyGraphNodes.length }} 个节点</span>
                  <span class="mono">{{ storyGraphEdges.length }} 条连接</span>
                  <span v-if="storyGraph.meta.current_generation" class="tag accent">最新正文 · 第{{ storyGraph.meta.current_generation }}段</span>
                  <span v-if="storyGraph.meta.open_foreshadows != null" class="tag warn">未回收伏笔 · {{ storyGraph.meta.open_foreshadows }}</span>
                </div>
                <div v-if="!storyGraphNodes.length" class="wp-empty">
                  还没有可追踪的故事资产。写下第一段正文或规划世界线后，这里会自动出现节点。
                </div>
                <template v-else>
                  <div class="story-graph-kinds">
                    <span v-for="item in storyGraphKinds" :key="item.kind" class="story-graph-kind">
                      <i :class="`story-graph-dot kind-${item.kind}`" />{{ item.label }} {{ item.count }}
                    </span>
                  </div>
                  <div class="story-graph-board">
                    <div v-for="column in storyGraphColumns" :key="column.kind" class="story-graph-column">
                      <div class="story-graph-column-title">{{ storyGraphKinds.find((item) => item.kind === column.kind)?.label ?? column.kind }}</div>
                      <button
                        v-for="node in column.nodes"
                        :key="node.id"
                        type="button"
                        class="story-graph-card"
                        :class="[storyGraphNodeClass(node), { dim: !storyGraphConnected(node.id), selected: storyGraphFocus === node.id }]"
                        @click="storyGraphSelect(node.id)"
                      >
                        <strong>{{ storyGraphNodeLabel(node) }}</strong>
                        <small v-if="node.status || node.version">{{ [node.status, node.version ? `v${node.version}` : ""].filter(Boolean).join(" · ") }}</small>
                      </button>
                      <span v-if="column.nodes.length >= 32" class="faint story-graph-more">还有更多节点…</span>
                    </div>
                  </div>
                  <div v-if="storyGraphFocus" class="story-graph-links">
                    <div class="story-graph-column-title">当前节点的连接</div>
                    <span v-for="edge in storyGraphEdges.filter((item) => item.source === storyGraphFocus || item.target === storyGraphFocus).slice(0, 12)" :key="`${edge.source}-${edge.target}-${edge.type}-${edge.meta?.ref ?? ''}`" class="story-graph-link">
                      {{ edge.type === "character_transition" ? edge.meta?.owner + " · 状态变化" : edge.type }} · {{ edge.source === storyGraphFocus ? edge.target : edge.source }}
                    </span>
                    <span v-if="!storyGraphEdges.some((item) => item.source === storyGraphFocus || item.target === storyGraphFocus)" class="faint">暂无相邻连接</span>
                  </div>
                </template>
              </template>
            </section>

            <!-- 装配上下文（只读预览：下一次生成实际会发给模型的内容） -->
            <section v-else-if="tab === 'context'" class="wp-pane">
              <div class="wp-inline-actions">
                <button
                  class="btn sm"
                  type="button"
                  :disabled="contextLoading"
                  @click="loadContext"
                >
                  {{ contextLoading ? "读取中…" : "重新读取" }}
                </button>
                <span class="faint">
                  只组装、不调模型。前情、世界线、检索与约束都是本次真实下发的内容。
                </span>
              </div>
              <div v-if="contextError" class="notice err">{{ contextError }}</div>
              <div v-if="contextLoading && !contextPlan" class="wp-loading faint">
                正在装配上下文…
              </div>
              <template v-if="contextPlan">
                <div class="wp-text-meta">
                  <span class="mono">前情段 {{ contextPlan.prior_blocks.length }}</span>
                  <span class="mono">摘要 {{ contextPlan.prior_summaries.length }}</span>
                  <span class="mono">检索 {{ contextPlan.rag_context.length }}</span>
                  <span class="mono">
                    约束 {{ contextPlan.constraints.characters.length + contextPlan.constraints.plotholes.length }}
                  </span>
                </div>
                <details class="wp-context-block" open>
                  <summary>用户提示词（本项目上下文）</summary>
                  <pre>{{ contextPlan.user_prompt }}</pre>
                </details>
                <details class="wp-context-block">
                  <summary>系统提示词</summary>
                  <pre>{{ contextPlan.system_prompt }}</pre>
                </details>
                <details v-if="reasoningText" class="wp-context-block">
                  <summary>最近一次模型思考（{{ reasoningChars }} 字）</summary>
                  <pre>{{ reasoningText }}</pre>
                </details>
              </template>
            </section>

            <!-- 世界线 -->
            <section v-else-if="tab === 'timeline'" class="wp-pane">
              <div v-if="timelineLoading" class="wp-loading faint">读取世界线…</div>
              <template v-else>
                <div v-if="timelineError" class="notice err">{{ timelineError }}</div>
                <div v-if="timelinePlanNote" class="notice ok">{{ timelinePlanNote }}</div>
                <div v-if="!timeline || !timeline.exists" class="wp-empty">
                  <p>
                    {{ timeline?.planning_reason || "时间线尚未规划：首次生成或追加节点时才会建立骨架。" }}
                  </p>
                  <p v-if="!outlineEntries.length" class="faint">
                    世界线由「章纲 + 模型规划」生成；当前项目还没有章纲。
                  </p>
                  <router-link
                    v-if="!outlineEntries.length"
                    class="btn sm"
                    :to="`/projects/${projectId}/outline`"
                  >
                    去写章纲
                  </router-link>
                  <button
                    v-else
                    class="btn primary sm"
                    type="button"
                    :disabled="timelinePlanning"
                    @click="planTimeline"
                  >
                    {{ timelinePlanning ? "模型规划中…" : "让模型规划世界线" }}
                  </button>
                </div>
                <template v-else>
                  <div class="wp-text-meta">
                    <span class="mono">{{ timelineNodes.length }} 个节点</span>
                    <span v-if="currentTimelineNode" class="tag accent">
                      当前：{{ currentTimelineNode.title }}
                    </span>
                    <span v-if="timeline.planning_incomplete" class="tag warn">规划未完成</span>
                    <button
                      class="link-btn wp-h3-action"
                      type="button"
                      :disabled="timelinePlanning"
                      @click="planTimeline"
                    >
                      {{ timelinePlanning ? "规划中…" : "重新规划" }}
                    </button>
                  </div>
                  <div
                    v-for="node in timelineNodes"
                    :key="node.id"
                    class="wp-item"
                    :class="{ current: node.id === timeline.current_node }"
                  >
                    <div class="wp-item-head">
                      <b>{{ node.title }}</b>
                      <span class="mono faint">
                        {{ timelineRangeText(node) }}
                      </span>
                      <span v-if="node.emotion" class="tag">{{ node.emotion }}</span>
                      <span class="tag mono">{{ node.kind === "branch" ? "支线" : "主线" }}</span>
                    </div>
                    <p v-if="node.beats.length" class="faint">
                      {{ node.beats.join(" · ") }}
                    </p>
                  </div>
                </template>
              </template>
            </section>

            <!-- 图谱 -->
            <section v-else class="wp-pane">
              <div v-if="kgLoading" class="wp-loading faint">读取图谱…</div>
              <template v-else>
                <div v-if="kgError" class="notice err">{{ kgError }}</div>
                <div v-if="kgRebuildNote" class="notice ok">{{ kgRebuildNote }}</div>
                <div class="kg-source">
                  <button
                    type="button"
                    class="wp-tab"
                    :class="{ on: kgSource === 'generated' }"
                    @click="switchKgSource('generated')"
                  >
                    生成正文
                  </button>
                  <button
                    type="button"
                    class="wp-tab"
                    :class="{ on: kgSource === 'all' }"
                    @click="switchKgSource('all')"
                  >
                    全部（含参考语料）
                  </button>
                </div>
                <div class="wp-inline-actions">
                  <button
                    class="btn sm"
                    type="button"
                    :class="{ danger: kgRebuildConfirm }"
                    :disabled="kgRebuilding"
                    @click="rebuildKg()"
                  >
                    {{
                      kgRebuilding
                        ? "重建中…"
                        : kgRebuildConfirm
                          ? "确认重建（会覆盖现有图谱）"
                          : "从正文重建图谱"
                    }}
                  </button>
                  <span v-if="kgRebuildConfirm" class="faint">再点一次确认</span>
                </div>
                <div v-if="!kg || (!kg.nodes.length && !kg.edges.length)" class="wp-empty">
                  图谱还是空的：写几段正文后点上面的「从正文重建图谱」。
                </div>
                <template v-else>
                  <div class="wp-text-meta">
                    <span class="mono">{{ kg.nodes.length }} 个节点</span>
                    <span class="mono">{{ kgEdgeCount }} 条边</span>
                  </div>
                  <div v-for="bucket in kgByType" :key="bucket.type" class="wp-block">
                    <h3>
                      {{ bucket.label }}
                      <span class="mini">{{ bucket.count }}</span>
                    </h3>
                    <div class="wp-chips">
                      <span
                        v-for="(name, i) in bucket.names.slice(0, 40)"
                        :key="`${bucket.type}-${i}`"
                        class="chip"
                      >{{ name }}</span>
                      <span v-if="bucket.names.length > 40" class="faint">
                        还有 {{ bucket.names.length - 40 }} 个…
                      </span>
                    </div>
                  </div>
                </template>
              </template>
            </section>
          </div>
        </template>
      </aside>

      <!-- 缺失项补全：助手先体检，再由用户勾选要补哪几项 -->
      <div
        v-if="gapDialogOpen"
        class="gap-mask"
        @click.self="dismissGapDialog"
      >
        <div class="gap-dialog" role="dialog" aria-label="缺失项补全">
          <header class="gap-head">
            <div>
              <div class="wp-kicker">助手体检</div>
              <h3>发现 {{ gaps.length }} 项缺失</h3>
            </div>
            <button class="link-btn" type="button" @click="dismissGapDialog">关闭</button>
          </header>
          <p class="faint gap-intro">
            勾选要补的项目。可自动执行的本面板内直接做；需要跳转的会带你去对应页面（一次去一个，其余可回来再补）。
          </p>

          <div v-if="gapChecking" class="faint">正在检查…</div>
          <p v-else-if="!gaps.length" class="faint">没有检测到缺失项。</p>
          <template v-else>
            <div
              v-for="gap in gaps"
              :key="gap.key"
              class="gap-row"
              :class="{ off: !gap.selected }"
            >
              <label>
                <input v-model="gap.selected" type="checkbox" :disabled="gapRunning" />
                <span class="gap-body">
                  <span class="gap-title">
                    <span class="gap-group">{{ gap.group }}</span>
                    <b>{{ gap.title }}</b>
                    <span
                      class="tag"
                      :class="
                        gap.kind === 'auto' ? 'accent' : gap.kind === 'jump' ? 'warn' : 'info'
                      "
                    >
                      {{
                        gap.kind === "auto"
                          ? "可自动执行"
                          : gap.kind === "jump"
                            ? "需要跳转"
                            : "提示"
                      }}
                    </span>
                  </span>
                  <span class="gap-detail">{{ gap.detail }}</span>
                </span>
              </label>
            </div>
          </template>

          <div v-if="gapResults.length" class="notice info gap-results">
            <div v-for="(line, i) in gapResults" :key="`gr-${i}`">{{ line }}</div>
          </div>

          <footer class="gap-actions">
            <button class="btn" type="button" :disabled="gapRunning" @click="dismissGapDialog">
              稍后
            </button>
            <button
              class="btn primary"
              type="button"
              :disabled="gapRunning || gapChecking || !gapSelectable"
              @click="runSelectedGaps"
            >
              {{ gapRunning ? "执行中…" : `执行选中项（${gapSelectable}）` }}
            </button>
          </footer>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.wp-mask {
  position: fixed;
  inset: 0;
  z-index: 70;
  display: flex;
  justify-content: flex-end;
  background: rgba(28, 22, 16, 0.34);
}

.wp {
  display: flex;
  flex-direction: column;
  width: min(94vw, 620px);
  height: 100%;
  min-height: 0;
  padding: 16px 18px 18px;
  background: var(--bg-elev);
  border-left: 1px solid var(--border-strong);
  box-shadow: -16px 0 48px rgba(28, 22, 16, 0.22);
  animation: wp-in 0.22s cubic-bezier(0.16, 1, 0.3, 1);
}

@keyframes wp-in {
  from { transform: translateX(24px); opacity: 0; }
  to { transform: translateX(0); opacity: 1; }
}

.wp-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.wp-head-main { flex: 1; min-width: 0; }
.wp-kicker {
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.wp-title {
  font-family: var(--font-display);
  font-size: var(--fs-xl);
  font-weight: 700;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wp-loading,
.wp-load-error { margin: 12px 0; }

.wp-segbar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 0 8px;
  flex-wrap: wrap;
}
/* 写作包检查清单：默认折叠只占一行；展开后限高内部滚动，不把写作操作区挤出面板。 */
.wp :deep(.wp-pack-guide) { margin: 0 0 8px; flex: none; }
.wp :deep(.wp-pack-guide .wp-guide-body) { max-height: 190px; overflow-y: auto; }
.wp-step {
  flex: none;
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--fg);
  cursor: pointer;
}
.wp-step:disabled { opacity: 0.35; cursor: not-allowed; }
.wp-select {
  flex: 1;
  min-width: 160px;
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  color: var(--fg);
  font-size: var(--fs-xs);
}
.wp-chapter { flex: 0 1 150px; }

.wp-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 10px;
}
.btn.danger {
  border-color: var(--danger-line, var(--accent-line));
  color: var(--danger, var(--accent-ink));
}
.wp-gen-timer { font-size: var(--fs-2xs); }
.wp-foreshadow-mode { display: inline-flex; align-items: center; gap: 4px; font-size: var(--fs-2xs); }
.wp-foreshadow-mode select { padding: 2px 6px; font-size: var(--fs-2xs); }
.wp-theatre-picker { position: relative; }
.wp-theatre-chevron { display: inline-block; margin-left: 3px; transition: transform 0.16s ease; }
.wp-theatre-chevron.open { transform: rotate(180deg); }
.wp-theatre-popover {
  position: absolute;
  z-index: 5;
  top: calc(100% + 7px);
  left: 0;
  display: grid;
  gap: 7px;
  width: min(360px, calc(100vw - 48px));
  padding: 12px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
  box-shadow: 0 12px 30px rgba(28, 22, 16, 0.18);
}
.wp-theatre-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.wp-theatre-head strong { font-size: var(--fs-xs); color: var(--fg); }
.wp-theatre-label { color: var(--fg-faint); font-size: var(--fs-2xs); }
.wp-theatre-select { width: 100%; min-width: 0; }
.wp-theatre-note,
.wp-theatre-error { margin: 0; font-size: var(--fs-2xs); line-height: 1.5; }
.wp-theatre-note span { display: block; margin-top: 3px; }
.wp-theatre-error { color: var(--danger, var(--accent-ink)); }
.wp-theatre-more { justify-self: start; font-size: var(--fs-3xs); }
.wp-expand-enter-active,
.wp-expand-leave-active { transition: opacity 0.14s ease, transform 0.14s ease; }
.wp-expand-enter-from,
.wp-expand-leave-to { opacity: 0; transform: translateY(-4px); }

.wp-tabs {
  display: flex;
  gap: 4px;
  padding: 8px 0;
  border-top: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
}
.wp-tab {
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-full);
  background: transparent;
  color: var(--fg-faint);
  font-size: var(--fs-xs);
  cursor: pointer;
}
.wp-tab.on {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
}

.wp-content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 10px;
}
.wp-pane { display: flex; flex-direction: column; gap: 8px; }
.story-graph-summary,
.story-graph-kinds,
.story-graph-links { display: flex; align-items: center; flex-wrap: wrap; gap: 7px 12px; color: var(--fg-faint); font-size: var(--fs-2xs); }
.story-graph-summary { padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius-md); background: color-mix(in srgb, var(--accent-soft) 28%, var(--bg-elev)); }
.story-graph-kinds { padding: 2px 2px 4px; }
.story-graph-kind { display: inline-flex; align-items: center; gap: 5px; }
.story-graph-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }
.story-graph-dot.kind-generation { background: #5b8def; }
.story-graph-dot.kind-event { background: #c47a4c; }
.story-graph-dot.kind-foreshadow { background: #a56bd7; }
.story-graph-dot.kind-version { background: #4a9b7d; }
.story-graph-dot.kind-timeline { background: #d2a33e; }
.story-graph-board { display: grid; grid-template-columns: repeat(5, minmax(115px, 1fr)); gap: 8px; padding: 10px 0 2px; overflow-x: auto; }
.story-graph-column { display: grid; align-content: start; gap: 6px; min-width: 115px; }
.story-graph-column-title { color: var(--fg-faint); font-size: var(--fs-3xs); letter-spacing: .08em; text-transform: uppercase; }
.story-graph-card { display: grid; gap: 3px; width: 100%; padding: 9px 10px; border: 1px solid var(--border); border-left: 3px solid var(--accent-line); border-radius: 9px; background: var(--bg-elev); color: var(--fg); text-align: left; cursor: pointer; transition: opacity .16s ease, border-color .16s ease, transform .16s ease, background .16s ease; }
.story-graph-card:hover { transform: translateY(-1px); border-color: var(--accent-line); background: var(--accent-soft); }
.story-graph-card.selected { border-color: var(--accent); box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 20%, transparent); }
.story-graph-card.dim { opacity: .28; }
.story-graph-card strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-2xs); }
.story-graph-card small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--fg-faint); font-size: var(--fs-3xs); }
.story-graph-card.kind-generation { border-left-color: #5b8def; }
.story-graph-card.kind-event { border-left-color: #c47a4c; }
.story-graph-card.kind-foreshadow { border-left-color: #a56bd7; }
.story-graph-card.kind-version { border-left-color: #4a9b7d; }
.story-graph-card.kind-timeline { border-left-color: #d2a33e; }
.story-graph-more { font-size: var(--fs-3xs); }
.story-graph-links { padding: 10px 12px; border-top: 1px dashed var(--border); }
.story-graph-links .story-graph-column-title { width: 100%; }
.story-graph-link { padding: 4px 7px; border-radius: 6px; background: var(--bg-sunken); color: var(--fg); font-size: var(--fs-3xs); }
@media (max-width: 720px) { .story-graph-board { grid-template-columns: repeat(5, minmax(132px, 1fr)); } }

.wp-text-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
}

.wp-textarea {
  width: 100%;
  min-height: 340px;
  resize: vertical;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-md);
  line-height: 1.85;
}

.wp-runtime-review {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
}
.wp-runtime-review.issue {
  border-color: var(--accent-line);
  background: color-mix(in srgb, var(--accent-soft) 38%, var(--bg-elev));
}
.wp-runtime-review.blocked {
  border-color: var(--danger-line, var(--accent-line));
}
.wp-runtime-head,
.wp-runtime-head > div {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.wp-runtime-head { justify-content: space-between; }
.wp-runtime-head strong { font-size: var(--fs-xs); font-weight: 600; }
.wp-runtime-count { font-size: var(--fs-3xs); }
.wp-runtime-note { margin: 0; color: var(--fg-faint); font-size: var(--fs-3xs); line-height: 1.5; }
.wp-runtime-list { display: grid; gap: 7px; margin: 0; padding: 0; list-style: none; }
.wp-runtime-list li { display: grid; gap: 2px; font-size: var(--fs-xs); line-height: 1.6; }
.wp-runtime-list li b { font-size: var(--fs-2xs); }
.wp-runtime-list li small { color: var(--fg-faint); overflow-wrap: anywhere; }
.wp-runtime-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding-top: 7px; border-top: 1px dashed var(--border); }
.wp-runtime-actions > span { font-size: var(--fs-3xs); }

.wp-stream {
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px dashed var(--accent-line);
  border-radius: var(--radius-md);
  background: var(--accent-soft);
}

/* ---------- 章节素材脚注（与工作台段落卡同源） ---------- */
.wp-footnote {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wp-footnote-toggle {
  align-self: flex-start;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.wp-footnote-toggle:hover {
  color: var(--accent);
}
.wp-footnote-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.wp-footnote-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 10px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.wp-footnote-evidence { margin: 0; color: var(--fg-faint); font-size: var(--fs-3xs); }
.wp-footnote-evidence code { display: block; margin-top: 3px; overflow-wrap: anywhere; }
.wp-footnote-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.wp-footnote-title {
  color: var(--fg);
  text-align: left;
}
.wp-footnote-title:hover {
  color: var(--accent);
}
.wp-footnote-meta {
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
}
.wp-footnote-jump {
  font-size: var(--fs-3xs);
  color: var(--fg-muted);
}
.wp-footnote-jump:hover {
  color: var(--accent);
}
.wp-footnote-link {
  color: var(--accent);
  font-size: var(--fs-3xs);
  text-decoration: none;
}
.wp-footnote-link:hover {
  text-decoration: underline;
}
.wp-footnote-summary {
  margin: 0;
  padding-top: 4px;
  border-top: 1px dashed var(--border);
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  line-height: 1.7;
}
.wp-agent {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wp-agent-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-2xs);
}
.wp-progress {
  height: 8px;
  border-radius: 999px;
  background: var(--bg-sunken);
  overflow: hidden;
}
.wp-progress-fill {
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--accent), var(--ok, #2f9e6e));
  transition: width 0.4s ease;
}
.wp-progress-meta {
  display: flex;
  justify-content: space-between;
  font-size: var(--fs-2xs);
  color: var(--fg-muted);
}
.wp-agent-title { font-weight: 600; }
.wp-agent-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.wp-agent-step {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: var(--fs-2xs);
  line-height: 1.9;
  color: var(--fg-faint);
}
.wp-agent-dot {
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--border);
  transform: translateY(-1px);
}
.wp-agent-step.done { color: var(--fg-muted); }
.wp-agent-step.done .wp-agent-dot { background: var(--ok); }
.wp-agent-step.active { color: var(--fg); font-weight: 600; }
.wp-agent-step.active .wp-agent-dot {
  background: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
  animation: wp-agent-pulse 1.2s ease-in-out infinite;
}
.wp-agent-step.error { color: var(--danger); font-weight: 600; }
.wp-agent-step.error .wp-agent-dot { background: var(--danger); }
.wp-agent-time { font-size: var(--fs-2xs); }
.wp-agent-detail {
  margin-left: auto;
  font-weight: 400;
  color: var(--fg-faint);
}
.wp-agent-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
  font-size: var(--fs-2xs);
  color: var(--fg-faint);
}
.wp-agent-metrics span:first-child { color: var(--fg-muted); }
@keyframes wp-agent-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
.wp-stream-text {
  margin: 8px 0 0;
  max-height: 260px;
  overflow-y: auto;
  white-space: pre-wrap;
  font-family: var(--font-sans);
  font-size: var(--fs-sm);
  line-height: 1.8;
}
.wp-stream-hint {
  margin: 0 0 6px;
  font-size: var(--fs-2xs);
  line-height: 1.6;
}
.wp-thinking {
  margin-top: 8px;
  font-size: var(--fs-2xs);
  color: var(--fg-faint);
}
.wp-thinking summary {
  cursor: pointer;
  user-select: none;
}
.wp-thinking pre {
  margin: 6px 0 0;
  max-height: 260px;
  overflow: auto;
  white-space: pre-wrap;
  font-family: var(--font-mono);
  font-size: var(--fs-2xs);
  line-height: 1.6;
  color: var(--fg-muted);
  background: var(--bg-sunken, rgba(0, 0, 0, 0.03));
  padding: 8px;
  border-radius: 6px;
}
.wp-context-block {
  margin-top: 10px;
  font-size: var(--fs-2xs);
  color: var(--fg-faint);
}
.wp-context-block summary {
  cursor: pointer;
  user-select: none;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.wp-context-block pre {
  margin: 6px 0 0;
  max-height: 360px;
  overflow: auto;
  white-space: pre-wrap;
  font-family: var(--font-mono);
  font-size: var(--fs-2xs);
  line-height: 1.6;
  color: var(--fg-muted);
  background: var(--bg-sunken, rgba(0, 0, 0, 0.03));
  padding: 10px;
  border-radius: 6px;
}

.wp-empty {
  padding: 18px 4px;
  color: var(--fg-faint);
  font-size: var(--fs-sm);
}

.wp-block { padding: 8px 0; }
.wp-block + .wp-block { border-top: 1px solid var(--border); }
.wp-block h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 6px;
  font-family: var(--font-display);
  font-size: var(--fs-sm);
  font-weight: 600;
}
.wp-block h3 .mini {
  color: var(--fg-faint);
  font-family: var(--font-sans);
  font-size: var(--fs-3xs);
  font-weight: 400;
}

.wp-prose { margin: 0; font-size: var(--fs-sm); line-height: 1.8; }

.wp-item {
  padding: 7px 9px;
  border-radius: var(--radius-sm);
  font-size: var(--fs-sm);
}
.wp-item + .wp-item { margin-top: 4px; }
.wp-item.current {
  background: var(--accent-soft);
  border: 1px solid var(--accent-line);
}
.wp-item-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.wp-item p { margin: 3px 0 0; font-size: var(--fs-xs); line-height: 1.7; }

.wp-list { margin: 0; padding-left: 18px; font-size: var(--fs-sm); }
.wp-h3-action {
  margin-left: auto;
  font-size: var(--fs-2xs);
  font-weight: 400;
}
.wp-inline-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}
.kg-source {
  display: flex;
  gap: 4px;
  margin-bottom: 6px;
}
.wp-outline { margin: 0; padding-left: 0; list-style: none; }
.wp-outline li {
  display: flex;
  gap: 8px;
  padding: 5px 0;
  font-size: var(--fs-sm);
  line-height: 1.7;
}
.wp-outline-no { flex: none; color: var(--fg-faint); }

.wp-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.wp-chips .chip {
  padding: 2px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  font-size: var(--fs-2xs);
}

/* ---------- 缺失项补全弹窗 ---------- */
.gap-mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(20, 16, 12, 0.46);
}
.gap-dialog {
  width: min(92vw, 470px);
  max-height: 82vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 18px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--bg-elev);
  box-shadow: 0 24px 64px rgba(20, 16, 12, 0.32);
}
.gap-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.gap-head h3 {
  margin-top: 2px;
  font-family: var(--font-display);
  font-size: var(--fs-xl);
}
.gap-intro {
  margin: 0;
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.gap-row {
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.gap-row.off { opacity: 0.55; }
.gap-row label {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  cursor: pointer;
}
.gap-row input[type="checkbox"] {
  margin-top: 3px;
  width: 15px;
  height: 15px;
  accent-color: var(--accent);
  flex: none;
}
.gap-body { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.gap-group {
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  letter-spacing: 0.08em;
  margin-right: 2px;
}
.gap-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--fs-sm);
}
.gap-detail {
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.6;
}
.gap-results {
  margin: 0;
  font-size: var(--fs-xs);
}
.gap-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 4px;
}
</style>
