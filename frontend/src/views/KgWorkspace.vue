<script setup lang="ts">
defineOptions({ name: "KgWorkspace" });
import { computed, nextTick, onActivated, onMounted, reactive, ref } from "vue";
import { useRoute } from "vue-router";
import { api } from "@/api/client";
import ProjectNav from "@/components/ProjectNav.vue";
import type {
  KgStoryTimelineResponse,
  KgV3BookScopeResponse,
  KgV3Character,
  KgV3CorpusWindowsResponse,
  KgV3EventsResponse,
  KgV3JudgeFinding,
  KgV3JudgeFindingsResponse,
  KgV3Relation,
  KgV3Slice,
  KgWorldviewEntity,
  KgWorldviewResponse,
  KgV3WorkerStatus,
  KgV3WorkerRun,
  NovelOut,
  ProjectOut,
  StyleNarrativeConflictsResponse,
} from "@/api/types";
import { buildCorpusStatus } from "@/utils/corpusStatus.js";
import { buildBookScopeStatus, chapterTag } from "@/utils/kgChapter.js";
import { fmtDateTime } from "@/utils/datetime";

const route = useRoute();
const projectId = Number(route.params.id);

// ---------- Tabs ----------
const TABS = [
  { key: "slice", label: "片段预览" },
  { key: "intel", label: "人物情报" },
  { key: "events", label: "事件时间线" },
  { key: "story", label: "世界观与时间线" },
  { key: "judge", label: "一致性告警" },
  { key: "graph", label: "关系与节奏" },
  { key: "worker", label: "抽取状态" },
  { key: "style", label: "文风审计" },
] as const;
type TabKey = (typeof TABS)[number]["key"];
// vue-tsc 5.x 推断 ref<TabKey>(literal) 会把 T 缩到字面量类型，下方 v-if 改用 (activeTab as string) === "style" 绕过。
// 保留 `as TabKey` 双重断言确保 ref 真正按 union 处理。
const activeTab = ref<TabKey>("slice" as TabKey);
const activeTabLabel = computed(() => TABS.find((t) => t.key === activeTab.value)?.label ?? "片段预览");
// 每个 tab 只在该页生命周期内加载一次：来回点标签不再重复打接口。
// 数据变了用各 tab 自带的「刷新」显式重拉，而不是靠切换标签顺手重拉。
const loadedTabs = reactive<Record<string, boolean>>({ slice: true });
const loadingTabs = reactive<Record<string, boolean>>({});
/** 标签内容滚动容器：切换标签时回到顶部，避免新标签从中段开始。 */
const kgBodyEl = ref<HTMLElement | null>(null);

const TAB_LOADERS: Record<TabKey, () => Promise<unknown> | void> = {
  slice: loadSlice,
  intel: loadCharacters,
  events: loadEvents,
  story: loadStory,
  judge: loadFindings,
  graph: loadGraphTab,
  worker: loadWorker,
  style: loadStyleWarnings,
};

function switchTab(k: TabKey) {
  activeTab.value = k;
  // 一屏布局下内容区是独立滚动容器：换标签必须回到顶部。
  void nextTick(() => {
    if (kgBodyEl.value) kgBodyEl.value.scrollTop = 0;
  });
  if (loadedTabs[k] || loadingTabs[k]) return;
  loadingTabs[k] = true;
  Promise.resolve(TAB_LOADERS[k]()).finally(() => {
    loadingTabs[k] = false;
    // 失败也标记为已加载：用户可点「刷新」重试，避免每次切回来都自动重跑。
    loadedTabs[k] = true;
  });
}

// ---------- 语料摄取窗口状态条（只读） ----------
// failed>0 必须显式显示失败，不能退化成「窗口内无实体」；空表说「尚未摄取」。
const corpusWindows = ref<KgV3CorpusWindowsResponse | null>(null);
const corpusWindowsErr = ref<string | null>(null);
const corpusStatusView = computed(() => buildCorpusStatus(corpusWindows.value));

async function loadCorpusWindows() {
  corpusWindowsErr.value = null;
  try {
    corpusWindows.value = await api.kgV3CorpusWindows(projectId);
  } catch (e) {
    corpusWindowsErr.value = e instanceof Error ? e.message : String(e);
  }
}

// ---------- 书维度状态条（只读） ----------
// 「章号未知」与「区间漂移」是两件不同的事实，必须分开显示。
const bookScope = ref<KgV3BookScopeResponse | null>(null);
const bookScopeErr = ref<string | null>(null);
const bookScopeView = computed(() => buildBookScopeStatus(bookScope.value));

async function loadBookScope() {
  bookScopeErr.value = null;
  try {
    bookScope.value = await api.kgV3BookScope(projectId);
  } catch (e) {
    bookScopeErr.value = e instanceof Error ? e.message : String(e);
  }
}

// ---------- Tab 1 切片预览 ----------
const sliceSeg = ref(1);
const sliceWindow = ref(5);
const sliceMaxEnt = ref(20);
const sliceChars = ref("");
const slice = ref<KgV3Slice | null>(null);
const slicePrompt = ref("");
const sliceLoading = ref(false);
const sliceErr = ref<string | null>(null);
const sliceCopied = ref(false);

async function loadSlice() {
  sliceLoading.value = true;
  sliceErr.value = null;
  try {
    const chars = sliceChars.value.trim() || null;
    const opts = {
      window: sliceWindow.value,
      maxEntities: sliceMaxEnt.value,
      characters: chars,
    };
    const [sl, pr] = await Promise.all([
      api.kgV3Slice(projectId, sliceSeg.value, opts),
      api.kgV3SlicePrompt(projectId, sliceSeg.value, opts),
    ]);
    slice.value = sl;
    slicePrompt.value = pr.text;
  } catch (e) {
    sliceErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    sliceLoading.value = false;
  }
}

async function copyPrompt() {
  try {
    await navigator.clipboard.writeText(slicePrompt.value);
    sliceCopied.value = true;
    setTimeout(() => (sliceCopied.value = false), 1500);
  } catch {
    /* 剪贴板不可用时静默 */
  }
}

// ---------- Tab 2 人物情报 ----------
const characters = ref<KgV3Character[]>([]);
const charsLoading = ref(false);
const charsErr = ref<string | null>(null);
const selectedChar = ref<KgV3Character | null>(null);
const charKnows = ref<string[]>([]);
const charKnowsLoading = ref(false);

const knowFact = ref("");
const knowCharacter = ref("");
const knowResult = ref<boolean | null>(null);
const knowErr = ref<string | null>(null);
const knowChecking = ref(false);

async function loadCharacters() {
  charsLoading.value = true;
  charsErr.value = null;
  try {
    characters.value = (await api.kgV3Characters(projectId)).characters;
  } catch (e) {
    charsErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    charsLoading.value = false;
  }
}

async function openChar(c: KgV3Character) {
  selectedChar.value = c;
  charKnowsLoading.value = true;
  try {
    const sl = await api.kgV3Slice(projectId, 999999, { characters: c.name });
    charKnows.value = sl.known_facts[0]?.knows ?? [];
  } catch {
    charKnows.value = [];
  } finally {
    charKnowsLoading.value = false;
  }
}

async function checkKnows() {
  if (!knowCharacter.value.trim() || !knowFact.value.trim()) return;
  knowChecking.value = true;
  knowErr.value = null;
  try {
    const r = await api.kgV3Knows(projectId, knowCharacter.value.trim(), knowFact.value.trim());
    knowResult.value = r.knows;
  } catch (e) {
    knowErr.value = e instanceof Error ? e.message : String(e);
    knowResult.value = null;
  } finally {
    knowChecking.value = false;
  }
}

// ---------- Tab 3 事件时间线 ----------
const EVENT_TYPES = [
  "", "incident", "revelation", "foreshadow_plant", "foreshadow_payoff",
  "death", "romance_milestone", "battle", "decision", "time_marker",
];

/** 事件类型 / 因果链类型的中文名：内部键只用于筛选与配色。 */
const EVENT_TYPE_LABELS: Record<string, string> = {
  incident: "事件",
  revelation: "揭示",
  foreshadow_plant: "埋伏笔",
  foreshadow_payoff: "回收伏笔",
  death: "死亡",
  romance_milestone: "感情节点",
  battle: "冲突",
  decision: "抉择",
  time_marker: "时间标记",
};

const LINK_TYPE_LABELS: Record<string, string> = {
  follows: "承接",
  causes: "导致",
  resolves: "回收",
  precedes: "先于",
  enables: "促成",
  blocks: "阻碍",
};

function eventTypeLabel(type: string): string {
  return EVENT_TYPE_LABELS[type] ?? "类型未知";
}

function linkTypeLabel(type: string): string {
  return LINK_TYPE_LABELS[type] ?? "关联未知";
}

/** 关系类型 / 实体类型的中文名：内部键只用于配色与筛选。 */
const REL_TYPE_LABELS: Record<string, string> = {
  ally: "盟友",
  enemy: "敌对",
  romantic: "情感",
  mentor: "导师",
  subordinate: "从属",
  belongs_to: "隶属",
  family: "亲属",
  friend: "朋友",
  rival: "对手",
  colleague: "同事",
  located_at: "位于",
  owns: "持有",
};

const ENTITY_KIND_LABELS: Record<string, string> = {
  character: "人物",
  person: "人物",
  location: "地点",
  place: "地点",
  item: "物品",
  object: "物品",
  organization: "组织",
  org: "组织",
  faction: "势力",
  event: "事件",
  concept: "概念",
};

function relTypeLabel(type: string | null | undefined): string {
  if (!type) return "";
  return REL_TYPE_LABELS[type] ?? "关系未识别";
}

function entityKindLabel(kind: string): string {
  return ENTITY_KIND_LABELS[kind] ?? "类型未知";
}

/** 角色状态类型 / 伏笔状态的中文名。 */
const STATE_TYPE_LABELS: Record<string, string> = {
  location: "位置",
  injury: "伤势",
  mood: "情绪",
  goal: "目标",
  inventory: "随身物品",
  alive: "生死",
};

const FORESHADOW_STATUS_LABELS: Record<string, string> = {
  planted: "已埋下",
  developing: "推进中",
  paid_off: "已回收",
  expired: "已过期",
  open: "未回收",
  resolved: "已回收",
};

function stateTypeLabel(type: string): string {
  return STATE_TYPE_LABELS[type] ?? "状态类型未知";
}

function foreshadowStatusLabel(status: string): string {
  return FORESHADOW_STATUS_LABELS[status] ?? "状态未知";
}
const eventTypeFilter = ref("");
const events = ref<KgV3EventsResponse | null>(null);
const eventsLoading = ref(false);
const eventsErr = ref<string | null>(null);

/** event id → index（因果链引用解析用）。 */
const evIndex = computed(() => {
  const m = new Map<number, number>();
  events.value?.events.forEach((e, i) => m.set(e.sequence, i));
  return m;
});

const seqToId = computed(() => {
  // 后端 events 端点的 links 用 event.id，列表项只有 sequence——
  // id 与 sequence 在本项目内是同序自增，但不假设相等：
  // 用 links 两端在列表里的出现位置反解（找不到的链不渲染）。
  return new Map<number, number>();
});
const linksByTarget = computed(() => {
  // 直接用 id→sequence 不可得，退而求其次：按链的 from/to id 在
  // events[].sequence 上做同值匹配（本项目 sequence 连续自增且从 1 起，
  // 与 id 同序——若未来不同序，这里显示会缺失但不报错）。
  const m = new Map<number, { link_type: string; from_seq: number }[]>();
  if (!events.value) return m;
  const seqOf = new Map<number, number>();
  events.value.events.forEach((e) => seqOf.set(e.sequence, e.sequence));
  for (const lk of events.value.links) {
    const fromSeq = seqOf.get(lk.from_event_id);
    if (fromSeq === undefined) continue;
    const arr = m.get(lk.to_event_id) ?? [];
    arr.push({ link_type: lk.link_type, from_seq: fromSeq });
    m.set(lk.to_event_id, arr);
  }
  return m;
});

async function loadEvents() {
  eventsLoading.value = true;
  eventsErr.value = null;
  try {
    events.value = await api.kgV3Events(projectId, 200, eventTypeFilter.value || null);
  } catch (e) {
    eventsErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    eventsLoading.value = false;
  }
}

// ---------- 世界观与剧情时间线（纯读） ----------
const storyProject = ref<ProjectOut | null>(null);
const storyNovels = ref<NovelOut[]>([]);
/** "book" = 本书（生成正文/续写书）；"ref" = 参考书。 */
const storyMode = ref<"book" | "ref">("book");
const storyRefId = ref<number | null>(null);
/** 本书对应的语料 id：续写项目就是 active/continuation 那本；纯生成项目为 null。 */
const storyBookNovelId = computed<number | null>(() =>
  storyProject.value?.active_novel_id
  ?? storyProject.value?.continuation_novel_id
  ?? null,
);
/** 当前实际查询的 novel_id（null = 纯生成项目的本书）。 */
const storyNovelId = computed<number | null>(() =>
  storyMode.value === "book" ? storyBookNovelId.value : storyRefId.value,
);
/** 参考书下拉项：去掉与「本书」同一本，避免同一个选项出现两次。 */
const storyRefOptions = computed(() =>
  storyNovels.value.filter((n) => n.id !== storyBookNovelId.value),
);
const storySelectValue = computed(() =>
  storyMode.value === "book" ? "book" : String(storyRefId.value ?? ""),
);
const storyBookLabel = computed(() => {
  const title = storyNovels.value.find((n) => n.id === storyBookNovelId.value)?.title;
  return title ? `本书（生成正文）· ${title}` : "本书（生成正文）";
});
const worldview = ref<KgWorldviewResponse | null>(null);
const storyTimeline = ref<KgStoryTimelineResponse | null>(null);
const storyLoading = ref(false);
const storyErr = ref<string | null>(null);
const storyFrom = ref(1);
const storyOffset = ref(0);
const STORY_LIMIT = 200;

const worldviewGroups = computed(() => {
  const w = worldview.value;
  if (!w) return [];
  return [
    { key: "factions", label: "势力 / 组织", items: w.factions },
    { key: "locations", label: "地点", items: w.locations },
    { key: "power_systems", label: "体系与境界", items: w.power_systems },
    { key: "resources", label: "资源 / 物品", items: w.resources },
    { key: "rules", label: "世界规则", items: w.rules },
  ];
});

/** 作者定义体系的境界阶梯（来自「力量体系」页，不是 KG）。 */
function definedRealms(it: KgWorldviewEntity): string[] {
  const raw = it.attrs?.境界;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((r) => (typeof r === "string" ? r : String((r as { 名称?: string })?.名称 ?? "")))
    .filter(Boolean);
}

/** 作者定义的档位层（名称/档位/人数）。 */
function definedTiers(it: KgWorldviewEntity): string[] {
  const raw = it.attrs?.档位层;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((t) => {
      const o = t as { 名称?: string; 档位?: string; 人数?: string };
      return [o?.名称, o?.档位, o?.人数].filter(Boolean).join(" / ");
    })
    .filter(Boolean);
}

/** 当前是否在看「本书」（生成正文/续写书）。 */
const storyIsBook = computed(() => storyMode.value === "book");

/** 本书还没有任何 KG 时给一句明确解释，而不是让五组全显示（空）。 */
const storyEmpty = computed(() => {
  if (!worldview.value || !storyTimeline.value) return false;
  const entityCount = worldviewGroups.value.reduce((n, g) => n + g.items.length, 0);
  return storyIsBook.value && entityCount === 0 && (storyTimeline.value.total ?? 0) === 0;
});

function onStoryBookChange(e: Event) {
  const raw = (e.target as HTMLSelectElement).value;
  if (raw === "book") {
    storyMode.value = "book";
    storyRefId.value = null;
  } else {
    storyMode.value = "ref";
    storyRefId.value = Number(raw);
  }
  storyOffset.value = 0;
  void refreshStory();
}

async function loadStoryData() {
  const [w, t] = await Promise.all([
    api.kgV3Worldview(projectId, storyNovelId.value),
    api.kgV3StoryTimeline(projectId, storyNovelId.value, {
      fromChapter: storyFrom.value,
      offset: storyOffset.value,
      limit: STORY_LIMIT,
    }),
  ]);
  worldview.value = w;
  storyTimeline.value = t;
}

async function loadStory() {
  storyLoading.value = true;
  storyErr.value = null;
  try {
    // 需要项目信息才能判断「本书」对应哪本语料（续写项目挂在 active/continuation 上）。
    const [proj, novels] = await Promise.all([
      storyProject.value ?? api.getProject(projectId),
      storyNovels.value.length ? Promise.resolve(storyNovels.value) : api.listNovels(),
    ]);
    storyProject.value = proj;
    storyNovels.value = novels;
    await loadStoryData();
  } catch (e) {
    storyErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    storyLoading.value = false;
  }
}

async function refreshStory() {
  storyLoading.value = true;
  storyErr.value = null;
  try {
    await loadStoryData();
  } catch (e) {
    storyErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    storyLoading.value = false;
  }
}

function storyPage(dir: -1 | 1) {
  const total = storyTimeline.value?.total ?? 0;
  const next = storyOffset.value + dir * STORY_LIMIT;
  storyOffset.value = Math.max(0, Math.min(next, Math.max(0, total - 1)));
  void refreshStory();
}

// ---------- Tab 6 Worker 状态 ----------
// 视图层只关心「线程活没活/有没有积压/failed/stuck/empty」——后端 summary 已聚合，
// 前端只负责展示 + 失败行手动重捞的二次确认。
const worker = ref<KgV3WorkerStatus | null>(null);
const workerLoading = ref(false);
const workerErr = ref<string | null>(null);
const requeueBusy = ref(false);
const workerMsg = ref<string | null>(null);
const selectedForRequeue = ref<Set<number>>(new Set());

async function loadWorker() {
  workerLoading.value = true;
  workerErr.value = null;
  try {
    worker.value = await api.kgV3WorkerStatus(projectId);
  } catch (e) {
    workerErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    workerLoading.value = false;
  }
}

function toggleRequeuePick(id: number) {
  const s = new Set(selectedForRequeue.value);
  if (s.has(id)) s.delete(id);
  else s.add(id);
  selectedForRequeue.value = s;
}

async function requeueSelected() {
  if (selectedForRequeue.value.size === 0) return;
  requeueBusy.value = true;
  try {
    const r = await api.kgV3Requeue(projectId, [...selectedForRequeue.value]);
    workerMsg.value = `已重新排队 ${r.requeued} 条；${r.missing.length ? `缺失 ${r.missing.length} 条（段文本不存在）` : "无缺失"}`;
    selectedForRequeue.value = new Set();
    await loadWorker();
  } catch (e) {
    workerMsg.value = e instanceof Error ? e.message : String(e);
  } finally {
    requeueBusy.value = false;
  }
}

const backfillBusy = ref(false);
const recoverBusy = ref(false);

/** 为「一行任务记录都没有」的已生成段补建任务。 */
async function runBackfill() {
  backfillBusy.value = true;
  workerMsg.value = null;
  try {
    const r = await api.kgV3Backfill(projectId);
    workerMsg.value = `补抽：已排队 ${r.enqueued.length} 段；跳过 ${r.skipped.length} 段` +
      (r.skipped.length ? `（${r.skipped.slice(0, 3).map((x) => `段 ${x.segment_no}：${skipReasonLabel(x.reason)}`).join("；")}…）` : "");
    await loadWorker();
  } catch (e) {
    workerMsg.value = e instanceof Error ? e.message : String(e);
  } finally {
    backfillBusy.value = false;
  }
}

/** 把停在 running 的超时行重新排队。 */
async function runRecover() {
  recoverBusy.value = true;
  workerMsg.value = null;
  try {
    const r = await api.kgV3Recover(projectId, true);
    workerMsg.value = `恢复：已重新排队 ${r.requeued} 段；缺失正文 ${r.missing.length} 段`;
    await loadWorker();
  } catch (e) {
    workerMsg.value = e instanceof Error ? e.message : String(e);
  } finally {
    recoverBusy.value = false;
  }
}

function fmtDur(ms: number | null): string {
  if (ms == null) return "耗时未知";
  if (ms < 1000) return `${ms} 毫秒`;
  return `${(ms / 1000).toFixed(1)} 秒`;
}

// ---------- Tab 4 Judge 面板 ----------
const findings = ref<KgV3JudgeFindingsResponse | null>(null);
const findingsLoading = ref(false);
const findingsErr = ref<string | null>(null);
const exemptions = ref<{ rule: string | null; entity: string | null; note: string | null }[]>([]);
const exemptNote = ref("");
const exemptTarget = ref<KgV3JudgeFinding | null>(null);
const exemptBusy = ref(false);
const judgeMsg = ref<string | null>(null);

async function loadFindings() {
  findingsLoading.value = true;
  findingsErr.value = null;
  try {
    [findings.value, exemptions.value] = await Promise.all([
      api.kgV3JudgeFindings(projectId),
      api.kgV3ListExemptions(projectId).then((r) => r.exemptions),
    ]);
  } catch (e) {
    findingsErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    findingsLoading.value = false;
  }
}

function askExempt(f: KgV3JudgeFinding) {
  exemptTarget.value = f;
  exemptNote.value = "";
  judgeMsg.value = null;
}

/** 一致性判据的中文名：内部规则名只用于豁免键，不直接摊给作者。 */
const JUDGE_RULE_LABELS: Record<string, string> = {
  teleportation: "位置瞬移",
  unauthorized_knowledge: "角色知道了不该知道的事",
  secret_leak: "秘密提前泄露",
  impossible_sequences: "事件顺序不可能",
  foreshadow_expiry: "伏笔过期未回收",
  language_mix: "语言混用",
};

function judgeRuleLabel(rule: string | null | undefined): string {
  if (!rule) return "规则未记录";
  return JUDGE_RULE_LABELS[rule] ?? "未识别的规则";
}

function judgeSeverityLabel(severity: string): string {
  if (severity === "err") return "错误";
  if (severity === "warn") return "警告";
  return "级别未知";
}

/** 批抽任务行的状态中文名；卡住单独标注，不混进状态枚举。 */
function runStatusLabel(r: KgV3WorkerRun): string {
  const map: Record<string, string> = {
    success: "成功",
    failed: "失败",
    running: "运行中",
    queued: "排队中",
    empty: "空",
  };
  const base = map[r.status] ?? "状态未知";
  return r.stuck ? `${base}（卡住）` : base;
}

/** 文风长度档的中文名（内部键仍用于配色）。 */
function bucketLabel(bucket: string): string {
  const map: Record<string, string> = {
    short: "短篇档",
    medium: "中篇档",
    long: "长篇档",
    v1: "通用档",
  };
  return map[bucket] ?? "档位未知";
}

/** 语料摄取失败窗口的归类 → 人话（内部枚举不直接展示）。 */
function corpusFailureReasonLabel(reason: string): string {
  const map: Record<string, string> = {
    parse_failed: "解析失败",
    channel_unavailable: "渠道不可用",
    other: "其他错误",
  };
  return map[reason] ?? "其他错误";
}

/** 补抽 / 重新排队被跳过的原因 → 人话（后端返回的是内部枚举）。 */
function skipReasonLabel(reason: string | null | undefined): string {
  const raw = String(reason || "");
  if (!raw) return "原因未知";
  if (raw.startsWith("already_has_run")) return "已经有抽取任务";
  if (raw.startsWith("status:")) return "状态不满足（未失败且没超时）";
  if (raw.startsWith("enqueue_failed")) return "排队失败";
  if (raw === "empty_text") return "正文为空";
  if (raw === "not_found") return "找不到这条记录";
  return "原因未知";
}

async function confirmExempt() {
  const t = exemptTarget.value;
  if (!t) return;
  exemptBusy.value = true;
  try {
    await api.kgV3Exempt(projectId, {
      finding_id: null, rule: t.rule, entity: t.entity, note: exemptNote.value || "没写备注",
    });
    exemptTarget.value = null;
    judgeMsg.value = "已豁免，系统以后不再报同（规则, 实体）告警。";
    await loadFindings();
  } catch (e) {
    judgeMsg.value = e instanceof Error ? e.message : String(e);
  } finally {
    exemptBusy.value = false;
  }
}

async function revoke(rule: string | null, entity: string | null) {
  if (rule == null) return;
  try {
    await api.kgV3RevokeExemption(projectId, rule, entity ?? "");
    judgeMsg.value = `已撤销豁免：${judgeRuleLabel(rule)} / ${entity || "实体未知"}，系统恢复报告。`;
    await loadFindings();
  } catch (e) {
    judgeMsg.value = e instanceof Error ? e.message : String(e);
  }
}

// ---------- Tab 5 关系与节奏 ----------
const relations = ref<KgV3Relation[]>([]);
const relLoading = ref(false);
const relErr = ref<string | null>(null);
const rhythm = ref<{ segments: number[]; top_entities: { name: string; kind: string; mentions: number }[] } | null>(null);
const curveFrom = ref("");
const curveTo = ref("");
const curve = ref<{ rel_type: string; chapter: number | null; strength: number; note: string | null }[]>([]);
const curveLoading = ref(false);
const curveErr = ref<string | null>(null);

/** 环形布局：前 N 节点均匀落圆周。确定性（无物理引擎）。 */
interface RingNode {
  name: string;
  kind: string;
  x: number;
  y: number;
}
const RING_R = 130;
const RING_CX = 240;
const RING_CY = 170;
const ringNodes = computed<RingNode[]>(() => {
  // 只画出现在关系边里的端点，按总强度排序取前 10
  const strength = new Map<string, number>();
  for (const r of relations.value) {
    strength.set(r.from, (strength.get(r.from) ?? 0) + r.strength);
    strength.set(r.to, (strength.get(r.to) ?? 0) + r.strength);
  }
  const names = [...strength.entries()].sort((a, b) => b[1] - a[1]).slice(0, 10).map(([n]) => n);
  const kindOf = new Map<string, string>();
  for (const r of relations.value) {
    kindOf.set(r.from, r.from_kind);
    kindOf.set(r.to, r.to_kind);
  }
  return names.map((name, i) => {
    const ang = (2 * Math.PI * i) / names.length - Math.PI / 2;
    return {
      name,
      kind: kindOf.get(name) ?? "character",
      x: RING_CX + RING_R * Math.cos(ang),
      y: RING_CY + RING_R * Math.sin(ang),
    };
  });
});
const posOf = computed(() => new Map(ringNodes.value.map((n) => [n.name, n])));
const ringEdges = computed(() =>
  relations.value
    .map((r) => {
      const a = posOf.value.get(r.from);
      const b = posOf.value.get(r.to);
      if (!a || !b) return null;
      return { ...r, x1: a.x, y1: a.y, x2: b.x, y2: b.y };
    })
    .filter((e): e is NonNullable<typeof e> => e !== null),
);

/** rel_type → 颜色（确定性映射，未知类型走 fallback）。 */
function relColor(t: string): string {
  const map: Record<string, string> = {
    ally: "var(--ok)",
    enemy: "var(--danger)",
    romantic: "var(--accent)",
    mentor: "var(--info)",
    subordinate: "var(--warn)",
    belongs_to: "var(--fg-muted)",
    located_at: "var(--fg-faint)",
    owns: "var(--accent-ink)",
  };
  return map[t] ?? "var(--fg-muted)";
}

const maxMention = computed(() =>
  Math.max(1, ...communityTop.value.map((t) => t.mentions)),
);
const communityTop = computed(() => rhythm.value?.top_entities ?? []);

async function loadGraphTab() {
  relLoading.value = true;
  relErr.value = null;
  try {
    const [relResp, rh] = await Promise.all([
      api.kgV3Relations(projectId),
      api.kgV3Rhythm(projectId, 10),
    ]);
    relations.value = relResp.relations;
    rhythm.value = rh;
  } catch (e) {
    relErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    relLoading.value = false;
  }
}

async function loadCurve() {
  if (!curveFrom.value.trim() || !curveTo.value.trim()) return;
  curveLoading.value = true;
  curveErr.value = null;
  try {
    const r = await api.kgV3RelationCurve(projectId, curveFrom.value.trim(), curveTo.value.trim());
    curve.value = r.curve;
  } catch (e) {
    curveErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    curveLoading.value = false;
  }
}

/** 曲线 SVG 点位：chapter→x，strength→y（0 底 1 顶）。 */
const curvePts = computed(() => {
  if (curve.value.length < 2) return [];
  const chs = curve.value.map((c) => c.chapter ?? 0);
  const lo = Math.min(...chs);
  const hi = Math.max(...chs);
  const span = hi - lo || 1;
  const W = 460;
  const H = 120;
  const pad = 24;
  return curve.value.map((c, i) => ({
    ...c,
    i,
    x: pad + ((c.chapter ?? 0) - lo) / span * (W - 2 * pad),
    y: H - pad - c.strength * (H - 2 * pad),
    W,
    H,
  }));
});

onMounted(() => {
  loadSlice();
  loadCorpusWindows();
  loadBookScope();
});

// 页面被 keep-alive 缓存后，onMounted 不会重跑。状态条是轻量只读聚合，
// 回来时刷新它们；各标签的数据仍按需点「刷新」，不会整页重拉。
let kgActivated = false;
onActivated(() => {
  if (!kgActivated) {
    kgActivated = true;
    return;
  }
  void loadCorpusWindows();
  void loadBookScope();
});

// ---------- Tab 7 Style 审计（v2.1） ----------
import type { KgV3StyleWarning } from "@/api/types";
const styleWarnings = ref<KgV3StyleWarning[]>([]);
const styleTruncated = ref(false);
const styleTotal = ref(0);
const styleLoading = ref(false);
const styleErr = ref<string | null>(null);
const conflicts = ref<StyleNarrativeConflictsResponse | null>(null);
const conflictsErr = ref<string | null>(null);
async function loadStyleWarnings() {
  styleLoading.value = true;
  styleErr.value = null;
  conflictsErr.value = null;
  try {
    const r = await api.kgV3StyleWarnings(projectId);
    styleWarnings.value = r.warnings;
    styleTruncated.value = r.truncated;
    styleTotal.value = r.total;
  } catch (e) {
    styleErr.value = e instanceof Error ? e.message : String(e);
  }
  // 档案冲突与「逐段告警」是两件事：一边失败不能拖垮另一边。
  try {
    conflicts.value = await api.styleNarrativeConflicts(projectId);
  } catch (e) {
    conflictsErr.value = e instanceof Error ? e.message : String(e);
  } finally {
    styleLoading.value = false;
  }
}
function fmtPct(p: number | null | undefined): string {
  if (p === null || p === undefined) return "百分位未知";
  return `百分位 ${p.toFixed(1)}`;
}

/** 后端是带时区的 ISO 串；统一走 `utils/datetime`，只显示到分钟。 */
const fmtTime = fmtDateTime;

/** v2.14 方案 B：bucket chip 颜色——让用户一眼看出本段走哪档。 */
function bucketChipStyle(bucket: string): Record<string, string> {
  const colorMap: Record<string, string> = {
    short: "#67c23a",   // 绿——段短对齐
    medium: "#909399",  // 灰——主档
    long: "#e6a23c",    // 橙——段长
    v1: "#c0c4cc",      // 淡灰——v1 path（fallback）
  };
  const bg = colorMap[bucket] || "#909399";
  return {
    background: bg,
    color: "#fff",
    padding: "2px 8px",
    borderRadius: "10px",
    fontSize: "0.85em",
  };
}
</script>

<template>
  <div class="kg-page">
  <ProjectNav :project-id="projectId" />
  <header class="kg-hero">
    <div class="kg-hero-copy">
      <div class="eyebrow"><span class="hero-kicker-dot" aria-hidden="true"></span>03 · 项目 / 知识图谱</div>
      <div class="kg-hero-title">
        <span class="kg-hero-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="6" cy="6" r="2.2" />
            <circle cx="18" cy="9" r="2.2" />
            <circle cx="12" cy="18" r="2.2" />
            <path d="m8 7 8 1.5M7.2 8.1 10.9 16M16.4 10.9l-3.3 5.2" />
          </svg>
        </span>
        <h1>知识图谱工作台</h1>
      </div>
      <p class="kg-hero-lead">查看人物、事件、伏笔与一致性告警；数据来自已写正文的自动抽取。</p>
    </div>
    <div class="kg-hero-side">
      <span class="kg-chip"><i class="kg-chip-dot" aria-hidden="true"></i>只读分析 · 不改正文</span>
      <span class="kg-chip">当前模块 · <strong>{{ activeTabLabel }}</strong></span>
    </div>
  </header>

  <div class="kg-status-grid" aria-label="语料与本书范围状态">
  <!-- 语料摄取窗口状态条：failed>0 必须显式报失败，不能退化成「无实体」 -->
  <div
    v-if="corpusWindowsErr"
    class="corpus-status corpus-status--error"
    role="status"
  >
    <span class="corpus-status__label">语料摄取</span>
    <strong class="corpus-status__text">状态读取失败</strong>
    <span class="corpus-status__err">{{ corpusWindowsErr }}</span>
  </div>
  <div
    v-else-if="corpusWindows"
    class="corpus-status"
    :class="`corpus-status--${corpusStatusView.tone}`"
    role="status"
  >
    <span class="corpus-status__label">语料摄取</span>
    <strong class="corpus-status__text">{{ corpusStatusView.text }}</strong>
    <span v-if="corpusStatusView.detail" class="hint">{{ corpusStatusView.detail }}</span>
    <span v-if="corpusWindows.last_run_at" class="hint">
      最近运行：{{ fmtTime(corpusWindows.last_run_at) }}
    </span>
    <details v-if="corpusWindows.failures?.length" class="corpus-failures">
      <summary>查看失败窗口与原始错误（{{ corpusWindows.failures.length }}）</summary>
      <ul>
        <li v-for="f in corpusWindows.failures" :key="f.window_key">
          <code>第 {{ f.chapter_start }}–{{ f.chapter_end }} 章</code>
          <span class="tag err">{{ corpusFailureReasonLabel(f.reason) }}</span>
          <span>{{ f.error }}</span>
        </li>
      </ul>
    </details>
  </div>

  <!-- 书维度状态条：章号未知 / 区间漂移 / 别书排除 分开显示，不合成「部分数据异常」 -->
  <div
    v-if="bookScopeErr"
    class="corpus-status corpus-status--error"
    role="status"
  >
    <span class="corpus-status__label">本书范围</span>
    <strong class="corpus-status__text">状态读取失败</strong>
    <span class="corpus-status__err">{{ bookScopeErr }}</span>
  </div>
  <div
    v-else-if="bookScope"
    class="corpus-status"
    :class="`corpus-status--${bookScopeView.tone}`"
    role="status"
  >
    <span class="corpus-status__label">本书范围</span>
    <span class="corpus-status__book">{{ bookScopeView.bookLabel }}</span>
    <span class="tag" :class="bookScopeView.unknown > 0 ? 'warn' : ''">
      {{ bookScopeView.unknownText }}
    </span>
    <span class="tag" :class="bookScopeView.drift > 0 ? 'warn' : ''">
      {{ bookScopeView.driftText }}
    </span>
    <span v-if="bookScopeView.excludedText" class="hint">{{ bookScopeView.excludedText }}</span>
    <details v-if="bookScopeView.detail" class="scope-detail">
      <summary>统计说明</summary>
      <p>{{ bookScopeView.detail }}</p>
    </details>
  </div>
  </div>

  <section class="kg-nav-panel" aria-label="分析视图">
    <div class="kg-nav-head">
      <span class="kg-nav-label">分析视图</span>
      <span class="kg-nav-meta">8 个模块 · 按标签读取，结果留在本页</span>
    </div>
    <nav class="tabs kg-tabs">
      <button
        v-for="(t, index) in TABS"
        :key="t.key"
        type="button"
        class="tab"
        :class="{ active: activeTab === t.key }"
        :aria-current="activeTab === t.key ? 'page' : undefined"
        @click="switchTab(t.key)"
      >
        <span class="tab-index" aria-hidden="true">{{ String(index + 1).padStart(2, "0") }}</span>{{ t.label }}
      </button>
    </nav>
  </section>

  <div ref="kgBodyEl" class="kg-body">
  <!-- ============ Tab 1：片段预览 ============ -->
  <section v-if="activeTab === 'slice'" class="card">
    <div class="card-title">
      生成片段预览
      <span class="hint">模型续写这一段时实际注入的知识图谱事实</span>
    </div>
    <div class="row kg-toolbar">
      <div class="field" style="width: 110px">
        <label>段号</label>
        <input class="input" type="number" min="1" v-model.number="sliceSeg" />
      </div>
      <div class="field" style="width: 110px">
        <label>回溯段数</label>
        <input class="input" type="number" min="1" max="50" v-model.number="sliceWindow" />
      </div>
      <div class="field" style="width: 130px">
        <label>实体上限</label>
        <input class="input" type="number" min="1" max="100" v-model.number="sliceMaxEnt" />
      </div>
      <div class="field" style="flex: 1; min-width: 200px">
        <label>角色（逗号分隔，空 = 本段出场角色）</label>
        <input class="input" v-model="sliceChars" placeholder="林悠然,顾辰逸" @keyup.enter="loadSlice" />
      </div>
      <button class="btn primary" :disabled="sliceLoading" @click="loadSlice">
        {{ sliceLoading ? "加载中…" : "取片段" }}
      </button>
    </div>
    <div v-if="sliceErr" class="notice err">{{ sliceErr }}</div>

    <template v-if="slice">
      <div class="kg-kpi-row" aria-label="片段注入概览">
        <div class="kg-kpi">
          <span class="kg-kpi-label"><i class="tone-accent" aria-hidden="true"></i>近期出场实体</span>
          <strong>{{ slice.recent_entities.length }}</strong>
        </div>
        <div class="kg-kpi">
          <span class="kg-kpi-label"><i class="tone-info" aria-hidden="true"></i>角色状态</span>
          <strong>{{ slice.character_states.length }}</strong>
        </div>
        <div class="kg-kpi">
          <span class="kg-kpi-label"><i class="tone-warn" aria-hidden="true"></i>未回收伏笔</span>
          <strong>{{ slice.active_foreshadows.length }}</strong>
        </div>
        <div class="kg-kpi">
          <span class="kg-kpi-label"><i class="tone-ok" aria-hidden="true"></i>已知情报</span>
          <strong>{{ slice.known_facts.length }}</strong>
        </div>
      </div>
      <div class="grid-2">
        <div>
          <div class="card-title" style="font-size: var(--fs-md)">近期出场实体 <span class="hint">{{ slice.recent_entities.length }}</span></div>
          <div class="list">
            <div v-for="e in slice.recent_entities" :key="e.name" class="list-item">
              <strong class="slice-name">{{ e.name }}</strong>
              <span class="tag slice-kind" style="margin-left: 8px">{{ entityKindLabel(e.kind) }}</span>
              <span class="faint mono" style="font-size: var(--fs-xs)">提及 {{ e.mention_count }} 次</span>
              <div v-if="e.context" class="faint" style="font-size: var(--fs-xs); width: 100%">{{ e.context }}</div>
            </div>
            <div v-if="!slice.recent_entities.length" class="empty">窗口内无实体</div>
          </div>

          <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">角色当前状态</div>
          <div class="list">
            <div v-for="(s, i) in slice.character_states" :key="i" class="list-item">
              <strong class="slice-name">{{ s.character }}</strong>
              <span class="tag info slice-kind" style="margin-left: 8px">{{ stateTypeLabel(s.state_type) }}</span>
              <span style="font-size: var(--fs-sm)">{{ s.new_value }}</span>
            </div>
            <div v-if="!slice.character_states.length" class="empty">无状态记录</div>
          </div>
        </div>
        <div>
          <div class="card-title" style="font-size: var(--fs-md)">未回收伏笔 <span class="hint">{{ slice.active_foreshadows.length }}</span></div>
          <div class="list">
            <div v-for="f in slice.active_foreshadows" :key="f.name" class="list-item">
              <div style="flex: 1">{{ f.name }}</div>
              <span class="tag warn">{{ foreshadowStatusLabel(f.status) }}</span>
              <span class="faint" style="font-size: var(--fs-xs)">
                {{ f.planted_chapter != null ? `第 ${f.planted_chapter} 章埋下` : "埋下章节未知" }}<template v-if="f.planned_payoff_chapter"> → 计划第 {{ f.planned_payoff_chapter }} 章回收</template>
              </span>
            </div>
            <div v-if="!slice.active_foreshadows.length" class="empty">无未回收伏笔</div>
          </div>

          <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">角色已知情报</div>
          <div class="list">
            <div v-for="k in slice.known_facts" :key="k.character" class="list-item" style="align-items: flex-start">
              <div style="flex: 1">
                <strong>{{ k.character }}</strong> 知道：
                <div v-for="(f, i) in k.knows" :key="i" style="font-size: var(--fs-sm)">{{ f }}</div>
              </div>
            </div>
            <div v-if="!slice.known_facts.length" class="empty">无情报记录</div>
          </div>

          <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">近期事件 <span class="hint">{{ slice.recent_events.length }}</span></div>
          <div class="list">
            <div v-for="(ev, i) in slice.recent_events" :key="i" class="list-item">
              <span v-if="ev.in_story_date" class="tag info">[{{ ev.in_story_date }}]</span>
              <span style="font-size: var(--fs-sm)">{{ ev.summary }}</span>
            </div>
            <div v-if="!slice.recent_events.length" class="empty">窗口内无事件</div>
          </div>
        </div>
      </div>

      <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">
        注入的提示词文本
        <button class="btn ghost" style="font-size: var(--fs-xs)" @click="copyPrompt">
          {{ sliceCopied ? "已复制 ✓" : "复制" }}
        </button>
      </div>
      <pre class="promptbox" style="max-height: 300px; overflow: auto">{{ slicePrompt || "没有可注入的内容" }}</pre>
    </template>
  </section>

  <!-- ============ Tab 2：人物情报 ============ -->
  <section v-else-if="activeTab === 'intel'" class="card">
    <div class="card-title">
      人物情报追踪
      <span class="hint">每个角色此刻知道什么（实体 / 事件 / 秘密 三类）</span>
    </div>
    <div class="grid-2">
      <div>
        <div class="card-title" style="font-size: var(--fs-md)">角色 <span class="hint">{{ characters.length }}</span></div>
        <div v-if="charsLoading" class="empty"><span class="spinner" /> 加载中…</div>
        <div v-else-if="charsErr" class="notice err">{{ charsErr }}</div>
        <div v-else class="list">
          <div
            v-for="c in characters"
            :key="c.id"
            class="list-item clickable"
            :class="{ active: selectedChar?.id === c.id }"
            @click="openChar(c)"
          >
            <strong>{{ c.name }}</strong>
            <span v-if="c.has_secrets" class="tag warn" style="margin-left: 6px">有秘密</span>
            <span
              class="tag"
              :class="chapterTag(c.chapters).unknown ? 'warn' : ''"
              style="margin-left: 6px"
            >{{ chapterTag(c.chapters).text }}</span>
            <span class="faint mono" style="font-size: var(--fs-xs)">提及 {{ c.mention_count }}</span>
          </div>
          <div v-if="!characters.length" class="empty">
            项目里还没有角色（先生成几段，系统会自动抽取）
            <template v-if="bookScopeView.excluded > 0">
              ；另有 {{ bookScopeView.excluded }} 个实体属于别书，读侧不显示
            </template>
          </div>
        </div>
      </div>
      <div>
        <div class="card-title" style="font-size: var(--fs-md)">
          {{ selectedChar ? `${selectedChar.name} 的情报` : "点左侧角色查看情报" }}
        </div>
        <div v-if="charKnowsLoading" class="empty"><span class="spinner" /> 加载中…</div>
        <template v-else-if="selectedChar">
          <div class="list">
            <div v-for="(k, i) in charKnows" :key="i" class="list-item">
              <span
                class="tag"
                :class="k.startsWith('秘密：') ? 'warn' : k.startsWith('事件：') ? 'info' : ''"
              >{{ k.startsWith("秘密：") ? "秘密" : k.startsWith("事件：") ? "事件" : "实体" }}</span>
              <span style="font-size: var(--fs-sm)">{{ k }}</span>
            </div>
            <div v-if="!charKnows.length" class="empty">该角色还没有情报记录</div>
          </div>
          <button class="btn ghost" style="margin-top: var(--gap-md); font-size: var(--fs-xs)" @click="knowCharacter = selectedChar.name; knowFact = charKnows[0] ?? ''">
            带入下方查询
          </button>
        </template>
        <div v-else class="empty">先选一个角色</div>

        <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap)">情报查询</div>
        <div class="row">
          <div class="field" style="flex: 1; min-width: 140px">
            <label>角色</label>
            <input class="input" v-model="knowCharacter" placeholder="林悠然" />
          </div>
          <div class="field" style="flex: 2; min-width: 220px">
            <label>事实（实体名 / 事件描述 / 秘密文本）</label>
            <input class="input" v-model="knowFact" placeholder="天津港 或 事件：项目危机爆发 或 秘密：父亲并非因病去世" @keyup.enter="checkKnows" />
          </div>
          <button class="btn primary" :disabled="knowChecking || !knowCharacter.trim() || !knowFact.trim()" @click="checkKnows">
            {{ knowChecking ? "查询中…" : "查询" }}
          </button>
        </div>
        <div v-if="knowErr" class="notice err" style="margin-top: 12px">{{ knowErr }}</div>
        <div v-if="knowResult !== null" class="notice" :class="knowResult ? 'ok' : 'err'" style="margin-top: 12px">
          {{ knowCharacter }} {{ knowResult ? "已知此事" : "尚不知道此事" }}
        </div>
      </div>
    </div>
  </section>

  <!-- ============ Tab 3：事件时间线 ============ -->
  <section v-else-if="activeTab === 'events'" class="card">
    <div class="card-title">
      事件时间线
      <span class="hint">{{ events ? `${events.events.length} 事件 · ${events.links.length} 因果链` : "" }}</span>
      <div class="field" style="width: 200px; margin-left: auto">
        <select class="input" v-model="eventTypeFilter" @change="loadEvents">
          <option value="">全部类型</option>
          <option v-for="t in EVENT_TYPES.slice(1)" :key="t" :value="t">{{ eventTypeLabel(t) }}</option>
        </select>
      </div>
      <button class="btn" @click="loadEvents">刷新</button>
    </div>
    <div v-if="eventsLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="eventsErr" class="notice err">{{ eventsErr }}</div>
    <div v-else-if="!events?.events.length" class="empty">还没有事件（生成后系统会自动抽取）</div>
    <div v-else class="list">
      <div v-for="ev in events.events" :key="ev.sequence" class="list-item" style="align-items: flex-start">
        <div style="flex: 1">
          <div class="row tight" style="margin-bottom: 4px">
            <span class="tag mono">第 {{ ev.sequence }} 个事件</span>
            <span class="tag" :class="ev.event_type === 'foreshadow_payoff' ? 'ok' : ev.event_type === 'death' ? 'err' : 'info'">{{ eventTypeLabel(ev.event_type) }}</span>
            <span v-if="ev.in_story_date" class="faint mono" style="font-size: var(--fs-xs)">故事内时间 {{ ev.in_story_date }}</span>
            <span v-if="ev.chapter" class="faint mono" style="font-size: var(--fs-xs)">第 {{ ev.chapter }} 章</span>
          </div>
          <div class="prose" style="font-size: var(--fs-sm)">{{ ev.summary }}</div>
          <div v-if="linksByTarget.get(ev.sequence)?.length" class="faint" style="font-size: var(--fs-xs); margin-top: 4px">
            <span v-for="(lk, i) in linksByTarget.get(ev.sequence)" :key="i" style="margin-right: 10px">
              ← {{ linkTypeLabel(lk.link_type) }} · 来自第 {{ lk.from_seq }} 个事件
            </span>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- ============ Tab 4：Judge 面板 ============ -->
  <section v-else-if="activeTab === 'judge'" class="card">
    <div class="card-title">
      一致性告警
      <span class="hint" v-if="findings">错误 {{ findings.by_severity.err }} · 警告 {{ findings.by_severity.warn }}</span>
      <button class="btn" @click="loadFindings">刷新</button>
    </div>
    <div v-if="findingsLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="findingsErr" class="notice err">{{ findingsErr }}</div>
    <template v-else-if="findings">
      <div class="judge-toolbar">
        <div class="judge-stats">
          <span class="judge-stat err"><b>{{ findings.by_severity.err }}</b> 错误</span>
          <span class="judge-stat warn"><b>{{ findings.by_severity.warn }}</b> 警告</span>
        </div>
        <details class="judge-rules">
          <summary>判定规则（{{ Object.keys(findings.rules).length }}）</summary>
          <div class="judge-rule-grid">
            <div v-for="(r, name) in findings.rules" :key="name" class="judge-rule">
              <span class="tag" :class="r.severity === 'err' ? 'err' : 'warn'">{{ judgeSeverityLabel(r.severity) }}</span>
              <span class="judge-rule-name">{{ judgeRuleLabel(name) }}</span>
              <span class="judge-rule-desc">{{ r.desc }}</span>
            </div>
          </div>
        </details>
      </div>
      <div v-if="judgeMsg" class="notice info" style="margin-bottom: var(--gap)">{{ judgeMsg }}</div>

      <div v-if="!findings.items.length" class="empty">
        还没有告警记录。生成后系统会自动检查并保存结果；没告警不等于没检查。
      </div>
      <div v-else class="judge-list">
        <article
          v-for="(f, i) in findings.items"
          :key="i"
          class="judge-item"
          :class="f.severity"
        >
          <header class="judge-head">
            <span class="judge-sev" :class="f.severity">{{ judgeSeverityLabel(f.severity) }}</span>
            <span class="judge-rule-name">{{ judgeRuleLabel(f.rule) }}</span>
            <strong class="judge-entity">{{ f.entity || "实体未知" }}</strong>
            <span class="judge-seg">{{ f.segment_no != null ? `第 ${f.segment_no} 段` : "段号未知" }}</span>
            <span v-if="f.exempted" class="tag">已豁免</span>
            <button
              v-if="!f.exempted"
              class="btn ghost judge-exempt"
              @click="askExempt(f)"
            >豁免</button>
          </header>
          <p class="judge-msg">{{ f.message }}</p>
          <details v-if="f.evidence.length" class="judge-evidence">
            <summary>证据（{{ f.evidence.length }}）</summary>
            <div v-for="(ev, j) in f.evidence" :key="j">{{ ev }}</div>
          </details>
        </article>
      </div>

      <div v-if="exemptTarget" class="notice info" style="margin-top: var(--gap)">
        <div style="margin-bottom: 8px">
          豁免 <strong>{{ judgeRuleLabel(exemptTarget.rule) }}</strong> / <strong>{{ exemptTarget.entity }}</strong>（第 {{ exemptTarget.segment_no }} 段）？
          系统以后不再报同（规则, 实体）。
        </div>
        <div class="row">
          <input class="input" v-model="exemptNote" placeholder="备注：为什么这是故意的（留痕）" style="flex: 1" />
          <button class="btn primary" :disabled="exemptBusy" @click="confirmExempt">确认豁免</button>
          <button class="btn ghost" @click="exemptTarget = null">取消</button>
        </div>
      </div>

      <details class="judge-exemptions">
        <summary>已豁免（{{ exemptions.length }}）</summary>
        <div class="list">
          <div v-for="(x, i) in exemptions" :key="i" class="list-item">
            <div style="flex: 1">
              <strong>{{ judgeRuleLabel(x.rule) }}</strong> / {{ x.entity || "实体未知" }}
              <div v-if="x.note" class="faint" style="font-size: var(--fs-xs)">{{ x.note }}</div>
            </div>
            <button class="btn ghost" style="font-size: var(--fs-xs)" @click="revoke(x.rule, x.entity)">撤销</button>
          </div>
          <div v-if="!exemptions.length" class="empty">无豁免</div>
        </div>
      </details>
    </template>
  </section>

  <!-- ============ Tab 5：关系与节奏 ============ -->
  <section v-else-if="activeTab === 'graph'" class="card">
    <div class="card-title">
      关系图与节奏
      <span class="hint">{{ relations.length }} 条关系</span>
      <button class="btn" @click="loadGraphTab">刷新</button>
    </div>
    <div v-if="relLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="relErr" class="notice err">{{ relErr }}</div>
    <template v-else>
      <div v-if="!ringNodes.length" class="empty">还没有关系数据（生成后系统会自动抽取）</div>
      <div v-else class="grid-2">
        <div>
          <svg :viewBox="`0 0 480 340`" style="width: 100%; max-width: 520px">
            <g v-for="(e, i) in ringEdges" :key="i">
              <line
                :x1="e.x1" :y1="e.y1" :x2="e.x2" :y2="e.y2"
                :stroke="relColor(e.rel_type)"
                :stroke-width="0.5 + e.strength * 3"
                :stroke-opacity="0.35 + e.strength * 0.5"
              />
              <text
                :x="(e.x1 + e.x2) / 2" :y="(e.y1 + e.y2) / 2 - 3"
                text-anchor="middle"
                style="font-size: var(--fs-3xs)" fill="var(--fg-faint)"
              >{{ relTypeLabel(e.rel_type) }}</text>
            </g>
            <g v-for="n in ringNodes" :key="n.name">
              <circle :cx="n.x" :cy="n.y" r="16" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="1" />
              <text :x="n.x" :y="n.y + 4" text-anchor="middle" style="font-size: var(--fs-3xs); font-weight: 700" fill="var(--accent-ink)">{{
                n.name.length > 4 ? n.name.slice(0, 4) : n.name
              }}</text>
              <text :x="n.x" :y="n.y + 28" text-anchor="middle" style="font-size: var(--fs-3xs)" fill="var(--fg)">{{ n.name }}</text>
            </g>
          </svg>
          <div class="faint" style="font-size: var(--fs-xs)">线宽 = 关系强度；颜色 = 关系类型（盟友 绿 / 敌对 红 / 情感 朱 / 导师 蓝 / 从属 黄）</div>
        </div>
        <div>
          <div class="card-title" style="font-size: var(--fs-md)">
            {{ rhythm?.segments.length ? `节奏：最近 ${rhythm.segments.length} 段谁在唱主角` : "节奏：还没有可统计的段落" }}
          </div>
          <div v-for="t in communityTop" :key="t.name" style="margin-bottom: 8px">
            <div class="row tight" style="justify-content: space-between">
              <span style="font-size: var(--fs-sm)">{{ t.name }} <span class="tag">{{ entityKindLabel(t.kind) }}</span></span>
              <span class="faint mono" style="font-size: var(--fs-xs)">{{ t.mentions }}</span>
            </div>
            <div style="background: var(--bg-sunken); border-radius: var(--radius-sm); height: 8px">
              <div
                style="background: var(--accent); height: 8px; border-radius: var(--radius-sm)"
                :style="{ width: (t.mentions / maxMention * 100) + '%' }"
              />
            </div>
          </div>
          <div v-if="!communityTop.length" class="empty">无出场数据</div>
        </div>
      </div>

      <div class="card-title" style="font-size: var(--fs-md); margin-top: var(--gap-lg)">关系演变曲线</div>
      <div class="row">
        <div class="field" style="flex: 1; min-width: 140px">
          <label>角色 A</label>
          <input class="input" v-model="curveFrom" placeholder="林悠然" />
        </div>
        <div class="field" style="flex: 1; min-width: 140px">
          <label>角色 B</label>
          <input class="input" v-model="curveTo" placeholder="顾辰逸" @keyup.enter="loadCurve" />
        </div>
        <button class="btn primary" :disabled="curveLoading || !curveFrom.trim() || !curveTo.trim()" @click="loadCurve">
          {{ curveLoading ? "查询中…" : "查曲线" }}
        </button>
      </div>
      <div v-if="curveErr" class="notice err" style="margin-top: 12px">{{ curveErr }}</div>
      <template v-if="curve.length">
        <svg v-if="curvePts.length >= 2" :viewBox="`0 0 480 120`" style="width: 100%; max-width: 520px; margin-top: 12px">
          <polyline
            :points="curvePts.map((p) => `${p.x},${p.y}`).join(' ')"
            fill="none" stroke="var(--accent)" stroke-width="2"
          />
          <g v-for="p in curvePts" :key="p.i">
            <circle :cx="p.x" :cy="p.y" r="4" fill="var(--accent-ink)" />
            <text :x="p.x" :y="p.y - 8" text-anchor="middle" style="font-size: var(--fs-3xs)" fill="var(--fg-muted)">{{ p.strength.toFixed(1) }}</text>
            <text :x="p.x" :y="p.H - 6" text-anchor="middle" style="font-size: var(--fs-3xs)" fill="var(--fg-faint)">{{ p.chapter != null ? `第${p.chapter}章` : "章号未知" }}</text>
          </g>
        </svg>
        <div class="list" style="margin-top: 8px">
          <div v-for="(c, i) in curve" :key="i" class="list-item">
            <span class="tag mono">{{ c.chapter != null ? `第 ${c.chapter} 章` : "章号未知" }}</span>
            <span class="tag">{{ relTypeLabel(c.rel_type) }}</span>
            <span class="tag mono">强度 {{ c.strength }}</span>
            <span v-if="c.note" style="font-size: var(--fs-sm)">{{ c.note }}</span>
          </div>
        </div>
      </template>
      <div v-else-if="curveFrom.trim() && curveTo.trim()" class="empty" style="margin-top: 12px">这两位之间还没有关系演变记录</div>
    </template>
  </section>

  <!-- ============ 世界观与剧情时间线 ============ -->
  <section v-else-if="activeTab === 'story'" class="card">
    <div class="card-title">
      世界观与剧情时间线
      <span class="hint">只读：默认看本书（生成正文 / 续写书）的图谱，可切换参考书对照</span>
      <button class="btn" :disabled="storyLoading" @click="refreshStory">刷新</button>
    </div>
    <div class="row" style="margin-bottom: var(--gap)">
      <div class="field" style="flex: 1; min-width: 220px">
        <label>书</label>
        <select class="input" :value="storySelectValue" @change="onStoryBookChange">
          <option value="book">{{ storyBookLabel }}</option>
          <option v-for="n in storyRefOptions" :key="n.id" :value="String(n.id)">
            参考书 · {{ n.title || "未命名语料" }}
          </option>
        </select>
      </div>
      <div class="field" style="width: 130px">
        <label>起始章</label>
        <input class="input" type="number" min="1" v-model.number="storyFrom" @change="refreshStory" />
      </div>
      <span v-if="!storyRefOptions.length" class="faint">没有其他参考书，可先只看本书。</span>
    </div>

    <div v-if="storyLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="storyErr" class="notice err">{{ storyErr }}</div>
    <template v-else>
      <div v-if="storyEmpty" class="notice">
        本书还没有知识图谱数据。正文生成后由抽取任务自动补上；也可以去「抽取状态」点「补抽缺失段」。
      </div>
      <div class="world-groups">
        <div v-for="g in worldviewGroups" :key="g.key" class="world-group">
          <div class="world-head">
            <b>{{ g.label }}</b>
            <span class="tag">{{ g.items.length }}</span>
          </div>
          <div v-if="!g.items.length" class="faint">这一类还没有内容</div>
          <div v-for="(it, i) in g.items.slice(0, 30)" :key="`${g.key}-${i}`" class="world-item">
            <div class="world-name">
              {{ it.name }}
              <span v-if="it.source === 'defined'" class="tag ok">作者定义</span>
              <span v-if="it.mention_count" class="faint">· 提及 {{ it.mention_count }}</span>
              <span v-if="it.first_chapter" class="tag mono">
                第 {{ it.first_chapter }}{{ it.last_chapter && it.last_chapter !== it.first_chapter ? `–${it.last_chapter}` : "" }} 章
              </span>
            </div>
            <template v-if="it.source === 'defined'">
              <div v-if="it.attrs?.类型" class="faint">类型：{{ it.attrs.类型 }}</div>
              <div v-if="definedRealms(it).length" class="faint">
                境界：{{ definedRealms(it).join(" → ") }}
              </div>
              <div v-if="definedTiers(it).length" class="faint">
                档位：{{ definedTiers(it).join(" · ") }}
              </div>
              <div v-if="it.attrs?.说明" class="faint">{{ it.attrs.说明 }}</div>
            </template>
            <div v-if="it.aliases?.length" class="faint">别名：{{ it.aliases.join("、") }}</div>
            <div v-if="it.evidence?.length" class="faint">
              证据：{{ it.evidence[0].summary || eventTypeLabel(it.evidence[0].event_type ?? "") }}
            </div>
          </div>
          <div v-if="g.items.length > 30" class="faint">… 共 {{ g.items.length }} 条，仅显示前 30</div>
        </div>
      </div>

      <div class="timeline-head">
        <b>剧情时间线</b>
        <span class="faint">
          {{ storyTimeline?.total ? `共 ${storyTimeline.total} 条` : "还没有记录" }}
          <template v-if="storyTimeline?.total">
            · 当前 {{ storyOffset + 1 }}–{{ Math.min(storyOffset + STORY_LIMIT, storyTimeline?.total ?? 0) }}
          </template>
        </span>
        <button class="btn sm" :disabled="storyOffset <= 0 || storyLoading" @click="storyPage(-1)">上一页</button>
        <button
          class="btn sm"
          :disabled="storyOffset + STORY_LIMIT >= (storyTimeline?.total ?? 0) || storyLoading"
          @click="storyPage(1)"
        >下一页</button>
      </div>
      <div v-if="!(storyTimeline?.events?.length)" class="empty">
        {{ storyIsBook
          ? "本书在这个起点之后还没有事件（可调起始章，或先在「抽取状态」补抽知识图谱）。"
          : "这个起点之后还没有事件（换本书或调起始章）。" }}
      </div>
      <div v-else class="list">
        <div
          v-for="(ev, i) in (storyTimeline?.events ?? [])"
          :key="`ev-${i}`"
          class="list-item"
          style="align-items: flex-start"
        >
          <span class="tag mono">{{ ev.chapter != null ? `第 ${ev.chapter} 章` : "章号未知" }}</span>
          <div style="flex: 1">
            <div class="prose" style="font-size: var(--fs-sm)">
              <span v-if="ev.who" class="tag">{{ ev.who }}</span>
              <span v-if="ev.where" class="faint"> · 地点：{{ ev.where }}</span>
              {{ ev.what || ev.result || "没有描述" }}
            </div>
            <div v-if="ev.result && ev.what" class="faint" style="font-size: var(--fs-xs)">
              结果：{{ ev.result }}
            </div>
          </div>
        </div>
      </div>
    </template>
  </section>

  <!-- ============ Tab 6：Worker 状态 ============ -->
  <section v-else-if="activeTab === 'worker'" class="card">
    <div class="card-title">
      后台抽取任务状态
      <span class="hint" v-if="worker">
        成功 {{ worker.summary.success }} · 失败 {{ worker.summary.failed }}
        · 运行中 {{ worker.summary.running }} · 卡住 {{ worker.summary.stuck }} · 空 {{ worker.summary.empty }}
      </span>
      <button class="btn" @click="loadWorker">刷新</button>
    </div>

    <div v-if="workerLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="workerErr" class="notice err">{{ workerErr }}</div>
    <template v-else-if="worker">
      <!-- 三块状态卡：抽取服务活没活 / 队列积压 / 失败计数 -->
      <div class="grid-2" style="margin-bottom: var(--gap)">
        <div>
          <div class="card-title" style="font-size: var(--fs-md)">抽取服务
            <span class="tag" :class="worker.worker_alive ? 'ok' : 'err'" style="margin-left: 8px">
              {{ worker.worker_alive ? "运行中" : "未运行" }}
            </span>
          </div>
          <div class="faint" style="font-size: var(--fs-xs)">
            「未运行」不等于异常：抽取服务随应用启动自动拉起；
            显示未运行通常意味着服务刚启动或已退出
          </div>
        </div>
        <div>
          <div class="card-title" style="font-size: var(--fs-md)">
            待抽取积压 <span class="hint">{{ worker.pending }} 段</span>
          </div>
          <div class="faint" style="font-size: var(--fs-xs)">
            重启后清零——持久状态看下方最近任务
          </div>
        </div>
      </div>

      <div v-if="workerMsg" class="notice info" style="margin-bottom: var(--gap)">{{ workerMsg }}</div>

      <div class="row" style="margin-bottom: var(--gap)">
        <button
          class="btn primary"
          :disabled="requeueBusy || selectedForRequeue.size === 0"
          @click="requeueSelected"
        >
          {{ requeueBusy ? "重新排队中…" : `重新排队选中 (${selectedForRequeue.size})` }}
        </button>
        <span class="faint" style="font-size: var(--fs-xs)">
          仅失败/卡住的行可重新排队；自动重试只覆盖网络抖动
        </span>
      </div>

      <div class="row" style="margin-bottom: var(--gap)">
        <button class="btn" :disabled="backfillBusy" @click="runBackfill">
          {{ backfillBusy ? "补抽中…" : "补抽缺失段" }}
        </button>
        <button class="btn" :disabled="recoverBusy" @click="runRecover">
          {{ recoverBusy ? "恢复中…" : "恢复卡住的任务" }}
        </button>
        <span class="faint" style="font-size: var(--fs-xs)">
          补抽 = 为「一行任务记录都没有」的已生成段补建任务；恢复 = 重新排队超时的运行中任务
        </span>
      </div>

      <div v-if="!worker.recent_runs.length" class="empty">还没有抽取任务记录（先生成几段，系统会自动抽取）</div>
      <div v-else class="list">
        <div
          v-for="r in worker.recent_runs"
          :key="r.id"
          class="list-item"
          style="align-items: flex-start"
        >
          <div style="flex: 1">
            <div class="row tight" style="margin-bottom: 4px">
              <span
                class="tag"
                :class="r.status === 'failed' ? 'err' : r.status === 'running' ? 'warn' : r.stuck ? 'err' : 'ok'"
              >
                {{ runStatusLabel(r) }}
              </span>
              <span class="tag mono">{{ r.segment_no != null ? `第 ${r.segment_no} 段` : "段号未知" }}</span>
              <span v-if="r.empty" class="tag warn">空</span>
              <span class="faint mono" style="font-size: var(--fs-xs)">{{ fmtDur(r.duration_ms) }}</span>
              <span class="faint mono" style="font-size: var(--fs-xs)">
                {{ fmtTime(r.started_at) }}
              </span>
            </div>
            <div v-if="r.error" class="prose" style="font-size: var(--fs-sm); color: var(--danger)">
              {{ r.error }}
            </div>
            <div v-else-if="r.batch_stats" class="faint" style="font-size: var(--fs-xs)">
              实体 {{ r.batch_stats.entities_upserted ?? 0 }} ·
              事件 {{ r.batch_stats.events_added ?? 0 }} ·
              关系 {{ r.batch_stats.relations_upserted ?? 0 }}
            </div>
          </div>
          <input
            v-if="r.status === 'failed' || r.stuck"
            type="checkbox"
            :checked="selectedForRequeue.has(r.id)"
            @change="toggleRequeuePick(r.id)"
            style="margin-top: 6px"
          />
        </div>
      </div>
    </template>
  </section>

  <!-- ============ Tab 7：Style 审计 ============ -->
  <section v-if="(activeTab as string) === 'style'" class="card style-audit">
    <header class="style-head">
      <div>
        <div class="style-kicker">文风审计</div>
        <h2>文风告警</h2>
      </div>
      <div class="style-summary">
        <span><b>{{ styleTotal }}</b> 条</span>
        <span v-if="styleTruncated" class="tag warn">已截断 · 仅显示最新 500 条</span>
        <span v-if="conflicts?.conflicts.length" class="tag err">
          档案冲突 {{ conflicts.conflicts.length }}
        </span>
        <button class="btn sm" :disabled="styleLoading" @click="loadStyleWarnings">刷新</button>
      </div>
    </header>

    <details class="style-note">
      <summary>判定说明</summary>
      <p>
        百分位 ≥ 99.5 视为偏离档案。百分位是界面标尺；
        长度档与长度对齐倍数表示这一段按哪种长度档对齐，字数是判断
        「偏离是否只是篇幅差异」的依据。
      </p>
    </details>

    <div v-if="!styleLoading" class="conflict-block">
      <div v-if="conflictsErr" class="notice err">读取档案冲突失败：{{ conflictsErr }}</div>
      <template v-else-if="conflicts">
        <div class="conflict-head">
          <b>档案禁用词冲突</b>
          <span class="tag" :class="conflicts.can_generate ? 'ok' : 'err'">
            {{ conflicts.can_generate ? "不挡生成" : "会挡住生成" }}
          </span>
          <span v-if="!conflicts.has_archive" class="tag">无文风档案</span>
        </div>
        <p class="faint">{{ conflicts.note }}</p>
        <ul v-if="conflicts.conflicts.length" class="conflict-list">
          <li v-for="(c, i) in conflicts.conflicts" :key="`cf-${i}`">
            <span class="tag err">{{ c.dimension }}</span>
            <b>{{ c.word }}</b>
            <span class="faint">规则：{{ c.rule_text }}</span>
            <div class="faint">上下文：{{ c.context }}</div>
          </li>
        </ul>
        <ul v-if="conflicts.attributive.length" class="conflict-list">
          <li v-for="(c, i) in conflicts.attributive" :key="`at-${i}`">
            <span class="tag warn">{{ c.dimension }}</span>
            <b>{{ c.word }}</b>
            <span class="faint">名词性用法 · 不挡生成</span>
            <div class="faint">上下文：{{ c.context }}</div>
          </li>
        </ul>
      </template>
    </div>

    <div v-if="styleLoading" class="empty"><span class="spinner" /> 加载中…</div>
    <div v-else-if="styleErr" class="notice err">{{ styleErr }}</div>
    <div v-else-if="styleWarnings.length === 0" class="empty">
      没有告警——所有生成段都在 99.5 百分位以内。
    </div>
    <div v-else class="warn-list">
      <article
        v-for="w in styleWarnings"
        :key="w.segment_no + '_' + w.generated_at"
        class="warn-item"
      >
        <header class="warn-head">
          <span class="warn-seg">第 {{ w.segment_no }} 段</span>
          <time class="warn-time">{{ fmtTime(w.generated_at) }}</time>
          <span class="warn-pct">{{ fmtPct(w.percentile) }}</span>
          <span v-if="w.bucket" class="chip" :style="bucketChipStyle(w.bucket)">{{ bucketLabel(w.bucket) }}</span>
          <span v-if="w.scale_ratio != null" class="warn-meta">长度对齐 {{ w.scale_ratio }} 倍</span>
          <span v-if="w.chars != null" class="warn-meta">{{ w.chars }} 字</span>
        </header>
        <div v-if="w.worst_features?.length" class="warn-features">
          <span v-for="f in w.worst_features" :key="f" class="chip">{{ f }}</span>
        </div>
        <p class="warn-msg">{{ w.warn_message || "本段文风偏离档案，但没有附带说明。" }}</p>
        <details class="warn-raw">
          <summary>技术指标</summary>
          <span>平均偏离 {{ w.mean_abs_z?.toFixed(2) ?? "偏离未知" }}</span>
          <span>{{ fmtPct(w.percentile) }}</span>
        </details>
      </article>
    </div>
  </section>

  <div class="row" style="margin-top: var(--gap-lg)">
    <router-link class="btn ghost" :to="`/projects/${projectId}`">← 返回项目工作台</router-link>
  </div>
  </div>
  </div>
</template>

<style scoped>
.tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.kg-tabs {
  margin-bottom: var(--gap-lg);
}
.tab {
  font: inherit;
  font-size: var(--fs-sm);
  font-weight: 600;
  padding: 8px 15px;
  border-radius: var(--radius-full);
  border: var(--border-w) solid var(--border);
  background: var(--bg-elev);
  color: var(--fg-muted);
  cursor: pointer;
  transition: background .14s ease, border-color .14s ease, color .14s ease;
}
.tab:hover {
  border-color: var(--accent-line);
  color: var(--accent-ink);
}
.tab.active {
  background: var(--accent-soft);
  border-color: var(--accent-line);
  color: var(--accent-ink);
  box-shadow: var(--shadow-sm);
}
.list-item.active {
  border-color: var(--accent);
}
.tag.err {
  background: var(--danger-soft);
  color: var(--danger);
}
.tag.warn {
  background: var(--warn-soft);
  color: var(--warn);
}
.tag.ok {
  background: var(--ok-soft);
  color: var(--ok);
}
.tag.info {
  background: var(--info-soft);
  color: var(--info);
}
/* 语料摄取状态条：失败态必须一眼可见，不能混在空数据里 */
.corpus-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin: 0 0 var(--gap-lg);
  padding: 10px 14px;
  border: var(--border-w) solid var(--border);
  border-left: 3px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--bg-elev);
  font-size: var(--fs-sm);
}
.corpus-status__label {
  font-size: var(--fs-3xs);
  font-weight: 700;
  letter-spacing: .12em;
  text-transform: uppercase;
  color: var(--fg-muted);
}
.corpus-status__book {
  font-family: var(--mono, monospace);
  font-size: var(--fs-xs);
}
.corpus-status--idle {
  color: var(--fg-muted);
}
.corpus-status--ok {
  background: var(--ok-soft);
  border-color: var(--ok);
  border-left-color: var(--ok);
  color: var(--ok);
}
.corpus-status--warn {
  background: var(--warn-soft);
  border-color: var(--warn);
  border-left-color: var(--warn);
  color: var(--warn);
}
.corpus-status--error {
  background: var(--danger-soft);
  border-color: var(--danger);
  border-left-color: var(--danger);
  color: var(--danger);
}
.corpus-status__err {
  color: var(--danger);
}
.scope-detail {
  width: 100%;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.scope-detail summary { cursor: pointer; }
.scope-detail p { margin: 6px 0 0; line-height: 1.7; }
.corpus-failures {
  width: 100%;
  color: var(--fg-muted);
}
.corpus-failures summary {
  cursor: pointer;
}
.corpus-failures ul {
  margin: 6px 0 0;
  padding-left: 18px;
}
.corpus-failures li {
  margin-bottom: 4px;
  word-break: break-all;
}

/* ---------- Style 审计：告警卡片（替代 9 列表格） ---------- */
.style-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}
.style-head h2 { margin: 0; }
.style-kicker {
  color: var(--accent-ink, var(--accent));
  font-size: var(--fs-3xs);
  font-weight: 700;
  letter-spacing: .15em;
  text-transform: uppercase;
}
.style-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.style-summary b {
  color: var(--fg);
  font-family: var(--mono, monospace);
  font-size: var(--fs-sm);
}
.style-note { margin: 14px 0 18px; }
.style-note summary {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  cursor: pointer;
}
.style-note p {
  max-width: 76ch;
  margin: 8px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.8;
}
.warn-list { display: flex; flex-direction: column; gap: 10px; }
.warn-item {
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--warn);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.warn-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.warn-seg {
  font-family: var(--mono, monospace);
  font-size: var(--fs-sm);
  font-weight: 700;
}
.warn-time {
  color: var(--fg-muted);
  font-family: var(--mono, monospace);
  font-size: var(--fs-2xs);
}
.warn-pct {
  padding: 2px 8px;
  border: 1px solid var(--warn);
  border-radius: 999px;
  color: var(--warn);
  font-family: var(--mono, monospace);
  font-size: var(--fs-2xs);
  font-weight: 600;
}
.warn-meta { color: var(--fg-muted); font-size: var(--fs-xs); }
.warn-features {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}
.warn-msg {
  margin: 9px 0 0;
  color: var(--fg);
  font-size: var(--fs-sm);
  line-height: 1.75;
}
.warn-raw { margin-top: 8px; }
.warn-raw summary {
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  cursor: pointer;
}
.warn-raw span {
  margin-right: 16px;
  color: var(--fg-muted);
  font-family: var(--mono, monospace);
  font-size: var(--fs-2xs);
}
@media (max-width: 720px) {
  .style-head { flex-direction: column; align-items: flex-start; }
}

/* ---------- Judge：规则折叠 + 告警卡片 ---------- */
.judge-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 14px;
}
.judge-stats { display: flex; gap: 8px; }
.judge-stat {
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-elev);
  font-size: var(--fs-xs);
}
.judge-stat b { margin-right: 4px; font-family: var(--mono, monospace); }
.judge-stat.err b { color: var(--danger); }
.judge-stat.warn b { color: var(--warn); }
.judge-rules { flex: 1; min-width: 220px; }
.judge-rules summary {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  cursor: pointer;
}
/* 实体 / 角色名不折行：窄列里「许七安」被拆成两行会读成两个人 */
.slice-name { white-space: nowrap; }
.slice-kind { flex: none; white-space: nowrap; }

.judge-rule-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 18px;
  margin-top: 10px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.judge-rule {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: var(--fs-xs);
}
.judge-rule .judge-rule-name {
  color: var(--fg);
  font-size: var(--fs-xs);
}
.judge-rule-desc { color: var(--fg-muted); }
.judge-list { display: flex; flex-direction: column; gap: 8px; }
.judge-item {
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--warn);
  border-radius: var(--radius-md);
  background: var(--bg);
}
.judge-item.err { border-left-color: var(--danger); }
.judge-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.judge-sev {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--warn-soft);
  color: var(--warn);
  font-size: var(--fs-3xs);
  font-weight: 700;
  text-transform: uppercase;
}
.judge-sev.err { background: var(--danger-soft); color: var(--danger); }
.judge-rule-name {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.judge-entity { font-size: var(--fs-sm); }
.judge-seg {
  color: var(--fg-muted);
  font-family: var(--mono, monospace);
  font-size: var(--fs-2xs);
}
.judge-exempt { margin-left: auto; font-size: var(--fs-2xs); }
.judge-msg { margin: 8px 0 0; font-size: var(--fs-sm); line-height: 1.7; }
.judge-evidence { margin-top: 6px; }
.judge-evidence summary {
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  cursor: pointer;
}
.judge-evidence div {
  color: var(--fg-muted);
  font-family: var(--mono, monospace);
  font-size: var(--fs-2xs);
}
.judge-exemptions { margin-top: var(--gap-lg); }
.judge-exemptions summary {
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  cursor: pointer;
}
@media (max-width: 720px) {
  .judge-rule-grid { grid-template-columns: 1fr; }
}

/*
 * 宽屏一屏布局：抬头 + 两条状态条 + 标签栏固定，标签内容区内部滚动。
 * 高度 = 视口 − 顶栏 60px − .main 上下内边距（默认 30 + 56）。
 * 窄屏不锁定高度，保持页面自然滚动。
 */
@media (min-width: 881px) {
  .kg-page {
    display: flex;
    flex-direction: column;
    height: calc(100vh - 146px);
    height: calc(100dvh - 146px);
    min-height: 520px;
  }
  .kg-page > .page-head {
    flex: none;
    margin-bottom: 12px;
  }
  .kg-page > .corpus-status {
    flex: none;
  }
  .kg-page > .kg-tabs {
    flex: none;
    margin-bottom: 10px;
  }
  .kg-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding-right: 6px;
    padding-bottom: 8px;
  }
}
@media (min-width: 881px) and (max-width: 1100px) {
  /* .main 内边距变成 26 + 48 */
  .kg-page {
    height: calc(100vh - 134px);
    height: calc(100dvh - 134px);
  }
}
.world-groups {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: var(--gap);
  margin-bottom: var(--gap);
}
.world-group {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
}
.world-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.world-item {
  padding: 5px 0;
  border-top: 1px dashed var(--border);
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.world-item:first-of-type { border-top: 0; }
.world-name { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.timeline-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: var(--gap) 0 8px;
  padding-top: var(--gap);
  border-top: 1px solid var(--border);
}
.conflict-block {
  margin: 10px 0 var(--gap);
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
.conflict-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}
.conflict-list {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.conflict-list li {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
  border-top: 1px dashed var(--border);
}
.conflict-list li:first-child { border-top: 0; }

/* ============================================================
   2026-12-27 视觉升级：图谱数据页改为紧凑的只读分析台。
   头部导读 → 语料/范围状态卡 → 模块标签段 → 内容面板/KPI。
   不改任何读取、筛选、查询或只读语义。
   ============================================================ */
.kg-hero {
  flex: none;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 12px;
}
.kg-hero-copy { min-width: 0; }
.kg-hero .eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--accent-ink);
  font-size: var(--fs-2xs);
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: .13em;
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
.kg-hero-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 3px;
}
.kg-hero-mark {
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
.kg-hero h1 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-display);
  font-size: var(--fs-5xl);
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -.02em;
}
.kg-hero-lead {
  max-width: 78ch;
  margin: 5px 0 0;
  color: var(--fg-muted);
  font-size: var(--fs-sm);
  line-height: 1.65;
}
.kg-hero-side {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 7px;
  padding-bottom: 3px;
}
.kg-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.45;
  white-space: nowrap;
  box-shadow: var(--shadow-sm);
}
.kg-chip strong { color: var(--fg); font-weight: 650; }
.kg-chip-dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--ok);
  box-shadow: 0 0 0 3px var(--ok-soft);
}

/* 语料摄取与本书范围：并排状态卡，颜色只作状态提示，异常仍保留原文与明细。 */
.kg-status-grid {
  flex: none;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 330px), 1fr));
  gap: 9px;
  margin-bottom: 12px;
}
.kg-status-grid .corpus-status {
  position: relative;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  min-height: 48px;
  margin: 0;
  padding: 9px 12px 9px 15px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 11px;
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.55;
  box-shadow: var(--shadow-sm);
}
.kg-status-grid .corpus-status::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--border-strong);
}
.kg-status-grid .corpus-status--ok {
  border-color: color-mix(in srgb, var(--ok) 24%, var(--border));
  background: linear-gradient(112deg, color-mix(in srgb, var(--ok-soft) 42%, var(--bg-elev)), var(--bg-elev) 62%);
  color: var(--fg);
}
.kg-status-grid .corpus-status--ok::before { background: var(--ok); }
.kg-status-grid .corpus-status--warn {
  border-color: color-mix(in srgb, var(--warn) 26%, var(--border));
  background: linear-gradient(112deg, color-mix(in srgb, var(--warn-soft) 44%, var(--bg-elev)), var(--bg-elev) 62%);
  color: var(--fg);
}
.kg-status-grid .corpus-status--warn::before { background: var(--warn); }
.kg-status-grid .corpus-status--error {
  border-color: color-mix(in srgb, var(--danger) 28%, var(--border));
  background: linear-gradient(112deg, color-mix(in srgb, var(--danger-soft) 44%, var(--bg-elev)), var(--bg-elev) 62%);
  color: var(--fg);
}
.kg-status-grid .corpus-status--error::before { background: var(--danger); }
.kg-status-grid .corpus-status__label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg-faint);
  font-size: 10px;
  font-weight: 700;
  line-height: 1.5;
  letter-spacing: .1em;
  text-transform: uppercase;
}
.kg-status-grid .corpus-status__label::before {
  content: "";
  width: 5px;
  height: 5px;
  flex: none;
  border-radius: 50%;
  background: var(--accent);
}
.kg-status-grid .corpus-status--ok .corpus-status__label::before { background: var(--ok); }
.kg-status-grid .corpus-status--warn .corpus-status__label::before { background: var(--warn); }
.kg-status-grid .corpus-status--error .corpus-status__label::before { background: var(--danger); }
.kg-status-grid .corpus-status__text {
  color: var(--fg);
  font-size: var(--fs-sm);
  font-weight: 650;
  line-height: 1.45;
}
.kg-status-grid .corpus-status__book {
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  font-weight: 600;
}
.kg-status-grid .corpus-status__err { color: var(--danger); line-height: 1.5; }
.kg-status-grid .corpus-status .hint {
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.5;
}
.kg-status-grid .corpus-status .tag {
  flex: none;
  padding: 1px 7px;
  border: 1px solid transparent;
  border-radius: var(--radius-full);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.55;
}
.kg-status-grid .scope-detail { width: 100%; margin-top: 0; }
.kg-status-grid .scope-detail summary,
.kg-status-grid .corpus-failures summary {
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  line-height: 1.5;
}

/* 模块切换：单行紧凑标签段，当前项用墨色实底形成明确焦点。 */
.kg-nav-panel {
  flex: none;
  margin-bottom: 12px;
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 13px;
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.kg-nav-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 7px;
  padding: 0 2px 7px;
  border-bottom: 1px solid var(--border);
}
.kg-nav-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg);
  font-size: var(--fs-xs);
  font-weight: 650;
  line-height: 1.4;
}
.kg-nav-label::before {
  content: "";
  width: 3px;
  height: 11px;
  flex: none;
  border-radius: 2px;
  background: var(--accent);
}
.kg-nav-meta {
  overflow: hidden;
  color: var(--fg-faint);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.5;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.kg-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 0;
}
.kg-tabs .tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px 5px 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 600;
  line-height: 1.5;
  box-shadow: none;
}
.kg-tabs .tab:hover {
  border-color: transparent;
  background: var(--bg-sunken);
  color: var(--fg);
}
.kg-tabs .tab.active {
  border-color: var(--ink);
  background: var(--ink);
  color: var(--bg-elev);
  box-shadow: 0 2px 6px -3px rgba(15, 15, 18, .5);
}
.tab-index {
  flex: none;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: .01em;
  opacity: .52;
}
.kg-tabs .tab.active .tab-index { color: var(--bg-elev); opacity: .68; }

/* 内容面板与内部 KPI / 空态 / 列表的紧凑层级。 */
.kg-body { display: flex; flex-direction: column; gap: 12px; }
.kg-body > .card {
  position: relative;
  flex: none;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: 14px;
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.kg-body > .card::before {
  content: "";
  position: absolute;
  inset: 0 18px auto 18px;
  height: 2px;
  border-radius: 0 0 2px 2px;
  background: linear-gradient(90deg, var(--accent), transparent 68%);
  opacity: .55;
  pointer-events: none;
}
.kg-body .card-title {
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-start;
  gap: 6px 8px;
  margin-bottom: 9px;
  color: var(--fg);
  font-family: var(--font-sans);
  font-weight: 650;
  line-height: 1.4;
  letter-spacing: -.005em;
}
.kg-body > .card > .card-title {
  margin: 0 0 12px;
  font-size: var(--fs-lg);
  letter-spacing: -.01em;
}
.kg-body .card-title .hint {
  color: var(--fg-faint);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 400;
  line-height: 1.5;
}
.kg-body .card-title > .btn {
  min-height: 30px;
  margin-left: auto;
  padding: 4px 10px;
  border-radius: 7px;
  font-size: var(--fs-2xs);
}
.kg-body .card-title > .field + .btn {
  /* 筛选下拉已用 margin-left:auto 推到右侧，按钮紧跟其后，不再各占一个 auto 间距。 */
  margin-left: 0;
}
.kg-toolbar {
  gap: 8px;
  align-items: flex-end;
  padding: 10px 11px;
  border: 1px solid var(--border);
  border-radius: 11px;
  background: color-mix(in srgb, var(--bg-sunken) 46%, var(--bg-elev));
}
.kg-toolbar .field label {
  color: var(--fg-muted);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.45;
}
.kg-toolbar .field .input { min-height: 35px; }
.kg-toolbar > .btn { min-height: 35px; padding: 6px 13px; }

.kg-kpi-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}
.kg-kpi {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding: 9px 11px 8px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg) 55%, var(--bg-elev));
}
.kg-kpi-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.35;
}
.kg-kpi-label i {
  width: 5px;
  height: 5px;
  flex: none;
  border-radius: 50%;
}
.kg-kpi-label i.tone-accent { background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.kg-kpi-label i.tone-info { background: var(--info); box-shadow: 0 0 0 3px var(--info-soft); }
.kg-kpi-label i.tone-warn { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
.kg-kpi-label i.tone-ok { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
.kg-kpi strong {
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--fs-2xl);
  font-weight: 650;
  line-height: 1.05;
  letter-spacing: -.02em;
  font-variant-numeric: tabular-nums;
}
.kg-body .empty {
  margin: 6px 0;
  padding: 19px 12px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg-sunken) 40%, transparent);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.65;
}
.kg-body .empty .spinner { margin-right: 6px; }
.kg-body .list-item {
  gap: 8px;
  padding: 9px 9px;
  font-size: var(--fs-sm);
  line-height: 1.6;
}
.kg-body .list-item.clickable:hover {
  background: color-mix(in srgb, var(--bg-sunken) 54%, transparent);
}
.kg-body .tag {
  padding: 1px 7px;
  border: 1px solid transparent;
  border-radius: var(--radius-full);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.6;
}
.kg-body .notice {
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.kg-body .promptbox {
  margin: 0;
  padding: 11px 12px;
  border-radius: 10px;
  font-size: var(--fs-2xs);
  line-height: 1.7;
}
.kg-body .grid-2 { gap: 14px; }

@media (max-width: 880px) {
  .kg-hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 9px;
    margin-bottom: 11px;
  }
  .kg-hero h1 { font-size: var(--fs-4xl); }
  .kg-hero-side { justify-content: flex-start; padding-bottom: 0; }
  .kg-status-grid { grid-template-columns: 1fr; }
  .kg-nav-panel { padding: 8px; }
  .kg-body > .card { padding: 13px 12px; }
  .kg-body > .card::before { inset: 0 12px auto 12px; }
  .kg-body > .card > .card-title { font-size: var(--fs-md); }
  .kg-kpi-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .kg-hero h1 { font-size: var(--fs-3xl); }
  .kg-hero-mark { width: 32px; height: 32px; border-radius: 9px; }
  .kg-hero-lead { font-size: var(--fs-xs); line-height: 1.65; }
  .kg-nav-head { margin-bottom: 6px; padding-bottom: 6px; }
  .kg-nav-meta { display: none; }
  .kg-tabs {
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 2px;
    scrollbar-width: thin;
    -webkit-overflow-scrolling: touch;
  }
  .kg-tabs .tab { flex: none; padding: 6px 9px 6px 7px; }
  .kg-toolbar { padding: 9px; }
  .kg-toolbar .field { flex: 1 1 105px; }
  .kg-kpi-row { gap: 6px; }
  .kg-kpi { padding: 7px 9px; }
  .kg-kpi strong { font-size: var(--fs-xl); }
}
</style>
