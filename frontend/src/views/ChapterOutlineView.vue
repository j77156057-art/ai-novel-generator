<script setup lang="ts">
defineOptions({ name: "ChapterOutlineView" });
/**
 * 章纲写入/编辑独立页（/projects/:id/outline）。
 *
 * 三条界面纪律：
 * 1. **逐章状态可见**：已确认 / 缺失 / 超出末章 / 正文已写但无章纲，各占一个标签；
 * 2. **写入必须人工确认**：单章保存与草稿应用都要勾选确认，AI 起草只出候选；
 * 3. **不许静默**：校验错误带命中词与原文位置，checks / skipped_checks 原样列出。
 */
import { computed, nextTick, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRoute } from "vue-router";
import { ApiError, api } from "@/api/client";
import ProjectNav from "@/components/ProjectNav.vue";
import type {
  ChapterOutlineCheck,
  ChapterOutlineDraftResponse,
  ChapterOutlineEntry,
  ChapterOutlineIssue,
  ChapterOutlineListResponse,
  ChapterOutlineValidation,
  ChapterOutlineWriteResponse,
  OutlineQaApplyResult,
  OutlineQaAuditReport,
  OutlineQaDedupPlan,
  OutlineQaGateResult,
  OutlineQaIssue,
  ProjectOut,
  StoryPlanResponse,
} from "@/api/types";

const route = useRoute();
const projectId = computed(() => Number(route.params.id));

const project = ref<ProjectOut | null>(null);
const data = ref<ChapterOutlineListResponse | null>(null);
/** 短篇按整篇一段写：没有章纲，起草与逐章编辑都不该出现。 */
const isShort = computed(() => project.value?.work_type === "short");
const loading = ref(false);
const loadError = ref<string | null>(null);

// 区间输入用字符串：空串 = 不自定上界，交给后端按 max(章纲长度, 已写章数) 决定。
const fromInput = ref("1");
const toInput = ref("");

type Flash = { kind: "ok" | "warn" | "err"; text: string };
const flash = ref<Flash | null>(null);
/** 最近一次保存/起草/写失败的校验回执；有它就一定展示，不折叠。 */
const report = ref<ChapterOutlineValidation | null>(null);

// —— 单章编辑 ——
const editing = ref<{ chapter: number; text: string; confirm: boolean } | null>(null);
const saving = ref(false);

// —— 视角（多视角项目）——
// 视角人物名单来自角色卡里 `pov: true` 的角色；没有就是单视角项目，
// 下拉不出现，章纲文本保持原样（不写 `【视角：X】`）。
const povNames = ref<string[]>([]);

/** 章纲条目里的视角标注：`第3章《旧宅》【视角：周宁】：事件`。 */
const POV_RE = /[【\[（(]\s*视角\s*[：:]\s*([^】\]）)]{1,20}?)\s*[】\]）)]/;

function parsePov(entry: string): { pov: string; text: string } {
  const m = POV_RE.exec(entry || "");
  if (!m) return { pov: "", text: entry || "" };
  const cleaned = (entry.slice(0, m.index) + entry.slice(m.index + m[0].length))
    .replace(/[：:]\s*[：:]/g, "：")
    .trim();
  return { pov: m[1].trim(), text: cleaned };
}

/** 把视角标注插回章纲：标题后、事件前；没有标题就放最前面。 */
function applyPov(text: string, pov: string): string {
  const name = (pov || "").trim();
  if (!name) return text;
  const m = /^(\s*第\s*[0-9一二三四五六七八九十百]+\s*[章回节][^：:]{0,30}?)([：:])/.exec(text);
  if (m) return `${m[1]}【视角：${name}】${m[2]}${text.slice(m[0].length)}`;
  return `【视角：${name}】${text}`;
}

/** 编辑框里的视角选择（与 `editing.text` 分开存，保存时再拼）。 */
const editingPov = ref("");

// —— AI 起草（只出候选） ——
const draftFromInput = ref("");
const draftToInput = ref("");
const direction = ref("");
const drafting = ref(false);
const draft = ref<ChapterOutlineDraftResponse | null>(null);
const draftEntries = ref<{ chapter: number; entry: string }[]>([]);
const draftConfirm = ref(false);
const resetTimeline = ref(false);
const applying = ref(false);

// —— 大纲 Agent：一次性生成全书大纲（会写库，非草稿） ——
const fullChapters = ref("");
const generatingFull = ref(false);
/** 已有章纲时默认保留，只补后面的章（长篇扩写）。 */
const keepExisting = ref(true);
const fullResult = ref<{
  status: string;
  chapters?: number;
  characters?: number;
  missing?: number[];
  kept?: number;
  reason?: string;
  story_status?: string | null;
  story_plan?: { arcs?: number; units_complete?: boolean } | null;
} | null>(null);

// —— 全书剧情计划（只读）：预算 / 弧线 / 单元 ——
const storyPlan = ref<StoryPlanResponse | null>(null);
const storyPlanError = ref<string | null>(null);

async function loadStoryPlan(): Promise<void> {
  storyPlanError.value = null;
  try {
    storyPlan.value = await api.getStoryPlan(projectId.value);
  } catch (err) {
    storyPlanError.value = describeError(err);
  }
}

// ---- 全书大纲任务：离开暂停轮询，回来续看 ----
// 任务本身在服务端跑，与页面无关；这里只停「前端每 2 秒查一次」的请求。
// jobId 记进 sessionStorage：即使页面被 keep-alive 淘汰或刷新，回来也能接上。
const pageAlive = ref(true);
const outlineJobKey = `outline-job:${projectId.value}`;
/** 暂停中的轮询在等「回到页面」：resolve(true) 继续，false 表示组件已卸载。 */
let resumeWaiters: Array<(resumed: boolean) => void> = [];

function waitUntilActive(): Promise<boolean> {
  if (pageAlive.value) return Promise.resolve(true);
  return new Promise((resolve) => resumeWaiters.push(resolve));
}

function rememberOutlineJob(jobId: number | null): void {
  try {
    if (jobId !== null) sessionStorage.setItem(outlineJobKey, String(jobId));
    else sessionStorage.removeItem(outlineJobKey);
  } catch {
    /* 隐私模式 / 配额满：只影响刷新后的续看，不影响本次 */
  }
}

/** 轮询一本已在跑的全书大纲任务；离开页面暂停请求，回来继续。 */
async function watchFullOutlineJob(jobId: number): Promise<void> {
  // 组件卸载（缓存淘汰）时保留 sessionStorage 里的 jobId，下次挂载继续续看。
  let stopByUnmount = false;
  try {
    let job = await api.getFullOutlineJob(projectId.value, jobId);
    let attempts = 0;
    while (job.status === "pending" || job.status === "running") {
      if (++attempts > 900) throw new Error("任务超时，请稍后刷新页面查看结果");
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (!pageAlive.value) {
        const resumed = await waitUntilActive();
        if (!resumed) {
          stopByUnmount = true;
          return;
        }
      }
      job = await api.getFullOutlineJob(projectId.value, jobId);
    }
    if (job.status === "failed") {
      throw new Error(job.error || "全书大纲生成失败");
    }

    const res = job.result ?? {};
    fullResult.value = { ...res, status: res.status ?? "generated" };
    if (res.status === "incomplete") {
      flash.value = {
        kind: "warn",
        text: `生成了 ${res.chapters ?? 0} 章，缺第 ${(res.missing || []).join("、")} 章`,
      };
    } else {
      const planNote = res.story_plan?.arcs
        ? ` · 弧线计划 ${res.story_plan.arcs} 条`
        : res.story_status === "failed"
          ? " · 弧线计划未通过（已按预算降级）"
          : "";
      flash.value = {
        kind: res.story_status === "failed" ? "warn" : "ok",
        text: `全书大纲已生成：${res.chapters ?? 0} 章 / ${res.characters ?? 0} 个人物${
          res.kept ? `（保留原有前 ${res.kept} 章）` : ""
        }${planNote}`,
      };
    }
    await load();
    void loadStoryPlan();
  } finally {
    if (!stopByUnmount) rememberOutlineJob(null);
    generatingFull.value = false;
  }
}

/** 重进页面时接上上次没看完的生成任务（刷新 / 缓存淘汰都适用）。 */
async function resumeStoredOutlineJob(): Promise<void> {
  let raw = "";
  try {
    raw = sessionStorage.getItem(outlineJobKey) || "";
  } catch {
    return;
  }
  const jobId = Number.parseInt(raw, 10);
  if (!Number.isInteger(jobId) || jobId <= 0) {
    rememberOutlineJob(null);
    return;
  }
  generatingFull.value = true;
  fullResult.value = null;
  try {
    await watchFullOutlineJob(jobId);
  } catch (err) {
    flash.value = { kind: "err", text: describeError(err) };
    generatingFull.value = false;
    rememberOutlineJob(null);
  }
}

async function generateFullOutline() {
  const outlineLen = data.value?.outline_len ?? 0;
  const hasOutline = outlineLen > 0;
  const keep = hasOutline && keepExisting.value;
  const raw = Number.parseInt(fullChapters.value || "", 10);
  const target = Number.isFinite(raw) && raw > 0 ? raw : undefined;
  if (hasOutline && keep) {
    const tail = target
      ? `第 ${outlineLen + 1}–${Math.max(target, outlineLen + 1)} 章`
      : `第 ${outlineLen + 1} 章之后`;
    if (!window.confirm(`保留现有前 ${outlineLen} 章章纲不变，只生成${tail}，确定继续？`)) {
      return;
    }
  } else if (
    hasOutline &&
    !window.confirm("这会覆盖现有章纲并重写人物/事件旁路数据，确定继续？")
  ) {
    return;
  }
  generatingFull.value = true;
  fullResult.value = null;
  flash.value = null;
  try {
    const created = await api.generateFullOutline(projectId.value, {
      chapters: target,
      force: hasOutline && !keep,
      keep_existing: keep,
    });
    if (created.status === "skipped") {
      flash.value = { kind: "warn", text: "已有大纲，未覆盖" };
      return;
    }
    const jobId = created.job_id;
    if (!jobId) throw new Error("任务创建失败，请重试");
    rememberOutlineJob(jobId);
    await watchFullOutlineJob(jobId);
  } catch (err) {
    flash.value = { kind: "err", text: describeError(err) };
  } finally {
    generatingFull.value = false;
  }
}

const counts = computed(() => {
  const entries = data.value?.entries ?? [];
  let confirmed = 0;
  let missing = 0;
  let writtenMissing = 0;
  let beyond = 0;
  for (const entry of entries) {
    if (entry.status === "confirmed") confirmed += 1;
    else if (entry.status === "beyond_end") beyond += 1;
    else if (entry.written) writtenMissing += 1;
    else missing += 1;
  }
  return { confirmed, missing, writtenMissing, beyond };
});

/** 展示哪份校验回执：写失败/写成功的优先，其次是草稿的预校验。 */
const shownReport = computed<ChapterOutlineValidation | null>(
  () => report.value ?? draft.value?.validation ?? null,
);

function parseChapter(raw: string): number | null {
  const n = Number.parseInt(raw, 10);
  return Number.isFinite(n) && n >= 1 ? n : null;
}

function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return `未写入：${err.message}`;
    if (err.status === 422 && extractValidation(err)) {
      return "校验未通过：整批都没有写入，逐条原因见下方校验结果。";
    }
    if (err.status === 503) return "未配置可用的模型渠道，无法起草。";
    if (
      err.status === 502 &&
      err.detail &&
      typeof err.detail === "object" &&
      (err.detail as { error?: string }).error === "draft_failed"
    ) {
      return "起草失败：模型连续几次返回都不合格式，这次没有写入。稍后可重试或换方向。";
    }
    return err.message;
  }
  return err instanceof Error ? err.message : String(err);
}

function extractValidation(err: unknown): ChapterOutlineValidation | null {
  if (!(err instanceof ApiError)) return null;
  const detail = err.detail;
  if (!detail || typeof detail !== "object") return null;
  const candidate = (detail as { report?: ChapterOutlineValidation }).report;
  if (candidate && Array.isArray(candidate.errors)) return candidate;
  return null;
}

function fmtChapters(list: number[]): string {
  const nums = [...list].sort((a, b) => a - b);
  const parts: string[] = [];
  let start = nums[0];
  let prev = nums[0];
  const flush = () => {
    parts.push(start === prev ? String(start) : `${start}–${prev}`);
  };
  for (const n of nums.slice(1)) {
    if (n === prev + 1) {
      prev = n;
      continue;
    }
    flush();
    start = n;
    prev = n;
  }
  flush();
  return parts.join("、");
}

async function load() {
  loading.value = true;
  loadError.value = null;
  try {
    const from = parseChapter(fromInput.value) ?? 1;
    const trimmed = toInput.value.trim();
    const to = trimmed ? parseChapter(trimmed) : null;
    if (trimmed && to == null) {
      throw new Error("结束章必须是 >= 1 的整数（留空表示到末章）。");
    }
    const [proj, res] = await Promise.all([
      project.value ? Promise.resolve(project.value) : api.getProject(projectId.value),
      api.listChapterOutline(projectId.value, from, to),
    ]);
    project.value = proj;
    data.value = res;
    // 视角人物名单：只取角色卡里标了 `pov: true` 的。取不到就按单视角处理，
    // 下拉不出现，章纲文本保持原样。
    try {
      const cards = await api.listCharacterCards(projectId.value);
      povNames.value = (cards.characters ?? [])
        .filter((c) => c.card?.pov === true)
        .map((c) => c.name)
        .filter(Boolean);
    } catch {
      povNames.value = [];
    }
    if (res.entries.length) {
      toInput.value = String(res.entries[res.entries.length - 1].chapter);
      fromInput.value = String(res.entries[0].chapter);
    }
    if (!draftFromInput.value) {
      // 起草默认从第一处缺失开始；没有缺失就从末章之后接。
      const first = res.first_missing_chapter ?? res.outline_len + 1;
      draftFromInput.value = String(first);
      draftToInput.value = String(first + 2);
    }
  } catch (err) {
    loadError.value = describeError(err);
  } finally {
    loading.value = false;
  }
}

function statusLabel(entry: ChapterOutlineEntry): string {
  if (entry.status === "confirmed") return "已确认";
  if (entry.status === "beyond_end") return "超出末章";
  return entry.written ? "正文已写·无章纲" : "缺失";
}

function statusClass(entry: ChapterOutlineEntry): string {
  if (entry.status === "confirmed") return "ok";
  if (entry.status === "beyond_end") return "info";
  return entry.written ? "err" : "warn";
}

function checkClass(status: string): string {
  if (status === "checked") return "ok";
  if (status === "skipped") return "warn";
  return "err";
}

function checkLabel(status: string): string {
  if (status === "checked") return "已检查";
  if (status === "skipped") return "已跳过";
  return "未通过";
}

/** 只展示有说明的检查项：没有 detail/reason 的「已检查 —」对作者没有信息量。 */
function visibleChecks(checks: ChapterOutlineCheck[]): ChapterOutlineCheck[] {
  return checks.filter((c) => Boolean(c.detail || c.reason));
}

/** 被跳过的检查项 → 人话（后端给的是 `规则:原因` 内部串，不直接摆给作者）。 */
const SKIPPED_CHECK_LABELS: Record<string, string> = {
  "outline_coverage:short_work": "短篇不分章，跳过章纲覆盖检查",
  "node_mapping:no_timeline": "还没有时间线，跳过节点映射检查",
  "authority_terms:no_entry": "这一章没有章纲，跳过权威专名检查",
  "time_window:no_entry": "这一章没有章纲，跳过时间窗检查",
  "time_window_between_chapters:no_absolute_time_tokens_in_range":
    "区间内没有绝对时间词，跳过章间时间窗检查",
  "time_window_node:no_node_windows": "还没有节点区间，跳过节点时间窗检查",
  "time_window_node:no_comparable_node_time_tokens":
    "节点里没有可比对的时间词，跳过节点时间窗检查",
  "authority_quoted:authority_empty_or_too_thin":
    "权威文本为空或太少，跳过专名引用检查",
  "authority_suffix:authority_empty_or_too_thin":
    "权威文本为空或太少，跳过物件检查",
};

function skippedCheckLabel(raw: string): string {
  return SKIPPED_CHECK_LABELS[raw] ?? "有一项检查因缺少前提被跳过";
}

/** 检查项的原因码 → 人话（`check.reason` 是内部枚举，不直接显示）。 */
const CHECK_REASON_LABELS: Record<string, string> = {
  no_absolute_time_tokens_in_range: "区间内没有绝对时间词",
  no_node_windows: "还没有节点区间",
  no_comparable_node_time_tokens: "节点里没有可比对的时间词",
  authority_empty_or_too_thin: "权威文本为空或太少",
  short_work: "短篇不分章",
  no_timeline: "还没有时间线",
  no_entry: "这一章没有章纲",
};

function checkReasonLabel(reason: string | null | undefined): string {
  if (!reason) return "";
  return CHECK_REASON_LABELS[reason] ?? "原因未知";
}

function issueExtra(item: ChapterOutlineIssue): string {
  const parts: string[] = [];
  if (item.term) parts.push(`命中词「${item.term}」`);
  if (item.position) {
    parts.push(`位置 ${item.position.start}–${item.position.end}：「${item.position.snippet}」`);
  }
  return parts.join("；");
}

function writeSummary(res: ChapterOutlineWriteResponse, what: string): string {
  const parts: string[] = [what];
  parts.push(res.changed.length ? `改动第 ${fmtChapters(res.changed)} 章` : "内容未变");
  if (res.auto_filled_missing.length) {
    parts.push(`自动补空第 ${fmtChapters(res.auto_filled_missing)} 章（已明确记录）`);
  }
  const impact = res.timeline_impact;
  if (impact.reset_timeline) {
    parts.push("时间线已清空，下次生成会重新规划");
  } else {
    if (impact.chapter_ranges_recomputed) parts.push("节点章区间已按新长度重算");
    if (impact.node_content_stale) parts.push("节点内容仍来自旧章纲，尚未重建");
  }
  return `${parts.join("；")}。`;
}

function afterWrite(res: ChapterOutlineWriteResponse, what: string) {
  report.value = res.validation;
  const stale = res.timeline_impact.node_content_stale && !res.timeline_impact.reset_timeline;
  flash.value = { kind: stale ? "warn" : "ok", text: writeSummary(res, what) };
  editing.value = null;
  void load();
}

// 逐章默认折叠：47 章全展开会变成一整面「文字墙」，先给一行摘要让人扫读，
// 需要看全文或编辑时再展开。编辑时自动展开对应章。
const openChapters = reactive<Record<number, boolean>>({});

function onChapterToggle(chapter: number, event: Event) {
  openChapters[chapter] = (event.target as HTMLDetailsElement).open;
}

function chapterPreview(entry: ChapterOutlineEntry): string {
  const text = (entry.entry ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "章纲还没写";
  return text.length > 46 ? text.slice(0, 46) + "…" : text;
}

function startEdit(entry: ChapterOutlineEntry) {
  openChapters[entry.chapter] = true;
  const parsed = parsePov(entry.entry ?? "");
  editing.value = { chapter: entry.chapter, text: parsed.text, confirm: false };
  editingPov.value = parsed.pov;
  report.value = null;
}

async function saveEdit() {
  const target = editing.value;
  if (!target || !data.value) return;
  saving.value = true;
  report.value = null;
  try {
    const res = await api.putChapterOutline(projectId.value, target.chapter, {
      // 视角标注在保存时拼回文本：后端只存纯文本，不认结构化视角字段。
      entry: applyPov(target.text, editingPov.value),
      expected_fingerprint: data.value.source_fingerprint,
      confirm: true,
    });
    afterWrite(res, `已保存第 ${target.chapter} 章`);
  } catch (err) {
    report.value = extractValidation(err);
    flash.value = { kind: "err", text: describeError(err) };
  } finally {
    saving.value = false;
  }
}

async function markMissing(entry: ChapterOutlineEntry) {
  if (!data.value) return;
  const ok = window.confirm(
    `把第 ${entry.chapter} 章标记为缺失？\n\n章纲会写成空串（界面显示为缺失），正文不受影响。`,
  );
  if (!ok) return;
  report.value = null;
  try {
    const res = await api.deleteChapterOutline(
      projectId.value,
      entry.chapter,
      data.value.source_fingerprint,
    );
    afterWrite(res, `第 ${entry.chapter} 章已标记缺失`);
  } catch (err) {
    report.value = extractValidation(err);
    flash.value = { kind: "err", text: describeError(err) };
  }
}

async function generateDraft() {
  const from = parseChapter(draftFromInput.value);
  const to = parseChapter(draftToInput.value);
  if (from == null || to == null || to < from) {
    flash.value = { kind: "err", text: "起草区间不合法：结束章必须 >= 起始章。" };
    return;
  }
  drafting.value = true;
  draft.value = null;
  draftEntries.value = [];
  draftConfirm.value = false;
  report.value = null;
  try {
    const res = await api.draftChapterOutline(projectId.value, {
      from_chapter: from,
      to_chapter: to,
      direction: direction.value.trim() || null,
    });
    draft.value = res;
    draftEntries.value = res.entries.map((item) => ({
      chapter: item.chapter,
      entry: item.entry ?? "",
    }));
    flash.value = {
      kind: res.validation.ok ? "ok" : "warn",
      text: `草稿已生成（第 ${res.from_chapter}–${res.to_chapter} 章），尚未写入；核对后再应用。`,
    };
  } catch (err) {
    flash.value = { kind: "err", text: describeError(err) };
  } finally {
    drafting.value = false;
  }
}

async function applyDraft() {
  const current = draft.value;
  if (!current) return;
  if (draftEntries.value.some((item) => !item.entry.trim())) {
    flash.value = { kind: "err", text: "有空白条目：要缺省请在应用后单独标记缺失。" };
    return;
  }
  applying.value = true;
  report.value = null;
  try {
    const res = await api.applyChapterOutline(projectId.value, {
      from_chapter: current.from_chapter,
      to_chapter: current.to_chapter,
      entries: draftEntries.value.map((item) => ({
        chapter: item.chapter,
        entry: item.entry.trim(),
      })),
      expected_fingerprint: current.source_fingerprint,
      confirm: true,
      reset_timeline: resetTimeline.value,
    });
    flash.value = {
      kind: res.timeline_impact.node_content_stale && !resetTimeline.value ? "warn" : "ok",
      text: writeSummary(res, `已应用第 ${current.from_chapter}–${current.to_chapter} 章草稿`),
    };
    report.value = res.validation;
    draft.value = null;
    draftEntries.value = [];
    draftConfirm.value = false;
    resetTimeline.value = false;
    void load();
  } catch (err) {
    report.value = extractValidation(err);
    flash.value = { kind: "err", text: describeError(err) };
  } finally {
    applying.value = false;
  }
}

// —— 章纲体检（C9 API） ——
const qaFrom = ref("1");
const qaTo = ref("");
const qaPrefix = ref("0");
const qaScanNames = ref(false);
const qaShowAll = ref(false);
const qaRunning = ref<"gate" | "audit" | "dedup" | "apply" | "repair" | null>(null);
const qaError = ref<string | null>(null);
const qaGate = ref<OutlineQaGateResult | null>(null);
const qaAudit = ref<OutlineQaAuditReport | null>(null);
const qaPlan = ref<OutlineQaDedupPlan | null>(null);
const qaApply = ref<OutlineQaApplyResult | null>(null);
const qaJobKey = `outline-qa-job:${projectId.value}`;

const qaRunningLabel = computed(() => {
  if (qaRunning.value === "gate") return "运行门禁";
  if (qaRunning.value === "audit") return "语义体检";
  if (qaRunning.value === "dedup") return "生成去重计划";
  if (qaRunning.value === "repair") return "修复章纲";
  if (qaRunning.value === "apply") return "应用改写";
  return "";
});

const qaIssueCounts = computed(() => {
  const list = qaAudit.value?.issues ?? [];
  const count = (severity: OutlineQaIssue["severity"]) =>
    list.filter((item) => item.severity === severity).length;
  return {
    total: list.length,
    high: count("high"),
    medium: count("medium"),
    low: count("low"),
  };
});

const qaVisibleIssues = computed(() => {
  const rank: Record<string, number> = { high: 0, medium: 1, low: 2 };
  const sorted = [...(qaAudit.value?.issues ?? [])].sort(
    (a, b) => (rank[a.severity] ?? 9) - (rank[b.severity] ?? 9) || a.chapter - b.chapter,
  );
  return qaShowAll.value ? sorted : sorted.slice(0, 30);
});

/** 体检成本小字：分块、模型调用、缓存命中率、tokens 与耗时。 */
const qaAuditMetrics = computed(() => {
  const metrics = qaAudit.value?.metrics;
  if (!metrics) return "";
  const num = (key: string): number | null => {
    const value = metrics[key];
    return typeof value === "number" ? value : null;
  };
  const chunks = num("chunks");
  if (chunks == null) return "";
  const parts = [`分块 ${chunks}`];
  const calls = num("calls");
  if (calls != null) parts.push(`模型调用 ${calls}`);
  const cached = num("cached_chunks");
  if (cached != null) parts.push(`缓存命中 ${cached}`);
  const rate = num("cache_hit_rate");
  if (rate != null) parts.push(`命中率 ${Math.round(rate * 100)}%`);
  const failed = metrics.failed_chunks;
  if (Array.isArray(failed) && failed.length) parts.push(`失败 ${failed.length}`);
  const prompt = num("prompt_tokens");
  const completion = num("completion_tokens");
  if (prompt || completion) parts.push(`tokens ${prompt ?? 0}/${completion ?? 0}`);
  const model = metrics.model;
  if (typeof model === "string" && model) parts.push(model);
  const elapsed = num("elapsed_seconds");
  if (elapsed != null) parts.push(`耗时 ${elapsed}s`);
  return parts.join(" · ");
});

function rememberQaJob(jobId: number | null, kind: "audit" | "dedup" | "repair" | null): void {
  try {
    if (jobId && kind) sessionStorage.setItem(qaJobKey, JSON.stringify({ jobId, kind }));
    else sessionStorage.removeItem(qaJobKey);
  } catch {
    /* 隐私模式 / 配额满：只影响刷新后的续看 */
  }
}

async function refreshQaReport(): Promise<void> {
  try {
    const report = await api.getOutlineQaReport(projectId.value);
    qaAudit.value = report.audit ?? null;
    qaGate.value = report.gate ?? null;
    qaPlan.value = report.dedup_plan ?? null;
    qaApply.value = report.dedup_apply ?? null;
  } catch {
    /* 体检报告不是页面主数据：失败不打断章纲主流程 */
  }
}

async function jumpToChapter(chapter: number): Promise<void> {
  fromInput.value = String(Math.max(1, chapter - 3));
  toInput.value = String(chapter + 3);
  await load();
  await nextTick();
  openChapters[chapter] = true;
  document.getElementById(`chapter-${chapter}`)?.scrollIntoView({
    behavior: "smooth",
    block: "center",
  });
}

async function watchQaJob(jobId: number, kind: "audit" | "dedup" | "repair"): Promise<void> {
  let stopByUnmount = false;
  try {
    let job = await api.getOutlineQaJob(projectId.value, jobId);
    let attempts = 0;
    while (job.status === "pending" || job.status === "running") {
      if (++attempts > 900) throw new Error("体检任务超时，请稍后刷新页面查看");
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (!pageAlive.value) {
        const resumed = await waitUntilActive();
        if (!resumed) {
          stopByUnmount = true;
          return;
        }
      }
      job = await api.getOutlineQaJob(projectId.value, jobId);
    }
    if (job.status === "failed") throw new Error(job.error || "体检任务失败");

    if (kind === "audit") {
      qaAudit.value = (job.result as OutlineQaAuditReport) ?? null;
      flash.value = {
        kind: "ok",
        text: `语义体检完成：${qaAudit.value?.issues.length ?? 0} 条问题`,
      };
    } else if (kind === "repair") {
      // repair 的 job.result 形状与 audit 不同（语义修复 + 连续性修复的回执），
      // 这里只给一句可读结论并刷新章纲与 QA 报告。
      const result = (job.result ?? {}) as Record<string, unknown>;
      const keys = Object.keys(result).filter(key => result[key]);
      flash.value = {
        kind: "ok",
        text: `章纲已按体检结论局部修复${keys.length ? `（${keys.join("、")}）` : ""}，请复核后决定是否启用。`,
      };
      await load();
    } else {
      qaPlan.value = (job.result as OutlineQaDedupPlan) ?? null;
      flash.value = {
        kind: "ok",
        text: `去重计划已生成：${qaPlan.value?.proposals.length ?? 0} 个提案`,
      };
    }
    await refreshQaReport();
  } finally {
    if (!stopByUnmount) {
      rememberQaJob(null, null);
      qaRunning.value = null;
    }
  }
}

async function resumeStoredQaJob(): Promise<void> {
  let raw = "";
  try {
    raw = sessionStorage.getItem(qaJobKey) || "";
  } catch {
    return;
  }
  if (!raw) return;
  let data: { jobId?: number; kind?: string };
  try {
    data = JSON.parse(raw) as { jobId?: number; kind?: string };
  } catch {
    rememberQaJob(null, null);
    return;
  }
  const jobId = Number(data.jobId);
  const kind = data.kind;
  if (!Number.isInteger(jobId) || jobId <= 0
      || !["audit", "dedup", "repair"].includes(kind || "")) {
    rememberQaJob(null, null);
    return;
  }
  const runKind = kind as "audit" | "dedup" | "repair";
  qaRunning.value = runKind;
  try {
    await watchQaJob(jobId, runKind);
  } catch (err) {
    qaError.value = describeError(err);
    qaRunning.value = null;
    rememberQaJob(null, null);
  }
}

async function runQaGate(): Promise<void> {
  qaRunning.value = "gate";
  qaError.value = null;
  try {
    qaGate.value = await api.runOutlineQaGate(projectId.value, {
      scan_names: qaScanNames.value,
    });
    flash.value = {
      kind: qaGate.value.status === "block" ? "err" : "ok",
      text: `门禁：${qaGate.value.status}`,
    };
  } catch (err) {
    qaError.value = describeError(err);
  } finally {
    if (qaRunning.value === "gate") qaRunning.value = null;
  }
}

async function runQaAudit(): Promise<void> {
  qaRunning.value = "audit";
  qaError.value = null;
  qaPlan.value = null;
  qaApply.value = null;
  try {
    const from = parseChapter(qaFrom.value) ?? 1;
    const to = parseChapter(qaTo.value) ?? undefined;
    const created = await api.startOutlineQaAudit(projectId.value, {
      from_chapter: from,
      to_chapter: to,
      chunk_size: 100,
      overlap: 5,
    });
    if (!created.job_id) throw new Error("任务创建失败，请重试");
    rememberQaJob(created.job_id, "audit");
    await watchQaJob(created.job_id, "audit");
  } catch (err) {
    qaError.value = describeError(err);
    qaRunning.value = null;
    rememberQaJob(null, null);
  }
}

async function runQaDedup(): Promise<void> {
  if (!qaAudit.value?.issues.length) {
    qaError.value = "请先运行语义体检，再生成去重计划。";
    return;
  }
  qaRunning.value = "dedup";
  qaError.value = null;
  try {
    const prefix = parseChapter(qaPrefix.value) ?? 0;
    const created = await api.startOutlineQaDedup(projectId.value, {
      max_chapters: 60,
      batch_size: 15,
      context: 3,
      prefix_chapters: prefix,
    });
    if (!created.job_id) throw new Error("任务创建失败，请重试");
    rememberQaJob(created.job_id, "dedup");
    await watchQaJob(created.job_id, "dedup");
  } catch (err) {
    qaError.value = describeError(err);
    qaRunning.value = null;
    rememberQaJob(null, null);
  }
}

async function runQaRepair(): Promise<void> {
  if (qaRunning.value !== null) return;
  qaRunning.value = "repair";
  qaError.value = null;
  try {
    const from = parseChapter(fromInput.value) ?? 1;
    const to = parseChapter(toInput.value) ?? 0;
    const created = await api.startOutlineQaRepair(projectId.value, {
      from_chapter: from,
      ...(to ? { to_chapter: to } : {}),
      severity: ["high", "medium"],
      max_chapters: 10,
    });
    if (!created.job_id) throw new Error("任务创建失败，请重试");
    rememberQaJob(created.job_id, "repair");
    await watchQaJob(created.job_id, "repair");
  } catch (err) {
    qaError.value = describeError(err);
    qaRunning.value = null;
    rememberQaJob(null, null);
  }
}

async function applyQaPlan(): Promise<void> {
  const count = qaPlan.value?.proposals.length ?? 0;
  if (!count) return;
  if (!window.confirm(`将应用 ${count} 章改写并写库，确定继续？`)) return;
  qaRunning.value = "apply";
  qaError.value = null;
  try {
    qaApply.value = await api.applyOutlineQaDedup(projectId.value);
    flash.value = {
      kind: "ok",
      text: `已应用 ${qaApply.value.applied.length} 章改写`,
    };
    await load();
    await refreshQaReport();
    qaGate.value = await api.runOutlineQaGate(projectId.value, {
      scan_names: qaScanNames.value,
    });
  } catch (err) {
    qaError.value = describeError(err);
  } finally {
    if (qaRunning.value === "apply") qaRunning.value = null;
  }
}

onMounted(async () => {
  await load();
  void loadStoryPlan();
  // 上次离开时还在跑的全书大纲任务：直接接上，不用用户重新点。
  void resumeStoredOutlineJob();
  void refreshQaReport();
  void resumeStoredQaJob();
});

// keep-alive 回来时重拉一次章纲：助手可能刚改过。正在编辑就不动，
// 避免把用户没保存的输入冲掉。
let outlineActivated = false;
onActivated(() => {
  // 先把暂停的轮询接上（首次挂载没有等待者，无副作用）。
  pageAlive.value = true;
  const waiters = resumeWaiters;
  resumeWaiters = [];
  for (const resolve of waiters) resolve(true);
  void refreshQaReport();

  if (!outlineActivated) {
    outlineActivated = true;
    return;
  }
  if (!editing.value) void load();
});

onDeactivated(() => {
  // 只停前端轮询：服务端的生成任务继续跑，回来再接着查。
  pageAlive.value = false;
});

onUnmounted(() => {
  pageAlive.value = false;
  const waiters = resumeWaiters;
  resumeWaiters = [];
  for (const resolve of waiters) resolve(false);
});
</script>

<template>
  <div class="outline-page">
  <ProjectNav :project-id="projectId" />
  <header class="outline-hero">
    <div class="hero-copy">
      <div class="eyebrow"><span class="hero-kicker-dot" aria-hidden="true"></span>02 · 项目 / 章纲</div>
      <div class="hero-title-row">
        <span class="hero-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M8 6h12M8 12h12M8 18h12" />
            <path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01" />
          </svg>
        </span>
        <h1>章纲</h1>
        <span v-if="project" class="hero-project">{{ project.title }}</span>
      </div>
      <p class="hero-lead">
        逐章可见：已确认、缺失、超出末章、正文已写但无章纲。写入必须勾选确认；校验未通过时整批都不会写入，
        错误会带命中词与原文位置。
      </p>
    </div>
    <div v-if="data && !isShort" class="hero-actions">
        <router-link class="btn hero-btn" :to="`/projects/${projectId}/story-plan`">全书总纲</router-link>
        <router-link class="btn hero-btn" :to="`/projects/${projectId}/chapter-view`" title="只读章节视图：由创作工坊启用的章节视图写作包驱动" data-testid="outline-open-chapter-view">章节视图（只读）</router-link>
        <router-link class="btn primary hero-btn" :to="`/projects/${projectId}/outline-room`">和助手推敲大纲与钩子</router-link>
    </div>
  </header>

  <div class="outline-scroll">
  <p v-if="flash" class="flash" :class="flash.kind" role="status" aria-live="polite">
    {{ flash.text }}
  </p>

  <div v-if="loading && !data" class="card state-panel" role="status" aria-live="polite">
    <p class="state-description">正在加载章纲…</p>
  </div>

  <div v-else-if="loadError" class="card state-panel" role="alert">
    <h2 class="state-title">章纲加载失败</h2>
    <p class="state-description">{{ loadError }}</p>
    <div class="state-actions">
      <button type="button" class="btn primary" @click="load">重新加载</button>
    </div>
  </div>

  <template v-else-if="data">
    <div v-if="!isShort" class="outline-kpis" aria-label="章纲状态概览">
      <div class="outline-kpi tone-ok">
        <span class="kpi-label"><i aria-hidden="true"></i>已确认</span>
        <strong>{{ counts.confirmed }}</strong>
        <small>已核对可用</small>
      </div>
      <div class="outline-kpi" :class="counts.missing ? 'tone-warn' : 'tone-muted'">
        <span class="kpi-label"><i aria-hidden="true"></i>缺失</span>
        <strong>{{ counts.missing }}</strong>
        <small>待补齐章纲</small>
      </div>
      <div class="outline-kpi" :class="counts.writtenMissing ? 'tone-err' : 'tone-muted'">
        <span class="kpi-label"><i aria-hidden="true"></i>正文已写·无章纲</span>
        <strong>{{ counts.writtenMissing }}</strong>
        <small>正文已写但缺蓝图</small>
      </div>
      <div class="outline-kpi" :class="counts.beyond ? 'tone-info' : 'tone-muted'">
        <span class="kpi-label"><i aria-hidden="true"></i>超出末章</span>
        <strong>{{ counts.beyond }}</strong>
        <small>当前区间越界提醒</small>
      </div>
    </div>

    <div class="outline-dashboard">
    <section class="card outline-panel outline-range">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">读取范围</div>
          <div class="card-title">区间查看</div>
        </div>
        <span class="panel-badge">按章号加载</span>
      </div>
      <div class="range-row">
        <div class="field">
          <label for="outline-from">起始章</label>
          <input id="outline-from" v-model="fromInput" class="input" type="number" min="1" />
        </div>
        <div class="field">
          <label for="outline-to">结束章（留空 = 到末章）</label>
          <input id="outline-to" v-model="toInput" class="input" type="number" min="1" />
        </div>
        <button type="button" class="btn primary outline-query-btn" :disabled="loading" @click="load">
          {{ loading ? "加载中…" : "加载" }}
        </button>
      </div>
      <p class="hint">
        <template v-if="isShort">短篇按整篇一段写，不分章，也没有章纲。</template>
        <template v-else>
          章纲共 {{ data.outline_len }} 章；正文已写到第 {{ data.written_chapters }} 章。
        </template>
      </p>
    </section>

    <section class="card outline-panel outline-checks">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">完整性</div>
          <div class="card-title">区间状态</div>
        </div>
        <span class="panel-badge">{{ data.entries.length }} 章</span>
      </div>
      <div class="stat-row">
        <span class="tag ok">已确认 {{ counts.confirmed }}</span>
        <span class="tag warn">缺失 {{ counts.missing }}</span>
        <span class="tag err">正文已写·无章纲 {{ counts.writtenMissing }}</span>
        <span class="tag info">超出末章 {{ counts.beyond }}</span>
      </div>
      <p v-if="data.missing_chapters.length" class="note err">
        无章纲的章：第 {{ fmtChapters(data.missing_chapters) }} 章（逐章显式列出，不省略）。
        <template v-if="data.first_missing_chapter">
          第一章缺纲是第 {{ data.first_missing_chapter }} 章。
        </template>
      </p>
      <p v-else-if="data.entries.length" class="note ok">区间内每一章都有章纲。</p>
      <p v-else class="note">短篇不分章，这里没有可列的章节。</p>

      <div class="checks">
        <div class="sub-title">区间校验</div>
        <ul v-if="visibleChecks(data.checks).length">
          <li v-for="check in visibleChecks(data.checks)" :key="`${check.rule}-${check.status}`">
            <span class="tag" :class="checkClass(check.status)">{{ checkLabel(check.status) }}</span>
            <span class="faint">{{ check.detail || checkReasonLabel(check.reason) }}</span>
          </li>
        </ul>
        <p v-else class="note ok">全部检查通过。</p>
        <p v-if="data.skipped_checks.length" class="note warn">
          被跳过的检查：{{ data.skipped_checks.map(skippedCheckLabel).join("；") }}
        </p>
        <ul v-if="data.warnings.length" class="issue-list">
          <li v-for="(item, index) in data.warnings" :key="`lw-${index}`">
            <span class="tag warn">告警</span>
            <span>{{ item.message }}</span>
            <span v-if="issueExtra(item)" class="mono faint">{{ issueExtra(item) }}</span>
          </li>
        </ul>
      </div>
    </section>
    </div>

    <section class="card outline-panel outline-list-card">
      <div class="list-head">
        <div>
          <div class="panel-kicker">逐章蓝图</div>
          <div class="card-title">章纲明细</div>
        </div>
        <div class="list-head-meta">
          <span class="panel-badge">{{ data.entries.length }} 章</span>
          <span v-if="data.entries.length" class="list-tip">点章节展开全文 · 可逐章校对</span>
        </div>
      </div>
      <div v-if="!data.entries.length" class="empty">这个区间没有章节。</div>
      <details
        v-for="entry in data.entries"
        :key="entry.chapter"
        :id="`chapter-${entry.chapter}`"
        class="chapter-row"
        :class="statusClass(entry)"
        :open="!!openChapters[entry.chapter]"
        @toggle="onChapterToggle(entry.chapter, $event)"
      >
        <summary class="chapter-head">
          <span class="chapter-head-line">
            <strong class="chapter-no">第 {{ entry.chapter }} 章</strong>
            <span class="tag" :class="statusClass(entry)">{{ statusLabel(entry) }}</span>
            <span v-if="entry.written" class="tag info">正文已写</span>
            <span v-if="entry.node_range" class="faint mono">
              所属节点：第
              {{ entry.node_range[0] === entry.node_range[1]
                ? entry.node_range[0]
                : `${entry.node_range[0]}–${entry.node_range[1]}` }}
              章
            </span>
            <span class="row-spacer"></span>
            <button type="button" class="btn ghost sm" @click.prevent.stop="startEdit(entry)">编辑</button>
            <button
              type="button"
              class="btn ghost sm"
              :disabled="!entry.entry"
              @click.prevent.stop="markMissing(entry)"
            >
              标记缺失
            </button>
          </span>
          <span class="chapter-preview">{{ chapterPreview(entry) }}</span>
          <span v-if="parsePov(entry.entry ?? '').pov" class="pov-badge">
            视角：{{ parsePov(entry.entry ?? "").pov }}
          </span>
        </summary>
        <div class="chapter-body">
          <p v-if="entry.entry" class="chapter-text">{{ entry.entry }}</p>
          <p v-else class="chapter-text absent">
            {{ statusLabel(entry) }}：第 {{ entry.chapter }} 章没有章纲文本。
          </p>

          <div v-if="editing && editing.chapter === entry.chapter" class="editor">
            <label v-if="povNames.length" class="pov-line">
              <span>本章视角</span>
              <select v-model="editingPov" class="input">
                <option value="">不指定（按全文人称）</option>
                <option v-for="name in povNames" :key="name" :value="name">{{ name }}</option>
              </select>
              <span class="hint">
                多视角小说里，这一章只用选中角色的眼睛叙述；不指定就按全文写法。
              </span>
            </label>
            <textarea v-model="editing.text" class="input" rows="4"></textarea>
            <p class="hint">
              空文本不能保存；要缺省请用「标记缺失」。保存时会重新校验章号、时间窗与权威物件。
            </p>
            <label class="check-line">
              <input v-model="editing.confirm" type="checkbox" />
              我已核对，确认写入第 {{ entry.chapter }} 章
            </label>
            <div class="actions">
              <button
                type="button"
                class="btn primary sm"
                :disabled="saving || !editing.text.trim() || !editing.confirm"
                @click="saveEdit"
              >
                {{ saving ? "保存中…" : "保存" }}
              </button>
              <button type="button" class="btn ghost sm" @click="editing = null">取消</button>
            </div>
          </div>
        </div>
      </details>
    </section>

    <details v-if="!isShort" class="card outline-panel outline-tool">
      <summary class="tool-toggle">
        <span class="tool-icon" aria-hidden="true">✦</span>
        <span class="tool-copy">
          <strong>大纲 Agent（一次性生成全书）</strong>
          <small>重建全书章纲，或长篇保留既有章节向后续补</small>
        </span>
        <span class="tool-action" aria-hidden="true"></span>
      </summary>
      <div class="tool-body">
      <div class="range-row">
        <div class="field grow">
          <label for="full-chapters">章节数（留空 = 目标字数 ÷ 单章字数，上限 1200）</label>
          <input
            id="full-chapters"
            v-model="fullChapters"
            class="input"
            type="number"
            min="1"
            max="1200"
            placeholder="例如 60"
          />
        </div>
        <button
          type="button"
          class="btn primary"
          :disabled="generatingFull"
          @click="generateFullOutline"
        >
          {{ generatingFull ? "生成中…（可能几分钟）" : "生成全书大纲" }}
        </button>
      </div>
      <label v-if="(data?.outline_len ?? 0) > 0" class="check-line">
        <input v-model="keepExisting" type="checkbox" />
        保留现有前 {{ data?.outline_len }} 章章纲不变，只补后面的章（长篇扩写）
      </label>
      <p class="hint">
        分批产出完整章节、人物、事件、时间线，并直接写入项目；超过 200 章会自动分批。
        勾选保留时只补缺失的后续章节；不勾选则覆盖现有章纲（会先弹窗确认）。
        生成完成后本页自动刷新。
      </p>
      <p v-if="fullResult" class="note">
        结果：{{ fullResult.status }} · {{ fullResult.chapters ?? 0 }} 章 ·
        {{ fullResult.characters ?? 0 }} 个人物
        <span v-if="(fullResult.missing || []).length">
          · 缺第 {{ (fullResult.missing || []).join("、") }} 章
        </span>
      </p>
      </div>
    </details>

    <details v-if="!isShort" class="card outline-panel outline-tool">
      <summary class="tool-toggle">
        <span class="tool-icon" aria-hidden="true">◈</span>
        <span class="tool-copy">
          <strong>全书剧情计划（弧线 / 单元）</strong>
          <small>查看长篇的弧线、剧情单元与参考书密度预算</small>
        </span>
        <span class="tool-action" aria-hidden="true"></span>
      </summary>
      <div class="tool-body">
      <div class="tool-inline-actions">
        <button type="button" class="btn ghost sm" @click="loadStoryPlan">刷新</button>
      </div>
      <p v-if="storyPlanError" class="note err">{{ storyPlanError }}</p>
      <template v-else-if="storyPlan?.plan?.arcs?.length">
        <p class="note">
          主线：{{ storyPlan.plan.logline || "未填写" }} · 共
          {{ storyPlan.plan.arcs.length }} 条弧线 · 已写
          {{ storyPlan.outline_chapters }} 章
          <span v-if="storyPlan.plan.units_complete === false" class="hint">
            （部分弧线缺剧情单元）
          </span>
        </p>
        <p v-if="storyPlan.budget" class="hint">
          预算：{{ storyPlan.budget.target_chapters }} 章 /
          {{ storyPlan.budget.arcs }} 弧 /
          {{ storyPlan.budget.peaks }} 个情绪峰 /
          {{ storyPlan.budget.scenes }} 个场景 /
          {{ storyPlan.budget.motifs }} 个母题（{{
            storyPlan.budget.source === "reference"
              ? "参考书密度"
              : storyPlan.budget.source === "library"
                ? "平台参考库密度"
                : "保守默认"
          }}）
        </p>
        <ul class="issue-list">
          <li v-for="arc in storyPlan.plan.arcs" :key="arc.start">
            <span class="tag info">第 {{ arc.start }}–{{ arc.end }} 章</span>
            <span>
              《{{ arc.title || "未命名" }}》
              <template v-if="arc.goal"> · {{ arc.goal }}</template>
              <template v-if="arc.units?.length"> · {{ arc.units.length }} 个单元</template>
              <template v-if="arc.peaks?.length">
                · 峰 {{ arc.peaks.slice(0, 4).join("、") }}
              </template>
            </span>
          </li>
        </ul>
        <p v-if="storyPlan.plan.warnings?.length" class="hint">
          计划提示：{{ storyPlan.plan.warnings.slice(0, 3).join("；") }}
        </p>
      </template>
      <p v-else class="note">
        还没有弧线计划。生成 200 章以上的全书大纲时，会先按参考书密度生成
         「弧线 / 剧情单元 / 素材账本」，再逐块写章纲，避免 1000 章写成 100 章的剧情。
      </p>
      </div>
    </details>

    <section v-if="!isShort" class="card outline-panel outline-qa">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">质量检查</div>
          <div class="card-title">章纲体检</div>
        </div>
        <span class="panel-badge">只读检查 · 按需改写</span>
      </div>
      <div class="range-row">
        <div class="field">
          <label for="qa-from">起始章</label>
          <input id="qa-from" v-model="qaFrom" class="input" type="number" min="1" />
        </div>
        <div class="field">
          <label for="qa-to">结束章（留空 = 末章）</label>
          <input id="qa-to" v-model="qaTo" class="input" type="number" min="1" />
        </div>
        <div class="field">
          <label for="qa-prefix">保护前 N 章</label>
          <input id="qa-prefix" v-model="qaPrefix" class="input" type="number" min="0" />
        </div>
      </div>
      <div class="actions">
        <button type="button" class="btn" :disabled="qaRunning !== null" @click="runQaGate">
          运行门禁
        </button>
        <button type="button" class="btn" :disabled="qaRunning !== null" @click="runQaAudit">
          语义体检
        </button>
        <button
          type="button"
          class="btn"
          :disabled="qaRunning !== null || !qaAudit?.issues.length"
          @click="runQaDedup"
        >
          生成去重计划
        </button>
        <button
          type="button"
          class="btn"
          data-testid="qa-repair"
          :disabled="qaRunning !== null"
          @click="runQaRepair"
        >
          修复章纲
        </button>
        <button
          type="button"
          class="btn primary"
          :disabled="qaRunning !== null || !qaPlan?.proposals.length"
          @click="applyQaPlan"
        >
          应用改写
        </button>
      </div>
      <label class="check-line">
        <input v-model="qaScanNames" type="checkbox" />
        门禁同时扫描未登记名字
      </label>
      <p class="hint">
        语义体检只读；去重计划只出提案；应用改写会写库并自动备份。
        保护前 N 章用于避免改动已确认的原始章节（项目 50 可填 34）。
      </p>
      <p v-if="qaError" class="note err">{{ qaError }}</p>
      <p v-if="qaRunning" class="note">正在{{ qaRunningLabel }}…</p>

      <div v-if="qaGate" class="qa-block">
        <div class="sub-title">最近门禁</div>
        <p
          class="note"
          :class="qaGate.status === 'pass' ? 'ok' : qaGate.status === 'block' ? 'err' : 'warn'"
        >
          门禁：{{ qaGate.status }}；阻断 {{ qaGate.blocking.length }}，
          警告 {{ qaGate.warnings.length }}。
        </p>
        <p v-if="qaGate.blocking.length" class="hint">
          阻断：{{ qaGate.blocking.join("；") }}
        </p>
        <p v-if="qaGate.warnings.length" class="hint">
          警告：{{ qaGate.warnings.join("；") }}
        </p>
      </div>

      <div v-if="qaAudit" class="qa-block">
        <div class="sub-title">最近语义体检</div>
        <p class="note">
          共 {{ qaIssueCounts.total }} 条：high {{ qaIssueCounts.high }} /
          medium {{ qaIssueCounts.medium }}
          <template v-if="qaIssueCounts.low">/ low {{ qaIssueCounts.low }}</template>
        </p>
        <p v-if="qaAuditMetrics" class="hint">{{ qaAuditMetrics }}</p>
        <ul v-if="qaVisibleIssues.length" class="issue-list">
          <li
            v-for="issue in qaVisibleIssues"
            :key="`${issue.chapter}-${issue.type}-${issue.reason}`"
          >
            <span
              class="tag"
              :class="issue.severity === 'high' ? 'err' : issue.severity === 'medium' ? 'warn' : 'info'"
            >
              {{ issue.severity }}
            </span>
            <span>第 {{ issue.chapter }} 章 · {{ issue.type }}：{{ issue.reason }}</span>
            <button type="button" class="btn ghost sm" @click="jumpToChapter(issue.chapter)">
              查看
            </button>
          </li>
        </ul>
        <p v-else class="note ok">没有发现问题。</p>
        <button
          v-if="qaIssueCounts.total > 30"
          type="button"
          class="btn ghost sm"
          @click="qaShowAll = !qaShowAll"
        >
          {{ qaShowAll ? "收起" : `展开全部 ${qaIssueCounts.total} 条` }}
        </button>
      </div>

      <div v-if="qaPlan" class="qa-block">
        <div class="sub-title">去重计划</div>
        <p class="note">
          目标 {{ qaPlan.targets.length }} 章，提案 {{ qaPlan.proposals.length }} 个，
          失败批次 {{ qaPlan.failed_batches.length }}。
        </p>
        <ul class="issue-list">
          <li v-for="proposal in qaPlan.proposals.slice(0, 12)" :key="proposal.chapter">
            <span class="tag info">第 {{ proposal.chapter }} 章</span>
            <span>
              {{ proposal.title ? `《${proposal.title}》` : "沿用旧题" }}：
              {{ proposal.summary }}
            </span>
            <button type="button" class="btn ghost sm" @click="jumpToChapter(proposal.chapter)">
              查看
            </button>
          </li>
        </ul>
        <p v-if="qaPlan.proposals.length > 12" class="hint">
          只显示前 12 条，共 {{ qaPlan.proposals.length }} 条；应用时会再次确认。
        </p>
      </div>

      <div v-if="qaApply" class="qa-block">
        <div class="sub-title">最近应用</div>
        <p class="note ok">
          已改写 {{ qaApply.applied.length }} 章，跳过 {{ qaApply.skipped.length }} 章；
          当前 {{ qaApply.chapters }} 章。
        </p>
        <p v-if="qaApply.backup" class="hint mono">备份：{{ qaApply.backup }}</p>
      </div>
    </section>

    <details v-if="!isShort" class="card outline-panel outline-tool">
      <summary class="tool-toggle">
        <span class="tool-icon" aria-hidden="true">✎</span>
        <span class="tool-copy">
          <strong>AI 起草（草稿态，必须人工确认）</strong>
          <small>按区间生成候选章纲，逐条校对后再应用</small>
        </span>
        <span class="tool-action" aria-hidden="true"></span>
      </summary>
      <div class="tool-body">
      <div class="range-row">
        <div class="field">
          <label for="draft-from">起始章</label>
          <input id="draft-from" v-model="draftFromInput" class="input" type="number" min="1" />
        </div>
        <div class="field">
          <label for="draft-to">结束章</label>
          <input id="draft-to" v-model="draftToInput" class="input" type="number" min="1" />
        </div>
        <div class="field grow">
          <label for="draft-direction">方向（可选）</label>
          <input
            id="draft-direction"
            v-model="direction"
            class="input"
            placeholder="例如：收束支线、把冲突推到下一卷"
          />
        </div>
        <button type="button" class="btn" :disabled="drafting" @click="generateDraft">
          {{ drafting ? "起草中…" : "生成草稿" }}
        </button>
      </div>
      <p class="hint">一次最多 20 章。起草只返回候选并预校验，不会直接写入；应用时会重新校验。</p>

      <div v-if="draft" class="draft">
        <p class="note">
          候选：第 {{ draft.from_chapter }}–{{ draft.to_chapter }} 章，共
          {{ draftEntries.length }} 条。可直接改字。
        </p>
        <div v-for="(item, index) in draftEntries" :key="item.chapter" class="draft-item">
          <span class="tag accent">第 {{ item.chapter }} 章</span>
          <textarea v-model="draftEntries[index].entry" class="input" rows="2"></textarea>
        </div>
        <label class="check-line">
          <input v-model="draftConfirm" type="checkbox" />
          我已逐条核对，确认应用这份草稿
        </label>
        <label class="check-line">
          <input v-model="resetTimeline" type="checkbox" />
          同时清空时间线（会丢已完成进度，下次生成重新规划）
        </label>
        <div class="actions">
          <button
            type="button"
            class="btn primary sm"
            :disabled="
              applying || !draftConfirm || draftEntries.some((item) => !item.entry.trim())
            "
            @click="applyDraft"
          >
            {{ applying ? "应用中…" : "应用草稿" }}
          </button>
          <button type="button" class="btn ghost sm" @click="draft = null">丢弃草稿</button>
        </div>
      </div>
      </div>
    </details>

    <section v-if="shownReport" class="card outline-panel outline-report" :class="{ 'invalid-report': !shownReport.ok }">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">写入回执</div>
          <div class="card-title">校验结果</div>
        </div>
        <span class="panel-badge" :class="shownReport.ok ? 'ok' : 'err'">{{ shownReport.ok ? "通过" : "未写入" }}</span>
      </div>
      <p v-if="shownReport.ok" class="note ok">校验通过。</p>
      <p v-else class="note err">
        校验未通过：{{ shownReport.errors.length }} 条错误，没有任何改动被写入。
      </p>
      <ul v-if="shownReport.errors.length" class="issue-list">
        <li v-for="(item, index) in shownReport.errors" :key="`e-${index}`">
          <span class="tag err">错误</span>
          <span>{{ item.message }}</span>
          <span v-if="issueExtra(item)" class="mono faint">{{ issueExtra(item) }}</span>
        </li>
      </ul>
      <ul v-if="shownReport.warnings.length" class="issue-list">
        <li v-for="(item, index) in shownReport.warnings" :key="`w-${index}`">
          <span class="tag warn">告警</span>
          <span>{{ item.message }}</span>
          <span v-if="issueExtra(item)" class="mono faint">{{ issueExtra(item) }}</span>
        </li>
      </ul>
      <div class="checks">
        <div class="sub-title">检查项</div>
        <ul v-if="visibleChecks(shownReport.checks).length">
          <li v-for="check in visibleChecks(shownReport.checks)" :key="`${check.rule}-${check.status}`">
            <span class="tag" :class="checkClass(check.status)">{{ checkLabel(check.status) }}</span>
            <span class="faint">{{ check.detail || checkReasonLabel(check.reason) }}</span>
          </li>
        </ul>
        <p v-else class="note ok">全部检查通过。</p>
        <p v-if="shownReport.skipped_checks.length" class="note warn">
          被跳过的检查：{{ shownReport.skipped_checks.map(skippedCheckLabel).join("；") }}
        </p>
      </div>
    </section>
  </template>
  </div>
  </div>
</template>

<style scoped>
.flash {
  margin-bottom: var(--gap-md);
  padding: 11px 15px;
  border-radius: var(--radius-md);
  border: var(--border-w) solid var(--border);
  background: var(--bg-elev);
  font-size: var(--fs-sm);
  overflow-wrap: anywhere;
}
.flash.ok {
  background: var(--ok-soft);
  color: var(--ok);
  border-color: transparent;
}
.flash.warn {
  background: var(--warn-soft);
  color: var(--warn);
  border-color: transparent;
}
.flash.err {
  background: var(--danger-soft);
  color: var(--danger);
  border-color: transparent;
}
.range-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: var(--gap-sm);
  margin-bottom: var(--gap-sm);
}
.range-row .field {
  min-width: 140px;
}
.range-row .field.grow {
  flex: 1 1 220px;
}
.stat-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap-sm);
  margin-bottom: var(--gap-sm);
}
.sub-title {
  margin: var(--gap-md) 0 var(--gap-sm);
  color: var(--accent-ink);
  font-size: var(--fs-3xs);
  font-weight: 700;
  letter-spacing: .14em;
  text-transform: uppercase;
}
.chapter-row {
  border-top: var(--border-w) solid var(--border);
}
.chapter-row:first-of-type {
  border-top: none;
}
.chapter-head {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0 -8px;
  padding: 12px 8px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  list-style: none;
  transition: background 0.13s ease;
}
.chapter-head:hover {
  background: var(--bg-sunken);
}
.chapter-head::-webkit-details-marker { display: none; }
.chapter-head-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-sm);
}
.chapter-head-line::before {
  content: "▸";
  color: var(--accent-ink);
  font-size: var(--fs-2xs);
}
.chapter-row[open] .chapter-head-line::before { content: "▾"; }
.chapter-preview {
  overflow-wrap: anywhere;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.5;
}
/* 视角标记：多视角项目里一眼看出这一章用谁的眼睛。 */
.pov-badge {
  flex: none;
  padding: 1px 8px;
  border: 1px solid var(--accent, #6b8afd);
  border-radius: 999px;
  color: var(--accent, #6b8afd);
  font-size: var(--fs-2xs);
  white-space: nowrap;
}
.pov-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: var(--gap-sm);
  font-size: var(--fs-xs);
}
.pov-line select { max-width: 220px; }
.pov-line .hint { flex-basis: 100%; margin: 0; }
.chapter-body { padding: 0 0 14px; }
.row-spacer {
  flex: 1;
}
.chapter-text {
  margin-top: 0;
  line-height: 1.9;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.chapter-text.absent {
  color: var(--fg-muted);
  font-style: italic;
}
.editor,
.draft-item {
  margin-top: var(--gap-sm);
}
.editor textarea,
.draft-item textarea {
  width: 100%;
  resize: vertical;
  line-height: 1.6;
}
.draft-item {
  display: flex;
  gap: var(--gap-sm);
  align-items: flex-start;
}
.draft-item .tag {
  flex: none;
  margin-top: 8px;
}
.draft-item textarea {
  flex: 1;
}
.check-line {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  font-size: var(--fs-sm);
  color: var(--fg-muted);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap-sm);
  margin-top: var(--gap-sm);
}
.note {
  margin-top: var(--gap-sm);
  font-size: var(--fs-sm);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.note.ok {
  color: var(--ok);
}
.note.warn {
  color: var(--warn);
}
.note.err {
  color: var(--danger);
}
.issue-list,
.checks ul {
  list-style: none;
  margin: var(--gap-sm) 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.issue-list li,
.checks li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  font-size: var(--fs-sm);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.invalid-report {
  border-color: var(--danger);
  border-left: 3px solid var(--danger);
}

/*
 * 宽屏一屏布局：抬头固定，下面的区间/状态/逐章列表整体在内部滚动。
 * 高度 = 视口 − 顶栏 60px − .main 上下内边距（默认 30 + 56）。
 * 窄屏不锁定高度，保持页面自然滚动。
 */
@media (min-width: 881px) {
  .outline-page {
    display: flex;
    flex-direction: column;
    height: calc(100vh - 146px);
    height: calc(100dvh - 146px);
    min-height: 480px;
  }
  .outline-page > .page-head {
    flex: none;
    margin-bottom: 12px;
  }
  .outline-scroll {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding-right: 6px;
    /* 底部留一点余量，最后一张卡不贴着滚动区边缘 */
    padding-bottom: 8px;
  }
}
@media (min-width: 881px) and (max-width: 1100px) {
  /* .main 内边距变成 26 + 48 */
  .outline-page {
    height: calc(100vh - 134px);
    height: calc(100dvh - 134px);
  }
}
/* 章纲体检：每块结果之间用细线分隔，避免和上方表单混在一起。 */
.qa-block {
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px solid var(--line, rgba(127, 127, 127, 0.25));
}

/* ============================================================
   2026-12-27 视觉升级：从「表单堆叠」整理为可扫描的章纲工作台。
   只调整版式/层级与状态呈现，不改数据契约、加载、写入确认或校验逻辑。
   ============================================================ */
.outline-page {
  --ol-panel-radius: 13px;
}
.outline-hero {
  flex: none;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 14px;
}
.hero-copy { min-width: 0; }
.outline-hero .eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--accent-ink);
  font-size: var(--fs-2xs);
  font-weight: 700;
  letter-spacing: .13em;
  line-height: 1.3;
  text-transform: uppercase;
}
.hero-kicker-dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.hero-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 3px;
}
.hero-mark {
  display: inline-grid;
  place-items: center;
  width: 36px;
  height: 36px;
  flex: none;
  border: 1px solid var(--accent-line);
  border-radius: 11px;
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.outline-hero h1 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-display);
  font-size: var(--fs-5xl);
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -.02em;
}
.hero-project {
  display: inline-flex;
  align-items: center;
  max-width: 260px;
  padding: 3px 10px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hero-lead {
  max-width: 82ch;
  margin: 5px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.65;
}
.hero-actions {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  padding-bottom: 2px;
}
.hero-actions .btn {
  min-height: 36px;
  padding: 7px 13px;
  white-space: nowrap;
  font-size: var(--fs-sm);
}
.outline-scroll {
  display: flex;
  flex-direction: column;
  gap: 12px;
  scrollbar-gutter: stable;
}
.outline-scroll > * {
  flex: none;
  margin-top: 0 !important;
  margin-bottom: 0;
}

/* 顶部状态概览：与区间控件、逐章列表分开，先给结论再给明细。 */
.outline-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.outline-kpi {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-areas: "label strong" "sub sub";
  align-items: center;
  gap: 3px 10px;
  min-width: 0;
  padding: 10px 13px 9px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.kpi-label {
  grid-area: label;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 650;
  line-height: 1.4;
}
.kpi-label i {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--fg-faint);
}
.outline-kpi strong {
  grid-area: strong;
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--fs-3xl);
  font-weight: 650;
  line-height: 1;
  letter-spacing: -.03em;
  font-variant-numeric: tabular-nums;
}
.outline-kpi small {
  grid-area: sub;
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.4;
}
.outline-kpi.tone-ok {
  border-color: color-mix(in srgb, var(--ok) 26%, var(--border));
  background: linear-gradient(125deg, color-mix(in srgb, var(--ok-soft) 55%, var(--bg-elev)), var(--bg-elev) 68%);
}
.outline-kpi.tone-ok .kpi-label i { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
.outline-kpi.tone-warn {
  border-color: color-mix(in srgb, var(--warn) 28%, var(--border));
  background: linear-gradient(125deg, color-mix(in srgb, var(--warn-soft) 55%, var(--bg-elev)), var(--bg-elev) 68%);
}
.outline-kpi.tone-warn .kpi-label i { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
.outline-kpi.tone-err {
  border-color: color-mix(in srgb, var(--danger) 28%, var(--border));
  background: linear-gradient(125deg, color-mix(in srgb, var(--danger-soft) 55%, var(--bg-elev)), var(--bg-elev) 68%);
}
.outline-kpi.tone-err .kpi-label i { background: var(--danger); box-shadow: 0 0 0 3px var(--danger-soft); }
.outline-kpi.tone-info {
  border-color: color-mix(in srgb, var(--info) 28%, var(--border));
  background: linear-gradient(125deg, color-mix(in srgb, var(--info-soft) 55%, var(--bg-elev)), var(--bg-elev) 68%);
}
.outline-kpi.tone-info .kpi-label i { background: var(--info); box-shadow: 0 0 0 3px var(--info-soft); }
.outline-kpi.tone-muted strong { color: var(--fg-muted); }
.outline-kpi.tone-muted small { opacity: .82; }

/* 查询 + 状态并排的紧凑工具带。 */
.outline-dashboard {
  display: grid;
  grid-template-columns: minmax(0, 1.04fr) minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.outline-dashboard > .card + .card { margin-top: 0; }
.outline-panel {
  min-width: 0;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: var(--ol-panel-radius);
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 9px;
}
.panel-kicker {
  margin-bottom: 2px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: .12em;
  text-transform: uppercase;
}
.outline-panel .card-title {
  justify-content: flex-start;
  gap: 8px;
  margin: 0;
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-lg);
  font-weight: 650;
  line-height: 1.35;
  letter-spacing: -.01em;
}
.panel-badge {
  display: inline-flex;
  align-items: center;
  flex: none;
  padding: 2px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.6;
  white-space: nowrap;
}
.panel-badge.ok {
  border-color: color-mix(in srgb, var(--ok) 28%, transparent);
  background: var(--ok-soft);
  color: var(--ok);
}
.panel-badge.err {
  border-color: color-mix(in srgb, var(--danger) 28%, transparent);
  background: var(--danger-soft);
  color: var(--danger);
}
.outline-range .range-row {
  gap: 8px;
  align-items: flex-end;
  margin-bottom: 7px;
}
.outline-range .field {
  flex: 1 1 130px;
  min-width: 112px;
}
.outline-range .field label {
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
}
.outline-query-btn {
  min-height: 37px;
  padding: 7px 17px;
  white-space: nowrap;
}
.outline-range > .hint {
  display: block;
  margin: 0;
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.6;
}
.outline-checks .stat-row {
  gap: 6px;
  margin-bottom: 7px;
}
.outline-checks .stat-row .tag {
  padding: 2px 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-full);
  font-size: var(--fs-2xs);
  line-height: 1.5;
  font-weight: 600;
}
.outline-checks .note {
  margin-top: 4px;
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.outline-checks .checks {
  margin-top: 7px;
  padding-top: 7px;
  border-top: 1px dashed var(--border);
}
.outline-checks .sub-title {
  margin: 0 0 5px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  letter-spacing: .11em;
}
.outline-checks .checks ul {
  gap: 5px;
  margin-top: 0;
}
.outline-checks .checks li {
  align-items: flex-start;
  font-size: var(--fs-xs);
  line-height: 1.55;
}
.outline-checks .tag {
  flex: none;
  font-size: var(--fs-2xs);
}

/* 章纲明细：每条是一张可展开的章目行，状态由左侧细色条提示。 */
.outline-list-card { padding: 14px 16px 16px; }
.list-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.list-head-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.list-tip {
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.5;
}
.outline-list-card > .empty {
  margin: 0;
  padding: 26px 14px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg-sunken) 45%, transparent);
  font-size: var(--fs-sm);
}
.outline-list-card .chapter-row {
  position: relative;
  margin: 0 0 7px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 11px;
  background: var(--bg-elev);
  transition: border-color .16s ease, box-shadow .16s ease, background .16s ease;
}
.outline-list-card .chapter-row:first-of-type { border-top: 1px solid var(--border); }
.outline-list-card .chapter-row:last-of-type { margin-bottom: 0; }
.outline-list-card .chapter-row::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--warn);
  opacity: .82;
}
.outline-list-card .chapter-row.ok::before { background: var(--ok); }
.outline-list-card .chapter-row.err::before { background: var(--danger); }
.outline-list-card .chapter-row.info::before { background: var(--info); }
.outline-list-card .chapter-row:hover {
  border-color: var(--border-strong);
  background: color-mix(in srgb, var(--bg-elev) 82%, var(--bg-sunken));
}
.outline-list-card .chapter-row[open] {
  border-color: var(--accent-line);
  background: var(--bg-elev);
  box-shadow: 0 8px 22px -20px rgba(25, 39, 37, .42), var(--shadow-sm);
}
.outline-list-card .chapter-head {
  gap: 5px;
  margin: 0;
  padding: 10px 13px 10px 15px;
  border-radius: 0;
  transition: background .14s ease;
}
.outline-list-card .chapter-head:hover {
  background: color-mix(in srgb, var(--accent-soft) 24%, transparent);
}
.outline-list-card .chapter-head-line {
  gap: 7px 8px;
  align-items: center;
}
.outline-list-card .chapter-head-line::before {
  content: "";
  width: 5px;
  height: 5px;
  flex: none;
  margin-right: 2px;
  border-right: 1.5px solid var(--fg-muted);
  border-bottom: 1.5px solid var(--fg-muted);
  transform: rotate(-45deg);
  transition: transform .16s ease;
}
.outline-list-card .chapter-row[open] .chapter-head-line::before {
  content: "";
  transform: rotate(45deg) translate(-1px, -2px);
}
.chapter-no {
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-md);
  font-weight: 700;
  line-height: 1.4;
  letter-spacing: .01em;
  white-space: nowrap;
}
.outline-list-card .chapter-head .tag {
  padding: 1px 8px;
  border-radius: var(--radius-full);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.6;
}
.outline-list-card .chapter-head .tag.err,
.outline-list-card .chapter-head .tag.warn,
.outline-list-card .chapter-head .tag.ok,
.outline-list-card .chapter-head .tag.info {
  border-color: transparent;
}
.outline-list-card .chapter-head .faint {
  font-size: var(--fs-2xs);
}
.outline-list-card .chapter-head .btn {
  min-height: 28px;
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  opacity: .84;
}
.outline-list-card .chapter-head .btn:hover:not(:disabled) {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent-ink);
  opacity: 1;
}
.chapter-preview {
  display: -webkit-box;
  padding-left: 16px;
  overflow: hidden;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.6;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow-wrap: anywhere;
}
.outline-list-card .pov-badge {
  align-self: flex-start;
  margin: 0 0 0 16px;
  padding: 1px 8px;
  border-color: var(--accent-line);
  border-radius: var(--radius-full);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: var(--fs-2xs);
  font-weight: 600;
}
.chapter-body {
  padding: 2px 13px 13px 31px;
}
.chapter-text {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg) 65%, var(--bg-elev));
  color: var(--fg);
  font-family: var(--font-serif);
  font-size: var(--fs-lg);
  line-height: 1.9;
}
.chapter-text.absent {
  border-style: dashed;
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-family: var(--font-sans);
  font-size: var(--fs-sm);
  font-style: normal;
}
.editor {
  margin-top: 0;
  padding: 12px;
  border: 1px solid var(--accent-line);
  border-radius: 10px;
  background: color-mix(in srgb, var(--accent-soft) 24%, var(--bg-elev));
}
.editor textarea,
.draft-item textarea {
  font-family: var(--font-sans);
  font-size: var(--fs-sm);
  line-height: 1.7;
}

/* 体检与校验结果：用更轻的区块头，把长操作区留在明细之后。 */
.outline-qa .range-row {
  gap: 8px;
  margin-bottom: 8px;
}
.outline-qa .field { flex: 0 1 132px; min-width: 110px; }
.outline-qa .field label,
.outline-tool .field label {
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
}
.outline-qa .actions {
  gap: 7px;
  margin-top: 2px;
}
.outline-qa .actions .btn {
  min-height: 34px;
  padding: 6px 11px;
  font-size: var(--fs-xs);
}
.outline-qa .check-line { margin-top: 7px; font-size: var(--fs-xs); }
.outline-qa > .hint { display: block; margin: 7px 0 0; line-height: 1.65; }
.qa-block {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg) 60%, var(--bg-elev));
}
.qa-block .sub-title { margin: 0 0 6px; }
.qa-block .note { margin-top: 0; }
.outline-report .panel-head { margin-bottom: 7px; }
.outline-report .note { margin: 0 0 6px; font-size: var(--fs-sm); }
.outline-report .checks { margin-top: 8px; }

/* 生成类低频操作收进可展开抽屉：默认只占一行，展开后仍保留原有表单。 */
details.outline-tool {
  padding: 0;
  overflow: hidden;
}
details.outline-tool > summary.tool-toggle {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 15px;
  cursor: pointer;
  list-style: none;
  user-select: none;
  transition: background .14s ease;
}
details.outline-tool > summary.tool-toggle::-webkit-details-marker { display: none; }
details.outline-tool > summary.tool-toggle:hover {
  background: color-mix(in srgb, var(--bg-sunken) 52%, transparent);
}
details.outline-tool[open] > summary.tool-toggle {
  border-bottom: 1px solid var(--border);
  background: color-mix(in srgb, var(--accent-soft) 34%, var(--bg-elev));
}
.tool-icon {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: none;
  border: 1px solid var(--accent-line);
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: var(--fs-xs);
  line-height: 1;
}
.tool-copy {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.tool-copy strong {
  color: var(--fg);
  font-size: var(--fs-sm);
  font-weight: 650;
  line-height: 1.45;
}
.tool-copy small {
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.45;
}
.tool-action {
  display: inline-flex;
  align-items: center;
  flex: none;
  gap: 5px;
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.5;
}
.tool-action::before { content: "展开"; }
.tool-action::after {
  content: "";
  width: 5px;
  height: 5px;
  border-right: 1.3px solid currentColor;
  border-bottom: 1.3px solid currentColor;
  transform: rotate(45deg) translateY(-1px);
  transition: transform .16s ease;
}
.outline-tool[open] .tool-action {
  border-color: var(--accent-line);
  background: var(--bg-elev);
  color: var(--accent-ink);
}
.outline-tool[open] .tool-action::before { content: "收起"; }
.outline-tool[open] .tool-action::after { transform: rotate(225deg) translate(-1px, -2px); }
.tool-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 13px 15px 15px;
}
.tool-body .range-row { margin-bottom: 0; }
.tool-body .note { margin-top: 0; }
.tool-body .check-line { margin-top: 0; }
.tool-body > .hint { line-height: 1.65; }
.tool-inline-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: -2px;
}
.outline-tool .actions { margin-top: 0; }

@media (max-width: 880px) {
  .outline-hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
    margin-bottom: 12px;
  }
  .outline-hero h1 { font-size: var(--fs-4xl); }
  .hero-actions { justify-content: flex-start; padding-bottom: 0; }
  .outline-dashboard { grid-template-columns: 1fr; }
  .outline-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .outline-hero h1 { font-size: var(--fs-3xl); }
  .hero-mark { width: 32px; height: 32px; border-radius: 9px; }
  .hero-lead { font-size: var(--fs-xs); line-height: 1.65; }
  .hero-actions { width: 100%; }
  .hero-actions .btn { flex: 1 1 auto; }
  .outline-kpis { gap: 7px; }
  .outline-kpi { padding: 8px 10px; }
  .outline-kpi strong { font-size: var(--fs-2xl); }
  .outline-kpi small { font-size: 10px; }
  .outline-panel,
  .outline-list-card { padding: 12px; }
  .outline-range .field { flex: 1 1 88px; min-width: 88px; }
  .outline-query-btn { flex: none; padding: 7px 13px; }
  .list-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 7px;
  }
  .list-head-meta { justify-content: flex-start; }
  .list-tip { display: none; }
  .outline-list-card .chapter-head { padding: 10px 10px 10px 12px; }
  .chapter-preview { padding-left: 0; }
  .outline-list-card .pov-badge { margin-left: 0; }
  .outline-list-card .chapter-head .btn { min-height: 30px; padding: 3px 8px; }
  .chapter-body { padding: 2px 10px 10px 12px; }
  .chapter-text { padding: 10px 11px; font-size: var(--fs-md); line-height: 1.85; }
  .outline-qa .actions .btn { flex: 1 1 auto; }
  .tool-copy small { display: none; }
  details.outline-tool > summary.tool-toggle { padding: 10px 11px; }
  .tool-body { padding: 12px 11px 13px; }
  .qa-block { padding: 9px 10px; }
}
</style>
