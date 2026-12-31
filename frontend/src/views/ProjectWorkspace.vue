<script setup lang="ts">
defineOptions({ name: "ProjectWorkspace" });
import {useStoryCheck} from "@/composables/useStoryCheck";
import { narrativeRuntimeReview } from "@/utils/narrativeRuntimeReview";
import { coverName } from "@/utils/bookBindings";
import { computed, nextTick, watch, onActivated, onDeactivated, onMounted, onUnmounted, provide, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, ApiError, planGateStatus, WritingCancelled } from "@/api/client";
import { consentForCurrentPage } from "@/utils/ensembleConsent";
import type { PlanGateStatus } from "@/api/client";
import type { DimensionCandidate, VoiceCard, SceneType, GenerationQuality, NarrativeRuntimeReport, PlanProgressItem } from "@/api/types";
import { errorText } from "@/utils/errors";
import {
  exportFormatLabel,
  preflightCheckItems,
  preflightStatusLabel,
} from "@/utils/preflightDisplay";
import { rewriteFeedbackLines } from "@/utils/assistantDisplay";
import { actionRiskLabel, proposalTypeLabel, versionKindLabel } from "@/utils/workflowDisplay";
import { BookOpen, Gamepad2, CircleCheck, AlertCircle, PenLine, Settings2, MessagesSquare, List, Minus, Plus, Maximize2, Minimize2, ClipboardCheck } from "@lucide/vue";
import { manuscriptDiscussionHints, manuscriptReview } from "@/utils/manuscriptReview";
import RevisionStudio from "@/components/RevisionStudio.vue";
import PlotEvidence from "@/components/PlotEvidence.vue";
import PlanEvidence from "@/components/PlanEvidence.vue";
import LiteraryReading from "@/components/LiteraryReading.vue";
import DeslopReport from "@/components/DeslopReport.vue";
import AuthorialShadowReport from "@/components/AuthorialShadowReport.vue";
import AuthorialContractPanel from "@/components/AuthorialContractPanel.vue";
import StyleCharacterPanel from "@/components/StyleCharacterPanel.vue";
import ContractAcceptanceReport from "@/components/ContractAcceptanceReport.vue";
import CandidateAdjudication from "@/components/CandidateAdjudication.vue";
import WorldEvidence from "@/components/WorldEvidence.vue";
import WorldMemory from "@/components/WorldMemory.vue";
import ChapterLedger from "@/components/ChapterLedger.vue";
import type { WorldConflict } from "@/api/types";
import WritingPanel from "@/components/WritingPanel.vue";
import LoadingState from "@/components/LoadingState.vue";
import ProjectNav from "@/components/ProjectNav.vue";
import CreativeFeedbackPanel from "@/components/CreativeFeedbackPanel.vue";
import { creativeFeedbackKey, useCreativeFeedback } from "@/composables/useCreativeFeedback";
import type {
  AlertsResponse,
  AssistantApplyResult,
  AssistantApplySelectedResponse,
  AssistantClarifyCandidate,
  AssistantProposal,
  AssistantRollbackBatchResult,
  AssistantRollbackMode,
  AssistantRollbackResult,
  AssistantRestoreResult,
  AssistantSnapshot,
  AssistantSnapshotGroup,
  AssistantReviewRecord,
  AssistantVersion,
  AuthorRunResult,
  ExportFormat,
  PreflightReport,
  BibleForeshadow,
  DistillJob,
  ForeshadowEntry,
  ForeshadowKgLinkage,
  ForeshadowKgResolvable,
  ForeshadowPlanResponse,
  GeneratePlan,
  GenerationEditCascade,
  GenerationMaterialFootnote,
  GenerationOutlineChapter,
  GenerationOutlineNotice,
  Graph,
  KgMergeResult,
  KgRebuildResult,
  KgCharacterRenameResult,
  KgStatus,
  LensArchiveItem,
  LensArchiveResponse,
  LlmConfig,
  NarrativeTier,
  StyleEngineBook,
  StyleEngineStatus,
  NovelOut,
  PlotBible,
  ProjectOut,
  ReferenceCutoff,
  StoryCardKind,
  StoryCardKindSpec,
  StoryCardOut,
  StyleDistillSummary,
  StyleRepairPlan,
  WorldBackground,
} from "@/api/types";
import DistillProgress from "@/components/DistillProgress.vue";
import RoleplayPanel from "@/components/RoleplayPanel.vue";
import type { CutoffInputs } from "@/utils/referenceBoundary";
import { buildStructureNotices } from "@/utils/structureStatus.js";
import { plotholeText } from "@/utils/kgNode";
import { useModalResize } from "@/utils/useModalResize";
import { fmtDateTime as fmtDateTimeShared } from "@/utils/datetime";
import type { StructureNotice } from "@/utils/structureStatus.js";

const route = useRoute();
const router = useRouter();
const projectId = Number(route.params.id);
const {status:storyCheckStatus,afterChapter}=useStoryCheck(projectId);

const project = ref<ProjectOut | null>(null);
const projectLoading = ref(true);
const loadError = ref<string | null>(null);
const actionNotice = ref<{
  kind: "ok" | "err";
  text: string;
  /** 时间线闸门的一键动作；只在 needs_planning / plan_exhausted 时出现。 */
  fix?: PlanGateStatus | null;
} | null>(null);
const novels = ref<NovelOut[]>([]);
const novelsError = ref<string | null>(null);

function showActionError(action: string, err: unknown) {
  const status = planGateStatus(err);
  actionNotice.value = {
    kind: "err",
    text: `${action}：${errorText(err)}`,
    fix:
      status === "needs_planning" || status === "plan_exhausted"
        ? status
        : null,
  };
}

const noticeFixBusy = ref(false);
const noticeFixLabel = computed(() => {
  if (actionNotice.value?.fix === "needs_planning") return "重新规划并重试";
  if (actionNotice.value?.fix === "plan_exhausted") return "让助手扩展章纲";
  return "";
});

/** 工作台侧的一键动作：重规划后自动重试生成；规划写完则交给助手扩展。 */
async function runNoticeFix(): Promise<void> {
  const fix = actionNotice.value?.fix;
  if (!fix || noticeFixBusy.value) return;
  if (fix === "plan_exhausted") {
    actionNotice.value = null;
    // 章纲页是隐藏页；「扩展规划」已经是 agent 的 propose_action 能力。
    // 交给助手（预填问题）比把作者丢到一个陌生页面更符合三页形态。
    askAssistant("剧情计划用完了，帮我扩展章纲，追加几个剧情点。");
    return;
  }
  noticeFixBusy.value = true;
  try {
    await api.planTimeline(projectId);
    actionNotice.value = null;
    await runGenerate();
  } catch (err) {
    showActionError("重新规划失败", err);
  } finally {
    noticeFixBusy.value = false;
  }
}

/**
 * 把一件事交给助手：跳助手页并预填问题（不自动发送）。
 *
 * 为什么不是继续跳隐藏页：这些能力 agent 已经能查 / 能提卡（图谱冲突、
 * 提炼文风、清洗语料、扩展规划…），作者不需要知道它们原来在哪个页面。
 * 预填而不是自动发送，是留给作者确认措辞与上下文的机会。
 */
function askAssistant(text: string): void {
  void router.push({
    path: `/projects/${projectId}/assistant`,
    query: { ask: text },
  });
}

function reviewInAssistant(draft: string) {
  void router.push({ path: `/projects/${projectId}/assistant`, state: { manuscriptDraft: draft } });
}

function discussContinuityFinding(
  review: NonNullable<GenerationQuality["chapter_evidence"]>["continuity_review"],
  finding: {
    kind: string;
    severity: string;
    reason: string;
    prior_sources: Array<{ paragraph: number; quote: string }>;
    sources: Array<{ paragraph: number; quote: string }>;
  },
): void {
  if (!review || !finding) return;
  const prior = finding.prior_sources?.map(source =>
    `前章第${source.paragraph}段「${source.quote}」`).join("；") || "无前章引文";
  const current = finding.sources?.map(source =>
    `本章第${source.paragraph}段「${source.quote}」`).join("；") || "无本章引文";
  reviewInAssistant(
    `只核对这条跨章连续性疑点，先不要改正文。\n问题类型：${finding.kind}；严重度：${finding.severity}\n` +
    `${finding.reason}\n${prior}\n${current}\n` +
    "请判断这是明确矛盾、合理省略还是证据不足，并说明需要保留或补充哪条事实。若需要返修，只提出局部方案，不要直接改写全文。",
  );
}

async function decideContinuityFinding(
  review: NonNullable<GenerationQuality["chapter_evidence"]>["continuity_review"],
  finding: { id: string },
  decision: "accepted" | "revise" | "rejected",
): Promise<void> {
  const segment = readingSegment.value;
  if (!review || !segment?.id || !segment.text_version || !finding.id) return;
  try {
    const result = await api.decideContinuity(
      projectId, segment.id, finding.id, decision, segment.text_version,
    );
    await loadGenerations();
    if (decision === "revise" && result.repair_prompt) reviewInAssistant(result.repair_prompt);
  } catch (error) {
    actionNotice.value = { kind: "err", text: `连续性裁决未保存：${errorText(error)}` };
  }
}

// 写作台也要保留“验收 → 讨论 → 决定”的作者信号。反馈仍写入同一个账本，
// 这样作者从正文页做的决定会和助手页看到的历史保持一致。
const feedbackStore = useCreativeFeedback(
  projectId,
  () => String(readingSegment.value?.id ?? '') + ':' + (readingSegment.value?.text_version ?? ''),
  (draft) => {
    const notes = activeReview.value?.issues.map(c => c.detail).join(" / ");
    reviewInAssistant(notes ? draft + "\n待核对：" + notes.slice(0, 350) : draft);
    return "已带到助手，先讨论方案，确认后再改正文。";
  },
  () => null,
);
provide(creativeFeedbackKey, feedbackStore);

// 当前生效的 LLM 渠道（工作台徽标，点击去模型设置）
const llmConfig = ref<LlmConfig | null>(null);

// 向导步骤
const STEPS = [
  "参考语料",
  "类型",
  "风格",
  "大概内容",
  "构思剧情",
  "生成控制台",
  "知识图谱",
] as const;
const step = ref(1);
const maxStep = ref(1);

/**
 * 批次一过渡入口：导航收敛为「写作 / 助手」后不再常驻的页面。
 *
 * 这些页面的路由与组件都保留（外部书签、助手深链仍可直达），只是不再
 * 出现在导航里。批次三（助手页改版）完成后，删除本常量与页头
 * `.more-pages` 的 `<details>` 块即可下线，不需要动路由。
 *
 * 2026-12-09 再收敛：只留「章纲 / 知识图谱 / 项目资产」三条。
 * 摘要、人物模板、角色卡、力量体系、副本、方法包、素材包都从「项目资产」
 * 进——那里本来就是它们的统一入口，不必在菜单里再铺一遍。
 */
const MORE_PAGES = [
  { path: "outline", label: "章纲" },
  { path: "kg", label: "知识图谱" },
  { path: "assets", label: "项目资产" },
] as const;

/** 短篇没有章：与旧 ProjectNav 的过滤口径一致，不显示章纲入口。 */
const morePages = computed(() => {
  const isShort = project.value?.work_type === "short";
  return MORE_PAGES.filter((p) => !(isShort && p.path === "outline")).map((p) => ({
    to: `/projects/${projectId}/${p.path}`,
    label: p.label,
  }));
});

/**
 * 写作面板（右侧抽屉）。
 *
 * 为什么工作台也要有它：改造后主区只留「书头 + 正文 + 待处理」，
 * 真正的生成 / 就地修改都在面板里做——与助手页共用同一个组件，
 * 不维护第二套写作 UI。
 */
const writingOpen = ref(false);
/** B18：从文游「送入正文」带来的回合 id（`?theatre_round=`）。 */
const writingTheatreRound = ref<number | null>(null);

function consumeTheatreRound(): void {
  const raw = route.query.theatre_round;
  const value = Number(Array.isArray(raw) ? raw[0] : raw);
  if (!Number.isFinite(value) || value <= 0) return;
  writingTheatreRound.value = value;
  writingMode.value = "view";
  writingOpen.value = true;
}
const writingMode = ref<"view" | "continue" | "regenerate">("view");
const writingSegmentNo = ref<number | null>(null);
const writingRunKey = ref(0);
const writingInstruction = ref("");
const writingExpectedChapter = ref<number | null>(null);
const writingResumeRunId = ref<number | null>(null);

/**
 * 设定抽屉是否打开。
 *
 * 改造前 7 个步骤是「必须按顺序走」的向导；现在它们是抽屉里的分页，
 * 默认关闭——打开页面先看到写作台，而不是「第 1 步：参考语料」。
 */
const settingsOpen = ref(false);

/** 全部已写正文的字数（书头显示「12 段 · 3.6 万字」）。 */
const totalChars = computed(() =>
  generations.value.reduce((sum, g) => sum + (g.text ?? "").length, 0),
);

/** 从写作台的 chip 进抽屉，并直接定位到对应分页。 */
function openSettings(target: number): void {
  step.value = target;
  settingsOpen.value = true;
  if (target === 1) {
    void loadVoiceCards();
    void loadSceneTypes();
  }
}

/** 主按钮：先开面板，由作者确认参数后再生成（不直接烧 token）。 */
function openWritingPanel(mode: "view" | "continue" = "view", instruction = "", expectedChapter: number | null = null, resumeRunId: number | null = null): void {
  writingMode.value = mode;
  writingSegmentNo.value = mode === "view" ? readingSegment.value?.segment_no ?? null : null;
  writingInstruction.value = instruction;
  writingExpectedChapter.value = expectedChapter;
  writingResumeRunId.value = resumeRunId;
  writingRunKey.value += 1;
  writingOpen.value = true;
}

function closeWritingPanel(): void {
  writingOpen.value = false;
}

/** 面板里生成完 / 改完正文：刷新段列表与看板，不重载整页。 */
async function onWritingUpdated(): Promise<void> {
  await Promise.all([loadGenerations(), loadPlan()]);
}

// 选择态
const selectedRefs = ref<number[]>([]);
// 书级事实（项目设置）：事实来源书 / 续写书。存成字符串以配合 <select> 的
// "" = 不限/原创；保存时再转成 number | null（null 在 API 里就是「清空」）。
const activeNovelChoice = ref<string>("");
const continuationNovelChoice = ref<string>("");
const bookSaving = ref(false);
// 只能从本项目已选的参考语料里挑（服务端按 reference_novel_ids 校验可写范围）。
const bookOptions = computed(() => {
  const ids = new Set(selectedRefs.value);
  return novels.value.filter((n) => ids.has(n.id));
});

/** 语料 id 列表 → 书名列表（id 是内部主键，不直接摆给用户看）。 */
function novelTitlesOf(ids: number[] | null | undefined): string {
  if (!ids?.length) return "未记录";
  const titles = ids.map((id) => novels.value.find((n) => n.id === id)?.title || "未命名语料");
  return titles.join("、");
}

// ===== 角色对话板块 =====
// 不占向导步骤：它是与「写正文」并列的一件事，产物是对话记录。
// 与续写共用同一条可见性边界（reference_cutoffs），入口单独开一个开关。
const roleplayOpen = ref(false);
// 每本参考书「故事进行到第几章」。角色对话 / 续写共用这份边界。
const cutoffInputs = ref<CutoffInputs>({});
// 各本书的章节上限（来自 GET /api/novels 的 max_chapter_no）。
const novelChapterMax = computed<Record<number, number>>(() => {
  const map: Record<number, number> = {};
  for (const n of novels.value) map[n.id] = n.max_chapter_no ?? 0;
  return map;
});
const GENRES = ["科幻", "都市", "悬疑", "言情", "奇幻", "仙侠", "历史", "游戏"];
// 文风是「怎么写」，不是「投哪个平台」：按语言质感 / 语气调性 / 叙事驱动三类给具体项。
const STYLES = [
  "质朴平实", "明快爽利", "华丽繁复", "冷峻克制", "典雅古韵", "含蓄留白",
  "幽默诙谐", "辛辣讽刺", "温情治愈", "暗黑沉重",
  "悬疑烧脑", "热血燃向",
];

// 构思
const proposing = ref(false);
const proposals = ref<string[]>([]);
const proposalNote = ref<string | null>(null);
const proposingErr = ref<string | null>(null);
const asking = ref(false);
const questions = ref<string[]>([]);
const questionNote = ref<string | null>(null);
const answers = reactive<Record<string, string>>({});
const buildingBible = ref(false);
const bible = ref<PlotBible | null>(null);

// ===== plot_bible 级联协议编辑（kg-cascade-protocol） =====
// 用户在 bible 卡片点「编辑」→ JSON 模态 → apply 走新端点（写 revision +
// 扫冲突）→ 响应里的 conflicts 一次性 toast 展示。改动覆盖本地 bible ref
// 但不重抽旧段（事实不能改写），下次生成自动用新 bible。
const bibleEditOpen = ref(false);
const bibleEditText = ref("");
const bibleEditNote = ref("");
const bibleEditBusy = ref(false);
const bibleEditErr = ref<string | null>(null);
const bibleEditResult = ref<{
  revision_no: number;
  diff_added: number;
  diff_removed: number;
  diff_changed: number;
  conflicts: { kind: string; kg_key: string; kg_value: string; bible_field: string; bible_value: string }[];
  warnings: { path: string; disposition: string; message: string }[];
} | null>(null);
const bibleRevisions = ref<{ revision_no: number; created_at: string | null; note: string | null; conflicts_count: number }[]>([]);
const bibleRevisionsOpen = ref(false);

function openBibleEditor() {
  if (!bible.value) return;
  bibleEditText.value = JSON.stringify(bible.value, null, 2);
  bibleEditNote.value = "";
  bibleEditErr.value = null;
  bibleEditResult.value = null;
  bibleEditOpen.value = true;
}

async function loadBibleRevisions() {
  try {
    const r = await api.listBibleRevisions(projectId);
    bibleRevisions.value = r.revisions.map((x) => ({
      revision_no: x.revision_no,
      created_at: x.created_at,
      note: x.note,
      conflicts_count: x.conflicts_count,
    }));
  } catch (e) {
    bibleRevisions.value = [];
  }
  bibleRevisionsOpen.value = true;
}

async function applyBibleEdit() {
  bibleEditBusy.value = true;
  bibleEditErr.value = null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(bibleEditText.value);
  } catch (e) {
    bibleEditErr.value = `JSON 解析失败：${e instanceof Error ? e.message : String(e)}`;
    bibleEditBusy.value = false;
    return;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    bibleEditErr.value = "bible 必须是 JSON 对象（不是数组/标量）";
    bibleEditBusy.value = false;
    return;
  }
  try {
    const r = await api.applyBible(projectId, parsed as Record<string, unknown>,
                                    bibleEditNote.value || null);
    // 立即覆盖本地 bible（不在 response 拿——拿 revision_no/diff/conflicts）
    bible.value = parsed as PlotBible;
    bibleEditResult.value = {
      revision_no: r.revision_no,
      diff_added: Object.keys(r.diff.added).length,
      diff_removed: Object.keys(r.diff.removed).length,
      diff_changed: Object.keys(r.diff.changed).length,
      conflicts: r.conflicts,
      warnings: r.warnings ?? [],
    };
    // 同步 project.plot_bible（KG 工作台读它）
    if (project.value) {
      project.value = { ...project.value, plot_bible: parsed as PlotBible };
    }
    bibleEditOpen.value = false;  // 关闭编辑弹窗，toast 接管
  } catch (e) {
    bibleEditErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    bibleEditBusy.value = false;
  }
}

function dismissBibleResult() {
  bibleEditResult.value = null;
}

// ===== 角色改名（只允许影响不大的改名）=====
// 口径：旧名从未出现在正文，或只出现在最后一段且 ≤3 次。后端算覆盖并回执；
// 拒绝也返回 200 + ok=false，这里原样展示原因和替代路径，不吞掉。
const renameOpen = ref(false);
const renameOld = ref("");
const renameNew = ref("");
const renameBusy = ref(false);
const renameErr = ref<string | null>(null);
const renameResult = ref<KgCharacterRenameResult | null>(null);

function openRename(oldName: string) {
  renameOpen.value = true;
  renameOld.value = oldName;
  renameNew.value = "";
  renameErr.value = null;
  renameResult.value = null;
}

async function submitRename() {
  const next = renameNew.value.trim();
  if (!next) return;
  renameBusy.value = true;
  renameErr.value = null;
  renameResult.value = null;
  try {
    const r = await api.renameBibleCharacter(projectId, renameOld.value, next);
    renameResult.value = r;
    if (!r.ok) return;
    // 与后端一致地更新本地 bible（不重新拉整项目）
    if (bible.value) {
      const nextBible: PlotBible = JSON.parse(JSON.stringify(bible.value));
      for (const c of nextBible.characters ?? []) {
        if (c.name === renameOld.value) c.name = next;
      }
      for (const rel of nextBible.relationships ?? []) {
        if (rel.a === renameOld.value) rel.a = next;
        if (rel.b === renameOld.value) rel.b = next;
      }
      bible.value = nextBible;
      if (project.value) {
        project.value = { ...project.value, plot_bible: nextBible };
      }
    }
  } catch (e) {
    renameErr.value = errorText(e);
  } finally {
    renameBusy.value = false;
  }
}

// ===== 角色编辑三入口（加 / 删 / 改境界）=====
// 三者都不改已有正文，只改 bible 清册；后端写 revision 并回执。
const charAddOpen = ref(false);
const charAddName = ref("");
const charAddRole = ref("");
const charAddMotivation = ref("");
const charAddBackground = ref("");
const charAddBusy = ref(false);
const charAddErr = ref<string | null>(null);

function openCharAdd() {
  charAddOpen.value = true;
  charAddName.value = "";
  charAddRole.value = "";
  charAddMotivation.value = "";
  charAddBackground.value = "";
  charAddErr.value = null;
  charEditReceipt.value = null;
}

async function submitCharAdd() {
  const name = charAddName.value.trim();
  if (!name) {
    charAddErr.value = "角色名不能为空";
    return;
  }
  const card: Record<string, unknown> = { name };
  if (charAddRole.value.trim()) card.role = charAddRole.value.trim();
  if (charAddMotivation.value.trim()) card.motivation = charAddMotivation.value.trim();
  if (charAddBackground.value.trim()) card.背景 = charAddBackground.value.trim();
  charAddBusy.value = true;
  charAddErr.value = null;
  try {
    await api.addBibleCharacter(projectId, card);
    charAddOpen.value = false;
    await loadProject();
  } catch (e) {
    charAddErr.value = errorText(e);
  } finally {
    charAddBusy.value = false;
  }
}

const realmOpen = ref(false);
const realmName = ref("");
const realmValue = ref("");
const realmBusy = ref(false);
const realmErr = ref<string | null>(null);
const realmOptions = computed<string[]>(() => {
  const raw = bible.value?.realm_order;
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const group of raw as unknown[]) {
    if (Array.isArray(group)) {
      for (const r of group) if (String(r || "").trim()) out.push(String(r).trim());
    } else if (String(group || "").trim()) {
      out.push(String(group).trim());
    }
  }
  return out;
});

function openRealm(name: string) {
  realmOpen.value = true;
  realmName.value = name;
  const card = bible.value?.characters?.find((c) => c.name === name) as
    | { 境界?: string; 修炼?: { 当前境界?: string } }
    | undefined;
  realmValue.value = card?.修炼?.当前境界 || card?.境界 || "";
  realmErr.value = null;
  charEditReceipt.value = null;
}

async function submitRealm() {
  const realm = realmValue.value.trim();
  if (!realm) {
    realmErr.value = "境界不能为空";
    return;
  }
  realmBusy.value = true;
  realmErr.value = null;
  try {
    const r = await api.setBibleCharacterRealm(projectId, realmName.value, realm);
    realmOpen.value = false;
    await loadProject();
    charEditReceipt.value = r.receipt;
  } catch (e) {
    realmErr.value = errorText(e);
  } finally {
    realmBusy.value = false;
  }
}

const delOpen = ref(false);
const delName = ref("");
const delBusy = ref(false);
const delErr = ref<string | null>(null);

function openCharDelete(name: string) {
  delOpen.value = true;
  delName.value = name;
  delErr.value = null;
  charEditReceipt.value = null;
}

async function submitCharDelete() {
  delBusy.value = true;
  delErr.value = null;
  try {
    const r = await api.removeBibleCharacter(projectId, delName.value);
    delOpen.value = false;
    await loadProject();
    charEditReceipt.value = r.receipt;
  } catch (e) {
    delErr.value = errorText(e);
  } finally {
    delBusy.value = false;
  }
}

// 编辑回执（改名以外的加 / 删 / 改境界）要在页面上留一句：
// 角色标签只显示「名字 · 身份」，境界是否写进、清册是否删空都看不出来，
// 只关弹窗会让用户以为「点了但没生效」。
const charEditReceipt = ref<string | null>(null);

// 生成前的「让模型出方案」回调后回填
function pickProposal(text: string) {
  premiseDraft.value = text;
  proposals.value = [];
}

// 大概内容草稿（PATCH 后才进 project.premise）
const premiseDraft = ref("");

// —— 标题可编辑（#21）——
const editingTitle = ref(false);
const titleDraft = ref("");
function startEditTitle() {
  if (!project.value) return;
  titleDraft.value = project.value.title;
  editingTitle.value = true;
}
async function saveTitle() {
  actionNotice.value = null;
  if (!project.value) return;
  const t = titleDraft.value.trim();
  editingTitle.value = false;
  if (!t || t === project.value.title) return;
  try {
    project.value = await api.patchProject(projectId, { title: t });
  } catch (err) {
    showActionError("标题保存失败", err);
  }
}

// 生成
const generationLength = ref(3000);
/** 伏笔节奏开关：off=不注入 / auto=按规划器现算 / manual=按台账作者设置。 */
type ForeshadowMode = "auto" | "manual" | "off";
const FORESHADOW_MODE_KEY = "writer.foreshadowMode";
const foreshadowMode = ref<ForeshadowMode>(
  (() => {
    const saved = localStorage.getItem(FORESHADOW_MODE_KEY);
    return saved === "off" || saved === "manual" || saved === "auto" ? saved : "auto";
  })(),
);
function saveForeshadowMode(): void {
  localStorage.setItem(FORESHADOW_MODE_KEY, foreshadowMode.value);
}
const streaming = ref(false);
const streamedText = ref("");
const liveBox = ref<HTMLElement | null>(null);
// —— 作者 Agent：大纲 → 写手 → 助理终审（异步任务） ——
const authorRunning = ref(false);
const authorStage = ref("");
const authorResult = ref<AuthorRunResult | null>(null);
const reviewHistory = ref<AssistantReviewRecord[]>([]);

async function loadReviewHistory() {
  try {
    const res = await api.listAssistantReviews(projectId, 10);
    reviewHistory.value = res.items || [];
  } catch {
    reviewHistory.value = [];
  }
}
const generations = ref<
  {
    id: number;
    chapter_range?: string | null;
    segment_no: number;
    text: string | null;
    text_version?: string;
    chars?: number;
    quality?: GenerationQuality | null;
    /** 本章素材脚注（真正拼进提示词的具体素材）；空数组 = 本章没用素材。 */
    materials: GenerationMaterialFootnote[];
  }[]
>([]);
const generationsLoading = ref(false);
const generationsError = ref<string | null>(null);
const lastText = ref<string | null>(null);
const latestGeneration = computed(() => generations.value[generations.value.length - 1] ?? null);
const previewText = computed(() => {
  if (streaming.value) return streamedText.value;
  return lastText.value || latestGeneration.value?.text || "";
});
const previewTitle = computed(() => {
  if (streaming.value) return "正在生成的正文";
  if (lastText.value) return "本次生成内容";
  return latestGeneration.value ? `第 ${latestGeneration.value.segment_no} 段` : "等待第一段正文";
});

/**
 * 阅读区（2026-12-08 阅读化）：左侧章节目录 + 右侧正文。
 *
 * 为什么改：写作台的「最近正文」此前只给最新 400 字，作者想重读某一段
 * 必须开写作面板再翻；现在像阅读器一样按段点开就读，改字仍走面板。
 * `readingSegmentNo` 为 null 时默认落在最新一段。
 */
const readingSegmentNo = ref<number | null>(null);
const readingList = computed(() =>
  [...generations.value].sort((a, b) => a.segment_no - b.segment_no),
);
const readingSegment = computed(() => {
  const list = readingList.value;
  if (!list.length) return null;
  if (readingSegmentNo.value == null) return list[list.length - 1];
  return (
    list.find((g) => g.segment_no === readingSegmentNo.value)
    ?? list[list.length - 1]
  );
});
function selectReadingSegment(segmentNo: number): void {
  readingSegmentNo.value = segmentNo;
}
function openMemorySource(id: number): void {
  const source = readingList.value.find(g => g.id === id);
  if (source) selectReadingSegment(source.segment_no);
}

const reviews = computed(() => readingList.value.map(g => manuscriptReview(g, feedbackStore.byTarget.value)));
const activeReview = computed(() => reviews.value.find(r => r.segment.id === readingSegment.value?.id));
const pendingReviews = computed(() => reviews.value.filter(r => r.pending));
const nextReview = computed(() => pendingReviews.value.find(r => r.segment.segment_no > (readingSegment.value?.segment_no ?? 0))
  ?? pendingReviews.value.find(r => r.segment.id !== readingSegment.value?.id));
const readerSize = ref(18);
const studio = ref<InstanceType<typeof RevisionStudio>>();
async function tryWorldRevision(issue: WorldConflict) {
  const previous = readingSegment.value;
  const signature = previous?.quality?.world_state?.signature;
  if (!signature || !previous?.text_version || streaming.value) return;
  await loadGenerations();
  const current = readingSegment.value;
  if (generationsError.value || streaming.value || current?.id !== previous.id) return;
  const report = current.quality?.world_state;
  if (current.text_version !== previous.text_version || report?.signature !== signature
    || !report.conflicts?.some(c => c.before.start === issue.before.start && c.before.chapter === issue.before.chapter
      && c.after.start === issue.after.start && c.after.quote === issue.after.quote)) {
    actionNotice.value = {kind: "err", text: "场记或正文已更新，请重新核对原文。"};
    return;
  }
  studio.value?.fromDiscussion(`仅试改本章「${issue.after.quote}」附近的连续性疑点。对照第${issue.before.chapter}章「${issue.before.quote}」。先核实有无合理过渡，保留其余情节，不凭空添加前史。`);
}
async function tryPlanRevision(item: PlanProgressItem) {
  const current = readingSegment.value?.id;
  if (!item.source_id || !item.proposal || streaming.value) return;
  await loadGenerations();
  if (generationsError.value || streaming.value || readingSegment.value?.id !== current) return;
  const latest = latestGeneration.value;
  const verified = latest?.quality?.plan_progress?.items?.find(i => i.id === item.id);
  const source = readingList.value.find(g => g.id === item.source_id);
  if (!source?.text_version || latest?.id !== current || verified?.source_id !== item.source_id
    || verified?.proposal?.revision !== item.proposal.revision) {
    actionNotice.value = {kind: "err", text: "稿件或处理方案已更新，请重新核对总纲建议。"};
    return;
  }
  selectReadingSegment(source.segment_no);
  await nextTick();
  if (readingSegment.value?.id !== source.id || readingSegment.value.text_version !== source.text_version) return;
  studio.value?.fromDiscussion(`仅试改第${item.chapter}章中「${item.quote}」附近的内容，保留其余情节。原定目标是「${item.goal}」。建议尝试：${item.proposal.revise.action}`);
}
async function resumeDiscussion() {
  const pending = window.history.state?.revisionDraft;
  if (!pending || pending.projectId !== projectId || generationsError.value ||
      route.path !== `/projects/${projectId}` || typeof pending.instruction !== "string") return;
  const { revisionDraft, ...rest } = window.history.state;
  window.history.replaceState(rest, "");
  const target = readingList.value.find(g => g.id === pending.id);
  if (!target?.text_version || target.text_version !== pending.version || streaming.value) {
    actionNotice.value = {kind: "err", text: "正文已变化或正在写作，请返回讨论重新选择段落。"};
    return;
  }
  settingsOpen.value = roleplayOpen.value = focusReading.value = false;
  selectReadingSegment(target.segment_no);
  await nextTick();
  if (readingSegment.value?.id === target.id && readingSegment.value.text_version === target.text_version) {
    studio.value?.fromDiscussion(pending.instruction);
  }
}
const cover = ref("");
const manuscript = ref<HTMLElement>();
const excerpt = ref("");
const reviewSummary = computed(() => activeReview.value?.results.filter(c => c.state !== "issue") ?? []);
function readPreferences() {
  if (project.value) cover.value = coverName(project.value);
  try {
    const size = Number(localStorage.getItem("reader:font"));
    if (Number.isInteger(size) && size >= 14 && size <= 26) readerSize.value = size;
  } catch { /* 浏览器禁用本地存储 */ }
}
watch(project, readPreferences);
onMounted(readPreferences);
onActivated(readPreferences);
watch(readerSize, size => {
  try { localStorage.setItem("reader:font", String(size)); } catch { /* 本次阅读生效 */ }
});

function captureExcerpt() {
  const selection = window.getSelection();
  const el = manuscript.value;
  excerpt.value = !streaming.value && el && selection && !selection.isCollapsed
    && el.contains(selection.anchorNode) && el.contains(selection.focusNode)
    ? selection.toString().trim() : "";
}
function discussExcerpt() {
  if (!readingSegment.value || !excerpt.value || streaming.value) return;
  const quote = Array.from(excerpt.value);
  const label = quote.length > 1200 ? "选段前 1200 字" : "选段";
  reviewInAssistant(`只讨论第 ${readingSegment.value.segment_no} 段，先别改正文。请针对这处文字，给出两种写法并说明各自的取舍。\n${label}：\n${quote.slice(0, 1200).join("")}`);
  excerpt.value = "";
}
function stopSelection() {
  document.removeEventListener("selectionchange", captureExcerpt);
  excerpt.value = "";
}
onMounted(() => document.addEventListener("selectionchange", captureExcerpt));
onActivated(() => document.addEventListener("selectionchange", captureExcerpt));
onDeactivated(stopSelection);
onUnmounted(stopSelection);
watch([readingSegment, streaming, manuscript], () => { excerpt.value = ""; });
const undoableRevision = computed(() => snapshotList.value.find(s =>
  s.undoable && s.generation_id === readingSegment.value?.id && s.after_hash === readingSegment.value?.text_version,
));
async function afterRevision(errors: string[]) {
  actionNotice.value = errors.length
    ? {kind: "err", text: "正文已保存，配套更新未完成：" + errors.join(" / ")}
    : {kind: "ok", text: "已采纳候选稿，可在审阅栏撤销本次修改。"};
  await Promise.all([loadGenerations(), loadSnapshots(), loadPlan(), feedbackStore.load()]);
}
function revealActive(el: unknown) {
  if (!(el instanceof HTMLElement) || !el.classList.contains("on")) return;
  const list = el.parentElement;
  if (!list) return;
  const item = el.getBoundingClientRect(), box = list.getBoundingClientRect();
  if (item.left < box.left || item.right > box.right) list.scrollLeft += item.left - box.left;
  if (item.top < box.top || item.bottom > box.bottom) list.scrollTop += item.top - box.top;
}
const focusReading = ref(false);
const { error: feedbackError, loading: feedbackLoading } = feedbackStore;

function discussSegment() {
  const item = activeReview.value;
  if (!item) return;
  const hints = manuscriptDiscussionHints(item);
  reviewInAssistant(`只讨论第 ${item.segment.segment_no} 段，先别改正文。请结合原文给出两个修改方向，说明各自的取舍。${hints ? "\n待核对：\n" + hints : ""}`);
}

// 阅读区展开/收起（默认给足高度，长文可一键全展开，不再被小框憋住）
const expandLive = ref(false);
const expandedSegs = reactive<Record<number, boolean>>({});
function toggleSeg(id: number) {
  expandedSegs[id] = !expandedSegs[id];
}

// —— 章节素材脚注 ——
// 生成这段时真正拼进提示词的具体素材（后端 `generations.materials_json` 快照）。
// 只做「可追溯」：正文一个字不改，作者能点回来源核对。空数组 = 本章没用素材，
// 不渲染空抽屉（与「用了但没记」区分开）。
const expandedFootnotes = reactive<Record<number, boolean>>({});
function toggleFootnote(id: number) {
  expandedFootnotes[id] = !expandedFootnotes[id];
}
/** 单条脚注的就地展开（看摘要）；与「整块展开」分开，避免一次铺开 8 条摘要。 */
const expandedFootnoteItems = reactive<Record<string, boolean>>({});
function toggleFootnoteItem(segmentId: number, materialId: number) {
  const key = `${segmentId}:${materialId}`;
  expandedFootnoteItems[key] = !expandedFootnoteItems[key];
}
function footnoteYear(year: number | null): string {
  return year ? `${year} 年` : "年份未知";
}
/** 脚注来源行：渠道 + 分类；两样都没有就返回空串（不摆空标签）。 */
function footnoteSource(item: GenerationMaterialFootnote): string {
  return [item.provider, item.category].filter(Boolean).join(" · ");
}
/**
 * 跳到素材包页并按这条素材的标题筛选。
 *
 * 为什么按标题而不是 id：素材包页的筛选接口只认 `q`（标题/摘要/用途），
 * 没有按 id 定位的入口；标题是脚注里唯一稳定且人能认的键。手动素材没有
 * URL 时，这条跳转就是唯一的追溯路径。
 */
function openFootnoteMaterial(item: GenerationMaterialFootnote): void {
  const query = item.title ? { q: item.title } : {};
  void router.push({ path: `/projects/${projectId}/materials`, query });
}

// 一次生成段数（#22）
const chaptersPerGen = ref(1);
const batchCount = ref(0);

// 分页（#23）
const pageSize = ref(5);
const page = ref(1);
const totalPages = computed(() =>
  Math.max(1, Math.ceil(generations.value.length / pageSize.value)),
);
const pagedGens = computed(() => {
  const start = (page.value - 1) * pageSize.value;
  return generations.value.slice(start, start + pageSize.value);
});

// 单段重生成（#24）
const regenState = ref<Record<number, { text: string; loading: boolean }>>({});

// 标记完成（#25 保存）
const completed = computed(() => project.value?.status === "completed");
async function toggleComplete() {
  actionNotice.value = null;
  if (!project.value) return;
  const next = completed.value ? "generating" : "completed";
  try {
    project.value = await api.patchProject(projectId, { status: next });
  } catch (err) {
    showActionError("项目状态保存失败", err);
  }
}

// 图谱
const kgSource = ref<string>("generated");
const graph = ref<Graph | null>(null);
const buildingKg = ref(false);
const kgMsg = ref<string | null>(null);
// 图谱提示条的色级：'' 未设（回退 info）| ok | warn | err。语义色，不写死 hex。
const kgMsgLevel = ref<"" | "ok" | "warn" | "err">("");
// 第 6 步（生成 / 重生成）专用的簿记提示：与第 7 步 kgMsg 分开，
// 否则第 7 步的图加载报错会串到第 6 步，反之亦然。
const genKgMsg = ref<string | null>(null);
const genKgLevel = ref<"" | "ok" | "warn" | "err">("");

const characters = ref<{ id: number; props: any; first_chapter?: number | null }[]>([]);
const plotholes = ref<{ id: number; props: any; first_chapter?: number | null }[]>([]);

async function patch(partial: Record<string, unknown>) {
  const updated = await api.patchProject(projectId, partial as any);
  project.value = updated;
  return updated;
}

async function loadProject() {
  try {
    project.value = await api.getProject(projectId);
    selectedRefs.value = (project.value.reference_novel_ids as number[]) || [];
    activeNovelChoice.value = project.value.active_novel_id != null
      ? String(project.value.active_novel_id) : "";
    continuationNovelChoice.value = project.value.continuation_novel_id != null
      ? String(project.value.continuation_novel_id) : "";
    const inputs: CutoffInputs = {};
    for (const item of project.value.reference_cutoffs ?? []) {
      if (typeof item.novel_id === "number" && typeof item.chapter === "number") {
        inputs[item.novel_id] = item.chapter;
      }
    }
    cutoffInputs.value = inputs;
    premiseDraft.value = project.value.premise || "";
    generationLength.value = project.value.generation_length || 3000;
    bible.value = (project.value.plot_bible as PlotBible) || null;
  } catch (err) {
    loadError.value = errorText(err);
  }
}

async function loadNovels() {
  novelsError.value = null;
  try {
    novels.value = await api.listNovels();
  } catch (err) {
    novels.value = [];
    novelsError.value = errorText(err);
  }
}

async function loadGenerations() {
  generationsLoading.value = true;
  generationsError.value = null;
  try {
    const gens = await api.listGenerations(projectId);
    generations.value = gens.map((g) => ({
      id: g.id,
      chapter_range:g.chapter_range,
      segment_no: g.segment_no,
      text: g.text,
      text_version: g.text_version,
      chars: g.chars,
      quality: g.quality,
      materials: g.materials ?? [],
    }));
    if (page.value > totalPages.value) page.value = totalPages.value;
  } catch (err) {
    generationsError.value = errorText(err);
  } finally {
    generationsLoading.value = false;
  }
}

// ==================================================================
// 设定卡（人物 / 场景 / 道具）
// ------------------------------------------------------------------
// 作者亲手维护，改动即时 PATCH 落库；下一次生成由后端
// `generation.story_cards.render_for_project` 注入提示词。
// 字段表由后端 GET 接口下发（kinds[].fields），前端不重复维护一份。
// ==================================================================
const storyCards = ref<StoryCardOut[]>([]);
const storyCardKinds = ref<StoryCardKindSpec[]>([]);
const storyCardsLoading = ref(false);
const storyCardsSyncing = ref(false);
const storyCardsError = ref<string | null>(null);
const storyCardsNotice = ref<string | null>(null);
// 新增按钮的防重复：双击会连发两个 POST，产生两张同名卡（实测踩到）。
const storyCardAdding = reactive<Record<string, boolean>>({});
const storyCardOpen = reactive<Record<number, boolean>>({});
const storyCardGroupOpen = reactive<Record<string, boolean>>({
  character: true,
  faction: false,
  scene: false,
  item: false,
  rule: false,
  custom: false,
});

// ==================================================================
// 设定卡编辑弹窗：列表只展示概览，字段编辑在居中模态卡片里完成。
// ==================================================================
const storyCardEditing = ref<StoryCardOut | null>(null);
const storyCardModalEl = ref<HTMLElement | null>(null);
const {
  style: storyCardModalStyle,
  start: startStoryCardResize,
  reset: resetStoryCardResize,
} = useModalResize(storyCardModalEl);
const storyCardEditBusy = ref(false);
const storyCardEditError = ref<string | null>(null);
const storyCardDraft = reactive<{
  title: string;
  enabled: boolean;
  fields: Record<string, string>;
  rows: { name: string; value: string }[];
}>({ title: "", enabled: true, fields: {}, rows: [] });

function openStoryCardEditor(card: StoryCardOut) {
  storyCardEditing.value = card;
  storyCardDraft.title = card.title;
  storyCardDraft.enabled = card.enabled;
  storyCardDraft.fields = { ...(card.fields ?? {}) };
  storyCardDraft.rows = Object.entries(card.fields ?? {}).map(
    ([name, value]) => ({ name, value: String(value ?? "") }),
  );
  storyCardEditError.value = null;
  closeCardRef();
  resetStoryCardResize();
}

function closeStoryCardEditor() {
  storyCardEditing.value = null;
  storyCardEditError.value = null;
  closeCardRef();
}

function addStoryCardDraftRow() {
  storyCardDraft.rows.push({ name: "", value: "" });
}

function removeStoryCardDraftRow(index: number) {
  storyCardDraft.rows.splice(index, 1);
}

function storyCardDraftFields(): Record<string, string> {
  if (storyCardEditing.value?.kind !== "custom") {
    return { ...storyCardDraft.fields };
  }
  const fields: Record<string, string> = {};
  for (const row of storyCardDraft.rows) {
    const name = row.name.trim();
    if (name) fields[name] = row.value;
  }
  return fields;
}

async function saveStoryCardDraft() {
  const card = storyCardEditing.value;
  if (!card || storyCardEditBusy.value) return;
  storyCardEditBusy.value = true;
  storyCardEditError.value = null;
  try {
    const updated = await api.patchStoryCard(projectId, card.id, {
      title: storyCardDraft.title,
      fields: storyCardDraftFields(),
      enabled: storyCardDraft.enabled,
      expected_version: card.version,
    });
    Object.assign(card, normalizeStoryCard(updated));
    storyCardsNotice.value = "已保存，下一次生成将使用最新设定。";
    closeStoryCardEditor();
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      storyCardEditError.value = "这条约定已在别处更新，当前编辑未保存。请关闭编辑框并重新打开最新版本，再合并修改。";
      await loadStoryCards();
    } else {
      storyCardEditError.value = errorText(err);
    }
  } finally {
    storyCardEditBusy.value = false;
  }
}

/** 列表上的启用开关：只 PATCH enabled，不携带字段，避免误清空自定义卡。 */
async function toggleStoryCard(card: StoryCardOut) {
  const previous = card.enabled;
  try {
    const updated = await api.patchStoryCard(projectId, card.id, {
      enabled: card.enabled,
      expected_version: card.version,
    });
    Object.assign(card, normalizeStoryCard(updated));
  } catch (err) {
    card.enabled = previous;
    if (err instanceof ApiError && err.status === 409) {
      await loadStoryCards();
      storyCardsNotice.value = "这张卡片已在别处更新，切换未生效。已刷新列表，请确认最新状态。";
    } else {
      showActionError("切换设定卡启用状态", err);
    }
  }
}

function storyCardSummary(card: StoryCardOut): string {
  return Object.entries(card.fields ?? {})
    .filter(([, value]) => String(value ?? "").trim())
    .slice(0, 3)
    .map(([key, value]) =>
      `${fieldLabel(card, key)}：${String(value).replace(/\s+/g, " ").slice(0, 28)}`)
    .join(" · ");
}

// ==================================================================
// 卡片引用：从另一张卡复制某个字段的内容
// ------------------------------------------------------------------
// 语义是**一次性复制**，不做动态绑定：复制后两张卡各自独立，改来源不会
// 悄悄影响本卡（避免一处修改引发多处正文变化，排查成本太高）。
// 固定类型按 FIELD_SCHEMA 选字段；自定义卡按用户自拟的字段名选。
// ==================================================================
const refPanelCardId = ref<number | null>(null);
const refSourceCardId = ref<number | null>(null);
const refSourceFieldKey = ref("");
const refTargetFieldKey = ref("");

const refTargetCard = computed(
  () =>
    storyCardEditing.value
    ?? storyCards.value.find((card) => card.id === refPanelCardId.value)
    ?? null,
);

const refSourceCard = computed(
  () => storyCards.value.find((card) => card.id === refSourceCardId.value) ?? null,
);

const refSourceCards = computed(() =>
  storyCards.value.filter((card) => card.id !== refPanelCardId.value),
);

function fieldSpecsFor(kind: StoryCardKind) {
  return storyCardKinds.value.find((item) => item.kind === kind)?.fields ?? [];
}

function fieldLabel(card: StoryCardOut, key: string): string {
  if (card.kind === "custom") return key;
  return fieldSpecsFor(card.kind).find((spec) => spec.key === key)?.label ?? key;
}

/** 来源字段只列有内容的，避免选了之后预览为空、按钮不可点。 */
const refSourceFields = computed(() => {
  const card = refSourceCard.value;
  if (!card) return [];
  if (card.kind === "custom") {
    return Object.entries(card.fields ?? {})
      .filter(([, value]) => String(value).trim())
      .map(([key]) => ({ key, label: key }));
  }
  return fieldSpecsFor(card.kind)
    .filter((spec) => (card.fields?.[spec.key] ?? "").trim())
    .map((spec) => ({ key: spec.key, label: spec.label }));
});

const refTargetFields = computed(() => {
  const card = refTargetCard.value;
  if (!card) return [];
  if (card.kind === "custom") {
    return [
      { key: "__new__", label: "+ 新增字段（用来源字段名）" },
      ...storyCardDraft.rows
        .map((row) => row.name.trim())
        .filter(Boolean)
        .map((name) => ({ key: name, label: name })),
    ];
  }
  return fieldSpecsFor(card.kind).map((spec) => ({
    key: spec.key,
    label: spec.label,
  }));
});

const refPreview = computed(() => {
  const card = refSourceCard.value;
  if (!card || !refSourceFieldKey.value) return "";
  return String((card.fields ?? {})[refSourceFieldKey.value] ?? "");
});

const canApplyRef = computed(
  () =>
    !!(refSourceCard.value
      && refSourceFieldKey.value
      && refTargetFieldKey.value
      && refPreview.value.trim()),
);

function openCardRef(card: StoryCardOut) {
  refPanelCardId.value = card.id;
  refSourceCardId.value = null;
  refSourceFieldKey.value = "";
  refTargetFieldKey.value = card.kind === "custom" ? "__new__" : "";
}

function closeCardRef() {
  refPanelCardId.value = null;
  refSourceCardId.value = null;
  refSourceFieldKey.value = "";
  refTargetFieldKey.value = "";
}

function onRefSourceChange() {
  refSourceFieldKey.value = "";
  refTargetFieldKey.value = refTargetCard.value?.kind === "custom" ? "__new__" : "";
}

async function applyCardRef() {
  const target = storyCardEditing.value;
  const source = refSourceCard.value;
  const sourceKey = refSourceFieldKey.value;
  const targetKey = refTargetFieldKey.value;
  if (!target || !source || !sourceKey || !targetKey || !canApplyRef.value) return;
  const value = String((source.fields ?? {})[sourceKey] ?? "");

  if (target.kind === "custom") {
    if (targetKey === "__new__") {
      storyCardDraft.rows.push({ name: fieldLabel(source, sourceKey), value });
    } else {
      const row = storyCardDraft.rows.find((item) => item.name === targetKey);
      if (!row) return;
      if (row.value.trim() && row.value !== value
          && !window.confirm(`「${targetKey}」已有内容，用来源卡片的内容覆盖？`)) {
        return;
      }
      row.value = value;
    }
  } else {
    const current = String(storyCardDraft.fields[targetKey] ?? "").trim();
    if (current && current !== value
        && !window.confirm(`「${fieldLabel(target, targetKey)}」已有内容，用来源卡片的内容覆盖？`)) {
      return;
    }
    storyCardDraft.fields[targetKey] = value;
  }

  storyCardsNotice.value = `已从「${source.title || storyCardGroupLabel(source.kind)}」复制到编辑中的卡片，保存后生效。`;
  closeCardRef();
}

const storyCardGroups = computed(() =>
  storyCardKinds.value.map((spec) => ({
    ...spec,
    cards: storyCards.value
      .filter((card) => card.kind === spec.kind)
      .slice()
      .sort((a, b) => (a.sort_order - b.sort_order) || (a.id - b.id)),
  })),
);

const enabledStoryCardCount = computed(
  () => storyCards.value.filter((card) => card.enabled).length,
);

function normalizeStoryCard(card: StoryCardOut): StoryCardOut {
  const spec = storyCardKinds.value.find((item) => item.kind === card.kind);
  const fields: Record<string, string> = {};
  for (const field of spec?.fields ?? []) fields[field.key] = "";
  return { ...card, fields: { ...fields, ...(card.fields ?? {}) } };
}

async function loadStoryCards() {
  storyCardsLoading.value = true;
  storyCardsError.value = null;
  try {
    const resp = await api.listStoryCards(projectId);
    storyCardKinds.value = resp.kinds;
    if (!resp.seeded && !resp.cards.length) {
      // 首次进入且从未同步：把剧情圣经 / 知识图谱里已有的实体补成卡片。
      await syncStoryCards(false);
    } else {
      storyCards.value = resp.cards.map(normalizeStoryCard);
    }
  } catch (err) {
    storyCardsError.value = errorText(err);
  } finally {
    storyCardsLoading.value = false;
  }
}

async function syncStoryCards(manual = true) {
  if (storyCardsSyncing.value) return;
  storyCardsSyncing.value = true;
  storyCardsError.value = null;
  try {
    const res = await api.syncStoryCards(projectId);
    storyCards.value = res.cards.map(normalizeStoryCard);
    const parts: string[] = [];
    if (res.created) parts.push(`新增 ${res.created} 张`);
    const updated = res.updated ?? res.filled;
    if (updated) parts.push(`更新 ${updated} 张卡的同步字段`);
    if (parts.length) {
      storyCardsNotice.value = `已同步：${parts.join("，")}。`;
    } else if (manual) {
      storyCardsNotice.value = "没有新的可同步设定。";
    }
  } catch (err) {
    showActionError("同步设定卡", err);
  } finally {
    storyCardsSyncing.value = false;
  }
}

function storyCardGroupLabel(kind: StoryCardKind): string {
  return storyCardKinds.value.find((item) => item.kind === kind)?.label ?? "其它设定卡";
}

async function addStoryCard(kind: StoryCardKind) {
  if (storyCardAdding[kind]) return;
  storyCardAdding[kind] = true;
  storyCardsError.value = null;
  try {
    const created = await api.createStoryCard(projectId, {
      kind,
      title: `新${storyCardGroupLabel(kind)}`,
      fields: {},
      enabled: true,
    });
    storyCards.value.push(normalizeStoryCard(created));
    storyCardGroupOpen[kind] = true;
    storyCardOpen[created.id] = true;
    storyCardsNotice.value = "已新增，下一次生成立即使用这张卡。";
  } catch (err) {
    showActionError("新增设定卡", err);
  } finally {
    storyCardAdding[kind] = false;
  }
}

function onStoryCardToggle(card: StoryCardOut, event: Event) {
  storyCardOpen[card.id] = (event.target as HTMLDetailsElement).open;
}

function onStoryCardGroupToggle(kind: StoryCardKind, event: Event) {
  storyCardGroupOpen[kind] = (event.target as HTMLDetailsElement).open;
}

async function removeStoryCard(card: StoryCardOut) {
  const name = card.title || storyCardGroupLabel(card.kind);
  if (!window.confirm(`删除「${name}」？删除后下一次生成不再包含这张卡。`)) return;
  try {
    await api.deleteStoryCard(projectId, card.id);
    storyCards.value = storyCards.value.filter((item) => item.id !== card.id);
    if (refPanelCardId.value === card.id || refSourceCardId.value === card.id) {
      closeCardRef();
    }
    storyCardsNotice.value = "已删除，下一次生成不再包含这张卡。";
  } catch (err) {
    showActionError("删除设定卡", err);
  }
}

// ==================================================================
// 世界观（一句话世界 / 硬规则 / 势力与地点）
// ------------------------------------------------------------------
// 后端 `/background` 三端点已存在；这里只做编辑与「AI 建议 → 采纳」。
// 保存空组 = 清空这一块（提示词里那一段随之消失）。
// ==================================================================
const worldBgLoading = ref(false);
const worldBgSaving = ref(false);
const worldBgGenerating = ref(false);
const worldBgError = ref<string | null>(null);
const worldBgNotice = ref<string | null>(null);
const worldBgSummary = ref("");
const worldBgRules = ref<string[]>([]);
const worldBgFactions = ref<string[]>([]);
const worldBgSuggestion = ref<WorldBackground | null>(null);

function applyWorldBackground(bg: WorldBackground | null | undefined) {
  worldBgSummary.value = bg?.["一句话世界"] || "";
  worldBgRules.value = [...(bg?.["硬规则"] || [])];
  worldBgFactions.value = [...(bg?.["势力与地点"] || [])];
}

function worldBgPayload(): WorldBackground {
  const payload: WorldBackground = {};
  const summary = worldBgSummary.value.trim();
  const rules = worldBgRules.value.map((value) => value.trim()).filter(Boolean);
  const factions = worldBgFactions.value.map((value) => value.trim()).filter(Boolean);
  if (summary) payload["一句话世界"] = summary;
  if (rules.length) payload["硬规则"] = rules;
  if (factions.length) payload["势力与地点"] = factions;
  return payload;
}

async function loadBackground() {
  worldBgLoading.value = true;
  worldBgError.value = null;
  try {
    const resp = await api.getBackground(projectId);
    applyWorldBackground(resp.background);
  } catch (err) {
    worldBgError.value = errorText(err);
  } finally {
    worldBgLoading.value = false;
  }
}

async function saveWorldBackground() {
  if (worldBgSaving.value) return;
  worldBgSaving.value = true;
  worldBgError.value = null;
  try {
    await api.saveBackground(projectId, { background: worldBgPayload() });
    worldBgNotice.value = "世界观已保存，下一次生成立即生效。";
  } catch (err) {
    showActionError("保存世界观", err);
  } finally {
    worldBgSaving.value = false;
  }
}

async function generateWorldBackground() {
  if (worldBgGenerating.value) return;
  worldBgGenerating.value = true;
  worldBgError.value = null;
  worldBgNotice.value = null;
  try {
    const res = await api.generateBackground(projectId);
    if (!res.ok || !res.background) {
      worldBgError.value = res.detail || "AI 没有给出可用的世界背景。";
      return;
    }
    worldBgSuggestion.value = res.background;
  } catch (err) {
    showActionError("生成世界背景", err);
  } finally {
    worldBgGenerating.value = false;
  }
}

async function adoptWorldSuggestion() {
  if (!worldBgSuggestion.value) return;
  applyWorldBackground(worldBgSuggestion.value);
  worldBgSuggestion.value = null;
  await saveWorldBackground();
}

function addWorldRule() {
  worldBgRules.value.push("");
}

function removeWorldRule(index: number) {
  worldBgRules.value.splice(index, 1);
  void saveWorldBackground();
}

function addWorldFaction() {
  worldBgFactions.value.push("");
}

function removeWorldFaction(index: number) {
  worldBgFactions.value.splice(index, 1);
  void saveWorldBackground();
}

// ==================================================================
// 伏笔台账（作者意图层）
// ------------------------------------------------------------------
// 状态只有三种：open / resolved / dropped；提示词只注入 open。
// 行内修改即时 PATCH；旧 plot_bible.foreshadowing 通过「导入」迁移。
// ==================================================================
const foreshadows = ref<ForeshadowEntry[]>([]);
const foreshadowSummary = ref({ open: 0, resolved: 0, dropped: 0 });
const foreshadowLegacy = ref<string[]>([]);
const foreshadowLoading = ref(false);
const foreshadowBusy = reactive<Record<number, boolean>>({});
const foreshadowError = ref<string | null>(null);
const foreshadowNotice = ref<string | null>(null);
const foreshadowAdding = ref(false);
const foreshadowImporting = ref(false);
const foreshadowImportingKg = ref(false);
/** KG 联动清单：可登记的未填坑 + 已回收的回收建议（后端只读 KG，不反写）。 */
const foreshadowKg = ref<ForeshadowKgLinkage>({ importable: [], resolvable: [] });
/** 节奏规划预览（点「自动排节奏」后出现；应用前不写库）。 */
const foreshadowPlan = ref<ForeshadowPlanResponse | null>(null);
const foreshadowPlanning = ref(false);
const foreshadowPlanApplying = ref(false);

/** 级别下拉的文案（与后端 TIER_LABELS 同口径）。 */
const FORESHADOW_TIERS = [
  { value: "main", label: "主线（全书）" },
  { value: "arc", label: "卷级" },
  { value: "chapter", label: "小节级" },
] as const;

function recalcForeshadowSummary() {
  const counts = { open: 0, resolved: 0, dropped: 0 };
  for (const entry of foreshadows.value) {
    if (entry.status === "open") counts.open += 1;
    else if (entry.status === "resolved") counts.resolved += 1;
    else if (entry.status === "dropped") counts.dropped += 1;
  }
  foreshadowSummary.value = counts;
}

function foreshadowTierLabel(tier: string | null | undefined): string {
  return FORESHADOW_TIERS.find((item) => item.value === tier)?.label ?? "小节级";
}

/** 剧情圣经里的伏笔可能是字符串或分档对象；统一成可显示的一行。 */
function bibleForeshadowLabel(item: string | BibleForeshadow): string {
  if (typeof item === "string") return item;
  const name = item.name || item.title || "未命名伏笔";
  return `[${foreshadowTierLabel(item.tier)}] ${name}`;
}

function applyForeshadowList(resp: {
  entries: ForeshadowEntry[];
  summary: { open: number; resolved: number; dropped: number };
  legacy: string[];
  kg: ForeshadowKgLinkage;
}) {
  foreshadows.value = resp.entries;
  foreshadowSummary.value = { ...resp.summary };
  foreshadowLegacy.value = resp.legacy;
  foreshadowKg.value = resp.kg ?? { importable: [], resolvable: [] };
}

async function loadForeshadows() {
  foreshadowLoading.value = true;
  foreshadowError.value = null;
  try {
    applyForeshadowList(await api.listForeshadows(projectId));
  } catch (err) {
    foreshadowError.value = errorText(err);
  } finally {
    foreshadowLoading.value = false;
  }
}

/** 只读预览：按章纲与级别排出埋设 / 升级 / 回收章。 */
async function loadForeshadowPlan() {
  if (foreshadowPlanning.value) return;
  foreshadowPlanning.value = true;
  foreshadowError.value = null;
  try {
    foreshadowPlan.value = await api.planForeshadows(projectId);
  } catch (err) {
    showActionError("排伏笔节奏", err);
  } finally {
    foreshadowPlanning.value = false;
  }
}

/** 应用节奏规划：写入埋设章、回收章与升级点。 */
async function applyForeshadowPlan() {
  if (!foreshadowPlan.value || foreshadowPlanApplying.value) return;
  foreshadowPlanApplying.value = true;
  foreshadowError.value = null;
  try {
    const res = await api.applyForeshadowPlan(projectId);
    foreshadowNotice.value = `已应用节奏规划：${res.applied ?? 0} 条。`;
    foreshadowPlan.value = null;
    await loadForeshadows();
  } catch (err) {
    showActionError("应用伏笔节奏", err);
  } finally {
    foreshadowPlanApplying.value = false;
  }
}

async function addForeshadow() {
  if (foreshadowAdding.value) return;
  foreshadowAdding.value = true;
  foreshadowError.value = null;
  try {
    const created = await api.createForeshadow(projectId, {
      title: "新伏笔",
      status: "open",
      tier: "chapter",
    });
    foreshadows.value.push(created);
    recalcForeshadowSummary();
    foreshadowNotice.value = "已新增，标题与章号可直接在行内修改。";
  } catch (err) {
    showActionError("新增伏笔", err);
  } finally {
    foreshadowAdding.value = false;
  }
}

/** 空串 / 0 / null 统一成 null，避免 PATCH 传 "" 被 422 拒绝。 */
function chapterPayload(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 1 ? Math.trunc(number) : null;
}

/** 比例（0–1）：空串 / 越界统一成 null。 */
function ratioPayload(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 && number <= 1 ? number : null;
}

/** 0–1 的比例显示成百分数（0.9 → 90）。 */
function ratioPercent(value: unknown): number | "" {
  if (value === null || value === undefined || value === "") return "";
  const number = Number(value);
  return Number.isFinite(number) ? Math.round(number * 1000) / 10 : "";
}

/** 输入框直接填百分数（90），保存时换算回 0–1。 */
function setRatioPercent(
  entry: ForeshadowEntry,
  field: "reveal_ratio" | "reveal_span_ratio",
  event: Event,
) {
  const raw = (event.target as HTMLInputElement).value;
  if (raw === "") {
    entry[field] = null;
  } else {
    const number = Number(raw);
    entry[field] =
      Number.isFinite(number) && number >= 0 && number <= 100 ? number / 100 : null;
  }
  void saveForeshadow(entry);
}

async function saveForeshadow(entry: ForeshadowEntry) {
  if (foreshadowBusy[entry.id]) return;
  foreshadowBusy[entry.id] = true;
  foreshadowError.value = null;
  try {
    const updated = await api.patchForeshadow(projectId, entry.id, {
      title: entry.title,
      status: entry.status,
      tier: entry.tier,
      planted_chapter: chapterPayload(entry.planted_chapter),
      planned_chapter: chapterPayload(entry.planned_chapter),
      resolved_chapter: chapterPayload(entry.resolved_chapter),
      evidence: entry.evidence,
      resolution: entry.resolution,
      truth: entry.truth,
      hints: entry.hints,
      reveal_span: chapterPayload(entry.reveal_span),
      total_chapters: chapterPayload(entry.total_chapters),
      reveal_ratio: ratioPayload(entry.reveal_ratio),
      reveal_span_ratio: ratioPayload(entry.reveal_span_ratio),
    });
    Object.assign(entry, updated);
    recalcForeshadowSummary();
    foreshadowNotice.value = "已保存，下一次生成只带未回收的伏笔。";
  } catch (err) {
    showActionError("保存伏笔", err);
  } finally {
    foreshadowBusy[entry.id] = false;
  }
}

async function removeForeshadow(entry: ForeshadowEntry) {
  if (!window.confirm(`删除伏笔「${entry.title}」？删除后不再注入生成。`)) return;
  try {
    await api.deleteForeshadow(projectId, entry.id);
    foreshadows.value = foreshadows.value.filter((item) => item.id !== entry.id);
    recalcForeshadowSummary();
    foreshadowNotice.value = "已删除。";
  } catch (err) {
    showActionError("删除伏笔", err);
  }
}

async function importForeshadows() {
  if (foreshadowImporting.value) return;
  foreshadowImporting.value = true;
  foreshadowError.value = null;
  try {
    const res = await api.importForeshadows(projectId);
    applyForeshadowList(res);
    foreshadowNotice.value = res.created
      ? `已从剧情圣经导入 ${res.created} 条伏笔。`
      : "剧情圣经里的伏笔都已在台账中。";
  } catch (err) {
    showActionError("导入伏笔", err);
  } finally {
    foreshadowImporting.value = false;
  }
}

/** 一键把 KG 里仍 open 的未填坑登记进台账（按标题去重）。 */
async function importForeshadowsFromKg() {
  if (foreshadowImportingKg.value) return;
  foreshadowImportingKg.value = true;
  foreshadowError.value = null;
  try {
    const res = await api.importForeshadowsFromKg(projectId);
    applyForeshadowList(res);
    const message = res.created
      ? `已从知识图谱登记 ${res.created} 条未填坑。`
      : "知识图谱里的未填坑都已在台账中。";
    foreshadowNotice.value = message;
    // 写作台「待处理」也能触发这个动作：回执要出现在页面上，而不是只在抽屉里。
    actionNotice.value = { kind: "ok", text: message, fix: null };
  } catch (err) {
    showActionError("从知识图谱登记伏笔", err);
  } finally {
    foreshadowImportingKg.value = false;
  }
}

/** 采纳回收建议：KG 里同名坑已回收，把台账条目改 resolved。 */
async function acceptKgResolution(item: ForeshadowKgResolvable) {
  const entry = foreshadows.value.find((row) => row.id === item.entry_id);
  if (!entry || foreshadowBusy[entry.id]) return;
  foreshadowBusy[entry.id] = true;
  foreshadowError.value = null;
  try {
    const updated = await api.patchForeshadow(projectId, entry.id, {
      status: "resolved",
    });
    Object.assign(entry, updated);
    recalcForeshadowSummary();
    foreshadowKg.value = {
      importable: foreshadowKg.value.importable,
      resolvable: foreshadowKg.value.resolvable.filter(
        (row) => row.entry_id !== item.entry_id,
      ),
    };
    foreshadowNotice.value = `「${item.title}」已标记为已回收。`;
  } catch (err) {
    showActionError("标记已回收", err);
  } finally {
    foreshadowBusy[entry.id] = false;
  }
}

// ==================================================================
// 重写快照与回滚（档 3：前端显式入口，助手不代执行）
// ------------------------------------------------------------------
// 快照由 invoke-generation 每次重写时自动记录；这里只负责「退回去」。
// 三条硬规则：
//   1. 只有 status="applied" 的旧快照能回滚（列表按该状态取）；
//   2. 二次确认必须写清「第几段、当前正文会被换成什么、退到哪个快照 id」；
//   3. 回滚本身也会生成新快照，回执里给出 id，可再核对/再撤销。
// ==================================================================
const ROLLBACK_ACTOR = "ui:workspace";

const snapshotList = ref<AssistantSnapshot[]>([]);
const snapshotGroups = ref<AssistantSnapshotGroup[]>([]);
const snapshotsLoading = ref(false);
const snapshotsError = ref<string | null>(null);

const rollbackTarget = ref<
  | { kind: "segment"; snapshot: AssistantSnapshot }
  | { kind: "group"; group: AssistantSnapshotGroup }
  | null
>(null);
const rollbackBusy = ref(false);
const rollbackError = ref<string | null>(null);
/** 整组回滚被拒时后端给的逐段原因（detail.blockers）。 */
const rollbackBlockers = ref<
  { snapshot_id: number; segment_no: number; reason: string }[]
>([]);
/** 设定漂移 409：后端给三个选项，用户在模态里二次选择后才继续。 */
const rollbackDrift = ref<{
  message: string;
  canRestoreBible: boolean;
  options: { id: string; label: string }[];
} | null>(null);
const rollbackResult = ref<
  | { kind: "segment"; data: AssistantRollbackResult }
  | { kind: "group"; data: AssistantRollbackBatchResult }
  | null
>(null);

/**
 * 回滚后「派生数据重建」的人话回执。
 *
 * 后端回的是 `{summary_tree, kg, kg_complete}` 这种内部结构，直接
 * `JSON.stringify` 会把整棵摘要树和 KG 统计糊在界面上。这里只回答作者
 * 真正关心的两件事：摘要树重建了没有、图谱重建完整不完整。
 */
function derivedLabel(derived: Record<string, unknown> | null | undefined): string {
  if (!derived) return "";
  const parts: string[] = [];
  const tree = derived.summary_tree as Record<string, unknown> | undefined;
  if (tree && typeof tree === "object") {
    parts.push(tree.error ? `摘要树重建失败（${String(tree.error)}）` : "摘要树已重建");
  }
  const kg = derived.kg as Record<string, unknown> | undefined;
  if (kg && typeof kg === "object") {
    if (kg.rebuilt === false) {
      parts.push(`图谱未重建（${String(kg.reason ?? "原因未知")}）`);
    } else {
      const failed = Array.isArray(kg.failed) ? kg.failed.length : 0;
      parts.push(
        derived.kg_complete === false || failed
          ? `图谱重建有 ${failed} 段失败`
          : "图谱已重建",
      );
    }
  }
  return parts.join("；");
}

async function loadSnapshots() {
  snapshotsLoading.value = true;
  snapshotsError.value = null;
  try {
    const [list, groups] = await Promise.all([
      api.listSnapshots(projectId, "applied", 50),
      api.listSnapshotGroups(projectId, 20),
    ]);
    snapshotList.value = list.items;
    snapshotGroups.value = groups.items;
  } catch (err) {
    snapshotList.value = [];
    snapshotGroups.value = [];
    snapshotsError.value = errorText(err);
  } finally {
    snapshotsLoading.value = false;
  }
}

/** 打开确认模态；不发任何写请求（真正的请求只在 submitRollback 里）。 */
function openRollbackSnapshot(s: AssistantSnapshot) {
  rollbackError.value = null;
  rollbackDrift.value = null;
  rollbackBlockers.value = [];
  rollbackResult.value = null;
  rollbackTarget.value = { kind: "segment", snapshot: s };
}

function openRollbackGroup(g: AssistantSnapshotGroup) {
  rollbackError.value = null;
  rollbackDrift.value = null;
  rollbackBlockers.value = [];
  rollbackResult.value = null;
  rollbackTarget.value = { kind: "group", group: g };
}

function closeRollback() {
  if (rollbackBusy.value) return;
  rollbackTarget.value = null;
  rollbackError.value = null;
  rollbackDrift.value = null;
  rollbackBlockers.value = [];
}

/** 确认文案：影响范围必须在点击之前就看得见。 */
const rollbackConfirm = computed(() => {
  const t = rollbackTarget.value;
  if (!t) return null;
  if (t.kind === "segment") {
    const s = t.snapshot;
    const cur = generations.value.find((g) => g.id === s.generation_id);
    const curChars = cur?.text ? cur.text.length : null;
    return {
      title: "确认回滚到该段快照",
      lead: `第 ${s.segment_no} 段`,
      lines: [
        `覆盖：该段当前正文${curChars != null ? `（约 ${curChars} 字）` : ""}会被替换为快照记录的旧正文（${s.before_chars} 字）。`,
        `定位：来源操作 ${snapshotOperationLabel(s.operation)} · 快照时间 ${fmtDateTime(s.created_at)}。`,
        "不动：其它段与剧情圣经都不受影响；若设定自该快照后被改过，会先让你选「只退正文 / 先退设定再退正文 / 取消」。",
        "可再撤销：本次回滚会生成一条新快照，核对不满意还可以再退。",
        "拒绝条件：该段正文在快照之后又被改过时，会拒绝覆盖，整段保持不动。",
      ],
      button: "确认回滚本段",
    };
  }
  const g = t.group;
  return {
    title: "确认整组回滚",
    lead: `一次「${snapshotOperationLabel(g.operation)}」操作，共 ${g.segments.length} 段：第 ${g.segments.join("、")} 段`,
    lines: [
      `覆盖：上述每一段的当前正文都会被回退到各自快照记录的旧正文（共 ${g.segments.length} 段）。`,
      `组内状态：已应用 ${g.applied} · 失败 ${g.failed} · 已回滚过 ${g.rolled_back}。`,
      "同成同败：任一段不自洽（在那批之后又被改过），整组零写入并列出是哪几段。",
      "可再撤销：每段都会生成一条新快照，结果逐段列出。",
    ],
    button: "确认整组回滚",
  };
});

/**
 * 设定漂移时后端返回的三个 option id（BibleDrift.detail.options）→ 回滚 mode。
 * id 是后端契约，不在这里另起名字；cancel 不发请求。
 */
const ROLLBACK_MODE_BY_OPTION: Record<string, AssistantRollbackMode | "cancel"> = {
  restore_bible_then_text: "with_bible",
  text_only: "text_only",
  cancel: "cancel",
};

async function chooseDrift(optionId: string) {
  const mode = ROLLBACK_MODE_BY_OPTION[optionId];
  if (!mode) return;
  if (mode === "cancel") {
    closeRollback();
    return;
  }
  await submitRollback(mode);
}

async function submitRollback(mode: AssistantRollbackMode = "auto") {
  // 防绕过：没有打开确认模态、没有目标，一律不发请求。
  const t = rollbackTarget.value;
  if (!t || rollbackBusy.value) return;
  rollbackBusy.value = true;
  rollbackError.value = null;
  rollbackBlockers.value = [];
  try {
    if (t.kind === "segment") {
      const data = await api.rollbackSnapshot({
        project_id: projectId,
        snapshot_id: t.snapshot.id,
        mode,
        actor: ROLLBACK_ACTOR,
      });
      rollbackResult.value = { kind: "segment", data };
    } else {
      const data = await api.rollbackSnapshotGroup({
        project_id: projectId,
        batch_id: t.group.batch_id,
        mode,
        actor: ROLLBACK_ACTOR,
      });
      rollbackResult.value = { kind: "group", data };
    }
    rollbackTarget.value = null;
    rollbackDrift.value = null;
    await Promise.all([loadGenerations(), loadSnapshots(), feedbackStore.load()]);
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail && typeof err.detail === "object"
        ? (err.detail as Record<string, unknown>)
        : null;
    if (detail?.code === "bible_changed_since_snapshot") {
      const rawOptions = Array.isArray(detail.options) ? detail.options : [];
      rollbackDrift.value = {
        message: String(detail.message ?? "设定在快照之后被改过"),
        canRestoreBible: detail.can_restore_bible !== false,
        options: rawOptions
          .filter((o): o is { id: string; label: string } =>
            !!o && typeof o === "object" && "id" in o && "label" in o)
          .map((o) => ({ id: String(o.id), label: String(o.label) })),
      };
    } else if (
      detail?.code === "batch_not_rollbackable" &&
      Array.isArray(detail.blockers)
    ) {
      // 后端逐段给了 snapshot_id / segment_no / reason。只渲染总述等于把
      // 「哪几段被拦」吞掉，用户只能靠猜，所以这里原样列出来。
      rollbackBlockers.value = (detail.blockers as unknown[])
        .filter((b): b is Record<string, unknown> => !!b && typeof b === "object")
        .map((b) => ({
          snapshot_id: Number(b.snapshot_id ?? 0),
          segment_no: Number(b.segment_no ?? 0),
          reason: String(b.reason ?? ""),
        }));
      rollbackError.value = String(detail.message ?? errorText(err));
    } else {
      rollbackError.value = errorText(err);
    }
  } finally {
    rollbackBusy.value = false;
  }
}

// ==================================================================
// 版本历史与恢复（档 3：前端显式入口，助手不代执行）
// ------------------------------------------------------------------
// 与「重写快照」的分工：
//   - 快照 = 重写**前**的正文备份，按段回滚（只覆盖正文）；
//   - 版本 = 每次写入**后**的完整内容记录，按版本恢复（可覆盖正文 / 设定 /
//     提示词 / 参考语料）。
// 三条硬规则（与后端 restore_version 的语义一一对应）：
//   1. 恢复本身也生成一条新版本 —— 历史不丢，恢复后还能再退回来；
//   2. 二次确认必须写清「恢复哪条版本、覆盖哪类内容、当前内容会被换成什么」；
//   3. 目标不存在 / 不属于本项目时后端 404，整条零写入。
// 注意 `expected_hash` 的语义：它是「预览时读到的**目标当前内容**哈希」，
// 不是版本自己的 content_hash。本面板不预览目标当前内容，故不传
// （后端约定「不传 = 没预览过，不做漂移判定」）。
// ==================================================================
const VERSION_ACTOR = "ui:workspace";

const versionList = ref<AssistantVersion[]>([]);
const versionsLoading = ref(false);
const versionsError = ref<string | null>(null);
/** 版本类型过滤；空串 = 全部。 */
const versionKindFilter = ref<string>("");

const restoreTarget = ref<AssistantVersion | null>(null);
const restoreBusy = ref(false);
const restoreError = ref<string | null>(null);
const restoreResult = ref<AssistantRestoreResult | null>(null);
/** 恢复被拒（409 目标漂移）：后端给了 expected/current 两个哈希。 */
const restoreDrift = ref<{ message: string; hint: string } | null>(null);

async function loadVersions() {
  versionsLoading.value = true;
  versionsError.value = null;
  try {
    const res = await api.listVersions(
      projectId,
      versionKindFilter.value || null,
      100,
    );
    versionList.value = res.versions;
  } catch (err) {
    versionList.value = [];
    versionsError.value = errorText(err);
  } finally {
    versionsLoading.value = false;
  }
}

/** 版本目标的人话描述：正文版本尽量反查出段号，避免用户只看 id。 */
function versionTargetLabel(v: AssistantVersion): string {
  if (v.target_kind === "generation_text") {
    const gen = generations.value.find((g) => g.id === Number(v.target_id));
    return gen ? `第 ${gen.segment_no} 段` : "正文";
  }
  if (v.target_kind === "novel_chunk_text") return "参考语料";
  if (v.target_kind === "project_plot_bible") return "故事设定";
  if (v.target_kind === "prompt_override") return "系统提示词";
  return "内容";
}

/** 打开恢复确认模态；不发任何写请求（真正的请求只在 submitRestore 里）。 */
function openRestore(v: AssistantVersion) {
  restoreError.value = null;
  restoreDrift.value = null;
  restoreResult.value = null;
  restoreTarget.value = v;
}

function closeRestore() {
  if (restoreBusy.value) return;
  restoreTarget.value = null;
  restoreError.value = null;
  restoreDrift.value = null;
}

/** 确认文案：影响范围必须在点击之前就看得见。 */
const restoreConfirm = computed(() => {
  const v = restoreTarget.value;
  if (!v) return null;
  return {
    title: "确认恢复到这条版本",
    lead: `${versionKindLabel(v.kind)} · ${versionTargetLabel(v)} · 版本 #${v.id}`,
    lines: [
      `覆盖：${versionTargetLabel(v)}的当前内容会被替换成这条版本记录的内容。`,
      `来源：${v.reason || "（无说明）"} · ${fmtDateTime(v.created_at)}`,
      v.is_restore
        ? "注意：这条版本本身就是一次恢复产生的；再恢复它等于回到那次恢复之前。"
        : "可再撤销：本次恢复会生成一条新版本，核对不满意还可以再退。",
      "拒绝条件：目标内容不存在或不属于本项目时，整条零写入。",
    ],
    button: "确认恢复",
  };
});

async function submitRestore() {
  const v = restoreTarget.value;
  if (!v || restoreBusy.value) return;
  restoreBusy.value = true;
  restoreError.value = null;
  restoreDrift.value = null;
  try {
    const data = await api.restoreVersion(v.id, {
      action: "restore",
      actor: VERSION_ACTOR,
      // 不传 expected_hash：它的语义是「预览时读到的**目标当前内容**哈希」
      // （后端 read_target().hash），不是这条版本自己的 content_hash。
      // 本面板展示的是「版本内容」，没有预览过目标当前内容，传错值会导致
      // 必然 409。后端约定「不传 = 调用方没有预览过，不做漂移判定」。
    });
    restoreResult.value = data;
    restoreTarget.value = null;
    await Promise.all([loadVersions(), loadGenerations()]);
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail && typeof err.detail === "object"
        ? (err.detail as Record<string, unknown>)
        : null;
    if (detail?.error === "stale") {
      restoreDrift.value = {
        message: String(detail.message ?? "目标内容已被其它改动更新"),
        hint: String(detail.hint ?? ""),
      };
      // 目标已变：刷新列表，避免继续显示为可恢复。
      await loadVersions();
    } else {
      restoreError.value = errorText(err);
    }
  } finally {
    restoreBusy.value = false;
  }
}

// ==================================================================
// 待应用提案：批准 → 勾选 → 受控批量应用（档 3：前端显式入口）
// ------------------------------------------------------------------
// 批量应用只接受**已批准**的提案，且必须显式枚举 id、整批同一事务。
// 医院式的三步都在这里：批准（只改状态）→ 勾选 → 确认（写清覆盖哪些目标）→ 应用。
// ==================================================================
/** 与后端 MAX_BULK_APPLY 对齐（app/agents/proposals.py）。 */
const MAX_BULK_APPLY = 50;

const pendingProposals = ref<AssistantProposal[]>([]);
const approvedProposals = ref<AssistantProposal[]>([]);
const proposalsLoading = ref(false);
const proposalsError = ref<string | null>(null);
const selectedProposalIds = ref<number[]>([]);
const approveBusyId = ref<number | null>(null);

const applyConfirmOpen = ref(false);
const applyBusy = ref(false);
const applyError = ref<string | null>(null);
const applyConflict = ref<AssistantApplySelectedResponse | null>(null);
const applyResult = ref<AssistantApplyResult[] | null>(null);

// 单条应用：走 /proposals/{id}/apply 专用端点，与批量（apply-selected）分开。
const singleApplyTarget = ref<AssistantProposal | null>(null);
const singleApplyBusy = ref(false);
const singleApplyError = ref<string | null>(null);
const singleApplyResult = ref<AssistantApplyResult | null>(null);

async function loadProposals() {
  proposalsLoading.value = true;
  proposalsError.value = null;
  try {
    const [pending, approved] = await Promise.all([
      api.listProposals(projectId, "pending", MAX_BULK_APPLY),
      api.listProposals(projectId, "approved", MAX_BULK_APPLY),
    ]);
    pendingProposals.value = pending.proposals;
    approvedProposals.value = approved.proposals;
    // 已选 id 必须仍然处于 approved，否则会让用户以为还选着一条已经被别处改状态的提案。
    const alive = new Set(approved.proposals.map((p) => p.id));
    selectedProposalIds.value = selectedProposalIds.value.filter((id) => alive.has(id));
  } catch (err) {
    pendingProposals.value = [];
    approvedProposals.value = [];
    proposalsError.value = errorText(err);
  } finally {
    proposalsLoading.value = false;
  }
}

/** 快照来源操作 → 人话（界面不出现 rollback / regenerate 这类内部名）。 */
function snapshotOperationLabel(operation: string): string {
  const map: Record<string, string> = {
    rollback: "回滚",
    regenerate: "重新生成",
    edit: "手动修改",
    apply: "应用提案",
    repair: "自动返修",
    rewrite: "整段重写",
    generate: "生成",
  };
  return map[operation] ?? "改动";
}

/**
 * 快照行上的「这次重写没完全照做」标记。
 *
 * 后端把 scope_mismatch（局部指令被整段重写）/ length_drop（篇幅跌幅 >20%）
 * 随每条快照一起落库，并在 `GET /assistant/snapshots` 里原样返回；但此前
 * 界面一条都不显示 —— 用户在这个「重写快照与回滚」面板里只看到段号与字数，
 * 看不出哪次重写跑偏了，也就不知道该退哪一条。这里只做标记（文字 + 黄标
 * 双编码），完整原因放 `title`，不替后端改写文案。
 */
function snapshotRewriteFlags(s: AssistantSnapshot): {
  labels: string[];
  hint: string;
} {
  const labels: string[] = [];
  const hints: string[] = [];
  const scope = rewriteFeedbackLines({ scope_mismatch: s.scope_mismatch });
  if (scope.length) {
    labels.push("局部改写被整段重写");
    hints.push(...scope);
  }
  const drop = rewriteFeedbackLines({ length_drop: s.length_drop });
  if (drop.length) {
    labels.push("篇幅跌幅偏大");
    hints.push(...drop);
  }
  return { labels, hint: hints.join("\n") };
}

/** 圣经应用后的冲突类型中文名：内部枚举不直接展示。 */
function bibleConflictKindLabel(kind: string): string {
  const map: Record<string, string> = {
    character_role: "角色定位",
    character_goal: "角色目标",
    relationship_type: "关系类型",
    foreshadow_status: "伏笔状态",
  };
  return map[kind] ?? "设定冲突";
}

/** 圣经字段路径 → 人话：`characters[0].出手规模` → 「第 1 个角色 · 出手规模」。 */
function biblePathLabel(path: string): string {
  const m = /^characters\[(\d+)\]\.?(.*)$/.exec(path || "");
  if (!m) return path;
  const index = Number(m[1]) + 1;
  const rest = m[2];
  return rest ? `第 ${index} 个角色 · ${rest}` : `第 ${index} 个角色`;
}

/** 提案目标的人话描述：正文提案尽量反查出段号，避免用户只看 id。 */function proposalTargetLabel(p: AssistantProposal): string {
  const raw = p.target_id;
  if (p.target_kind === "generation_text") {
    const gen = generations.value.find((g) => g.id === Number(raw));
    // 能反查到段号就只说「第 N 段」——正文行 id 是数据库主键，作者不需要。
    return gen ? `第 ${gen.segment_no} 段` : "正文";
  }
  if (p.target_kind === "novel_chunk_text") return "参考语料";
  if (p.target_kind === "project_plot_bible") return "剧情圣经";
  if (p.target_kind === "prompt_override") return "系统提示词";
  return "内容";
}

function toggleProposal(p: AssistantProposal) {
  const i = selectedProposalIds.value.indexOf(p.id);
  if (i >= 0) {
    selectedProposalIds.value.splice(i, 1);
    return;
  }
  if (selectedProposalIds.value.length >= MAX_BULK_APPLY) {
    actionNotice.value = {
      kind: "err",
      text: `单次最多应用 ${MAX_BULK_APPLY} 条，请分批勾选。`,
    };
    return;
  }
  selectedProposalIds.value.push(p.id);
}

/** 批准一条：只改状态，不写任何业务表，所以不需要二次确认。 */
async function approveOne(p: AssistantProposal) {
  if (approveBusyId.value != null) return;
  approveBusyId.value = p.id;
  actionNotice.value = null;
  try {
    await api.approveProposal(p.id);
    actionNotice.value = { kind: "ok", text: "提案已批准；应用前不会改任何正文。" };
    await loadProposals();
  } catch (err) {
    showActionError("批准提案失败", err);
  } finally {
    approveBusyId.value = null;
  }
}

const selectedProposals = computed(() =>
  approvedProposals.value.filter((p) => selectedProposalIds.value.includes(p.id)),
);

const applyConfirm = computed(() => {
  const items = selectedProposals.value;
  if (!items.length) return null;
  return {
    title: `确认应用 ${items.length} 条已批准提案`,
    lines: [
      `覆盖范围：下列 ${items.length} 个目标会被写入（正文 / 剧情圣经 / 提示词 / 参考语料分片）。`,
      "同成同败：整批一起提交；只要有一条的目标已被改动或状态不符，整批都不会写入。",
      "可回退点：每条都会留一份历史版本，应用后可以逐条回滚。",
      `上限：单批最多 ${MAX_BULK_APPLY} 条。`,
    ],
    items,
    button: `确认应用 ${items.length} 条`,
  };
});

/** 打开确认模态；不发请求。 */
function openApplyConfirm() {
  if (!selectedProposalIds.value.length || applyBusy.value) return;
  applyError.value = null;
  applyConflict.value = null;
  applyConfirmOpen.value = true;
}

function closeApplyConfirm() {
  if (applyBusy.value) return;
  applyConfirmOpen.value = false;
}

async function submitApply() {
  // 防绕过：必须从确认模态发起，且至少选了一条。
  if (!applyConfirmOpen.value || !selectedProposalIds.value.length || applyBusy.value) return;
  applyBusy.value = true;
  applyError.value = null;
  applyConflict.value = null;
  try {
    const data = await api.applySelectedProposals(
      [...selectedProposalIds.value],
      ROLLBACK_ACTOR,
    );
    applyResult.value = data.applied;
    singleApplyResult.value = null;
    applyConfirmOpen.value = false;
    selectedProposalIds.value = [];
    actionNotice.value = {
      kind: "ok",
      text: `已应用 ${data.applied.length} 条提案，结果见「待应用提案」卡片。`,
    };
    await Promise.all([loadProposals(), loadGenerations()]);
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail && typeof err.detail === "object"
        ? (err.detail as Partial<AssistantApplySelectedResponse>)
        : null;
    if (detail && (Array.isArray(detail.stale) || Array.isArray(detail.blocked))) {
      applyConflict.value = {
        ok: false,
        applied: [],
        stale: Array.isArray(detail.stale) ? detail.stale : [],
        blocked: Array.isArray(detail.blocked) ? detail.blocked : [],
        reason: typeof detail.reason === "string" ? detail.reason : errorText(err),
      };
    } else {
      applyError.value = errorText(err);
    }
  } finally {
    applyBusy.value = false;
  }
}

/** 打开单条应用确认；不发请求。 */
function openSingleApply(p: AssistantProposal) {
  if (applyBusy.value || singleApplyBusy.value) return;
  singleApplyError.value = null;
  singleApplyTarget.value = p;
}

function closeSingleApply() {
  if (singleApplyBusy.value) return;
  singleApplyTarget.value = null;
}

/**
 * 单条应用：直连 `POST /assistant/proposals/{id}/apply`。
 * 与批量端点不同，这里没有 stale[]/blocked[] 报告，失败语义按状态码区分：
 * 409 = 状态机拒绝或目标漂移（detail 可能是结构化 stale），404 = 提案不存在。
 */
async function submitSingleApply() {
  const p = singleApplyTarget.value;
  if (!p || singleApplyBusy.value) return;
  singleApplyBusy.value = true;
  singleApplyError.value = null;
  singleApplyResult.value = null;
  try {
    const data = await api.applyProposal(p.id, ROLLBACK_ACTOR);
    singleApplyResult.value = data;
    applyResult.value = null;
    singleApplyTarget.value = null;
    actionNotice.value = {
      kind: "ok",
      text: "提案已应用，结果见「待应用提案」卡片。",
    };
    await Promise.all([loadProposals(), loadGenerations()]);
  } catch (err) {
    if (err instanceof ApiError && err.detail && typeof err.detail === "object") {
      const detail = err.detail as { message?: unknown; hint?: unknown };
      const message = typeof detail.message === "string" ? detail.message : errorText(err);
      const hint = typeof detail.hint === "string" ? ` ${detail.hint}` : "";
      singleApplyError.value = `${message}${hint}`;
    } else {
      singleApplyError.value = errorText(err);
    }
    // 409/404 可能已把提案置 stale 或目标已不存在：刷新列表，避免继续显示为可应用。
    if (err instanceof ApiError && (err.status === 409 || err.status === 404)) {
      await loadProposals();
    }
  } finally {
    singleApplyBusy.value = false;
  }
}

// —— 规则哨兵的历史告警 ——
// 告警是**落库**的，所以刷新页面还在。这不是装饰：只放在单次生成响应里的告警，
// 用户当时没盯着就永远丢了，事后也无从复核「上次那条到底是不是误报」。
// 取不到（老后端 / 网络问题）时静默降级为「无告警」，不打扰主流程 ——
// 哨兵是增强，不是生成的前提。
const alerts = ref<AlertsResponse | null>(null);
const alertsErr = ref<string | null>(null);

async function loadAlerts() {
  try {
    alerts.value = await api.listAlerts(projectId);
    alertsErr.value = null;
  } catch (e) {
    alerts.value = null;
    alertsErr.value = e instanceof Error ? e.message : String(e);
  }
}

/** 告警视图（字段判空都收在这里，模板保持干净）。 */
const alertView = computed(() => {
  const a = alerts.value;
  if (!a || !a.items.length) return null;
  return {
    err: a.by_severity.err,
    warn: a.by_severity.warn,
    items: a.items.map((it) => ({
      ...it,
      // 反证原文是关键：不给原文，用户没法判断这条告警是不是误报
      proof: (it.evidence || [])
        .map((e) => `第 ${e.segment_no} 段「${e.text}」`)
        .join("、"),
      here: (it.spans || []).map((s) => s.text).join("、"),
    })),
  };
});

/** 未生效的规则（必须显式列出来，否则「没告警」会被读成「没问题」）。 */
const inactiveRules = computed(() => {
  const rules = alerts.value?.rules ?? plan.value?.sentinel?.rules;
  if (!rules) return [];
  return Object.entries(rules)
    .filter(([, r]) => !r.active)
    .map(([name, r]) => ({ name, ...r }));
});

/** 硬冲突规则的中文名：规则键是内部标识，不直接摆给用户看。 */
const SENTINEL_RULE_LABELS: Record<string, string> = {
  dead_speaks: "已死角色说话",
  dead_acts: "已死角色出场",
  item_owner_conflict: "物品归属冲突",
  realm_regression: "境界倒退",
  realm_jump: "境界跳级",
  realm_collision: "境界自相矛盾",
  alias_split: "疑似同一人",
};

function sentinelRuleLabel(name: string): string {
  return SENTINEL_RULE_LABELS[name] ?? "未识别的规则";
}

// 按项目已有数据推断「上次走到哪一步」，进入工作台即续接，不再每次回到开头。
// 优先级从高到低：已生成/已有剧情圣经 → 构思已完；依次回退到内容/风格/类型。
//
// 注意：这个值只决定**抽屉打开时落在哪一页**与 `maxStep`（导航解锁范围），
// 不影响首屏（首屏永远是写作台）。「没选参考语料」不在这里回退到第 1 步——
// 那会把已填了类型/风格的项目锁在第一步，用户反而看不到后续步骤。
// 语料未选的提示由写作台的 chip 承担（见 `refsHint`）。
function inferStep(): number {
  const p = project.value;
  if (!p) return 1;
  if (generations.value.length > 0 || p.plot_bible) return 6;
  if (p.premise) return 5;
  if (p.style) return 4;
  if (p.genre) return 3;
  if (p.reference_novel_ids?.length) return 2;
  return 1;
}

function restoreStep() {
  const n = inferStep();
  step.value = n;
  // 已有正文 = 图谱有东西可看，直接解锁第 7 步；否则用户只能滚到控制台
  // 最底部找「下一步：看知识图谱」，第一步导航里的标签又是灰的。
  maxStep.value = Math.max(maxStep.value, n, generations.value.length ? 7 : 0);
}

function goStep(n: number) {
  step.value = n;
  maxStep.value = Math.max(maxStep.value, n);
}

// —— 文风蒸馏档位（完整 / 平衡 / 快速）——
// 档位清单**从后端取**（GET /projects/narrative-tiers），不在前端硬编码三档文案：
// 档位定义（采样/维度/清洗强度）的单一事实来源是后端 TIER_REGISTRY，
// 前端另抄一份必然随档位调整而漂移。
const tiers = ref<NarrativeTier[]>([]);
const tierDefault = ref("full");
const tiersErr = ref<string | null>(null);
const selectedTier = ref<string>("");

/** 档位清单拉取失败时的兜底文案，不静默假装有清单。 */
async function loadTiers() {
  try {
    const r = await api.listNarrativeTiers();
    tiers.value = r.tiers || [];
    tierDefault.value = r.default || "full";
    tiersErr.value = null;
  } catch (err) {
    tiers.value = [];
    tiersErr.value = err instanceof Error ? err.message : String(err);
  }
}

/**
 * 耗时/成本提示**一律取后端 `cost_hint`**，前端不维护第二份耗时表。
 *
 * 之前这里按 key 硬编码过一份耗时表，现已删除：耗时是**会随语料/模型/机器
 * 变化**的实测值，存两份必然漂移——后端更新了、前端还挂着旧数字，用户看到的
 * 承诺就过期了。后端新增档位忘了补提示会响亮失败（KeyError + 测试钉住），
 * 所以这个字段可靠。
 */

/** 伪角色清洗强度 → 人话。强度分三档，别让用户去猜 "partial" 是几成。 */
const CLEANING_LABEL: Record<string, string> = {
  full: "伪角色全量清洗",
  partial: "伪角色部分清洗",
  none: "不做伪角色清洗",
};

/**
 * 采样方式 → 人话。两个分支都要覆盖：percentage 档是「按语料量百分比」，
 * fixed_chapters 档是「固定 N 章」——写死一种会让另一档显示成空。
 */
function samplingText(t: NarrativeTier): string {
  if (t.sampling_mode === "percentage") {
    const pct = t.sample_ratio != null ? Math.round(t.sample_ratio * 1000) / 10 : null;
    return pct != null ? `按语料量 ${pct}% 采样` : "按语料量百分比采样";
  }
  if (t.sampling_mode === "fixed_chapters") {
    return t.fixed_chapters != null ? `固定 ${t.fixed_chapters} 章` : "固定章数采样";
  }
  return `采样方式 ${t.sampling_mode}`;
}

/**
 * 档位 → 「文字标签 + 色标」双编码（沿用 assistantDisplay.ts 的做法）。
 *
 * 色标只做**冗余**提示，不独自承载语义：色弱/单色打印/截图转灰度时，
 * 「最慢·最全 / 居中 / 最快」这行字仍然把三档区分得清清楚楚。
 * 强度标签按清单里的**次序**推导（后端已按完整→平衡→快速排好），
 * 而不是按 key 硬编码，所以后端增删档位时标签不会指错。
 */
function tierMeta(t: NarrativeTier, index: number, total: number) {
  if (total <= 1) return { label: "唯一档位", tag: "accent" };
  if (index === 0) return { label: "最完整 · 也最慢", tag: "accent" };
  if (index === total - 1) return { label: "最快 · 适合冒烟", tag: "info" };
  return { label: "居中 · 试跑用", tag: "warn" };
}

const tierCards = computed(() =>
  tiers.value.map((t, i) => ({
    tier: t,
    meta: tierMeta(t, i, tiers.value.length),
    sampling: samplingText(t),
    cleaning: CLEANING_LABEL[t.fake_character_cleaning] ?? `伪角色清洗 ${t.fake_character_cleaning}`,
    nameNorm: t.normalize_character_names ? "角色名语料自证归一化" : "角色名不归一化",
    cost: t.cost_hint || "",
    isDefault: t.key === tierDefault.value,
  })),
);

/** 当前生效档位：已落库的 > 用户刚点的 > 后端默认档。 */
const effectiveTier = computed(
  () => selectedTier.value || project.value?.narrative_tier || tierDefault.value,
);

// ====================================================================
// 参考书分析（新蒸馏引擎，2026-12-30 起默认路径）
// ====================================================================
// 旧「提炼档位」不再默认展示：参考书入库时已自动跑 corpus_pipeline
// （规则卡 + 场景类型 + story_map），生成预检也认它。这里有两条路径——
// 1) 默认：查看/触发参考书分析（本区块）；
// 2) 高级：需要旧文风档案（594 规则 / L2 声纹）时才展开旧提炼。
const engineStatus = ref<StyleEngineStatus | null>(null);
const engineLoading = ref(false);
const engineRunning = ref(false);
const engineErr = ref<string | null>(null);
const engineMsg = ref<string | null>(null);

async function refreshEngineStatus(quiet: boolean): Promise<void> {
  // quiet=true：深画像完成后的后台刷新，不把整张卡切到「正在读取…」，
  // 否则用户会看到面板闪一下。
  if (!quiet) engineLoading.value = true;
  try {
    engineStatus.value = await api.styleEngineStatus(projectId);
    engineErr.value = null;
  } catch (err) {
    engineStatus.value = null;
    engineErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    if (!quiet) engineLoading.value = false;
  }
}

/** 模板/按钮入口：不带参数，避免 PointerEvent 被塞进 quiet。 */
async function loadEngineStatus(): Promise<void> {
  await refreshEngineStatus(false);
}

/** 深画像完成后的静默刷新（不闪「正在读取分析状态…」）。 */
async function refreshEngineStatusQuiet(): Promise<void> {
  await refreshEngineStatus(true);
}

/** 状态 → 人话（后端原样透出，前端只做展示）。 */
function engineBookLabel(book: StyleEngineBook): string {
  const status = String(book.status || "");
  if (status === "done") return "已就绪";
  if (status === "running" || status === "queued" || status === "cleaned") return "分析中";
  if (status === "failed") return "失败";
  return "未开始";
}

function engineBookTag(book: StyleEngineBook): string {
  const status = String(book.status || "");
  if (status === "done") return "ok";
  if (status === "failed") return "err";
  if (status === "running" || status === "queued" || status === "cleaned") return "warn";
  return "info";
}

/**
 * 保存参考语料并触发分析。
 *
 * 与旧 `startDistillAndStay` 的区别：不提交蒸馏档位、不创建 DistillRun，
 * 只入队 corpus_pipeline；进度由 `GET style-engine/status` 轮询。
 */
async function startEngineAnalysis(force = false): Promise<void> {
  if (engineRunning.value) return;
  engineRunning.value = true;
  engineErr.value = null;
  engineMsg.value = null;
  try {
    await saveRefs();
    if (!selectedRefs.value.length) {
      engineMsg.value = "未选参考语料：本次为自由生成，不发起分析。";
      return;
    }
    const r = await api.runStyleEngine(projectId, null, force);
    engineMsg.value =
      `已提交参考书分析（${r.novel_ids.length} 本），后台运行中；` +
      "跑完才能生成，可在本区块查看状态。";
    await loadEngineStatus();
    // 后台分析通常 2–20 分钟，轻量轮询几次即可；失败不打扰（下次刷新会读真状态）。
    for (const delay of [5000, 15000, 30000]) {
      setTimeout(() => void loadEngineStatus(), delay);
    }
  } catch (err) {
    engineErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    engineRunning.value = false;
  }
}

// ====================================================================
// 文风蒸馏后台任务（可观测进度）
// ====================================================================
//
// 蒸馏在 833 章语料上跑完整档实测 42 分钟，所以它必须是**后台任务**：
// 提交即返回 job_id，真正的蒸馏跑在服务端，前端按 1.5s 轮询进度。
// 好处是离开页面/刷新/切步骤都不丢 —— 进度存在服务端的 distill_runs 表里。
const distillJob = ref<DistillJob | null>(null);
const distillSubmitting = ref(false);
/** 提交阶段的可见错误（PATCH 失败 / 蒸馏接口报错）。 */
const distillErr = ref<string | null>(null);
/** 提交阶段的可见提示（「已提交」/「未选语料不蒸馏」）。 */
const distillNotice = ref<string | null>(null);
/** 用户对已完成/失败横幅的手动收起；跑起来会自动重新展开。 */
const distillDismissed = ref(false);
/**
 * 强制重新蒸馏开关：勾选后提交会带 force=true，绕过「项目缓存 / 蒸馏库」复用，
 * 真正重新调用模型。默认不勾 —— 命中缓存秒级返回才是预期行为，不该被当成 bug。
 */
const forceRedistill = ref(false);
/** 镜头档案（并行产物）的提交态；与旧蒸馏分开，避免按钮互相禁用。 */
const lensSubmitting = ref(false);
const lensNotice = ref<string | null>(null);
const lensErr = ref<string | null>(null);
/** 已生成的镜头档案（active 镜头 + 模式卡）；只读，失败静默。 */
const lensArchive = ref<LensArchiveResponse | null>(null);

async function loadLensArchive(): Promise<void> {
  try {
    lensArchive.value = await api.lensArchive(projectId);
  } catch {
    lensArchive.value = null;
  }
}

/** 镜头胜率的人话展示（0–1 → 百分比；没有数字就显示 —）。 */
function lensPercent(lens: LensArchiveItem): string {
  const value = Number(lens.win_rate);
  return Number.isFinite(value) ? `${Math.round(value * 100)}%` : "—";
}
/** 轮询定时器句柄；组件卸载时必须清掉，否则会在已销毁的组件上写 ref。 */
let distillTimer: ReturnType<typeof setInterval> | null = null;

// ── 文风蒸馏库（跨项目复用）状态 ──
const styleDistills = ref<StyleDistillSummary[]>([]);
const styleDistillsLoading = ref(false);
/** 正在被「应用」到本项目的库条目 id（按钮禁用 + 文案用）。 */
const styleDistillApplying = ref<number | null>(null);
const styleDistillMsg = ref<string | null>(null);
const styleDistillErr = ref<string | null>(null);

// ── 维度自生成（发现 → 验证 → 采纳/拒绝） ──
const dimensionCandidates = ref<DimensionCandidate[]>([]);
const dimensionLoading = ref(false);
const dimensionBusy = ref<number | null>(null);
const dimensionMsg = ref<string | null>(null);
const dimensionErr = ref<string | null>(null);

const ruleInductionLoading = ref(false);
const ruleInductionMsg = ref<string | null>(null);
const ruleInductionErr = ref<string | null>(null);

function showRuleInductionResult(res: Record<string, unknown>) {
  const rules = Number(res.rules || 0);
  const passed = Number(res.passed || 0);
  const precision = res.precision as number | undefined;
  ruleInductionMsg.value =
    `归纳完成：${rules} 条，通过 ${passed} 条` +
    (precision != null ? `，precision ${precision}` : "");
}

async function waitRuleInduction(): Promise<Record<string, unknown>> {
  // 长书 9–20 对、单次最多 120 条；后台跑，前端每 2 秒轮询一次。
  for (let i = 0; i < 300; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const res = await api.getRuleInductionStatus(project.value!.id);
    const status = (res.novels?.[0]?.status || {}) as Record<string, unknown>;
    const state = String(status.status || "");
    if (state === "done") return status;
    if (state === "failed") {
      throw new Error(String(status.error || "规则归纳失败"));
    }
    ruleInductionMsg.value =
      state === "running" ? "后台归纳中…（长书约 5–15 分钟）" : "已排队，等待后台任务…";
  }
  throw new Error("归纳超时，请稍后到规则卡列表查看");
}

async function runRuleInduction() {
  if (!project.value) return;
  ruleInductionLoading.value = true;
  ruleInductionErr.value = null;
  ruleInductionMsg.value = "已提交后台归纳，正在处理…";
  try {
    const res = await api.runRuleInduction(project.value.id);
    if ((res as { status?: string }).status !== "queued") {
      showRuleInductionResult(res);
    } else {
      const status = await waitRuleInduction();
      showRuleInductionResult((status.result || {}) as Record<string, unknown>);
    }
    await loadDimensionCandidates();
  } catch (exc) {
    ruleInductionErr.value = exc instanceof Error ? exc.message : "规则归纳失败";
    ruleInductionMsg.value = null;
  } finally {
    ruleInductionLoading.value = false;
  }
}

async function loadDimensionCandidates() {
  dimensionLoading.value = true;
  dimensionErr.value = null;
  try {
    const res = await api.listDimensionCandidates();
    dimensionCandidates.value = res.candidates;
    dimensionMsg.value = `共 ${res.candidates.length} 个候选`;
  } catch (exc) {
    dimensionErr.value = exc instanceof Error ? exc.message : "加载维度候选失败";
  } finally {
    dimensionLoading.value = false;
  }
}

// ── 人物声纹卡（参考角色台词样本 + 说话习惯） ──
const voiceCards = ref<VoiceCard[]>([]);
const voiceCardsLoading = ref(false);
const voiceCardsMsg = ref<string | null>(null);
const voiceCardsErr = ref<string | null>(null);

async function loadVoiceCards() {
  if (!project.value) return;
  try {
    const res = await api.listVoiceCards(project.value.id);
    voiceCards.value = res.cards || [];
  } catch {
    voiceCards.value = [];
  }
}

async function runVoiceCards() {
  if (!project.value) return;
  voiceCardsLoading.value = true;
  voiceCardsErr.value = null;
  voiceCardsMsg.value = null;
  try {
    const res = await api.buildVoiceCards(project.value.id, null, true);
    const cards = Number((res as { cards?: number }).cards || 0);
    voiceCardsMsg.value = `已建 ${cards} 张声纹卡`;
    await loadVoiceCards();
  } catch (exc) {
    voiceCardsErr.value = exc instanceof Error ? exc.message : "建人物声纹卡失败";
  } finally {
    voiceCardsLoading.value = false;
  }
}

// ── 场景类型（模型从参考书语料发现，不用固定模板） ──
const sceneTypes = ref<SceneType[]>([]);
const sceneTypesLoading = ref(false);
const sceneTypesMsg = ref<string | null>(null);
const sceneTypesErr = ref<string | null>(null);

async function loadSceneTypes() {
  if (!project.value) return;
  try {
    const res = await api.listSceneTypes(project.value.id);
    sceneTypes.value = res.types || [];
  } catch {
    sceneTypes.value = [];
  }
}

async function runSceneTypes() {
  if (!project.value) return;
  sceneTypesLoading.value = true;
  sceneTypesErr.value = null;
  sceneTypesMsg.value = null;
  try {
    const res = await api.discoverSceneTypes(project.value.id, null, true);
    sceneTypesMsg.value = `已发现 ${(res.types || []).length} 个场景类型`;
    await loadSceneTypes();
  } catch (exc) {
    sceneTypesErr.value = exc instanceof Error ? exc.message : "发现场景类型失败";
  } finally {
    sceneTypesLoading.value = false;
  }
}

async function discoverDimensions() {
  if (!project.value) return;
  dimensionLoading.value = true;
  dimensionErr.value = null;
  try {
    await api.discoverDimensionCandidates(project.value.id);
    await loadDimensionCandidates();
  } catch (exc) {
    dimensionErr.value = exc instanceof Error ? exc.message : "发现维度失败";
  } finally {
    dimensionLoading.value = false;
  }
}

async function verifyDimension(id: number) {
  dimensionBusy.value = id;
  dimensionErr.value = null;
  try {
    await api.verifyDimensionCandidate(id);
    await loadDimensionCandidates();
  } catch (exc) {
    dimensionErr.value = exc instanceof Error ? exc.message : "验证失败";
  } finally {
    dimensionBusy.value = null;
  }
}

async function decideDimension(id: number, decision: "adopt" | "reject") {
  dimensionBusy.value = id;
  dimensionErr.value = null;
  try {
    const res = await api.decideDimensionCandidate(id, decision);
    const rerun = (res as { rerun_project_ids?: number[] }).rerun_project_ids;
    dimensionMsg.value =
      decision === "adopt"
        ? `已采纳${rerun?.length ? `；建议对项目 ${rerun.join("、")} 重蒸` : ""}`
        : "已拒绝（留痕）";
    await loadDimensionCandidates();
  } catch (exc) {
    dimensionErr.value = exc instanceof Error ? exc.message : "操作失败";
  } finally {
    dimensionBusy.value = null;
  }
}

/** 提炼档位 key → 中文名兜底（后端没给 tier_name 时也不回显 full / balanced）。 */
const DISTILL_TIER_LABELS: Record<string, string> = {
  full: "完整",
  balanced: "平衡",
  fast: "快速",
};
function distillTierLabel(d: { tier?: string | null; tier_name?: string | null }): string {
  if (d.tier_name) return d.tier_name;
  const key = String(d.tier || "").trim();
  return DISTILL_TIER_LABELS[key] || "档位未知";
}

const POLL_MS = 1500;

/**
 * 进工作台时，多久之内**刚结束**的任务值得回填展示（毫秒）。
 *
 * 超出窗口的历史任务不再自动弹出：一条上周的旧报错每次进工作台都要先关掉，
 * 那是噪声不是信息。真正想看历史的人走任务列表。
 */
const RESUME_RESULT_WINDOW_MS = 3 * 60 * 1000;

/** pending / running 都算「还在跑」。 */
const distillActive = computed(
  () =>
    distillJob.value?.status === "pending" ||
    distillJob.value?.status === "running",
);

/** 任务档位的可读名（完整 / 平衡 / 快速）；查不到就说「档位未知」。 */
const distillTierName = computed(() => {
  const key = distillJob.value?.tier;
  if (!key) return null;
  return tiers.value.find((t) => t.key === key)?.name ?? "档位未知";
});

/**
 * 跨步骤常驻横幅是否显示：跑起来时强制显示，跑完之后等用户手动收起。
 *
 * 「跨步骤常驻」是硬需求：蒸馏期间允许用户继续下一步，若进度条只挂在
 * 步骤①里，一跳步就再也看不到——等于又回到「不知道开始没有」。
 */
const showDistillBanner = computed(
  () => !!distillJob.value && (distillActive.value || !distillDismissed.value),
);

function stopDistillPolling() {
  if (distillTimer !== null) {
    clearInterval(distillTimer);
    distillTimer = null;
  }
}

function startDistillPolling(jobId: number) {
  stopDistillPolling();
  distillTimer = setInterval(() => {
    void pollDistill(jobId);
  }, POLL_MS);
}

async function pollDistill(jobId: number) {
  // 后台标签页不轮询：省请求，也避免回来时连续补发一串过期状态。
  if (document.hidden) return;
  try {
    const job = await api.getDistillJob(projectId, jobId);
    distillJob.value = job;
    if (job.status !== "pending" && job.status !== "running") {
      stopDistillPolling(); // 终态：停表，不再空转
      // 镜头任务刚跑完：刷新档案列表，用户不用手动刷新页面。
      if (job.kind === "narrative_lens" && job.status === "success") {
        void loadLensArchive();
      }
    }
  } catch (err) {
    // 轮询失败**不**打断主流程、也不弹窗：下一 tick 会再试。
    // 真正的结论由服务端任务状态兜底（它不会永远停在 running，见后端注释）。
    console.warn("提炼进度轮询失败，下个周期重试：", err);
  }
}

/**
 * 进工作台时恢复上一次还没跑完的蒸馏。
 *
 * 取不到（老后端没这几个端点 / 网络问题）时静默降级为「无进度条」，
 * 绝不用假数据假装有一条在跑的任务。
 */
async function resumeDistillJob() {
  try {
    const r = await api.listDistillJobs(projectId, 1);
    const last = r.items?.[0];
    if (!last) return;
    if (last.status === "pending" || last.status === "running") {
      distillJob.value = last;
      distillDismissed.value = false;
      startDistillPolling(last.id);
      return;
    }
    // 已终态：**只回填这次会话内刚结束的**。给三分钟窗口，是为了让上一步
    // 点了蒸馏就跳走的用户回来能看到结论；超过这个窗口的历史任务不再弹出来
    // ——否则每次进工作台都要先关掉一条上周的旧报错，那是噪声不是信息。
    const finished = last.finished_at ? Date.parse(last.finished_at) : NaN;
    const fresh =
      !Number.isNaN(finished) && Date.now() - finished < RESUME_RESULT_WINDOW_MS;
    if (fresh) {
      distillJob.value = last;
      distillDismissed.value = false;
    }
  } catch {
    /* 静默：服务端尚未升级到蒸馏端点 */
  }
}

function toggleRef(id: number) {
  const i = selectedRefs.value.indexOf(id);
  if (i >= 0) selectedRefs.value.splice(i, 1);
  else selectedRefs.value.push(id);
}

/**
 * 选语料 + 选档位一起落库。
 *
 * 合成一次 PATCH：这两个是同一步的产物，分两次提交会让「语料存了、档位没存」
 * 这种中间态真实发生（第二次失败时尤其明显）。
 */
async function saveRefs() {
  const body: Record<string, unknown> = { reference_novel_ids: selectedRefs.value };
  // 只在清单真的拿到了、且选中的 key 确实在清单里时才写档位。
  // 否则宁可不写——写进去一个未知 key 会让后端 build-narrative 直接 400。
  const known = tiers.value.some((t) => t.key === effectiveTier.value);
  if (known) body.narrative_tier = effectiveTier.value;
  await patch(body);
  kgSourceOptions.value = buildSourceOptions();
}

/**
 * 保存「事实来源书 / 续写书」。
 *
 * 空选项 = null，服务端语义是清空（回到不按书过滤 / 原创）。两个字段一起提交，
 * 因为它们是同一块设置；服务端逐字段校验「书存在 + 在本项目参考语料内」。
 */
async function saveBookScope() {
  actionNotice.value = null;
  bookSaving.value = true;
  try {
    const toId = (v: string) => (v === "" ? null : Number(v));
    project.value = await api.patchProject(projectId, {
      active_novel_id: toId(activeNovelChoice.value),
      continuation_novel_id: toId(continuationNovelChoice.value),
    });
    actionNotice.value = { kind: "ok", text: "书级事实已保存。" };
  } catch (err) {
    showActionError("书设置保存失败", err);
  } finally {
    bookSaving.value = false;
  }
}

/**
 * 角色面板改的原文边界要落库。
 *
 * 只提交**填了合法章号且在已选语料内**的条目：空着 = 这本书没有边界，
 * 服务端语义是「整本挡掉」（fail closed），不能替用户猜一个默认值。
 * 一条都没有时提交 null（清空边界）。
 */
async function saveRoleplayCutoffs(next: CutoffInputs) {
  actionNotice.value = null;
  const scope = new Set(selectedRefs.value);
  const cutoffs: ReferenceCutoff[] = [];
  for (const [key, raw] of Object.entries(next)) {
    const nid = Number(key);
    const chapter = typeof raw === "string" ? Number(raw) : raw;
    if (!Number.isInteger(nid) || !scope.has(nid)) continue;
    if (typeof chapter !== "number" || !Number.isInteger(chapter) || chapter < 1) continue;
    cutoffs.push({ novel_id: nid, chapter });
  }
  try {
    project.value = await api.patchProject(projectId, {
      reference_cutoffs: cutoffs.length ? cutoffs : null,
    });
    cutoffInputs.value = next;
  } catch (err) {
    showActionError("原文边界保存失败", err);
  }
}

// ── 文风蒸馏库（跨项目复用）──

/** 加载蒸馏库列表（active 态），供「应用」面板展示。 */
async function loadStyleDistills() {
  styleDistillsLoading.value = true;
  styleDistillErr.value = null;
  try {
    const r = await api.listStyleDistills("active");
    styleDistills.value = r.items;
  } catch (err) {
    // 蒸馏库是增强项：加载失败不该阻断主流程，静默降级即可。
    styleDistillErr.value = err instanceof Error ? err.message : String(err);
    styleDistills.value = [];
  } finally {
    styleDistillsLoading.value = false;
  }
}

/** 把蒸馏库某条目应用到本项目（复制其 style_narrative 进项目缓存）。 */
async function applyStyleDistill(id: number) {
  styleDistillApplying.value = id;
  styleDistillMsg.value = null;
  styleDistillErr.value = null;
  try {
    const updated = await api.applyStyleDistill(projectId, id);
    // 把应用结果直接写回本地项目态，让界面立刻反映「本项目已有文风档案」。
    if (project.value && updated) {
      project.value.style_narrative = updated.style_narrative ?? null;
      if (updated.narrative_tier != null) {
        project.value.narrative_tier = updated.narrative_tier;
      }
    }
    styleDistillMsg.value =
      "已应用该文风档案到本项目：生成时直接套用，无需重新提炼。";
    // 应用成功后清掉强制开关——本次「应用」已把文风档案落进项目缓存，
    // 再点「保存并开始蒸馏」若仍带着 force=true 会无谓地重新烧一遍 LLM。
    forceRedistill.value = false;
    await loadStyleDistills();
  } catch (err) {
    styleDistillErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    styleDistillApplying.value = null;
  }
}

/** 归档一条蒸馏库条目（不再被复用，但保留供查阅）。 */
async function archiveStyleDistill(id: number) {
  styleDistillApplying.value = id;
  styleDistillErr.value = null;
  try {
    await api.archiveStyleDistill(id);
    await loadStyleDistills();
  } catch (err) {
    styleDistillErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    styleDistillApplying.value = null;
  }
}

/**
 * 保存语料 + 档位，然后**提交后台蒸馏**。
 *
 * 这里与旧版的差别是修掉一个真实的竞态：旧版写的是
 * `saveRefs(); goStep(2)` —— `saveRefs()` 返回的 Promise 没人 await，
 * PATCH 还在飞就已经跳到步骤②，PATCH 失败更是变成 unhandled rejection、
 * 界面零提示。于是用户看到的就是「点了没生效就下一步了」。
 *
 * 现在：await 到底 + try/catch 出可见错误态 + 成功后立刻渲染进度条。
 * **不自动跳步** —— 先让人看见「已提交，后台运行中」，跳步交给用户决定。
 */
async function startDistillAndStay() {
  if (distillSubmitting.value) return;
  distillSubmitting.value = true;
  distillErr.value = null;
  distillNotice.value = null;
  try {
    await saveRefs();
    const started = await submitDistill(forceRedistill.value);
    // 未选语料（自由生成）时没有可蒸馏的东西 —— 保持旧版语义：直接往下走；
    // 真的发起了蒸馏才留下这一步，让人先看见「已提交、后台运行中」。
    if (!started) goStep(2);
  } catch (err) {
    distillErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    distillSubmitting.value = false;
  }
}

/**
 * 跳过（自由生成）：**明确不发起蒸馏**。
 *
 * 自由生成没有参考语料，蒸馏也无从下手（后端会 400）。这里同时把
 * 「未选语料 → 不蒸馏」这件事写进文案，让用户清楚两个按钮的区别不只是跳步。
 */
async function skipRefs() {
  if (distillSubmitting.value) return;
  distillSubmitting.value = true;
  distillErr.value = null;
  distillNotice.value = null;
  try {
    selectedRefs.value = [];
    await saveRefs();
    stopDistillPolling();
    distillJob.value = null;
    goStep(2);
  } catch (err) {
    distillErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    distillSubmitting.value = false;
  }
}

/**
 * 提交一次后台蒸馏。
 *
 * @returns true = 真的发起了任务；false = 条件不满足（未选语料），已给出说明。
 */
async function submitDistill(
  force = false,
  kind: "narrative" | "narrative_lens" = "narrative",
): Promise<boolean> {
  if (!selectedRefs.value.length) {
    distillNotice.value = "未选参考语料 → 本次为自由生成，不发起提炼。";
    stopDistillPolling();
    distillJob.value = null;
    return false;
  }
  const r = await api.startDistill(
    projectId, effectiveTier.value || null, force, kind);
  // 一旦真正发起了任务，立刻清掉强制开关：后台运行已在跑，复选框的使命结束。
  // 否则运行期间再点一次「保存并开始蒸馏」会带着 force=true 又起一条强制任务，
  // 等于把同一份语料烧两遍 LLM。下一轮若还想强制重算，用户重新勾即可。
  forceRedistill.value = false;
  // 立刻造一个乐观快照：**点下去就有反馈**，不等第一个轮询 tick 回来。
  // 少了这一步，用户点击后会有 1.5s 的「什么都没发生」窗口。
  const cacheNote =
    r.cache_source === "library"
      ? "✓ 已复用文风档案库里已有的档案（同语料+同档位），本次未重新调用模型，秒级返回。"
      : "✓ 已复用本项目已缓存的文风档案（上次提炼结果），本次未重新调用模型，秒级返回。";
  distillJob.value = {
    id: r.job_id,
    project_id: projectId,
    tier: r.tier ?? effectiveTier.value ?? null,
    status: r.status,
    stage: r.reused
      ? "已在运行中，已切到该任务的进度"
      : r.from_cache
        ? "命中缓存，将直接复用"
        : "已提交，等待后台开始",
    progress_current: 0,
    progress_total: 0,
    n_chapters: null,
    rule_count: null,
    rejected: null,
    error: null,
    created_at: null,
    started_at: null,
    finished_at: null,
  };
  distillDismissed.value = false;
  distillNotice.value = r.reused
    ? "该产物的提炼已在运行中，已切到那条任务的进度。"
    : r.from_cache
      ? `${cacheNote} 如需重新提炼，请勾选「强制重新提炼」后再点一次。`
      : kind === "narrative_lens"
        ? "镜头档案已提交，后台运行中 —— 进度显示在下方蒸馏任务区。"
        : "已提交，提炼后台运行中 —— 可继续下一步，进度不会丢。";
  startDistillPolling(r.job_id);
  void pollDistill(r.job_id); // 立刻拉一次，不等第一个 tick
  return true;
}

/** 提交并行的镜头档案蒸馏（不替换旧文风档案）。 */
async function startLensDistillAndStay() {
  if (lensSubmitting.value) return;
  lensSubmitting.value = true;
  lensNotice.value = null;
  lensErr.value = null;
  try {
    await saveRefs();
    const started = await submitDistill(
      forceRedistill.value, "narrative_lens");
    if (started) {
      lensNotice.value =
        "镜头档案已提交；下方进度条跟踪的是这次任务，旧文风档案不受影响。";
    }
  } catch (err) {
    lensErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    lensSubmitting.value = false;
  }
}

async function nextFromGenre() {
  if (!project.value?.genre) return;
  await patch({ genre: project.value.genre });
  goStep(3);
}

/** 题材是开放集合：把自定义输入写进 project.genre（不校验是否在常见列表里）。 */
const genreCustom = ref("");
function applyCustomGenre() {
  const text = genreCustom.value.trim();
  if (!text || !project.value) return;
  project.value.genre = text;
  genreCustom.value = "";
}
async function nextFromStyle() {
  if (!project.value?.style) return;
  await patch({ style: project.value.style });
  goStep(4);
}

/** 文风是开放集合：把自定义输入写进 project.style（不校验是否在常见列表里）。 */
const styleCustom = ref("");
function applyCustomStyle() {
  const text = styleCustom.value.trim();
  if (!text || !project.value) return;
  project.value.style = text;
  styleCustom.value = "";
}

// —— 步骤 4：大概内容 / 让模型出方案 ——
async function runPropose() {
  proposing.value = true;
  proposingErr.value = null;
  proposalNote.value = null;
  try {
    const r = await api.proposePremise(projectId);
    proposals.value = r.proposals || [];
    proposalNote.value = r.note || null;
  } catch (err) {
    proposingErr.value = err instanceof Error ? err.message : String(err);
  } finally {
    proposing.value = false;
  }
}
async function savePremise() {
  await patch({ premise: premiseDraft.value || null });
}

// —— 步骤 5：构思 ——
async function runAsk() {
  actionNotice.value = null;
  asking.value = true;
  questions.value = [];
  questionNote.value = null;
  for (const k of Object.keys(answers)) delete answers[k];
  try {
    const r = await api.expertQuestions(projectId);
    questions.value = r.questions || [];
    questionNote.value = r.note || null;
  } catch (err) {
    showActionError("专家问题生成失败", err);
  } finally {
    asking.value = false;
  }
}
async function buildBible() {
  actionNotice.value = null;
  buildingBible.value = true;
  try {
    if (project.value?.mode) await patch({ mode: project.value.mode });
    const ans = questions.value.length ? { ...answers } : null;
    const b = await api.buildBible(projectId, ans);
    bible.value = b;
    await patch({ plot_bible: b, status: "planned" });
    goStep(6);
  } catch (err) {
    showActionError("剧情构思失败", err);
  } finally {
    buildingBible.value = false;
  }
}

// —— 步骤 6：生成（流式） ——
// 流式正文容器：仅当用户已经停在底部时才自动跟随，避免「页面被拽着往下滚」。
function followLiveBox() {
  const el = liveBox.value;
  if (!el) return;
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  if (nearBottom) el.scrollTop = el.scrollHeight;
}

async function runGenerate() {
  actionNotice.value = null;
  streaming.value = true;
  streamedText.value = "";
  lastText.value = "";
  batchCount.value = 0;
  genKgMsg.value = null; // 新一轮开始：清掉上一轮的簿记提示，只反映本轮结果
  genKgLevel.value = "";
  genQuality.value = []; // 质量回执同样按轮算：多段续写时累积，不跨轮堆叠
  genOutlineNotices.value = []; // 章纲回执同理：只反映本轮提示词实际收到的章纲
  genStructureNotices.value = []; // 结构检查回执同理：只反映本轮实际跑出来的三项
  try {
    for (let i = 0; i < chaptersPerGen.value; i++) {
      await api.generateStream(
        projectId,
        generationLength.value,
        (text) => {
          streamedText.value += text;
          followLiveBox(); // 仅在读者本就在底部时跟随，绝不强制下拉页面
        },
        async (meta) => {
          lastText.value = streamedText.value;
          batchCount.value = i + 1;
          // 流式 done 带 KG 簿记：就地（第 6 步）暴露，别藏到第 7 步。
          applyGenKg(meta.kg);
          // 续写路径两个信号：已重写留痕（①）与文风偏离告警（③）。
          applyRewriteInfo(meta.rewrite_info, meta.segment_no);
          applyStyleWarning(meta.style_warning, meta.segment_no);
          applyColloquialReport(
            meta.dialogue_colloquial,
            meta.narrative_repetition,
            meta.segment_no,
          );
          applyGenerationWarnings(meta.warnings, meta.segment_no);
          applyCrossChapterReport(meta.cross_chapter, meta.segment_no);
          applyCoherenceReport(meta.coherence, meta.segment_no, meta.id);
          applyNarrativeRuntimeReport(meta.narrative_runtime, meta.segment_no);
          applyOutlineNotice(meta.outline);
          applyStructureCheck(meta.structure_check, meta.segment_no);
          await loadGenerations();
          void afterChapter(generations.value.find(g=>g.id===meta.id)?.chapter_range);
          refreshPriorIfOpen(); // 每段生成完前情都变了，面板开着就同步刷新
        },
        undefined,
        undefined,
        undefined,
        undefined,
        foreshadowMode.value,
        false, null, null, null,
        chaptersPerGen.value === 1 ? consentForCurrentPage() : undefined,
      );
    }
  } catch (err) {
    if (!(err instanceof WritingCancelled)) showActionError("正文生成失败", err);
  } finally {
    streaming.value = false;
  }
}

/**
 * 作者 Agent：大纲 → 写手 → 助理终审（异步任务 + 轮询）。
 *
 * 与 `runGenerate` 的区别：那条只跑写手、正文流式回显；这条会先确保章纲
 * 存在、写完后由助理终审，并把三段结论一起回传。写手一章实测 20 分钟，
 * 所以走后台任务而不是 SSE。
 */
async function runAuthorAgent() {
  actionNotice.value = null;
  authorResult.value = null;
  authorRunning.value = true;
  authorStage.value = "正在登记任务";
  try {
    const created = await api.runAuthorAgent(projectId, {
      max_chars: generationLength.value,
    });
    const jobId = created.job_id;
    if (!jobId) throw new Error("任务创建失败，请重试");

    // 分钟级任务：2 秒轮询，最多等 120 分钟。
    // 写手一章 20–25 分钟，终审 fail 后还会自动返修再写一轮，60 分钟不够。
    let job = await api.getAuthorJob(projectId, jobId);
    let attempts = 0;
    while (job.status === "pending" || job.status === "running") {
      authorStage.value = job.stage || "正在编排";
      if (++attempts > 3600) throw new Error("任务超时，请稍后刷新页面查看结果");
      await new Promise((resolve) => setTimeout(resolve, 2000));
      job = await api.getAuthorJob(projectId, jobId);
    }
    if (job.status === "failed") {
      throw new Error(job.error || "作者编排失败");
    }

    authorResult.value = job.result ?? null;
    const review = job.result?.assistant;
    if (review?.status === "pass") {
      actionNotice.value = {
        kind: "ok",
        text: `第 ${job.result?.chapter_range || "本"} 章已通过助理终审（${review.score} 分）`,
      };
    } else {
      actionNotice.value = {
        kind: "err",
        text: `助理终审未通过（${review?.score ?? 0} 分）：${
          (review?.issues || []).map((i) => i.message).join("；") || "需人工处理"
        }`,
      };
    }
    await loadGenerations();
    await resumeTheatreDraft();
    refreshPriorIfOpen();
    await loadReviewHistory();
  } catch (err) {
    showActionError("作者编排失败", err);
  } finally {
    authorRunning.value = false;
    authorStage.value = "";
  }
}

async function resumeTheatreDraft(): Promise<void> {
  const state = window.history.state;
  const draft = state?.theatreDraft;
  if (route.path !== "/projects/" + projectId || typeof draft !== "string" || !draft.trim()) return;
  const {theatreDraft, theatreChapter, ...rest} = state;
  window.history.replaceState(rest, "");
  const chapter = Number.isInteger(theatreChapter) ? Number(theatreChapter) : null;
  await nextTick();
  openWritingPanel("continue", draft, project.value?.work_type === "short" ? null : chapter);
}

async function runRegenerate(g: { id: number; segment_no: number }) {  actionNotice.value = null;
  delete segmentSaved[g.id]; // 重新生成会覆盖正文，旧的「已保存」回执不再成立
  regenState.value[g.id] = { text: "", loading: true };
  genKgMsg.value = null; // 同上：本轮重生成的簿记结果覆盖上一轮提示
  genKgLevel.value = "";
  genQuality.value = []; // 同上：一次性动作，回执只反映这一次
  genOutlineNotices.value = []; // 同上：章纲回执只反映这一次
  genStructureNotices.value = []; // 同上：结构检查回执只反映这一次
  try {
    await api.regenerateStream(
      projectId,
      g.segment_no,
      generationLength.value,
      (text) => {
        regenState.value[g.id].text += text;
      },
      async (meta) => {
        // 重生成会全量 replay：簿记结果就地（第 6 步）暴露。
        applyGenKg(meta.kg);
        // regen 只管 AI 腔告警（形态②）：它不重算文风距离，后端也不发 style_warning。
        applyRewriteInfo(meta.rewrite_info, meta.segment_no);
        applyColloquialReport(
          meta.dialogue_colloquial,
          meta.narrative_repetition,
          meta.segment_no,
        );
        applyGenerationWarnings(meta.warnings, meta.segment_no);
        applyCrossChapterReport(meta.cross_chapter, meta.segment_no);
        applyCoherenceReport(meta.coherence, meta.segment_no, meta.id);
        applyNarrativeRuntimeReport(meta.narrative_runtime, meta.segment_no);
        applyOutlineNotice(meta.outline);
        // 重生成不重算结构检查（后端 regen 路径不发射 structure_check），
        // 这里不塞旧值、也不编造一行「跳过」。
        await loadGenerations();
        void afterChapter(generations.value.find(g=>g.id===meta.id)?.chapter_range);
        refreshPriorIfOpen(); // 重生成会重算受影响的卷摘要与主线，前情报告同步刷新
      },
      undefined,
      undefined,
      undefined,
      foreshadowMode.value,
    );
  } catch (err) {
    showActionError("段落重新生成失败", err);
  } finally {
    if (regenState.value[g.id]) regenState.value[g.id].loading = false;
  }
}

// ===========================================================================
// 局部改写：含糊指令先澄清候选（2026-11-12）
// ---------------------------------------------------------------------------
// 「某处写得太平了」这类指令**不指明位置**。后端不会再让模型自己挑区间：
// 第一轮只回 2–4 个候选（202），由用户点选或「都不对」补充说明；选定后
// 才按该区间走 Tier A 改写。澄清阶段不写正文——这里展示的片段是后端按
// 编号从原文截的，不是模型复述。
// ===========================================================================
type LocalRewriteState = {
  open: boolean;
  instruction: string;
  busy: boolean;
  error: string | null;
  notice: string | null;
  clarificationId: number | null;
  round: number;
  maxRounds: number;
  candidates: AssistantClarifyCandidate[];
  note: string;
  showNote: boolean;
};

const localRewrites = ref<Record<number, LocalRewriteState>>({});

function localState(g: { id: number }): LocalRewriteState {
  if (!localRewrites.value[g.id]) {
    localRewrites.value[g.id] = {
      open: false,
      instruction: "",
      busy: false,
      error: null,
      notice: null,
      clarificationId: null,
      round: 0,
      maxRounds: 2,
      candidates: [],
      note: "",
      showNote: false,
    };
  }
  return localRewrites.value[g.id];
}

function toggleLocalRewrite(g: { id: number }) {
  const s = localState(g);
  s.open = !s.open;
}

type SegmentRef = { id: number; segment_no: number };

// ===== 手动改正文 =====
// 不走模型、不走提案：用户自己改字，保存到 generations.text。
// 只改 text；复读/文风结论由后端清成「未检测」，摘要与图谱仍是旧的。
type SegmentTextRef = SegmentRef & { text: string | null; text_version?: string };
type SegmentEditState = {
  text: string;
  busy: boolean;
  error: string | null;
};

const segmentEdits = reactive<Record<number, SegmentEditState>>({});
/** 保存回执：不仅说「已保存」，还要如实说总结/图谱有没有跟上。 */
type SegmentSaveNote = { ok: boolean; text: string };
const segmentSaved = reactive<Record<number, SegmentSaveNote>>({});

/** 把后端的 cascade 结果翻成一句人话。 */
function cascadeNote(cascade?: GenerationEditCascade): SegmentSaveNote {
  if (!cascade) return { ok: true, text: "正文已保存。" };
  if (cascade.skipped) {
    return { ok: true, text: "正文没有改动，未重算总结与图谱。" };
  }
  const parts = ["正文已保存"];
  parts.push(cascade.summary && cascade.tree ? "剧情总结已重算" : "剧情总结未重算");
  parts.push(cascade.kg ? "图谱已重建" : "图谱重建未完成");
  if (cascade.v3_enqueued) parts.push("v3 抽取已排队");
  const text = parts.join("；") + "。";
  return {
    ok: cascade.errors.length === 0,
    text: cascade.errors.length ? `${text} ${cascade.errors.join("；")}` : text,
  };
}

function toggleSegmentEdit(g: SegmentTextRef): void {
  if (segmentEdits[g.id]) {
    delete segmentEdits[g.id];
    return;
  }
  delete segmentSaved[g.id];
  segmentEdits[g.id] = { text: g.text ?? "", busy: false, error: null };
  expandedSegs[g.id] = true;
}

async function saveSegmentEdit(g: SegmentTextRef): Promise<void> {
  const s = segmentEdits[g.id];
  if (!s || s.busy) return;
  const text = s.text.trim();
  if (!text) {
    s.error = "正文不能为空。";
    return;
  }
  s.busy = true;
  s.error = null;
  try {
    const res = await api.updateGenerationText(projectId, g.id, text, g.text_version);
    g.text = res.text ?? text;
    g.text_version = res.text_version;
    delete segmentEdits[g.id];
    segmentSaved[g.id] = cascadeNote(res.cascade);
    // 预览区若正显示这一段，让它从 generations 重新取新正文。
    if (latestGeneration.value?.id === g.id) lastText.value = null;
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.busy = false;
  }
}

/** Ctrl/⌘ + Enter 保存，避免长文编辑时还要去够按钮。 */
function onSegmentEditKey(e: KeyboardEvent, g: SegmentTextRef): void {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    void saveSegmentEdit(g);
  }
}

/** 发一次 invoke-generation；202 时把候选摆出来，200 时刷新正文。 */
async function callLocalRewrite(
  g: SegmentRef,
  s: LocalRewriteState,
  extra: {
    clarification_id?: number | null;
    selected?: { from_index: number; to_index: number } | null;
    clarify_reply?: string | null;
  },
): Promise<void> {
  const res = await api.assistantInvokeGeneration({
    project_id: projectId,
    action: "regenerate_segment",
    segment_no: g.segment_no,
    instruction: s.instruction.trim(),
    ...extra,
  });
  if (res.status === "needs_clarification") {
    s.clarificationId = res.clarification_id;
    s.round = res.round;
    s.maxRounds = res.max_rounds;
    s.candidates = res.candidates;
    s.showNote = false;
    s.notice = `${res.message}（第 ${res.round}/${res.max_rounds} 轮，每个候选最多 ${res.limit} 句）`;
    return;
  }
  // 正文已落库，但后端可能带回「没完全照做」的提示（局部指令被整段重写 /
  // 篇幅跌幅过大 / 文风硬指标未达标）。这些提示自带具体字数与比例，直接列出，
  // 不合并、不改写 —— 否则用户只看到「已改写：N 字」，以为一切照办。
  const feedback = rewriteFeedbackLines(res);
  s.notice = [`已改写：${res.chars} 字`, ...feedback].join("\n");
  delete segmentSaved[g.id]; // 模型改写同样覆盖了手动保存的版本
  s.candidates = [];
  s.clarificationId = null;
  s.showNote = false;
  s.note = "";
  await loadGenerations();
}

async function submitLocalRewrite(g: SegmentRef): Promise<void> {
  const s = localState(g);
  if (!s.instruction.trim()) {
    s.error = "请先写一句改写要求。";
    return;
  }
  s.busy = true;
  s.error = null;
  s.notice = null;
  try {
    await callLocalRewrite(g, s, {});
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.busy = false;
  }
}

async function chooseLocalCandidate(
  g: SegmentRef,
  c: AssistantClarifyCandidate,
): Promise<void> {
  const s = localState(g);
  if (s.clarificationId == null) return;
  s.busy = true;
  s.error = null;
  try {
    await callLocalRewrite(g, s, {
      clarification_id: s.clarificationId,
      selected: { from_index: c.from_index, to_index: c.to_index },
    });
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.busy = false;
  }
}

async function submitLocalNote(g: SegmentRef): Promise<void> {
  const s = localState(g);
  if (s.clarificationId == null) return;
  if (!s.note.trim()) {
    s.error = "请先补一句说明（例如「后面那句，写小杨推门的」）。";
    return;
  }
  s.busy = true;
  s.error = null;
  try {
    await callLocalRewrite(g, s, {
      clarification_id: s.clarificationId,
      clarify_reply: s.note.trim(),
    });
    s.note = "";
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.busy = false;
  }
}

// ===========================================================================
// 定向返修：先读「文风档案说这段哪里不对」，再把这几条要求交给既有重写链路
// ---------------------------------------------------------------------------
// 诊断端点不调模型，只做规则命中 + 指标偏离；执行仍走 invoke-generation，
// 因此快照、回滚、AgentRun 审计都与手动重写一致。
// ===========================================================================
type RepairPanelState = {
  open: boolean;
  loading: boolean;
  busy: boolean;
  error: string | null;
  notice: string | null;
  plan: StyleRepairPlan | null;
};

const repairPlans = reactive<Record<number, RepairPanelState>>({});
/** 一键自动返修：确定性修复 + 模型定向重写 + 验收回滚。 */
const autoRepairs = reactive<Record<number, { busy: boolean }>>({});

function autoRepairState(g: { id: number }): { busy: boolean } {
  if (!autoRepairs[g.id]) autoRepairs[g.id] = { busy: false };
  return autoRepairs[g.id];
}

function repairState(g: { id: number }): RepairPanelState {
  if (!repairPlans[g.id]) {
    repairPlans[g.id] = {
      open: false,
      loading: false,
      busy: false,
      error: null,
      notice: null,
      plan: null,
    };
  }
  return repairPlans[g.id];
}

async function toggleRepairPlan(g: SegmentRef): Promise<void> {
  const s = repairState(g);
  s.open = !s.open;
  if (!s.open || s.plan || s.loading) return;
  s.loading = true;
  s.error = null;
  s.notice = null;
  try {
    s.plan = await api.styleRepairPlan(projectId, g.segment_no);
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.loading = false;
  }
}

async function runTargetedRepair(g: SegmentRef): Promise<void> {
  const s = repairState(g);
  const plan = s.plan;
  if (!plan?.instruction || s.busy) return;
  s.busy = true;
  s.error = null;
  s.notice = null;
  try {
    const res = await api.assistantInvokeGeneration({
      project_id: projectId,
      action: "regenerate_segment",
      segment_no: g.segment_no,
      instruction: plan.instruction,
    });
    if (res.status === "needs_clarification") {
      s.error = "返修指令被判定为局部改写，需要补充修改范围；请改用「局部改写」。";
      return;
    }
    delete segmentSaved[g.id];
    s.open = false;
    s.plan = null;
    // 定向返修同样可能「已保存但没完全照做」，提示与局部改写共用一份口径。
    const feedback = rewriteFeedbackLines(res);
    actionNotice.value = {
      kind: "ok",
      text: [
        `已定向返修第 ${g.segment_no} 段：${res.chars} 字。可在下方「重写快照与回滚」退回。`,
        ...feedback,
      ].join("\n"),
    };
    await loadGenerations();
  } catch (err) {
    s.error = errorText(err);
  } finally {
    s.busy = false;
  }
}

async function runAutoRepair(g: SegmentRef): Promise<void> {
  const s = autoRepairState(g);
  if (s.busy) return;
  s.busy = true;
  try {
    const res = await api.autoRepairSegment(projectId, g.segment_no, {
      apply_deterministic: true,
      use_model: true,
    });
    delete segmentSaved[g.id];
    const bits: string[] = [];
    if (res.deterministic?.punctuation?.fixed) {
      bits.push(`补标点 ${res.deterministic.punctuation.fixed} 处`);
    }
    if (res.deterministic?.numbers?.fixed) {
      bits.push(`校正字数回指 ${res.deterministic.numbers.fixed} 处`);
    }
    if (res.deterministic?.multi_speaker?.split) {
      bits.push(`拆双人同段 ${res.deterministic.multi_speaker.split} 处`);
    }
    if (res.model?.used) {
      if (res.rolled_back) {
        const failed = (res.acceptance?.checks || [])
          .filter((c) => !c.ok)
          .map((c) => c.name)
          .join("、");
        bits.push(`模型改写未过验收${failed ? `（${failed}）` : ""}，已回滚`);
      } else {
        bits.push("模型定向改写 1 次");
      }
    } else if (res.model?.error) {
      bits.push(`模型未执行：${res.model.error}`);
    }
    if (!bits.length) bits.push("未发现需要自动修的问题");
    actionNotice.value = {
      kind: res.acceptance && !res.acceptance.ok ? "err" : "ok",
      text: `第 ${g.segment_no} 段自动返修：${bits.join("，")}。`,
    };
    await loadGenerations();
  } catch (err) {
    actionNotice.value = {
      kind: "err",
      text: `第 ${g.segment_no} 段自动返修失败：${errorText(err)}`,
    };
  } finally {
    s.busy = false;
  }
}

async function runExport() {
  actionNotice.value = null;
  try {
    await api.exportTxt(projectId, project.value?.title || "novel");
    actionNotice.value = { kind: "ok", text: "正文导出已开始，请在浏览器下载记录中查看。" };
  } catch (err) {
    showActionError("正文导出失败", err);
  }
}

// ── 阶段 D：成品导出面板（TXT / Markdown / EPUB + AI 标识 + 发布前检查）──
const exportPanelOpen = ref(false);
const exportFormat = ref<ExportFormat>("txt");
const exportAiLabel = ref(true);
const lastExportFormat = ref<ExportFormat | null>(null);
const preflightReport = ref<PreflightReport | null>(null);
const preflightLoading = ref(false);
const preflightError = ref<string | null>(null);
const exportBusy = ref(false);

const preflightChecksView = computed(() =>
  (preflightReport.value?.checks || []).map((check) => {
    const view = preflightCheckItems(check);
    return {
      check,
      statusLabel: preflightStatusLabel(check.status),
      lines: view.lines,
      more: view.more,
    };
  }),
);

function openExportPanel(): void {
  actionNotice.value = null;
  exportFormat.value = lastExportFormat.value || "txt";
  preflightReport.value = null;
  preflightError.value = null;
  exportPanelOpen.value = true;
  void loadPreflight();
}

async function loadPreflight(): Promise<void> {
  preflightLoading.value = true;
  preflightError.value = null;
  try {
    preflightReport.value = await api.preflight(projectId);
  } catch (err) {
    preflightReport.value = null;
    preflightError.value = errorText(err);
  } finally {
    preflightLoading.value = false;
  }
}

function closeExportPanel(): void {
  exportPanelOpen.value = false;
  lastExportFormat.value = exportFormat.value;
}

async function runExportBook(force = false): Promise<void> {
  if (exportBusy.value) return;
  exportBusy.value = true;
  actionNotice.value = null;
  const fmt = exportFormat.value;
  try {
    await api.exportBook(projectId, {
      format: fmt,
      aiLabel: exportAiLabel.value,
      force,
      fallbackName: project.value?.title || "novel",
    });
    closeExportPanel();
    actionNotice.value = {
      kind: "ok",
      text: `成品导出已开始（${exportFormatLabel(fmt)}），请在浏览器下载记录中查看。`,
    };
  } catch (err) {
    showActionError("成品导出失败", err);
  } finally {
    exportBusy.value = false;
  }
}

// ===========================================================================
// 前情预检：把「真正下发的那份前情」摆到台面上
// ---------------------------------------------------------------------------
// 为什么必须有这个面板：步骤 2 之后前情不再是「把所有摘要拼起来」，而是一个
// **有预算、分层、会丢东西**的构造物——丢了的卷、退化的档位、超预算的事实，
// 全都发生在用户看不见的地方。看不见的裁剪 = 用户只会觉得「它怎么又忘了」，
// 却永远定位不到原因。
//
// 设计要点：覆盖证明由**前端从渲染文本独立重算**，不转述后端的 report.uncovered。
// 后端若哪天回归（比如又出现信息空洞），这里会先报红——面板是哨兵，不是复读机。
// ===========================================================================
const priorOpen = ref(false);
const priorLoading = ref(false);
const priorErr = ref<string | null>(null);
/** 这次读取已经等了多少秒（>2s 才显示，避免一闪而过的数字）。 */
const priorElapsed = ref(0);
const plan = ref<GeneratePlan | null>(null);
const priorTab = ref<"blocks" | "system" | "user">("blocks");

/** 前情预检的硬超时：后端卡住（库被占用等）时不能让用户无限等。 */
const PRIOR_TIMEOUT_MS = 120_000;
let priorTick: number | null = null;
let priorAbort: AbortController | null = null;
/** 请求序号：点「刷新」会取消上一次，旧请求的 finally 不能改新请求的状态。 */
let priorSeq = 0;

function stopPriorTick(): void {
  if (priorTick !== null) {
    window.clearInterval(priorTick);
    priorTick = null;
  }
}

type PriorLayer = "spine" | "volume" | "recent" | "other";

interface PriorPart {
  layer: PriorLayer;
  head: string;
  body: string;
  chars: number;
  /** 该段声明覆盖的段区间（主线/卷/近情都有；识别不出的段为 null）。 */
  range: [number, number] | null;
}

const LAYER_META: Record<
  PriorLayer,
  { name: string; desc: string }
> = {
  spine: {
    name: "主线骨架",
    desc: "跨卷主线。优先级最高，永不被裁；只覆盖 ≤1 卷时故意不渲染（否则纯开销）。",
  },
  volume: {
    name: "卷情摘要",
    desc: "每 8 段一卷。预算不够时丢最老的卷（它已被主线粗覆盖，丢了不留洞）。",
  },
  recent: {
    name: "近情逐段",
    desc: "最近若干段的摘要，逐段保留。这是覆盖下限，不被裁。",
  },
  other: {
    name: "未识别片段",
    desc: "前缀格式不符合约定，前情拼装可能出问题了，建议检查一下。",
  },
};

const RE_SPINE = /^\[主线(?:·覆盖至卷\s*(\d+)（段\s*(\d+)\s*-\s*(\d+)）)?\]\s*([\s\S]*)$/;
const RE_VOLUME = /^\[卷\s*(\d+)\s*[｜|]\s*段\s*(\d+)\s*[-–—~]\s*(\d+)\]\s*([\s\S]*)$/;
const RE_RECENT = /^\[近情·段\s*(\d+)\]\s*([\s\S]*)$/;

function parsePriorParts(blocks: string[]): PriorPart[] {
  return blocks.map((raw) => {
    const text = raw.replace(/\n+$/, "");
    let m = RE_VOLUME.exec(text);
    if (m) {
      return {
        layer: "volume",
        head: `卷 ${m[1]}｜段 ${m[2]}-${m[3]}`,
        body: m[4],
        chars: text.length,
        range: [Number(m[2]), Number(m[3])],
      };
    }
    m = RE_RECENT.exec(text);
    if (m) {
      const s = Number(m[1]);
      return {
        layer: "recent",
        head: `段 ${s}`,
        body: m[2],
        chars: text.length,
        range: [s, s],
      };
    }
    m = RE_SPINE.exec(text);
    if (m) {
      return {
        layer: "spine",
        head: m[2] ? `覆盖至卷 ${m[1]}（段 ${m[2]}-${m[3]}）` : "全篇",
        body: m[4],
        chars: text.length,
        range: m[2] ? [Number(m[2]), Number(m[3])] : null,
      };
    }
    return { layer: "other", head: "无法识别", body: text, chars: text.length, range: null };
  });
}

/** 段区间显示：单段写「17」，跨段写「1-8」——近情是逐段摘要，写成 17-17 是噪音。 */
function fmtRange(r: [number, number] | null): string {
  if (!r) return "段号未知";
  return r[0] === r[1] ? String(r[0]) : `${r[0]}-${r[1]}`;
}

/** 时间统一按中文习惯显示，避免浏览器默认的 12 小时制 AM/PM。 */
const fmtDateTime = fmtDateTimeShared;

const priorParts = computed(() => parsePriorParts(plan.value?.prior_blocks || []));

/** 按层归组，用于「构成」表。渲染顺序保持前情片段的原序。 */
const priorGroups = computed(() => {
  const g: Record<PriorLayer, PriorPart[]> = {
    spine: [],
    volume: [],
    recent: [],
    other: [],
  };
  for (const p of priorParts.value) g[p.layer].push(p);
  return g;
});

/** 分层字数（预算条按层堆叠着色，占比一眼可见）。 */
const priorBar = computed(() => {
  const total = Math.max(1, plan.value?.prior_report.chars || 1);
  const budget = Math.max(1, plan.value?.prior_report.budget_chars || 1);
  const order: PriorLayer[] = ["spine", "volume", "recent", "other"];
  const segs = order
    .map((layer) => {
      const chars = priorGroups.value[layer].reduce((a, p) => a + p.chars + 1, 0);
      return { layer, chars, pctOfBudget: (chars / budget) * 100 };
    })
    .filter((s) => s.chars > 0);
  const usedPct = Math.min(100, ((plan.value?.prior_report.chars || 0) / budget) * 100);
  return { segs, usedPct, total, budget };
});

/**
 * 覆盖证明：**前端独立重算**，只读渲染出来的前情片段文本。
 *
 * 后端 report.uncovered 是「自报」；这里把同一件事从文本再算一遍，两者必须一致。
 * 不一致 = 模块的对外承诺破了个口子，面板立刻能看见。
 */
const coverageProof = computed(() => {
  const p = plan.value;
  const n = p?.prior_report.n_segments || 0;
  if (!p || !n) return null;

  const counts = new Array<number>(n + 1).fill(0);
  const coarse = new Set<number>();
  for (const part of priorParts.value) {
    if (!part.range) continue;
    if (part.layer === "spine") {
      for (let s = part.range[0]; s <= part.range[1]; s++) coarse.add(s);
    } else {
      for (let s = part.range[0]; s <= part.range[1]; s++) {
        if (s >= 1 && s <= n) counts[s] += 1;
      }
    }
  }

  const holes: number[] = [];
  for (let s = 1; s <= n; s++) {
    if (counts[s] === 0 && !coarse.has(s)) holes.push(s);
  }
  const multi: number[] = [];
  for (let s = 1; s <= n; s++) if (counts[s] > 1) multi.push(s);

  const contiguous =
    multi.length > 0 && multi[multi.length - 1] - multi[0] + 1 === multi.length;
  const tooDeep = multi.filter((s) => counts[s] > 2);

  // 与后端自报比对（排序后逐项相等才算互证通过）
  const reported = [...(p.prior_report.uncovered || [])].sort((a, b) => a - b);
  const agrees = holes.length === reported.length && holes.every((v, i) => v === reported[i]);

  return {
    n,
    holes,
    overlap: multi,
    overlapContiguous: contiguous,
    overlapTooDeep: tooDeep,
    agrees,
  };
});

/** 需要立刻报红/报黄的问题清单（severity: err 破坏承诺 · warn 值得知道）。 */
const priorIssues = computed(() => {
  const out: { severity: "err" | "warn"; text: string }[] = [];
  const p = plan.value;
  const proof = coverageProof.value;
  if (!p) return out;

  if (proof && proof.holes.length) {
    const head = proof.holes.slice(0, 8).join("、");
    const more = proof.holes.length > 8 ? `…共 ${proof.holes.length} 段` : "";
    out.push({
      severity: "err",
      text: `前情有洞：段 ${head}${more} 没有任何层覆盖。这些段的内容模型看不到，等于凭空失忆。`,
    });
  }
  if (proof && !proof.holes.length && !proof.agrees) {
    out.push({
      severity: "err",
      text: `覆盖自证不一致：本地独立重算是「无洞」，系统却自报 [${(p.prior_report.uncovered || []).join(", ")}]。两边必须一致，否则前情的正确性失去可核性。`,
    });
  }
  if (proof && proof.overlapTooDeep.length) {
    out.push({
      severity: "err",
      text: `重叠过深：段 ${proof.overlapTooDeep.slice(0, 8).join("、")} 被 3 层以上同时覆盖。已知的唯一合法重叠是「跨界卷摘要 × 近情窗口」这一处衔接，不该更深。`,
    });
  }
  if (proof && proof.overlap.length && !proof.overlapContiguous) {
    out.push({
      severity: "err",
      text: `重叠区不连续（${proof.overlap.join("、")}）。合法重叠只能是紧贴窗口前沿的一段连续衔接，散开说明拼装逻辑出了问题。`,
    });
  }
  if (p.prior_report.degraded) {
    out.push({
      severity: "warn",
      text: `已退化为「全量逐段拼接」（${p.prior_report.flat_segments} 段）——粗层（卷情/主线）缺失时的保底做法，吃预算但不留洞。下次滚上补齐后会自动回到有界档。`,
    });
  }
  if (p.prior_report.over_budget) {
    out.push({
      severity: "warn",
      text: `本次超出前情预算（${p.prior_report.chars} / ${p.prior_report.budget_chars} 字）：为保证覆盖完整，必留层优先于预算。想压回去就调小「近情段数」或等卷情滚上。`,
    });
  }
  if (p.prior_report.missing_l1 > 0) {
    out.push({
      severity: "warn",
      text: `有 ${p.prior_report.missing_l1} 段的摘要是占位符（原文缺失）。这些段在前情里是空白，不会被模型读到。`,
    });
  }
  if (p.prior_report.l2_dropped.length) {
    // 后端丢卷的顺序是「新卷先试」（range(vs, 0, -1)），展示按时间序读才顺
    const dropped = [...p.prior_report.l2_dropped].sort((a, b) => a - b);
    out.push({
      severity: "warn",
      text: `因预算丢了卷 ${dropped.join("、")} 的摘要（它已被主线骨架粗覆盖，不是空洞，只是这几卷的细节变粗了）。`,
    });
  }

  // —— 文风档案 ——
  // 档案的数字直接决定「像不像人类写的」这条线怎么划；它不可信时，
  // 后面所有基于它的判断都白做，所以必须和覆盖证明一样摆在明面上。
  const sp = p.style_profile;
  if (sp && !sp.available && sp.reason?.includes("拟合失败")) {
    out.push({
      severity: "warn",
      text: `文风档案不可用：${sp.reason}。本次系统提示里没有文风档案，生成只能靠你选定的文风。`,
    });
  }
  if (sp?.available && !sp.cleaned && (sp.marks?.length || 0) > 0) {
    const m = sp.marks![0];
    out.push({
      severity: "err",
      text: `参考语料《${m.novel}》检出注入串「${m.text}」${m.count} 处，但并未剔除——下方数字已被污染（实测会让留出离散度虚高、判别力下降），不可作为验收基准。`,
    });
  }
  return out;
});

/** 文风档案摘要（面板专用；字段非空判断都收在这里，模板保持干净）。 */
const styleDigest = computed(() => {
  const sp = plan.value?.style_profile;
  if (!sp || !sp.available) return null;
  return {
    sp,
    scale: `训练 ${sp.n_train ?? 0} 段 / 留出 ${sp.n_holdout ?? 0} 段（共 ${sp.n_units ?? 0} 段）`,
    cleanedLine:
      (sp.removed_chars || 0) > 0
        ? `拟合前已清洗 ${(sp.removed_chars || 0).toLocaleString()} 字`
        : "无需清洗（未检出注入串）",
  };
});

const priorHealth = computed<"ok" | "warn" | "err">(() => {
  const list = priorIssues.value;
  if (list.some((i) => i.severity === "err")) return "err";
  if (list.length) return "warn";
  return "ok";
});

// ==================================================================
// 写作执行看板（步骤 6 顶部）
// ------------------------------------------------------------------
// 只汇总本页**已加载**的数据（正文 / 伏笔台账 / 设定卡 / 前情预检 / 提炼任务），
// 不新增请求、不新建路由——作者在一屏里看清「写到哪了、哪里会出事」。
// ==================================================================
const writingBoard = computed(() => {
  const segments = generations.value.length;
  const styleProfile = plan.value?.style_profile;
  const styleReady = !!styleProfile?.available;
  return {
    segments,
    nextSegment: segments + 1,
    openForeshadows: foreshadowSummary.value.open,
    kgImportable: foreshadowKg.value.importable.length,
    kgResolvable: foreshadowKg.value.resolvable.length,
    cardsEnabled: enabledStoryCardCount.value,
    cardsTotal: storyCards.value.length,
    styleReady,
    styleText: styleReady
      ? "已就绪"
      : project.value?.reference_novel_ids?.length
        ? "未提炼"
        : "自由生成",
    distillText: distillActive.value
      ? distillJob.value?.progress_total
        ? `提炼中 ${distillJob.value.progress_current}/${distillJob.value.progress_total} 片`
        : "提炼中"
      : null,
  };
});

const orchestrationState = computed(() => {
  if (streaming.value) return { label: "正文 Agent 正在合成", detail: "角色、场景与审校结果会在本段完成后汇合", tone: "live" };
  if (distillActive.value) return { label: "蒸馏 Agent 正在后台整理", detail: writingBoard.value.distillText || "文风档案会自动注入下一次生成", tone: "busy" };
  if (feedbackLoading.value) return { label: "审阅 Agent 正在读取", detail: "正在检查当前段的连续性、伏笔与文风", tone: "busy" };
  if (writingRisks.value.length) return { label: `${writingRisks.value.length} 项写作提醒`, detail: "先处理右侧待办，再决定是否继续生成", tone: "warn" };
  return { label: "创作链路已就绪", detail: "正文在中心，角色、世界和审阅在两侧协同", tone: "ready" };
});

/** 待处理条目上的就地动作：按钮文案 + 点击后的调用（不跳隐藏页）。 */
interface RiskAction {
  label: string;
  disabled?: boolean;
  run: () => void;
}

/** 待处理风险：与「前情预检」同一批事实，按严重度排序展示。 */
const writingRisks = computed<
  { severity: "err" | "warn"; text: string; action?: RiskAction }[]
>(() => {
  const out: { severity: "err" | "warn"; text: string; action?: RiskAction }[] = [];
  const report = plan.value?.prior_report;

  if (report?.uncovered?.length) {
    out.push({
      severity: "err",
      text: `前情有 ${report.uncovered.length} 段完全没覆盖（段 ${report.uncovered.slice(0, 6).join("、")}），这些内容模型看不到。`,
    });
  }
  if (report?.over_budget) {
    out.push({
      severity: "warn",
      text: `前情 ${report.chars} / ${report.budget_chars} 字，已超预算；可调小「近情段数」或等卷情滚上。`,
    });
  }
  if (report?.missing_l1) {
    out.push({
      severity: "warn",
      text: `${report.missing_l1} 段摘要是占位符，前情里对它们是空白。`,
    });
  }
  if (foreshadowKg.value.resolvable.length) {
    out.push({
      severity: "warn",
      text: `${foreshadowKg.value.resolvable.length} 条伏笔在知识图谱里已回收，台账还是「未回收」，会继续注入提示词。`,
    });
  }
  if (foreshadowKg.value.importable.length) {
    const count = foreshadowKg.value.importable.length;
    out.push({
      severity: "warn",
      text: `知识图谱还有 ${count} 个未填坑没登记台账，生成时不会作为伏笔推进。`,
      // 就地可解：这个提醒原来只能去隐藏的伏笔台账页处理，写作台看到也没法动。
      action: {
        label: foreshadowImportingKg.value ? "登记中…" : `登记 ${count} 条`,
        disabled: foreshadowImportingKg.value,
        run: () => {
          void importForeshadowsFromKg();
        },
      },
    });
  }
  if (!storyCards.value.length) {
    out.push({
      severity: "warn",
      text: "还没有设定卡，人物与场景细节容易前后不一致。",
    });
  }
  const styleProfile = plan.value?.style_profile;
  if (
    styleProfile &&
    !styleProfile.available &&
    (project.value?.reference_novel_ids?.length || 0) > 0
  ) {
    out.push({
      severity: "warn",
      text: `文风档案不可用：${styleProfile.reason || "原因未知"}；本次系统提示里没有文风档案。`,
    });
  }
  return out;
});

/** 下一步建议：有 err 先处理，其次建议清掉 warn，最后才是「可以继续写」。 */
const writingNextStep = computed(() => {
  const risks = writingRisks.value;
  const errCount = risks.filter((item) => item.severity === "err").length;
  if (errCount) return `有 ${errCount} 项必须先处理，再继续写。`;
  if (risks.length) {
    return `可以继续写第 ${writingBoard.value.nextSegment} 段，建议顺手清掉上面 ${risks.length} 项。`;
  }
  return `没有待处理风险，可以继续写第 ${writingBoard.value.nextSegment} 段。`;
});

/** 读取中的一行字：3 秒后才报秒数，避免正常速度时数字一闪而过。 */
const priorWaitText = computed(() => {
  if (priorElapsed.value < 3) return "读取中…";
  if (priorElapsed.value < 15) return `读取中… ${priorElapsed.value} 秒`;
  return `仍在组装前情 · 已等 ${priorElapsed.value} 秒`;
});

async function loadPlan() {
  // 点「刷新」= 放弃上一次：旧请求的 catch/finally 不能再改状态。
  const seq = ++priorSeq;
  priorAbort?.abort();
  const controller = new AbortController();
  priorAbort = controller;

  priorLoading.value = true;
  priorErr.value = null;
  priorElapsed.value = 0;
  stopPriorTick();
  const startedAt = Date.now();
  priorTick = window.setInterval(() => {
    if (seq === priorSeq) {
      priorElapsed.value = Math.floor((Date.now() - startedAt) / 1000);
    }
  }, 1000);

  const timeout = window.setTimeout(() => {
    if (seq !== priorSeq) return;
    priorErr.value =
      "前情预检超过 2 分钟仍未返回（可能正忙）。稍后点「刷新」重试。";
    controller.abort();
  }, PRIOR_TIMEOUT_MS);

  try {
    const loaded = await api.generatePlan(projectId, controller.signal);
    if (seq === priorSeq) plan.value = loaded;
  } catch (err) {
    if (seq !== priorSeq) return;
    const aborted = err instanceof DOMException && err.name === "AbortError";
    if (aborted) {
      // 超时分支已经写好原因；手动取消才需要补一句。
      if (!priorErr.value) priorErr.value = "前情预检已取消。";
    } else {
      priorErr.value = err instanceof Error ? err.message : String(err);
    }
  } finally {
    window.clearTimeout(timeout);
    if (seq === priorSeq) {
      stopPriorTick();
      priorLoading.value = false;
      priorAbort = null;
    }
  }
}

function togglePrior() {
  priorOpen.value = !priorOpen.value;
  // 失败过的面板点开就重试：否则用户只能盯着一条旧错误。
  if (priorOpen.value && (!plan.value || priorErr.value)) void loadPlan();
}

/** 生成完成后前情必然变了，面板开着就顺手刷新（没开则不多发一次请求）。 */
function refreshPriorIfOpen() {
  if (priorOpen.value) void loadPlan();
}

// —— 步骤 7：图谱 ——
const kgSourceOptions = ref<{ value: string; label: string }[]>([]);
function buildSourceOptions(): { value: string; label: string }[] {
  const opts: { value: string; label: string }[] = [
    { value: "generated", label: "我的小说（生成后）" },
  ];
  for (const nid of selectedRefs.value) {
    const n = novels.value.find((x) => x.id === nid);
    opts.push({
      value: `novel:${nid}`,
      label: `参考语料·${n?.title || "未命名语料"}`,
    });
  }
  return opts;
}
// KG 簿记提示：**两组状态，绝不串屏**。
//  - 第 7 步：`kgMsg` / `kgMsgLevel` —— 只管「手动建图」与「图加载报错」。
//  - 第 6 步：`genKgMsg` / `genKgLevel` —— 只管「生成 / 重生成」流式 done 的簿记。
//    必须就地渲染（与生成按钮同屏）：把失败藏到第 7 步 = 藏在交互后面。
//
// ⚠️ 两个流的 `done.kg` **不是同一形状**，判据必须两种都认（否则生成路径静默漏报）：
//  - `/generate-stream` → merge 形状：`merged === false`（图谱步整体失败）/
//    `partial === true`（账本-哨兵步只走了一半，`merged` 仍可能为 true）；
//  - `/regenerate-stream` → rebuild 形状：`rebuilt === false`（整体重建抛异常）/
//    `complete === false`（有失败段）。
// 优先级：`rebuilt === false` > `complete === false`，`merged === false` > `partial === true`。
// 两种形状的键**互斥**（merge 无 rebuilt/complete，rebuild 无 merged/partial），
// 故按字段判据读取即可；`complete !== false`（旧后端不返回该键）视为成功，绝不误报。
const KG_WARN_TAIL = "未完成。请重试；若反复失败，请稍后再试一次。";
function kgFailedNums(kg?: KgRebuildResult): string {
  return (kg?.failed ?? []).map((f) => f.segment_no).join("、");
}
function kgIncompleteText(kg?: KgRebuildResult): string {
  return `图谱更新不全：${kg?.replayed ?? 0}/${kg?.segments ?? 0} 段成功，段 ${kgFailedNums(kg)} ${KG_WARN_TAIL}`;
}
function kgRebuildFailText(reason?: string | null): string {
  return `图谱重建失败：本段正文已保存，但图谱/事实记录未更新${reason ? `（${reason}）` : ""}。请重试。`;
}
function kgMergeFailText(reason?: string | null): string {
  return `图谱更新失败：本段正文已保存，但图谱未更新${reason ? `（${reason}）` : ""}。请重试。`;
}
function kgPartialText(segmentNo?: number): string {
  const where = typeof segmentNo === "number" ? `段 ${segmentNo} 的` : "";
  return `图谱更新不全：${where}图谱/事实记录/检查只完成了部分步骤。请重试。`;
}
function applyKgOk(kg: KgRebuildResult) {
  kgMsg.value = `生成后图谱已重建：${kg.replayed ?? 0}/${kg.segments ?? 0} 段`;
  kgMsgLevel.value = "ok";
}
function applyKgWarn(kg?: KgRebuildResult) {
  kgMsg.value = kgIncompleteText(kg);
  kgMsgLevel.value = "warn";
}
/** 第 6 步的流式 done 簿记：只在「有问题」时落一条 warn（成功/无 kg 时不动，不刷屏）。 */
function applyGenKg(kg?: KgStatus) {
  if (!kg) return;
  const r = kg as KgRebuildResult;
  const m = kg as KgMergeResult;
  if (r.rebuilt === false) {
    genKgMsg.value = kgRebuildFailText(r.reason);
  } else if (r.complete === false) {
    genKgMsg.value = kgIncompleteText(r);
  } else if (m.merged === false) {
    genKgMsg.value = kgMergeFailText(m.reason);
  } else if (m.partial === true) {
    genKgMsg.value = kgPartialText(m.segment_no);
  } else {
    return; // 正常：不落提示
  }
  genKgLevel.value = "warn";
}

// ===========================================================================
// 生成 / 重生成的质量告警
// ---------------------------------------------------------------------------
// 后端 `done` 里这三个信号已经下发了，但界面上一处都没渲染过 —— 用户看到的是
// 「安静地生成完了」，而不知道系统刚做了什么、或有什么该他决定。这里把最后一
// 公里补上，三条语义刻意分开说，不合并成一句泛泛的「质量提示」：
//
//   ① done.rewrite_info.rewritten_chars 非 null 且无 alert
//      → 命中 AI 腔 / 反向禁忌，且**已被自动重写并达标**（info 级：事情已经
//        处理完了，用户需要的是「知道发生过」，不是「快去处理」）。
//   ② done.rewrite_info.alert === true 且 rewritten_chars 非 null
//      → 已自动改写，但复核后仍有未解决的问题（warn 级：说明改过、还差什么）。
//   ③ done.rewrite_info.alert === true 且 rewritten_chars === null
//      → 检测到嫌疑、**没有**重写（带用户指令的重写仍只告警，warn 级：
//        是否动手留给用户决定）。
//   ④ 续写 done.style_warning 非 null
//      → 文风偏离参考档案（warn 级，文案直接用后端写好的 message，
//        那是后端已算好 percentile / worst 特征后拼的可读句，前端不重复造）。
//
// 两条 done 形状不同：regen 路径**不发** style_warning，故 regen 走 ①②③ 或静默；
// generate 路径不会带 `alert:true`（重写失败时后端返回 None）。
// 旧后端不返回这些键 → undefined / null → 一条都不显示，保守、不误报。
// ===========================================================================

interface QualityNotice {
  /**
   * 同轮去重键：同一段重复生成时覆盖旧的，不让列表堆叠成一面墙。
   * 形如 `rw-3` / `sw-3`（前缀 + 段号）。
   */
  key: string;
  level: "info" | "warn" | "err";
  /** 短标题（文字先于颜色传达状态：灰度 / 色弱下也读得出）。 */
  title: string;
  body: string;
  /** 量化事实：段号、字数、percentile。次要信息，随标题同一行弱化排布。 */
  facts: string[];
  /** 折叠区标题；details 为空时不渲染详情区（不摆空抽屉）。 */
  detailLabel: string;
  details: string[];
  /**
   * 可逐条确认的明细（目前只有一致性 `review_required` 用）。
   * 有它时详情区渲染成带「确认无误」按钮的列表，而不是纯文本。
   */
  ackItems?: CoherenceAckItem[];
}

/** 一条可确认的一致性 finding。 */
interface CoherenceAckItem {
  /** 稳定标识（`check@段落`），确认接口按它定位。 */
  key: string;
  /** 展示文本（段落号 + 说明 + 原文片段）。 */
  text: string;
  /** 已确认：置灰、按钮变「撤销确认」。 */
  acknowledged: boolean;
  /** 所属段落（确认接口需要 generation id，由调用方补）。 */
  generationId: number;
}

/** 本轮生成 / 重生成落下的质量回执；每轮开头清空，只反映这一轮的结果。 */
const genQuality = ref<QualityNotice[]>([]);

/**
 * 本轮生成 / 重生成落下的章纲回执（S4）。与质量回执分开存：
 * 前者讲「模型看到的章纲是否完整」，后者讲「写出来的文风/复读」。
 */
const genOutlineNotices = ref<{ key: string; notice: GenerationOutlineNotice }[]>([]);

function applyOutlineNotice(notice?: GenerationOutlineNotice | null): void {
  if (!notice) return; // 旧后端 / 无章号的段：不提示，不编造
  const key = `outline-${notice.from_chapter}-${notice.to_chapter}`;
  const idx = genOutlineNotices.value.findIndex((x) => x.key === key);
  if (idx >= 0) genOutlineNotices.value[idx] = { key, notice };
  else genOutlineNotices.value.push({ key, notice });
}

/**
 * 本轮的结构检查回执：beat / premature / gender 三项各自的状态。
 *
 * 文案全部来自后端 `structure_check`（含每项 skipped 的 reason.message），
 * 前端只做分行与分级；没有数据就不渲染，绝不写死「段模式不跑」这类判断。
 */
const genStructureNotices = ref<{
  key: number;
  segment_no: number;
  rows: StructureNotice[];
}[]>([]);

function applyStructureCheck(structureCheck: unknown, segmentNo?: number): void {
  const rows = buildStructureNotices(structureCheck);
  if (!rows.length) return; // 旧后端没下发：保持空白，不编造
  const key = Number(segmentNo ?? 0);
  const idx = genStructureNotices.value.findIndex((x) => x.key === key);
  const entry = { key, segment_no: key, rows };
  if (idx >= 0) genStructureNotices.value[idx] = entry;
  else genStructureNotices.value.push(entry);
}

function structureLevel(entry: { rows: StructureNotice[] }): string {
  if (entry.rows.some((r) => r.tone === "warn")) return "warn";
  if (entry.rows.every((r) => r.status === "skipped")) return "info";
  return "ok";
}

function outlineTagLabel(chapter: GenerationOutlineChapter): string {
  if (chapter.status === "confirmed") return "已确认";
  if (chapter.status === "beyond_end") return "超出末章";
  return chapter.written ? "正文已写·无章纲" : "缺失";
}

function outlineTagClass(chapter: GenerationOutlineChapter): string {
  if (chapter.status === "confirmed") return "ok";
  if (chapter.status === "beyond_end") return "info";
  return chapter.written ? "err" : "warn";
}

function outlineLevel(notice: GenerationOutlineNotice): string {
  return notice.prompt_has_outline && notice.validation.ok ? "ok" : "warn";
}

/** 校验条目里的「命中词 + 原文位置」；两样都没有就返回空串。 */
function outlineIssueExtra(item: {
  term?: string;
  position?: { start: number; end: number; snippet: string };
}): string {
  const parts: string[] = [];
  if (item.term) parts.push(`命中词「${item.term}」`);
  if (item.position) {
    parts.push(`位置 ${item.position.start}–${item.position.end}：「${item.position.snippet}」`);
  }
  return parts.join("；");
}

/** 未知形状的安全读取：类型不符一律回退默认值，绝不把 `undefined` 渲染给用户。 */
function pickList(
  raw: Record<string, unknown> | null | undefined,
  key: string,
): string[] {
  const v = raw?.[key];
  if (!Array.isArray(v)) return [];
  return v.filter((x): x is string => typeof x === "string" && x.trim() !== "");
}
function pickNum(
  raw: Record<string, unknown> | null | undefined,
  key: string,
): number | null {
  const v = raw?.[key];
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}
function pickText(
  raw: Record<string, unknown> | null | undefined,
  key: string,
): string {
  const v = raw?.[key];
  return typeof v === "string" && v.trim() !== "" ? v : "";
}

/** 后端 `worst` 是 `[[特征名, z 值], ...]`；形状不符的条目直接跳过，不下结论。 */
function styleWorstToList(raw: Record<string, unknown>): string[] {
  const worst = raw["worst"];
  const out: string[] = [];
  if (!Array.isArray(worst)) return out;
  for (const item of worst) {
    if (!Array.isArray(item) || item.length < 2) continue;
    const name = item[0];
    const val = item[1];
    if (typeof name !== "string" || name.trim() === "") continue;
    const num =
      typeof val === "number" && Number.isFinite(val) ? val.toFixed(2) : "";
    out.push(num ? `${name} · 偏离 ${num}` : name);
  }
  return out;
}

/** 写入一条回执：同 key 覆盖而非追加（重复重生成同一段不该越堆越高）。 */
function pushQuality(notice: QualityNotice): void {
  const idx = genQuality.value.findIndex((x) => x.key === notice.key);
  if (idx >= 0) genQuality.value[idx] = notice;
  else genQuality.value.push(notice);
}

/**
 * 续写与重生成共用 `rewrite_info` 这个键，语义靠 `alert` / `rewritten_chars`
 * 组合区分，必须分头判：
 *
 *   ① 重写过（rewritten_chars 非 null）且已达标（无 alert）→ 已完成，只留痕；
 *   ② 重写过但仍有残留问题（alert + rewritten_chars 非 null）→ 告警但说明已改过；
 *   ③ 只检测未重写（alert + rewritten_chars === null）→ 交回用户决定。
 */
function applyRewriteInfo(
  rewriteInfo: Record<string, unknown> | null | undefined,
  segmentNo: number,
): void {
  if (!rewriteInfo) return; // 旧后端不返回 / 未命中 → 什么都不说
  const seg = `第 ${segmentNo} 段`;
  const reasons = pickList(rewriteInfo, "reasons");
  const original = pickNum(rewriteInfo, "original_chars");
  const rewritten = pickNum(rewriteInfo, "rewritten_chars");
  const alert = rewriteInfo["alert"] === true;
  // full = 整章自动重写；style_only = 带用户指令的受限重写（只修文风）。
  const mode = pickText(rewriteInfo, "mode");
  const styled = mode === "style_only";

  if (rewritten !== null && !alert) {
    // 形态①：已经重写且达标 —— 只留痕，不催用户做事
    const facts = [seg];
    if (original !== null) facts.push(`原文 ${original} 字`);
    facts.push(`改写后 ${rewritten} 字`);
    pushQuality({
      key: `rw-${segmentNo}`,
      level: "info",
      title: "已自动重写",
      body: styled
        ? "已按你的指令改写，并自动修正了文风 —— 上面展示的就是改写后的正文。"
        : "本段检出 AI 腔 / 硬指标问题，已自动改写后再保存 —— 上面展示的就是改写后的正文。",
      facts,
      detailLabel: "命中的改写依据",
      details: reasons,
    });
    return;
  }
  if (alert && rewritten !== null) {
    // 形态②：已经自动改写过，但仍有问题没修完 —— 说清「改过」和「还差什么」
    const facts = [seg];
    if (original !== null) facts.push(`原文 ${original} 字`);
    facts.push(`改写后 ${rewritten} 字`);
    pushQuality({
      key: `rw-${segmentNo}`,
      level: "warn",
      title: "已自动改写，但仍有问题",
      body: styled
        ? "已按你的指令改写并自动修正了文风，但复核后仍有未解决的问题。可以手动润色，或再「重新生成」一次。"
        : "本段已按 AI 腔与硬指标自动改写并保存，但复核后仍有未解决的问题。可以手动润色，或再「重新生成」一次。",
      facts,
      detailLabel: "仍未解决的问题",
      details: reasons,
    });
    return;
  }
  if (alert) {
    // 形态③：只告警不重写（带用户指令的重写）—— 要不要处理，交回给用户
    const facts = [seg];
    if (original !== null) facts.push(`原文 ${original} 字`);
    pushQuality({
      key: `rw-${segmentNo}`,
      level: "warn",
      title: "AI 腔告警",
      body: "本段可能残留 AI 腔 / 反向禁忌写法，本次没有自动改写。可以手动润色，或再「重新生成」一次。",
      facts,
      detailLabel: "命中的告警依据",
      details: reasons,
    });
  }
  // alert 缺失 / 为 false 且没重写 → 后端没让我们说任何话：静默。
}

/** 文风偏离档案：文案优先用后端 message（它已含 percentile 与最偏特征）。 */
function applyStyleWarning(
  styleWarning: Record<string, unknown> | null | undefined,
  segmentNo: number,
): void {
  if (!styleWarning) return; // 旧后端不返回 / 未超阈值 → 静默
  const facts = [`第 ${segmentNo} 段`];
  const pct = pickNum(styleWarning, "percentile");
  const z = pickNum(styleWarning, "mean_abs_z");
  if (pct !== null) facts.push(`百分位 ${pct}`);
  if (z !== null) facts.push(`平均偏离 ${z.toFixed(2)}`);
  pushQuality({
    key: `sw-${segmentNo}`,
    level: "warn",
    title: "文风偏离",
    // 后端给的 message 才是准的那份；没有时只说结论，不臆造任何数字。
    body:
      pickText(styleWarning, "message") ||
      "本段文风偏离参考语料档案，建议人工复核或重写这一段。",
    facts,
    detailLabel: "偏离最远的几个特征",
    details: styleWorstToList(styleWarning),
  });
}

/**
 * 对白口语 / 叙述句式体检（v24）：只报告，不改正文、不触发重写。
 *
 * 阈值与后端 `engine._attach_colloquial_report` 同一组：台词书面连接词 ≥1、
 * 主语+把 ≥8、旧物磨损 ≥6、道具来历插叙 ≥5 才出卡片；没超阈就不打扰。
 * 数据直接取 `done.dialogue_colloquial` / `done.narrative_repetition`，
 * 与 `quality_json` 是同一份计算，前端不重新统计。
 */
function applyColloquialReport(
  coll: Record<string, unknown> | null | undefined,
  nar: Record<string, unknown> | null | undefined,
  segmentNo: number,
): void {
  if (!coll && !nar) return; // 旧后端不返回 / 未生成 → 静默
  const details: string[] = [];
  let hit = false;

  const bookish = pickNum(coll, "bookish_total");
  if (bookish !== null && bookish > 0) {
    const words = pickList(coll, "bookish_words").join("、");
    details.push(`台词书面连接词 ${bookish} 处${words ? `（${words}）` : ""}`);
    hit = true;
  }
  const oral = pickNum(coll, "oral_sentence_ratio");
  if (oral !== null) details.push(`对白口语标记覆盖 ${(oral * 100).toFixed(1)}%`);
  const longDlg = pickNum(coll, "long_dialogue_ratio");
  if (longDlg !== null) details.push(`≥25 字对白句占 ${(longDlg * 100).toFixed(1)}%`);
  const indirect = pickNum(coll, "indirect_speech_paragraphs");
  if (indirect !== null && indirect > 0) {
    details.push(`无引号转述体 ${indirect} 段（只记录，不告警）`);
  }

  const ba = pickNum(nar, "subject_ba_max");
  if (ba !== null && ba >= 8) {
    let name = "";
    const top = nar?.["subject_ba_top"];
    if (Array.isArray(top) && Array.isArray(top[0]) && typeof top[0][0] === "string") {
      name = top[0][0];
    }
    details.push(`${name ? `「${name}把…」` : "主语+把"} 句式 ${ba} 次`);
    hit = true;
  }
  const wear = pickNum(nar, "wear_total");
  if (wear !== null && wear >= 6) {
    details.push(`旧物磨损描写 ${wear} 处`);
    hit = true;
  }
  const backstory = pickNum(nar, "backstory_total");
  if (backstory !== null && backstory >= 5) {
    details.push(`道具来历插叙 ${backstory} 处`);
    hit = true;
  }

  if (!hit) return; // 超阈才提醒
  pushQuality({
    key: `coll-${segmentNo}`,
    level: "warn",
    title: "对白 / 叙述体检",
    body: "本段有口语或叙述句式上的可改项，没有自动改写；按下面几条自行取舍即可。",
    facts: [`第 ${segmentNo} 段`],
    detailLabel: "检出项与参考值",
    details,
  });
}

/**
 * 本段生成告警（后端 `done.warnings`）：文风硬指标、篇幅、语言残留等。
 *
 * 这些告警此前只在助手聊天里出现，工作台的「生成与校样」看不到；真机第 2 章
 * `极短纯对白段占比 0.039` 判不过时，工作台仍显示「暂无风险」。这里把后端
 * 已经算好的原文直接列出来，不合并、不改写、不猜。
 */
function applyGenerationWarnings(warnings: unknown, segmentNo: number): void {
  if (!Array.isArray(warnings)) return; // 旧后端不返回 → 静默
  const items = warnings.filter(
    (w): w is string => typeof w === "string" && w.trim() !== "",
  );
  if (!items.length) return;
  pushQuality({
    key: `warn-${segmentNo}`,
    level: "warn",
    title: "生成告警",
    body: "本段生成时命中了下面的检查项；正文已保存，是否处理由你决定。",
    facts: [`第 ${segmentNo} 段`, `${items.length} 条`],
    detailLabel: "告警明细",
    details: items,
  });
}

/** Cross chapter quality signals from the saved backend report. */
function applyCrossChapterReport(
  report: GenerationQuality["cross_chapter"] | null | undefined,
  segmentNo: number,
): void {
  if (!report || report.status === "clear" || report.status === "stale" || !report.findings?.length) return;
  const blocked = report.status === "blocked";
  const details = report.findings.flatMap((finding) => {
    const lines = [`${finding.id} · ${finding.suggestion || "请复核最近章节的剧情推进和对白变化。"}`];
    if (typeof finding.evidence === "string") lines.push(finding.evidence);
    else if (Array.isArray(finding.evidence)) {
      lines.push(...finding.evidence.slice(0, 3).map((item) => {
        const previous = typeof item.previous === "string" ? item.previous : "";
        const current = typeof item.current === "string" ? item.current : "";
        return previous && current ? `前章「${previous}」／本章「${current}」` : JSON.stringify(item);
      }));
    }
    return lines;
  });
  pushQuality({
    key: `cross-${segmentNo}`,
    level: blocked ? "err" : "warn",
    title: blocked ? "跨章节推进受阻" : "跨章节质量复核",
    body: blocked
      ? "连续章节出现重复对白或剧情停滞信号。正文已保存，继续写作前请让相关剧情线产生可核实变化。"
      : "最近章节出现可能的重复或推进不足，建议先复核角色目标和场景状态。",
    facts: [`第 ${segmentNo} 段`, `停滞复核 ${report.stalled_streak ?? 0} 次`,
      `对白重复 ${(100 * (report.dialogue_repetition_ratio ?? 0)).toFixed(0)}%`],
    detailLabel: "跨章节证据与建议",
    details,
  });
}

/** 正文叙事运行时回执。它是写作 Agent 的内部验收结果，按维度显示证据。 */
function applyNarrativeRuntimeReport(
  report: NarrativeRuntimeReport | null | undefined,
  segmentNo: number,
): void {
  if (!report || !report.status || report.status === "pass") return;
  const findings = narrativeRuntimeReview(report)?.findings ?? [];
  const details = findings.flatMap(item => [
    `${item.label}：${item.reasons.join("；") || "需要复核"}`,
    ...item.evidence.slice(0, 2),
  ]);
  const reasons = (report.repair_reasons ?? []).filter((x): x is string => typeof x === "string");
  pushQuality({
    key: `runtime-${segmentNo}`,
    level: report.status === "block" || report.blocked ? "err" : "warn",
    title: "叙事运行时验收",
    body: report.status === "unavailable"
      ? report.warning || "叙事运行时复核未完成，请人工核对角色与场景连续性。"
      : report.blocked
      ? "正文触发了阻断级叙事问题，当前稿件需要处理后再继续。"
      : "正文 Agent 已自动检查角色、场景、对白和剧情卡，下面是需要复核的维度。",
    facts: [`第 ${segmentNo} 段`, `${report.status}`],
    detailLabel: "问题证据",
    details: [...details, report.warning || "", ...reasons].filter((x, i, all) => x && all.indexOf(x) === i).slice(0, 12),
  });
}

/**
 * 一致性层（coherence-v1）：说话人归属 / 时间线 / 指代 / 伏笔 / 视角越界。
 *
 * 后端把结果写进 `quality_json.coherence`，此前**只落库、不回传**，作者一条都
 * 看不见。现在 done 与 `GET /generations` 都带这个键，这里按严重度分档渲染：
 *
 * - `blocking`（必须处理）→ err 级，红；
 * - `review_required`（需复核）→ warn 级，黄；
 * - `advisory`（提示）→ info 级，蓝。
 *
 * 只报告、不改正文：拦不拦由后端 `coherence_guard_mode` 决定，前端不重复判。
 * 旧后端不返回 / 未检测（null）→ 静默，不编造「零问题」。
 */
const COHERENCE_SEVERITY_LABEL: Record<string, string> = {
  blocking: "必须处理",
  review_required: "需复核",
  advisory: "提示",
};

/** 严重度 → 卡片级别；未登记的按 advisory 处理（宁可少报，也不误报成红）。 */
function coherenceLevel(severity: string): "err" | "warn" | "info" {
  if (severity === "blocking") return "err";
  if (severity === "review_required") return "warn";
  return "info";
}

/** 一条 finding → 一行可读文本（段落号 + 说明 + 原文片段）。 */
function coherenceFindingLine(finding: Record<string, unknown>): string {
  const para = pickNum(finding, "paragraph");
  const message = pickText(finding, "message");
  const quote = pickText(finding, "quote");
  const parts: string[] = [];
  if (para !== null) parts.push(`第 ${para} 段`);
  if (message) parts.push(message);
  if (quote) parts.push(`「${quote}」`);
  return parts.join(" · ");
}

function applyCoherenceReport(
  coherence: Record<string, unknown> | null | undefined,
  segmentNo: number,
  generationId?: number,
): void {
  if (!coherence) return; // 旧后端不返回 / 未检测 → 静默
  const findings = coherence["findings"];
  if (!Array.isArray(findings) || !findings.length) return; // 查过且零问题：不打扰

  // 已确认的 finding 键（作者点过「确认无误」的）。
  const ackedRaw = coherence["acknowledged"];
  const acked = new Set<string>(
    Array.isArray(ackedRaw)
      ? ackedRaw.filter((k): k is string => typeof k === "string")
      : [],
  );

  // 按严重度分桶：同一档合成一张卡，避免一条一个卡片刷屏。
  const buckets: Record<string, CoherenceAckItem[]> = {
    blocking: [],
    review_required: [],
    advisory: [],
  };
  for (const raw of findings) {
    if (!raw || typeof raw !== "object") continue;
    const finding = raw as Record<string, unknown>;
    const severity = pickText(finding, "severity") || "advisory";
    const line = coherenceFindingLine(finding);
    if (!line) continue;
    const key = pickText(finding, "key");
    (buckets[severity] ?? buckets.advisory).push({
      key,
      text: line,
      acknowledged: key !== "" && acked.has(key),
      generationId: generationId ?? 0,
    });
  }

  const order: Array<[string, string]> = [
    ["blocking", "一致性硬伤"],
    ["review_required", "一致性待复核"],
    ["advisory", "一致性提示"],
  ];
  for (const [severity, title] of order) {
    const items = buckets[severity];
    if (!items.length) continue;
    // 只有 review_required 提供逐条确认：blocking 必须处理，advisory 只是提示。
    const canAck = severity === "review_required" && (generationId ?? 0) > 0;
    const pending = items.filter((x) => !x.acknowledged).length;
    pushQuality({
      key: `coh-${severity}-${segmentNo}`,
      level: coherenceLevel(severity),
      title,
      body:
        severity === "blocking"
          ? "本段有一致性硬伤（结构/完整性缺陷），建议先处理再继续。"
          : severity === "review_required"
            ? pending > 0
              ? `本段有 ${pending} 处需要你确认；确认无误后点「确认无误」，该条不再提醒。`
              : "本段的待复核项都已确认。"
            : "本段有几处提示，只供参考，不影响保存。",
      facts: [
        `第 ${segmentNo} 段`,
        `${items.length} 条`,
        COHERENCE_SEVERITY_LABEL[severity] ?? severity,
      ],
      detailLabel: "逐条明细",
      details: items.map((x) => x.text),
      ackItems: canAck ? items : undefined,
    });
  }
}

/** 确认 / 撤销确认一条一致性 finding；成功后就地更新卡片，不重拉整页。 */
async function toggleCoherenceAck(item: CoherenceAckItem): Promise<void> {
  if (!item.generationId) return;
  const next = !item.acknowledged;
  try {
    await api.acknowledgeCoherence(
      projectId,
      item.generationId,
      item.key,
      next,
    );
    item.acknowledged = next;
    // 卡片正文里的「还有 N 处待确认」要跟着变：就地重算一次。
    const notice = genQuality.value.find((q) =>
      q.ackItems?.some((x) => x.key === item.key),
    );
    if (notice?.ackItems) {
      const pending = notice.ackItems.filter((x) => !x.acknowledged).length;
      notice.body =
        pending > 0
          ? `本段有 ${pending} 处需要你确认；确认无误后点「确认无误」，该条不再提醒。`
          : "本段的待复核项都已确认。";
    }
  } catch (err) {
    showActionError("确认失败", err);
  }
}

async function buildGeneratedKg() {
  buildingKg.value = true;
  kgMsg.value = null;
  kgMsgLevel.value = "";
  try {
    const r = await api.buildKgFromGenerations(projectId);
    if (r.rebuilt === false) {
      // 兜底分支：整体重建抛异常（不带 segments/replayed/failed），不能渲染成
      // 「生成后图谱已重建：0/0 段」这种「看起来成功」的假象。
      kgMsg.value = kgRebuildFailText(r.reason);
      kgMsgLevel.value = "warn";
    } else if (r.complete !== false) applyKgOk(r);
    else applyKgWarn(r);
  } catch (err) {
    kgMsg.value = err instanceof Error ? err.message : String(err);
    kgMsgLevel.value = "err";
  } finally {
    buildingKg.value = false;
  }
}
async function loadGraph() {
  try {
    graph.value = await api.getKg(projectId, "all", kgSource.value);
    characters.value = (graph.value.nodes || []).filter(
      (n) => n.type === "character",
    ) as any;
    plotholes.value = (graph.value.nodes || []).filter(
      (n) => n.type === "plothole",
    ) as any;
  } catch (err) {
    kgMsg.value = err instanceof Error ? err.message : String(err);
    kgMsgLevel.value = "err";
  }
}

async function initialize() {
  projectLoading.value = true;
  loadError.value = null;
  try {
    void feedbackStore.load();
    await Promise.all([loadProject(), loadNovels(), loadTiers(), loadEngineStatus()]);
    if (!project.value) return;
    kgSourceOptions.value = buildSourceOptions();
    await loadGenerations();
    const resumeRun = Number(route.query.resume_run);
    if (Number.isInteger(resumeRun) && resumeRun > 0) {
      openWritingPanel("continue", "", null, resumeRun);
      actionNotice.value = {
        kind: "ok",
        text: `已接回合演任务 #${resumeRun}。写作台会复用已完成阶段，确认当前章节后继续。`,
      };
      const query = { ...route.query };
      delete query.resume_run;
      void router.replace({ query });
    }
    // 档 3 两个入口的数据（只读列表），与正文一起加载；失败各自降级，不阻塞工作台。
    void loadSnapshots();
    void loadProposals();
    void loadVersions();
    void loadStoryCards();
    void loadBackground();
    void loadForeshadows();
    restoreStep();
    await resumeDiscussion();
    if (generations.value.length) void loadPlan();
    void loadAlerts();
    void loadReviewHistory();
    void resumeDistillJob();
    void loadStyleDistills();
    void loadLensArchive();
    void api.getLlmConfig()
      .then((config) => { llmConfig.value = config; })
      .catch(() => { /* 模型徽标缺失不阻塞工作台。 */ });
  } finally {
    projectLoading.value = false;
  }
}

onMounted(initialize);
// B18：从文游「送入正文」跳过来时带 `?theatre_round=<id>` —— 打开写作面板并预填下拉。
onMounted(consumeTheatreRound);
watch(() => route.query.theatre_round, consumeTheatreRound);

// keep-alive 回来时只轻量刷新正文列表：助手那边可能生成/改写过段落。
// 首次挂载也会触发 onActivated，用标记跳过，避免和 initialize 重复拉一遍。
let workspaceActivated = false;
onActivated(() => {
  if (!workspaceActivated) {
    workspaceActivated = true;
    return;
  }
  void loadGenerations().then(resumeDiscussion);
  void feedbackStore.load();
  void loadReviewHistory();
  void resumeDistillJob();
  // 提案 / 快照 / 版本 / 告警是只读列表，助手那边可能刚改过状态；一起轻量刷新。
  void loadProposals();
  void loadSnapshots();
  void loadVersions();
  void loadAlerts();
});

// keep-alive 只是「停用」不是「卸载」：定时器与在途请求必须在这里停，
// 否则切到别的页面后仍在后台轮询、拉接口。
onDeactivated(() => {
  // 写作面板是 Teleport 到 body 的抽屉：keep-alive 停用不会带走它，
  // 不主动关就会盖在下一个页面上（看起来像「路由没跳」）。
  writingOpen.value = false;
  stopDistillPolling();
  stopPriorTick();
  priorAbort?.abort();
});

// 轮询定时器必须在组件销毁时清掉，否则会对着已卸载的组件继续写 ref。
onUnmounted(stopDistillPolling);
// 前情预检的秒表与在途请求同理：离开页面就停掉，别让后台请求继续占连接。
onUnmounted(() => {
  stopPriorTick();
  priorAbort?.abort();
});
</script>

<template>
  <div class="workspace-page">

  <ProjectNav :project-id="projectId" />

  <header class="page-head workspace-head">
    <div class="title-block">
      <img v-if="cover" class="book-spine" :src="`/bindings/${cover}.webp`" alt="" />
      <template v-if="editingTitle">
        <input
          class="input title-input"
          v-model="titleDraft"
          maxlength="120"
          aria-label="项目名称"
          @keyup.enter="saveTitle"
          @blur="saveTitle"
        />
      </template>
      <template v-else>
        <h1 class="title-click" @click="startEditTitle">
          {{ project?.title ?? (projectLoading ? "正在加载项目" : "未命名作品") }}
        </h1>
        <button v-if="project" class="link-btn rename" title="重命名" aria-label="重命名" @click="startEditTitle"><PenLine :size="14" /></button>
      </template>
      <template v-if="project">
        <span v-if="completed" class="tag ok">已完成</span>
        <span v-else class="tag">创作中</span>
      </template>
      <span class="book-info">{{ generations.length }} 段 · {{ totalChars.toLocaleString() }} 字</span>
      <router-link v-if="project && !settingsOpen" class="btn ghost" :to="`/projects/${projectId}/play`"><Gamepad2 :size="16" />进入文游</router-link>
      <router-link v-if="project && !settingsOpen" class="btn ghost" :to="`/projects/${projectId}/writing-workshop`" title="写作包：工作流清单、章节视图、设定面板"><BookOpen :size="16" />创作工坊</router-link>
      <router-link v-if="project && !settingsOpen" class="btn ghost" :to="`/projects/${projectId}/chapter-view`" title="章节视图：按已启用的写作包只读查看章纲、进度与正文字数"><ClipboardCheck :size="16" />章节视图</router-link>
      <router-link v-if="project && !settingsOpen" class="btn ghost" :to="`/projects/${projectId}/setting-panel`" title="设定面板：按已启用的写作包只读查看人物动机、关系、伏笔与设定卡"><List :size="16" />设定面板</router-link>
      <button class="btn ghost" @click="openSettings(1)"><Settings2 :size="16" />项目设置</button>
      <button v-if="project && !settingsOpen" class="btn primary" @click="openWritingPanel('continue')">
        <PenLine :size="16" />{{ generations.length ? "继续写下一段" : "开始写第一段" }}
      </button>
      <!-- 二级入口：优先「交给助手」，其次才是「打开页面」。
           这些能力 agent 已经能查 / 能提卡，作者不需要记住它们原来在哪个页面；
           页面入口只留章纲 / 图谱 / 项目资产三个，其余资产从项目资产页进。 -->
      <details class="more-pages">
        <summary class="link-btn" title="可以交给助手，也可以打开原页面">⋯ 更多</summary>
        <div class="more-pages-menu">
          <div class="more-pages-group">交给助手</div>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我查一下知识图谱里有哪些一致性告警，哪些需要豁免。')"
          >查图谱告警</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('用参考语料帮我提炼一下文风。')"
          >提炼文风</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我清洗参考语料里明显的错字、残句和盗版水印。')"
          >清洗语料</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('最近有哪些任务失败了？帮我看看原因。')"
          >查失败任务</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我看看这本书接下来该做什么，按工序给我排一下。')"
          >问下一步</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我改一下第 3 章的章纲：')"
          >改章纲</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('往素材包加一条素材：标题是')"
          >加素材</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我改一张设定卡：')"
          >改设定卡</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我调整力量体系：')"
          >改力量体系</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('往副本结构里加一个副本：')"
          >加副本</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我换人物模板：')"
          >换人物模板</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我更新角色卡：角色名是')"
          >改角色卡</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我给参考语料做一份全书摘要。')"
          >做摘要</button>
          <button
            type="button"
            class="more-pages-item"
            @click="askAssistant('帮我研究一下这个流派的方法包：')"
          >研究流派</button>
          <div class="more-pages-group">作品管理</div>
          <button v-if="project" class="more-pages-item" @click="toggleComplete">{{ completed ? "重新开启创作" : "标记完成" }}</button>
          <button v-if="llmConfig" class="more-pages-item" @click="router.push('/settings')">
            模型 · {{ llmConfig.effective.is_fallback ? "本地模板" : llmConfig.effective.label }}
          </button>
          <div class="more-pages-group">打开页面</div>
          <router-link
            v-for="page in morePages"
            :key="page.to"
            :to="page.to"
            class="more-pages-item"
          >{{ page.label }}</router-link>
        </div>
      </details>
    </div>
  </header>

  <div v-if="actionNotice" class="notice action-notice" :class="actionNotice.kind" :role="actionNotice.kind === 'err' ? 'alert' : 'status'">
    <span>{{ actionNotice.text }}</span>
    <button
      v-if="actionNotice.fix"
      class="link-btn"
      :disabled="noticeFixBusy"
      @click="runNoticeFix"
    >{{ noticeFixBusy ? "处理中…" : noticeFixLabel }}</button>
    <button class="link-btn" @click="actionNotice = null">关闭</button>
  </div>

  <LoadingState v-if="projectLoading" variant="panel" label="正在打开写作台" detail="正在读取作品、章节状态和 Agent 协同信息" :rows="5" />
  <div v-else-if="loadError" class="state-panel" role="alert">
    <strong class="state-title">项目加载失败</strong>
    <span class="state-description">{{ loadError }}</span>
    <div class="state-actions">
      <button class="btn primary" @click="initialize">重新加载</button>
      <button class="btn" @click="router.push('/projects')">返回项目列表</button>
    </div>
  </div>
  <template v-else>
  <!-- ============ 写作台（默认视图） ============
       改造前这里是 7 步向导，作者第 20 天打开还要点 5 次才到正文。
       现在默认只回答三件事：我在写哪本、写到哪了、下一步做什么。
       设定 / 章纲 / 图谱收进「设定与素材」抽屉，随时可进。 -->
  <section v-if="!settingsOpen && !roleplayOpen" class="desk" aria-label="写作台">
    <div v-if="storyCheckStatus" role="status" class="notice">{{ storyCheckStatus }}
      <router-link :to="'/projects/'+projectId+'/story-plan?view=threads'">查看伏笔</router-link>
    </div>
    <div v-if="generationsError" role="alert">{{ generationsError }} <button class="btn" @click="loadGenerations">重试</button></div>
    <div class="orchestration-strip" :class="`tone-${orchestrationState.tone}`" role="status">
      <span class="orchestration-pulse" aria-hidden="true"></span>
      <strong>{{ orchestrationState.label }}</strong>
      <span>{{ orchestrationState.detail }}</span>
      <span class="orchestration-count">{{ generations.length }} 段正文 · {{ pendingReviews.length }} 段待审</span>
    </div>
    <div class="reader" :class="{ focused: focusReading }">
      <nav v-show="!focusReading" class="reader-toc" aria-label="正文章节目录">
        <div class="reader-toc-head"><List :size="16" />正文目录</div>
        <span v-if="!readingList.length" class="faint reader-empty">暂无段落</span>
        <button v-for="(g, index) in readingList" :key="g.id" type="button" class="reader-toc-item"
          :title="reviews[index].status" :aria-label="`第 ${g.segment_no} 段，${reviews[index].status}`" :ref="revealActive"
          :class="{ on: readingSegment?.id === g.id }" :aria-current="readingSegment?.id === g.id"
          @click="selectReadingSegment(g.segment_no)">第 {{ g.segment_no }} 段
          <CircleCheck v-if="reviews[index].saved?.feedback === 'accepted' && !reviews[index].finalDeliveryBlocked" class="approved" :size="14" />
          <i v-else-if="reviews[index].issues.length || reviews[index].saved?.feedback === 'revise'" class="flag"></i>
        </button>
      </nav>
      <article :key="readingSegment?.id" class="reader-body">
        <div class="reader-body-head">
          <strong>{{ streaming ? "正在生成" : readingSegment ? "第 " + readingSegment.segment_no + " 段" : previewTitle }}</strong>
          <span v-if="readingSegment" class="faint">{{ readingSegment.chars ?? readingSegment.text?.length }} 字</span>
          <button title="缩小字号" aria-label="缩小字号" :disabled="readerSize <= 14" @click="readerSize--"><Minus :size="15" /></button>
          {{ readerSize }}
          <button title="放大字号" aria-label="放大字号" :disabled="readerSize >= 26" @click="readerSize++"><Plus :size="15" /></button>
          <button :aria-label="focusReading ? '退出专注阅读' : '专注阅读'" :title="focusReading ? '退出专注阅读' : '专注阅读'" @click="focusReading = !focusReading">
            <component :is="focusReading ? Minimize2 : Maximize2" :size="15" />
          </button>
          <button @click="openWritingPanel('view')"><PenLine :size="15" />编辑</button>
        </div>
        <p v-if="streaming || readingSegment?.text" ref="manuscript" class="reader-text" :style="{fontSize: readerSize + 'px'}">{{ streaming ? streamedText : readingSegment?.text }}</p>
        <div v-else-if="!generationsError" class="blank">
          <BookOpen :size="34" />
          <h2>{{ project?.title }}</h2>
          <p v-if="project?.premise">{{ project.premise }}</p>
          <button class="btn" @click="askAssistant('只讨论这本书的开篇。先问我想要的氛围和人物，再一起想几个开场。')"><MessagesSquare :size="16" />和助手构思开篇</button>
        </div>
        <div v-if="readingSegment && !streaming" class="read-foot">
          <button v-if="excerpt" class="btn primary" @mousedown.prevent @click="discussExcerpt">
            <MessagesSquare :size="16" />讨论选段{{ Array.from(excerpt).length > 1200 ? '（前 1200 字）' : '' }}
          </button>
          <span v-else>选中文字，可与助手讨论</span>
        </div>
      </article>
      <aside v-show="!focusReading" class="review-rail">
        <section v-if="activeReview && !streaming" class="review-queue">
          <div class="rail-heading"><ClipboardCheck :size="17" />审阅
            <span v-if="!feedbackError && !feedbackLoading">待审 {{ pendingReviews.length }} 段</span>
          </div>
          <p v-if="feedbackLoading">读取审阅记录…</p>
          <p v-else-if="feedbackError" role="alert">审阅记录加载失败 <button class="link-btn" @click="feedbackStore.load()">重试</button></p>
          <div v-else class="review-line">
            <strong>{{ activeReview.status }}</strong>
            <button v-if="nextReview" class="link-btn" @click="selectReadingSegment(nextReview.segment.segment_no)">下一待审段 →</button>
          </div>
          <div v-for="check in activeReview.issues" :key="check.label" class="finding">
            <b><AlertCircle :size="15" />{{ check.label }}</b><p>{{ check.detail }}</p>
            <details v-if="check.continuity?.checks?.length" class="continuity-evidence">
              <summary>展开前后章原文对照（{{ check.continuity.checks.length }}）</summary>
              <div v-for="(finding, index) in check.continuity.checks.slice(0, 6)" :key="`${finding.kind}-${index}`" class="continuity-row">
                <div class="quality-fact">
                  {{ finding.severity }} · {{ finding.kind }} · {{ finding.reason }}
                </div>
                <blockquote v-for="source in finding.prior_sources" :key="`prior-${source.paragraph}-${source.quote}`">
                  前章 {{ check.continuity.prior_chapter ?? "" }} · 第 {{ source.paragraph }} 段「{{ source.quote }}」
                </blockquote>
                <blockquote v-for="source in finding.sources" :key="`current-${source.paragraph}-${source.quote}`">
                  本章 {{ check.continuity.chapter ?? "" }} · 第 {{ source.paragraph }} 段「{{ source.quote }}」
                </blockquote>
                <button type="button" class="link-btn" @click="discussContinuityFinding(check.continuity, finding)">
                  让助手核对这条
                </button>
                <span class="continuity-decision" aria-label="作者裁决">
                  <button type="button" class="link-btn" @click="decideContinuityFinding(check.continuity, finding, 'accepted')">保留安排</button>
                  <button type="button" class="link-btn" @click="decideContinuityFinding(check.continuity, finding, 'revise')">需要返修</button>
                  <button type="button" class="link-btn" @click="decideContinuityFinding(check.continuity, finding, 'rejected')">误报</button>
                </span>
                <span v-if="check.continuity.decisions?.[finding.id]" class="quality-fact">
                  已记录：{{ check.continuity.decisions[finding.id].decision }}
                </span>
              </div>
            </details>
            <PlotEvidence v-if="check.evidence" :items="check.evidence" />
            <WorldEvidence v-if="check.world" :report="check.world" @revise="tryWorldRevision" />
            <PlanEvidence v-if="check.targets" :items="check.targets" :project-id="projectId"
              :generation-id="activeReview.segment.id" :latest="activeReview.segment.id === latestGeneration?.id"
              @refresh="loadGenerations" @discuss="reviewInAssistant" @revise="tryPlanRevision" />
          </div>
          <ContractAcceptanceReport
            v-if="readingSegment?.quality?.delivery || readingSegment?.quality?.authorial_contract_audit"
            :key="'acceptance-' + readingSegment.id"
            :quality="readingSegment.quality" />
          <ChapterLedger v-if="readingSegment" :key="'ledger-' + readingSegment.id" :project-id="projectId"
            :segment="readingSegment" :manuscript="readingList" @open="selectReadingSegment" @refresh="loadGenerations" />
          <LiteraryReading v-if="readingSegment?.quality?.literary_review" :key="'reading-' + readingSegment.id"
            :report="readingSegment.quality.literary_review" :segment="readingSegment.segment_no"
            @discuss="reviewInAssistant" />
          <DeslopReport
            v-if="readingSegment && (readingSegment.quality?.deslop || readingSegment.quality?.implicit_ai_detection)"
            :key="'deslop-' + readingSegment.id"
            :project-id="projectId" :generation-id="readingSegment.id"
            :text-version="readingSegment.text_version || ''" :text="readingSegment.text || ''"
            :deslop="readingSegment.quality?.deslop" :implicit="readingSegment.quality?.implicit_ai_detection"
            @restored="() => afterRevision([])" @rerun="() => afterRevision([])" />
          <AuthorialShadowReport
            v-if="readingSegment && !streaming"
            :key="'authorial-shadow-' + readingSegment.id"
            :project-id="projectId" :generation-id="readingSegment.id" />
          <CandidateAdjudication v-if="readingSegment?.quality?.candidate_selection?.literary_adjudication"
            :key="'candidate-literary-' + readingSegment.id"
            :selection="readingSegment.quality.candidate_selection"
          />
          <WorldMemory v-if="readingSegment?.quality?.world_recall" :key="readingSegment.id"
            :recall="readingSegment.quality.world_recall" @open="openMemorySource" />
          <details v-if="reviewSummary.length" class="routine">
            <summary>常规检查 · {{ reviewSummary.filter(c => c.state === 'ok').length }} 项通过<span v-if="reviewSummary.some(c => c.state === 'unknown')"> · 部分未检测</span></summary>
            <div v-for="check in reviewSummary" :key="check.label" class="check" :class="check.state">
              <b>{{ check.label }}</b><div>{{ check.detail }}
                <PlotEvidence v-if="check.evidence" :items="check.evidence" />
                <WorldEvidence v-if="check.world" :report="check.world" />
                <PlanEvidence v-if="check.targets" :items="check.targets" />
              </div>
            </div>
          </details>
          <button class="btn discuss" @click="discussSegment"><MessagesSquare :size="15" />和助手讨论本段</button>
          <RevisionStudio v-if="readingSegment?.text_version" ref="studio" :key="readingSegment.id" :project-id="projectId"
            :segment="readingSegment" :manuscript="readingList" :suggestion="activeReview.saved?.feedback === 'revise' ? activeReview.saved.instruction : ''"
            @applied="afterRevision" @refresh="loadGenerations" @discuss="reviewInAssistant" />
          <CreativeFeedbackPanel v-if="!feedbackLoading && !feedbackError" :key="activeReview.target?.target_key" :target="activeReview.target" />
          <p v-if="activeReview.saved?.instruction" class="opinion">{{ activeReview.saved.instruction }}</p>
          <button v-if="undoableRevision" class="link-btn undo-last" @click="openRollbackSnapshot(undoableRevision)">{{ undoableRevision.operation === 'rollback' ? '恢复撤销前的版本' : '撤销上次修改' }}</button>
        </section>
    <div v-if="writingRisks.length" class="desk-todo">
      <div class="desk-todo-head">
        <span>待处理</span>
        <span class="tag accent">{{ writingRisks.length }}</span>
      </div>
      <ul>
        <li
          v-for="(risk, i) in writingRisks"
          :key="i"
          :class="risk.severity === 'err' ? 'err' : 'warn'"
        >
          <span>{{ risk.text }}</span>
          <button
            v-if="risk.action"
            type="button"
            class="link-btn risk-fix"
            :disabled="risk.action.disabled"
            @click="risk.action.run()"
          >{{ risk.action.label }}</button>
        </li>
      </ul>
    </div>

      </aside>
    </div>
  </section>

  <!-- ============ 设定与素材（抽屉） ============ -->
  <template v-if="settingsOpen && !roleplayOpen">
    <div class="drawer-bar">
      <button class="btn ghost" @click="settingsOpen = false">← 返回写作台</button>
      <span class="faint">项目设置 · 改完随时回写作台</span>
    </div>
    <!-- 分页导航（不再是「必须按顺序走」的向导：任意页可直达） -->
    <div class="stepper">
      <button
        v-for="(s, i) in STEPS"
        :key="s"
        class="step"
        :class="{ active: step === i + 1 }"
        @click="goStep(i + 1)"
      >
        {{ s }}
        <span v-if="i === 0 && distillActive" class="step-distill">
          <span class="step-dot" aria-hidden="true"></span>提炼中
        </span>
      </button>
    </div>
  </template>

  <!-- 角色对话：与「写正文」并列的一件事，单独开关切换。 -->
  <div v-if="roleplayOpen" class="row" style="margin-bottom: var(--gap)">
    <router-link class="btn" :to="'/projects/'+projectId+'/play'">进入文游 · 角色自己行动</router-link>
    <button class="btn" :class="{ primary: roleplayOpen }" @click="roleplayOpen = false">
      ← 返回写作台
    </button>
    <span class="muted" style="font-size: var(--fs-sm)">
      和书里的角色聊几句：选书 → 选角色 → 设定「故事进行到第几章」→ 提问。
    </span>
  </div>

  <div class="workspace-scroll">
  <!-- 蒸馏进度（跨步骤常驻）：蒸馏期间允许用户继续下一步，
       所以进度条不能只挂在步骤①里 —— 一跳步就看不见，等于白做。 -->
  <div v-if="showDistillBanner && distillJob" class="distill-banner">
    <DistillProgress
      :job="distillJob"
      :tier-name="distillTierName"
      :compact="step !== 1"
    />
    <button
      v-if="!distillActive"
      class="link-btn distill-dismiss"
      @click="distillDismissed = true"
    >
      收起
    </button>
  </div>

  <!-- ============ 步骤 1：参考语料 ============ -->
  <section v-if="settingsOpen && !roleplayOpen && step === 1" class="card">
    <div class="card-title">参考语料（可选，可多选）</div>
    <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
      选中哪些，生成时<strong>只</strong>抽取这些语料的风格；不选则完全自由生成，不会混入任何语料。
      每本语料后续会建成<strong>各自独立</strong>的图谱。
    </p>
    <div v-if="novelsError" class="notice err inline-retry" role="alert">
      <span>语料列表加载失败：{{ novelsError }}</span>
      <button class="link-btn" @click="loadNovels">重试</button>
    </div>
    <div v-else-if="!novels.length" class="empty">语料库为空，可跳过本步。</div>
    <div v-if="novels.length" class="chips">
      <button
        v-for="n in novels"
        :key="n.id"
        class="chip"
        :class="{ on: selectedRefs.includes(n.id) }"
        @click="toggleRef(n.id)"
      >
        {{ n.title || "无题" }}
      </button>
    </div>
    <div class="row" style="margin-top: var(--gap)">
      <button class="btn primary" :disabled="engineRunning" @click="startEngineAnalysis(false)">
        {{ engineRunning ? "正在提交…" : "保存并开始分析参考书" }}
      </button>
      <!-- 语义明确：跳过 = **不发起**蒸馏，直接自由生成。文案写明，不只是换了个跳转。 -->
      <button class="btn" :disabled="distillSubmitting" @click="skipRefs">
        跳过（自由生成，不分析）
      </button>
      <button class="btn ghost" @click="goStep(2)">
        下一步 →<span v-if="distillActive">（提炼后台继续）</span>
      </button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>

    <!-- 提交结果必须**可见**：旧版 `saveRefs(); goStep(2)` 既不 await 也不 catch，
         PATCH 失败时界面毫无反应，这正是「点了也不知道开始没有」的根源。 -->
    <div v-if="distillErr" class="notice err distill-inline">
      保存或提交提炼失败：{{ distillErr }}
    </div>
    <div v-else-if="distillNotice" class="notice info distill-inline">
      {{ distillNotice }}
    </div>

    <!-- 蒸馏进度（步骤①内嵌完整版）：与跨步骤常驻横幅共用同一份 job 状态 -->
    <DistillProgress
      v-if="distillJob"
      :job="distillJob"
      :tier-name="distillTierName"
      class="distill-inline"
    />

    <!-- ============ 书级事实（项目设置）：事实来源书 / 续写书 ============ -->
    <div class="tier-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        项目设置 · 书级事实<span class="hint">物品「现在在谁手上」按哪本书读</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        <strong>事实来源书</strong>：物品组 / 写法 / 持有事实按哪本书收窄；
        <strong>续写书</strong>：正在从哪本书往后写（原创留空）。
        两者都空 = 不按书过滤（与不设之前一致）。同时设置时<strong>续写书优先</strong>。
      </p>
      <div class="row" style="flex-wrap: wrap; align-items: flex-end">
        <div class="field" style="flex: 1; min-width: 220px">
          <label for="active-novel">事实来源书</label>
          <select id="active-novel" class="input" v-model="activeNovelChoice">
            <option value="">不限（不按书过滤）</option>
            <option v-for="n in bookOptions" :key="n.id" :value="String(n.id)">
              {{ n.title || "无题" }}
            </option>
          </select>
        </div>
        <div class="field" style="flex: 1; min-width: 220px">
          <label for="continuation-novel">续写书</label>
          <select id="continuation-novel" class="input" v-model="continuationNovelChoice">
            <option value="">原创 / 不续写</option>
            <option v-for="n in bookOptions" :key="n.id" :value="String(n.id)">
              {{ n.title || "无题" }}
            </option>
          </select>
        </div>
        <button class="btn" :disabled="bookSaving" @click="saveBookScope">
          {{ bookSaving ? "保存中…" : "保存书设置" }}
        </button>
      </div>
      <p v-if="!bookOptions.length" class="faint" style="font-size: var(--fs-xs); margin-top: var(--gap-sm)">
        先在上方选择参考语料，才可选书（服务端按参考语料校验可写范围）。
      </p>
    </div>

    <!-- ============ 作者性合约（Round 9 P0）：作者确认的偏爱/留白/视角 + 逐章策略 ============ -->
    <AuthorialContractPanel
      :project-id="projectId"
      :initial-chapter="readingSegment?.segment_no || 1" />

    <!-- ============ 参考书分析（新蒸馏引擎，默认路径） ============ -->
    <div class="tier-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        参考书分析<span class="hint">规则卡 / 场景类型 · 入库时自动跑</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        生成默认使用这份分析结果（规则卡、场景类型、故事底图）。分析通常在语料入库时
        自动开始；状态是「分析中」时先别写正文——生成预检要等它完成。
      </p>
      <div v-if="engineLoading" class="faint">正在读取分析状态…</div>
      <div v-else-if="engineErr" class="notice err distill-inline">{{ engineErr }}</div>
      <div v-else-if="!engineStatus || !engineStatus.novels.length" class="empty">
        还没选参考语料；选中后会自动开始分析。
      </div>
      <template v-else>
        <ul class="lib-list">
          <li v-for="b in engineStatus.novels" :key="b.novel_id" class="lib-item">
            <div class="lib-meta">
              <strong>{{ b.title }}</strong>
              <span class="tag" :class="engineBookTag(b)">{{ engineBookLabel(b) }}</span>
              <span class="faint">{{ b.chapters }} 章</span>
              <span v-if="b.status === 'done'" class="faint">
                {{ b.cards_active }} 张卡 · {{ b.scene_types }} 类场景
                <template v-if="b.voice_cards"> · 声纹卡 {{ b.voice_cards }} 张</template>
                <template v-if="b.character_profiles"> · 人物档案 {{ b.character_profiles }} 份</template>
                <template v-if="b.character_profiles_deep"> · 深度画像 {{ b.character_profiles_deep }} 份</template>
                <template v-if="b.narrative_lenses"> · 镜头 {{ b.narrative_lenses }} 个</template>
                <template v-if="b.plot_structure_cards"> · 结构卡 {{ b.plot_structure_cards }} 张</template>
              </span>
              <span v-else-if="b.error" class="faint">{{ b.error }}</span>
            </div>
          </li>
        </ul>
        <div class="row" style="margin-top: var(--gap); gap: 12px; align-items: center">
          <button class="btn" :disabled="engineRunning" @click="startEngineAnalysis(false)">
            {{ engineStatus.engine_ready ? "重新分析" : "开始分析" }}
          </button>
          <span v-if="engineStatus.engine_ready" class="tag ok">生成已就绪</span>
          <button class="btn ghost" @click="loadEngineStatus">刷新状态</button>
        </div>
        <p v-if="engineMsg" class="notice info distill-inline">{{ engineMsg }}</p>
        <!-- 人物映射 / 档案可信度 / 深度画像（Round62）：状态行之外需要独立加载与轮询 -->
        <StyleCharacterPanel
          v-if="engineStatus && engineStatus.novels.length"
          :project-id="projectId"
          :books="engineStatus.novels"
          @books-changed="refreshEngineStatusQuiet"
        />
      </template>
    </div>

    <!-- ============ 旧版文风提炼（高级，默认折叠；Phase 3 冻结时隐藏） ============ -->
    <div v-if="engineStatus?.legacy_frozen" class="notice info distill-inline">
      旧版文风提炼已冻结：历史档案仍可查看，新分析请用上方「参考书分析」。
    </div>
    <details v-if="!engineStatus?.legacy_frozen" class="tier-block legacy-distill">
      <summary style="cursor: pointer; font-size: var(--fs-sm)">
        旧版文风提炼（高级 · 仅在需要旧文风档案 / L2 人物声纹时展开）
      </summary>
      <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">
        提炼档位<span class="hint">完整档最准，但最贵</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        档位决定提炼时<strong>读多少语料、提炼多少维度</strong>。默认「完整」最准，
        但它是<strong>耗时最长</strong>的一档；只是先看看管线通不通，就选「快速」。
        各档的成本差异见卡片下方。
      </p>

      <div v-if="tiersErr" class="empty">
        档位清单加载失败（{{ tiersErr }}），本次将沿用项目已存的档位。
      </div>

      <div v-else class="tier-list">
        <button
          v-for="c in tierCards"
          :key="c.tier.key"
          class="tier"
          :class="{ on: effectiveTier === c.tier.key }"
          :aria-pressed="effectiveTier === c.tier.key"
          @click="selectedTier = c.tier.key"
        >
          <!-- 文字标签 + 色标双编码：色弱/灰度下靠这行字区分档位，不靠颜色单打独斗 -->
          <span class="tier-head">
            <span class="tier-name">{{ c.tier.name }}</span>
            <span class="tag" :class="c.meta.tag">{{ c.meta.label }}</span>
            <span v-if="c.isDefault" class="tag">默认</span>
          </span>

          <!-- 「什么时候用这一档」——后端 description 原文，不在前端重写 -->
          <span class="tier-desc">{{ c.tier.description }}</span>

          <span class="tier-facts">
            <span class="tier-fact">{{ c.sampling }}</span>
            <span class="tier-fact">{{ c.tier.dimension_count }} 个维度</span>
            <span class="tier-fact">{{ c.nameNorm }}</span>
            <span class="tier-fact">{{ c.cleaning }}</span>
          </span>

          <span v-if="c.cost" class="tier-cost">{{ c.cost }}</span>
        </button>
      </div>

      <!-- 强制重新蒸馏：默认不勾。命中缓存秒级复用是预期行为，不该被当成 bug；
           只有用户明确要求重算时才传 force=true，真正重新调模型并走真实进度。 -->
      <div class="row force-redistill" style="margin-top: var(--gap); align-items: center; gap: 12px">
        <label class="checkbox">
          <input type="checkbox" v-model="forceRedistill" />
          强制重新提炼（忽略已缓存的文风档案，重新调用模型）
        </label>
        <button
          v-if="forceRedistill"
          class="btn sm ghost"
          type="button"
          @click="forceRedistill = false"
        >取消强制</button>
      </div>
      <p v-if="forceRedistill" class="notice warn distill-inline">
        已开启强制重算：本次会真正重新调用模型提炼，耗时与费用按所选档位正常发生。
      </p>
      <div class="row" style="margin-top: var(--gap); gap: 12px; align-items: center">
        <button class="btn" :disabled="distillSubmitting" @click="startDistillAndStay">
          {{ distillSubmitting ? "正在提交…" : "旧版：保存并开始提炼" }}
        </button>
        <span class="faint" style="font-size: var(--fs-xs)">
          会写旧 style_narrative；需要 L2 人物/声纹时才用。
        </span>
      </div>
    </details>

    <!-- ============ 镜头档案（并行产物，不替换文风档案） ============ -->
    <div class="tier-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        镜头档案<span class="hint">并行产物 · 不替换文风档案</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        从参考书挖出<strong>模式卡</strong>和<strong>跨书镜头</strong>，生成时作为独立的
        【镜头档案】块注入；旧文风档案继续提供统计、角色声音和禁忌词。
        首次运行会调用模型，耗时随所选档位变化。
      </p>
      <div class="row" style="align-items: center; gap: 12px; flex-wrap: wrap">
        <button
          class="btn"
          :disabled="lensSubmitting || !selectedRefs.length"
          @click="startLensDistillAndStay"
        >{{ lensSubmitting ? "提交中…" : "生成镜头档案" }}</button>
        <span v-if="!selectedRefs.length" class="faint" style="font-size: var(--fs-xs)">
          先选择参考语料
        </span>
      </div>
      <p v-if="lensNotice" class="notice info distill-inline">{{ lensNotice }}</p>
      <p v-if="lensErr" class="notice err distill-inline">{{ lensErr }}</p>

      <!-- 已生成的镜头档案：active 镜头 + 模式卡数量（只读，零调用） -->
      <div v-if="lensArchive && lensArchive.active.length" style="margin-top: var(--gap)">
        <p class="faint" style="font-size: var(--fs-xs)">
          已生效 {{ lensArchive.active.length }} 个镜头 ·
          {{ lensArchive.patterns.length }} 张模式卡
          <template v-if="lensArchive.built_at">
            · 生成于 {{ fmtDateTimeShared(lensArchive.built_at) }}
          </template>
        </p>
        <ul class="lib-list">
          <li
            v-for="lens in lensArchive.active"
            :key="lens.id || lens.name"
            class="lib-item"
          >
            <div class="lib-meta">
              <strong>{{ lens.name }}</strong>
              <span class="faint">
                胜率 {{ lensPercent(lens) }} · 使用 {{ lens.usage ?? 0 }} 次
              </span>
            </div>
            <p
              v-if="lens.question"
              class="muted"
              style="font-size: var(--fs-sm); margin: 4px 0 0"
            >
              {{ lens.question }}
            </p>
            <p
              v-if="lens.signals?.length"
              class="faint"
              style="font-size: var(--fs-xs); margin: 4px 0 0"
            >
              信号：{{ lens.signals.slice(0, 3).join("；") }}
            </p>
          </li>
        </ul>
      </div>
      <div
        v-else-if="lensArchive"
        class="empty"
        style="margin-top: var(--gap)"
      >
        还没有 active 镜头；点上面的「生成镜头档案」跑一次。
      </div>
    </div>

    <!-- ============ 文风蒸馏库（跨项目复用） ============ -->
    <div class="library-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        文风档案库<span class="hint">提炼一次 · 全局共享 · 其它项目直接复用</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        已经提炼过的文风档案会存到这里，<strong>全局共享</strong>：任何项目都能应用，
        不限创建它的项目。给别的项目选了<strong>同样的语料与档位</strong>，
        点「应用」即可秒级套用，不必再跑一遍分钟级提炼。每条都标明了<strong>提炼档位</strong>（完整/平衡/快速）。
      </p>

      <div v-if="styleDistillsLoading" class="faint">正在加载文风档案库…</div>
      <div v-else-if="!styleDistills.length" class="empty">
        文风档案库还是空的。在步骤①点「保存并开始提炼」一次（真跑一遍），结果就会进库、之后可复用。
      </div>
      <ul v-else class="lib-list">
        <li v-for="d in styleDistills" :key="d.id" class="lib-item">
          <div class="lib-meta">
            <span class="tag" :class="d.tier">{{ distillTierLabel(d) }}</span>
            <span class="faint">语料 {{ novelTitlesOf(d.source_ids) }}</span>
            <span class="faint">
              提炼档位：{{ distillTierLabel(d) }}档
              <template v-if="d.n_chapters"> · {{ d.n_chapters }} 章</template>
              <template v-if="d.rule_count"> · {{ d.rule_count }} 条规则</template>
            </span>
          </div>
          <div class="lib-actions">
            <button
              class="btn sm"
              :disabled="styleDistillApplying === d.id"
              @click="applyStyleDistill(d.id)"
            >{{ styleDistillApplying === d.id ? "应用中…" : "应用到本项目" }}</button>
            <button
              v-if="d.status === 'active'"
              class="btn sm ghost"
              :disabled="styleDistillApplying === d.id"
              @click="archiveStyleDistill(d.id)"
            >归档</button>
          </div>
        </li>
      </ul>

      <div v-if="styleDistillMsg" class="notice info distill-inline">{{ styleDistillMsg }}</div>
      <div v-if="styleDistillErr" class="notice err distill-inline">{{ styleDistillErr }}</div>
    </div>

    <div class="library-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        维度自生成<span class="hint">发现 → 验证 → 采纳 / 拒绝</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        平台会从参考语料里发现新的文风维度；验证通过后采纳，下次蒸馏会自动带上这一维。
        采纳不会改动已有正文，只影响之后的生成。
      </p>
      <div class="row" style="margin-bottom: var(--gap)">
        <button class="btn sm" :disabled="dimensionLoading" @click="loadDimensionCandidates">
          刷新候选
        </button>
        <button class="btn sm primary" :disabled="dimensionLoading" @click="discoverDimensions">
          从语料发现
        </button>
      </div>
      <div v-if="dimensionErr" class="notice err distill-inline">{{ dimensionErr }}</div>
      <div v-if="dimensionMsg" class="notice info distill-inline">{{ dimensionMsg }}</div>
      <div v-if="dimensionLoading" class="faint">正在处理维度候选…</div>
      <ul v-else-if="dimensionCandidates.length" class="lib-list">
        <li v-for="c in dimensionCandidates" :key="c.id" class="lib-item">
          <div class="lib-meta">
            <span class="tag">{{ c.status }}</span>
            <strong>{{ c.name }}</strong>
            <span class="faint">{{ c.definition }}</span>
            <span v-if="c.score != null" class="faint">得分 {{ c.score }}</span>
            <span v-if="c.similar_to" class="faint">近似 {{ c.similar_to }}</span>
          </div>
          <div class="lib-actions">
            <button
              v-if="c.status === 'candidate'"
              class="btn sm"
              :disabled="dimensionBusy === c.id"
              @click="verifyDimension(c.id)"
            >验证</button>
            <button
              v-if="c.status === 'verified'"
              class="btn sm primary"
              :disabled="dimensionBusy === c.id"
              @click="decideDimension(c.id, 'adopt')"
            >采纳</button>
            <button
              v-if="c.status !== 'rejected'"
              class="btn sm ghost"
              :disabled="dimensionBusy === c.id"
              @click="decideDimension(c.id, 'reject')"
            >拒绝</button>
          </div>
        </li>
      </ul>
      <div v-else class="empty">还没有候选。点「从语料发现」让平台读几章参考语料。</div>
    </div>

    <div class="library-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        规则归纳<span class="hint">读者打分 → 正负例 → 留出验证</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        从参考书里选高共鸣章与平淡章，对比归纳可执行写法，再用留出章验证。
        通过的规则会写入规则卡，生成时按本章场景动态检索；约 1–2 分钟。
      </p>
      <div class="row">
        <button
          class="btn sm primary"
          :disabled="ruleInductionLoading"
          @click="runRuleInduction"
        >{{ ruleInductionLoading ? "归纳中…" : "重新归纳规则" }}</button>
      </div>
      <div v-if="ruleInductionErr" class="notice err distill-inline">{{ ruleInductionErr }}</div>
      <div v-if="ruleInductionMsg" class="notice info distill-inline">{{ ruleInductionMsg }}</div>
    </div>

    <div class="library-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        人物声纹卡<span class="hint">每角色 5–8 条原台词 + 说话习惯</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        从参考书抽主要角色的台词，按项目人物的性别/年龄/身份映射；
        生成时只借「怎么说话」，不搬参考书的人名与情节。
      </p>
      <div class="row">
        <button
          class="btn sm primary"
          :disabled="voiceCardsLoading"
          @click="runVoiceCards"
        >{{ voiceCardsLoading ? "建卡中…" : "建人物声纹卡" }}</button>
      </div>
      <div v-if="voiceCardsErr" class="notice err distill-inline">{{ voiceCardsErr }}</div>
      <div v-if="voiceCardsMsg" class="notice info distill-inline">{{ voiceCardsMsg }}</div>
      <ul v-if="voiceCards.length" class="lib-list">
        <li
          v-for="card in voiceCards"
          :key="`${card.novel_id}-${card.name}`"
          class="lib-item"
        >
          <div class="lib-meta">
            <strong>{{ card.name }}</strong>
            <span v-if="card.role" class="faint">{{ card.role }}</span>
            <span v-if="card.gender" class="faint">{{ card.gender }}</span>
            <span v-if="card.age_band" class="faint">{{ card.age_band }}</span>
            <span class="faint">台词样本 {{ card.line_count }} 条</span>
          </div>
          <div class="muted" style="font-size: var(--fs-sm)">{{ card.habits }}</div>
        </li>
      </ul>
      <div v-else class="empty">还没有声纹卡。点「建人物声纹卡」从参考书抽取。</div>
    </div>

    <div class="library-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        场景类型<span class="hint">模型从参考书发现，不用固定模板</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
        让模型读故事底图的场景样本，归纳这本书自己的场景类型；
        规则卡按这些类型检索，换科幻/玄幻/诡异题材也不用改代码。
      </p>
      <div class="row">
        <button
          class="btn sm primary"
          :disabled="sceneTypesLoading"
          @click="runSceneTypes"
        >{{ sceneTypesLoading ? "发现中…" : "发现场景类型" }}</button>
      </div>
      <div v-if="sceneTypesErr" class="notice err distill-inline">{{ sceneTypesErr }}</div>
      <div v-if="sceneTypesMsg" class="notice info distill-inline">{{ sceneTypesMsg }}</div>
      <ul v-if="sceneTypes.length" class="lib-list">
        <li
          v-for="item in sceneTypes"
          :key="`${item.novel_id}-${item.name}`"
          class="lib-item"
        >
          <div class="lib-meta">
            <strong>{{ item.name }}</strong>
            <span class="faint">{{ item.definition }}</span>
          </div>
          <div class="muted" style="font-size: var(--fs-sm)">
            {{ (item.cues || []).join("、") }}
          </div>
        </li>
      </ul>
      <div v-else class="empty">还没有场景类型。点「发现场景类型」让模型读参考书。</div>
    </div>
  </section>

  <!-- ============ 步骤 2：类型 ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen && step === 2" class="card">
    <div class="card-title">类型</div>
    <div class="chips">
      <!-- 自定义题材不在常见列表里：单独显示当前值，否则用户看不出选了什么 -->
      <button
        v-if="project?.genre && !GENRES.includes(project.genre)"
        class="chip on"
        @click="project && (project.genre = '')"
        :title="`当前题材：${project.genre}（点击清除）`"
      >
        {{ project.genre }}
      </button>
      <button
        v-for="g in GENRES"
        :key="g"
        class="chip"
        :class="{ on: project?.genre === g }"
        @click="project && (project.genre = g)"
      >
        {{ g }}
      </button>
    </div>
    <!-- 题材是开放集合：上面只是常见项，也可以直接输入别的（无限流 / 规则怪谈…） -->
    <div class="genre-custom">
      <input
        v-model="genreCustom"
        class="input"
        type="text"
        maxlength="32"
        placeholder="也可以直接输入题材，例如：无限流、规则怪谈、克苏鲁"
        @keydown.enter.exact.prevent="applyCustomGenre"
      />
      <button class="btn sm" :disabled="!genreCustom.trim()" @click="applyCustomGenre">
        用这个
      </button>
    </div>
    <div class="row" style="margin-top: var(--gap)">
      <button class="btn ghost" @click="goStep(1)">← 上一步</button>
      <button
        class="btn primary"
        :disabled="!project?.genre"
        @click="nextFromGenre"
      >
        下一步 →
      </button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 步骤 3：风格 ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen && step === 3" class="card">
    <div class="card-title">文风</div>
    <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
      选「怎么写」，不是「投哪个平台」。文风决定叙述质感、语气和节奏。
    </p>
    <div class="chips">
      <button
        v-for="s in STYLES"
        :key="s"
        class="chip"
        :class="{ on: project?.style === s }"
        @click="project && (project.style = s)"
      >
        {{ s }}
      </button>
    </div>
    <!-- 文风是开放集合：常见项之外也可以直接输入 -->
    <div class="genre-custom">
      <input
        v-model="styleCustom"
        class="input"
        type="text"
        maxlength="32"
        placeholder="也可以直接输入文风，例如：白描、意识流、黑色幽默"
        @keydown.enter.exact.prevent="applyCustomStyle"
      />
      <button class="btn sm" :disabled="!styleCustom.trim()" @click="applyCustomStyle">
        用这个
      </button>
    </div>
    <div class="row" style="margin-top: var(--gap)">
      <button class="btn ghost" @click="goStep(2)">← 上一步</button>
      <button
        class="btn primary"
        :disabled="!project?.style"
        @click="nextFromStyle"
      >
        下一步 →
      </button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 步骤 4：大概内容 ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen && step === 4" class="card">
    <div class="card-title">小说大概内容（可选）</div>
    <p class="muted" style="font-size: var(--fs-sm); margin-bottom: var(--gap)">
      不写也没关系：点「让模型出方案」，会基于前面选的类型/风格给出几个设定供你挑选或改写。
    </p>
    <textarea
      class="input"
      style="min-height: 120px"
      v-model="premiseDraft"
      placeholder="例如：一个没落宗门的少年，在祖祠里唤醒了一缕上古残魂……"
    />
    <div v-if="proposingErr" class="notice err" style="margin-top: 12px">{{ proposingErr }}</div>
    <div v-if="proposals.length" class="proposals">
      <div class="card-title" style="font-size: var(--fs-sm)">方案（点选即填入）</div>
      <div
        v-for="(p, i) in proposals"
        :key="i"
        class="proposal"
        @click="pickProposal(p)"
      >
        {{ p }}
      </div>
    </div>
    <div v-if="proposalNote" class="notice warn" style="margin-top: 12px">{{ proposalNote }}</div>
    <div class="row" style="margin-top: var(--gap)">
      <button class="btn ghost" @click="goStep(3)">← 上一步</button>
      <button class="btn" :disabled="proposing" @click="runPropose">
        {{ proposing ? "生成中…" : "让模型出方案" }}
      </button>
      <button class="btn primary" @click="savePremise(); goStep(5)">保存并构思 →</button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 步骤 5：构思剧情 ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen && step === 5" class="card">
    <div class="card-title">构思剧情圣经</div>
    <div class="field" style="margin-bottom: var(--gap)">
      <label>构思方式</label>
      <div class="chips">
        <button
          class="chip"
          :class="{ on: project?.mode === 'quick' }"
          @click="project && (project.mode = 'quick')"
        >
          直接构思
        </button>
        <button
          class="chip"
          :class="{ on: project?.mode === 'expert' }"
          @click="project && (project.mode = 'expert')"
        >
          先追问再构思
        </button>
      </div>
      <p class="faint" style="font-size: var(--fs-xs); margin-top: 8px">
        {{
          project?.mode === "expert"
            ? "先让模型抛出几个关键追问、你来回答，再据此构思——想得更透，适合长线故事。"
            : "跳过追问，直接根据类型 / 风格 / 大概内容构思——最快拿到剧情圣经。"
        }}
      </p>
    </div>

    <div v-if="project?.mode === 'expert'" class="block">
      <button class="btn" :disabled="asking" @click="runAsk">
        {{ asking ? "生成追问中…" : (questions.length ? "重新生成追问" : "获取追问清单") }}
      </button>
      <div v-if="questions.length" class="qa-list">
        <div v-for="(q, i) in questions" :key="i" class="qa">
          <label>Q{{ i + 1 }}. {{ q }}</label>
          <input class="input" v-model="answers[q]" :placeholder="`回答 ${i + 1}`" />
        </div>
      </div>
      <div v-if="questionNote" class="notice warn" style="margin-top: 12px">{{ questionNote }}</div>
    </div>

    <button
      class="btn primary"
      style="margin-top: var(--gap)"
      :disabled="buildingBible"
      @click="buildBible"
    >
      {{ buildingBible ? "构思中…" : "合成剧情圣经 →" }}
    </button>

    <!-- 世界观：作者手写，进每一段提示词（后端已有 /background 三端点）。 -->
    <section class="author-panel" aria-labelledby="world-bg-title">
      <header class="author-panel-head">
        <div>
          <h3 id="world-bg-title">世界观</h3>
          <p class="author-panel-hint">
            写世界是什么样，不写故事往哪走；保存后每一段生成都会带上。
          </p>
        </div>
        <div class="author-panel-actions">
          <span v-if="worldBgLoading" class="faint">加载中…</span>
          <button
            class="btn sm"
            :disabled="worldBgSaving || worldBgLoading"
            @click="saveWorldBackground"
          >{{ worldBgSaving ? "保存中…" : "保存世界观" }}</button>
          <button
            class="btn sm ghost"
            :disabled="worldBgGenerating"
            @click="generateWorldBackground"
          >{{ worldBgGenerating ? "生成中…" : "AI 补一份" }}</button>
        </div>
      </header>
      <div v-if="worldBgError" class="notice err">{{ worldBgError }}</div>
      <div v-else-if="worldBgNotice" class="notice ok">{{ worldBgNotice }}</div>

      <label class="field">
        <span>一句话世界（≤300 字）</span>
        <textarea
          class="input"
          rows="2"
          maxlength="300"
          v-model="worldBgSummary"
          @change="saveWorldBackground"
        />
      </label>

      <div class="world-list">
        <div class="world-list-head">
          <span>硬规则</span>
          <button class="btn sm ghost" @click="addWorldRule">＋ 添加</button>
        </div>
        <div v-for="(_, index) in worldBgRules" :key="`rule-${index}`" class="world-list-row">
          <input
            class="input"
            maxlength="200"
            v-model="worldBgRules[index]"
            @change="saveWorldBackground"
          />
          <button class="btn sm ghost" @click="removeWorldRule(index)">移除</button>
        </div>
        <p v-if="!worldBgRules.length" class="faint">还没有硬规则。</p>
      </div>

      <div class="world-list">
        <div class="world-list-head">
          <span>势力与地点</span>
          <button class="btn sm ghost" @click="addWorldFaction">＋ 添加</button>
        </div>
        <div v-for="(_, index) in worldBgFactions" :key="`faction-${index}`" class="world-list-row">
          <input
            class="input"
            maxlength="200"
            v-model="worldBgFactions[index]"
            @change="saveWorldBackground"
          />
          <button class="btn sm ghost" @click="removeWorldFaction(index)">移除</button>
        </div>
        <p v-if="!worldBgFactions.length" class="faint">还没有势力与地点。</p>
      </div>

      <div v-if="worldBgSuggestion" class="world-suggestion">
        <div class="world-suggestion-head">
          <strong>AI 建议（还没保存）</strong>
          <div class="row">
            <button class="btn sm primary" @click="adoptWorldSuggestion">采纳并保存</button>
            <button class="btn sm ghost" @click="worldBgSuggestion = null">放弃</button>
          </div>
        </div>
        <p v-if="worldBgSuggestion['一句话世界']">
          <span class="k">一句话世界</span>{{ worldBgSuggestion["一句话世界"] }}
        </p>
        <p v-if="worldBgSuggestion['硬规则']?.length">
          <span class="k">硬规则</span>{{ (worldBgSuggestion["硬规则"] || []).join("；") }}
        </p>
        <p v-if="worldBgSuggestion['势力与地点']?.length">
          <span class="k">势力与地点</span>{{ (worldBgSuggestion["势力与地点"] || []).join("；") }}
        </p>
      </div>
    </section>

    <!-- 伏笔台账：作者意图层；提示词只注入 open 条目。 -->
    <section class="author-panel" aria-labelledby="foreshadow-ledger-title">
      <header class="author-panel-head">
        <div>
          <h3 id="foreshadow-ledger-title">伏笔台账</h3>
          <p class="author-panel-hint">
            记录埋设与回收；已回收 / 已放弃的伏笔不会再注入生成。
          </p>
        </div>
        <div class="author-panel-actions">
          <span class="tag accent">未回收 {{ foreshadowSummary.open }}</span>
          <span class="tag">已回收 {{ foreshadowSummary.resolved }}</span>
          <span class="tag">已放弃 {{ foreshadowSummary.dropped }}</span>
          <button class="btn sm" :disabled="foreshadowAdding" @click="addForeshadow">
            ＋ 添加伏笔
          </button>
          <button class="btn sm ghost" :disabled="foreshadowPlanning" @click="loadForeshadowPlan">
            {{ foreshadowPlanning ? "排节奏中…" : "自动排节奏" }}
          </button>
          <button
            v-if="foreshadowLegacy.length"
            class="btn sm ghost"
            :disabled="foreshadowImporting"
            @click="importForeshadows"
          >从剧情圣经导入 {{ foreshadowLegacy.length }} 条</button>
          <button
            v-if="foreshadowKg.importable.length"
            class="btn sm ghost"
            :disabled="foreshadowImportingKg"
            :title="`知识图谱里有 ${foreshadowKg.importable.length} 个未填坑还没进台账；登记后生成时会作为未回收伏笔注入`"
            @click="importForeshadowsFromKg"
          >从知识图谱登记未填坑 {{ foreshadowKg.importable.length }} 条</button>
        </div>
      </header>
      <div v-if="foreshadowError" class="notice err">{{ foreshadowError }}</div>
      <div v-else-if="foreshadowNotice" class="notice ok">{{ foreshadowNotice }}</div>

      <!-- 节奏规划预览：应用前不写库。 -->
      <div v-if="foreshadowPlan" class="foreshadow-plan">
        <div class="foreshadow-plan-head">
          <strong>节奏规划</strong>
          <span class="faint">
            全书 {{ foreshadowPlan.total_chapters }} 章 ·
            {{ foreshadowPlan.entries.length }} 条未回收
          </span>
          <span style="flex: 1"></span>
          <button class="btn sm" :disabled="foreshadowPlanApplying" @click="applyForeshadowPlan">
            {{ foreshadowPlanApplying ? "应用中…" : "应用" }}
          </button>
          <button class="btn sm ghost" @click="foreshadowPlan = null">关闭</button>
        </div>
        <p v-if="foreshadowPlan.summary.issues.length" class="notice warn">
          {{ foreshadowPlan.summary.issues.join("；") }}
        </p>
        <div v-for="item in foreshadowPlan.entries" :key="item.id" class="foreshadow-plan-row">
          <span class="tag">{{ foreshadowTierLabel(item.tier) }}</span>
          <span class="foreshadow-plan-title">{{ item.title }}</span>
          <span class="faint">
            埋第 {{ item.plan.plant_chapter }} 章
            <template v-if="item.plan.reveal_layers.length > 1">
              · 揭晓
              {{ item.plan.reveal_layers.map((l) => `第${l.chapter}章`).join(" → ") }}
            </template>
            <template v-else>· 收第 {{ item.plan.payoff_chapter }} 章</template>
            <template v-if="item.plan.beats.length">
              · 升级 {{ item.plan.beats.map((b) => `第${b.chapter}章`).join(" / ") }}
            </template>
          </span>
          <span v-if="item.issues.length" class="foreshadow-plan-issue">
            {{ item.issues.join("；") }}
          </span>
        </div>
      </div>

      <!-- 回收建议：KG 里同名坑已回收，台账还标着未回收。 -->
      <div v-if="foreshadowKg.resolvable.length" class="foreshadow-kg-suggest">
        <p class="faint">知识图谱里这些坑已经回收，台账还标着「未回收」：</p>
        <div
          v-for="item in foreshadowKg.resolvable"
          :key="item.entry_id"
          class="foreshadow-kg-suggest-row"
        >
          <span class="foreshadow-kg-title" :title="item.title">{{ item.title }}</span>
          <button
            class="btn sm"
            :disabled="foreshadowBusy[item.entry_id]"
            @click="acceptKgResolution(item)"
          >标记已回收</button>
        </div>
      </div>

      <div class="foreshadow-table">
        <div class="foreshadow-row foreshadow-row-head">
          <span>伏笔</span>
          <span>级别</span>
          <span>状态</span>
          <span>埋设章</span>
          <span>计划回收</span>
          <span>实际回收</span>
          <span>依据 / 回收说明</span>
          <span></span>
        </div>
        <div v-for="entry in foreshadows" :key="entry.id" class="foreshadow-row">
          <input class="input" v-model="entry.title" maxlength="200" @change="saveForeshadow(entry)" />
          <select class="input" v-model="entry.tier" @change="saveForeshadow(entry)">
            <option v-for="tier in FORESHADOW_TIERS" :key="tier.value" :value="tier.value">
              {{ tier.label }}
            </option>
          </select>
          <select class="input" v-model="entry.status" @change="saveForeshadow(entry)">
            <option value="open">未回收</option>
            <option value="resolved">已回收</option>
            <option value="dropped">已放弃</option>
          </select>
          <input
            class="input"
            type="number"
            min="1"
            v-model.number="entry.planted_chapter"
            @change="saveForeshadow(entry)"
          />
          <input
            class="input"
            type="number"
            min="1"
            v-model.number="entry.planned_chapter"
            @change="saveForeshadow(entry)"
          />
          <input
            class="input"
            type="number"
            min="1"
            v-model.number="entry.resolved_chapter"
            @change="saveForeshadow(entry)"
          />
          <div class="foreshadow-notes">
            <input
              class="input"
              v-model="entry.evidence"
              maxlength="500"
              placeholder="依据 / 出处"
              @change="saveForeshadow(entry)"
            />
            <template v-if="entry.tier === 'main'">
              <textarea
                class="input"
                v-model="entry.truth"
                rows="2"
                placeholder="真相（仅作者可见；到达计划揭晓章才会进写作提示）"
                @change="saveForeshadow(entry)"
              ></textarea>
              <textarea
                class="input"
                v-model="entry.hints"
                rows="2"
                placeholder="暗示点（每行一条；平时写作只给这些细节，不给真相）"
                @change="saveForeshadow(entry)"
              ></textarea>
              <input
                class="input"
                type="number"
                min="1"
                max="9999"
                v-model.number="entry.total_chapters"
                placeholder="全书章数（如 120）"
                @change="saveForeshadow(entry)"
              />
              <input
                class="input"
                type="number"
                min="0"
                max="100"
                step="1"
                :value="ratioPercent(entry.reveal_ratio)"
                placeholder="揭晓起点（%，如 90）"
                @change="setRatioPercent(entry, 'reveal_ratio', $event)"
              />
              <input
                class="input"
                type="number"
                min="0"
                max="100"
                step="1"
                :value="ratioPercent(entry.reveal_span_ratio)"
                placeholder="揭晓跨度（%，如 10）"
                @change="setRatioPercent(entry, 'reveal_span_ratio', $event)"
              />
            </template>
            <input
              v-if="entry.status === 'resolved'"
              class="input"
              v-model="entry.resolution"
              maxlength="500"
              placeholder="怎么收的"
              @change="saveForeshadow(entry)"
            />
          </div>
          <button
            class="btn sm ghost"
            :disabled="foreshadowBusy[entry.id]"
            @click="removeForeshadow(entry)"
          >删除</button>
        </div>
        <p v-if="!foreshadowLoading && !foreshadows.length" class="faint">
          还没有伏笔。可以手动添加，或从剧情圣经导入旧伏笔。
        </p>
      </div>
    </section>

    <div v-if="bible" class="bible">
      <div class="card-title" style="font-size: var(--fs-md)">
        剧情圣经（已保存）
        <button class="btn ghost" style="font-size: var(--fs-xs)" @click="openBibleEditor">
          编辑（改动会留存版本）
        </button>
      </div>
      <div class="bible-row"><span class="k">梗概</span><span class="v prose">{{ bible.synopsis }}</span></div>
      <div class="bible-row"><span class="k">走向</span><span class="v prose">{{ bible.direction }}</span></div>
      <div class="bible-row">
        <span class="k">角色</span>
        <span class="v">
          <span
            v-for="(c, i) in bible.characters || []"
            :key="`${c.name || 'role'}-${i}`"
            class="tag accent"
          >
            {{ c.name }} · {{ c.role }}
            <button v-if="c.name" class="tag-rename" title="改名（只允许影响不大的改名）" @click="openRename(c.name)">
              改名
            </button>
            <button v-if="c.name" class="tag-rename" title="改境界（写入角色卡）" @click="openRealm(c.name)">
              境界
            </button>
            <button v-if="c.name" class="tag-rename" title="从剧情圣经删除" @click="openCharDelete(c.name)">
              删除
            </button>
          </span>
          <button class="btn ghost" style="font-size: var(--fs-xs)" @click="openCharAdd">
            ＋ 加角色
          </button>
          <span v-if="!bible.characters?.length" class="hint">
            清册为空：生成时会剔除所有旧图谱角色
          </span>
        </span>
      </div>
      <div class="bible-row" v-if="bible.relationships?.length">
        <span class="k">关系</span>
        <span class="v">
          <span v-for="(r, i) in bible.relationships" :key="i" class="tag info">{{ r.a }} ↔ {{ r.b }}：{{ r.relation }}</span>
        </span>
      </div>
      <div class="bible-row" v-if="bible.conflicts?.length">
        <span class="k">冲突</span>
        <span class="v"><span v-for="c in bible.conflicts" :key="c" class="tag warn">{{ c }}</span></span>
      </div>
      <div class="bible-row" v-if="bible.foreshadowing?.length && !foreshadows.length">
        <span class="k">伏笔</span>
        <span class="v">
          <span v-for="(f, i) in bible.foreshadowing" :key="i" class="tag">{{ bibleForeshadowLabel(f) }}</span>
          <span v-if="foreshadowLegacy.length" class="faint">（旧字段，可在上方台账导入）</span>
        </span>
      </div>
      <div v-if="bible.note" class="notice warn" style="margin-top: 12px">{{ bible.note }}</div>
      <div v-if="charEditReceipt" class="notice info" style="margin-top: 12px">
        {{ charEditReceipt }}
        <button class="btn ghost" style="font-size: var(--fs-xs)" @click="charEditReceipt = null">
          知道了
        </button>
      </div>
    </div>

    <!-- ===== plot_bible 编辑模态（kg-cascade-protocol）===== -->
    <div v-if="bibleEditOpen" class="bible-modal-mask" @click.self="bibleEditOpen = false">
      <div class="bible-modal">
        <div class="card-title">
          编辑剧情圣经
          <span class="hint">应用时才会保存版本并扫描与知识图谱的冲突</span>
        </div>
        <div class="row" style="margin-bottom: 8px">
          <input class="input" v-model="bibleEditNote" placeholder="备注（可选）：为什么改？" style="flex: 1" />
        </div>
        <textarea
          v-model="bibleEditText"
          class="input bible-textarea"
          rows="20"
          spellcheck="false"
          style="font-family: var(--font-mono); font-size: var(--fs-xs); width: 100%"
        />
        <div v-if="bibleEditErr" class="notice err" style="margin-top: 12px">{{ bibleEditErr }}</div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="bibleEditOpen = false">取消</button>
          <button class="btn" @click="loadBibleRevisions">查看历史 ({{ bibleRevisions.length }})</button>
          <button class="btn primary" :disabled="bibleEditBusy" @click="applyBibleEdit">
            {{ bibleEditBusy ? "应用中…" : "Apply" }}
          </button>
        </div>
      </div>
    </div>

    <!-- ===== 角色改名模态（影响面判定 + 回执）===== -->
    <div v-if="renameOpen" class="bible-modal-mask" @click.self="renameOpen = false">
      <div class="bible-modal" style="max-width: 560px">
        <div class="card-title">
          角色改名
          <span class="hint">旧名从未出现在正文，或只在最后一段且不超过 3 次</span>
        </div>
        <div class="bible-row">
          <span class="k">旧名</span>
          <span class="v"><strong>{{ renameOld }}</strong></span>
        </div>
        <input
          class="input"
          v-model="renameNew"
          placeholder="新名字"
          style="width: 100%; margin-top: 8px"
          @keyup.enter="submitRename"
        />
        <div v-if="renameErr" class="notice err" style="margin-top: 12px">{{ renameErr }}</div>
        <div
          v-if="renameResult"
          class="notice"
          :class="renameResult.ok ? 'info' : 'warn'"
          style="margin-top: 12px"
        >
          {{ renameResult.receipt }}
        </div>
        <ul
          v-if="renameResult && !renameResult.ok"
          class="hint"
          style="margin: 8px 0 0 18px; line-height: 1.7"
        >
          <li v-for="(a, i) in renameResult.alternatives" :key="i">{{ a }}</li>
        </ul>
        <div
          v-if="renameResult && !renameResult.ok && renameResult.scope.segments.length"
          class="faint"
          style="font-size: var(--fs-xs); margin-top: 8px"
        >
          命中段：第 {{ renameResult.scope.segments.join("、") }} 段，共
          {{ renameResult.scope.total }} 次（门槛 {{ renameResult.scope.threshold }} 次，且只能是最后一段）
        </div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="renameOpen = false">关闭</button>
          <button class="btn primary" :disabled="renameBusy || !renameNew.trim()" @click="submitRename">
            {{ renameBusy ? "判定中…" : "确认改名" }}
          </button>
        </div>
      </div>
    </div>

    <!-- ===== 新增角色模态 ===== -->
    <div v-if="charAddOpen" class="bible-modal-mask" @click.self="charAddOpen = false">
      <div class="bible-modal" style="max-width: 520px">
        <div class="card-title">
          新增角色
          <span class="hint">只接受会进提示词的字段</span>
        </div>
        <input
          class="input"
          v-model="charAddName"
          placeholder="角色名（必填）"
          style="width: 100%; margin-top: 8px"
          @keyup.enter="submitCharAdd"
        />
        <input
          class="input"
          v-model="charAddRole"
          placeholder="身份 / 角色定位（可选）"
          style="width: 100%; margin-top: 8px"
        />
        <input
          class="input"
          v-model="charAddMotivation"
          placeholder="动机（可选）"
          style="width: 100%; margin-top: 8px"
        />
        <textarea
          class="input"
          v-model="charAddBackground"
          rows="3"
          placeholder="背景（可选，会进系统提示词）"
          style="width: 100%; margin-top: 8px"
        />
        <div v-if="charAddErr" class="notice err" style="margin-top: 12px">{{ charAddErr }}</div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="charAddOpen = false">取消</button>
          <button class="btn primary" :disabled="charAddBusy || !charAddName.trim()" @click="submitCharAdd">
            {{ charAddBusy ? "添加中…" : "添加" }}
          </button>
        </div>
      </div>
    </div>

    <!-- ===== 改境界模态（写入角色卡）===== -->
    <div v-if="realmOpen" class="bible-modal-mask" @click.self="realmOpen = false">
      <div class="bible-modal" style="max-width: 480px">
        <div class="card-title">
          改境界
          <span class="hint">写入角色卡，生成时会注入系统提示词</span>
        </div>
        <div class="bible-row">
          <span class="k">角色</span>
          <span class="v"><strong>{{ realmName }}</strong></span>
        </div>
        <input
          class="input"
          v-model="realmValue"
          list="realm-options"
          placeholder="境界名"
          style="width: 100%; margin-top: 8px"
          @keyup.enter="submitRealm"
        />
        <datalist id="realm-options">
          <option v-for="r in realmOptions" :key="r" :value="r" />
        </datalist>
        <div v-if="!realmOptions.length" class="faint" style="font-size: var(--fs-xs); margin-top: 8px">
          项目还没有配置境界阶梯，这个名字不会被校验是否在阶梯里。
        </div>
        <div v-if="realmErr" class="notice err" style="margin-top: 12px">{{ realmErr }}</div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="realmOpen = false">取消</button>
          <button class="btn primary" :disabled="realmBusy || !realmValue.trim()" @click="submitRealm">
            {{ realmBusy ? "写入中…" : "确认修改" }}
          </button>
        </div>
      </div>
    </div>

    <!-- ===== 删除角色模态 ===== -->
    <div v-if="delOpen" class="bible-modal-mask" @click.self="delOpen = false">
      <div class="bible-modal" style="max-width: 480px">
        <div class="card-title">删除角色</div>
        <p>
          确定从剧情圣经里删除 <strong>{{ delName }}</strong>？
        </p>
        <p class="hint" style="line-height: 1.7">
          同时会移除以该角色为端点的关系。若这是最后一个角色，清册会变成空数组
          —— 生成时会剔除所有旧图谱角色，删掉的人不会再回流。
          已生成正文不会被改写。
        </p>
        <div v-if="delErr" class="notice err" style="margin-top: 12px">{{ delErr }}</div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="delOpen = false">取消</button>
          <button class="btn primary" :disabled="delBusy" @click="submitCharDelete">
            {{ delBusy ? "删除中…" : "确认删除" }}
          </button>
        </div>
      </div>
    </div>

    <!-- ===== revision 历史侧栏 ===== -->
    <div v-if="bibleRevisionsOpen" class="bible-modal-mask" @click.self="bibleRevisionsOpen = false">
      <div class="bible-modal" style="max-width: 600px">
        <div class="card-title">
          剧情圣经修改历史
          <span class="hint">新→旧，最多 20 条</span>
        </div>
        <div v-if="!bibleRevisions.length" class="empty">还没有修改记录（首次应用后会出现）</div>
        <div v-else class="list">
          <div v-for="r in bibleRevisions" :key="r.revision_no" class="list-item">
            <div style="flex: 1">
              <div class="row tight">
                <span class="tag mono">第 {{ r.revision_no }} 版</span>
                <span v-if="r.conflicts_count > 0" class="tag warn">
                  {{ r.conflicts_count }} 处冲突
                </span>
                <span class="faint mono" style="font-size: var(--fs-xs)">
                  {{ fmtDateTime(r.created_at) }}
                </span>
              </div>
              <div v-if="r.note" class="faint" style="font-size: var(--fs-xs); margin-top: 2px">
                {{ r.note }}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- ===== apply 后冲突 toast（一次性）===== -->
    <div v-if="bibleEditResult" class="bible-toast" @click.self="dismissBibleResult">
      <div class="bible-toast-card">
        <div class="card-title">
          剧情圣经已应用（第 {{ bibleEditResult.revision_no }} 版）
          <button class="btn ghost" style="font-size: var(--fs-xs)" @click="dismissBibleResult">关闭</button>
        </div>
        <div class="row tight" style="margin-bottom: 8px">
          <span class="tag">+{{ bibleEditResult.diff_added }} 新增</span>
          <span class="tag">~{{ bibleEditResult.diff_changed }} 修改</span>
          <span class="tag warn" v-if="bibleEditResult.diff_removed > 0">-{{ bibleEditResult.diff_removed }} 删除</span>
        </div>
        <div v-if="bibleEditResult.warnings.length" class="notice warn" style="margin-bottom: var(--gap)">
          <strong>{{ bibleEditResult.warnings.length }} 个键不会被生成使用</strong>——已保存，但模型看不到：
          <ul style="margin: 6px 0 0 18px">
            <li v-for="(w, i) in bibleEditResult.warnings" :key="i">
              <code>{{ biblePathLabel(w.path) }}</code>：{{ w.message }}
            </li>
          </ul>
        </div>
        <div v-if="bibleEditResult.conflicts.length === 0" class="notice ok">
          无知识图谱冲突。下次生成会注入新圣经。
        </div>
        <div v-else>
          <div class="notice warn" style="margin-bottom: var(--gap)">
            <strong>{{ bibleEditResult.conflicts.length }} 条知识图谱冲突</strong>——下面列出。
            圣经改动已应用，知识图谱里的旧事实不会被自动改（已写段是历史）。
            可以
            <button
              class="link-btn"
              @click="askAssistant(`圣经改动后有 ${bibleEditResult.conflicts.length} 条知识图谱冲突，帮我看看哪些需要豁免。`)"
            >让助手处理</button>，
            或去 <router-link :to="`/projects/${projectId}/kg`">知识图谱</router-link> 逐条查看。
          </div>
          <div class="list">
            <div
              v-for="(c, i) in bibleEditResult.conflicts"
              :key="i"
              class="list-item"
              style="align-items: flex-start"
            >
              <span class="tag warn" style="margin-top: 2px">{{ bibleConflictKindLabel(c.kind) }}</span>
              <div style="flex: 1; font-size: var(--fs-sm)">
                <strong>{{ c.kg_key }}</strong>
                <div class="faint">
                  知识图谱现状: <span style="color: var(--fg-muted)">{{ c.kg_value }}</span>
                </div>
                <div class="faint">
                  圣经新声明: <span style="color: var(--accent-ink)">{{ c.bible_value }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="row" style="margin-top: var(--gap)">
      <button class="btn ghost" @click="goStep(4)">← 上一步</button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 步骤 6：生成控制台 ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen && step === 6" class="generation-console">
    <div class="generation-heading">
      <div><h2>生成与校样</h2></div>
      <span class="faint">{{ generations.length }} 段已归档</span>
    </div>

    <!-- 写作执行看板：进度 + 风险，一屏看完再决定要不要开下一段。
         数据全部复用本页已加载项，不额外请求。 -->
    <section class="writing-board" aria-label="写作执行看板">
      <div class="writing-board-metrics">
        <div class="writing-kpi">
          <span class="k">正文进度</span>
          <strong>{{ writingBoard.segments }} 段</strong>
          <span class="faint">下一段：第 {{ writingBoard.nextSegment }} 段</span>
        </div>
        <div class="writing-kpi">
          <span class="k">未回收伏笔</span>
          <strong>{{ writingBoard.openForeshadows }} 条</strong>
          <span class="faint">
            知识图谱待登记 {{ writingBoard.kgImportable }}<template v-if="writingBoard.kgResolvable"> · 回收建议 {{ writingBoard.kgResolvable }}</template>
          </span>
        </div>
        <div class="writing-kpi">
          <span class="k">设定卡</span>
          <strong>{{ writingBoard.cardsEnabled }} / {{ writingBoard.cardsTotal }}</strong>
          <span class="faint">启用 / 总数</span>
        </div>
        <div class="writing-kpi">
          <span class="k">文风档案</span>
          <strong>{{ writingBoard.styleText }}</strong>
          <span class="faint">{{ writingBoard.distillText || "生成时注入系统提示" }}</span>
        </div>
      </div>
      <div class="writing-board-risks">
        <p class="writing-board-risk-head">
          待处理
          <span v-if="writingRisks.length" class="tag accent">{{ writingRisks.length }}</span>
          <span v-else class="tag">0</span>
        </p>
        <ul v-if="writingRisks.length">
          <li
            v-for="(risk, index) in writingRisks"
            :key="index"
            :class="risk.severity === 'err' ? 'err' : 'warn'"
          >{{ risk.text }}</li>
        </ul>
        <p v-else class="faint">没有风险。</p>
        <p class="writing-board-next">{{ writingNextStep }}</p>
      </div>
    </section>

    <!-- 设定卡：作者亲手维护的人物/场景/道具，改动直接进入下一次生成。
         三类各一组折叠，组内每张卡再折叠——卡片字段较多，不折叠会淹没控制台。 -->
    <section class="story-cards-panel" aria-labelledby="story-cards-title">
      <header class="story-cards-head">
        <div>
          <h3 id="story-cards-title">设定卡</h3>
          <p class="story-cards-hint">
            人物、势力、场景、道具、规则等设定会注入下一次生成；保存后立即生效，停用的卡片不参与生成。
            角色卡保存或重新生成后会自动同步映射字段，你手改过的字段不会被覆盖。
          </p>
        </div>
        <div class="story-cards-summary">
          <span class="tag accent">启用 {{ enabledStoryCardCount }} / {{ storyCards.length }}</span>
          <span v-if="storyCardsLoading || storyCardsSyncing" class="faint">
            {{ storyCardsSyncing ? "同步中…" : "加载中…" }}
          </span>
          <button
            class="btn sm ghost"
            :disabled="storyCardsLoading || storyCardsSyncing"
            @click="syncStoryCards(true)"
          >同步已有设定</button>
        </div>
      </header>
      <div v-if="storyCardsError" class="notice err">{{ storyCardsError }}</div>
      <div v-else-if="storyCardsNotice" class="notice ok">{{ storyCardsNotice }}</div>

      <details
        v-for="group in storyCardGroups"
        :key="group.kind"
        class="card-group"
        :open="storyCardGroupOpen[group.kind] ?? false"
        @toggle="onStoryCardGroupToggle(group.kind, $event)"
      >
        <summary class="card-group-head">
          <span class="card-group-title">{{ group.label }}</span>
          <span class="card-group-count">{{ group.cards.length }}</span>
        </summary>
        <div class="card-group-body">
          <p v-if="!group.cards.length" class="story-cards-empty">还没有{{ group.label }}。</p>
          <details
            v-for="card in group.cards"
            :key="card.id"
            class="story-card"
            :class="{ disabled: !card.enabled }"
            :open="storyCardOpen[card.id] ?? false"
            @toggle="onStoryCardToggle(card, $event)"
          >
            <summary class="story-card-head">
              <span class="story-card-title">{{ card.title || "未命名" }}</span>
              <span v-if="!card.enabled" class="tag">已停用</span>
            </summary>
            <div class="story-card-body">
              <label class="story-card-enable">
                <input type="checkbox" v-model="card.enabled" @change="toggleStoryCard(card)" />
                启用（参与下一次生成）
              </label>
              <p v-if="storyCardSummary(card)" class="story-card-summary">
                {{ storyCardSummary(card) }}
              </p>
              <p v-else class="faint">还没有填写字段。</p>
              <div class="story-card-actions">
                <router-link v-if="card.kind==='character' && card.enabled" class="btn sm"
                  :to="{path:'/projects/'+projectId+'/theatre',query:{card:'card:'+card.id}}">邀入剧场</router-link>
                <button class="btn sm" @click="openStoryCardEditor(card)">编辑这张卡</button>
                <button class="btn sm ghost" @click="removeStoryCard(card)">删除这张卡</button>
              </div>
            </div>
          </details>
          <button
            class="btn sm ghost"
            :disabled="storyCardAdding[group.kind]"
            @click="addStoryCard(group.kind)"
          >{{ storyCardAdding[group.kind] ? "新增中…" : `+ 新增${group.label}` }}</button>
        </div>
      </details>
    </section>

    <!-- 设定卡编辑：居中模态卡片，保存后自动关闭。 -->
    <div v-if="storyCardEditing" class="bible-modal-mask" @click.self="closeStoryCardEditor">
      <div
        ref="storyCardModalEl"
        class="bible-modal story-card-edit-modal"
        role="dialog"
        aria-modal="true"
        :style="storyCardModalStyle"
      >
        <div class="card-title">
          编辑{{ storyCardGroupLabel(storyCardEditing.kind) }}
          <span class="hint">{{ storyCardEditing.title || "未命名" }}</span>
        </div>

        <label class="story-card-enable">
          <input type="checkbox" v-model="storyCardDraft.enabled" />
          启用（参与下一次生成）
        </label>
        <label class="field card-field" style="margin-top: 10px">
          <span>名称</span>
          <input class="input" v-model="storyCardDraft.title" maxlength="80" />
        </label>

        <!-- 引用：从另一张卡复制字段内容。一次性复制，不与来源同步。 -->
        <div class="card-ref">
          <button
            v-if="refPanelCardId !== storyCardEditing.id"
            class="btn sm ghost"
            :disabled="storyCards.length < 2"
            @click="openCardRef(storyCardEditing)"
          >引用其他卡片…</button>
          <div v-else class="card-ref-panel">
            <p class="card-ref-hint">
              从其他卡片复制一个字段的内容。复制后两张卡各自独立，修改来源不会影响本卡。
            </p>
            <div class="card-ref-grid">
              <label class="field">
                <span>来源卡片</span>
                <select class="input" v-model.number="refSourceCardId" @change="onRefSourceChange">
                  <option :value="null">选择卡片…</option>
                  <option v-for="src in refSourceCards" :key="src.id" :value="src.id">
                    {{ storyCardGroupLabel(src.kind) }} · {{ src.title || "未命名" }}{{ src.enabled ? "" : "（已停用）" }}
                  </option>
                </select>
              </label>
              <label class="field">
                <span>来源字段</span>
                <select class="input" v-model="refSourceFieldKey">
                  <option value="">选择字段…</option>
                  <option v-for="item in refSourceFields" :key="item.key" :value="item.key">
                    {{ item.label }}
                  </option>
                </select>
              </label>
              <label class="field">
                <span>写入本卡字段</span>
                <select class="input" v-model="refTargetFieldKey">
                  <option v-for="item in refTargetFields" :key="item.key" :value="item.key">
                    {{ item.label }}
                  </option>
                </select>
              </label>
            </div>
            <div class="card-ref-preview">
              <span class="faint">内容预览</span>
              <p>{{ refPreview || "这个字段还是空的" }}</p>
            </div>
            <div class="card-ref-actions">
              <button class="btn sm" :disabled="!canApplyRef" @click="applyCardRef()">
                复制到此字段
              </button>
              <button class="btn sm ghost" @click="closeCardRef">取消</button>
            </div>
          </div>
        </div>

        <!-- 自定义卡：字段名由用户自拟；固定类型按后端 FIELD_SCHEMA 渲染。 -->
        <template v-if="storyCardEditing.kind === 'custom'">
          <div class="custom-field-list">
            <div
              v-for="(row, rowIndex) in storyCardDraft.rows"
              :key="rowIndex"
              class="custom-field-row"
            >
              <input
                class="input custom-field-name"
                v-model="row.name"
                maxlength="30"
                placeholder="字段名，如：种族"
              />
              <textarea class="input" rows="2" maxlength="1000" placeholder="内容" v-model="row.value" />
              <button class="btn sm ghost" @click="removeStoryCardDraftRow(rowIndex)">移除</button>
            </div>
          </div>
          <button class="btn sm ghost" @click="addStoryCardDraftRow">+ 添加字段</button>
        </template>
        <div v-else class="card-field-grid">
          <label
            v-for="spec in fieldSpecsFor(storyCardEditing.kind)"
            :key="spec.key"
            class="field card-field"
            :class="{ wide: spec.multiline }"
          >
            <span>{{ spec.label }}</span>
            <textarea
              v-if="spec.multiline"
              class="input"
              rows="2"
              :maxlength="spec.max_chars || 1000"
              :placeholder="spec.hint || ''"
              v-model="storyCardDraft.fields[spec.key]"
            />
            <input
              v-else
              class="input"
              :maxlength="spec.max_chars || 200"
              :placeholder="spec.hint || ''"
              v-model="storyCardDraft.fields[spec.key]"
            />
          </label>
        </div>

        <div v-if="storyCardEditError" class="notice err" style="margin-top: 12px">
          {{ storyCardEditError }}
        </div>
        <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
          <button class="btn ghost" @click="closeStoryCardEditor">取消</button>
          <button class="btn primary" :disabled="storyCardEditBusy" @click="saveStoryCardDraft">
            {{ storyCardEditBusy ? "保存中…" : "保存" }}
          </button>
        </div>
        <span
          class="modal-resize-handle"
          title="拖动调整大小"
          @pointerdown="startStoryCardResize"
        />
      </div>
    </div>

    <div class="production-grid">
      <div class="production-controls">
        <span class="lbl">生成设置</span>
        <div class="generation-fields">
          <div class="field">
            <label for="generation-length">单段字数</label>
            <input id="generation-length" class="input" type="number" min="500" step="500" v-model.number="generationLength" />
          </div>
          <div class="field">
            <label for="chapters-per-gen">生成段数</label>
            <select id="chapters-per-gen" class="input" v-model.number="chaptersPerGen">
              <option :value="1">1 段</option>
              <option :value="2">2 段</option>
              <option :value="3">3 段</option>
              <option :value="5">5 段</option>
            </select>
          </div>
          <div class="field">
            <label for="foreshadow-mode">伏笔节奏</label>
            <select
              id="foreshadow-mode"
              class="input"
              v-model="foreshadowMode"
              :disabled="streaming"
              @change="saveForeshadowMode"
            >
              <option value="auto">AI 自动</option>
              <option value="manual">按我的节奏</option>
              <option value="off">不需要</option>
            </select>
          </div>
        </div>
        <div class="field reference-field">
          <label>本段参考语料</label>
          <div class="ref-summary">
            <span v-if="!selectedRefs.length" class="tag">自由生成（无参考）</span>
            <span v-for="nid in selectedRefs" :key="nid" class="tag accent">
              {{ novels.find((x) => x.id === nid)?.title || "未命名语料" }}
            </span>
          </div>
        </div>
        <div class="generation-actions">
          <button class="btn primary" :disabled="streaming || authorRunning" @click="runGenerate">
            {{ streaming ? "正在续写" : `生成 ${chaptersPerGen} 段` }}
          </button>
          <button
            class="btn"
            :disabled="streaming || authorRunning"
            @click="runAuthorAgent"
          >
            {{ authorRunning ? authorStage || "作者编排中…" : "一键成章（含终审）" }}
          </button>
          <button class="btn" :disabled="!generations.length" @click="runExport">导出 txt</button>
          <button class="btn" :disabled="!generations.length" @click="openExportPanel">导出成品…</button>
        </div>
        <div v-if="authorResult" class="author-run-result">
          <div class="author-run-line">
            大纲：{{ authorResult.outline?.status || "—" }}
            <span v-if="authorResult.outline?.chapters">
              · {{ authorResult.outline.chapters }} 章
            </span>
            ｜ 写手：{{ authorResult.writer?.chars ?? 0 }} 字
            ｜ 终审：{{ authorResult.assistant?.status || "—" }}
            <span v-if="authorResult.assistant">
              （{{ authorResult.assistant.score }} 分）
            </span>
            <span v-if="authorResult.body_repair">
              ｜ 自动返修：{{
                authorResult.body_repair.ok
                  ? authorResult.body_repair.changed
                    ? "已改写并重审"
                    : "无需改动"
                  : "失败（" + (authorResult.body_repair.error || "未知原因") + "）"
              }}
            </span>
          </div>
          <ul
            v-if="(authorResult.assistant?.issues || []).length"
            class="author-run-issues"
          >
            <li
              v-for="(issue, idx) in authorResult.assistant?.issues || []"
              :key="idx"
              :class="issue.severity"
            >
              [{{ issue.code }}] {{ issue.message }}
            </li>
          </ul>
        </div>
        <div v-if="reviewHistory.length" class="author-run-result">
          <div class="author-run-line">最近终审记录</div>
          <ul class="author-run-issues">
            <li
              v-for="item in reviewHistory"
              :key="item.id"
              :class="item.verdict === 'pass' ? 'ok' : 'error'"
            >
              {{ item.chapter_range || `段${item.segment_no ?? "?"}` }} ·
              {{ item.verdict === "pass" ? "通过" : "未通过" }}（{{ item.score }} 分）
              <span v-if="item.issues.length">
                ：{{ item.issues.map((i) => i.message).join("；") }}
              </span>
            </li>
          </ul>
        </div>
        <button class="btn ghost back-step" @click="goStep(5)">返回剧情构思</button>
        <div v-if="genKgMsg" :class="['notice', genKgLevel || 'info']" class="generation-notice">{{ genKgMsg }}</div>
      </div>

      <section class="manuscript-stage" :class="{ streaming }" aria-labelledby="proof-title">
        <header class="proof-head">
          <div>
            <h3 id="proof-title">{{ previewTitle }}</h3>
          </div>
          <div class="proof-tools">
            <span class="proof-count">{{ previewText.length }} 字</span>
            <button v-if="previewText" class="btn sm" @click="expandLive = !expandLive">
              {{ expandLive ? "收起校样" : "展开全文" }}
            </button>
          </div>
        </header>
        <div v-if="streaming" class="proof-status" role="status">
          <span class="proof-status-dot" aria-hidden="true" />
          正在接收第 {{ Math.min(batchCount + 1, chaptersPerGen) }} / {{ chaptersPerGen }} 段，已写入 {{ streamedText.length }} 字
        </div>
        <div
          v-if="previewText"
          ref="liveBox"
          class="prose live-box proof-text"
          :class="{ expanded: expandLive }"
        >{{ previewText }}</div>
        <div v-else class="proof-empty">
          <strong>尚无正文校样</strong>
          <p>生成第一段后，正文会在这里按阅读版式呈现。</p>
          <button class="btn sm" :disabled="streaming" @click="runGenerate">生成第一段</button>
        </div>
        <footer v-if="previewText" class="proof-foot">
          <span>当前项目正文</span>
          <span>{{ expandLive ? "完整校样" : "滚动阅读" }}</span>
        </footer>
      </section>
    </div>

    <!-- 生成 / 重生成的质量回执：后端早就下发了，这里才第一次露面。
         三种信号各占一条、各自分级，不合并——「已替你改过」和「该你决定了」
         是两件事，压成一句用户只会忽略。
         放在这里而不是塞进正文卡片：它是**动作的结果**，要紧挨着触发它的那排按钮；
         丢到段落列表里则要滚很远才看得见，等于没说。 -->
    <div v-if="genQuality.length" class="list quality-list">
      <div
        v-for="q in genQuality"
        :key="q.key"
        class="notice quality-item"
        :class="q.level"
      >
        <div class="quality-head">
          <b class="quality-title">{{ q.title }}</b>
          <span v-for="f in q.facts" :key="f" class="quality-fact mono">{{ f }}</span>
        </div>
        <div class="quality-body">{{ q.body }}</div>
        <details v-if="q.ackItems?.length" class="quality-detail">
          <summary>{{ q.detailLabel }}（{{ q.ackItems.length }}）</summary>
          <ul>
            <li
              v-for="item in q.ackItems"
              :key="item.key"
              class="ack-row"
              :class="{ acked: item.acknowledged }"
            >
              <span class="ack-text mono">{{ item.text }}</span>
              <button
                type="button"
                class="link-btn ack-btn"
                @click="toggleCoherenceAck(item)"
              >
                {{ item.acknowledged ? "撤销确认" : "确认无误" }}
              </button>
            </li>
          </ul>
        </details>
        <details v-else-if="q.details.length" class="quality-detail">
          <summary>{{ q.detailLabel }}（{{ q.details.length }}）</summary>
          <ul>
            <li v-for="d in q.details" :key="d" class="mono">{{ d }}</li>
          </ul>
        </details>
      </div>
    </div>

    <!-- 章纲回执（S4）：这次提示词实际收到了哪一章的章纲、哪些章没有、
         哪些检查压根没跑。缺纲只提示不阻断——与 /projects/:id/outline 同口径。 -->
    <div v-if="genOutlineNotices.length" class="list quality-list">
      <div
        v-for="item in genOutlineNotices"
        :key="item.key"
        class="notice quality-item"
        :class="outlineLevel(item.notice)"
      >
        <div class="quality-head">
          <b class="quality-title">
            章纲回执 · 第 {{ item.notice.from_chapter }}–{{ item.notice.to_chapter }} 章
          </b>
          <span class="tag" :class="item.notice.prompt_has_outline ? 'ok' : 'warn'">
            {{ item.notice.prompt_has_outline ? "章纲已注入" : "提示词缺章纲" }}
          </span>
          <span
            v-for="c in item.notice.chapters"
            :key="c.chapter"
            class="tag"
            :class="outlineTagClass(c)"
          >
            第 {{ c.chapter }} 章 · {{ outlineTagLabel(c) }}
          </span>
        </div>
        <div class="quality-body">{{ item.notice.note }}</div>
        <div v-if="item.notice.missing_chapters.length" class="quality-body">
          无章纲：第 {{ item.notice.missing_chapters.join("、") }} 章；本次生成未被阻断（只提示）。
        </div>
        <details class="quality-detail" open>
          <summary>
            校验回执（{{ item.notice.validation.errors.length }} 错 /
            {{ item.notice.validation.warnings.length }} 告警）
          </summary>
          <ul>
            <li
              v-for="(issue, index) in item.notice.validation.errors"
              :key="`outline-err-${index}`"
            >
              错误：{{ issue.message }}
              <template v-if="outlineIssueExtra(issue)">（{{ outlineIssueExtra(issue) }}）</template>
            </li>
            <li
              v-for="(issue, index) in item.notice.validation.warnings"
              :key="`outline-warn-${index}`"
            >
              提醒：{{ issue.message }}
              <template v-if="outlineIssueExtra(issue)">（{{ outlineIssueExtra(issue) }}）</template>
            </li>
            <li v-if="!item.notice.validation.errors.length && !item.notice.validation.warnings.length">
              无错误、无告警。
            </li>
          </ul>
        </details>
        <p v-if="item.notice.validation.skipped_checks.length" class="quality-body">
          被跳过的检查：{{ item.notice.validation.skipped_checks.join("；") }}
        </p>
        <p v-else class="quality-body">
          检查项：{{ item.notice.validation.checks.length }} 项均实际执行。
        </p>
      </div>
    </div>

    <!-- 结构检查回执：beat / premature / gender 三项各自的状态与原因。
         跳过项直接显示后端 reason.message；前端不写死「段模式不跑」，
         否则检查真跑起来时界面会留下一条新的假状态。 -->
    <div v-if="genStructureNotices.length" class="list quality-list">
      <div
        v-for="item in genStructureNotices"
        :key="item.key"
        class="notice quality-item"
        :class="structureLevel(item)"
      >
        <div class="quality-head">
          <b class="quality-title">结构检查 · 第 {{ item.segment_no }} 段</b>
          <span
            v-for="row in item.rows"
            :key="`tag-${row.key}`"
            class="tag"
            :class="row.tone === 'ok' ? 'ok' : row.tone === 'warn' ? 'warn' : 'info'"
          >
            {{ row.label }} · {{ row.statusLabel }}
          </span>
        </div>
        <div
          v-for="row in item.rows"
          :key="`body-${row.key}`"
          class="quality-body"
        >
          <b>{{ row.label }}</b>：{{ row.text }}
        </div>
      </div>
    </div>

    <!-- ---------- 前情预检：真正下发的那份前情长什么样 ---------- -->
    <div class="prior" :class="priorHealth">
      <div class="prior-head">
        <button class="prior-toggle" :aria-expanded="priorOpen" @click="togglePrior">
          <span class="caret" :class="{ open: priorOpen }">▸</span>
          <span class="prior-title">前情注入预检</span>

          <template v-if="plan">
            <span class="prior-stat mono">
              {{ plan.prior_report.chars.toLocaleString() }} /
              {{ plan.prior_report.budget_chars.toLocaleString() }} 字
            </span>
            <span v-if="plan.prior_report.n_segments" class="prior-stat mono faint">
              覆盖 1–{{ plan.prior_report.n_segments }}
            </span>
            <span class="tag" :class="priorHealth">
              {{
                priorHealth === "ok"
                  ? "完整"
                  : priorHealth === "warn"
                    ? `${priorIssues.length} 处提醒`
                    : `${priorIssues.length} 处问题`
              }}
            </span>
          </template>
          <span v-else-if="priorLoading" class="prior-stat prior-wait">
            <span class="spinner" aria-hidden="true" />{{ priorWaitText }}
          </span>
          <span v-else-if="priorErr" class="prior-stat prior-err">读取失败</span>
          <span v-else class="prior-stat faint">点开看看这次到底喂了什么给模型</span>
        </button>
        <button class="prior-refresh" :disabled="priorLoading" @click="loadPlan">
          {{ priorLoading ? "读取中…" : priorErr ? "重试" : "刷新" }}
        </button>
      </div>

      <div v-if="priorOpen" class="prior-body">
        <div v-if="priorErr" class="notice err prior-error">
          <span>{{ priorErr }}</span>
          <button class="btn sm" :disabled="priorLoading" @click="loadPlan">重试</button>
        </div>

        <!-- 首次读取：说明这一步在干什么 + 骨架占位，而不是留一片空白 -->
        <div v-else-if="priorLoading && !plan" class="prior-loading" role="status">
          <span class="spinner" aria-hidden="true" />
          <div class="prior-loading-text">
            <b>正在组装这次要注入的前情</b>
            <p class="faint">要读全部段落摘要并按层压缩，通常十几秒。</p>
          </div>
          <div class="skeleton-lines" aria-hidden="true">
            <span style="width: 92%" />
            <span style="width: 78%" />
            <span style="width: 86%" />
          </div>
        </div>

        <template v-else-if="plan">
          <!-- 问题清单：有洞/退化/超预算/丢卷，全部摆明 -->
          <div v-for="(iss, i) in priorIssues" :key="i" class="notice" :class="iss.severity">
            {{ iss.text }}
          </div>
          <div v-if="!priorIssues.length" class="notice ok">
            前情覆盖 1–{{ plan.prior_report.n_segments }} 无洞，分层与预算都正常。
          </div>

          <!-- 预算条：按层堆叠，谁占了多少一眼可见 -->
          <div class="bar-wrap">
            <div class="bar" :class="{ over: plan.prior_report.over_budget }">
              <span
                v-for="s in priorBar.segs"
                :key="s.layer"
                class="bar-seg"
                :class="'l-' + s.layer"
                :style="{ width: s.pctOfBudget + '%' }"
                :title="`${LAYER_META[s.layer].name}：${s.chars} 字（占预算 ${s.pctOfBudget.toFixed(0)}%）`"
              ></span>
              <span
                class="bar-rest"
                :style="{ width: Math.max(0, 100 - priorBar.usedPct) + '%' }"
              ></span>
            </div>
            <div class="bar-legend">
              <span v-for="s in priorBar.segs" :key="s.layer" class="lg">
                <i class="swatch" :class="'l-' + s.layer"></i>
                {{ LAYER_META[s.layer].name }}
                <b class="mono">{{ s.chars }}</b> 字
              </span>
              <span class="lg faint">
                <i class="swatch"></i>未用预算
                <b class="mono">{{ Math.max(0, plan.prior_report.budget_chars - plan.prior_report.chars) }}</b> 字
              </span>
              <span v-if="plan.prior_report.over_budget" class="lg over-mark">
                超出 <b class="mono">{{ plan.prior_report.chars - plan.prior_report.budget_chars }}</b> 字
              </span>
            </div>
          </div>

          <!-- 分层构成表 -->
          <table class="prior-table">
            <thead>
              <tr>
                <th>层</th>
                <th>条数</th>
                <th>覆盖段</th>
                <th>字数</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="layer in ['spine', 'volume', 'recent', 'other'] as PriorLayer[]" :key="layer">
                <template v-if="priorGroups[layer].length">
                  <td>
                    <span class="layer-dot" :class="'l-' + layer"></span>
                    <strong>{{ LAYER_META[layer].name }}</strong>
                  </td>
                  <td class="mono">{{ priorGroups[layer].length }}</td>
                  <td class="mono">
                    {{ priorGroups[layer].map((p) => fmtRange(p.range)).join(" · ") }}
                  </td>
                  <td class="mono">{{ priorGroups[layer].reduce((a, p) => a + p.chars + 1, 0) }}</td>
                  <td class="faint" style="font-size: var(--fs-xs)">{{ LAYER_META[layer].desc }}</td>
                </template>
              </tr>
            </tbody>
          </table>

          <!-- 其它约束层（步骤 1 的账本产物，也在同一个 prompt 里） -->
          <div class="prior-chips">
            <span class="faint" style="font-size: var(--fs-xs)">同时注入的约束</span>
            <span class="tag" :class="plan.constraints.characters.length ? 'accent' : ''">
              锁定角色 {{ plan.constraints.characters.length }}
            </span>
            <span class="tag" :class="plan.constraints.plotholes.length ? 'warn' : ''">
              待填坑 {{ plan.constraints.plotholes.length }}
            </span>
            <span class="tag info">参考语料片段 {{ plan.rag_context.length }}</span>
            <span v-if="plan.constraints.characters.length" class="faint" style="font-size: var(--fs-xs)">
              {{ plan.constraints.characters.join("、") }}
            </span>
          </div>

          <!-- 独立算子：前端自己从渲染文本重算覆盖，跟系统自报互证 -->
          <div v-if="coverageProof" class="proof">
            <span class="faint" style="font-size: var(--fs-xs); font-weight: 700">覆盖自证（本地独立重算，不是转述系统结果）</span>
            <div class="proof-line">
              <span class="tag" :class="coverageProof.holes.length ? 'err' : 'ok'">
                {{ coverageProof.holes.length ? `有洞 ${coverageProof.holes.length} 段` : "1–" + coverageProof.n + " 无洞" }}
              </span>
              <span class="tag" :class="coverageProof.agrees ? 'ok' : 'err'">
                {{ coverageProof.agrees ? "与系统自报一致" : "与系统自报不一致" }}
              </span>
              <span class="tag" :class="coverageProof.overlapTooDeep.length ? 'err' : 'info'">
                重叠 {{ coverageProof.overlap.length }} 段
                {{ coverageProof.overlap.length ? `（段 ${coverageProof.overlap[0]}–${coverageProof.overlap[coverageProof.overlap.length - 1]}，有意衔接）` : "" }}
              </span>
            </div>
          </div>

          <!-- 文风档案：系统提示里那份「照着数字写」的内容从哪来、可不可信 -->
          <div class="style-block">
            <span class="faint" style="font-size: var(--fs-xs); font-weight: 700">
              文风档案（从参考语料实测，整轮固定注入系统提示）
            </span>
            <template v-if="styleDigest">
              <div class="proof-line">
                <span class="tag" :class="styleDigest.sp.cleaned ? 'ok' : 'warn'">
                  {{ styleDigest.cleanedLine }}
                </span>
                <span class="tag info">粒度 {{ styleDigest.sp.unit_chars }} 字</span>
                <span class="tag info">{{ styleDigest.scale }}</span>
                <span
                  v-if="styleDigest.sp.holdout_p90 != null"
                  class="tag info"
                  title="参考语料里人写的留出样本到档案的距离上限（第 90 百分位）。生成段报的百分位以它为参照，不是随手定的门槛。"
                >
                  人写样本偏离上限 {{ styleDigest.sp.holdout_p90.toFixed(3) }}
                </span>
              </div>
              <div
                v-for="m in styleDigest.sp.marks || []"
                :key="m.text"
                class="notice"
                :class="styleDigest.sp.cleaned ? 'warn' : 'err'"
              >
                《{{ m.novel }}》检出注入串「{{ m.text }}」<b class="mono">{{ m.count }}</b> 处
                （句尾比 <b class="mono">{{ m.final_ratio.toFixed(3) }}</b>，
                实际剔除 <b class="mono">{{ m.final }}</b> 处）{{
                  styleDigest.sp.cleaned ? "——已在拟合前剔除。" : "——未剔除，下方数字已被污染。"
                }}
                <span v-if="m.samples?.length" class="faint mono style-sample">{{ m.samples[0] }}</span>
              </div>
              <pre class="style-text mono">{{ styleDigest.sp.text }}</pre>
            </template>
            <div v-else class="notice" :class="plan.style_profile?.reason?.includes('自由生成') ? '' : 'warn'">
              {{ plan.style_profile?.reason || "未取到文风档案。" }}
            </div>
          </div>

          <!-- 硬冲突规则：哪几条**当前真的会响**。
               不摆出来，用户会把「没告警」读成「都检查过了」，而实际有规则是默认沉默的。 -->
          <div v-if="plan.sentinel" class="style-block">
            <span class="faint" style="font-size: var(--fs-xs); font-weight: 700">
              硬冲突规则（生成后自动跑，只标红不改正文）
            </span>
            <div class="proof-line">
              <span
                v-for="(r, name) in plan.sentinel.rules"
                :key="name"
                class="tag"
                :class="r.active ? 'ok' : 'warn'"
                :title="r.desc + (r.note ? '｜' + r.note : '')"
              >
                {{ sentinelRuleLabel(name) }}
              </span>
            </div>
            <div
              v-for="(r, name) in plan.sentinel.rules"
              v-show="!r.active"
              :key="'n-' + name"
              class="notice warn"
            >
              <b>{{ sentinelRuleLabel(name) }}</b> 当前不参与判定 —— {{ r.note }}
            </div>
            <div class="faint" style="font-size: var(--fs-xs); margin-top: 4px">
              境界阶梯：{{ plan.sentinel.realm_systems }} 套 /
              <b class="mono">{{ plan.sentinel.realm_words }}</b> 个写法（多套之间不可比）。
              {{ plan.sentinel.note }}
            </div>
          </div>

          <!-- prompts 原文 -->
          <div class="tabs" style="margin-bottom: 10px">
            <button :class="{ active: priorTab === 'blocks' }" @click="priorTab = 'blocks'">
              注入的前情（{{ plan.prior_blocks.length }} 段）
            </button>
            <button :class="{ active: priorTab === 'system' }" @click="priorTab = 'system'">
              系统提示词（{{ plan.system_prompt.length }} 字）
            </button>
            <button :class="{ active: priorTab === 'user' }" @click="priorTab = 'user'">
              用户提示词（{{ plan.user_prompt.length }} 字）
            </button>
          </div>
          <div v-if="priorTab === 'blocks'" class="promptbox">
            <template v-for="(part, i) in priorParts" :key="i">
              <span class="blk-head" :class="'l-' + part.layer">[{{ i + 1 }}] {{ LAYER_META[part.layer].name }} · {{ part.head }}</span>
              {{ part.body }}
              <span v-if="i < priorParts.length - 1">&#10;&#10;</span>
            </template>
            <span v-if="!priorParts.length" class="faint">（首段，无前情）</span>
          </div>
          <div v-else-if="priorTab === 'system'" class="promptbox">{{ plan.system_prompt }}</div>
          <div v-else class="promptbox">{{ plan.user_prompt }}</div>
        </template>
      </div>
    </div>

    <!-- 规则哨兵告警：只标红，不改正文。
         放在段落列表上方，是因为它是「读到那一段之前就该知道」的信号：
         死人又说话了、境界倒回去了 —— 这类硬伤埋在正文里读者才不管你写得多好。
         没告警时只留一行状态（含未生效规则），不占版面。 -->
    <div class="card" style="margin-top: var(--gap); box-shadow: none">
      <div class="card-title" style="font-size: var(--fs-md)">
        硬冲突检查
        <span v-if="alertView" class="hint">
          {{ alertView.err }} 条错误<template v-if="alertView.warn"> · {{ alertView.warn }} 条待看</template>
        </span>
        <span v-else class="hint">未发现硬冲突</span>
      </div>

      <div class="proof-line" style="margin-bottom: 6px">
        <span class="tag" :class="alertView?.err ? 'err' : 'ok'">
          {{ alertView ? "需处理" : "通过" }}
        </span>
        <span class="tag info">纯规则判定（只标红，不改正文）</span>
      </div>

      <div v-if="alertView" class="conflict-list">
        <article v-for="(a, i) in alertView.items" :key="i" class="conflict-item">
          <div class="conflict-head">
            <span class="conflict-seg">第 {{ a.segment_no }} 段</span>
            <span class="conflict-entity">{{ a.entity }}</span>
          </div>
          <p class="conflict-message">{{ a.message }}</p>
          <p v-if="a.proof" class="conflict-proof">依据：{{ a.proof }}</p>
        </article>
      </div>

      <!-- 未生效的规则必须显式列出来：否则「没告警」会被读成「都检查过了」。
           默认折叠：它是「别误读」的说明，不是待办事项，不该和错误抢版面。 -->
      <details v-if="inactiveRules.length" class="conflict-inactive">
        <summary>
          以下 {{ inactiveRules.length }} 条规则当前不参与判定
          <span class="faint">（别把「没告警」读成「没问题」）</span>
        </summary>
        <div v-for="r in inactiveRules" :key="r.name" class="conflict-inactive-row">
          <b>{{ sentinelRuleLabel(r.name) }}</b> —— {{ r.note }}
        </div>
      </details>
      <div v-else-if="alertsErr" class="faint" style="font-size: var(--fs-xs)">
        告警未取到（{{ alertsErr }}）——不影响生成。
      </div>
    </div>

    <!-- 已生成段落：分页 + 单段重生成 -->
    <div class="card generation-history" style="margin-top: var(--gap); box-shadow: none">
      <div class="card-title" style="font-size: var(--fs-md)">
        已生成段落 <span class="hint">{{ generations.length }} 段</span>
      </div>

      <div class="row" style="margin-bottom: var(--gap-md); flex-wrap: wrap; align-items: center">
        <span class="faint" style="font-size: var(--fs-xs)">每页</span>
        <select class="input sm" v-model.number="pageSize" @change="page = 1">
          <option :value="5">5</option>
          <option :value="10">10</option>
          <option :value="20">20</option>
        </select>
        <span class="faint" style="font-size: var(--fs-xs)">条 · 第 {{ page }} / {{ totalPages }} 页</span>
        <button class="btn sm" :disabled="page <= 1" @click="page--">← 上一页</button>
        <button class="btn sm" :disabled="page >= totalPages" @click="page++">下一页 →</button>
      </div>

      <div v-if="generationsLoading && !generations.length" class="empty"><span class="spinner" /> 正在读取生成记录</div>
      <div v-else-if="generationsError" class="notice err inline-retry" role="alert">
        <span>生成记录读取失败：{{ generationsError }}</span>
        <button class="link-btn" @click="loadGenerations">重试</button>
      </div>
      <div v-else-if="!generations.length" class="empty">还没有生成记录，点击上方生成按钮开始。</div>
      <div v-if="generations.length" class="list">
        <div
          v-for="g in pagedGens"
          :key="g.id"
          class="list-item segment-entry"
          style="align-items: flex-start; flex-direction: column; gap: 8px"
        >
          <div class="row tight" style="width: 100%">
            <span class="tag accent mono" style="flex: none">第 {{ g.segment_no }} 段</span>
            <span class="faint seg-meta">{{ (g.text || "").length }} 字</span>
            <span
              v-if="segmentSaved[g.id]"
              class="tag"
              :class="segmentSaved[g.id].ok ? 'ok' : 'warn'"
              :title="segmentSaved[g.id].text"
            >已保存</span>
            <span style="flex: 1"></span>
            <button
              class="btn sm"
              :disabled="regenState[g.id]?.loading || streaming"
              @click="runRegenerate(g)"
            >
              {{ regenState[g.id]?.loading ? "重生成中…" : "重新生成" }}
            </button>
            <button
              class="btn sm"
              :disabled="localRewrites[g.id]?.busy"
              @click="toggleLocalRewrite(g)"
            >
              {{ localRewrites[g.id]?.open ? "收起局部改写" : "局部改写" }}
            </button>
            <button
              class="btn sm"
              :disabled="
                repairPlans[g.id]?.loading ||
                repairPlans[g.id]?.busy ||
                regenState[g.id]?.loading ||
                streaming
              "
              @click="toggleRepairPlan(g)"
            >
              {{ repairPlans[g.id]?.open ? "收起返修" : "定向返修" }}
            </button>
            <button
              class="btn sm"
              title="先做确定性修复（标点/双人同段/字数回指），再让模型定向重写；不达标自动回滚"
              :disabled="
                autoRepairs[g.id]?.busy ||
                regenState[g.id]?.loading ||
                streaming
              "
              @click="runAutoRepair(g)"
            >
              {{ autoRepairs[g.id]?.busy ? "自动修中…" : "自动修" }}
            </button>
            <button
              class="btn sm"
              :class="{ primary: segmentEdits[g.id] }"
              :disabled="regenState[g.id]?.loading || streaming"
              @click="toggleSegmentEdit(g)"
            >
              {{ segmentEdits[g.id] ? "收起编辑" : "编辑" }}
            </button>
            <button class="btn sm" @click="toggleSeg(g.id)">
              {{ expandedSegs[g.id] ? "收起" : "展开" }}
            </button>
          </div>
          <div
            v-if="regenState[g.id]?.loading"
            class="prose live-box"
            style="width: 100%"
          >{{ regenState[g.id]?.text }}</div>
          <!-- 手动改正文：直接改字并保存回 generations.text（不调模型） -->
          <div
            v-else-if="segmentEdits[g.id]"
            class="seg-editor"
          >
            <textarea
              v-model="segmentEdits[g.id].text"
              class="input seg-edit-input"
              rows="10"
              :disabled="segmentEdits[g.id].busy"
              placeholder="在这里直接修改正文…"
              @keydown="onSegmentEditKey($event, g)"
            ></textarea>
            <div class="row tight" style="width: 100%; align-items: center">
              <button
                class="btn primary sm"
                :disabled="segmentEdits[g.id].busy || !segmentEdits[g.id].text.trim()"
                @click="saveSegmentEdit(g)"
              >
                {{ segmentEdits[g.id].busy ? "保存中…" : "保存" }}
              </button>
              <button
                class="btn ghost sm"
                :disabled="segmentEdits[g.id].busy"
                @click="toggleSegmentEdit(g)"
              >
                取消
              </button>
              <span class="faint" style="font-size: var(--fs-xs)">
                {{ segmentEdits[g.id].text.length }} 字
              </span>
              <span style="flex: 1"></span>
              <span class="faint" style="font-size: var(--fs-xs)">Ctrl/⌘ + Enter 保存</span>
            </div>
            <p v-if="segmentEdits[g.id].error" class="notice err" style="width: 100%">
              {{ segmentEdits[g.id].error }}
            </p>
            <p class="faint seg-edit-hint">
              保存会重算剧情总结、分层摘要树并重建图谱，可能需要一会儿；
              复读 / 文风结论会标记为「未检测」。
            </p>
          </div>
          <div
            v-else
            class="prose seg-text"
            :class="{ expanded: expandedSegs[g.id] }"
          >{{ g.text }}</div>
          <p
            v-if="segmentSaved[g.id]"
            class="seg-save-note"
            :class="{ bad: !segmentSaved[g.id].ok }"
          >
            {{ segmentSaved[g.id].text }}
          </p>

          <!-- 章节素材脚注：这段正文参考了哪些素材（标题 / 年份 / 来源链接）。
               只做可追溯，正文一个字不改；没有素材就不渲染，不摆空抽屉。 -->
          <div v-if="g.materials.length" class="seg-footnote">
            <button
              type="button"
              class="link-btn seg-footnote-toggle"
              @click="toggleFootnote(g.id)"
            >
              {{ expandedFootnotes[g.id] ? "收起参考素材" : `参考素材 ${g.materials.length} 条` }}
            </button>
            <ul v-if="expandedFootnotes[g.id]" class="seg-footnote-list">
              <li v-for="m in g.materials" :key="m.id" class="seg-footnote-item">
                <div class="seg-footnote-row">
                  <button
                    type="button"
                    class="link-btn seg-footnote-title"
                    :title="m.summary ? '展开摘要' : '这条素材没有摘要'"
                    @click="toggleFootnoteItem(g.id, m.id)"
                  >{{ m.title }}</button>
                  <span class="seg-footnote-meta mono">{{ footnoteYear(m.published_year) }}</span>
                  <span v-if="footnoteSource(m)" class="seg-footnote-meta">{{ footnoteSource(m) }}</span>
                  <span style="flex: 1"></span>
                  <button
                    type="button"
                    class="link-btn seg-footnote-jump"
                    title="到素材包按这条标题筛选"
                    @click="openFootnoteMaterial(m)"
                  >在素材包里看</button>
                  <a
                    v-if="m.url"
                    class="seg-footnote-link"
                    :href="m.url"
                    target="_blank"
                    rel="noopener noreferrer"
                  >来源</a>
                </div>
                <p
                  v-if="expandedFootnoteItems[`${g.id}:${m.id}`]"
                  class="seg-footnote-summary"
                >{{ m.summary || "这条素材没有摘要。" }}</p>
              </li>
            </ul>
          </div>

          <!-- 局部改写：含糊指令 → 202 候选 → 用户点选 / 都不对 -->
          <div
            v-if="localRewrites[g.id]?.open"
            class="local-rewrite"
          >
            <div class="row tight" style="width: 100%; gap: 6px">
              <input
                class="input sm"
                style="flex: 1"
                v-model="localRewrites[g.id].instruction"
                placeholder="例如：某处写得太平了，收拾一下"
                :disabled="localRewrites[g.id].busy"
                @keydown.enter.prevent="submitLocalRewrite(g)"
              />
              <button
                class="btn sm primary"
                :disabled="localRewrites[g.id].busy"
                @click="submitLocalRewrite(g)"
              >
                {{ localRewrites[g.id].busy ? "处理中…" : "发起改写" }}
              </button>
            </div>

            <div
              v-if="localRewrites[g.id].notice"
              class="local-rewrite-notice"
            >{{ localRewrites[g.id].notice }}</div>
            <div
              v-if="localRewrites[g.id].error"
              class="notice err"
              style="margin-top: 6px"
            >{{ localRewrites[g.id].error }}</div>

            <div
              v-if="localRewrites[g.id].candidates.length"
              class="local-candidates"
            >
              <button
                v-for="c in localRewrites[g.id].candidates"
                :key="c.id"
                class="local-candidate"
                :disabled="localRewrites[g.id].busy"
                @click="chooseLocalCandidate(g, c)"
              >
                <span class="local-candidate-range">
                  第 {{ c.from_index }}<template v-if="c.to_index !== c.from_index">–{{ c.to_index }}</template> 句
                </span>
                <span class="local-candidate-reason">{{ c.reason || "模型没给理由" }}</span>
                <span class="local-candidate-preview">{{ c.preview }}</span>
              </button>

              <div class="row tight" style="gap: 6px; margin-top: 6px">
                <button
                  class="btn sm"
                  :disabled="localRewrites[g.id].busy"
                  @click="localRewrites[g.id].showNote = !localRewrites[g.id].showNote"
                >
                  都不对
                </button>
                <span class="faint" style="font-size: var(--fs-xs)">
                  澄清共 {{ localRewrites[g.id].maxRounds }} 轮，当前第 {{ localRewrites[g.id].round }} 轮
                </span>
              </div>
              <div
                v-if="localRewrites[g.id].showNote"
                class="row tight"
                style="gap: 6px; margin-top: 6px; width: 100%"
              >
                <input
                  class="input sm"
                  style="flex: 1"
                  v-model="localRewrites[g.id].note"
                  placeholder="补一句说明：到底想改哪里？"
                  :disabled="localRewrites[g.id].busy"
                  @keydown.enter.prevent="submitLocalNote(g)"
                />
                <button
                  class="btn sm"
                  :disabled="localRewrites[g.id].busy"
                  @click="submitLocalNote(g)"
                >
                  再问一次
                </button>
              </div>
            </div>
          </div>

          <!-- 定向返修：先看「哪条规则不对」，再把要求交给既有重写链路 -->
          <div v-if="repairPlans[g.id]?.open" class="targeted-repair">
            <div v-if="repairPlans[g.id]?.loading" class="faint repair-status">
              <span class="spinner" /> 正在对照文风档案…
            </div>
            <div v-else-if="repairPlans[g.id]?.error" class="notice err">
              {{ repairPlans[g.id]?.error }}
            </div>
            <template v-else-if="repairPlans[g.id]?.plan">
              <div class="repair-head">
                <strong>{{ repairPlans[g.id]?.plan?.summary }}</strong>
                <span
                  v-if="repairPlans[g.id]?.plan?.issues.length"
                  class="tag accent"
                >{{ repairPlans[g.id]?.plan?.issues.length }} 条</span>
              </div>
              <p v-if="!repairPlans[g.id]?.plan?.ok" class="faint repair-status">
                {{
                  repairPlans[g.id]?.plan?.reason === "no_archive"
                    ? "还没有可用的文风档案；先在项目页完成一次文风提炼。"
                    : "没有可量化的偏离；仍可用「局部改写」按自己的要求改。"
                }}
              </p>
              <ul v-else class="repair-issues">
                <li
                  v-for="(issue, idx) in repairPlans[g.id]?.plan?.issues || []"
                  :key="`${g.id}-${idx}`"
                >
                  <div class="repair-issue-head">
                    <span
                      class="tag"
                      :class="issue.severity === 'high' ? 'err' : 'warn'"
                    >{{ issue.dimension }}</span>
                    <strong>{{ issue.title }}</strong>
                  </div>
                  <p>{{ issue.detail }}</p>
                  <p class="faint">{{ issue.fix }}</p>
                </li>
              </ul>
              <div v-if="repairPlans[g.id]?.plan?.ok" class="repair-actions">
                <button
                  class="btn sm primary"
                  :disabled="repairPlans[g.id]?.busy"
                  @click="runTargetedRepair(g)"
                >
                  {{ repairPlans[g.id]?.busy ? "返修中…" : "开始定向返修" }}
                </button>
                <span class="faint repair-hint">
                  会调用一次改写模型；完成后可在「重写快照与回滚」退回。
                </span>
              </div>
            </template>
          </div>
        </div>
      </div>
    </div>

    <!-- ===== 高级工具：回滚 / 提案 / 版本（默认折叠，避免常驻版面） ===== -->
    <details class="advanced-tools">
      <summary class="advanced-summary">
        高级：回滚 / 提案 / 版本
        <span class="hint">平时不用展开；要退回旧稿或批量应用时再用</span>
      </summary>

    <!-- ===== 重写快照与回滚（档 3：前端显式入口，助手不代执行） ===== -->
    <div class="card" style="margin-top: var(--gap); box-shadow: none">
      <div class="card-title" style="font-size: var(--fs-md)">
        重写快照与回滚 <span class="hint">只有已应用的旧快照能退回去</span>
      </div>
      <p class="faint" style="font-size: var(--fs-xs); margin-bottom: 10px; line-height: 1.7">
        每次重写都会留一条快照。回滚会把该段正文换回快照记录的旧正文；
        回滚本身也会生成新快照（可再核对、再撤销）。助手只能引导你到这里，不能代执行。
      </p>

      <div v-if="snapshotsLoading" class="empty"><span class="spinner" /> 正在读取快照</div>
      <div v-else-if="snapshotsError" class="notice err inline-retry" role="alert">
        <span>快照读取失败：{{ snapshotsError }}</span>
        <button class="link-btn" @click="loadSnapshots">重试</button>
      </div>
      <template v-else>
        <div class="row tight" style="margin-bottom: 6px">
          <strong style="font-size: var(--fs-sm)">按段回滚</strong>
          <span class="hint">
            {{ snapshotList.filter((s) => s.undoable).length }} 条可回滚快照
            <template v-if="snapshotList.filter((s) => !s.undoable).length">
              （另有 {{ snapshotList.filter((s) => !s.undoable).length }} 条因正文行已删不可回滚）
            </template>
          </span>
        </div>
        <div v-if="!snapshotList.length" class="empty">还没有可回滚的快照（重写一段后才会产生）。</div>
        <div v-else class="list">
          <div
            v-for="s in snapshotList"
            :key="s.id"
            class="list-item"
            style="align-items: center; gap: 8px; flex-wrap: wrap"
          >
            <span class="tag accent mono" style="flex: none">第 {{ s.segment_no }} 段</span>
            <span class="faint" style="font-size: var(--fs-xs)">
              {{ snapshotOperationLabel(s.operation) }} · {{ fmtDateTime(s.created_at) }}
            </span>
            <span class="faint mono" style="font-size: var(--fs-xs)">
              → 回到 {{ s.before_chars }} 字
            </span>
            <span
              v-for="label in snapshotRewriteFlags(s).labels"
              :key="label"
              class="tag warn"
              :title="snapshotRewriteFlags(s).hint"
            >
              {{ label }}
            </span>
            <span
              v-if="!s.generation_exists"
              class="tag warn"
              :title="`快照指向的正文已被删除`"
            >
              对应正文已不存在，不能回滚
            </span>
            <span style="flex: 1"></span>
            <button
              class="btn sm"
              :disabled="rollbackBusy || !s.undoable"
              @click="openRollbackSnapshot(s)"
            >
              回滚到这条
            </button>
          </div>
        </div>

        <div class="row tight" style="margin: 14px 0 6px">
          <strong style="font-size: var(--fs-sm)">按整组操作回滚</strong>
          <span class="hint">
            {{ snapshotGroups.filter((g) => g.undoable).length }} 组可回滚
          </span>
        </div>
        <div v-if="!snapshotGroups.length" class="empty">还没有成组的重写记录。</div>
        <div v-else class="list">
          <div
            v-for="g in snapshotGroups"
            :key="g.batch_id"
            class="list-item"
            style="align-items: center; gap: 8px; flex-wrap: wrap"
          >
            <span class="tag">{{ snapshotOperationLabel(g.operation) }}</span>
            <span class="faint" style="font-size: var(--fs-xs)">
              第 {{ g.segments.join("、") }} 段 ·
              已应用 {{ g.applied }} / 失败 {{ g.failed }} / 已回滚 {{ g.rolled_back }}
            </span>
            <span class="faint mono" style="font-size: var(--fs-xs)">{{ fmtDateTime(g.created_at) }}</span>
            <span style="flex: 1"></span>
            <span v-if="!g.undoable" class="tag warn">
              {{
                g.generation_exists
                  ? "该组已不可整组回滚"
                  : "该组指向的正文行已不存在，不能整组回滚"
              }}
            </span>
            <button
              v-else
              class="btn sm"
              :disabled="rollbackBusy"
              @click="openRollbackGroup(g)"
            >
              整组回滚
            </button>
          </div>
        </div>
      </template>

      <!-- 回执：每一项都能与后端响应逐一核对 -->
      <div v-if="rollbackResult" class="notice ok" style="margin-top: 12px">
        <template v-if="rollbackResult.kind === 'segment'">
          <div>
            已回滚第 {{ rollbackResult.data.segment_no }} 段，当前 {{ rollbackResult.data.chars }} 字。
          </div>
          <div v-if="rollbackResult.data.warnings.length" class="faint" style="margin-top: 6px">
            提示：{{ rollbackResult.data.warnings.join("；") }}
          </div>
          <div
            v-if="derivedLabel(rollbackResult.data.derived)"
            class="faint"
            style="margin-top: 6px; font-size: var(--fs-xs)"
          >
            派生数据：{{ derivedLabel(rollbackResult.data.derived) }}
          </div>
        </template>
        <template v-else>
          <div>已整组回滚 {{ rollbackResult.data.count }} 段：</div>
          <ul style="margin: 6px 0 0; padding-left: 18px">
            <li
              v-for="seg in rollbackResult.data.segments"
              :key="seg.segment_no"
              style="font-size: var(--fs-xs)"
            >
              第 {{ seg.segment_no }} 段（{{ seg.chars }} 字）
            </li>
          </ul>
          <div v-if="rollbackResult.data.warnings.length" class="faint" style="margin-top: 6px">
            提示：{{ rollbackResult.data.warnings.join("；") }}
          </div>
        </template>
      </div>
    </div>

    <!-- ===== 待应用提案（档 3：前端显式入口，助手不代执行） ===== -->
    <div class="card" style="margin-top: var(--gap); box-shadow: none">
      <div class="card-title" style="font-size: var(--fs-md)">
        待应用提案 <span class="hint">单条直接应用 / 勾选后整批应用</span>
      </div>
      <p class="faint" style="font-size: var(--fs-xs); margin-bottom: 10px; line-height: 1.7">
        批准只改提案状态、不写任何正文；单条「应用」走单条端点，勾选后「应用选中」走批量端点。
        两者都会覆盖目标内容，并给每条写一条 Version（可逐条回滚）；批量整批同一事务、同成同败，
        单批最多 {{ MAX_BULK_APPLY }} 条。助手只能引导你到这里，不能代执行。
      </p>

      <div v-if="proposalsLoading" class="empty"><span class="spinner" /> 正在读取提案</div>
      <div v-else-if="proposalsError" class="notice err inline-retry" role="alert">
        <span>提案读取失败：{{ proposalsError }}</span>
        <button class="link-btn" @click="loadProposals">重试</button>
      </div>
      <template v-else>
        <div class="row tight" style="margin-bottom: 6px">
          <strong style="font-size: var(--fs-sm)">待批准</strong>
          <span class="hint">{{ pendingProposals.length }} 条</span>
        </div>
        <div v-if="!pendingProposals.length" class="empty">没有待批准的提案。</div>
        <div v-else class="list">
          <div
            v-for="p in pendingProposals"
            :key="p.id"
            class="list-item"
            style="align-items: flex-start; gap: 6px; flex-direction: column"
          >
            <div class="row tight" style="width: 100%; flex-wrap: wrap">
              <span class="tag info">{{ proposalTypeLabel(p.type) }}</span>
              <span class="tag accent">{{ proposalTargetLabel(p) }}</span>
              <span class="tag" :class="p.risk_level === 'high' ? 'err' : 'warn'">
                {{ actionRiskLabel(p.risk_level) }}
              </span>
              <span style="flex: 1"></span>
              <button
                class="btn sm"
                :disabled="approveBusyId !== null"
                @click="approveOne(p)"
              >
                {{ approveBusyId === p.id ? "批准中…" : "批准" }}
              </button>
            </div>
            <div v-if="p.reason" class="faint" style="font-size: var(--fs-xs)">{{ p.reason }}</div>
            <details v-if="p.diff" class="faint" style="font-size: var(--fs-xs); width: 100%">
              <summary>查看改动</summary>
              <pre class="mono" style="white-space: pre-wrap; margin: 6px 0 0">{{ p.diff }}</pre>
            </details>
          </div>
        </div>

        <div class="row tight" style="margin: 14px 0 6px">
          <strong style="font-size: var(--fs-sm)">已批准（可单条应用 / 批量应用）</strong>
          <span class="hint">{{ approvedProposals.length }} 条</span>
        </div>
        <div v-if="!approvedProposals.length" class="empty">没有已批准的提案。</div>
        <div v-else class="list">
          <div
            v-for="p in approvedProposals"
            :key="p.id"
            class="list-item"
            style="align-items: flex-start; gap: 8px"
          >
            <input
              type="checkbox"
              style="margin-top: 3px"
              :checked="selectedProposalIds.includes(p.id)"
              @change="toggleProposal(p)"
            />
            <div style="flex: 1; min-width: 0">
              <div class="row tight" style="flex-wrap: wrap">
                <span class="tag info">{{ proposalTypeLabel(p.type) }}</span>
                <span class="tag accent">{{ proposalTargetLabel(p) }}</span>
                <span class="tag" :class="p.risk_level === 'high' ? 'err' : 'warn'">
                  {{ actionRiskLabel(p.risk_level) }}
                </span>
              </div>
              <div v-if="p.reason" class="faint" style="font-size: var(--fs-xs)">{{ p.reason }}</div>
              <div v-if="p.impact" class="faint" style="font-size: var(--fs-xs)">
                影响：{{ p.impact }}
              </div>
              <details v-if="p.diff" class="faint" style="font-size: var(--fs-xs)">
                <summary>查看改动</summary>
                <pre class="mono" style="white-space: pre-wrap; margin: 6px 0 0">{{ p.diff }}</pre>
              </details>
            </div>
            <button
              class="btn sm"
              :disabled="applyBusy || singleApplyBusy"
              @click="openSingleApply(p)"
            >
              {{ singleApplyBusy && singleApplyTarget?.id === p.id ? "应用中…" : "应用" }}
            </button>
          </div>
        </div>

        <div class="row" style="margin-top: 10px; align-items: center">
          <span class="faint" style="font-size: var(--fs-xs)">
            已选 {{ selectedProposalIds.length }} 条（上限 {{ MAX_BULK_APPLY }}）
          </span>
          <span style="flex: 1"></span>
          <button
            class="btn primary"
            :disabled="!selectedProposalIds.length || applyBusy"
            @click="openApplyConfirm"
          >
            应用选中
          </button>
        </div>
      </template>

      <!-- 回执 / 冲突 -->
      <div v-if="singleApplyResult" class="notice ok" style="margin-top: 12px">
        <div>已应用这条改动。</div>
        <div class="faint" style="font-size: var(--fs-xs); margin-top: 4px">
          {{ fmtDateTime(singleApplyResult.applied_at) }}
        </div>
      </div>
      <div v-if="applyResult" class="notice ok" style="margin-top: 12px">
        <div>已应用 {{ applyResult.length }} 条改动：</div>
        <div class="list" style="margin-top: 6px">
          <div
            v-for="a in applyResult"
            :key="a.proposal_id"
            class="list-item"
            style="font-size: var(--fs-xs); flex-wrap: wrap; gap: 8px"
          >
            <span>{{ proposalTypeLabel(a.kind) }}</span>
            <span class="faint">{{ fmtDateTime(a.applied_at) }}</span>
          </div>
        </div>
      </div>
      <div v-if="applyConflict" class="notice err" style="margin-top: 12px">
        <div><b>整批已拒绝（零写入）</b>：{{ applyConflict.reason }}</div>
        <div v-if="applyConflict.stale.length" style="margin-top: 6px">
          目标已变：
          <span v-for="s in applyConflict.stale" :key="'s' + s.proposal_id" style="margin-right: 10px">
            {{ s.reason }}
          </span>
        </div>
        <div v-if="applyConflict.blocked.length" style="margin-top: 6px">
          被阻断：
          <span v-for="b in applyConflict.blocked" :key="'b' + b.proposal_id" style="margin-right: 10px">
            {{ b.reason }}
          </span>
        </div>
      </div>
      <div v-if="applyError" class="notice err" style="margin-top: 12px">{{ applyError }}</div>
    </div>

    <!-- ===== 版本历史与恢复（档 3：前端显式入口，助手不代执行） ===== -->
    <div class="card" style="margin-top: var(--gap); box-shadow: none">
      <div class="card-title" style="font-size: var(--fs-md)">
        版本历史与恢复 <span class="hint">每次写入都会留一条版本，可退回到任意一条</span>
      </div>
      <p class="faint" style="font-size: var(--fs-xs); margin-bottom: 10px; line-height: 1.7">
        与上面的「重写快照」不同：快照只备份正文、按段回滚；版本记录的是每次写入后的完整内容，
        可覆盖正文 / 故事设定 / 系统提示词 / 参考语料。恢复本身也会生成一条新版本，
        所以退错了还能再退回来。助手只能引导你到这里，不能代执行。
      </p>

      <div class="row tight" style="margin-bottom: 8px; align-items: center">
        <label class="faint" style="font-size: var(--fs-xs)">只看</label>
        <select
          class="input"
          style="max-width: 180px"
          v-model="versionKindFilter"
          @change="loadVersions"
        >
          <option value="">全部类型</option>
          <option value="text">正文</option>
          <option value="bible">故事设定</option>
          <option value="prompt">系统提示词</option>
          <option value="corpus_text">参考语料</option>
          <option value="mixed">混合改动</option>
        </select>
        <span style="flex: 1"></span>
        <button class="link-btn" :disabled="versionsLoading" @click="loadVersions">
          {{ versionsLoading ? "刷新中…" : "刷新" }}
        </button>
      </div>

      <div v-if="versionsLoading" class="empty"><span class="spinner" /> 正在读取版本</div>
      <div v-else-if="versionsError" class="notice err inline-retry" role="alert">
        <span>版本读取失败：{{ versionsError }}</span>
        <button class="link-btn" @click="loadVersions">重试</button>
      </div>
      <div v-else-if="!versionList.length" class="empty">
        还没有版本记录（应用提案、回滚或重写后才会产生）。
      </div>
      <div v-else class="list">
        <div
          v-for="v in versionList"
          :key="v.id"
          class="list-item"
          style="align-items: center; gap: 8px; flex-wrap: wrap"
        >
          <span class="tag info">{{ versionKindLabel(v.kind) }}</span>
          <span class="tag accent">{{ versionTargetLabel(v) }}</span>
          <span v-if="v.is_restore" class="tag warn">恢复产生</span>
          <span class="faint mono" style="font-size: var(--fs-xs)">#{{ v.id }}</span>
          <span class="faint" style="font-size: var(--fs-xs)">
            {{ v.reason || "（无说明）" }} · {{ fmtDateTime(v.created_at) }}
          </span>
          <span style="flex: 1"></span>
          <button
            class="btn sm"
            :disabled="restoreBusy"
            @click="openRestore(v)"
          >
            恢复到此版本
          </button>
        </div>
      </div>

      <div v-if="restoreResult" class="notice ok" style="margin-top: 12px">
        <div>
          已恢复：{{ versionKindLabel(restoreResult.kind) }} ·
          {{ restoreResult.target_kind === "generation_text" ? "正文" : restoreResult.target_kind }}
        </div>
        <div class="faint" style="font-size: var(--fs-xs); margin-top: 4px">
          来源版本 #{{ restoreResult.restored_from_version_id }} → 新版本 #{{ restoreResult.version_id }}
          （恢复本身也留了一条版本，可再退回来）
        </div>
      </div>
    </div>
    </details>

    <div class="row" style="margin-top: var(--gap)">
      <button class="btn" @click="goStep(7)">下一步：看知识图谱 →</button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 步骤 7：知识图谱（生成后） ============ -->
  <section v-else-if="settingsOpen && !roleplayOpen" class="card">
    <div class="card-title">
      知识图谱（生成后才出现）
      <button class="btn" :disabled="buildingKg" @click="buildGeneratedKg">
        {{ buildingKg ? "建图中…" : "建/重建「我的小说」图谱" }}
      </button>
      <router-link class="btn primary" :to="`/projects/${projectId}/kg`">知识图谱工作台 →</router-link>
    </div>
    <div v-if="kgMsg" :class="['notice', kgMsgLevel || 'info']" style="margin-bottom: 12px">{{ kgMsg }}</div>
    <div class="row" style="margin-bottom: var(--gap)">
      <div class="field" style="flex: 1; min-width: 220px">
        <label>查看哪张图（各自独立，不混）</label>
        <select class="input" v-model="kgSource" @change="loadGraph">
          <option v-for="o in kgSourceOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
      </div>
      <button class="btn" @click="loadGraph">刷新</button>
    </div>

    <div v-if="!graph" class="empty">先点上方「建/重建『我的小说』图谱」。</div>
    <template v-else>
      <div class="notice info" style="margin-bottom: 12px">
        角色清单与关系已收进
        <router-link :to="`/projects/${projectId}/kg`">知识图谱工作台</router-link>
        （当前图谱 {{ characters.length }} 个角色节点）；本页只保留生成后要盯的未填坑。
      </div>
      <div class="card-title" style="font-size: var(--fs-md)">未填坑 <span class="hint">{{ plotholes.length }}</span></div>
      <div class="list">
        <div v-for="p in plotholes" :key="p.id" class="list-item" style="align-items: flex-start">
          <div style="flex: 1">
            <div class="prose" style="font-size: var(--fs-sm)">{{ plotholeText(p) }}</div>
            <span class="faint mono" style="font-size: var(--fs-xs)">
              首现{{ p.first_chapter != null ? `第 ${p.first_chapter} 章` : "章号未知" }}
            </span>
          </div>
          <span class="tag" :class="p.props?.status === 'open' ? 'warn' : 'ok'">
            {{ p.props?.status === "open" ? "未填" : "已填" }}
          </span>
        </div>
        <div v-if="!plotholes.length" class="empty">无坑节点</div>
      </div>
    </template>

    <div class="row" style="margin-top: var(--gap)">
      <button class="btn ghost" @click="goStep(6)">← 返回生成</button>
      <button class="btn ghost" @click="settingsOpen = false">回写作台</button>
    </div>
  </section>

  <!-- ============ 角色对话（不占向导步骤） ============ -->
  <section v-else-if="roleplayOpen" class="card">
    <RoleplayPanel
      :project-id="projectId"
      :novel-ids="selectedRefs"
      :novel-chapter-max="novelChapterMax"
      :cutoffs="cutoffInputs"
      @update:cutoffs="saveRoleplayCutoffs"
    />
  </section>
  </div>
  </template>

  <!-- 写作面板：生成 / 查看 / 就地修改都在这里，工作台主区只留摘要。 -->
  <WritingPanel
    :open="writingOpen"
    :project-id="projectId"
    :initial-segment-no="writingSegmentNo"
    :mode="writingMode"
    :run-key="writingRunKey"
    :instruction="writingInstruction"
    :expected-chapter="writingExpectedChapter"
    :resume-run-id="writingResumeRunId"
    :initial-theatre-round="writingTheatreRound"
    @close="closeWritingPanel"
    @updated="onWritingUpdated"
  />

  <!-- ===== 回滚二次确认（唯一的请求发起点；关掉就没有别的路径能回滚） ===== -->
  <div v-if="rollbackTarget" class="bible-modal-mask" @click.self="closeRollback">
    <div class="bible-modal" role="dialog" aria-modal="true" aria-labelledby="rollback-confirm-title">
      <div id="rollback-confirm-title" class="card-title">{{ rollbackConfirm?.title }}</div>
      <p style="margin: 8px 0 12px">{{ rollbackConfirm?.lead }}</p>
      <ul class="rollback-scope">
        <li v-for="(line, i) in rollbackConfirm?.lines" :key="i">{{ line }}</li>
      </ul>

      <!-- 设定漂移：后端要求用户在三个选项里再选一次，选完才真正回滚 -->
      <div v-if="rollbackDrift" class="notice warn" style="margin-top: 12px">
        <div>{{ rollbackDrift.message }}</div>
        <div class="row tight" style="margin-top: 8px; flex-wrap: wrap">
          <button
            v-for="o in rollbackDrift.options"
            :key="o.id"
            class="btn sm"
            :disabled="
              rollbackBusy ||
              (o.id === 'restore_bible_then_text' && !rollbackDrift.canRestoreBible)
            "
            @click="chooseDrift(o.id)"
          >
            {{ o.label }}
          </button>
        </div>
        <div v-if="!rollbackDrift.canRestoreBible" class="faint" style="margin-top: 6px">
          查不到快照时点的设定版本，只能「只回滚正文」或取消。
        </div>
      </div>

      <div v-if="rollbackError" class="notice err" style="margin-top: 12px">{{ rollbackError }}</div>
      <ul v-if="rollbackBlockers.length" class="rollback-scope" style="margin-top: 8px">
        <li v-for="b in rollbackBlockers" :key="b.snapshot_id">
          第 {{ b.segment_no }} 段：{{ b.reason }}
        </li>
      </ul>

      <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
        <button class="btn ghost" :disabled="rollbackBusy" @click="closeRollback">取消</button>
        <button
          class="btn primary"
          :disabled="rollbackBusy || !!rollbackDrift"
          @click="submitRollback('auto')"
        >
          {{ rollbackBusy ? "回滚中…" : rollbackConfirm?.button }}
        </button>
      </div>
    </div>
  </div>

  <!-- ===== 批量应用二次确认（唯一发起点） ===== -->
  <div v-if="applyConfirmOpen" class="bible-modal-mask" @click.self="closeApplyConfirm">
    <div class="bible-modal" role="dialog" aria-modal="true" aria-labelledby="apply-confirm-title">
      <div id="apply-confirm-title" class="card-title">{{ applyConfirm?.title }}</div>
      <ul class="rollback-scope" style="margin-top: 10px">
        <li v-for="(line, i) in applyConfirm?.lines" :key="i">{{ line }}</li>
      </ul>

      <div class="faint" style="font-size: var(--fs-xs); margin-top: 12px">将被写入的目标：</div>
      <div class="list" style="margin-top: 6px; max-height: 240px; overflow: auto">
        <div
          v-for="p in applyConfirm?.items"
          :key="p.id"
          class="list-item"
          style="font-size: var(--fs-xs); flex-wrap: wrap; gap: 8px"
        >
          <span class="tag info">{{ proposalTypeLabel(p.type) }}</span>
          <span class="tag accent">{{ proposalTargetLabel(p) }}</span>
          <span class="tag" :class="p.risk_level === 'high' ? 'err' : 'warn'">
            {{ actionRiskLabel(p.risk_level) }}
          </span>
        </div>
      </div>

      <div v-if="applyError" class="notice err" style="margin-top: 12px">{{ applyError }}</div>

      <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
        <button class="btn ghost" :disabled="applyBusy" @click="closeApplyConfirm">取消</button>
        <button class="btn primary" :disabled="applyBusy" @click="submitApply">
          {{ applyBusy ? "应用中…" : applyConfirm?.button }}
        </button>
      </div>
    </div>
  </div>

  <!-- ===== 单条应用二次确认（单条专用端点，唯一发起点） ===== -->
  <div v-if="singleApplyTarget" class="bible-modal-mask" @click.self="closeSingleApply">
    <div class="bible-modal" role="dialog" aria-modal="true" aria-labelledby="single-apply-title">
      <div id="single-apply-title" class="card-title">确认应用这条改动</div>
      <ul class="rollback-scope" style="margin-top: 10px">
        <li>覆盖目标：{{ proposalTargetLabel(singleApplyTarget) }}。</li>
        <li>写入内容：提案里的改后全文；目标当前内容会被替换。</li>
        <li>可回退点：本次会写一条版本记录，应用后可按版本回滚。</li>
        <li>拒绝条件：目标已被改动或提案不再处于「已批准」时，整条零写入。</li>
      </ul>

      <div class="list" style="margin-top: 8px">
        <div
          class="list-item"
          style="font-size: var(--fs-xs); flex-wrap: wrap; gap: 8px"
        >
          <span class="tag info">{{ proposalTypeLabel(singleApplyTarget.type) }}</span>
          <span class="tag accent">{{ proposalTargetLabel(singleApplyTarget) }}</span>
          <span class="tag" :class="singleApplyTarget.risk_level === 'high' ? 'err' : 'warn'">
            {{ actionRiskLabel(singleApplyTarget.risk_level) }}
          </span>
        </div>
      </div>
      <details v-if="singleApplyTarget.diff" class="faint" style="font-size: var(--fs-xs)">
        <summary>查看改动</summary>
        <pre class="mono" style="white-space: pre-wrap; margin: 6px 0 0">{{ singleApplyTarget.diff }}</pre>
      </details>

      <div v-if="singleApplyError" class="notice err" style="margin-top: 12px">
        {{ singleApplyError }}
      </div>

      <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
        <button class="btn ghost" :disabled="singleApplyBusy" @click="closeSingleApply">取消</button>
        <button class="btn primary" :disabled="singleApplyBusy" @click="submitSingleApply">
          {{ singleApplyBusy ? "应用中…" : "确认应用" }}
        </button>
      </div>
    </div>
  </div>

  <!-- ===== 版本恢复二次确认（唯一发起点） ===== -->
  <div v-if="restoreTarget" class="bible-modal-mask" @click.self="closeRestore">
    <div class="bible-modal" role="dialog" aria-modal="true" aria-labelledby="restore-confirm-title">
      <div id="restore-confirm-title" class="card-title">{{ restoreConfirm?.title }}</div>
      <p style="margin: 8px 0 12px">{{ restoreConfirm?.lead }}</p>
      <ul class="rollback-scope">
        <li v-for="(line, i) in restoreConfirm?.lines" :key="i">{{ line }}</li>
      </ul>

      <div v-if="restoreDrift" class="notice warn" style="margin-top: 12px">
        <div>{{ restoreDrift.message }}</div>
        <div v-if="restoreDrift.hint" class="faint" style="margin-top: 6px">
          {{ restoreDrift.hint }}
        </div>
        <div class="faint" style="margin-top: 6px">
          列表已刷新；请重新选择要恢复的版本。
        </div>
      </div>

      <div v-if="restoreError" class="notice err" style="margin-top: 12px">{{ restoreError }}</div>

      <div class="row" style="margin-top: var(--gap); justify-content: flex-end">
        <button class="btn ghost" :disabled="restoreBusy" @click="closeRestore">取消</button>
        <button
          class="btn primary"
          :disabled="restoreBusy || !!restoreDrift"
          @click="submitRestore"
        >
          {{ restoreBusy ? "恢复中…" : restoreConfirm?.button }}
        </button>
      </div>
    </div>
  </div>

  <!-- ===== 导出成品面板（格式 / AI 标识 / 发布前检查） ===== -->
  <div v-if="exportPanelOpen" class="bible-modal-mask" @click.self="closeExportPanel">
    <div
      class="bible-modal export-panel"
      role="dialog"
      aria-modal="true"
      aria-labelledby="export-panel-title"
    >
      <div id="export-panel-title" class="card-title">
        导出成品
        <span class="hint">{{ project?.title || "未命名" }}</span>
      </div>

      <div class="export-panel-formats" role="radiogroup" aria-label="导出格式">
        <label>
          <input type="radio" value="txt" v-model="exportFormat" />
          TXT（纯文本，与「导出 txt」相同）
        </label>
        <label><input type="radio" value="md" v-model="exportFormat" /> Markdown</label>
        <label><input type="radio" value="epub" v-model="exportFormat" /> EPUB 3</label>
      </div>

      <div class="export-panel-ai">
        <label><input type="checkbox" v-model="exportAiLabel" /> 标注 AI 生成内容</label>
        <div class="hint">关闭后导出物内不含 AI 标识，请自行确认合规</div>
      </div>

      <div class="export-panel-checks">
        <LoadingState
          v-if="preflightLoading"
          label="正在做发布前检查"
          variant="inline"
        />
        <div v-else-if="preflightError" class="export-panel-error">
          <span>{{ preflightError }}</span>
          <button class="btn" @click="loadPreflight">重新检查</button>
        </div>
        <template v-else-if="preflightReport">
          <div class="export-panel-status" :class="`status-${preflightReport.status}`">
            <span class="tag">{{ preflightStatusLabel(preflightReport.status) }}</span>
            <span v-if="preflightReport.status === 'block'">
              发布前检查有阻断项，请先处理或选择「仍要导出」。
            </span>
            <span v-else-if="preflightReport.status === 'warn'">
              有 {{ preflightReport.counts.warn }} 项建议先确认
            </span>
          </div>
          <ul class="export-panel-list">
            <li
              v-for="entry in preflightChecksView"
              :key="entry.check.id"
              class="export-panel-check"
            >
              <div class="export-panel-check-head">
                <span class="tag">{{ entry.statusLabel }}</span>
                <strong>{{ entry.check.label }}</strong>
                <span>{{ entry.check.message }}</span>
              </div>
              <ul v-if="entry.lines.length" class="export-panel-items">
                <li v-for="(line, idx) in entry.lines" :key="idx">{{ line }}</li>
              </ul>
              <div v-if="entry.more > 0" class="hint">另有 {{ entry.more }} 条</div>
            </li>
          </ul>
        </template>
        <div v-else class="hint">尚未获取检查结果</div>
      </div>

      <div class="export-panel-actions">
        <button class="btn" :disabled="preflightLoading || exportBusy" @click="loadPreflight">
          重新检查
        </button>
        <span class="export-panel-spacer"></span>
        <button class="btn" :disabled="exportBusy" @click="closeExportPanel">取消</button>
        <button
          v-if="preflightReport?.status === 'block'"
          class="btn"
          :disabled="exportBusy"
          @click="runExportBook(true)"
        >
          仍要导出
        </button>
        <button
          class="btn primary"
          :disabled="exportBusy || preflightLoading || preflightReport?.status === 'block'"
          @click="runExportBook(false)"
        >
          {{ exportBusy ? "正在导出…" : "导出" }}
        </button>
      </div>
    </div>
  </div>
  </div>
</template>

<style scoped>
.page-head .title-block {
  display: flex;
  align-items: center;
  gap: var(--gap-md);
  flex-wrap: wrap;
}
.model-badge {
  font: inherit;
  cursor: pointer;
  transition: border-color 0.15s ease;
}
.model-badge:hover {
  border-color: var(--accent);
}
.title-input {
  width: min(100%, 560px);
  min-width: min(320px, 100%);
  font-size: var(--fs-3xl);
  font-weight: 650;
  padding: 5px 10px;
}
.title-click {
  min-width: 0;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.title-click:hover { color: var(--accent-ink); }
.workspace-head { padding-bottom: 22px; border-bottom: 1px solid var(--border-strong); }
.workspace-head .title-click { font-size: var(--fs-6xl); }
/* 「⋯ 更多」过渡菜单：导航收敛后长尾页面的唯一可视入口 */
.more-pages { position: relative; display: inline-block; }
.more-pages summary { cursor: pointer; list-style: none; }
.more-pages summary::-webkit-details-marker { display: none; }
/* 同 AssistantWorkspace：菜单的 display:flex 会盖掉浏览器默认的收起行为。 */
.more-pages:not([open]) > .more-pages-menu { display: none; }
.more-pages-menu {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 20;
  min-width: 168px;
  display: flex;
  flex-direction: column;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
  box-shadow: var(--shadow-lg, 0 12px 32px rgba(0, 0, 0, 0.18));
}
.more-pages-item {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  white-space: nowrap;
}
.more-pages-item:hover { background: var(--bg-sunken); color: var(--fg); }
/* 「交给助手」组是 <button>：重置原生外观，与链接项保持一致。 */
button.more-pages-item {
  width: 100%;
  border: 0;
  background: transparent;
  font: inherit;
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}
.more-pages-group {
  padding: 8px 10px 4px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  font-weight: 700;
  letter-spacing: 0.08em;
}
.workspace-actions { align-items: center; margin-top: 14px; }

/* ===== 写作台（默认视图） =====
   改造前这里是 7 步向导；现在默认只回答「我在写哪本 / 写到哪了 / 下一步做什么」。
   设定与素材收进抽屉，不再挡在正文前面。 */
.workspace-head.page-head { padding: 0; margin-bottom: 22px; border: none; }
.workspace-head .title-block { gap: 12px; }
.workspace-head .title-block .title-click { font-size: 24px; letter-spacing: 0; }
.book-info { color: var(--fg-muted); font-size: 13px; margin-right: auto; }
.orchestration-strip { display: flex; align-items: center; gap: 9px; min-height: 40px; margin: 0 0 13px; padding: 8px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg-muted); font-size: 12px; }
.orchestration-strip strong { color: var(--fg); font-size: 12px; }
.orchestration-strip > span:not(.orchestration-pulse):not(.orchestration-count) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.orchestration-count { margin-left: auto; color: var(--fg-faint); font-size: 11px; white-space: nowrap; }
.orchestration-pulse { width: 7px; height: 7px; flex: none; border-radius: 50%; background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
.orchestration-strip.tone-live { border-color: var(--accent-line); background: var(--accent-soft); }
.orchestration-strip.tone-live .orchestration-pulse, .orchestration-strip.tone-busy .orchestration-pulse { background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); animation: orchestration-pulse 1.2s ease-in-out infinite; }
.orchestration-strip.tone-warn { border-color: color-mix(in srgb, var(--warn) 35%, var(--border)); background: var(--warn-soft); }
.orchestration-strip.tone-warn .orchestration-pulse { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
@keyframes orchestration-pulse { 50% { opacity: .35; transform: scale(.72); } }
.more-pages .more-pages-menu { right: 0; left: auto; max-height: 65dvh; overflow: auto; }
.reader { display: grid; grid-template-columns: 156px minmax(0,1fr) 280px; gap: 24px; height: max(470px, calc(100dvh - 176px)); }
.reader.focused { grid-template-columns: minmax(0, 900px); justify-content: center; }
.reader-toc, .review-rail, .reader-body { overflow-y: auto; min-width: 0; }
.reader-toc { padding: 16px 0; }
.reader-toc-head, .rail-heading, .desk-todo-head { display: flex; align-items: center; gap: 8px; font-weight: 650; margin-bottom: 16px; }
.reader-toc-head { padding-left: 12px; }
.reader-toc-item, .reader-body button:not(.btn) { display: flex; align-items: center; gap: 6px; cursor: pointer; border: 0; background: transparent; color: var(--fg-muted); font: inherit; padding: 7px; border-radius: 5px; white-space: nowrap; }
.reader-toc-item { width: 100%; padding: 9px 14px; font-size: 13px; }
.reader-toc-item.on, .reader-toc-item:hover, .reader-body button:hover { background: var(--accent-soft); color: var(--accent-ink); }
.reader-toc-item.on { font-weight: bold; box-shadow: inset 3px 0 var(--accent); }
.reader-toc-item .flag { margin-left: auto; width: 7px; height: 7px; border-radius: 50%; background: var(--warn); }
.reader-toc-item .approved { color: var(--ok); margin-left: auto; }
.book-spine { width: 32px; height: 44px; border-radius: 2px 4px 4px 2px; object-fit: cover; box-shadow: var(--shadow-sm); }
.workspace-head .rename { color: var(--fg-muted); padding: 6px; }
.read-foot { position: sticky; bottom: 0; display: flex; justify-content: center; align-items: center; height: 45px; color: var(--fg-faint); font-size: 12px; pointer-events: none; }
.read-foot span { display: flex; align-items: center; gap: 12px; }
.read-foot span::before, .read-foot span::after { content: ""; width: 36px; border-top: 1px solid var(--border-strong); }
.read-foot .btn { pointer-events: auto; box-shadow: var(--shadow-lg); border-radius: 40px; padding: 9px 20px; }
.reader-text::selection { background: var(--accent-line); color: var(--fg); }
.finding { padding: 14px 16px; margin: 12px 0; background: var(--warn-soft); border-radius: 6px; }
.finding b { display: flex; align-items: center; gap: 7px; color: var(--warn); }
.finding p { margin: 6px 0 0; line-height: 1.75; }
.routine { font-size: 12px; color: var(--fg-muted); }
.routine summary { cursor: pointer; padding: 6px 0; }
.review-line strong { color: var(--accent-ink); }
.review-queue .discuss { background: var(--accent); border-color: var(--accent); color: var(--accent-fg); }
.review-queue .discuss:hover { background: var(--accent-hover); }
.reader-body { padding: 0 clamp(20px, 3.6vw, 60px) 40px; background: var(--bg-elev); border: 1px solid var(--border); border-radius: 12px; box-shadow: var(--shadow-sm); }
.reader-body-head { z-index: 1; position: sticky; top: 0; background: var(--bg-elev); border-bottom: 1px solid var(--border); display: flex; align-items: center; gap: 5px; padding: 14px 0; font-size: 13px; }
.reader-body-head strong { margin-right: auto; font-size: 16px; }
.reader-body-head span { margin-right: 10px; }
.reader-text { margin: 26px auto; max-width: 38em; font-family: var(--font-serif); line-height: 2.05; white-space: pre-wrap; overflow-wrap: anywhere; }
.blank { text-align: center; margin: 12vh auto; display: grid; gap: 20px; justify-items: center; color: var(--fg-muted); overflow-wrap: anywhere; }
.review-rail { padding: 12px 8px 20px 0; font-size: 13px; overflow-wrap: anywhere; }
.reader-toc { border-right: 1px solid var(--border); padding-right: 12px; }
.rail-heading, .desk-todo-head { font-size: 14px; }
.rail-heading span { margin-left: auto; font-size: 12px; font-weight: 400; color: var(--fg-muted); }
.review-line { display: flex; justify-content: space-between; margin-bottom: 10px; }
.check { display: grid; grid-template-columns: 50px 1fr; gap: 6px; padding: 7px 0; color: var(--fg-muted); }
.check b { font-weight: 500; }
.check.issue, .desk-todo li.err { color: var(--danger); }
.check.unknown { color: var(--fg-faint); }
.undo-last { margin-top: 10px; }
.discuss { margin: 16px 0 8px; width: 100%; }
.review-queue { padding-bottom: 22px; border-bottom: 1px solid var(--border); margin-bottom: 20px; }
.opinion { white-space: pre-wrap; max-height: 10em; overflow: auto; }
.desk-todo ul { padding: 0; list-style: none; color: var(--fg-muted); }
.desk-todo li { margin-bottom: 12px; }
@media(prefers-reduced-motion:no-preference) {
  .reader-text { animation: page-in .2s ease-out; }
}
@keyframes page-in { from { opacity: .1; transform: translateY(4px); } }
@media(max-width: 1100px) { .reader { grid-template-columns: 110px minmax(0,1fr) 230px; gap: 14px; } }
@media(max-width: 880px) {
  .orchestration-strip { flex-wrap: wrap; }
  .orchestration-count { width: 100%; margin-left: 16px; }
  .reader { grid-template-columns: minmax(0,1fr); height: auto; }
  .reader-toc { display: flex; padding: 0; overflow-x: auto; }
  .reader-toc-head, .reader-body-head span { display: none; }
  .reader-toc-item { width: auto; }
  .reader-body { max-height: 68dvh; padding: 0 14px 20px; }
  .reader.focused .reader-body { max-height: 82dvh; }
  .reader-body-head { gap: 1px; }
  .reader-body-head strong { font-size: 14px; }
  .workspace-head .title-block { gap: 8px; }
  .book-info, .book-spine { display: none; }
  .more-pages { margin-left: auto; }
}
/* 高级工具：回滚 / 提案 / 版本，默认折叠，不占常驻版面。 */
.advanced-tools {
  margin-top: var(--gap);
  padding: 0 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
}
.advanced-tools[open] { padding-bottom: var(--gap); }
.advanced-summary {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 11px 0;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--fg-muted);
  cursor: pointer;
}
.advanced-summary .hint { font-weight: 400; }
.advanced-tools[open] > .advanced-summary { border-bottom: 1px solid var(--border); }

.drawer-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: var(--gap);
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}
.action-notice { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.action-notice > span { white-space: pre-line; }
.action-notice .link-btn { flex: none; color: inherit; }
.inline-retry { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.inline-retry .link-btn { flex: none; color: inherit; }
.workspace-loading { min-height: 300px; }
.workspace-loading .loading-title { width: 34%; height: 22px; margin-bottom: 28px; }
/* .link-btn 统一走全局 style/base.css（本文件原先那份副本已删除）。
   「重命名」按钮挂在 .title-block（align-items:center）里，不需要 align-self 修正。 */
/* 强制重蒸馏勾选项：与 .row 同高、可点击、文字不换行 */
.checkbox {
  display: inline-flex;
  align-items: center;
  gap: var(--gap-sm);
  font-size: var(--fs-sm);
  cursor: pointer;
  user-select: none;
}
.checkbox input {
  width: 16px;
  height: 16px;
  cursor: pointer;
  accent-color: var(--accent, #c0392b);
}
.force-redistill {
  flex-wrap: wrap;
}
.stepper {
  display: flex;
  gap: 4px;
  flex-wrap: nowrap;
  overflow-x: auto;
  margin-bottom: 20px;
  padding: 4px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
  scrollbar-width: thin;
}
.step {
  min-width: 0;
  flex: none;
  justify-content: center;
  font: inherit;
  font-size: var(--fs-sm);
  font-weight: 600;
  padding: 7px 13px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--fg-muted);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  transition: color 160ms var(--ease-out-quart), background 160ms var(--ease-out-quart),
    border-color 160ms var(--ease-out-quart);
}
.step:hover { background: var(--bg-sunken); color: var(--fg); }
.step.active {
  background: var(--accent-soft);
  border-color: var(--accent-line);
  color: var(--accent-ink);
}
/* ---------- 蒸馏进度（跨步骤常驻） ---------- */
/* 步骤①上的小徽标：蒸馏在后台跑时，用户跳到别的步骤也能一眼看到
   「还在跑」。**文字在前**（"提炼中"），圆点只是冗余强化 —— 灰度/色弱下
   照样读得出来，不靠颜色单打独斗。 */
.step-distill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 2px;
  font-size: var(--fs-xs);
  font-weight: 700;
  color: var(--accent-ink);
  background: var(--accent-soft);
  border: var(--border-w) solid var(--accent-line);
  border-radius: var(--radius-full);
  padding: 0 7px;
}
.step.active .step-distill {
  color: var(--accent-ink);
  background: var(--accent-soft);
  border-color: var(--accent-line);
}
.step-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  animation: distill-pulse 1.1s ease-in-out infinite;
}
@keyframes distill-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.25;
  }
}
@media (prefers-reduced-motion: reduce) {
  .step-dot {
    animation: none;
  }
}
.distill-banner {
  position: relative;
  margin-bottom: var(--gap);
}
.distill-dismiss {
  position: absolute;
  top: 8px;
  right: 12px;
  font-size: var(--fs-xs);
}
.distill-inline {
  margin-top: var(--gap);
}
/* ---------- 文风蒸馏库（跨项目复用） ---------- */
.library-block {
  margin-top: calc(var(--gap) * 1.5);
  padding-top: var(--gap);
  border-top: var(--border-w) solid var(--border);
}
.lib-list {
  list-style: none;
  margin: var(--gap) 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}
.lib-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--gap-md);
  flex-wrap: wrap;
  padding: 10px 12px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.lib-meta {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  flex-wrap: wrap;
  font-size: var(--fs-sm);
}
.lib-actions {
  display: flex;
  gap: var(--gap-sm);
  flex-shrink: 0;
}
/* 小号按钮只有一份定义：本文件末段的 .btn.sm（font-size:var(--fs-xs); padding:5px 10px）。
   此前这里还有一份 padding:6px 12px / font-size:var(--fs-sm) 的同名规则，
   被末段那份按源码顺序覆盖、永远不生效，已删除避免误读。 */
.chips {
  display: flex;
  gap: var(--gap-sm);
  flex-wrap: wrap;
}
/* 题材自定义输入：常见题材 chips 只是快捷入口，题材本身是开放集合。 */
.genre-custom {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  margin-top: var(--gap-sm);
}
.genre-custom .input {
  flex: 1;
  min-width: 0;
}
/* .chip / .chip:hover / .chip.on 统一走全局 style/base.css
   （本文件原先那份与 RoleModelPanel 逐字相同的副本已删除）。
   .chips 容器仍在本文件自含——各视图对它没有分歧，暂不上提。 */
/* ---------- 蒸馏档位选择 ---------- */
/* 卡片式而非 chip 式：三档要并排比较的是「什么时候用」和「要等多久」，
   一行 pill 装不下这些说明文字。 */
.tier-block {
  margin-top: var(--gap);
  padding-top: var(--gap);
  border-top: var(--border-w) solid var(--border);
}
.tier-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 10px;
}
.tier {
  font: inherit;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: var(--border-w) solid var(--border-strong);
  background: var(--bg);
  color: var(--fg);
}
.tier:hover {
  border-color: var(--accent);
}
.tier.on {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.tier-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.tier-name {
  font-size: var(--fs-sm);
  font-weight: 700;
}
.tier-desc {
  font-size: var(--fs-xs);
  line-height: 1.5;
  color: var(--fg-muted);
}
.tier-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.tier-fact {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  background: var(--bg-sunken);
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-full);
  padding: 1px 8px;
}
.tier-cost {
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--fg-muted);
}
.proposals {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.proposal {
  padding: 12px 14px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-sm);
  cursor: pointer;
  line-height: 1.7;
}
.proposal:hover {
  border-color: var(--accent);
}
.block {
  border-left: 3px solid var(--accent-line);
  padding-left: 14px;
  margin-bottom: var(--gap);
}
.qa-list {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: var(--gap-md);
}
.qa {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.qa label {
  font-size: var(--fs-sm);
  color: var(--fg-muted);
  font-weight: 600;
}
.bible {
  margin-top: var(--gap);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.bible-row {
  display: grid;
  grid-template-columns: 64px 1fr;
  gap: var(--gap-md);
  align-items: start;
}
.bible-row .k {
  font-size: var(--fs-xs);
  color: var(--fg-faint);
  font-weight: 700;
  padding-top: 2px;
}

/* ===== plot_bible 编辑模态 + 冲突 toast（kg-cascade-protocol）===== */
.tag-rename {
  margin-left: 6px;
  padding: 0 4px;
  border: none;
  background: transparent;
  color: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
  text-decoration: underline;
  opacity: 0.75;
}
.tag-rename:hover {
  opacity: 1;
}
.bible-modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(28, 26, 23, 0.5);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  z-index: 100;
  padding-top: 6vh;
}
.bible-modal {
  background: var(--bg-elev);
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--gap-lg);
  width: 90%;
  max-width: 720px;
  max-height: 80vh;
  overflow: auto;
  box-shadow: var(--shadow-md);
}

/* 档 3 确认弹层的「影响范围」清单：行距放宽，保证逐条能读清 */
.rollback-scope {
  margin: 0;
  padding-left: 20px;
  line-height: 1.75;
  font-size: var(--fs-sm);
}
.rollback-scope li + li {
  margin-top: 6px;
}
.bible-textarea {
  resize: vertical;
  min-height: 320px;
}
.bible-toast {
  position: fixed;
  inset: 0;
  background: rgba(28, 26, 23, 0.45);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  z-index: 110;
  padding-top: 6vh;
}
.bible-toast-card {
  background: var(--bg-elev);
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--gap-lg);
  width: 90%;
  max-width: 640px;
  max-height: 80vh;
  overflow: auto;
  box-shadow: var(--shadow-md);
}
.bible-row .v {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ref-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: var(--gap-sm);
}
/* ---------- 生成与正文校样 ---------- */
.generation-console { min-width: 0; }
.generation-heading { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; padding: 16px 0 18px; border-top: 1px solid var(--border-strong); }
.section-kicker, .control-kicker, .proof-kicker { color: var(--accent-ink); font-size: var(--fs-3xs); font-weight: 700; letter-spacing: .15em; text-transform: uppercase; }
.generation-heading h2 { margin-top: 4px; font-family: var(--font-display); font-size: var(--fs-4xl); font-weight: 600; }
.edition-mark { color: var(--fg-muted); font-family: var(--font-mono); font-size: var(--fs-2xs); }

/* ---------- 写作执行看板 ---------- */
.writing-board { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 16px; margin-bottom: 20px; padding: 16px 18px; border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: var(--radius-md); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.writing-board-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.writing-kpi { display: flex; flex-direction: column; gap: 2px; }
.writing-kpi .k { color: var(--fg-muted); font-size: var(--fs-xs); }
.writing-kpi strong { font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; line-height: 1.2; }
.writing-kpi .faint { font-size: var(--fs-xs); }
.writing-board-risks { min-width: 0; border-left: 1px solid var(--border); padding-left: 16px; }
.writing-board-risk-head { display: flex; align-items: center; gap: 8px; font-size: var(--fs-xs); font-weight: 600; }
.writing-board-risks ul { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); line-height: 1.6; }
.writing-board-risks li.err { color: var(--danger, #b42318); }
.writing-board-risks li.warn { color: var(--fg-muted); }
.writing-board-next { margin-top: 8px; font-size: var(--fs-xs); color: var(--fg-muted); }
@media (max-width: 960px) {
  .writing-board { grid-template-columns: 1fr; }
  .writing-board-risks { border-left: 0; padding-left: 0; border-top: 1px solid var(--border); padding-top: 10px; }
}

/* ---------- 设定卡（人物 / 场景 / 道具） ---------- */
.author-panel { margin-bottom: 24px; padding: 20px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.author-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 14px; }
.author-panel-head h3 { font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; }
.author-panel-hint { margin-top: 6px; max-width: 68ch; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.7; }
.author-panel-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.world-list { margin-top: 12px; }
.world-list-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; font-size: var(--fs-sm); color: var(--fg-muted); }
.world-list-row { display: flex; gap: 8px; margin-bottom: 6px; }
.world-list-row .input { flex: 1; }
.world-suggestion { margin-top: 14px; padding: 12px 14px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--bg); }
.world-suggestion-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
.world-suggestion p { margin: 4px 0; font-size: var(--fs-sm); }
.world-suggestion .k { margin-right: 8px; color: var(--fg-muted); }
.foreshadow-table { margin-top: 8px; overflow-x: auto; }
.foreshadow-row { display: grid; grid-template-columns: minmax(160px, 1.4fr) 104px 96px 76px 84px 84px minmax(200px, 1.6fr) 64px; gap: 8px; align-items: start; padding: 6px 0; border-bottom: 1px solid var(--border); }
.foreshadow-row-head { font-size: var(--fs-xs); color: var(--fg-muted); }
.foreshadow-notes { display: flex; flex-direction: column; gap: 6px; }
.foreshadow-plan { margin-top: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.foreshadow-plan-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.foreshadow-plan-title { font-weight: 600; }
.foreshadow-plan-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: baseline; padding: 4px 0; border-top: 1px dashed var(--border); font-size: var(--fs-sm); }
.foreshadow-plan-issue { color: var(--warn, #b45309); }
.foreshadow-kg-suggest { margin-top: 8px; padding: 8px 10px; border: 1px dashed var(--border); border-radius: 8px; }
.foreshadow-kg-suggest p { margin: 0 0 4px; }
.foreshadow-kg-suggest-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 2px 0; }
.foreshadow-kg-title { font-size: var(--fs-sm); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.story-cards-panel { margin-bottom: 24px; padding: 20px; border: 1px solid var(--border); border-top: 2px solid var(--accent); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.story-cards-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }
.story-cards-head h3 { margin-top: 4px; font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; }
.story-cards-hint { margin-top: 6px; max-width: 72ch; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.7; }
.story-cards-summary { display: flex; align-items: center; gap: 10px; white-space: nowrap; }
.card-group { margin-top: 14px; border-top: 1px solid var(--border); }
.card-group-head { display: flex; align-items: center; gap: 10px; padding: 12px 2px; cursor: pointer; list-style: none; }
.card-group-head::-webkit-details-marker { display: none; }
.card-group-head::before { content: "▸"; display: inline-block; color: var(--accent-ink); font-size: var(--fs-2xs); transition: transform 160ms var(--ease-out-quart); }
.card-group[open] > .card-group-head::before { transform: rotate(90deg); }
.card-group-title { font-weight: 700; font-size: var(--fs-sm); }
.card-group-count { color: var(--fg-muted); font-family: var(--font-mono); font-size: var(--fs-2xs); }
.card-group-body { display: flex; flex-direction: column; gap: 8px; padding: 0 0 14px 18px; }
.story-cards-empty { color: var(--fg-muted); font-size: var(--fs-xs); }
.story-card { border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--bg); }
.story-card.disabled { opacity: .62; }
.story-card-head { display: flex; align-items: center; gap: 10px; padding: 11px 14px; cursor: pointer; list-style: none; border-radius: var(--radius-md); transition: background .13s ease; }
.story-card-head:hover { background: var(--bg-sunken); }
.story-card-head::-webkit-details-marker { display: none; }
.story-card-head::before { content: "▸"; display: inline-block; color: var(--accent-ink); font-size: var(--fs-3xs); transition: transform 160ms var(--ease-out-quart); }
.story-card[open] > .story-card-head::before { transform: rotate(90deg); }
.story-card-title { font-weight: 600; }
.story-card-body { padding: 4px 12px 14px; border-top: 1px dashed var(--border); }
.story-card-enable { display: flex; align-items: center; gap: 8px; margin: 10px 0 12px; color: var(--fg-muted); font-size: var(--fs-xs); cursor: pointer; }
.card-field-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px; margin-top: 10px; }
.card-field-grid .card-field.wide { grid-column: 1 / -1; }
.card-field textarea.input { min-height: 58px; resize: vertical; line-height: 1.6; }
.custom-field-list { display: flex; flex-direction: column; gap: 8px; margin: 10px 0; }
.custom-field-row { display: grid; grid-template-columns: 168px minmax(0, 1fr) auto; gap: 8px; align-items: start; }
.custom-field-row textarea.input { min-height: 52px; resize: vertical; line-height: 1.6; }
.card-ref { margin-top: 6px; }
.card-ref-panel { margin-top: 8px; padding: 14px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--bg-elev); }
.card-ref-hint { margin-bottom: 10px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.card-ref-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.card-ref-preview { margin-top: 10px; }
.card-ref-preview p { margin-top: 4px; max-height: 96px; overflow: auto; padding: 8px 10px; border: 1px solid var(--border); background: var(--bg); font-size: var(--fs-xs); line-height: 1.7; white-space: pre-wrap; }
.card-ref-actions { display: flex; gap: 8px; margin-top: 10px; }
.story-card-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }
.story-card-summary { margin-top: 10px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.7; }
.story-card-edit-modal { position: relative; width: min(760px, 100%); max-height: 86vh; overflow: auto; }
@media (max-width: 900px) {
  .card-field-grid { grid-template-columns: 1fr; }
  .custom-field-row { grid-template-columns: 1fr; }
  .card-ref-grid { grid-template-columns: 1fr; }
  .story-cards-head { flex-direction: column; }
  .author-panel-head { flex-direction: column; }
  .foreshadow-row { grid-template-columns: 1fr; }
}

.production-grid { display: grid; grid-template-columns: 290px minmax(0, 1fr); gap: 24px; align-items: start; }
.production-controls { min-width: 0; padding: 20px; border: 1px solid var(--border); border-top: 2px solid var(--accent); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); }
.generation-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 18px; }
.reference-field { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--border); }
/* 三个按钮：窄容器（左栏 290px）下必须能换行，不能把第一列压成 0。
   此前用 `minmax(0,1fr) auto auto`，960px 视口时第一列被压到 0px，
   「生成 N 段」按钮宽度只剩 31px、标签被裁切且被右侧按钮覆盖。 */
.generation-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 22px; }
.generation-actions .btn { flex: 1 1 auto; min-width: 96px; white-space: nowrap; }
.author-run-result { margin-top: 12px; padding: 12px 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--bg-elev); }
.author-run-line { font-size: var(--fs-xs); color: var(--fg-muted); line-height: 1.7; }
.author-run-issues { margin: 8px 0 0; padding-left: 18px; font-size: var(--fs-xs); line-height: 1.7; }
.author-run-issues .error { color: var(--danger, #c0392b); }
.author-run-issues .warn { color: var(--warning, #b7791f); }
.author-run-issues .ok { color: var(--success, #2f855a); }
.back-step { margin-top: 8px; padding-left: 0; }
.generation-notice { margin-top: 16px; }
.manuscript-stage { position: relative; min-width: 0; min-height: 520px; display: flex; flex-direction: column; border: 1px solid var(--border); border-top: 3px solid var(--accent); border-radius: var(--radius-lg); background: var(--bg-elev); box-shadow: var(--shadow-sm); transition: border-color 220ms var(--ease-out-quart); overflow: hidden; }
.manuscript-stage::before { content: ""; position: absolute; top: 104px; bottom: 48px; left: 22px; width: 1px; background: var(--accent-line); }
.manuscript-stage.streaming { border-color: var(--accent-line); }
.proof-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 20px 24px 16px; border-bottom: 1px solid var(--border); }
.proof-head h3 { margin-top: 4px; font-family: var(--font-display); font-size: var(--fs-3xl); font-weight: 600; }
.proof-tools { display: flex; align-items: center; gap: 12px; }
.proof-count { color: var(--fg-muted); font-family: var(--font-mono); font-size: var(--fs-2xs); white-space: nowrap; }
.proof-status { display: flex; align-items: center; gap: 8px; padding: 9px 24px; border-bottom: 1px solid var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); font-size: var(--fs-xs); }
.proof-status-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); animation: proof-pulse 1.4s ease-in-out infinite; }
.manuscript-stage .proof-text { flex: 1; width: 100%; max-width: 76ch; max-height: min(62vh, 680px); padding: 26px 32px 32px 46px; background: transparent; border-radius: 0; font-size: var(--fs-xl); line-height: 2.1; letter-spacing: .015em;
  /* 卡片里不再套一层滚动框：折叠时靠底部渐隐截断，展开后整段交给页面滚动 */
  overflow: hidden;
  -webkit-mask-image: linear-gradient(to bottom, #000 90%, transparent 100%);
  mask-image: linear-gradient(to bottom, #000 90%, transparent 100%);
}
.manuscript-stage .proof-text.expanded {
  max-height: none;
  overflow: visible;
  -webkit-mask-image: none;
  mask-image: none;
}
.proof-empty { flex: 1; min-height: 330px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 32px; text-align: center; }
.proof-empty strong { font-family: var(--font-display); font-size: var(--fs-3xl); }
.proof-empty p { margin: 0 0 8px; color: var(--fg-muted); font-size: var(--fs-sm); }
.proof-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: auto; padding: 10px 24px; border-top: 1px solid var(--border); color: var(--fg-faint); font-size: var(--fs-3xs); letter-spacing: .08em; }
.generation-history { border-top: 1px solid var(--border-strong); }
.generation-history .segment-entry { padding: 20px 0; }
.generation-history .seg-text { padding: 18px 0; border-top: 1px solid var(--border); border-radius: 0; background: transparent; }
@keyframes proof-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .3; } }
@media (max-width: 1050px) { .production-grid { grid-template-columns: 248px minmax(0, 1fr); gap: 18px; } }
@media (max-width: 900px) { .production-grid { grid-template-columns: 1fr; } .production-controls { max-width: none; } }
@media (prefers-reduced-motion: reduce) { .proof-status-dot { animation: none; } }

.live-box {
  /* 阅读区默认给足高度（随视口自适应），长文不再被 360px 小框憋住 */
  max-height: min(62vh, 820px);
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--bg-sunken);
  border-radius: var(--radius-md);
  padding: 18px 20px;
  line-height: 2;
  font-size: var(--fs-md);
}
.live-box.expanded,
.seg-text.expanded {
  max-height: none;
}
.seg-text {
  width: 100%;
  /* 折叠时只露约 6 行，用渐隐提示「下面还有」；不再给每段一个独立滚动条 */
  max-height: 13em;
  overflow: hidden;
  position: relative;
  background: var(--bg-sunken);
  border-radius: var(--radius-md);
  padding: 16px 18px;
  line-height: 2;
  font-size: var(--fs-md);
}
.seg-text.expanded {
  max-height: none;
  overflow: visible;
}
.generation-history .seg-text::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3.2em;
  background: linear-gradient(to bottom, transparent, var(--bg-elev));
  pointer-events: none;
}
.generation-history .seg-text.expanded::after {
  display: none;
}
.seg-meta {
  font-size: var(--fs-xs);
  font-variant-numeric: tabular-nums;
}
/* 手动改正文：编辑区占满整行，长文可纵向拉伸 */
.seg-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}
.seg-edit-input {
  width: 100%;
  min-height: 220px;
  max-height: 62vh;
  resize: vertical;
  line-height: 1.85;
}
.seg-edit-hint {
  margin: 0;
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.seg-save-note {
  margin: 0;
  width: 100%;
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--ok);
}
.seg-save-note.bad {
  color: var(--warn);
}

/* ---------- 章节素材脚注：默认只一行入口，展开才列来源 ---------- */
.seg-footnote {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.seg-footnote-toggle {
  align-self: flex-start;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.seg-footnote-toggle:hover {
  color: var(--accent);
}
.seg-footnote-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.seg-footnote-item {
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
.seg-footnote-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.seg-footnote-title {
  color: var(--fg);
  text-align: left;
}
.seg-footnote-title:hover {
  color: var(--accent);
}
.seg-footnote-jump {
  font-size: var(--fs-3xs);
  color: var(--fg-muted);
}
.seg-footnote-jump:hover {
  color: var(--accent);
}
.seg-footnote-summary {
  margin: 0;
  padding-top: 4px;
  border-top: 1px dashed var(--border);
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
  line-height: 1.7;
}
.seg-footnote-meta {
  color: var(--fg-muted);
  font-size: var(--fs-3xs);
}
.seg-footnote-link {
  color: var(--accent);
  font-size: var(--fs-3xs);
  text-decoration: none;
}
.seg-footnote-link:hover {
  text-decoration: underline;
}

/* ---------- 硬冲突检查：左侧色条 + 一行摘要，不用整块红底压字 ---------- */
.conflict-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.conflict-item {
  padding: 12px 14px 12px 16px;
  border: var(--border-w) solid var(--border);
  border-left: 3px solid var(--danger);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.conflict-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.conflict-seg {
  color: var(--danger);
  font-size: var(--fs-xs);
  font-weight: 700;
}
.conflict-entity {
  font-size: var(--fs-sm);
  font-weight: 600;
}
.conflict-message {
  margin: 6px 0 0;
  color: var(--fg);
  font-size: var(--fs-sm);
  line-height: 1.7;
}
.conflict-proof {
  margin: 4px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.conflict-inactive {
  margin-top: 10px;
  padding: 8px 12px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.conflict-inactive summary {
  cursor: pointer;
  color: var(--warn);
  font-weight: 600;
}
.conflict-inactive-row {
  margin-top: 6px;
}
.local-rewrite {
  width: 100%;
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px dashed var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.local-rewrite-notice {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  /* 回执可能带多行（已改写 + 后端提示），保留换行，不挤成一段。 */
  white-space: pre-line;
}
/* 定向返修：不套框，只用一条虚线分隔和左侧细线标出每条规则 */
.targeted-repair {
  width: 100%;
  margin-top: 8px;
  padding: 10px 0 2px;
  border-top: 1px dashed var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.repair-status {
  margin: 0;
  font-size: var(--fs-xs);
  line-height: 1.65;
}
.repair-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.repair-head strong {
  font-size: var(--fs-sm);
}
.repair-issues {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.repair-issues li {
  padding: 8px 0 8px 12px;
  border-left: 2px solid var(--accent-line);
}
.repair-issue-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.repair-issue-head strong {
  font-size: var(--fs-sm);
}
.repair-issues p {
  margin: 4px 0 0;
  font-size: var(--fs-xs);
  line-height: 1.65;
}
.repair-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.repair-hint {
  font-size: var(--fs-xs);
}
.local-candidates {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.local-candidate {
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  cursor: pointer;
}
.local-candidate:hover:not(:disabled) {
  border-color: var(--accent);
}
.local-candidate-range {
  font-weight: 600;
  font-size: var(--fs-xs);
}
.local-candidate-reason {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.local-candidate-preview {
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--fg);
}
.btn.sm,
.input.sm {
  font-size: var(--fs-xs);
  padding: 5px 10px;
}
.input.sm {
  width: auto;
  padding: 4px 8px;
}
.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--gap);
}
/* ---------- 前情预检 ---------- */
/* 分层配色按**优先级**编码：越不会被裁的层用越重的色。
   朱红 = 主线（最高优先，永不被裁）· 蓝 = 近情（覆盖下限，不被裁）
   · 灰 = 卷情（唯一会被预算丢掉的层）——颜色本身就在讲「谁可能消失」。 */
.prior {
  margin-top: var(--gap);
  border: var(--border-w) solid var(--border);
  border-left: 4px solid var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
  overflow: hidden;
}
.prior.warn {
  border-left-color: var(--warn);
}
.prior.err {
  border-left-color: var(--danger);
}
.prior-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 10px 4px 4px;
}
.prior-toggle {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font: inherit;
  text-align: left;
  background: none;
  border: none;
  color: var(--fg);
  cursor: pointer;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
}
.prior-toggle:hover {
  background: var(--bg-sunken);
}
.prior-toggle .caret {
  display: inline-block;
  transition: transform 0.15s ease;
  color: var(--fg-faint);
  font-size: var(--fs-sm);
}
.prior-toggle .caret.open {
  transform: rotate(90deg);
}
.prior-title {
  font-weight: 800;
  font-size: var(--fs-sm);
}
.prior-stat {
  font-size: var(--fs-xs);
}
.prior-stat.prior-err {
  color: var(--danger);
}
/* 读取中的一行字：转圈 + 秒数，长等待时换成「仍在组装」的措辞 */
.prior-stat.prior-wait {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg-muted);
}
.prior-loading {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  flex-wrap: wrap;
  padding: 6px 0 2px;
}
.prior-loading-text {
  flex: 1 1 240px;
  min-width: 0;
  font-size: var(--fs-sm);
}
.prior-loading-text p {
  margin: 2px 0 0;
  font-size: var(--fs-xs);
}
.skeleton-lines {
  flex: 1 1 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 4px;
}
.skeleton-lines span {
  height: 10px;
  border-radius: var(--radius-full);
  background: linear-gradient(
    90deg,
    var(--bg-sunken) 0%,
    var(--border) 50%,
    var(--bg-sunken) 100%
  );
  background-size: 200% 100%;
  animation: skeleton-shimmer 1.4s linear infinite;
}
@keyframes skeleton-shimmer {
  from {
    background-position: 200% 0;
  }
  to {
    background-position: -200% 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .skeleton-lines span {
    animation: none;
  }
}
.prior-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.prior-refresh {
  font: inherit;
  font-size: var(--fs-xs);
  font-weight: 600;
  flex: none;
  background: none;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-full);
  color: var(--fg-muted);
  padding: 4px 12px;
  cursor: pointer;
}
.prior-refresh:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent-ink);
}
.prior-refresh:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.prior-body {
  padding: 4px 16px 18px;
  border-top: var(--border-w) solid var(--border);
  display: flex;
  flex-direction: column;
  gap: var(--gap-md);
}
.prior-body > .notice {
  margin: 0;
}

/* 预算条：按层堆叠 */
.bar-wrap {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}
.bar {
  display: flex;
  height: 14px;
  border-radius: var(--radius-full);
  overflow: hidden;
  background: var(--bg-sunken);
  border: var(--border-w) solid var(--border);
}
.bar.over {
  border-color: var(--danger);
}
.bar-seg {
  height: 100%;
  /* flex:none 是必须的——默认的 flex-shrink 会把超预算的条按比例压回 100%，
     于是「超出预算」这件事实在图上被抹平，只剩数字还诚实。 */
  flex: none;
  transition: width 0.2s ease;
}
.bar-rest {
  height: 100%;
  flex: none;
  background: var(--bg-sunken);
}
.over-mark {
  color: var(--danger);
  font-weight: 700;
}
.swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
  flex: none;
}
.bar-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}
.bar-legend .lg {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}
.bar-legend b {
  color: var(--fg);
}

/* 分层配色（优先级梯度） */
.l-spine {
  background: var(--accent);
}
.l-recent {
  background: var(--info);
}
.l-volume {
  background: var(--fg-faint);
}
.l-other {
  background: var(--border-strong);
}
.layer-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
  margin-right: 7px;
  vertical-align: baseline;
}

/* 构成表 */
.prior-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-xs);
}
.prior-table th {
  text-align: left;
  font-weight: 700;
  color: var(--fg-faint);
  padding: 6px 10px 6px 0;
  border-bottom: var(--border-w) solid var(--border);
  white-space: nowrap;
}
.prior-table td {
  padding: 8px 10px 8px 0;
  border-bottom: var(--border-w) solid var(--border);
  vertical-align: top;
  overflow-wrap: anywhere;
}
.prior-table tr:last-child td {
  border-bottom: none;
}
.prior-table td:first-child {
  white-space: nowrap;
}

.prior-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-sm);
}
.proof {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  padding-top: 4px;
}
.proof-line {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap-sm);
}
.blk-head {
  color: var(--fg-faint);
  font-weight: 700;
}

.style-block {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
  padding-top: 4px;
}
.style-sample {
  display: block;
  margin-top: 4px;
  font-size: var(--fs-xs);
  word-break: break-all;
}
/* 下发正文用 pre：等宽 + 保留换行，一眼看出系统提示里的真实排版。
   限高可滚，避免 20 行统计把面板撑爆。 */
.style-text {
  margin: 0;
  padding: 10px 12px;
  max-height: 220px;
  overflow: auto;
  font-size: var(--fs-xs);
  line-height: 1.65;
  white-space: pre-wrap;
  color: var(--fg);
  background: var(--bg-sunken, rgba(0, 0, 0, 0.03));
  border: 1px solid var(--border);
  border-radius: 6px;
}

/* ---------- 生成质量回执 ---------- */
/* 一条回执 = 一行「标题 + 事实」 + 一句结论 + 可选折叠依据。
   不新增任何颜色：色级复用 .notice 的 info / warn（既有语义 token），
   这里只加排版。标题用文字而非图标传达状态，灰度/色弱下照样读得出来。
   注意：折叠区文字一律继承 notice 的前景色，**不用 .faint / opacity** ——
   它们在 --warn-soft、--info-soft 这种浅底上达不到 AA 对比度。 */
.quality-list {
  margin-top: var(--gap);
  gap: var(--gap-sm);
}
.quality-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.quality-head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
}
.quality-title {
  font-size: var(--fs-sm);
  font-weight: 700;
  color: inherit;
}
.quality-fact {
  font-size: var(--fs-xs);
  color: inherit;
}
.quality-body {
  font-size: var(--fs-sm);
  line-height: 1.7;
  color: inherit;
}
.quality-detail > summary {
  cursor: pointer;
  font-size: var(--fs-xs);
  font-weight: 600;
  color: inherit;
  list-style-position: outside;
}
.quality-detail > summary:hover {
  text-decoration: underline dotted;
}
.quality-detail ul {
  margin: 6px 0 0;
  padding-left: 20px;
  font-size: var(--fs-xs);
  line-height: 1.7;
  color: inherit;
}

/* 一致性待复核：每条右侧一个「确认无误」按钮；确认后整行置灰。 */
.ack-row {
  display: flex;
  align-items: flex-start;
  gap: var(--gap-sm);
  justify-content: space-between;
}
.ack-row.acked {
  opacity: 0.55;
}
.ack-row.acked .ack-text {
  text-decoration: line-through;
}
.ack-text {
  flex: 1 1 auto;
  overflow-wrap: anywhere;
}
.ack-btn {
  flex: 0 0 auto;
  white-space: nowrap;
}

@media (max-width: 720px) {
  .grid-2 { grid-template-columns: 1fr; }
  .step { flex: 0 0 108px; }
  .title-input { min-width: 0; }
  .action-notice { align-items: flex-start; }
  .generation-heading { align-items: flex-start; flex-direction: column; }
  .proof-head { flex-direction: column; }
  .proof-tools { width: 100%; justify-content: space-between; }
  .manuscript-stage::before { display: none; }
  .manuscript-stage .proof-text { padding: 22px; }
  .prior-table td:last-child,
  .prior-table th:last-child { display: none; }
}

/*
 * 整页滚动（2026-11-26 改）。
 *
 * 改造前：`.workspace-page` 锁死 `calc(100vh - 146px)`，`.workspace-scroll`
 * 内部 `overflow-y: auto` —— 形成嵌套滚动。实测 960×632 视口下内层只剩
 * 266px 高，抽屉里的长内容（设定卡、章纲、图谱）要在小框里滚，底部按钮
 * 常常看不见，且滚轮到底后不会带动外层。
 *
 * 现在：不再锁高度，整页随文档自然滚动。抬头与分页导航仍 `flex: none`
 * 保持不参与拉伸（窄屏下它们本来就在文档流里）。
 */
@media (min-width: 881px) {
  .workspace-page {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .workspace-page > .page-head,
  .workspace-page > .notice,
  .workspace-page > .stepper,
  .workspace-page > .row,
  .workspace-page > .workspace-loading,
  .workspace-page > .state-panel {
    flex: none;
  }
  .workspace-page > .page-head {
    margin-bottom: 10px;
  }
  /* 抬头与分页导航收紧：把纵向空间让给内容 */
  .workspace-head {
    padding-bottom: 12px;
  }
  .workspace-head .title-click {
    font-size: var(--fs-5xl);
  }
  .stepper {
    margin-bottom: 12px;
  }
  /* 内容区不再自己滚：交给文档滚动，避免嵌套滚动 */
  .workspace-scroll {
    flex: 1;
    min-height: 0;
    overflow: visible;
  }
}
/* 常规笔记本高度优先保内容：抬头说明文字让位 */
@media (min-width: 881px) and (max-height: 900px) {
  .workspace-head > p {
    display: none;
  }
}

/* 阶段 D：导出成品面板 */
.export-panel {
  display: flex;
  flex-direction: column;
  gap: var(--gap);
}
.export-panel-formats {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.export-panel-formats label,
.export-panel-ai label {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}
.export-panel-ai .hint {
  margin-top: 4px;
}
.export-panel-checks {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.export-panel-status {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.export-panel-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.export-panel-check {
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  padding: 8px 10px;
}
.export-panel-check-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.export-panel-items {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.export-panel-error {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--danger);
  flex-wrap: wrap;
}
.export-panel-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  justify-content: flex-end;
  flex-wrap: wrap;
}
.export-panel-spacer {
  flex: 1 1 auto;
}
</style>
