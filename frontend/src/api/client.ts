// 极简 fetch 客户端：封装后端全部端点，统一错误解析。
// 走相对路径 /api，由 Vite dev proxy 转发到 FastAPI :8000。

import type {
  EnsembleChoice,
  EnsembleOffer,
  ChapterState,
  PlanChoice,
  CharacterDeepStartResponse,
  CharacterDeepStatus,
  CharacterMapResponse,
  CharacterMapSaveResponse,
  StyleEngineRunResponse,
  StyleEngineStatus,
  ActionProposalCreateRequest,
  ActionProposalListResponse,
  ActionProposalOut,
  AlertsResponse,
  AssistantActionRequest,
  AssistantAnalyzeLogsRequest,
  AssistantApplyResult,
  AssistantApplySelectedResponse,
  AssistantAuditCorpusRequest,
  AssistantAuditRequest,
  AssistantAuditResponse,
  AssistantCleanCorpusRequest,
  AssistantCleanCorpusResponse,
  AssistantDiagnoseRequest,
  AssistantDiagnoseResponse,
  AssistantInvokeGenerationRequest,
  AssistantInvokeGenerationResult,
  AssistantMemoryListResponse,
  AssistantProposalActionResponse,
  AssistantProposalCreate,
  AssistantProposalCreateResponse,
  AssistantProposalDetailResponse,
  AssistantProposalListResponse,
  AssistantProposalStatus,
  AssistantPromptVersionsResponse,
  AssistantPromptsActiveResponse,
  AssistantQaRequest,
  AssistantQaResponse,
  AssistantSuggestionsResponse,
  AssistantChatStreamEvent,
  AssistantRestoreRequest,
  AssistantRestoreResult,
  AssistantRollbackBatchRequest,
  AssistantRollbackBatchResult,
  AssistantRollbackRequest,
  AssistantRollbackResult,
  AssistantRunDetailResponse,
  AssistantRunListResponse,
  AssistantSnapshotGroupListResponse,
  AssistantSnapshotListResponse,
  AssistantVersionDiffResponse,
  AssistantVersionListResponse,
  AssistantReviewRecord,
  AttachmentCleaningPreview,
  AuthorRunResult,
  BookDigest,
  BookDigestListResponse,
  BookDigestStartRequest,
  BookDigestStartResponse,
  BookDigestReviewDecision,
  BookDigestReviewResponse,
  BookDigestVerify,
  DeslopMode,
  DeslopExemptions,
  DeslopRerunResult,
  OutlineProposal,
  ChapterOutlineApplyRequest,
  ChapterOutlineDraftRequest,
  ChapterOutlineDraftResponse,
  ChapterOutlineListResponse,
  ChapterOutlinePutRequest,
  ChapterOutlineWriteResponse,
  CharacterCard,
  CharacterCardGenerateResponse,
  CharacterCardListResponse,
  CharacterCardsBatchResponse,
  CharacterDetail,
  CharacterTemplateDetail,
  CharacterTemplateListResponse,
  CharacterTemplateStartRequest,
  CharacterTemplateStartResponse,
  ChunkOut,
  CultivationPlanResponse,
  CultivationProfile,
  DimensionCandidate,
  DistillJob,
  DistillJobListResponse,
  DistillPlanResponse,
  DistillStartResponse,
  LensArchiveResponse,
  ExpertQuestions,
  ForeshadowCreateRequest,
  ForeshadowEntry,
  ForeshadowImportResponse,
  ForeshadowListResponse,
  ForeshadowPlanResponse,
  ForeshadowPatchRequest,
  GenreMethodPack,
  GenrePackMergeExplain,
  GenrePackResearchResponse,
  GenrePackStatus,
  GenerateLoopResult,
  GeneratePlan,
  GenerateResult,
  GenerationOut,
  GenerationEditResult,
  GenerationImpactPreview,
  GenerationStatus,
  GenerateStreamDoneMeta,
  GenerationStageEvent,
  Graph,
  KgRebuildResult,
  KgBibleApplyResult,
  KgBibleRevisionListItem,
  KgCharacterEditResult,
  KgCharacterRenameResult,
  KgBackfillResponse,
  KgRecoverResponse,
  KgStoryTimelineResponse,
  KgWorldviewResponse,
  KgV3BookScopeResponse,
  KgV3Character,
  KgV3ExemptRequest,
  KgV3JudgeFindingsResponse,
  KgV3StyleWarningsResponse,
  KgV3WorkerStatus,
  KgV3CorpusWindowsResponse,
  KgV3EventsResponse,
  AutoRepairResult,
  ChapterOpeningResult,
  GenerationSentencesResponse,
  WritingProgress,
  KgV3Relation,
  KgV3Slice,
  LlmConfig,
  LlmConfigIn,
  LlmLocalModelsResponse,
  LlmTestIn,
  LlmTestResult,
  MaterialCreateRequest,
  MaterialJobListResponse,
  MaterialPatchRequest,
  MaterialResearchJob,
  MaterialToc,
  ProjectMaterial,
  ProjectMaterialListResponse,
  NovelOut,
  NarrativeTiersResponse,
  DungeonUnit,
  DungeonsState,
  PlotBible,
  PlotTimelineState,
  PowerSystemDef,
  PowerSystemGenerateResponse,
  PowerSystemState,
  PowerTier,
  PremiseProposal,
  ProjectCreate,
  OutlineQaApplyResult,
  OutlineQaAuditReport,
  OutlineQaDedupPlan,
  OutlineQaGateResult,
  OutlineQaJob,
  OutlineQaReportBundle,
  ProjectOut,
  ProjectPatch,
  StoryPlanResponse,
  StoryGraphResponse,
  ProjectSummary,
  RegenerateStreamDoneMeta,
  Reminders,
  RoleplayCharactersResponse,
  RoleplayChatResult,
  RoleplayMessage,
  StyleDistillApplyRequest,
  StyleDistillDetail,
  StyleNarrativeConflictsResponse,
  TierGenerateResponse,
  StyleDistillListResponse,
  StyleRepairPlan,
  SearchHit,
  StoryCardCreateRequest,
  StoryCardListResponse,
  StoryCardOut,
  StoryCardPatchRequest,
  StoryCardSyncResponse,
  UploadResult,
  WizardAnswerRequest,
  WizardAnswerResponse,
  WizardRoleChatResponse,
  WizardRunResponse,
  WizardNoticeListResponse,
  WizardMessageListResponse,
  WizardSayResponse,
  ToolInvocationList,
  WorkflowState,
  WorldBackgroundGenerateRequest,
  WorldBackgroundGenerateResponse,
  WorldBackgroundResponse,
  WorldBackgroundSaveRequest,
  WizardStateResponse,
  WebSearchConfig,
  WebSearchConfigIn,
  WebSearchTestResult,
  DiagnosticsReport,
  DiagnosticsBackup,
  DiagnosticsBackupList,
  DiagnosticsRunDetail,
  DiagnosticsRunActionResult,
  DiagnosticsBackupPreview,
  DiagnosticsBackupRestoreResult,
  UsageConfig,
  UsageConfigIn,
  UsageSummary,
  EvalRunDetail,
  EvalRunIn,
  EvalRunListResponse,
  AuthorialContractResponse,
  AuthorialChapterPolicyRequest,
  AuthorialDecisionRequest,
  AuthorialEntryCreateRequest,
  AuthorialShadowReport,
  ExportBookOpts,
  PreflightReport,
  VoiceCard,
  SceneType,
} from "./types";

const BASE = "/api";

export class WritingCancelled extends Error {
  constructor() {
    super("已取消本次写作");
  }
}

export class ApiError extends Error {
  status: number;
  /**
   * 后端 FastAPI 的原始 `detail`。
   *
   * 多数端点是字符串；但漂移 409 返回的是结构化 dict
   * （`{error:"stale", message, expected_hash, current_hash, hint}`），
   * 界面要把它和「状态机拒绝」的 409 区分开，所以这里保留原始对象，
   * 不退化成 "[object Object]"。
   */
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail === undefined ? message : detail;
  }
}

/** 时间线写前闸门的三种 409 状态；界面据此给一键动作。 */
export type PlanGateStatus = "needs_planning" | "needs_review" | "plan_exhausted";

/** 登录态（`GET /api/auth/session`）。`auth_enabled=false` = 后端没设口令，不用登录。 */
export interface AuthSession {
  authenticated: boolean;
  auth_enabled?: boolean;
  expires_at: string | null;
}

/** 登录成功回执（`POST /api/auth/login`）。token 只在 HttpOnly cookie 里，不回前端。 */
export interface LoginResult {
  ok: boolean;
  expires_at: string;
}

/** 从 409 detail 里取时间线闸门状态；不是这三种就返回 null。 */
export function planGateStatus(err: unknown): PlanGateStatus | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = err.detail;
  if (!detail || typeof detail !== "object") return null;
  const status = (detail as { status?: unknown }).status;
  return status === "needs_planning" ||
    status === "needs_review" ||
    status === "plan_exhausted"
    ? status
    : null;
}

/**
 * 401 统一处理：后端开了登录门锁（`APP_PASSWORD`）之后，任何一次请求都可能
 * 因为会话过期变成 401。三处 fetch 都走这里，别各自写一份。
 *
 * 真正的「跳登录页」由 router 注册的钩子做（`router/index.ts`），client 不 import
 * router —— 那会绕成循环依赖。
 */
type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

/** 注册 401 钩子（由 router 在启动时调用一次）。传 null 取消注册。 */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

function notifyUnauthorized(): void {
  if (!unauthorizedHandler) return;
  try {
    unauthorizedHandler();
  } catch {
    // 钩子自己抛错不该掩盖原本的 401。
  }
}

/** 单次请求的可选行为。 */
export interface RequestOpts {
  /**
   * 401 时不触发全局跳登录页。
   * 路由守卫自己探会话状态时用：那一步**就是**在判断「要不要去登录页」，
   * 让钩子再跳一次只会撞出重复导航。
   */
  skipAuthRedirect?: boolean;
}

// 短 TTL 读缓存：只缓存高频、体积大、短时间内不会变的 GET。
// `/projects/{id}` 实测能到 14MB（plot_bible + style_narrative），页面来回
// 切换时反复拉它是最明显的卡顿来源。任何写操作都会清空缓存，保证改完
// 回到页面看到的是新数据。
const GET_CACHE_TTL_MS = 60_000;
const getCache = new Map<string, { at: number; data: unknown }>();

function isCacheableGet(path: string, init?: RequestInit): boolean {
  const method = (init?.method ?? "GET").toUpperCase();
  if (method !== "GET") return false;
  return /^\/projects(?:\/\d+)?$/.test(path) || path === "/novels";
}

async function request<T>(path: string, init?: RequestInit, opts: RequestOpts = {}): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  if (isCacheableGet(path, init)) {
    const hit = getCache.get(path);
    if (hit && Date.now() - hit.at < GET_CACHE_TTL_MS) {
      return hit.data as T;
    }
  }
  if (method !== "GET") {
    getCache.clear();
  }

  const res = await fetch(BASE + path, init);
  if (res.status === 401 && !opts.skipAuthRedirect) notifyUnauthorized();
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const raw =
      data && typeof data === "object" && "detail" in data
        ? (data as { detail: unknown }).detail
        : undefined;
    const detail = raw !== undefined ? detailText(raw) : text || `请求没成功（${res.status}）`;
    throw new ApiError(res.status, detail, raw === undefined ? text : raw);
  }
  if (isCacheableGet(path, init)) {
    getCache.set(path, { at: Date.now(), data });
  }
  return data as T;
}

/**
 * 把后端的「写库前阻断」明细翻成一句人话。
 *
 * 实现放在 `utils/blockedDetail.js`（纯函数，可被 node 单测直接跑）；
 * 这里只做 re-export，避免两处各写一份必然漂移。
 */
export { blockedDetailText } from "@/utils/blockedDetail.js";
import { blockedDetailText } from "@/utils/blockedDetail.js";
import { parseDispositionFilename } from "@/utils/preflightDisplay";

/**
 * 把 FastAPI 的 detail 转成可读文本。
 *
 * 三种形状都要处理：字符串（多数端点）、带 message 的对象（漂移 409 的
 * `{error:"stale", message, ...}`，取 message）、pydantic 422 的对象数组
 * （`[{loc, msg}, ...]`，逐条拼 "body.role: Extra inputs are not permitted"）——
 * 直接 String() 数组只会得到 "[object Object]"，等于把后端的拒绝理由丢了。
 */
function detailText(raw: unknown): string {
  if (typeof raw === "string") return raw;
  if (Array.isArray(raw)) {
    return raw
      .map((item) => {
        if (item && typeof item === "object") {
          const loc = (item as { loc?: unknown }).loc;
          const msg = (item as { msg?: unknown }).msg;
          const where = Array.isArray(loc) ? loc.join(".") : "";
          const what = typeof msg === "string" ? msg : JSON.stringify(item);
          return where ? `${where}: ${what}` : what;
        }
        return String(item);
      })
      .join("；");
  }
  if (raw && typeof raw === "object") {
    // 写库前阻断（连续性/篇幅/章号）：结构里没有 message，必须按类型拼。
    const blocked = blockedDetailText(raw as Record<string, unknown>);
    if (blocked) return blocked;
    if ("message" in raw) {
      const m = (raw as { message: unknown }).message;
      if (typeof m === "string" && m) return m;
    }
  }
  return String(raw);
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/**
 * 流式端点非 2xx：把 FastAPI 的 detail 读出来，别退化成「HTTP 409」。
 *
 * `/generate-stream` 与 `/regenerate-stream` 在开流前就可能被时间线闸门拒绝
 * （`needs_planning` / `needs_review` / `plan_exhausted`），detail 是
 * `{status, message, retry}`。丢掉它，界面只能显示一个没有下一步的 409。
 */
async function streamError(res: Response, fallback: string): Promise<ApiError> {
  let raw: unknown;
  try {
    const text = await res.text();
    const data = text ? safeJson(text) : null;
    raw =
      data && typeof data === "object" && "detail" in data
        ? (data as { detail: unknown }).detail
        : data ?? undefined;
  } catch {
    raw = undefined;
  }
  const message =
    raw === undefined ? `${fallback}（${res.status}）` : detailText(raw);
  return new ApiError(res.status, message, raw);
}

/**
 * 统一读取 SSE（`data: {json}\n\n` 帧），逐帧交给 `onEvent`。
 *
 * 三处流式接口（生成 / 重生成 / 助手讨论）原来各写一份 reader + 帧解析，
 * 任何一处修复（半帧、错误体、空响应体、error 事件）都要改三遍；这里收成
 * 唯一实现。`error` 事件在这里直接抛 ApiError，调用方无需各自分支。
 *
 * 回调自身抛错仍被吞掉（与原实现一致），避免 UI 回调异常打断整个流。
 */
async function streamSse(
  url: string,
  init: RequestInit,
  onEvent: (ev: any) => void,
  errorLabel: string,
): Promise<void> {
  const res = await fetch(url, init);
  // SSE 也需要：会话过期时后端回的是 401（不是流），不跳登录页会一直转圈。
  if (res.status === 401) notifyUnauthorized();
  if (!res.ok) throw await streamError(res, errorLabel);
  if (!res.body) throw new ApiError(500, "这次没有收到内容，请重试");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) !== -1) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const line = frame.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      const payload = line.slice(5).trim();
      let ev: any;
      try {
        ev = JSON.parse(payload);
      } catch {
        continue; // 半帧 / 非 JSON：跳过
      }
      if (ev?.type === "error") {
        const detail = ev && typeof ev === "object" ? ev : undefined;
        const blocked = detail && (detail as { status?: unknown }).status === "blocked";
        const readable = detail ? detailText(detail) : null;
        throw new ApiError(
          blocked ? 422 : 500,
          readable && readable !== "[object Object]"
            ? readable
            : String(ev.message || errorLabel),
          detail,
        );
      }
      try {
        onEvent(ev);
      } catch {
        /* 回调异常不阻断读取（与原实现一致） */
      }
    }
  }
}


function jsonInit(method: string, body?: unknown): RequestInit {
  return {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  };
}

/**
 * 把服务端下发的 endpoint 归一成 client 内部的 path（去掉 /api 前缀）。
 *
 * 两道安全闸门，缺一不可：
 *   1. 只接受**站内相对路径**。绝对 URL（http://…）或协议相对 URL（//host）
 *      一律拒绝 —— 否则一张待确认卡片就能把请求发到任意外部地址。
 *   2. 只接受 /assistant/ 前缀的端点。写操作只可能落在助手自己的命名空间下，
 *      越界说明服务端（或被注入的模型输出）出了错，宁可 400 也不要盲发。
 */
/**
 * 待确认卡片允许回调的站内前缀（批次二放宽）。
 *
 * 卡片端点全部由服务端在 `pending_actions._ENDPOINT_BY_KIND` 里写死，前端
 * 只做**纵深防御**：
 * - 只允许这三个前缀（覆盖回滚 / 版本 / 提案 / 提炼 / 图谱 / 流派研究）；
 * - 显式排除 `/settings/`（密钥类操作永远不走卡片）；
 * - 拒绝协议、双斜杠与 `..`，避免把站内路径拼成外站地址。
 */
const CARD_ENDPOINT_PREFIXES = ["/assistant/", "/projects/", "/genre-packs/"];
const CARD_ENDPOINT_BLOCKED = ["/settings/"];

function assistantEndpointPath(endpoint: string): string {
  const raw = typeof endpoint === "string" ? endpoint.trim() : "";
  if (!raw) throw new ApiError(400, "这张待确认卡片缺少执行地址，已拒绝发送。");
  if (/^[a-z][a-z0-9+.-]*:/i.test(raw) || raw.startsWith("//")) {
    throw new ApiError(400, "这张待确认卡片的执行地址不是站内路径，已拒绝发送。");
  }
  const path = raw.startsWith("/") ? raw : `/${raw}`;
  const stripped = path.startsWith(`${BASE}/`) ? path.slice(BASE.length) : path;
  if (stripped.includes("..")) {
    throw new ApiError(400, "这张待确认卡片的执行地址包含非法路径，已拒绝发送。");
  }
  if (CARD_ENDPOINT_BLOCKED.some((prefix) => stripped.startsWith(prefix))) {
    throw new ApiError(400, "这张待确认卡片的执行地址涉及系统配置，已拒绝发送。");
  }
  if (!CARD_ENDPOINT_PREFIXES.some((prefix) => stripped.startsWith(prefix))) {
    throw new ApiError(400, "这张待确认卡片的执行地址不在允许范围内，已拒绝发送。");
  }
  return stripped;
}

// ---------- 语料 ----------
export const api = {
  auditStory: (pid:number,id:number,revision:string) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}/audit`,jsonInit("POST",{revision})),
  preserveStory: (pid:number,id:number,revision:string,target:string,keep:boolean) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}/preserve`,jsonInit("PUT",{revision,target,keep})),
  tryStory: (pid:number,id:number,revision:string,finding:number,option:number) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}/trial`,jsonInit("POST",{revision,finding,option})),
  storyAutomation: (pid:number,id:number,enabled:boolean,revision:number) =>
    request<import("./storyPlan").StoryRoom>(`/projects/${pid}/story-room/${id}/automation`,jsonInit("PUT",{enabled,revision})),
  storyLinks: (pid:number,id:number,links:import("./storyPlan").StoryEdge[],revision:number) =>
    request<import("./storyPlan").StoryRoom>(`/projects/${pid}/story-room/${id}/links`,jsonInit("PUT",{links,revision})),
  storyReading: (pid:number,id:number,chapter:number) =>
    request<{chapter:number;version:string;excerpt:string}>(`/projects/${pid}/story-room/${id}/reading/${chapter}`),
  storyReader: (pid:number,id:number,body:import("./storyPlan").ReaderVote) =>
    request<import("./storyPlan").StoryRoom>(`/projects/${pid}/story-room/${id}/readers`,jsonInit("POST",body)),
  theatre: (pid: number, before?: number) =>
    request<import("./theatre").Lobby>(`/projects/${pid}/theatre${before ? "?before="+before : ""}`),
  performance: (pid: number, id: number) =>
    request<import("./theatre").Performance>(`/projects/${pid}/theatre/${id}`),
  playRound: (pid: number, body: import("./theatre").TheatreInput) =>
    request<import("./theatre").Performance>(`/projects/${pid}/theatre`, jsonInit("POST", body)),
  previewCheck: (pid: number, tid: number, body: import("./theatre").CheckPreviewRequest) =>
    request<import("./theatre").CheckPreview>(
      `/projects/${pid}/theatre/${tid}/preview-check`, jsonInit("POST", body)),
  /** 跑团检定可选属性/技能（只读 GET；actor 作为 query 编码，旧后端无此端点时前端优雅降级）。 */
  checkOptions: (pid: number, tid: number, actor: string) =>
    request<import("./theatre").CheckOptions>(
      `/projects/${pid}/theatre/${tid}/check-options?actor=${encodeURIComponent(actor)}`),
  theatrePlans: (pid:number, body:{source:number; horizon:number; focus:string; request_id:string}) =>
    request<{source:number;plans:import("./theatre").TheatrePlan[]}>(
      `/projects/${pid}/theatre/plans`, jsonInit("POST", body)),
  // ── 文游分区（B5）：一局 = 一条排演分支 + 若干存档点 ──────────────────
  playSessions: (pid: number) =>
    request<import("./theatre").PlayPartition>(`/projects/${pid}/play/sessions`),
  createPlaySession: (
    pid: number,
    body: { request_id: string; genre: string; mode?: string; title?: string },
  ) =>
    request<{ session: import("./theatre").PlaySession }>(
      `/projects/${pid}/play/sessions`, jsonInit("POST", body)),
  playSession: (pid: number, sid: number) =>
    request<{
      session: import("./theatre").PlaySession;
      performance: import("./theatre").Performance | null;
    }>(`/projects/${pid}/play/sessions/${sid}`),
  bindPlaySession: (pid: number, sid: number, rootId: number) =>
    request<{ session: import("./theatre").PlaySession }>(
      `/projects/${pid}/play/sessions/${sid}/bind`, jsonInit("POST", { root_id: rootId })),
  addPlayCheckpoint: (pid: number, sid: number, turnId: number, label: string) =>
    request<{ session: import("./theatre").PlaySession }>(
      `/projects/${pid}/play/sessions/${sid}/checkpoints`,
      jsonInit("POST", { turn_id: turnId, label })),
  sealPlaySession: (pid: number, sid: number) =>
    request<{ session: import("./theatre").PlaySession }>(
      `/projects/${pid}/play/sessions/${sid}/seal`, jsonInit("POST")),
  // ── 模式工坊：可生成的数值模拟模式包（与旧 5 模式/playSessions 完全分离） ──
  modePacks: () =>
    request<import("./modePacks").ModePackListResponse>("/mode-packs"),
  modePack: (packId: string) =>
    request<{ record: import("./modePacks").ModePackRecord }>(
      `/mode-packs/${encodeURIComponent(packId)}`),
  generateModePack: (body: import("./modePacks").GenerateModePackBody) =>
    request<import("./modePacks").ModePackGenerateResponse>(
      "/mode-packs/generate", jsonInit("POST", body)),
  validateModePack: (packId: string, simulateRuns = 6) =>
    request<import("./modePacks").ModePackValidateResponse>(
      `/mode-packs/${encodeURIComponent(packId)}/validate`,
      jsonInit("POST", { simulate_runs: simulateRuns })),
  simulateModePack: (packId: string, runs = 24,
    strategy: import("./modePacks").SimulationStrategy = "mixed") =>
    request<import("./modePacks").ModePackSimulateResponse>(
      `/mode-packs/${encodeURIComponent(packId)}/simulate`,
      jsonInit("POST", { runs, strategy })),
  enableModePack: (packId: string, revision?: number, simulateRuns = 24) =>
    request<import("./modePacks").ModePackEnableResponse>(
      `/mode-packs/${encodeURIComponent(packId)}/enable`,
      jsonInit("POST", {
        ...(revision !== undefined ? { revision } : {}),
        simulate_runs: simulateRuns,
      })),
  disableModePack: (packId: string) =>
    request<{ ok: boolean; record: import("./modePacks").ModePackRecord }>(
      `/mode-packs/${encodeURIComponent(packId)}/disable`,
      jsonInit("POST", {})),
  // v2 扩展钩子：导出规则包 JSON / 导入为草稿（后端迁移 → 校验 → 自动模拟）
  exportModePack: (packId: string) =>
    request<import("./modePacks").ModePackExportEnvelope>(
      `/mode-packs/${encodeURIComponent(packId)}/export`),
  importModePack: (payload: Record<string, unknown>, simulateRuns = 12) =>
    request<import("./modePacks").ModePackImportResponse>(
      "/mode-packs/import",
      jsonInit("POST", { payload, simulate_runs: simulateRuns })),
  // ── 引擎工坊（阶段三）：受限任务提案 → 隔离 worktree → 门禁 → 人工审批 ─────
  engineWorkshopOverview: () =>
    request<import("./engineWorkshop").EngineWorkshopOverview>("/engine-workshop/overview"),
  engineProposal: (proposalId: string) =>
    request<import("./engineWorkshop").EngineProposal>(
      `/engine-workshop/proposals/${encodeURIComponent(proposalId)}`),
  createEngineProposal: (body: import("./engineWorkshop").CreateEngineProposalBody) =>
    request<import("./engineWorkshop").EngineProposal>(
      "/engine-workshop/proposals", jsonInit("POST", body)),
  runEngineProposal: (proposalId: string, revision: number) =>
    request<import("./engineWorkshop").EngineProposal>(
      `/engine-workshop/proposals/${encodeURIComponent(proposalId)}/run`,
      jsonInit("POST", { revision })),
  approveEngineProposal: (proposalId: string, revision: number, note = "") =>
    request<import("./engineWorkshop").EngineProposal>(
      `/engine-workshop/proposals/${encodeURIComponent(proposalId)}/approve`,
      jsonInit("POST", { revision, note })),
  rejectEngineProposal: (proposalId: string, revision: number, reason: string) =>
    request<import("./engineWorkshop").EngineProposal>(
      `/engine-workshop/proposals/${encodeURIComponent(proposalId)}/reject`,
      jsonInit("POST", { revision, reason })),
  abandonEngineProposal: (proposalId: string, revision: number) =>
    request<import("./engineWorkshop").EngineProposal>(
      `/engine-workshop/proposals/${encodeURIComponent(proposalId)}/abandon`,
      jsonInit("POST", { revision })),
  // ── 创作工坊（写作包 WritingPack v1）：只读写作清单 / 章节视图 / 设定面板 ─────
  writingPacks: () =>
    request<import("./writingPacks").WritingPackListResponse>("/writing-packs"),
  writingPack: (packId: string) =>
    request<{ record: import("./writingPacks").WritingPackRecord }>(
      `/writing-packs/${encodeURIComponent(packId)}`),
  generateWritingPack: (body: import("./writingPacks").GenerateWritingPackBody) =>
    request<import("./writingPacks").GenerateWritingPackResponse>(
      "/writing-packs/generate", jsonInit("POST", body)),
  validateWritingPack: (packId: string) =>
    request<import("./writingPacks").ValidateWritingPackResponse>(
      `/writing-packs/${encodeURIComponent(packId)}/validate`, jsonInit("POST", {})),
  enableWritingPack: (packId: string, projectId: number, revision?: number) =>
    request<import("./writingPacks").EnableWritingPackResponse>(
      `/writing-packs/${encodeURIComponent(packId)}/enable`,
      jsonInit("POST", { project_id: projectId, ...(revision !== undefined ? { revision } : {}) })),
  disableWritingPack: (packId: string, projectId: number) =>
    request<import("./writingPacks").DisableWritingPackResponse>(
      `/writing-packs/${encodeURIComponent(packId)}/disable`,
      jsonInit("POST", { project_id: projectId })),
  writingPackRuntime: (projectId: number) =>
    request<import("./writingPacks").WritingPackRuntime>(
      `/projects/${projectId}/writing-packs/runtime`),
  // ── 模式包局：启用后的自定义模式开局/行动；不影响旧文游分区 ─────────────
  packPlayOverview: (pid: number) =>
    request<import("./modePacks").PackPlayOverview>(
      `/projects/${pid}/pack-play/overview`),
  createPackPlaySession: (
    pid: number, body: import("./modePacks").CreatePackSessionBody,
  ) =>
    request<import("./modePacks").PackSessionView>(
      `/projects/${pid}/pack-play/sessions`, jsonInit("POST", body)),
  packPlaySession: (pid: number, sid: number) =>
    request<import("./modePacks").PackSessionView>(
      `/projects/${pid}/pack-play/sessions/${sid}`),
  packPlayAction: (
    pid: number, sid: number, body: import("./modePacks").PackActionBody,
  ) =>
    request<import("./modePacks").PackSessionView>(
      `/projects/${pid}/pack-play/sessions/${sid}/actions`,
      jsonInit("POST", body)),
  storyRoom: (pid:number, before?:number) =>
    request<import("./storyPlan").StoryRoom>(`/projects/${pid}/story-room${before ? "?before="+before : ""}`),
  storyRound: (pid:number, id:number) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}`),
  decideStoryConsistency: (pid:number,id:number,findingId:string,decision:import("./storyPlan").ConsistencyDecisionKind,note="") =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}/consistency-findings/${encodeURIComponent(findingId)}`,
      jsonInit("PUT",{decision,note})),
  reviewStoryConsistencyRepair: (pid:number,id:number,findingId:string,body:{source_fingerprint:string;candidate_entry:string}) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room/${id}/consistency-findings/${encodeURIComponent(findingId)}/repair-review`,
      jsonInit("POST",body)),
  discussStory: (pid:number, body:import("./storyPlan").StoryRequest) =>
    request<import("./storyPlan").StoryTurn>(`/projects/${pid}/story-room`, jsonInit("POST",body)),
  startDeepStoryPlan: (pid:number, body:import("./storyPlan").StoryRequest) =>
    request<import("./storyPlan").DeepStoryJob>(`/projects/${pid}/story-room/deep`, jsonInit("POST",{...body,confirm_deep_planning:true})),
  deepStoryPlanJob: (pid:number, jobId:number) =>
    request<import("./storyPlan").DeepStoryJob>(`/projects/${pid}/story-room/deep/${jobId}`),
  resumeDeepStoryPlan: (pid:number, jobId:number) =>
    request<import("./storyPlan").DeepStoryJob>(`/projects/${pid}/story-room/deep/${jobId}/resume`, jsonInit("POST",{})),
  adoptStory: (pid:number, id:number, applyChapterOutline=false) =>
    request<import("./storyPlan").StoryRoom>(`/projects/${pid}/story-room/${id}/apply`, jsonInit("POST",{confirm:true,apply_chapter_outline:applyChapterOutline})),
  reviewThread: (pid:number, id:number, index:number) =>
    request<import("./storyPlan").StoryReview>(`/projects/${pid}/story-room/${id}/review/${index}`,jsonInit("POST",{})),
  outlineRoom: (pid: number, start: number, count: number, before?: number) =>
    request<import("./types").OutlineRoom>(`/projects/${pid}/outline-room?start=${start}&count=${count}${before ? "&before=" + before : ""}`),
  outlineRound: (pid: number, id: number) =>
    request<import("./types").OutlineDiscussion>(`/projects/${pid}/outline-room/${id}`),
  discussOutline: (pid: number, body: {
    request_id: string; parent_id?: number; start: number; count: number; base: string;
    mode: import("./types").OutlineMode; message: string; focus?: number; restart: boolean;
    arc?: string; entries?: import("./types").OutlineBeat[];
  }) => request<import("./types").OutlineDiscussion>(`/projects/${pid}/outline-room`, jsonInit("POST", body)),
  adoptOutline: (pid: number, id: number) =>
    request<import("./types").OutlineTurn>(`/projects/${pid}/outline-room/${id}/apply`, jsonInit("POST", {confirm:true})),
  reviewEdit: (pid: number, gid: number, version: string, target: number) =>
    request<{ item: import("./types").EditReviewResult }>(
      `/projects/${pid}/generations/${gid}/revisions/review-edit`,
      jsonInit("POST", { source_version: version, target_id: target })),
  listRevisions: (pid: number, gid: number, before?: number) =>
    request<{items: import("./types").RevisionCandidate[]; before_id: number | null}>(
      `/projects/${pid}/generations/${gid}/revisions${before ? '?before_id=' + before : ''}`),
  proposeRevision: (pid: number, gid: number, body: {
    request_id: string; base_version: string; instruction: string; text?: string;
  }) => request<{item: import("./types").RevisionCandidate}>(
    `/projects/${pid}/generations/${gid}/revisions`, jsonInit("POST", body)),
  decideRevision: (pid: number, gid: number, rid: number, decision: "apply" | "discard") =>
    request<{item: import("./types").RevisionCandidate; cascade?: import("./types").GenerationEditCascade}>(
      `/projects/${pid}/generations/${gid}/revisions/${rid}/decide`, jsonInit("POST", {decision})),
  listNovels: () => request<NovelOut[]>("/novels"),

  uploadNovel: (file: File, dropForeignBlocks = false) => {
    const form = new FormData();
    form.append("file", file);
    // 与后端 `Form(False)` 同名同义：默认只检测不删，显式 true 才剔除检出的异书块。
    form.append("drop_foreign_blocks", String(dropForeignBlocks));
    return request<UploadResult>("/novels/upload", { method: "POST", body: form });
  },

  listChunks: (novelId: number) =>
    request<ChunkOut[]>(`/novels/${novelId}/chunks`),

  searchNovel: (novelId: number, q: string, k = 6) =>
    request<SearchHit[]>(
      `/novels/${novelId}/search?q=${encodeURIComponent(q)}&k=${k}`,
    ),

  // ---------- 项目 / 图谱 ----------
  listProjects: () => request<ProjectSummary[]>("/projects"),

  getProject: (projectId: number) =>
    request<ProjectOut>(`/projects/${projectId}`),

  createProject: (body: ProjectCreate) =>
    request<ProjectOut>("/projects", jsonInit("POST", body)),

  patchProject: (projectId: number, body: ProjectPatch) =>
    request<ProjectOut>(`/projects/${projectId}`, jsonInit("PATCH", body)),

  /**
   * 删除项目及其全部归属数据（正文、草稿、图谱、素材、助手会话）。
   *
   * 服务端没有回收站，调用前必须由 UI 做二次确认。返回各表清理行数，
   * 便于在确认后给一句「已清理 N 张表」的回执。
   */
  deleteProject: (projectId: number) =>
    request<{
      deleted: boolean;
      project_id: number;
      title: string;
      tables: Record<string, number>;
    }>(`/projects/${projectId}`, { method: "DELETE" }),

  /**
   * plot_bible 级联协议新路径：写 revision + 算 diff + 扫 KG 冲突 + 覆盖。
   * 返回的 conflicts 在前端 toast 一次性展开——不需要新 tab。
   */
  applyBible: (projectId: number, bible: Record<string, unknown>, note?: string | null) =>
    request<KgBibleApplyResult>(
      `/projects/${projectId}/bible/apply`,
      jsonInit("POST", { bible, note: note ?? null }),
    ),

  /** plot_bible 改写历史（按 revision_no 倒序，新的在前）。 */
  listBibleRevisions: (projectId: number, limit = 20) =>
    request<{ revisions: KgBibleRevisionListItem[] }>(
      `/projects/${projectId}/bible/revisions?limit=${limit}`,
    ),

  /**
   * 角色改名：先量正文覆盖，影响前文时返回 ok=false 的回执（不写库）。
   *
   * 允许时改 bible.name + 同步 KG 实体，旧名登记为别名。拒绝也返回 200，
   * 用 `ok` 区分，避免前端把业务判定当成网络错误吞掉原因。
   */
  renameBibleCharacter: (
    projectId: number,
    oldName: string,
    newName: string,
    note?: string | null,
  ) =>
    request<KgCharacterRenameResult>(
      `/projects/${projectId}/bible/characters/rename`,
      jsonInit("POST", { old_name: oldName, new_name: newName, note: note ?? null }),
    ),

  /** 加角色：card 必须过后端封闭键表（未知 / 不支持字段直接 400）。 */
  addBibleCharacter: (
    projectId: number,
    card: Record<string, unknown>,
    note?: string | null,
  ) =>
    request<KgCharacterEditResult>(
      `/projects/${projectId}/bible/characters/add`,
      jsonInit("POST", { card, note: note ?? null }),
    ),

  /** 删角色：删到空时后端保留 characters=[]（空清册语义）。 */
  removeBibleCharacter: (projectId: number, name: string, note?: string | null) =>
    request<KgCharacterEditResult>(
      `/projects/${projectId}/bible/characters/remove`,
      jsonInit("POST", { name, note: note ?? null }),
    ),

  /** 改境界：写 characters[].境界（或 修炼.当前境界），走 power 块。 */
  setBibleCharacterRealm: (
    projectId: number,
    name: string,
    realm: string,
    note?: string | null,
  ) =>
    request<KgCharacterEditResult>(
      `/projects/${projectId}/bible/characters/realm`,
      jsonInit("POST", { name, realm, note: note ?? null }),
    ),

  /**
   * 文风蒸馏档位清单（完整 / 平衡 / 快速）。
   *
   * 静态元数据，不碰 DB，所以单独一个端点而不是挂在某个项目下。
   * 选档 UI 全部字段都来自这里 —— 前端不硬编码档位文案，后端加一档就自动出现。
   */
  listNarrativeTiers: () =>
    request<NarrativeTiersResponse>("/projects/narrative-tiers"),

  /**
   * 参考书分析（新蒸馏引擎）状态：每本书的 pipeline 状态 / 卡数 / 场景类型。
   *
   * 2026-12-30 切默认（Phase 2）：工作台不再展示旧「提炼档位」，默认读这个端点
   * 显示「未开始 / 分析中 / 已就绪 / 失败」。
   */
  styleEngineStatus: (projectId: number) =>
    request<StyleEngineStatus>(`/projects/${projectId}/style-engine/status`),

  /**
   * 触发（或重新触发）参考书分析。不传 novelId = 项目引用的全部参考书。
   *
   * `force=false` 时已分析完成的书会在后台按指纹跳过，不重复烧模型。
   */
  runStyleEngine: (projectId: number, novelId?: number | null, force = false) =>
    request<StyleEngineRunResponse>(
      `/projects/${projectId}/style-engine/run`,
      jsonInit("POST", { novel_id: novelId ?? null, force }),
    ),

  /**
   * 人物映射（项目人物 → 参考书角色）。
   *
   * 不同名时人物档案不注入；映射后按参考角色的行为逻辑借写法，
   * 但参考书人名不会进正文（声纹/档案块里只出现项目角色名）。
   */
  characterMap: (projectId: number) =>
    request<CharacterMapResponse>(`/projects/${projectId}/character-map`),

  saveCharacterMap: (projectId: number, mapping: Record<string, string>) =>
    request<CharacterMapSaveResponse>(
      `/projects/${projectId}/character-map`,
      jsonInit("PUT", { mapping }),
    ),

  /** 按需触发人物深度画像（全量出场 map-reduce，后台 job）。 */
  startCharacterDeep: (
    projectId: number,
    body: {
      characters?: string[] | null;
      max_characters?: number;
      max_groups?: number;
      novel_id?: number | null;
      force?: boolean;
    },
  ) =>
    request<CharacterDeepStartResponse>(
      `/projects/${projectId}/character-profiles/deep`,
      jsonInit("POST", body),
    ),

  /** 深度画像状态：lite/deep 份数 + 最近任务（可轮询）。 */
  characterDeepStatus: (projectId: number) =>
    request<CharacterDeepStatus>(
      `/projects/${projectId}/character-profiles/deep`,
    ),

  // ---------- 文风蒸馏（后台任务 + 进度条） ----------

  /**
   * 提交一次文风蒸馏。**立即返回** job_id，蒸馏在服务端后台跑。
   *
   * 不用 `buildNarrative` 之类的同步端点：完整档在 833 章语料上实测 42 分钟，
   * 同步请求必然超时；而且同步端点一断线就没进度了，谈不上「离开页面继续跑」。
   */
  startDistill: (
    projectId: number,
    tier?: string | null,
    force = false,
    kind: "narrative" | "narrative_lens" = "narrative",
  ) =>
    request<DistillStartResponse>(
      `/projects/${projectId}/distill`,
      jsonInit("POST", { tier: tier ?? null, force, kind }),
    ),

  /**
   * 从断点继续一次被中断的蒸馏。
   *
   * 与 `startDistill` 的差别只有两点：必定复用已完成片（resume=True）、
   * 必定不清空断点（force=False）。**重启后不会自动续跑**——由用户在中断
   * 回执上点「继续蒸馏」触发，避免无人值守烧模型费用。
   */
  resumeDistill: (projectId: number) =>
    request<DistillStartResponse>(
      `/projects/${projectId}/distill/resume`,
      jsonInit("POST", {}),
    ),

  /** 预览「继续提炼」的增量口径（只读、零模型调用）。 */
  previewDistillPlan: (projectId: number) =>
    request<DistillPlanResponse>(`/projects/${projectId}/distill/plan`),

  /** 读项目的镜头档案（并行产物，只读、零模型调用）。 */
  lensArchive: (projectId: number) =>
    request<LensArchiveResponse>(`/projects/${projectId}/lenses`),

  /**
   * 该项目最近的蒸馏任务（id 降序）。
   *
   * 进工作台时用它恢复：若最近一条还在 pending/running，就接着轮询，
   * 用户于是看到「上次那锅还在熬、熬到第几片」，而不是一片空白。
   */
  listDistillJobs: (projectId: number, limit = 5) =>
    request<DistillJobListResponse>(
      `/projects/${projectId}/distill/jobs?limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 项目最近的工具调用记录（子 Agent 执行记录，只读）；刷新后仍可回看。 */
  listToolInvocations: (projectId: number, limit = 30) =>
    request<ToolInvocationList>(
      `/projects/${projectId}/tool-invocations?limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 单条蒸馏任务状态（进度条轮询的就是它）。 */
  getDistillJob: (projectId: number, jobId: number) =>
    request<DistillJob>(`/projects/${projectId}/distill/jobs/${jobId}`),

  // ---------- 维度自生成（发现 → 验证 → 采纳/拒绝） ----------

  /** 列出平台自动发现的维度候选（可按状态过滤）。 */
  listDimensionCandidates: (status?: string | null, limit = 100) =>
    request<{ candidates: DimensionCandidate[] }>(
      `/projects/dimension-candidates?status=${encodeURIComponent(status ?? "")}&limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 从项目参考语料发现候选维度（同步，读少量章节）。 */
  discoverDimensionCandidates: (projectId: number, maxChapters = 6) =>
    request<Record<string, unknown>>(
      "/projects/dimension-candidates/discover",
      jsonInit("POST", { project_id: projectId, max_chapters: maxChapters }),
    ),

  /** 双对比验证一个候选维度。 */
  verifyDimensionCandidate: (candidateId: number) =>
    request<Record<string, unknown>>(
      `/projects/dimension-candidates/${candidateId}/verify`,
      jsonInit("POST", {}),
    ),

  /** 采纳或拒绝一个候选维度。 */
  decideDimensionCandidate: (
    candidateId: number,
    decision: "adopt" | "reject",
  ) =>
    request<Record<string, unknown>>(
      `/projects/dimension-candidates/${candidateId}/${decision}`,
      jsonInit("POST", {}),
    ),

  /** 对项目参考书跑一次 P2 规则归纳（默认后台；对数按书长自动缩放）。 */
  runRuleInduction: (
    projectId: number,
    novelId?: number | null,
    maxPairs?: number | null,
    background = true,
  ) =>
    request<Record<string, unknown>>(
      `/projects/${projectId}/rule-induction`,
      jsonInit("POST", {
        novel_id: novelId ?? null,
        max_pairs: maxPairs ?? null,
        background,
      }),
    ),

  /** 查规则归纳后台任务状态。 */
  getRuleInductionStatus: (projectId: number, novelId?: number | null) =>
    request<{ novels: { novel_id: number; status: Record<string, unknown> }[] }>(
      `/projects/${projectId}/rule-induction/status${
        novelId ? `?novel_id=${novelId}` : ""
      }`,
    ),

  /** 从参考书抽人物声纹卡（同步；200 万字的书约几十秒）。 */
  buildVoiceCards: (projectId: number, novelId?: number | null, force = false) =>
    request<Record<string, unknown>>(
      `/projects/${projectId}/voice-cards`,
      jsonInit("POST", { novel_id: novelId ?? null, force }),
    ),

  /** 列出项目参考书已建好的人物声纹卡。 */
  listVoiceCards: (projectId: number) =>
    request<{ cards: VoiceCard[] }>(`/projects/${projectId}/voice-cards`),

  /** 让模型从参考书的故事底图发现这本书自己的场景类型。 */
  discoverSceneTypes: (projectId: number, novelId?: number | null, force = false) =>
    request<{ novel_id: number; types: SceneType[] }>(
      `/projects/${projectId}/scene-types/discover`,
      jsonInit("POST", { novel_id: novelId ?? null, force }),
    ),

  /** 列出项目参考书已发现的场景类型。 */
  listSceneTypes: (projectId: number) =>
    request<{ types: SceneType[] }>(`/projects/${projectId}/scene-types`),

  // ---------- 全书摘要（书级产物，项目级提交） ----------

  /** 提交一次全书摘要：立即返回 job_id，摘要在后台跑（与蒸馏同一套任务表）。 */
  startBookDigest: (projectId: number, body: BookDigestStartRequest) =>
    request<BookDigestStartResponse>(
      `/projects/${projectId}/digests`,
      jsonInit("POST", body),
    ),

  /** 取这本书的最新摘要（没有时后端 404，调用方按「还没生成」处理）。 */
  getBookDigest: (novelId: number) =>
    request<BookDigest>(`/books/${novelId}/digest`),

  /** 作者确认或驳回带双端原文证据的因果/伏笔候选。 */
  reviewBookDigestCandidate: (
    novelId: number,
    candidateId: string,
    decision: BookDigestReviewDecision,
  ) => request<BookDigestReviewResponse>(
    `/books/${novelId}/digest/reviews`,
    jsonInit("PATCH", { candidate_id: candidateId, decision }),
  ),

  /** 取这本书摘要的三项验收结论。 */
  verifyBookDigest: (novelId: number) =>
    request<BookDigestVerify>(`/books/${novelId}/digest/verify`),

  /** 摘要历史（active + archived，新的在前；不带正文）。 */
  listBookDigests: (novelId: number, limit = 20) =>
    request<BookDigestListResponse>(
      `/books/${novelId}/digests?limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 指定版本的摘要详情（含正文），供历史对比。 */
  getBookDigestVersion: (novelId: number, digestId: number) =>
    request<BookDigest>(`/books/${novelId}/digests/${digestId}`),

  // ---------- 人物塑造模板 ----------

  /** 模板库列表（跨项目复用；id 自带档位）。 */
  listCharacterTemplates: (limit = 50) =>
    request<CharacterTemplateListResponse>(
      `/projects/character-templates?limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 单条模板详情（含规则全文；列表只有条数）。 */
  getCharacterTemplate: (templateId: string) =>
    request<CharacterTemplateDetail>(
      `/projects/character-templates/${encodeURIComponent(templateId)}`,
    ),

  /** 提炼人物塑造模板：立即返回 job_id，抽取在后台跑；同档同语料会复用库里的产物。 */
  startCharacterTemplate: (
    projectId: number,
    body: CharacterTemplateStartRequest = {},
  ) =>
    request<CharacterTemplateStartResponse>(
      `/projects/${projectId}/character-template`,
      jsonInit("POST", body),
    ),

  /** 把库里某条模板应用到本项目（只记引用，不改正文）。 */
  applyCharacterTemplate: (projectId: number, templateId: string) =>
    request<ProjectOut>(
      `/projects/${projectId}/character-templates/apply`,
      jsonInit("POST", { template_id: templateId }),
    ),

  /** 取消应用人物模板：只清项目引用，不动模板库产物与正文。 */
  clearCharacterTemplate: (projectId: number) =>
    request<ProjectOut>(`/projects/${projectId}/character-template`, {
      method: "DELETE",
    }),

  // ---------- 角色卡（身份 / 能力 / 声纹 / 关系） ----------

  /** 本项目全部角色卡 + 声纹撞车提示。 */
  listCharacterCards: (projectId: number) =>
    request<CharacterCardListResponse>(`/projects/${projectId}/character-cards`),

  /** 保存用户编辑后的卡（后端标 来源=user，自动流程不再覆盖）。 */
  saveCharacterCard: (projectId: number, name: string, card: CharacterCard) =>
    request<{ ok: boolean; name: string; card: CharacterCard }>(
      `/projects/${projectId}/character-cards`,
      jsonInit("POST", { name, card }),
    ),

  /** 单角色 AI 补全：只返回「补充」，不落库。 */
  generateCharacterCard: (
    projectId: number,
    name: string,
    card: CharacterCard = {},
    note = "",
  ) =>
    request<CharacterCardGenerateResponse>(
      `/projects/${projectId}/character-cards/generate`,
      jsonInit("POST", { name, card, note }),
    ),

  /** 批量生成新角色草稿：只返回，不落库。 */
  generateCharacterCardsBatch: (
    projectId: number,
    wants: string[],
    note = "",
  ) =>
    request<CharacterCardsBatchResponse>(
      `/projects/${projectId}/character-cards/batch`,
      jsonInit("POST", { wants, note }),
    ),

  // ---------- 力量体系 / 档位分层 / 角色修炼 ----------

  getPowerSystem: (projectId: number) =>
    request<PowerSystemState>(`/projects/${projectId}/power-system`),

  savePowerSystem: (
    projectId: number,
    systems: PowerSystemDef[],
    tiers: PowerTier[],
  ) =>
    request<{ ok: boolean; power_system: unknown; tiers: PowerTier[] }>(
      `/projects/${projectId}/power-system`,
      jsonInit("POST", { power_system: { 体系: systems }, tiers }),
    ),

  // ---------- 副本（无限流 / 规则怪谈这类结构题材） ----------

  getDungeons: (projectId: number) =>
    request<DungeonsState>(`/projects/${projectId}/dungeons`),

  saveDungeons: (projectId: number, dungeons: DungeonUnit[]) =>
    request<{ ok: boolean; dungeons: DungeonUnit[] }>(
      `/projects/${projectId}/dungeons`,
      jsonInit("POST", { dungeons }),
    ),

  /** AI 生成体系：只建议，不落库。 */
  generatePowerSystem: (
    projectId: number,
    body: { genre?: string; tone?: string; note?: string; system_type?: string },
  ) =>
    request<PowerSystemGenerateResponse>(
      `/projects/${projectId}/power-system/generate`,
      jsonInit("POST", body),
    ),

  /** AI 生成档位分层：可带上页面里尚未保存的体系草稿。 */
  generatePowerTiers: (projectId: number, note = "", systems: PowerSystemDef[] = []) =>
    request<TierGenerateResponse>(
      `/projects/${projectId}/power-system/tiers/generate`,
      jsonInit("POST", { note, systems }),
    ),

  /** 保存角色修炼档案（挂到角色卡 `card.修炼`）。 */
  saveCultivation: (
    projectId: number,
    name: string,
    profile: CultivationProfile,
  ) =>
    request<{ ok: boolean; name: string }>(
      `/projects/${projectId}/cultivation`,
      jsonInit("POST", { name, profile }),
    ),

  /** AI 规划修炼路线：可带页面里尚未保存的档案与体系草稿。 */
  planCultivation: (
    projectId: number,
    name: string,
    note = "",
    profile: CultivationProfile = {},
    systems: PowerSystemDef[] = [],
  ) =>
    request<CultivationPlanResponse>(
      `/projects/${projectId}/cultivation/plan`,
      jsonInit("POST", { name, note, profile, systems }),
    ),

  // ---------- 文风蒸馏库（跨项目复用） ----------

  /**
   * 列出蒸馏库里可复用的文风档案（默认 active）。列表**不含** style_narrative 全文。
   *
   * 复用入口：项目 A 蒸馏完入库，项目 B 在这里看到 A 的档案，点「应用」即可，
   * 省掉 B 自己的 42 分钟 LLM。
   */
  listStyleDistills: (status: "active" | "archived" | "all" = "active", limit = 50) =>
    request<StyleDistillListResponse>(
      `/projects/style-distills?status=${encodeURIComponent(status)}&limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 归档一条蒸馏库条目（不再被复用，但保留供查阅）。 */
  archiveStyleDistill: (distillId: number) =>
    request<StyleDistillListResponse["items"][number]>(
      `/projects/style-distills/${distillId}/archive`,
      jsonInit("POST"),
    ),

  /** 把蒸馏库某条目应用到本项目（复制其 style_narrative 进项目缓存）。 */
  applyStyleDistill: (projectId: number, distillId: number) =>
    request<ProjectOut>(`/projects/${projectId}/style-distills/apply`, {
      ...jsonInit("POST"),
      body: JSON.stringify({ distill_id: distillId } satisfies StyleDistillApplyRequest),
    }),

  getKg: (
    projectId: number,
    type: "all" | "character" | "plothole" = "all",
    source?: string | null,
  ) =>
    request<Graph>(
      `/projects/${projectId}/kg?type=${type}${source ? `&source=${encodeURIComponent(source)}` : ""}`,
    ),

  /** 正文、事件、伏笔、版本与时间线的统一只读故事图。 */
  getStoryGraph: (projectId: number, opts: { limit?: number } = {}) => {
    const query = opts.limit == null ? "" : `?event_limit=${encodeURIComponent(String(opts.limit))}&generation_limit=${encodeURIComponent(String(opts.limit))}`;
    return request<StoryGraphResponse>(`/projects/${projectId}/story-graph${query}`);
  },

  // ---------- 向导（选语料 → 类型/风格 → 内容 → 构思 → 生成） ----------
  proposePremise: (projectId: number) =>
    request<PremiseProposal>(
      `/projects/${projectId}/propose-premise`,
      jsonInit("POST"),
    ),

  expertQuestions: (projectId: number) =>
    request<ExpertQuestions>(
      `/projects/${projectId}/expert-questions`,
      jsonInit("POST"),
    ),

  buildBible: (projectId: number, answers?: Record<string, string> | null) =>
    request<PlotBible>(
      `/projects/${projectId}/build-bible`,
      jsonInit("POST", answers ? { answers } : {}),
    ),

  buildKgFromGenerations: (projectId: number) =>
    request<KgRebuildResult>(
      `/projects/${projectId}/build-kg-from-generations`,
      jsonInit("POST"),
    ),

  // ---------- 生成环 ----------
  /** 生成前预检：只组装上下文与提示词（不调模型）。可传 signal 做超时取消。 */
  generatePlan: (projectId: number, signal?: AbortSignal) =>
    request<GeneratePlan>("/generate-plan", {
      ...jsonInit("POST", { project_id: projectId }),
      ...(signal ? { signal } : {}),
    }),

  // 流式续写：SSE 逐块回调 onChunk，结束回调 onDone。流结束时 Promise resolve。
  generateStream: async (
    projectId: number,
    maxChars: number | null,
    onChunk: (text: string) => void,
    onDone: (meta: GenerateStreamDoneMeta) => void,
    signal?: AbortSignal,
    onReasoning?: (chars: number, text?: string) => void,
    onStage?: (stage: GenerationStageEvent) => void,
    chapterOpening?: string | null,
    foreshadowMode?: "auto" | "manual" | "off" | null,
    fast?: boolean,
    instruction?: string | null,
    expectedChapter?: number | null,
    theatreRoundId?: number | null,
    confirmEnsemble?: (offer: EnsembleOffer, signal?: AbortSignal) => Promise<EnsembleChoice>,
    resumeRunId?: number | null,
  ): Promise<void> => {
    const writing = {
      project_id: projectId,
      max_chars: maxChars ?? null,
      chapter_opening: chapterOpening ?? null,
      foreshadow_mode: foreshadowMode ?? "auto",
      fast: fast ?? false,
      ...(instruction?.trim() ? { instruction } : {}),
      ...(expectedChapter ? { expected_chapter: expectedChapter } : {}),
      ...(Number.isInteger(theatreRoundId) && (theatreRoundId ?? 0) > 0
        ? { theatre_round_id: theatreRoundId }
        : {}),
      ...(Number.isInteger(resumeRunId) && (resumeRunId ?? 0) > 0
        ? { resume_run_id: resumeRunId }
        : {}),
    };
    let decision: { choice: EnsembleChoice; offer_id: number; token: string } | undefined;
    if (confirmEnsemble && !fast && !resumeRunId) {
      onStage?.({ type: "stage", stage: "prepare", label: "判断本章是否需要分角色合演" });
      const proposal = await request<EnsembleOffer | { status: "standard" | "unavailable" }>(
        "/generation/ensemble-proposal", { ...jsonInit("POST", writing), signal },
      );
      signal?.throwIfAborted();
      if (proposal.status === "offered") {
        const choice = await confirmEnsemble(proposal, signal);
        decision = { choice, offer_id: proposal.offer_id, token: proposal.token };
        if (choice === "cancel" || signal?.aborted) {
          void request("/generation/ensemble-dismiss", jsonInit("POST", {
            ...writing, ensemble_decision: { ...decision, choice: "cancel" },
          })).catch(() => { /* 取消时不再发起创作，未消费的凭据自动过期。 */ });
          throw new WritingCancelled();
        }
      } else if (proposal.status === "unavailable") {
        onStage?.({ type: "stage", stage: "prepare", label: "合演建议暂不可用，沿用普通写作" });
      }
    }
    const approved = decision?.choice === "approve_once" ? decision : null;
    let pending = !!approved;
    let saved = false;
    const stop = () => {
      if (!approved || !pending) return;
      pending = false;
      // 只撤回原建议，交由服务端区分等待确认、写前准备和合演中。
      void request("/generation/ensemble-dismiss", {
        ...jsonInit("POST", { project_id: projectId, ensemble_decision: { ...approved, choice: "cancel" } }),
        keepalive: true,
      }).catch(() => { /* 断网或已结束时，不能保证已发请求停止。 */ });
    };
    if (approved) {
      signal?.addEventListener("abort", stop, { once: true });
      window.addEventListener("pagehide", stop, { once: true });
    }
    try {
      await streamSse(
        `${BASE}/generate-stream`,
        {
          ...jsonInit("POST", { ...writing, ...(decision ? { ensemble_decision: decision } : {}) }),
          ...(signal ? { signal } : {}),
        },
        (ev) => {
          if (ev.type === "chunk" || ev.type === "done" || ev.stage === "model") pending = false;
          if (ev.type === "chunk") onChunk(ev.text);
          else if (ev.type === "reasoning") onReasoning?.(ev.chars, ev.text);
          else if (ev.type === "stage") onStage?.(ev as GenerationStageEvent);
          else if (ev.type === "done") {
            saved = true;
            onDone(ev);
          }
        },
        "生成失败",
      );
      if (approved && !saved) throw new ApiError(503, "连接已中断，未确认正文是否保存。请核对本章和诊断中心的用量。");
    } catch (err) {
      stop();
      throw err;
    } finally {
      if (approved) {
        signal?.removeEventListener("abort", stop);
        window.removeEventListener("pagehide", stop);
      }
    }
  },

  rebuildChapterState: (projectId: number, generationId: number, version: string, connectedChapter?: number) =>
    request<ChapterState>(
      `/generations/${projectId}/${generationId}/chapter-state`,
      jsonInit("POST", { expected_text_version: version, connected_chapter: connectedChapter }),
    ),

  // 重生成单段：与 generateStream 同协议，额外带 segment_no
  regenerateStream: (
    projectId: number,
    segmentNo: number,
    maxChars: number | null,
    onChunk: (text: string) => void,
    onDone: (meta: RegenerateStreamDoneMeta) => void,
    signal?: AbortSignal,
    onReasoning?: (chars: number, text?: string) => void,
    onStage?: (stage: GenerationStageEvent) => void,
    foreshadowMode?: "auto" | "manual" | "off" | null,
    fast?: boolean,
    instruction?: string | null,
    theatreRoundId?: number | null,
  ): Promise<void> =>
    streamSse(
      `${BASE}/regenerate-stream`,
      {
        ...jsonInit("POST", {
          project_id: projectId,
          segment_no: segmentNo,
          max_chars: maxChars ?? null,
          foreshadow_mode: foreshadowMode ?? "auto",
          fast: fast ?? false,
          ...(instruction?.trim() ? { instruction } : {}),
          ...(Number.isInteger(theatreRoundId) && (theatreRoundId ?? 0) > 0
            ? { theatre_round_id: theatreRoundId }
            : {}),
        }),
        ...(signal ? { signal } : {}),
      },
      (ev) => {
        if (ev.type === "chunk") onChunk(ev.text);
        else if (ev.type === "reasoning") onReasoning?.(ev.chars, ev.text);
        else if (ev.type === "stage") onStage?.(ev as GenerationStageEvent);
        else if (ev.type === "done") onDone(ev);
      },
      "重生成失败",
    ),

  /**
   * 段落列表。`preview=N` 时服务端只回每段前 N 字符（`chars` 仍是真实字数），
   * 卡片预览不必把整本书的正文拉回前端。
   */
  listGenerations: (projectId: number, opts?: { preview?: number }) => {
    const query = opts?.preview
      ? `?preview=${encodeURIComponent(String(opts.preview))}`
      : "";
    return request<GenerationOut[]>(`/generations/${projectId}${query}`);
  },

  choosePlanDirection: (projectId: number, generationId: number, targetId: number,
    revision: string, choice: PlanChoice) => request<GenerationOut>(
      `/generations/${projectId}/${generationId}/plan-choice`,
      jsonInit("PUT", { target_id: targetId, revision, choice }),
    ),

  /**
   * 确认（或撤销确认）一条一致性 finding。
   *
   * `review_required` 档的「确认后放行」：只记录作者的判断，不改正文、
   * 不改生成行为。`key` 是 finding 的稳定标识（`check@段落`）。
   */
  acknowledgeCoherence: (
    projectId: number,
    generationId: number,
    key: string,
    acknowledged = true,
  ) =>
    request<GenerationOut>(
      `/generations/${projectId}/${generationId}/coherence-ack`,
      jsonInit("POST", { key, acknowledged }),
    ),

  decideContinuity: (
    projectId: number,
    generationId: number,
    key: string,
    decision: "accepted" | "revise" | "rejected",
    expectedTextVersion: string,
    note = "",
  ) =>
    request<GenerationOut & {
      key: string;
      decision: { decision: string; note?: string };
      repair_prompt?: string | null;
    }>(
      `/generations/${projectId}/${generationId}/continuity-decision`,
      jsonInit("POST", { key, decision, note, expected_text_version: expectedTextVersion }),
    ),

  // ── 文风引擎 A9 / A11 ────────────────────────────────────────────────
  deslopExemptions: (projectId: number) =>
    request<DeslopExemptions>(`/projects/${projectId}/deslop-exemptions`),
  setDeslopExemptions: (projectId: number, exemptions: string[]) =>
    request<{ exemptions: string[] }>(`/projects/${projectId}/deslop-exemptions`,
      jsonInit("PUT", { exemptions })),
  deslopRerun: (projectId: number, generationId: number, expectedTextVersion: string) =>
    request<DeslopRerunResult>(
      `/projects/${projectId}/generations/${generationId}/deslop-rerun`,
      jsonInit("POST", { expected_text_version: expectedTextVersion })),

  // ── 大纲两段式提案（C3/C4/C8）────────────────────────────────────────
  outlineProposals: (pid: number) =>
    request<{ proposals: OutlineProposal[] }>(`/projects/${pid}/outline-proposals`),
  createOutlineProposal: (
    pid: number,
    body: { request_id: string; message?: string; parent_id?: number },
  ) =>
    request<{ proposal: OutlineProposal }>(
      `/projects/${pid}/outline-proposals`, jsonInit("POST", body)),
  acceptOutlineProposal: (pid: number, id: number, baseFingerprint: string, deep: boolean) =>
    request<{ proposal: OutlineProposal; job: unknown }>(
      `/projects/${pid}/outline-proposals/${id}/accept`,
      jsonInit("POST", { base_fingerprint: baseFingerprint, deep })),
  reviseOutlineProposal: (pid: number, id: number, requestId: string, message: string) =>
    request<{ proposal: OutlineProposal; previous: OutlineProposal }>(
      `/projects/${pid}/outline-proposals/${id}/revise`,
      jsonInit("POST", { request_id: requestId, message })),
  rejectOutlineProposal: (pid: number, id: number) =>
    request<{ proposal: OutlineProposal }>(
      `/projects/${pid}/outline-proposals/${id}/reject`, jsonInit("POST")),
  editOutlineProposal: (
    pid: number,
    id: number,
    body: { overview: OutlineProposal["overview"]; volumes: OutlineProposal["volumes"] },
  ) =>
    request<{ proposal: OutlineProposal }>(
      `/projects/${pid}/outline-proposals/${id}`, jsonInit("PUT", body)),

  /** 文风引擎三态开关（关 / 只报告 / 自动改写）。 */
  deslopMode: (projectId: number) =>
    request<{ mode: DeslopMode; options: DeslopMode[] }>(
      `/projects/${projectId}/deslop-mode`,
    ),
  setDeslopMode: (projectId: number, mode: DeslopMode) =>
    request<{ mode: DeslopMode; options: DeslopMode[] }>(
      `/projects/${projectId}/deslop-mode`,
      jsonInit("PUT", { mode }),
    ),
  /** 「还原这一段」：把正文与摘要一起退回引擎动手之前。 */
  restoreDeslop: (projectId: number, generationId: number, expectedTextVersion: string) =>
    request<{
      generation_id: number;
      text_version: string;
      restored: boolean;
      summary_tree?: unknown;
    }>(
      `/projects/${projectId}/generations/${generationId}/deslop-restore`,
      jsonInit("POST", { expected_text_version: expectedTextVersion }),
    ),

  /** 定向返修计划（只读诊断，不调模型）。 */
  styleRepairPlan: (projectId: number, segmentNo: number) =>
    request<StyleRepairPlan>(
      `/projects/${projectId}/segments/${segmentNo}/repair-plan`,
    ),

  /**
   * 一键自动返修：确定性修复（标点/双人同段/引号）→ 诊断 → 模型定向重写
   * → 验收，不达标自动回滚。`apply_deterministic=false` 只诊断不改字。
   */
  autoRepairSegment: (
    projectId: number,
    segmentNo: number,
    body: { apply_deterministic?: boolean; use_model?: boolean } = {},
  ) =>
    request<AutoRepairResult>(
      `/projects/${projectId}/segments/${segmentNo}/auto-repair`,
      jsonInit("POST", body),
    ),

  /**
   * 手动改一段正文（不调模型改字）。
   * 后端会重算剧情总结与摘要树、重建图谱，并把 v3 批抽重新入队；
   * 任何配套步骤失败都随 `cascade.errors` 返回，正文本身已保存。
   */
  updateGenerationText: (
    projectId: number,
    generationId: number,
    text: string,
    expectedTextVersion?: string,
  ) =>
    request<GenerationEditResult>(
      `/generations/${projectId}/${generationId}`,
      jsonInit("PATCH", {
        text,
        ...(expectedTextVersion ? { expected_text_version: expectedTextVersion } : {}),
      }),
    ),

  previewGenerationImpact: (
    projectId: number,
    generationId: number,
    text: string,
    expectedTextVersion?: string,
    signal?: AbortSignal,
  ) =>
    request<GenerationImpactPreview>(
      `/generations/${projectId}/${generationId}/impact-preview`,
      { ...jsonInit("POST", { text, expected_text_version: expectedTextVersion }), signal },
    ),

  /** 当前时间线（世界线）存档：节点 + 章区间 + 当前锚点，只读。 */
  getTimeline: (projectId: number) =>
    request<PlotTimelineState>(`/projects/${projectId}/timeline`),

  /** 让模型把占位节点规划成真实剧情点（需要章纲；会覆盖非人工节点）。 */
  planTimeline: (projectId: number, keepUserNodes = true) =>
    request<{ replaced: number; timeline: PlotTimelineState }>(
      `/projects/${projectId}/timeline/plan`,
      jsonInit("POST", { keep_user_nodes: keepUserNodes }),
    ),

  /**
   * 补段契约：给「已写正文但缺契约」的段按当前时间线补一份，正文一个字不动。
   * 幂等；返回补了哪些段、跳过了哪些。
   */
  backfillSegmentContracts: (projectId: number, segmentNos?: number[]) =>
    request<{
      filled: { segment_no: number; node_id: string }[];
      skipped: number[];
      failed: number[];
      reason: string;
      contracts: string[];
    }>(
      `/projects/${projectId}/timeline/backfill-contracts`,
      jsonInit("POST", segmentNos?.length ? { segment_nos: segmentNos } : {}),
    ),

  // ---------- 作者草稿模式 ----------
  getDraftContext: (projectId: number, segmentNo: number) =>
    request<import("@/api/types").DraftContext>(
      `/projects/${projectId}/draft-context/${segmentNo}`,
    ),

  getDraft: (projectId: number, segmentNo: number) =>
    request<import("@/api/types").ChapterDraftState>(
      `/projects/${projectId}/drafts/${segmentNo}`,
    ),

  saveDraft: (
    projectId: number,
    segmentNo: number,
    body: { text: string; revision: number; provenance?: Record<string, unknown> },
  ) =>
    request<{ draft_id: number; revision: number; word_count: number; saved_at: string }>(
      `/projects/${projectId}/drafts/${segmentNo}`,
      jsonInit("PUT", body),
    ),

  liveCheckDraft: (
    projectId: number,
    segmentNo: number,
    body: { text: string; cursor?: number | null },
  ) =>
    request<import("@/api/types").DraftLiveCheck>(
      `/projects/${projectId}/drafts/${segmentNo}/live-check`,
      jsonInit("POST", body),
    ),

  submitDraft: (
    projectId: number,
    segmentNo: number,
    body: { text: string; revision: number },
  ) =>
    request<import("@/api/types").DraftSubmitResult>(
      `/projects/${projectId}/drafts/${segmentNo}/submit`,
      jsonInit("POST", body),
    ),

  getDraftReview: (projectId: number, reviewId: number) =>
    request<import("@/api/types").DraftReview>(
      `/projects/${projectId}/draft-reviews/${reviewId}`,
    ),

  /** 草稿续写建议（SSE）：只返回 ghost，不落库；`max_chars` 只能往小调。 */
  ghostStream: (
    projectId: number,
    segmentNo: number,
    body: { text: string; cursor?: number | null; mode: string; max_chars?: number },
    onDelta: (text: string) => void,
    onDone: (meta: {
      ghost: string;
      profile_used: Record<string, unknown>;
      max_chars?: number;
    }) => void,
    signal?: AbortSignal,
  ): Promise<void> =>
    streamSse(
      `${BASE}/projects/${projectId}/drafts/${segmentNo}/ghost-stream`,
      { ...jsonInit("POST", body), signal },
      (ev) => {
        if (ev.type === "delta") onDelta(ev.text);
        else if (ev.type === "done") onDone(ev);
      },
      "续写失败",
    ),

  /** 生成进度（轻量）：段数 + 最新段/章 + 是否在生成。轮询用，不含正文。 */
  generationStatus: (projectId: number) =>
    request<GenerationStatus>(`/projects/${projectId}/generation-status`),

  /** 规则哨兵的历史告警（落库的，按段号倒序）。只读，不触发重新判定。 */
  listAlerts: (projectId: number) =>
    request<AlertsResponse>(`/alerts/${projectId}`),

  // 导出为 txt：拿二进制流并触发浏览器下载
  exportTxt: async (projectId: number, filename: string) => {
    const res = await fetch(`${BASE}/projects/${projectId}/export-txt`);
    if (res.status === 401) notifyUnauthorized();
    if (!res.ok) throw new ApiError(res.status, `导出失败（${res.status}）`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename.endsWith(".txt") ? filename : `${filename}.txt`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  /** 发布前检查（只读；路径不命中 isCacheableGet 的 60s 缓存规则）。 */
  preflight: (projectId: number) =>
    request<PreflightReport>(`/projects/${projectId}/preflight`),

  /**
   * 统一成品导出（txt / md / epub）。
   *
   * 这里**不**走 request()：request() 会把响应体消费成 text，二进制 EPUB 会坏；
   * 下载文件名也必须来自服务端的 Content-Disposition（中文名 RFC 5987）。
   */
  exportBook: async (projectId: number, opts: ExportBookOpts): Promise<void> => {
    const q = new URLSearchParams({
      format: opts.format,
      ai_label: opts.aiLabel === false ? "false" : "true",
      force: opts.force ? "true" : "false",
    });
    const res = await fetch(`${BASE}/projects/${projectId}/export?${q.toString()}`);
    if (res.status === 401) notifyUnauthorized();
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        if (body && typeof body.detail === "string") detail = body.detail;
      } catch {
        // 无 JSON 体则退回状态码文案。
      }
      throw new ApiError(res.status, detail || `导出失败（${res.status}）`, detail || undefined);
    }
    const filename = parseDispositionFilename(
      res.headers.get("Content-Disposition"),
      opts.fallbackName || "novel",
      opts.format,
    );
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  // ---------- 模型设置（渠道 / key / 模型，持久化 + 热切换） ----------
  getLlmConfig: () => request<LlmConfig>("/settings/llm"),

  /** 探测本机 Ollama 已安装的模型（只读；失败返回 ok=false + 可读原因）。 */
  listLocalModels: (baseUrl?: string) =>
    request<LlmLocalModelsResponse>(
      `/settings/llm/local-models${baseUrl ? `?base_url=${encodeURIComponent(baseUrl)}` : ""}`,
    ),

  getWebSearchConfig: () =>
    request<WebSearchConfig>("/settings/web-search"),

  saveWebSearchConfig: (body: WebSearchConfigIn) =>
    request<WebSearchConfig>(
      "/settings/web-search",
      jsonInit("PUT", body),
    ),

  testWebSearch: (query = "Tavily 联网搜索测试") =>
    request<WebSearchTestResult>(
      "/settings/web-search/test",
      jsonInit("POST", { query }),
    ),

  // ---------- 登录门锁（只有后端设了 APP_PASSWORD 才真的生效） ----------

  /** 当前会话状态。未登录会 401（由路由守卫调用，故跳过全局跳转避免重复导航）。 */
  getAuthSession: (opts: RequestOpts = { skipAuthRedirect: true }) =>
    request<AuthSession>("/auth/session", undefined, opts),

  /** 口令换会话 cookie（HttpOnly，前端读不到，只能靠后端认）。 */
  login: (password: string) =>
    request<LoginResult>("/auth/login", jsonInit("POST", { password }), { skipAuthRedirect: true }),

  logout: () => request<{ ok: boolean }>("/auth/logout", jsonInit("POST", {})),

  getDiagnostics: () => request<DiagnosticsReport>("/diagnostics"),
  createDiagnosticsBackup: () => request<DiagnosticsBackup>("/diagnostics/backup", jsonInit("POST")),
  listDiagnosticsBackups: () => request<DiagnosticsBackupList>("/diagnostics/backups"),
  previewDiagnosticsBackup: (filename: string) => request<DiagnosticsBackupPreview>(`/diagnostics/backups/${encodeURIComponent(filename)}/preview`),
  restoreDiagnosticsBackup: (filename: string) => request<DiagnosticsBackupRestoreResult>(`/diagnostics/backups/${encodeURIComponent(filename)}/restore-to-copy`, jsonInit("POST")),
  getDiagnosticsRun: (runId: number) => request<DiagnosticsRunDetail>(`/diagnostics/runs/${runId}`),
  cancelDiagnosticsRun: (runId: number) => request<DiagnosticsRunActionResult>(`/diagnostics/runs/${runId}/cancel`, jsonInit("POST")),
  takeoverDiagnosticsRun: (runId: number) => request<DiagnosticsRunActionResult>(`/diagnostics/runs/${runId}/takeover`, jsonInit("POST")),
  retryDiagnosticsRun: (runId: number) => request<DiagnosticsRunActionResult>(`/diagnostics/runs/${runId}/retry`, jsonInit("POST")),
  resumeDiagnosticsRun: (runId: number) => request<DiagnosticsRunActionResult>(`/diagnostics/runs/${runId}/resume`, jsonInit("POST")),
  /**
   * 下载**已存在**的备份文件。
   *
   * 后端不再「GET 一次现造一份整库备份」，所以必须指名 filename：用
   * `createDiagnosticsBackup()` 返回的 `filename`（或列表里的）。
   */
  downloadDiagnosticsBackup: (filename: string) => {
    const a = document.createElement("a");
    a.href = `${BASE}/diagnostics/backup/download?filename=${encodeURIComponent(filename)}`;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  },

  saveLlmConfig: (body: LlmConfigIn) =>
    request<LlmConfig>("/settings/llm", jsonInit("PUT", body)),

  // ---------- 阶段 B · 成本看板（Writer 计量 / 预算护栏） ----------

  /** 看板数据：预算状态 + 窗口聚合 + 最近调用。days = 1..366。 */
  getUsageSummary: (days = 30) =>
    request<UsageSummary>(`/usage/summary?days=${encodeURIComponent(String(days))}`),
  getUsageConfig: () => request<UsageConfig>("/usage/config"),
  saveUsageConfig: (body: UsageConfigIn) =>
    request<UsageConfig>("/usage/config", jsonInit("PUT", body)),

  // ---------- 阶段 C · 评测/回归看板（确定性指标，零 LLM） ----------

  /** 对已落库正文跑一次离线评测（project_id 省略 = 全部项目）；自动与同范围上次评测比基线。 */
  runEvaluation: (body: EvalRunIn) =>
    request<EvalRunDetail>("/eval/runs", jsonInit("POST", body)),
  listEvalRuns: (limit = 20) =>
    request<EvalRunListResponse>(`/eval/runs?limit=${encodeURIComponent(String(limit))}`),
  getEvalRun: (runId: number) => request<EvalRunDetail>(`/eval/runs/${runId}`),

  // ---------- Round 9 P0 · 作者性合约与 shadow 报告（只读/作者显式操作） ----------

  getAuthorialContract: (projectId: number, chapter = 1) =>
    request<AuthorialContractResponse>(
      `/projects/${projectId}/authorial-contract?chapter=${encodeURIComponent(String(chapter))}`,
    ),
  createAuthorialEntry: (projectId: number, body: AuthorialEntryCreateRequest) =>
    request<AuthorialContractResponse>(
      `/projects/${projectId}/authorial-contract/entries`, jsonInit("POST", body),
    ),
  decideAuthorialEntry: (projectId: number, entryId: string, body: AuthorialDecisionRequest) =>
    request<AuthorialContractResponse>(
      `/projects/${projectId}/authorial-contract/entries/${encodeURIComponent(entryId)}/decision`,
      jsonInit("POST", body),
    ),
  saveAuthorialChapterPolicy: (
    projectId: number,
    chapter: number,
    body: AuthorialChapterPolicyRequest,
  ) =>
    request<AuthorialContractResponse>(
      `/projects/${projectId}/authorial-contract/chapters/${encodeURIComponent(String(chapter))}`,
      jsonInit("PUT", body),
    ),
  getAuthorialShadow: (projectId: number, generationId: number) =>
    request<AuthorialShadowReport>(
      `/projects/${projectId}/authorial-shadow?generation_id=${encodeURIComponent(String(generationId))}`,
    ),


  /** role 可选：带 role 时只测该角色这一个配置（生成 / 助手分开测）。 */
  testLlmConfig: (body: LlmTestIn) =>
    request<LlmTestResult>("/settings/llm/test", jsonInit("POST", body)),

  // ---------- Assistant（助手面板，共 13 个端点）----------
  // 请求体全部是后端 StrictRequest（extra="forbid"）：字段名写错 / 多传一个
  // 字段就是 422，所以这里不拼多余字段，也不构造 scope 的服务端独占键
  // （base_content_hash / target_snapshot / diff / impact）。

  /** 1. 问答：只读检索 + Assistant 模型回答，返回 evidence 与 confidence。 */
  assistantQa: (body: AssistantQaRequest) =>
    request<AssistantQaResponse>("/assistant/qa", jsonInit("POST", body)),

  /**
   * 剧情讨论（SSE 流式）：逐字回调 onDelta，`done` 事件解析成完整响应后 resolve。
   *
   * 与 generateStream 同协议（`data: {json}\n\n`）。流式失败时 reject，
   * 调用方可以在「一个字都没收到」时回落到一次性 `/assistant/qa`。
   */
  assistantChatStream: (
    body: AssistantQaRequest,
    onDelta: (text: string) => void,
    onMeta?: (meta: {
      agent_run_id: number;
      model?: string;
      evidence_count?: number;
      confidence?: number;
    }) => void,
    onSteps?: (
      steps: { name: string; meta?: string; detail?: string }[],
      append?: boolean,
    ) => void,
    onExec?: (ev: import("./types").ExecEvent) => void,
  ): Promise<AssistantQaResponse> => {
    const state: { final: AssistantQaResponse | null } = { final: null };
    return streamSse(
      `${BASE}/assistant/chat/stream`,
      jsonInit("POST", body),
      (ev) => {
        if (ev.type === "delta") onDelta(ev.text);
        else if (ev.type === "meta") onMeta?.(ev);
        else if (ev.type === "steps") onSteps?.(ev.steps, ev.append === true);
        else if (ev.type === "exec_event") onExec?.(ev as import("./types").ExecEvent);
        else if (ev.type === "done") state.final = ev as AssistantQaResponse;
      },
      "对话失败",
    ).then(() => {
      if (!state.final) throw new ApiError(500, "对话流意外结束");
      return state.final;
    });
  },

  // —— 助理长期记忆（项目级；内容由助手在问答后自动抽取，这里只读与删除）——
  listAssistantMemories: (projectId: number) =>
    request<AssistantMemoryListResponse>(
      `/assistant/memories?project_id=${projectId}`,
    ),

  deleteAssistantMemory: (projectId: number, memoryId: number) =>
    request<AssistantMemoryListResponse>(
      `/assistant/memories/${memoryId}?project_id=${projectId}`,
      { method: "DELETE" },
    ),

  /** 上传文本附件到项目暂存区（只暂存，不写库；投放必须另点确认卡）。 */
  uploadAssistantAttachment: (projectId: number, file: File) => {
    const form = new FormData();
    form.append("project_id", String(projectId));
    form.append("file", file);
    return request<import("@/utils/assistantAttachments").AttachmentMetadata>(
      "/assistant/attachments",
      { method: "POST", body: form },
    );
  },

  /** 投放前的清洗预览（只读）：会删什么、还剩什么没解决。 */
  previewAssistantAttachment: (projectId: number, attachmentId: string) =>
    request<AttachmentCleaningPreview>(
      `/assistant/attachments/${encodeURIComponent(attachmentId)}/preview?project_id=${projectId}`,
    ),

  // 诊断 / 提案 / 版本 / 提示词 / 运行日志 / 三类审核的封装已从前端收起：
  // 能力改由助手按后端动作目录（app/agents/action_catalog.py）发现，读走工具、
  // 写走待确认卡片、破坏性操作只在页面做。后端端点保持不变，契约见 routers。

  // ---------- 档 3：前端显式入口专用（助手不得代执行）----------
  //
  // 语料清洗 / 快照回滚 / 批量应用提案在动作目录里登记为 frontend_only：
  // 助手只能告诉用户「去哪个页面」，真正触发只发生在这里。页面负责
  // 「影响范围说明 → 二次确认 → 可核对回执」三步，actor 固定串标记来源。

  /**
   * 助手页入口建议（只读）：后端按项目事实生成，不是固定模板。
   * 取不到时前端整段不渲染，不回落写死的四句。
   */
  assistantSuggestions: (projectId: number) =>
    request<AssistantSuggestionsResponse>(
      `/assistant/suggestions?project_id=${projectId}`,
    ),

  /** 语料清洗：规则先行 + 模型复核，只产 pending 提案，不写 novel_chunks。 */
  cleanCorpus: (body: AssistantCleanCorpusRequest) =>
    request<AssistantCleanCorpusResponse>(
      "/assistant/clean-corpus",
      jsonInit("POST", body),
    ),

  /** 重写快照列表；只有 status="applied" 的旧快照还能回滚。 */
  listSnapshots: (projectId: number, status?: string | null, limit = 50) => {
    const p = new URLSearchParams({
      project_id: String(projectId),
      limit: String(limit),
    });
    if (status) p.set("status", status);
    return request<AssistantSnapshotListResponse>(`/assistant/snapshots?${p}`);
  },

  /** 按一次操作（batch_id）聚合的撤销入口（整组回滚用）。 */
  listSnapshotGroups: (projectId: number, limit = 20) =>
    request<AssistantSnapshotGroupListResponse>(
      `/assistant/snapshots/groups?project_id=${projectId}&limit=${limit}`,
    ),

  /** 单段回滚；不给 snapshot_id 时可只给 segment_no（撤销该段上一次）。 */
  rollbackSnapshot: (body: AssistantRollbackRequest) =>
    request<AssistantRollbackResult>(
      "/assistant/snapshots/rollback",
      jsonInit("POST", body),
    ),

  /** 整组回滚：一个事务恢复所有正文，任一段不自洽则零写入。 */
  rollbackSnapshotGroup: (body: AssistantRollbackBatchRequest) =>
    request<AssistantRollbackBatchResult>(
      "/assistant/snapshots/rollback-group",
      jsonInit("POST", body),
    ),

  /** 提案列表（status 可选：pending / approved / applied / rejected / stale…）。 */
  listProposals: (projectId: number, status?: string | null, limit = 100) => {
    const p = new URLSearchParams({
      project_id: String(projectId),
      limit: String(limit),
    });
    if (status) p.set("status", status);
    return request<AssistantProposalListResponse>(`/assistant/proposals?${p}`);
  },

  /** 批准一条 pending 提案：只改状态，不写任何业务表。 */
  approveProposal: (proposalId: number) =>
    request<AssistantProposalActionResponse>(
      `/assistant/proposals/${proposalId}/approve`,
      jsonInit("POST", { action: "approve" }),
    ),

  /**
   * 应用单条 approved 提案：走单条专用端点（写业务表 + 写 Version）。
   * 409 分两种：目标漂移 detail 是 `{error:"stale", message, hint, ...}`；
   * 状态机拒绝 detail 是字符串（如 pending 直接 apply、重复 apply）。
   */
  applyProposal: (proposalId: number, actor = "ui:workspace") =>
    request<AssistantApplyResult>(
      `/assistant/proposals/${proposalId}/apply`,
      jsonInit("POST", { action: "apply", actor }),
    ),

  /**
   * 受控批量应用：必须显式枚举 id，整批同一事务、同成同败。
   * 任一 stale / blocked → 409，detail 是 `{ok:false, stale[], blocked[], reason}`。
   */
  applySelectedProposals: (proposalIds: number[], actor = "ui:workspace") =>
    request<AssistantApplySelectedResponse>(
      "/assistant/proposals/apply-selected",
      jsonInit("POST", { action: "apply", proposal_ids: proposalIds, actor }),
    ),

  // ---------- 版本历史与恢复（档 3：前端显式入口，助手不代执行） ----------

  /**
   * 版本历史（含回滚产生的版本）。`kind` 可选过滤
   * text | prompt | bible | mixed | corpus_text。
   *
   * 与「重写快照」不是一回事：快照是**重写前**的正文备份（按段回滚），
   * 版本是**每次写入后**的完整内容记录（按版本恢复，覆盖目标内容）。
   */
  listVersions: (projectId: number, kind?: string | null, limit = 100) => {
    const p = new URLSearchParams({
      project_id: String(projectId),
      limit: String(limit),
    });
    if (kind) p.set("kind", kind);
    return request<AssistantVersionListResponse>(`/assistant/versions?${p}`);
  },

  /** 两个版本之间的正文 diff（`from_id` → `to_id`；顺序反了也能看出方向）。 */
  diffVersions: (fromId: number, toId: number) =>
    request<AssistantVersionDiffResponse>(
      `/assistant/versions/diff?from_id=${fromId}&to_id=${toId}`,
    ),

  /**
   * 从某个历史版本恢复目标内容。**恢复本身也生成一条新版本**（历史不丢）。
   *
   * `expected_hash` 是预览时读到的当前内容基线：携带后若目标已被并发改过，
   * 后端返回 409（`detail.error === "stale"`）而不是把那些修改一并覆盖。
   */
  restoreVersion: (
    versionId: number,
    body: AssistantRestoreRequest,
  ) =>
    request<AssistantRestoreResult>(
      `/assistant/versions/${versionId}/restore`,
      jsonInit("POST", body),
    ),

  // ---------- 调动生成（后端已合入） ----------

  /**
   * POST /api/assistant/invoke-generation（助手按用户显式指令调动 Writer 生成）。
   * instruction 必填非空；segment_no 仅 regenerate_segment 需要。
   */
  assistantInvokeGeneration: (body: AssistantInvokeGenerationRequest) =>
    request<AssistantInvokeGenerationResult>(
      "/assistant/invoke-generation",
      jsonInit("POST", body),
    ),

  recordCreativeFeedback: (body: {
    project_id: number;
    target_key: string;
    target_kind?: "generation" | "plan" | "action_card";
    feedback: import("@/api/types").CreativeFeedbackKind;
    instruction?: string;
    target_excerpt?: string;
    segment_no?: number | null;
    agent_run_id?: number | null;
    chat_session_id?: string | null;
    expected_revision?: number | null;
  }) => request<{ ok: boolean; feedback: import("@/api/types").CreativeFeedbackOut }>(
    "/assistant/creative-feedback",
    jsonInit("POST", body),
  ),

  listCreativeFeedback: (projectId: number, beforeId?: number) => {
    const query = new URLSearchParams({ project_id: String(projectId) });
    if (beforeId) query.set("before_id", String(beforeId));
    return request<{
      project_id: number;
      items: import("@/api/types").CreativeFeedbackOut[];
      count: number;
      before_id: number | null;
    }>(`/assistant/creative-feedback?${query.toString()}`);
  },
  setCreativePreference: (feedbackId: number, body: {
    project_id: number;
    expected_revision: number;
    preference: string;
  }) => request<{ ok: boolean; feedback: import("@/api/types").CreativeFeedbackOut }>(
    `/assistant/creative-feedback/${feedbackId}/preference`,
    jsonInit("PATCH", body),
  ),

  /**
   * 执行一张待确认卡片。
   *
   * **前端不构造任何请求体**：endpoint / method / body 三者全部由服务端在
   * `pending_actions[]` 里下发，这里原样回传。理由是前后端各拼一半必然
   * 漂移 —— 服务端加一个必填字段而前端没跟上，表现为运行期 422，且很难
   * 定位是「契约改了」还是「前端拼错了」。
   *
   * 端点合法性由 `assistantEndpointPath` 把关（站内相对路径 + /assistant/ 前缀）。
   */
  assistantRunPendingAction: (
    endpoint: string,
    method: string,
    body: Record<string, unknown>,
  ) => request<Record<string, unknown>>(
    assistantEndpointPath(endpoint),
    jsonInit(method.toUpperCase(), body),
  ),

  // ---------- KG v3.0（9 表读侧 + Judge + 豁免）----------

  /** 按当前剧情点取 KG 切片（generate 注入 prompt 的同款数据）。 */
  kgV3Slice: (
    projectId: number,
    segmentNo: number,
    opts: { window?: number; maxEntities?: number; characters?: string | null } = {},
  ) => {
    const p = new URLSearchParams({ segment_no: String(segmentNo) });
    if (opts.window != null) p.set("window", String(opts.window));
    if (opts.maxEntities != null) p.set("max_entities", String(opts.maxEntities));
    if (opts.characters) p.set("characters", opts.characters);
    return request<KgV3Slice>(`/projects/${projectId}/kg-v3/slice?${p}`);
  },

  /** 渲染成 prompt 文本（看 generate 实际注入什么）。参数与 kgV3Slice 对齐。 */
  kgV3SlicePrompt: (
    projectId: number,
    segmentNo: number,
    opts: { window?: number; maxEntities?: number; characters?: string | null } = {},
  ) => {
    const p = new URLSearchParams({ segment_no: String(segmentNo) });
    if (opts.window != null) p.set("window", String(opts.window));
    if (opts.maxEntities != null) p.set("max_entities", String(opts.maxEntities));
    if (opts.characters) p.set("characters", opts.characters);
    return request<{ text: string }>(`/projects/${projectId}/kg-v3/slice/prompt?${p}`);
  },

  /** 关系演变曲线（strength 历史）。 */
  kgV3RelationCurve: (projectId: number, fromName: string, toName: string) =>
    request<{ from: string; to: string; curve: { rel_type: string; chapter: number | null; strength: number; note: string | null }[] }>(
      `/projects/${projectId}/kg-v3/relations/curve?from=${encodeURIComponent(fromName)}&to=${encodeURIComponent(toName)}`,
    ),

  /** 人物情报追踪：character 此刻是否知道 fact。 */
  kgV3Knows: (projectId: number, character: string, fact: string) =>
    request<{ character: string; fact: string; knows: boolean }>(
      `/projects/${projectId}/kg-v3/knowledge?character=${encodeURIComponent(character)}&fact=${encodeURIComponent(fact)}`,
    ),

  /** 节奏分析：最近 N 段每实体的 mention 分布。 */
  kgV3Rhythm: (projectId: number, window = 10) =>
    request<{ segments: number[]; top_entities: { name: string; kind: string; mentions: number }[] }>(
      `/projects/${projectId}/kg-v3/rhythm?window=${window}`,
    ),

  /** 事件列表（含因果链），sequence 升序。 */
  kgV3Events: (projectId: number, limit = 200, eventType?: string | null) => {
    const p = new URLSearchParams({ limit: String(limit) });
    if (eventType) p.set("event_type", eventType);
    return request<KgV3EventsResponse>(`/projects/${projectId}/kg-v3/events?${p}`);
  },

  /** 作者豁免：认定某告警是故意的，Judge 以后不再报。 */
  kgV3Exempt: (projectId: number, body: KgV3ExemptRequest) =>
    request<{ exempted: boolean; rule: string; entity: string }>(
      `/projects/${projectId}/kg-v3/exemptions`,
      jsonInit("POST", body),
    ),

  /** 豁免清单。 */
  kgV3ListExemptions: (projectId: number) =>
    request<{ exemptions: { rule: string | null; entity: string | null; note: string | null }[] }>(
      `/projects/${projectId}/kg-v3/exemptions`,
    ),

  /** 撤销豁免：Judge 恢复报告该告警。 */
  kgV3RevokeExemption: (projectId: number, rule: string, entity: string) =>
    request<{ revoked: number; rule: string; entity: string }>(
      `/projects/${projectId}/kg-v3/exemptions?rule=${encodeURIComponent(rule)}&entity=${encodeURIComponent(entity)}`,
      { method: "DELETE" },
    ),

  /** Judge 告警历史（落库的，按段倒序，含 exempted 标记与规则清单）。 */
  kgV3JudgeFindings: (projectId: number) =>
    request<KgV3JudgeFindingsResponse>(`/projects/${projectId}/kg-v3/judge/findings`),

  /** v2.1：文风告警历史（engine 落库 style_narrative.style_warnings，按段倒序）。 */
  kgV3StyleWarnings: (projectId: number) =>
    request<KgV3StyleWarningsResponse>(`/projects/${projectId}/kg-v3/style-warnings`),

  /** 文风档案的禁用词冲突（只读；error 级会挡住生成）。 */
  styleNarrativeConflicts: (projectId: number) =>
    request<StyleNarrativeConflictsResponse>(
      `/projects/${projectId}/style-narrative/conflicts`,
    ),

  /** 项目角色清单（mention 降序）。 */
  kgV3Characters: (projectId: number, limit = 200) =>
    request<{ characters: KgV3Character[] }>(
      `/projects/${projectId}/kg-v3/characters?limit=${limit}`,
    ),

  /** 关系清单（strength 降序，含两端实体名）。 */
  kgV3Relations: (projectId: number, limit = 300) =>
    request<{ relations: KgV3Relation[] }>(
      `/projects/${projectId}/kg-v3/relations?limit=${limit}`,
    ),

  /** 批抽 worker 状态：线程存活/队列积压/汇总计数/最近行。 */
  kgV3WorkerStatus: (projectId: number) =>
    request<KgV3WorkerStatus>(`/projects/${projectId}/kg-v3/worker/status`),

  /** 书维度现状：每表在范围内/被排除的行数，章号未知与区间漂移分开计数。 */
  kgV3BookScope: (projectId: number) =>
    request<KgV3BookScopeResponse>(`/projects/${projectId}/kg-v3/book-scope`),

  /** 语料摄取窗口进度：状态聚合 + 失败归类 + 原始 error（只读）。 */
  kgV3CorpusWindows: (projectId: number, novelId?: number | null) => {
    const q = novelId ? `?novel_id=${novelId}` : "";
    return request<KgV3CorpusWindowsResponse>(
      `/projects/${projectId}/kg-v3/corpus-windows${q}`,
    );
  },

  /** 手动重捞失败的段（按 run id 列表）。 */
  kgV3Requeue: (projectId: number, runIds: number[]) =>
    request<{ requeued: number; missing: number[] }>(
      `/projects/${projectId}/kg-v3/worker/requeue`,
      jsonInit("POST", { run_ids: runIds }),
    ),

  /** 为「压根没有入队行」的已生成段补建任务并入队。 */
  kgV3Backfill: (projectId: number) =>
    request<KgBackfillResponse>(
      `/projects/${projectId}/kg-v3/worker/backfill`,
      { method: "POST" },
    ),

  /** 恢复停在 running 的批抽行（stuckOnly=false = 全部 running）。 */
  kgV3Recover: (projectId: number, stuckOnly = true) =>
    request<KgRecoverResponse>(
      `/projects/${projectId}/kg-v3/worker/recover?stuck_only=${stuckOnly ? "true" : "false"}`,
      { method: "POST" },
    ),

  // ---------- KG v3：世界观 / 剧情时间线 ----------

  /** 世界观：`novelId=null` 表示本书（生成正文）的 KG。 */
  kgV3Worldview: (projectId: number, novelId: number | null) =>
    request<KgWorldviewResponse>(
      `/projects/${projectId}/kg-v3/worldview${novelId == null ? "" : `?novel_id=${novelId}`}`,
    ),

  /** 剧情时间线：`novelId=null` 表示本书（生成正文）的 KG。 */
  kgV3StoryTimeline: (
    projectId: number,
    novelId: number | null,
    opts: { fromChapter?: number; offset?: number; limit?: number } = {},
  ) => {
    const p = new URLSearchParams();
    if (novelId != null) p.set("novel_id", String(novelId));
    if (opts.fromChapter != null) p.set("from_chapter", String(opts.fromChapter));
    if (opts.offset != null) p.set("offset", String(opts.offset));
    if (opts.limit != null) p.set("limit", String(opts.limit));
    const q = p.toString();
    return request<KgStoryTimelineResponse>(
      `/projects/${projectId}/kg-v3/timeline${q ? `?${q}` : ""}`,
    );
  },

  // ---------- 对话式创作引导 ----------

  /** 恢复引导：没有会话时 session=null（前端展示干净的空对话）。 */
  getWizard: (projectId: number) =>
    request<WizardStateResponse>(`/assistant/wizard/${projectId}`),

  /** 开始/恢复：restart=true 会放弃当前会话重新问。 */
  startWizard: (
    projectId: number,
    restart = false,
    prefs: { mode?: "flow" | "free"; auto_pilot?: boolean } = {},
  ) =>
    request<WizardStateResponse>(
      "/assistant/wizard/start",
      jsonInit("POST", { project_id: projectId, restart, ...prefs }),
    ),

  /** 提交一步答案；skip=true 表示采用卡片默认值。 */
  answerWizard: (projectId: number, body: WizardAnswerRequest) =>
    request<WizardAnswerResponse>(
      `/assistant/wizard/${projectId}/answer`,
      jsonInit("POST", body),
    ),

  /** AI 接管：打开/关闭并立即代答非关键项，停在下一个关键问题。 */
  autoFillWizard: (
    projectId: number,
    body: { auto_pilot?: boolean; mode?: "flow" | "free" } = {},
  ) =>
    request<WizardStateResponse>(
      `/assistant/wizard/${projectId}/auto-fill`,
      jsonInit("POST", body),
    ),

  backWizard: (projectId: number) =>
    request<WizardStateResponse>(`/assistant/wizard/${projectId}/back`, jsonInit("POST", {})),

  /** 退出引导：放弃当前会话（不写项目字段），释放「引导中」的会话锁。 */
  abortWizard: (projectId: number) =>
    request<WizardStateResponse>(`/assistant/wizard/${projectId}/abort`, jsonInit("POST", {})),

  /** 重新生成角色卡（names 为空 = 全部），写回剧情圣经。 */
  regenerateWizardCards: (projectId: number, names: string[] = []) =>
    request<{
      ok: boolean;
      bible: Record<string, unknown>;
      character_cards: {
        generated: number;
        names: string[];
        missing?: string[];
        collisions: number;
        reason?: string;
      };
      message: string;
    }>(
      `/assistant/wizard/${projectId}/character-cards/regenerate`,
      jsonInit("POST", { names }),
    ),

  /** 蒸馏完成后：只用文风档案重建角色卡（不改剧情圣经）。 */
  rebuildWizardCardsWithArchive: (projectId: number) =>
    request<{
      ok: boolean;
      character_cards: {
        generated: number;
        names: string[];
        missing?: string[];
        collisions: number;
        reason?: string;
      };
      message: string;
    }>(
      `/assistant/wizard/${projectId}/character-cards/rebuild-with-archive`,
      jsonInit("POST", {}),
    ),

  /** 手工保存一张角色卡（来源标为 user，批量重生成不会覆盖）。 */
  updateWizardCard: (
    projectId: number,
    name: string,
    card: Record<string, unknown>,
  ) =>
    request<{
      ok: boolean;
      bible: Record<string, unknown>;
      card: Record<string, unknown>;
      character_cards: {
        generated: number;
        names: string[];
        missing?: string[];
        collisions: number;
        reason?: string;
      };
      message: string;
    }>(
      `/assistant/wizard/${projectId}/character-cards/${encodeURIComponent(name)}`,
      jsonInit("PUT", { card }),
    ),

  /** 把角色从剧情圣经整体移除（同时清理涉及 TA 的关系）。 */
  removeWizardCharacter: (projectId: number, name: string) =>
    request<{
      ok: boolean;
      bible: Record<string, unknown>;
      removed_relationships: number;
      /** 对应设定卡的处理结果：未手改则删，手改过则停用。 */
      story_card?: { deleted: boolean; disabled: boolean };
      message: string;
    }>(
      `/assistant/wizard/${projectId}/characters/${encodeURIComponent(name)}`,
      { method: "DELETE" },
    ),

  /** 删除一张角色卡（只删卡，角色仍留在剧情圣经里）。 */
  deleteWizardCard: (projectId: number, name: string) =>
    request<{
      ok: boolean;
      bible: Record<string, unknown>;
      character_cards: {
        generated: number;
        names: string[];
        missing?: string[];
        collisions: number;
        reason?: string;
      };
      message: string;
    }>(
      `/assistant/wizard/${projectId}/character-cards/${encodeURIComponent(name)}`,
      { method: "DELETE" },
    ),

  /** 直接打字：可能被解析成作答，也可能是追问（追问不推进流程）。 */
  sayWizard: (
    projectId: number,
    text: string,
    prefs: { mode?: "flow" | "free"; auto_pilot?: boolean } = {},
  ) =>
    request<WizardSayResponse>(
      `/assistant/wizard/${projectId}/say`,
      jsonInit("POST", { text, ...prefs }),
    ),

  /**
   * 撤销一次引导内写操作（档位 / 采样章数 / 字数 / 题材 / 风格 / 大纲 / 流程改写）。
   *
   * 不传 `auditId` = 撤销最近一次可撤销的操作。触发蒸馏不可撤销
   * （后端返回 `undoable:false`），这类操作只能等任务跑完再看结果。
   */
  undoWizard: (projectId: number, auditId?: number | null) =>
    request<WizardSayResponse>(
      `/assistant/wizard/${projectId}/undo`,
      jsonInit("POST", auditId ? { audit_id: auditId } : {}),
    ),

  /**
   * 拉「未消费的蒸馏通知 + 最近一条任务状态」。
   *
   * 一次轮询两用：`distill` 更新卡片里的一句话进度，`items` 是待展示的
   * 完成回执 / 疑似卡住提醒。服务重启后未消费的行仍在库里，所以断线重连、
   * 隔天回来都能补发。
   */
  listWizardNotices: (projectId: number) =>
    request<WizardNoticeListResponse>(`/assistant/wizard/${projectId}/notices`),

  /** 通知已展示给用户，标掉，避免下次进来重复弹。 */
  ackWizardNotice: (projectId: number, noticeId: number) =>
    request<{ ok: boolean; id: number }>(
      `/assistant/wizard/${projectId}/notices/${noticeId}/ack`,
      jsonInit("POST", {}),
    ),

  /** 「先不用」自动调研出的方法包草稿：按项目标成已忽略，刷新后不再弹。 */
  dismissGenrePackDraft: (projectId: number, packId: string) =>
    request<{ ok: boolean; dismissed: boolean; id?: number }>(
      `/assistant/wizard/${projectId}/genre-pack-drafts/${encodeURIComponent(packId)}/dismiss`,
      jsonInit("POST", {}),
    ),

  /**
   * 对话记录（跨退出存活）：进入助手时用它重建历史气泡。
   *
   * `GET /{project_id}` 只给「当前停在哪一题」，本接口给「之前说过什么」。
   * 两者拼起来才是完整对话。
   */
  listWizardMessages: (projectId: number, limit = 200) =>
    request<WizardMessageListResponse>(
      `/assistant/wizard/${projectId}/messages?limit=${encodeURIComponent(String(limit))}`,
    ),

  /** 追加一条对话消息（章节卡 / 只读通知）。 */
  appendWizardMessage: (
    projectId: number,
    body: {
      role?: "user" | "assistant";
      kind?: "plain" | "chapter" | "notice";
      text?: string;
      payload?: Record<string, unknown>;
      dedupe_key?: string;
    },
  ) =>
    request<{
      id: number;
      role: string;
      kind: string;
      text: string;
      payload: Record<string, unknown>;
      created_at: string | null;
    }>(`/assistant/wizard/${projectId}/messages`, jsonInit("POST", body)),

  /** 章前「这一章怎么开头」：模型 3 条 + 规则兜底。 */
  chapterOpeningOptions: (
    projectId: number,
    body: { chapter?: number | null; use_model?: boolean } = {},
  ) =>
    request<ChapterOpeningResult>(
      `/projects/${projectId}/chapter-opening-options`,
      jsonInit("POST", body),
    ),

  /** 右侧写作进度：当前章 / 大纲 / 时间线节点。 */
  writingProgress: (projectId: number) =>
    request<WritingProgress>(`/projects/${projectId}/writing-progress`),

  /** 章节正文的句子区间（选句/改句用）。 */
  listGenerationSentences: (projectId: number, generationId: number) =>
    request<GenerationSentencesResponse>(
      `/generations/${projectId}/${generationId}/sentences`,
    ),

  /** 从汇总卡片跳回已答过的某一步。 */
  gotoWizard: (projectId: number, stepKey: string) =>
    request<WizardStateResponse>(
      `/assistant/wizard/${projectId}/goto`,
      jsonInit("POST", { step_key: stepKey }),
    ),

  commitWizard: (projectId: number) =>
    request<WizardAnswerResponse>(`/assistant/wizard/${projectId}/commit`, jsonInit("POST", {})),

  /** 按已确认的配置开写（复用 generate_loop，串行逐段）。可能跑几分钟。 */
  runWizard: (projectId: number) =>
    request<WizardRunResponse>(`/assistant/wizard/${projectId}/run`, jsonInit("POST", {})),

  /** 角色对话：一次一问，不写正文。 */
  wizardRoleChat: (projectId: number, message: string, history: { role: string; content: string }[]) =>
    request<WizardRoleChatResponse>(
      `/assistant/wizard/${projectId}/role-chat`,
      jsonInit("POST", { message, history }),
    ),

  // ==================================================================
  // 工序链（批 9 后端已落，前端在批 10 接线）
  // ==================================================================
  /** 当前项目的工序链状态（服务端每次重新评估，不是日志）。 */
  getWorkflow: (projectId: number) =>
    request<WorkflowState>(`/projects/${projectId}/workflow`),

  /** 单条提案的完整内容（正文修订要给人看「改哪几句」）。 */
  getProposal: (proposalId: number) =>
    request<AssistantProposalDetailResponse>(`/assistant/proposals/${proposalId}`),

  rejectProposal: (proposalId: number) =>
    request<AssistantProposalActionResponse>(
      `/assistant/proposals/${proposalId}/reject`,
      jsonInit("POST", { action: "reject" }),
    ),

  // —— 动作提案：agent 提「做什么事」，人批了才执行 ——
  listActionProposals: (projectId: number, status?: string | null) =>
    request<ActionProposalListResponse>(
      `/assistant/action-proposals?project_id=${projectId}` +
        (status ? `&status=${encodeURIComponent(status)}` : ""),
    ),

  /** 创建动作提案（卡片确认后原样回传；这一步只记下，不执行）。 */
  createActionProposal: (body: ActionProposalCreateRequest) =>
    request<{ proposal: ActionProposalOut; note: string }>(
      "/assistant/action-proposals",
      jsonInit("POST", body),
    ),

  approveActionProposal: (proposalId: number) =>
    request<{ proposal: ActionProposalOut; next_action: string; note: string }>(
      `/assistant/action-proposals/${proposalId}/approve`,
      jsonInit("POST", { action: "approve" }),
    ),

  /** 执行动作提案：前提漂移会 409（stale），不会带着旧前提硬跑。 */
  applyActionProposal: (proposalId: number) =>
    request<{ proposal: ActionProposalOut; result: Record<string, unknown>; note: string }>(
      `/assistant/action-proposals/${proposalId}/apply`,
      jsonInit("POST", { action: "apply" }),
    ),

  rejectActionProposal: (proposalId: number) =>
    request<{ proposal: ActionProposalOut; note: string }>(
      `/assistant/action-proposals/${proposalId}/reject`,
      jsonInit("POST", { action: "reject" }),
    ),

  // —— 角色对话（第三板块）：产物是对话记录，不进正文主线 ——
  roleplayCharacters: (projectId: number) =>
    request<RoleplayCharactersResponse>(`/projects/${projectId}/roleplay/characters`),

  roleplayChat: (
    projectId: number,
    body: { character: string; question: string; novel_ids?: number[]; k?: number },
  ) =>
    request<RoleplayChatResult>(
      `/projects/${projectId}/roleplay/chat`,
      jsonInit("POST", body),
    ),

  roleplayMessages: (projectId: number, character?: string) =>
    request<{ messages: RoleplayMessage[] }>(
      `/projects/${projectId}/roleplay/messages` +
        (character ? `?character=${encodeURIComponent(character)}` : ""),
    ),

  // ---------- 章纲写入/编辑（独立页 /projects/:id/outline） ----------

  /**
   * 按区间查章纲。缺省 to 由后端取 max(章纲长度, 已写章数)，
   * 已写却没章纲的章（历史 41–43）会以 status="missing" 显式返回。
   */
  listChapterOutline: (
    projectId: number,
    fromChapter = 1,
    toChapter?: number | null,
  ) => {
    const p = new URLSearchParams({ from_chapter: String(fromChapter) });
    if (toChapter != null) p.set("to_chapter", String(toChapter));
    return request<ChapterOutlineListResponse>(
      `/projects/${projectId}/chapter-outline?${p}`,
    );
  },

  /** 单章保存：必须 confirm=true 且指纹一致，否则 409。 */
  putChapterOutline: (
    projectId: number,
    chapter: number,
    body: ChapterOutlinePutRequest,
  ) =>
    request<ChapterOutlineWriteResponse>(
      `/projects/${projectId}/chapter-outline/${chapter}`,
      jsonInit("PUT", body),
    ),

  /** 显式标记某章缺失（写空串）；需要当前指纹，防止覆盖别人的改动。 */
  deleteChapterOutline: (projectId: number, chapter: number, fingerprint: string) =>
    request<ChapterOutlineWriteResponse>(
      `/projects/${projectId}/chapter-outline/${chapter}?expected_fingerprint=${encodeURIComponent(fingerprint)}`,
      { method: "DELETE" },
    ),

  /** 区间保存 / 应用草稿：校验失败整批不落库（422，detail.report 带错误位置）。 */
  applyChapterOutline: (projectId: number, body: ChapterOutlineApplyRequest) =>
    request<ChapterOutlineWriteResponse>(
      `/projects/${projectId}/chapter-outline/apply`,
      jsonInit("POST", body),
    ),

  /** AI 起草：只返回候选 + 指纹 + 预校验，不写库；确认后走 apply。 */
  draftChapterOutline: (projectId: number, body: ChapterOutlineDraftRequest) =>
    request<ChapterOutlineDraftResponse>(
      `/projects/${projectId}/chapter-outline/draft`,
      jsonInit("POST", body),
    ),

  /** 大纲 Agent：登记异步任务（模型调用是分钟级，不阻塞请求）。 */
  generateFullOutline: (
    projectId: number,
    body: { chapters?: number; force?: boolean; keep_existing?: boolean } = {},
  ) =>
    request<{ status: string; job_id?: number; chapters?: number }>(
      `/projects/${projectId}/outline/full`,
      jsonInit("POST", body),
    ),

  /** 轮询全量大纲任务。 */
  getFullOutlineJob: (projectId: number, jobId: number) =>
    request<{
      job_id: number;
      status: string;
      stage?: string | null;
      error?: string | null;
      result?: {
        status?: string;
        chapters?: number;
        expected?: number;
        missing?: number[];
        characters?: number;
        events?: number;
        timeline?: number;
        kept?: number;
        reason?: string;
        story_status?: string | null;
        story_plan?: { arcs?: number; units_complete?: boolean } | null;
        arc_coverage?: { ok?: boolean; issues?: unknown[] } | null;
      } | null;
    }>(`/projects/${projectId}/outline/jobs/${jobId}`),

  /** 全书剧情计划（只读）：预算 / 弧线 / 单元，供章纲页核对节奏。 */
  getStoryPlan: (projectId: number) =>
    request<StoryPlanResponse>(`/projects/${projectId}/story-plan`),

  /** 章纲体检：登记语义审计任务（后台跑，轮询）。 */
  startOutlineQaAudit: (
    projectId: number,
    body: {
      from_chapter?: number;
      to_chapter?: number;
      chunk_size?: number;
      overlap?: number;
      severity?: string[];
    } = {},
  ) =>
    request<{ status: string; job_id?: number }>(
      `/projects/${projectId}/outline/qa/audit`,
      jsonInit("POST", body),
    ),

  /** 章纲体检：轮询审计/去重计划任务。 */
  getOutlineQaJob: (projectId: number, jobId: number) =>
    request<OutlineQaJob>(
      `/projects/${projectId}/outline/qa/jobs/${jobId}`,
    ),

  /** 章纲体检：读取最近审计 / 计划 / 门禁 / 应用回执。 */
  getOutlineQaReport: (projectId: number) =>
    request<OutlineQaReportBundle>(
      `/projects/${projectId}/outline/qa/report`,
    ),

  /** 章纲体检：同步运行确定性门禁。 */
  runOutlineQaGate: (
    projectId: number,
    body: {
      threshold?: number;
      scan_names?: boolean;
      candidates?: string[];
      max_repeat?: number;
      max_duplicate_types?: number;
    } = {},
  ) =>
    request<OutlineQaGateResult>(
      `/projects/${projectId}/outline/qa/gate`,
      jsonInit("POST", body),
    ),

  /** 章纲体检：按最近审计生成去重计划（后台跑）。 */
  /** C10-b：只修不重生成（对已有章纲跑语义修复 + 连续性修复）。 */
  startOutlineQaRepair: (
    projectId: number,
    body: { from_chapter?: number; to_chapter?: number; severity?: string[]; max_chapters?: number },
  ) =>
    request<{ status: string; job_id?: number }>(
      `/projects/${projectId}/outline/qa/repair`, jsonInit("POST", body)),
  startOutlineQaDedup: (
    projectId: number,
    body: {
      max_chapters?: number;
      batch_size?: number;
      context?: number;
      prefix_chapters?: number;
    } = {},
  ) =>
    request<{ status: string; job_id?: number }>(
      `/projects/${projectId}/outline/qa/dedup`,
      jsonInit("POST", body),
    ),

  /** 章纲体检：应用已生成的去重计划（写库）。 */
  applyOutlineQaDedup: (projectId: number) =>
    request<OutlineQaApplyResult>(
      `/projects/${projectId}/outline/qa/dedup/apply`,
      jsonInit("POST", { confirm: true }),
    ),

  /** 作者 Agent：登记异步编排任务（大纲 → 写手 → 助理终审）。 */
  runAuthorAgent: (
    projectId: number,
    body: {
      chapter_range?: string;
      max_chars?: number;
      auto_rework?: boolean;
      max_rework_rounds?: number;
    } = {},
  ) =>
    request<{ status: string; job_id: number }>(
      `/projects/${projectId}/author/run`,
      jsonInit("POST", body),
    ),

  /** 轮询作者编排任务。 */
  getAuthorJob: (projectId: number, jobId: number) =>
    request<{
      job_id: number;
      status: string;
      stage?: string | null;
      chapter_range?: string | null;
      error?: string | null;
      result?: AuthorRunResult | null;
    }>(`/projects/${projectId}/author/jobs/${jobId}`),

  /** 助理终审历史（最新在前）。 */
  listAssistantReviews: (projectId: number, limit = 20) =>
    request<{ items: AssistantReviewRecord[] }>(
      `/projects/${projectId}/assistant-reviews?limit=${limit}`,
    ),

  // ---------- 设定卡（人物 / 场景 / 道具） ----------
  /** 返回字段 schema 与全部卡片（含停用卡）。 */
  listStoryCards: (projectId: number) =>
    request<StoryCardListResponse>(`/projects/${projectId}/story-cards`),

  /** 从剧情圣经与知识图谱补卡：只新增、不覆盖，可重复调用。 */
  syncStoryCards: (projectId: number) =>
    request<StoryCardSyncResponse>(
      `/projects/${projectId}/story-cards/sync`,
      { method: "POST" },
    ),

  createStoryCard: (projectId: number, body: StoryCardCreateRequest) =>
    request<StoryCardOut>(
      `/projects/${projectId}/story-cards`,
      jsonInit("POST", body),
    ),

  patchStoryCard: (projectId: number, cardId: number, body: StoryCardPatchRequest) =>
    request<StoryCardOut>(
      `/projects/${projectId}/story-cards/${cardId}`,
      jsonInit("PATCH", body),
    ),

  deleteStoryCard: (projectId: number, cardId: number) =>
    request<{ ok: boolean; deleted_id: number }>(
      `/projects/${projectId}/story-cards/${cardId}`,
      { method: "DELETE" },
    ),

  // ---------- 世界观（一句话世界 / 硬规则 / 势力与地点） ----------
  getBackground: (projectId: number) =>
    request<WorldBackgroundResponse>(`/projects/${projectId}/background`),

  saveBackground: (projectId: number, body: WorldBackgroundSaveRequest) =>
    request<{ ok: boolean; background: WorldBackgroundResponse["background"] }>(
      `/projects/${projectId}/background`,
      jsonInit("POST", body),
    ),

  /** AI 补一份，只返回建议、不落库；作者点「采纳」再走 saveBackground。 */
  generateBackground: (projectId: number, body: WorldBackgroundGenerateRequest = {}) =>
    request<WorldBackgroundGenerateResponse>(
      `/projects/${projectId}/background/generate`,
      jsonInit("POST", body),
    ),

  // ---------- 伏笔台账 ----------
  listForeshadows: (projectId: number) =>
    request<ForeshadowListResponse>(`/projects/${projectId}/foreshadows`),

  createForeshadow: (projectId: number, body: ForeshadowCreateRequest) =>
    request<ForeshadowEntry>(
      `/projects/${projectId}/foreshadows`,
      jsonInit("POST", body),
    ),

  patchForeshadow: (projectId: number, entryId: number, body: ForeshadowPatchRequest) =>
    request<ForeshadowEntry>(
      `/projects/${projectId}/foreshadows/${entryId}`,
      jsonInit("PATCH", body),
    ),

  deleteForeshadow: (projectId: number, entryId: number) =>
    request<{ ok: boolean; deleted_id: number }>(
      `/projects/${projectId}/foreshadows/${entryId}`,
      { method: "DELETE" },
    ),

  /** 伏笔节奏规划（只读）：按章纲与级别排出埋设 / 升级 / 回收章。 */
  planForeshadows: (projectId: number) =>
    request<ForeshadowPlanResponse>(`/projects/${projectId}/foreshadows/plan`),

  /** 应用节奏规划：必须 confirm=true 才写库。 */
  applyForeshadowPlan: (projectId: number) =>
    request<ForeshadowPlanResponse>(
      `/projects/${projectId}/foreshadows/plan/apply`,
      jsonInit("POST", { confirm: true }),
    ),

  /** 把剧情圣经旧伏笔导入台账：按标题去重，只新增不覆盖。 */
  importForeshadows: (projectId: number) =>
    request<ForeshadowImportResponse>(
      `/projects/${projectId}/foreshadows/import`,
      { method: "POST" },
    ),

  /** 把 KG 里仍 open 的未填坑登记进台账：按标题去重，只新增不覆盖。 */
  importForeshadowsFromKg: (projectId: number) =>
    request<ForeshadowImportResponse>(
      `/projects/${projectId}/foreshadows/import-kg`,
      { method: "POST" },
    ),

  // ---------- 每本书专属素材包 ----------
  listMaterials: (
    projectId: number,
    params: {
      q?: string;
      status?: string;
      category?: string;
      year_from?: number | null;
      year_to?: number | null;
      unknown_year?: boolean;
      page?: number;
      page_size?: number;
    } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.q) search.set("q", params.q);
    if (params.status) search.set("status", params.status);
    if (params.category) search.set("category", params.category);
    if (params.year_from != null) search.set("year_from", String(params.year_from));
    if (params.year_to != null) search.set("year_to", String(params.year_to));
    if (params.unknown_year) search.set("unknown_year", "true");
    if (params.page) search.set("page", String(params.page));
    if (params.page_size) search.set("page_size", String(params.page_size));
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return request<ProjectMaterialListResponse>(
      `/projects/${projectId}/materials${suffix}`,
    );
  },

  materialToc: (projectId: number) =>
    request<MaterialToc>(`/projects/${projectId}/materials/toc`),

  /** 按新的年份规则重算存量素材（跳过手动素材）。 */
  reparseMaterialYears: (projectId: number) =>
    request<{ scanned: number; updated: number; cleared: number }>(
      `/projects/${projectId}/materials/reparse-years`,
      { method: "POST" },
    ),

  createMaterial: (projectId: number, body: MaterialCreateRequest) =>
    request<ProjectMaterial>(
      `/projects/${projectId}/materials`,
      jsonInit("POST", body),
    ),

  patchMaterial: (
    projectId: number,
    materialId: number,
    body: MaterialPatchRequest,
  ) =>
    request<ProjectMaterial>(
      `/projects/${projectId}/materials/${materialId}`,
      jsonInit("PATCH", body),
    ),

  deleteMaterial: (projectId: number, materialId: number) =>
    request<{ ok: boolean }>(
      `/projects/${projectId}/materials/${materialId}`,
      { method: "DELETE" },
    ),

  listMaterialJobs: (projectId: number, limit = 20) =>
    request<MaterialJobListResponse>(
      `/projects/${projectId}/materials/jobs?limit=${encodeURIComponent(String(limit))}`,
    ),

  startMaterialResearch: (
    projectId: number,
    body: { chapter_no?: number | null; queries?: string[] } = {},
  ) =>
    request<MaterialResearchJob>(
      `/projects/${projectId}/materials/jobs`,
      jsonInit("POST", body),
    ),

  getMaterialJob: (projectId: number, jobId: number) =>
    request<MaterialResearchJob>(
      `/projects/${projectId}/materials/jobs/${jobId}`,
    ),

  cancelMaterialJob: (projectId: number, jobId: number) =>
    request<MaterialResearchJob>(
      `/projects/${projectId}/materials/jobs/${jobId}/cancel`,
      { method: "POST" },
    ),

  // ---------- 自定义流派方法包（研究 → 确认 → 落库） ----------

  listGenrePacks: () =>
    request<{ packs: GenreMethodPack[] }>("/genre-packs"),

  listAvailableGenrePacks: () =>
    request<{ packs: GenreMethodPack[] }>("/genre-packs/available"),

  /** 解释这一刻用了哪些包、哪些小节被谁盖掉（只读诊断）。 */
  explainGenrePacks: (genre: string, moment = "draft") =>
    request<GenrePackMergeExplain>(
      `/genre-packs/explain?genre=${encodeURIComponent(genre)}&moment=${encodeURIComponent(moment)}`,
    ),

  /** 联网研究一个流派，返回草稿（不落库）。 */
  researchGenrePack: (genre: string) =>
    request<GenrePackResearchResponse>(
      "/genre-packs/research",
      jsonInit("POST", { genre }),
    ),

  saveGenrePack: (pack: GenreMethodPack, status: GenrePackStatus = "active") =>
    request<{ pack: GenreMethodPack }>(
      "/genre-packs",
      jsonInit("POST", { pack, status }),
    ),

  setGenrePackStatus: (id: string, status: GenrePackStatus) =>
    request<{ pack: GenreMethodPack }>(
      `/genre-packs/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { status }),
    ),

  deleteGenrePack: (id: string) =>
    request<{ deleted: string }>(
      `/genre-packs/${encodeURIComponent(id)}`,
      { method: "DELETE" },
    ),

};
