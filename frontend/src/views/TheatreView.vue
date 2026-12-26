<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, ref, watch} from "vue";
import {useRoute, useRouter} from "vue-router";
import {ArrowRight, Check, ChevronLeft, CirclePlus, Feather, GitBranch, History, LoaderCircle, LockKeyhole, Play, Search, X} from "@lucide/vue";
import {api} from "@/api/client";
import type {CastMember, CheckOptions, CheckPreview, CheckPreviewRequest, Lobby, Performance, PlayCheckpoint, PlayDifficulty, PlaySession, TheatreCard, TheatreInput} from "@/api/theatre";
import {groupCards, profileLabels} from "@/utils/theatre";
import {errorText} from "@/utils/errors";
import TheatreExcerpt from "@/components/TheatreExcerpt.vue";
import TheatreMemory from "@/components/TheatreMemory.vue";
import ProjectNav from "@/components/ProjectNav.vue";
import {matchingCard, memoryKinds} from "@/utils/theatreMemory";
import {characterSheet, stateCount, stateGroups, stateText} from "@/utils/worldState";
import StatPanel from "@/components/play/StatPanel.vue";
import ItemGrid from "@/components/play/ItemGrid.vue";
import PlaceMap from "@/components/play/PlaceMap.vue";
import {branchTree, flattenTree, treeDepth} from "@/utils/playBranch";
import {characterSeal, sceneBackdrop} from "@/utils/proceduralArt";
import TabletopStage from "@/components/play/modes/TabletopStage.vue";
import TabletopCheckOptions from "@/components/play/modes/TabletopCheckOptions.vue";
import TavernSalon from "@/components/play/modes/TavernSalon.vue";
import TavernRelations from "@/components/play/modes/TavernRelations.vue";
import SimulationConsole from "@/components/play/modes/SimulationConsole.vue";
import {adventureChoiceDetails} from "@/utils/playAdventure";
import {buildTabletopDeclare, buildTabletopPreviewBody, tabletopCheckView} from "@/utils/playTabletop";
import {TAVERN_SOCIAL_MOVES, tavernMeta, tavernRelations, type TavernSocialMove} from "@/utils/playTavern";
import {simulationView} from "@/utils/playSimulation";
import {
  PLAYER_MODES, changedItemTarget, difficultyLabel, formatStateValue, modeLabel, modeWarning,
  normalizeDifficulty, normalizeMode, roundProgress, turnLedger,
  type PlayMode,
} from "@/utils/playStage";
import {cssBackdrop, formatPercent, formatSigned, riskLabel} from "@/utils/playVisual";
import {reachablePlaces} from "@/utils/playMap";

const route = useRoute();
const router = useRouter();
const pid = Number(route.params.id);
// 从分区首页（`/play/:sid`）进来时，这一局的真实排演由 `GET /play/sessions/{sid}` 给出。
// 没有 sid（旧的 `/play` 直链）时行为与改造前完全一致。
const sessionId = Number(route.params.sid);
const hasSession = Number.isFinite(sessionId) && sessionId > 0;
const room = ref<Lobby>();
const current = ref<Performance>();
const session = ref<PlaySession | null>(null);
const sessionError = ref("");
const bindingError = ref("");
const checkpoints = ref<PlayCheckpoint[]>([]);
const checkpointBusy = ref(false);
const cast = ref<CastMember[]>([]);
const chapter = ref(1);
const place = ref("");
const conflict = ref("");
const mode = ref<PlayMode>("scene");
const difficulty = ref<PlayDifficulty>("default");
const modeDescriptions: Record<string,string> = {
  scene:"作者可旁观，所有角色轮流行动。",
  tavern:"你持续扮演一个角色，专注对话与关系变化。",
  adventure:"你持续扮演一个角色，每回合获得三种可选行动。",
  tabletop:"你持续扮演一个角色，行动会经过一次公开检定。",
  simulation:"旁观一个六时段的局面，角色自主行动并消耗资源。",
};
const modeLabels: Record<string,string> = {
  scene:"角色剧场", tavern:"酒馆", adventure:"文字冒险", tabletop:"跑团", simulation:"模拟经营",
};
const difficultyDescriptions: Record<PlayDifficulty,string> = {
  default:"按规则默认的检定难度。",
  light:"检定更宽松，适合偏叙事的跑团。",
  hard:"检定更严苛，行动代价更重。",
  brutal:"最严苛的检定，容错最低。",
};
const difficultyOptions = [
  { value: "default", label: "标准", detail: "按规则默认" },
  { value: "light", label: "轻松", detail: "检定更宽松" },
  { value: "hard", label: "困难", detail: "检定更严苛" },
  { value: "brutal", label: "残酷", detail: "容错最低" },
] as const;
const modeOptions = [
  { value: "scene", label: "场景", detail: "让角色自己把一幕戏演出来", glyph: "✦" },
  { value: "tavern", label: "酒馆", detail: "只谈眼前这句话和关系变化", glyph: "☽" },
  { value: "adventure", label: "冒险", detail: "每回合给你三条可走的路", glyph: "↗" },
  { value: "tabletop", label: "跑团", detail: "行动经过公开检定与代价", glyph: "◇" },
  { value: "simulation", label: "模拟", detail: "让六个时段推动资源和局势", glyph: "◒" },
] as const;
const search = ref("");
const event = ref("");
const player = ref("");
const action = ref("");
const speech = ref("");
const leave = ref(false);
const busy = ref("");
const error = ref("");
const playing = ref(false);
const immersive = ref(false);
const placeHint = ref("");
const modal = ref<HTMLDialogElement>();
const excerptOpen = ref(false);
const sheet = ref<"history"|"excerpt"|"cast"|"compare"|"pair"|"memory">("history");
const memorySource = ref<Performance>();
const keep = ref<string[]>([]);
const planKeep = ref<string[]>([]);
const plansFirst = ref(false);
const chosenPlans = computed(()=>current.value?.scene.plans ||
  memorySource.value?.plans?.filter(p=>planKeep.value.includes(p.id)) || []);
const planWarnings = computed(()=>chosenPlans.value.flatMap(p=>
  !matchingCard(p,members.value) ? [p.owner+" 的原卡缺席或已变更，请恢复选角或取消计划。"] :
  chapter.value>p.horizon ? [p.owner+" 的计划最迟在第 "+p.horizon+" 章行动，请调整章节或取消计划。"] : []));
const continuing = computed(()=>memorySource.value && (keep.value.length>0 || planKeep.value.length>0));
const retained = computed(()=>current.value?.scene.retained ||
  memorySource.value?.recollections?.filter(m=>keep.value.includes(m.id)) || []);
const dormant = computed(()=>retained.value.filter(m=>!matchingCard(m,members.value)).length);
const alternative = ref<Performance>();
const panel = ref<HTMLElement>();
const rolesEl = ref<HTMLElement>();
const actionInput = ref<HTMLInputElement>();
const eventInput = ref<HTMLInputElement>();
const focus = ref("");
const filter = ref("");
const running = ref(false);
let retry: {signature:string; id:string} | undefined;
let planRetry: typeof retry;
function requestId(){
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("");
}

const sealed = computed(()=>session.value?.status === "sealed");
/** 当前正在生效的模式：已有排演时以这一场的冻结模式为准，开场时用下拉选择。 */
const activeMode = computed<PlayMode>(()=>normalizeMode(
  current.value?.scene.mode || current.value?.summary.mode || mode.value));
/** 开演后角色锁定：玩家模式必须持续同一人；模拟模式必须旁观；场景模式可自由切换。 */
const lockedPlayer = computed<string|null>(()=>{
  const round = current.value;
  if (!round) return null;
  const m = activeMode.value;
  if (m === "simulation") return "";
  if (PLAYER_MODES.includes(m)) {
    const first = round.rounds[0]?.player || "";
    const latest = round.rounds.at(-1)?.player || "";
    // 没有可考的第一回扮演者时（异常旧数据）不锁死，至少让作者能重新选人；
    // 正常数据里后端一定为玩家模式写下 player，这里会锁定到那个人。
    return first || latest || null;
  }
  return null;
});
const rolesLocked = computed(()=>lockedPlayer.value !== null);

// —— 头图：真实场景底图（sceneBackdrop 的 webp / 内联 SVG 统一转 CSS 安全值）——
const heroSeed = computed(()=>{
  const scene = current.value?.scene;
  return (scene?.place || place.value || room.value?.title || "文游").trim();
});
const heroBackdrop = computed(()=>cssBackdrop(sceneBackdrop(heroSeed.value, activeMode.value)));
/** 说话人印章 / 名签：characterSeal 按姓名确定性生成（同人同印）。 */
function sealSvg(name: string): string {
  return characterSeal(name || "无名");
}

function applyTemplate(template: typeof openingTemplates[number]) {
  mode.value = template.mode;
  place.value = template.place;
  conflict.value = template.conflict;
}
const activeTemplate = computed(()=>openingTemplates.find(t=>
  t.mode===mode.value && t.place===place.value && t.conflict===conflict.value)?.key || "");
function pickMode(value: PlayMode) {
  mode.value = value;
  if (value !== "tabletop") difficulty.value = "default";
}

let disposed = false;
onUnmounted(()=>{disposed=true; running.value=false; playing.value=false; clearPreview();});

const groups = computed(()=>groupCards(room.value?.cards || []));
const visible = computed(()=>groups.value.filter(g=>g[0].name.toLowerCase().includes(search.value.trim().toLowerCase())));
const last = computed(()=>current.value?.rounds.at(-1));
const roundNumber = computed(()=>current.value?.rounds.length || 0);
const engineStatus = computed(()=>
  !current.value ? "待启动"
    : sealed.value ? "本局已封存"
    : last.value?.end ? "本场落幕"
    : simulationEnded.value ? "六时段已走完"
    : playing.value ? "世界引擎运行中"
    : "等待行动");
const engineTone = computed(()=>playing.value ? "running" : sealed.value || last.value?.end || simulationEnded.value ? "sealed" : current.value ? "ready" : "idle");
const cardCount = computed(()=>room.value?.cards.length || 0);
const stateHint = computed(()=>last.value?.state || (current.value ? "角色、场景和规则已锁定，下一次行动将由世界引擎裁决。" : "先准备一组卡片，世界引擎会在开场时建立可恢复的运行状态。"));
const inventory = computed(()=>room.value?.card_inventory || []);
const roundAnnouncement = computed(()=>{
  if (busy.value) return busy.value;
  if (last.value) return "第 " + roundNumber.value + " 回：" + (last.value.hook || last.value.consequence || "");
  return "";
});
const openingTemplates = [
  {key:"pressure", label:"限时抉择", mode:"adventure" as const, place:"暴雨中的边境车站", conflict:"最后一班车即将离站，桌上的信只能交给一个人。两个人都知道，错过今晚就再也没有机会。"},
  {key:"secret", label:"秘密交锋", mode:"tavern" as const, place:"打烊前的旧酒馆", conflict:"一件失而复得的物品回到桌上。它证明在场的人里，有人一直隐瞒着真相。"},
  {key:"resource", label:"资源危机", mode:"simulation" as const, place:"断粮后的临时营地", conflict:"补给只够撑过一个时段。每个人都有自己的优先级，但公开资源只能投向一个方向。"},
  {key:"check", label:"风险行动", mode:"tabletop" as const, place:"封锁线外的旧档案室", conflict:"门锁会在下一次巡逻前失效。有人必须进去取回证据，也有人认为那是陷阱。"},
];
const members = computed(()=>current.value?.scene.cast || cast.value);
const absent = computed(()=>new Set(current.value?.rounds.flatMap(r=>r.moves.filter(m=>m.leave).map(m=>m.name))));
const present = computed(()=>members.value.filter(c=>!absent.value.has(c.name)));
const branches = computed(()=>room.value?.history.filter(r=>r.parent_id===current.value?.summary.id) || []);
const siblings = computed(()=>room.value?.history.filter(r=>r.parent_id && r.parent_id===current.value?.summary.parent_id && r.id!==last.value?.id) || []);
const filteredHistory = computed(()=>room.value?.history.filter(r=>(r.place+r.hook).includes(filter.value.trim())));
// —— B8：状态面板读**后端**投影（`world_state.objects`），前端不自己折叠 ——
// 折叠（后写覆盖前写）只存在于 `play_world.aggregate()`；这里只分组 + 渲染。
const worldState = computed(()=>current.value?.world_state);
const worldGroups = computed(()=>stateGroups(worldState.value));
const worldCount = computed(()=>stateCount(worldState.value));
const characterStates = computed(()=>members.value.map(member=>{
  const item = worldGroups.value.character.find(entry=>entry.target===member.name);
  return {
    name: member.name,
    status: absent.value.has(member.name) ? "已离场" : "在场",
    text: item ? formatStateValue(item.after) : "",
    sheet: item ? characterSheet(item) : {attributes:{}, skills:{}},
  };
}));
/** 只有真的带结构化数值（attributes / skills 非空）的角色才渲染 StatPanel /「数值」卡。 */
const statCharacters = computed(()=>characterStates.value.filter(item=>
  Object.keys(item.sheet.attributes).length > 0 || Object.keys(item.sheet.skills).length > 0));
// —— upgrade3 模式体验：四种专属玩法的只读视图（真实数据优先，旧数据有明确的降级口径）——
/** 跑团检定台：只读 round.check / round.check_detail；旧回合没有明细也不补算。 */
const checkView = computed(()=>tabletopCheckView(last.value));
/** 跑团角色读数：只给世界状态里真的有结构化属性/技能的在场角色，不补默认值。 */
const tabletopReadouts = computed(()=>characterStates.value
  .filter(item=>!absent.value.has(item.name)
    && (Object.keys(item.sheet.attributes).length > 0 || Object.keys(item.sheet.skills).length > 0))
  .map(item=>({name:item.name, attributes:item.sheet.attributes, skills:item.sheet.skills})));
/** 酒馆：公开关系（objects + accepted ledger）与私下风向（仅作者证据）。 */
const tavernView = computed(()=>tavernRelations(worldState.value, last.value));
const tavernMood = computed(()=>tavernMeta(last.value));
/** 模拟：六时段时钟 + 资源仪表 + 趋势 + 每段记录。 */
const simView = computed(()=>simulationView(current.value?.rounds || [], worldState.value));
/** 模拟的第六时段（或旧记录推到的末段）结束：不再提供推进按钮。 */
const simulationEnded = computed(()=>activeMode.value === "simulation" && !!current.value && simView.value.ended);
const simulationEnding = computed(()=>{
  if (!simulationEnded.value || !last.value) return null;
  const period = simView.value.period;
  const total = simView.value.totalPeriods;
  const reason = String(last.value.reason || "").trim();
  if (!simView.value.authoritative) {
    return {
      title: `旧记录按回合顺序排到第 ${period} / ${total} 段`,
      note: `旧记录按回合顺序到达末段${reason ? " · " + reason : ""}；旧记录没有保存引擎时段标记，时段序号由回合先后推导。`,
    };
  }
  return {
    title: `第 ${period} / ${total} 时段已结束`,
    note: reason ? `本场落幕 · ${reason}` : "六个时段已走完，本轮模拟结束。",
  };
});
/** 冒险：仅当 choice_details 与 choices 恰好同长 3 且三条都合法时消费，否则为 null。 */
const adventureDetails = computed(()=>adventureChoiceDetails(last.value?.choices, last.value?.choice_details));
function adventureAt(index:number){
  return adventureDetails.value?.[index] ?? null;
}
// —— B16：地图（无 `places` 时整段不渲染）——
// —— upgrade2（UC5 / UA9）：回合进度来自后端 `round.progress`（老回合没有 → 不渲染）——
const lastProgress = computed(()=>last.value?.progress || []);
const progressView = computed(()=>roundProgress(lastProgress.value));
// —— upgrade3：状态变化优先读引擎账本（world_state.ledger），旧数据才退回 round.changes ——
const ledgerView = computed(()=>turnLedger(worldState.value, last.value));
const highlightItemTarget = computed(()=>changedItemTarget(ledgerView.value));
/** 可选检定明细：只展示后端真的给了的字段（含可选 breakdown），缺省不显示、不补算。 */
const checkDetailRows = computed(()=>{
  const detail = last.value?.check_detail;
  if (!detail) return [];
  const breakdown = (detail.breakdown && typeof detail.breakdown === "object") ? detail.breakdown : {};
  const rows: {key:string; label:string; value:string}[] = [];
  const add = (key:string, label:string, value:unknown)=>{
    if (value === undefined || value === null || value === "") return;
    rows.push({key, label, value:String(value)});
  };
  if (typeof detail.modifier === "number") add("modifier", "修正", formatSigned(detail.modifier));
  if (typeof detail.attribute === "string") add("attribute", "属性", detail.attribute);
  if (typeof detail.skill === "string") add("skill", "技能", detail.skill);
  if (typeof breakdown.attr_mod === "number" && breakdown.attr_mod !== 0) add("attr_mod", "属性修正", formatSigned(breakdown.attr_mod));
  if (typeof breakdown.skill_mod === "number" && breakdown.skill_mod !== 0) add("skill_mod", "技能修正", formatSigned(breakdown.skill_mod));
  const total = typeof detail.total === "number" ? detail.total : breakdown.total;
  if (typeof total === "number") add("total", "总值", total);
  const dcSource = detail.dc_source ?? breakdown.dc_source;
  if (typeof dcSource === "string" && dcSource) add("dc_source", "难度来源", dcSource);
  const rulesSource = detail.rules_source ?? breakdown.rules_source;
  if (typeof rulesSource === "string" && rulesSource) add("rules_source", "规则来源", rulesSource);
  return rows;
});
// —— upgrade2（UC2）：物品栏来自 `world_state.objects.item/.resource` ——
const inventoryItems = computed(()=>{
  const objects = (worldState.value?.objects || {}) as Record<string, Record<string, any>>;
  const pick = (kind:string)=>{
    return Object.entries(objects[kind] || {}).map(([target, entry]: [string, any])=>{
      const after = entry?.after;
      const data = after && typeof after === "object" ? after : {};
      const qty = typeof data.qty === "number" ? data.qty : null;
      return {
        kind,
        name: String(target || data.name || ""),
        qty,
        unit: String(data.unit || "件"),
        owner: data.owner ? String(data.owner) : undefined,
        depleted: entry?.depleted === true || data.depleted === true,
        mixed: data.mixed === true || entry?.mixed === true || qty === null,
      };
    });
  };
  return [...pick("item"), ...pick("resource")];
});
const places = computed(()=>worldState.value?.places || null);
const reachable = computed(()=>{
  // 与后端一致：declared 只认当前节点的 node?.neighbors?.length（过滤不存在节点），
  // 空就空，不再兜底全联通；只有 adjacency === "fallback_fully_connected" 才返回其余所有节点。
  return reachablePlaces(places.value);
});
const recentMoves = computed(()=>(places.value?.moves || []).slice(-3).reverse());
const choiceLetter = (index: number)=>String.fromCharCode(65 + Math.max(0, index));
function focusActionInput(){
  void nextTick(()=>{ actionInput.value?.focus(); });
}
function goTo(name:string){
  if (sealed.value) {
    placeHint.value = "本局已封存，只读回看，不能再移动。";
    return;
  }
  if (busy.value) return;
  if (last.value?.end) {
    placeHint.value = "本场已落幕：回看或从上一回另演才能继续行动。";
    return;
  }
  if (!player.value) {
    if (activeMode.value === "simulation") {
      placeHint.value = "模拟模式只能旁观：请把地点变化写进「改变局势」，不能以角色身份预填行动。";
      void nextTick(()=>{
        rolesEl.value?.scrollIntoView?.({block:"center"});
        eventInput.value?.focus();
      });
      return;
    }
    placeHint.value = "请先在「我来扮演」里选一位你要扮演的角色（或先决定旁观时改变局势），再把「去"+name+"」填进行动。";
    void nextTick(()=>{
      rolesEl.value?.scrollIntoView?.({block:"center"});
      const target = rolesEl.value?.querySelector<HTMLButtonElement>('button[aria-pressed="false"]:not([disabled])')
        || rolesEl.value?.querySelector<HTMLButtonElement>("button:not([disabled])");
      target?.focus();
    });
    return;
  }
  placeHint.value = "已把「去"+name+"」预填进行动，确认后再点演下一回。";
  action.value = "去" + name;
  focusActionInput();
}
function pickChoice(choice:string){
  if (busy.value || sealed.value || !player.value) return;
  action.value = choice;
  placeHint.value = "";
  focusActionInput();
}
/** 酒馆社交快捷键：只把招法的行动/台词填进输入框（不直接发送），焦点交给行动输入。 */
function applyTavernShortcut(move: TavernSocialMove){
  if (busy.value || sealed.value || !player.value) return;
  action.value = move.action;
  speech.value = move.speech;
  placeHint.value = "";
  focusActionInput();
}
// —— B18：一键送入正文 ——
function sendToWriting(roundId:number){
  void router.push({name:"workspace", params:{id:pid},
    query:{theatre_round:String(roundId)}});
}
// —— B7：分支树（≥3 层可读、节点可跳转）——
const branchNodes = computed(()=>flattenTree(branchTree(room.value?.history)));
const branchDepth = computed(()=>treeDepth(branchTree(room.value?.history)));

// —— 存档点：只有从分区首页进来、绑定了 session 才可用 ——
function applySession(next: PlaySession | null | undefined): void {
  if (!next) return;
  session.value = next;
  if (next.mode) mode.value = normalizeMode(next.mode);
  checkpoints.value = Array.isArray(next.checkpoints) ? next.checkpoints : [];
}
function rememberSummary(perf: Performance): void {
  const summary = perf?.summary;
  if (!room.value || !summary) return;
  if (!room.value.history.some(r=>r.id===summary.id)) {
    room.value.history = [summary, ...room.value.history];
  }
}
/** 载入已有排演时，恢复「你扮演谁」：玩家模式必须沿用第一回的人；模拟模式只能旁观。 */
function restorePlayer(perf: Performance): void {
  const m = normalizeMode(perf.scene.mode || perf.summary.mode);
  const rounds = perf.rounds || [];
  if (m === "simulation") { player.value = ""; return; }
  if (PLAYER_MODES.includes(m)) {
    player.value = rounds[0]?.player || rounds.at(-1)?.player || "";
    return;
  }
  player.value = rounds.at(-1)?.player || "";
}
function applyDifficulty(perf: Performance | undefined): void {
  difficulty.value = normalizeDifficulty(perf?.scene.difficulty);
}
async function loadCheckpoints(): Promise<void> {
  if (!hasSession) return;
  try {
    const detail = await api.playSession(pid, sessionId);
    applySession(detail.session);
  } catch (err) {
    // 不静默吞 404：读不到存档点要让作者看见原因。
    error.value = "读取存档点失败：" + errorText(err);
  }
}
async function markCheckpoint(turnId:number):Promise<void>{
  if (!hasSession || sealed.value || checkpointBusy.value || busy.value) return;
  checkpointBusy.value = true;
  try {
    // 存档点标签用「第 N 回」（summary.number），不能把数据库 turn_id 当回合数。
    const number = current.value?.summary.number ?? roundNumber.value;
    const label = "第 " + (Number.isFinite(number) && number > 0 ? number : 1) + " 回";
    const result = await api.addPlayCheckpoint(pid, sessionId, turnId, label);
    applySession(result.session);
  } catch (err) {
    error.value = "存档点保存失败：" + errorText(err);
  } finally {
    checkpointBusy.value = false;
  }
}
async function bindRoot(rootId: number): Promise<void> {
  if (!hasSession) return;
  if (session.value?.root_id === rootId) { bindingError.value = ""; return; }
  try {
    const result = await api.bindPlaySession(pid, sessionId, rootId);
    if (result?.session) applySession(result.session);
    bindingError.value = "";
  } catch (err) {
    // 绑定失败不打断排演（本回已生成并可见），但必须给可见告警，不能静默吞。
    bindingError.value = "本局未能绑定到这场排演：" + errorText(err) + "。本回已保留，可稍后重试绑定。";
  }
}
async function retryBind():Promise<void>{
  if (!hasSession || !current.value || busy.value) return;
  bindingError.value = "";
  await bindRoot(current.value.summary.root);
}

const warning = computed(()=>{
  const name = player.value;
  if (!current.value) {
    // 模式/扮演的前置约束优先提示：切到冒险/跑团/酒馆却没选扮演者时，作者应立刻看到原因。
    const modeMsg = modeWarning({mode: mode.value, player: name, castNames: cast.value.map(c=>c.name)});
    if (cast.value.length<2) return modeMsg ? "请选 2 至 4 位人物；" + modeMsg : "请选 2 至 4 位人物";
    if (modeMsg) return modeMsg;
    if (!Number.isInteger(chapter.value) || chapter.value<1 || chapter.value>9999) return "请填写有效章号";
    if (continuing.value && chapter.value<memorySource.value!.scene.chapter) return "不能把经历带回更早的章节";
    if (planWarnings.value.length) return planWarnings.value[0];
    const late = cast.value.find(c=>c.debut>chapter.value);
    if (late) return late.name+" 从第 "+late.debut+" 章出场";
    if (!place.value.trim() || !conflict.value.trim()) return "请写下地点和开场冲突";
    if (name && !action.value.trim()) return "请写下你的行动";
    return "";
  }
  const modeMsg = modeWarning({
    mode: activeMode.value, player: name, castNames: present.value.map(c=>c.name),
    started: true, firstPlayer: current.value.rounds[0]?.player ?? current.value.rounds.at(-1)?.player ?? null,
  });
  if (modeMsg) return modeMsg;
  if (name && !action.value.trim()) return "请写下你的行动";
  return "";
});

// —— upgrade2 / U-C / UC7：tabletop 检定预告（只读 POST preview-check，带防抖与防竞态）——
const PREVIEW_DEBOUNCE_MS = 80;
const preview = ref<CheckPreview | null>(null);
const previewState = ref<"idle"|"loading"|"ready"|"error">("idle");
const previewError = ref("");
let previewTimer: ReturnType<typeof setTimeout> | undefined;
let previewSeq = 0;
const showPreview = computed(()=>
  !!current.value && !last.value?.end && !sealed.value && activeMode.value === "tabletop" && !!player.value);
// —— upgrade3：跑团检定声明（属性 / 技能 select）与 check-options 加载 ——
// 旧 mock / 旧后端没有 `api.checkOptions` 时：不发请求、只保留「按规则默认」，不阻塞提交。
const checkOptions = ref<CheckOptions | null>(null);
const checkOptionsState = ref<"idle"|"loading"|"ready"|"error"|"unavailable">("idle");
const checkOptionsError = ref("");
const declareAttribute = ref("");
const declareSkill = ref("");
let checkOptionsSeq = 0;
onUnmounted(()=>{checkOptionsSeq += 1;});

// 换回合 / 换扮演者 / 换模式 → 清掉显式声明（默认仍是「按规则默认」）。
watch(
  [()=>last.value?.id, ()=>player.value, ()=>activeMode.value],
  ()=>{ declareAttribute.value=""; declareSkill.value=""; },
);

async function loadCheckOptions(): Promise<void> {
  const seq = ++checkOptionsSeq;
  checkOptionsError.value = "";
  if (!showPreview.value || activeMode.value !== "tabletop" || !current.value || !player.value) {
    checkOptions.value = null;
    checkOptionsState.value = "idle";
    return;
  }
  const roundId = last.value?.id;
  const actor = player.value;
  if (!roundId || !actor) {
    checkOptions.value = null;
    checkOptionsState.value = "idle";
    return;
  }
  checkOptions.value = null;
  const fetcher = (api as Partial<typeof api>).checkOptions;
  if (typeof fetcher !== "function") {
    // 旧 mock / 旧后端：只给「按规则默认」，并说明原因。
    declareAttribute.value = "";
    declareSkill.value = "";
    checkOptionsState.value = "unavailable";
    return;
  }
  checkOptionsState.value = "loading";
  try {
    const result = await fetcher(pid, roundId, actor);
    if (disposed || seq !== checkOptionsSeq || !showPreview.value
      || activeMode.value !== "tabletop" || player.value !== actor || last.value?.id !== roundId) return;
    if (!result || typeof result !== "object"
      || !Array.isArray(result.attributes) || !Array.isArray(result.skills)) {
      throw new Error("检定选项数据不完整");
    }
    checkOptions.value = result;
    checkOptionsState.value = "ready";
    if (declareAttribute.value && !result.attributes.some(item=>item?.name===declareAttribute.value)) {
      declareAttribute.value = "";
    }
    if (declareSkill.value && !result.skills.some(item=>item?.name===declareSkill.value)) {
      declareSkill.value = "";
    }
  } catch (err) {
    if (disposed || seq !== checkOptionsSeq) return;
    declareAttribute.value = "";
    declareSkill.value = "";
    checkOptions.value = null;
    checkOptionsError.value = errorText(err);
    checkOptionsState.value = "error";
  }
}
watch(
  [()=>last.value?.id, ()=>player.value, ()=>activeMode.value, showPreview],
  ()=>{ void loadCheckOptions(); },
);

function clearPreview(): void {
  if (previewTimer !== undefined) { clearTimeout(previewTimer); previewTimer = undefined; }
  previewSeq += 1;
  preview.value = null;
  previewError.value = "";
  previewState.value = "idle";
}
function schedulePreview(): void {
  clearPreview();
  if (!showPreview.value || busy.value) return;
  const roundId = last.value?.id;
  const actor = player.value;
  if (!roundId || !actor) return;
  const attribute = declareAttribute.value.trim();
  const skill = declareSkill.value.trim();
  const body: CheckPreviewRequest = buildTabletopPreviewBody(actor, attribute, skill);
  const fetcher = (api as Partial<typeof api>).previewCheck;
  const seq = previewSeq;
  previewState.value = "loading";
  previewTimer = setTimeout(async ()=>{
    previewTimer = undefined;
    if (disposed || seq !== previewSeq || !showPreview.value || player.value !== actor || last.value?.id !== roundId
      || declareAttribute.value.trim() !== attribute || declareSkill.value.trim() !== skill) return;
    if (typeof fetcher !== "function") {
      preview.value = null;
      previewError.value = "当前后端不支持检定预告";
      previewState.value = "error";
      return;
    }
    try {
      const result = await fetcher(pid, roundId, body);
      if (disposed || seq !== previewSeq) return;
      if (!result || typeof result.difficulty !== "number" || typeof result.need !== "number") {
        throw new Error("预告数据不完整");
      }
      preview.value = result;
      previewState.value = "ready";
    } catch (err) {
      if (disposed || seq !== previewSeq) return;
      preview.value = null;
      previewError.value = errorText(err);
      previewState.value = "error";
    }
  }, PREVIEW_DEBOUNCE_MS);
}
watch(
  [()=>last.value?.id, ()=>player.value, showPreview, ()=>busy.value, ()=>declareAttribute.value, ()=>declareSkill.value],
  ()=>{ schedulePreview(); },
);

function byName(name:string) {
  return cast.value.find(c=>c.name.toLowerCase()===name.toLowerCase());
}
function toggle(card:TheatreCard) {
  const old = byName(card.name);
  if (old) {
    cast.value = cast.value.filter(c=>c!==old);
    if (player.value===old.name) control("");
  } else if (cast.value.length<4) {
    cast.value.push({...card,goal:"",secret:"",boundary:""});
    focus.value=card.key;
  }
}
function switchSource(member:CastMember, e:Event) {
  const key=(e.target as HTMLSelectElement).value;
  const card=room.value!.cards.find(c=>c.key===key)!;
  if (player.value===member.name) player.value=card.name;
  Object.assign(member,card);
  focus.value=key;
}
function control(name:string) {
  if (sealed.value) return;
  if (rolesLocked.value && name !== lockedPlayer.value) return;
  player.value=name;
  action.value="";
  speech.value="";
  leave.value=false;
  placeHint.value="";
}
/** 清空本回输入（不经过角色锁，只用于载入/重开/回合结束）。 */
function clearMoves() {
  event.value="";
  player.value="";
  action.value="";
  speech.value="";
  leave.value=false;
  retry=undefined;
}
/** 清掉 URL/history 里的旧 theatreRound，刷新时不让旧回合复活。 */
function forgetSavedRound() {
  try {
    const state = {...(window.history.state || {})};
    delete state.theatreRound;
    window.history.replaceState(state, "");
  } catch { /* 无 history 环境（SSR/测试）忽略 */ }
}
function startOver(){
  if (hasSession && sealed.value) {
    // 封存局只读：另开一局要回分区新建 session，不能在只读局里原地重开。
    void router.push(`/projects/${pid}/play`);
    return;
  }
  memorySource.value=undefined;
  keep.value=[];
  planKeep.value=[];
  current.value=undefined;
  cast.value=[];
  place.value=conflict.value=error.value=search.value="";
  placeHint.value="";
  bindingError.value="";
  chapter.value=1;
  mode.value="scene";
  difficulty.value="default";
  declareAttribute.value="";
  declareSkill.value="";
  checkOptions.value=null;
  checkOptionsState.value="idle";
  checkOptionsError.value="";
  checkOptionsSeq += 1;
  clearPreview();
  clearMoves();
  forgetSavedRound();
  window.scrollTo(0,0);
}
function prepare(ids:string[], planIds:string[]) {
  modal.value?.close();
  if (current.value) {
    const source=current.value;
    startOver();
    memorySource.value=source;
    chapter.value=source.scene.chapter;
    // 转场沿用原场的模式与难度档（不能悄悄退回 scene / default 改变检定规则）。
    mode.value=normalizeMode(source.scene.mode || source.summary.mode);
    difficulty.value=normalizeDifficulty(source.scene.difficulty);
    cast.value=source.scene.cast.flatMap(c=>{
      const card=room.value!.cards.find(item=>item.key===c.key && item.name===c.name);
      return card ? [{...card,goal:"",secret:"",boundary:""}] : [];
    });
  }
  keep.value=ids;
  planKeep.value=planIds;
  sheet.value="history";
}
function showMemory(plans=false){
  plansFirst.value=plans;
  show("memory");
}
async function loadPlans(horizon:number, focus:string){
  const source=current.value?.summary.id;
  if(!source) return;
  await run("推演幕后计划",async()=>{
    const signature=JSON.stringify([source,horizon,focus]);
    if(planRetry?.signature!==signature) planRetry={signature,id:requestId()};
    const result=await api.theatrePlans(pid,{source,horizon,focus,request_id:planRetry.id});
    if(disposed || current.value?.summary.id!==source) return;
    if(result.source!==source) throw new Error("计划来自其他回合，已保留原有选择。");
    current.value.plans=result.plans;
    planRetry=undefined;
  });
}
function cancelContinuation(){
  current.value=memorySource.value;
  memorySource.value=undefined;
  keep.value=[];
  planKeep.value=[];
  window.history.replaceState({...window.history.state,theatreRound:current.value?.summary.id},"");
  clearMoves();
  restorePlayer(current.value!);
  error.value="";
  clearPreview();
}
function show(which:typeof sheet.value) {
  excerptOpen.value=which==="excerpt" || which==="pair";
  sheet.value=which;
  filter.value="";
  if (!modal.value?.open) modal.value?.showModal();
}
function compare(id:number) {
  return run("读取另一版",async()=>{
    const other=await api.performance(pid,id);
    if (!current.value?.summary.parent_id || current.value.summary.parent_id!==other.summary.parent_id) {
      throw new Error("这两个版本没有共同的上一回合。");
    }
    alternative.value=other;
    show("compare");
  });
}
function refreshCards(){
  return run("重新加载",async()=>{
    const data=await api.theatre(pid);
    room.value=data;
    const original=cast.value;
    cast.value=original.flatMap(c=>{
      const card=data.cards.find(item=>item.key===c.key && item.name===c.name);
      return card ? [{...c,...card}] : [];
    });
    if (!byName(player.value)) control("");
    if(original.length!==cast.value.length) error.value="部分卡已不可用，请重新选角。";
  });
}
async function run(label:string, task:()=>Promise<void>){
  if (busy.value) return;
  busy.value=label;
  error.value="";
  try { await task(); }
  catch(e) { error.value=errorText(e); }
  finally { busy.value=""; }
}
function applyInviteFromQuery(cards: TheatreCard[]): void {
  const actor = typeof route.query.actor === "string" ? route.query.actor : "";
  const source = typeof route.query.source === "string" ? route.query.source : "";
  const cardKey = typeof route.query.card === "string" ? route.query.card : "";
  if (!actor && !cardKey) return;
  const card = cards.find(c=>c.key===cardKey || (c.source===source && c.name===actor));
  if (card) {
    chapter.value=card.debut;
    toggle(card);
  } else error.value="邀请的卡未找到，请从名单重新选择。";
}
async function load() {
  sessionError.value="";
  bindingError.value="";
  placeHint.value="";
  clearPreview();
  await run("读取角色卡",async()=>{
    const data=await api.theatre(pid);
    room.value=data;
    if (hasSession) {
      // `/play/:sid` 以这一局的真实排演为准：先读 session；读不到/读失败绝不回落到 lobby.history[0]。
      let detail: Awaited<ReturnType<typeof api.playSession>>;
      try {
        detail = await api.playSession(pid, sessionId);
      } catch (err) {
        current.value=undefined;
        sessionError.value="读取这一局失败：" + errorText(err);
        return;
      }
      applySession(detail.session);
      current.value = detail.performance ?? undefined;
      if (current.value) {
        rememberSummary(current.value);
        clearMoves();
        restorePlayer(current.value);
        applyDifficulty(current.value);
        return;
      }
      // 这一局还没有排演：停在开场；邀入的卡仍可预选，但绝不回落到大厅历史。
      applyInviteFromQuery(data.cards || []);
      return;
    }
    const saved=window.history.state?.theatreRound;
    if (Number.isInteger(saved) && saved>0) {
      current.value=await api.performance(pid,saved);
      clearMoves();
      restorePlayer(current.value!);
      applyDifficulty(current.value);
    } else if (route.query.actor || route.query.card) {
      applyInviteFromQuery(data.cards || []);
    } else if (data.history.length) {
      current.value=await api.performance(pid,data.history[0].id);
      clearMoves();
      restorePlayer(current.value!);
      applyDifficulty(current.value);
    }
  });
}
onMounted(load);
async function more() {
  await run("读取往期",async()=>{
    const data=await api.theatre(pid, room.value!.before!);
    room.value!.history.push(...data.history);
    room.value!.before=data.before;
  });
}
async function open(id:number) {
  modal.value?.close();
  await run("翻阅排演",async()=>{
    const perf=await api.performance(pid,id);
    current.value=perf;
    memorySource.value=undefined;
    keep.value=[];
    planKeep.value=[];
    window.history.replaceState({...window.history.state,theatreRound:id},"");
    clearMoves();
    restorePlayer(perf);
    applyDifficulty(perf);
    placeHint.value="";
    await nextTick();
    panel.value?.scrollIntoView({block:"start"});
    panel.value?.focus?.({preventScroll:true});
  });
}
async function restage(){
  const scene=current.value!.scene;
  if(scene.previous){
    await run("读取前场",async()=>{
      const previous=await api.performance(pid,scene.previous!.id);
      const valid=new Set(previous.recollections?.map(m=>m.id));
      if(previous.summary.id!==scene.previous!.id || !scene.retained?.every(m=>valid.has(m.id))){
        throw new Error("前场记录与保留的记忆不一致，已保留当前排演。");
      }
      const original=scene.plans || [];
      if(original.some(p=>!matchingCard(p,scene.cast) || p.horizon<scene.chapter)){
        throw new Error("原计划与本场人物或章节不一致，已保留当前排演。");
      }
      const latest=previous.plans || [];
      memorySource.value={...previous,plans:[...latest,...original.filter(p=>!latest.some(n=>n.id===p.id))]};
      keep.value=scene.retained!.map(m=>m.id);
      planKeep.value=original.map(p=>p.id);
    });
    if(error.value) return;
  }
  const cards=room.value!.cards;
  const updated=scene.cast.map(c=>cards.find(item=>item.key===c.key && item.name===c.name));
  cast.value=scene.cast.flatMap((c,i)=>updated[i] ? [{...c,...updated[i]}] : []);
  chapter.value=scene.chapter;
  mode.value=normalizeMode(scene.mode || current.value?.summary.mode);
  difficulty.value=normalizeDifficulty(scene.difficulty);
  place.value=scene.place;
  conflict.value=scene.conflict;
  search.value="";
  clearMoves();
  clearPreview();
  placeHint.value="";
  forgetSavedRound();
  error.value=scene.cast.some((c,i)=>updated[i]?.version!==c.version)
    ? "部分人物卡已变更。已载入现有版本，缺失的人物需重选，请核对后再开演。" : "";
  current.value=undefined;
  window.scrollTo(0,0);
}
async function play(count=1) {
  if (busy.value || sealed.value || warning.value || last.value?.end || simulationEnded.value) return;
  running.value=count>1;
  playing.value=true;
  try {
    await run("排演中",async()=>{
      for (let i=0;i<count;i++) {
        if (disposed || (i && !running.value)) break;
        // 跑团：只有作者显式选了属性/技能才带 declare；默认不发送这个键。
        const declare = activeMode.value === "tabletop"
          ? buildTabletopDeclare(declareAttribute.value, declareSkill.value)
          : undefined;
        const body: Omit<TheatreInput,"request_id"> = {
          event:event.value.trim(),
          ...(current.value ? {parent_id:current.value.summary.id} : {opening:{
            chapter:chapter.value,place:place.value.trim(),conflict:conflict.value.trim(),mode:mode.value,
            difficulty:difficulty.value,
            ...(continuing.value ? {continuity:{
              source:memorySource.value!.summary.id, keep:[...keep.value],
              ...(planKeep.value.length ? {plan_ids:[...planKeep.value]} : {}),
            }} : {}),
            seats:cast.value.map(({key,version,goal,secret,boundary})=>({key,version,goal,secret,boundary})),
          }}),
          ...(player.value ? {player:player.value,move:{action:action.value.trim(),speech:speech.value.trim(),leave:leave.value}} : {}),
          ...(declare ? {declare} : {}),
        };
        const signature=JSON.stringify(body);
        if (signature!==retry?.signature) retry={signature,id:requestId()};
        busy.value=count>1 ? "连演 "+(i+1)+" / "+count : (current.value ? "世界引擎正在推演下一回" : "世界引擎正在开演");
        const result=await api.playRound(pid,{...body,request_id:retry.id});
        if (disposed) break;
        const role=player.value;
        current.value=result;
        if (hasSession) await bindRoot(result.summary.root);
        memorySource.value=undefined;
        keep.value=[];
        planKeep.value=[];
        window.history.replaceState({...window.history.state,theatreRound:result.summary.id},"");
        room.value!.history=[result.summary,...room.value!.history.filter(r=>r.id!==result.summary.id)];
        clearMoves();
        if (role && !absent.value.has(role)) control(role);
        await nextTick();
        panel.value?.scrollIntoView({block:"start"});
        panel.value?.focus?.({preventScroll:true});
        if (result.summary.end || simulationEnded.value) break;
      }
    });
  } finally {
    running.value=false;
    playing.value=false;
  }
}
const ideas=[
  ["两难","两个人都答应过要保守秘密，此刻却只有说出真相才能帮到对方。"],
  ["误会","桌上有一件刚刚失而复得的东西。每个人都认为是对方拿走了它。"],
  ["告别","最后一班车快开了。有些话再不说，就得等到明年。"],
];
</script>

<template>
<div class="theatre" :class="[{ immersive, 'is-sealed': sealed }, 'mode-'+activeMode]">
  <ProjectNav :project-id="pid" />
  <header class="topline">
    <router-link :to="'/projects/'+pid" class="back"><ChevronLeft :size="16"/>{{room?.title || "写作台"}}</router-link>
    <div class="title-lockup"><h1>文游</h1><small>让角色自己活起来</small></div>
    <nav v-if="room">
      <button class="btn ghost" type="button" :disabled="!!busy" @click="show('history')"><History :size="16"/>排演记录</button>
      <button v-if="current" class="btn" type="button" :disabled="!!busy" @click="startOver"><CirclePlus :size="16"/>另开一场</button>
      <router-link v-else class="btn" :to="'/projects/'+pid+'/cards'">管理角色卡</router-link>
    </nav>
  </header>

  <!-- 叙事头图：真实场景底图（sceneBackdrop → CSS 安全 data URI / webp）；开场时用当前模式与地点 -->
  <section v-if="!immersive" class="engine-hero" :style="{ '--hero-art': heroBackdrop }" aria-labelledby="play-title">
    <div class="engine-hero-copy">
      <div class="eyebrow"><span class="live-dot" :class="engineTone"></span>世界引擎 · 文游工作区</div>
      <h2 id="play-title" class="hero-title">让故事自己运行</h2>
      <p>卡片定义世界，行动改变状态，Agent 在幕后负责推理、检定与连续性。你只需要选择要做什么。</p>
      <div class="hero-tags">
        <span class="hero-tag">第 {{ current ? (current.scene.chapter || chapter) : (chapter || 1) }} 章</span>
        <span class="hero-tag">{{ current?.scene.place || place || '等待开场' }}</span>
        <span class="hero-tag">{{ modeLabels[activeMode] }}</span>
        <span v-if="activeMode === 'tabletop'" class="hero-tag">难度 {{ difficultyLabel(current?.scene.difficulty || difficulty) }}</span>
        <span class="hero-tag">{{ sealed ? '本局已封存 · 只读回看' : (current ? '第 '+current.rounds.length+' 回' : '尚未开局') }}</span>
      </div>
    </div>
    <div class="engine-hero-actions">
      <div class="engine-status" :class="engineTone"><span>{{engineStatus}}</span><small>{{current ? '第 '+roundNumber+' 回合' : '尚未开局'}}</small></div>
      <router-link class="btn hero-card-link" :to="'/projects/'+pid+'/cards'">管理卡片 <ArrowRight :size="14"/></router-link>
    </div>
  </section>

  <div v-if="!room">
    <p v-if="error" role="alert" class="notice err">{{error}} <button class="btn" type="button" @click="load">重新加载</button></p>
    <p v-else role="status" class="loading-note">正在读取作品中的角色…</p>
  </div>
  <template v-else>
    <div class="layout">
      <aside v-if="!immersive" :class="{watching:current}">
        <div class="bill" :style="{ '--bill-art': heroBackdrop }">
          <div class="bill-inner">
            <span>第 {{current?.scene.chapter || chapter || '—'}} 章　 /　{{current ? last?.end ? '已落幕':'排演中' : '开场前'}}</span>
            <h2>{{current?.scene.place || place || '这一幕，谁在场？'}}</h2>
            <p v-if="current" class="bill-sub">{{current.scene.conflict}}</p>
          </div>
        </div>
        <div v-if="!current" class="list">
          <div class="section-kicker">第一步 · 组装世界</div>
          <div class="between"><h3>挑选人物</h3><small>已选 {{cast.length}} / 4</small></div>
          <label v-if="groups.length>4" class="find"><Search :size="15"/><input type="search" v-model="search" aria-label="查找人物" placeholder="查找人物"/></label>
          <div class="roster">
            <button v-for="([c,...others],idx) in visible" :key="c.key" class="pick" type="button"
              :aria-pressed="!!byName(c.name)" :disabled="!!busy || (!byName(c.name) && cast.length>=4)" @click="toggle(c)">
              <span class="seal" :data-i="idx%4" aria-hidden="true" v-html="sealSvg(c.name)"></span>
              <span class="bio"><b>{{c.name}}</b>
                <small>{{c.debut>chapter ? '第 '+c.debut+' 章出场' : others.length ? (others.length+1)+' 个版本可选' : c.profile.identity || c.profile.motivation || c.source}}</small>
              </span>
              <Check v-if="byName(c.name)" :size="17"/><CirclePlus v-else :size="16"/>
            </button>
          </div>
          <p v-if="!visible.length" class="muted">{{search?'没找到这个人。':'还没有可用的人物。'}}</p>
          <router-link v-if="groups.length<2" class="link-btn" :to="'/projects/'+pid+'/cards'">去建角色卡，至少需要两人 →</router-link>
          <small v-else>可选角色卡、启用的人物设定卡和已启用总纲中的人物。</small>
        </div>
        <div v-else class="list">
          <div class="section-kicker">运行中 · 角色状态</div>
          <div class="between"><h3>本场人物</h3><button class="link-btn" type="button" @click="show('cast')">查看底牌</button></div>
          <p class="compact">{{present.map(c=>c.name).join('、') || '全员离场'}}</p>
          <div v-for="(c,i) in members" :key="c.key" class="pick" :class="{gone:absent.has(c.name)}">
            <span class="seal" :data-i="i" aria-hidden="true" v-html="sealSvg(c.name)"></span>
            <span class="bio"><b>{{c.name}}</b><small>{{c.source}}</small></span>
            <small>{{absent.has(c.name)?'已离场':c.name===player?'你扮演':'在场'}}</small>
          </div>
          <div class="side-state"><small>公开冲突</small><p class="premise">{{current.scene.conflict}}</p>
            <div v-if="current.scene.engine_cards?.length" class="loaded-cards"><small>本场已加载卡片</small><span v-for="card in current.scene.engine_cards" :key="card.id" class="loaded-card" :title="card.title">{{card.title}}</span></div>
          </div>
          <small>沿用开场时的角色卡。每人只读自己的档案、记忆和台前经过。</small>
          <button class="btn" type="button" :disabled="!!busy || sealed" @click="restage">调整开场再演</button>
        </div>
      </aside>

      <main class="stage">
        <div class="stage-toolbar">
          <span class="stage-mode-pill"><span class="mode-pip" aria-hidden="true"></span>{{ modeLabels[activeMode] }}<template v-if="current"> · 第 {{current.rounds.length}} 回</template></span>
          <button type="button" class="btn ghost immersive-toggle" :aria-pressed="immersive" data-testid="immersive-toggle" @click="immersive = !immersive">{{ immersive ? '退出沉浸阅读' : '沉浸阅读' }}</button>
        </div>

        <div v-if="sessionError" class="notice err session-error" role="alert" data-testid="session-error">
          <div><b>无法读取这一局</b><p>{{sessionError}}</p></div>
          <div class="session-error-actions">
            <button class="btn" type="button" :disabled="!!busy" aria-label="重新加载这一局" @click="load">重新加载</button>
            <router-link class="btn ghost" :to="'/projects/'+pid+'/play'">回文游分区</router-link>
          </div>
        </div>
        <template v-else>
          <section v-if="continuing" class="bridge">
            <div class="between">
              <b>续接第 {{memorySource!.scene.chapter}} 章 · {{memorySource!.scene.place}}</b>
              <button class="link-btn" type="button" :disabled="!!busy" @click="cancelContinuation">返回原场</button>
            </div>
            <p>已选 {{keep.length}} 条记忆、{{planKeep.length}} 项计划。开演后保存，每人只读自己的部分。</p>
            <p v-if="dormant" class="sleep">{{dormant}} 条记忆因原卡缺席或版本改变暂存，本场无人能读取。</p>
            <p v-for="msg in planWarnings" :key="msg" class="sleep" role="alert">{{msg}}</p>
            <button class="link-btn" type="button" :disabled="!!busy" @click="showMemory(!!planKeep.length)">修改转场选择</button>
          </section>

          <!-- 开场：先选人物与规则，再进故事 -->
          <fieldset v-if="!current" :disabled="!!busy" class="setting">
            <div class="intro">
              <div class="section-kicker">第二步 · 设定初始状态</div>
              <h2>{{continuing?'再相遇时，局面有何不同？':'把规则交给世界引擎'}}</h2>
              <p>只需提供公开条件和少量约束。人物目标、反应顺序、关系变化和后果会在每回合自动推理并留下可追溯记录。</p>
              <div class="template-row" aria-label="快速开局模板"><small>快速开局</small><button v-for="template in openingTemplates" :key="template.key" type="button" class="template-chip" :aria-pressed="activeTemplate === template.key" @click="applyTemplate(template)">{{template.label}}</button></div>
            </div>
            <div class="place">
              <label>故事章节<input type="number" v-model.number="chapter" min="1" max="9999" class="input"/></label>
              <label>时间与地点<input v-model="place" list="places" class="input" maxlength="300" placeholder="例：雨夜，末班船的候船室"/></label>
              <datalist id="places"><option v-for="(item,i) in room.places" :key="i" :value="item"/></datalist>
            </div>
            <section class="mode-select" aria-label="选择文游模式">
              <div class="mode-head"><label>这一场想怎么玩</label><small>{{modeDescriptions[mode]}}</small></div>
              <div class="mode-grid">
                <button v-for="option in modeOptions" :key="option.value" type="button" class="mode-card"
                  :class="{selected: mode===option.value}" :aria-pressed="mode===option.value" @click="pickMode(option.value)">
                  <span class="mode-glyph" aria-hidden="true">{{option.glyph}}</span><b>{{option.label}}</b><small>{{option.detail}}</small>
                </button>
              </div>
            </section>
            <section v-if="mode === 'tabletop'" class="difficulty-select" data-testid="difficulty-select" aria-label="选择检定难度">
              <div class="mode-head"><label>检定难度</label><small>{{difficultyDescriptions[difficulty]}}</small></div>
              <div class="difficulty-grid" role="group" aria-label="检定难度">
                <div v-for="option in difficultyOptions" :key="option.value" class="difficulty-option">
                  <button type="button" class="difficulty-card" :class="{selected: difficulty===option.value}"
                    :aria-pressed="difficulty===option.value" :data-difficulty="option.value" :title="option.detail"
                    @click="difficulty=option.value">{{option.label}}</button>
                  <small class="difficulty-detail">{{option.detail}}</small>
                </div>
              </div>
            </section>
            <label>眼前的冲突 <small>在场的人都知道</small>
              <textarea class="input" v-model="conflict" rows="3" maxlength="600" placeholder="谁必须在什么时候做出什么选择？如果不做，会失去什么？"/>
            </label>
            <div class="ideas">灵感
              <button v-for="[label,text] in ideas" :key="label" type="button" class="link-btn" @click="conflict=text">{{label}}</button>
            </div>
            <details v-if="chosenPlans.length" class="signals">
              <summary>从计划找开场灵感 <small>仅作者可见</small></summary>
              <p>这些迹象还没发生。添加到冲突后，所有人都会看到，可以继续改写。</p>
              <div v-for="p in chosenPlans" :key="p.id">
                <p><b>{{p.owner}}</b>　{{p.signal}}</p>
                <button class="link-btn" type="button" :disabled="conflict.includes(p.signal) || (conflict+'\n'+p.owner+'：'+p.signal).trim().length>600"
                  @click="conflict=(conflict+'\n'+p.owner+'：'+p.signal).trim()">
                  {{conflict.includes(p.signal)?'已添加':(conflict+'\n'+p.owner+'：'+p.signal).trim().length>600?'冲突字数不足，请先精简':'添加为公开线索'}}
                </button>
              </div>
            </details>
            <section class="private">
              <h3><LockKeyhole :size="15"/> 私下交代</h3>
              <p>可选。随排演保存，只传给对应人物。留空时依据角色卡自由发挥。</p>
              <p v-if="!cast.length" class="blank">选好人物后，在这里分配目标、秘密和底线。</p>
              <details v-for="c in cast" :key="c.key" :open="focus===c.key">
                <summary>{{c.name}} <small>{{c.source}} · {{c.goal || c.profile.motivation || '按人物设定行动'}}</small></summary>
                <label v-if="groups.some(g=>g[0].name.toLowerCase()===c.name.toLowerCase()&&g.length>1)">使用版本
                  <select class="input" :value="c.key" @change="switchSource(c,$event)">
                    <option v-for="v in room.cards.filter(v=>v.name.toLowerCase()===c.name.toLowerCase())" :key="v.key" :value="v.key">
                      {{v.source}} · {{v.profile.identity || v.profile.motivation || v.key}}
                    </option>
                  </select>
                </label>
                <details class="profile"><summary>查看角色档案</summary>
                  <p v-for="(v,k) in c.profile" :key="k">{{profileLabels[k]||k}}　{{v}}</p>
                </details>
                <label>这一幕想要什么<input v-model="c.goal" class="input" maxlength="300" :placeholder="c.profile.motivation || '想逼对方亲口承认一件事'"/></label>
                <div class="two">
                  <label>不能说的秘密<input v-model="c.secret" class="input" maxlength="300" placeholder="自己也曾收到过同一封信"/></label>
                  <label>绝不做什么<input v-model="c.boundary" class="input" maxlength="300" :placeholder="c.profile.taboo || '不拿朋友的名誉做交换'"/></label>
                </div>
              </details>
            </section>
          </fieldset>

          <!-- 当前回：故事优先，正文 → 选择/行动区 -->
          <template v-else>
            <div class="between review">
              <div class="review-title">
                <div class="section-kicker">第 {{current.scene.chapter || chapter}} 章 · 排演中</div>
                <h2>台前经过</h2>
                <p class="review-place">{{current.scene.place}}</p>
              </div>
              <div class="review-tools">
                <span class="tag accent">{{modeLabels[current.scene.mode || "scene"]}}</span>
                <button v-if="current.recollections?.length" class="btn remember" type="button" :disabled="!!busy || sealed" @click="showMemory()">带记忆转场</button>
                <button class="btn backstage" type="button" :disabled="!!busy || sealed" @click="showMemory(true)"><LockKeyhole :size="14"/>幕后计划{{current.plans?.length?' · '+current.plans.length:''}}</button>
                <button class="btn compare" v-if="siblings.length" type="button" :disabled="!!busy" @click="compare(siblings[0].id)"><GitBranch :size="15"/>对照走向</button>
                <button class="btn" type="button" @click="show('excerpt')" :disabled="!!busy"><Feather :size="15"/>摘录去讨论</button>
              </div>
            </div>

            <div ref="panel" class="current" v-if="last" tabindex="-1" role="region" aria-label="当前回合">
              <article :key="last.id" class="scene-card">
                <header class="scene-title-card">
                  <div class="scene-card-meta">
                    <span class="badge chapter-badge">第 {{current.scene.chapter || chapter}} 章</span>
                    <span class="badge mode-badge">{{modeLabels[current.scene.mode || "scene"]}}</span>
                    <span class="badge turn-badge">第 {{current.rounds.length}} 回</span>
                    <span v-if="activeMode === 'tabletop'" class="badge difficulty-badge">难度 {{ difficultyLabel(current.scene.difficulty) }}</span>
                  </div>
                  <h3 class="scene-title">{{current.scene.place}}</h3>
                  <p class="scene-subtitle">{{current.scene.conflict}}</p>
                  <div class="between scene-card-actions">
                    <span class="section-kicker">回目 · 第 {{current.rounds.length}} 回</span>
                    <button v-if="current.summary.parent_id" class="link-btn" type="button" :disabled="!!busy" @click="open(current.summary.parent_id)">
                      <GitBranch :size="14"/>回上轮另演
                    </button>
                  </div>
                </header>

                <!-- 酒馆 / 模拟 / 模拟器有各自的专属第一视觉，不再套通用「角色行动」条 -->
                <template v-if="activeMode !== 'tavern' && activeMode !== 'simulation'">
                  <section v-if="last.event" class="beat stage-direction" data-beat="stage">
                    <span class="beat-tag">场记</span>
                    <p class="event">{{last.event}}</p>
                  </section>

                  <section class="beat beats-actions" data-beat="action">
                    <span class="beat-tag">角色行动</span>
                    <div class="line" v-for="(m,i) in last.moves" :key="m.name" :style="{'--n':i}">
                      <span class="seal speaker-seal" :data-i="Math.max(0, members.findIndex(c=>c.name===m.name))" aria-hidden="true" v-html="sealSvg(m.name)"></span>
                      <div class="line-body">
                        <div class="speaker-plate">
                          <b class="speaker-name">{{m.name}}</b>
                          <small v-if="m.name===last.player" class="speaker-role">你扮演</small>
                          <small v-if="m.leave" class="speaker-role gone-role">已离场</small>
                        </div>
                        <p class="move-action">{{m.action}}</p>
                        <blockquote v-if="m.speech" class="speech">{{m.speech}}</blockquote>
                      </div>
                    </div>
                  </section>
                </template>

                <section class="outcome" data-beat="outcome" :data-outcome-mode="activeMode">
                  <!-- 酒馆：对白优先的桌边沙龙 + 关系与桌风（公开关系 / 仅作者私下风向） -->
                  <template v-if="activeMode === 'tavern'">
                    <TavernSalon
                      :event="last.event"
                      :moves="last.moves"
                      :player="last.player"
                      :consequence="last.consequence"
                      :hook="last.hook"
                      :topic="tavernMood.topic"
                      :atmosphere="tavernMood.atmosphere"
                      :members="members"
                    />
                    <TavernRelations :relations="tavernView" />
                  </template>

                  <!-- 模拟：六时段仪表盘；顶层 state 用旧的 .sim-state 块通过插槽传入，作为兜底保留 -->
                  <template v-else-if="activeMode === 'simulation'">
                    <SimulationConsole :view="simView">
                      <template #state><div class="sim-state"><small>世界引擎状态</small>{{last.state || stateHint}}</div></template>
                    </SimulationConsole>
                  </template>

                  <!-- 其余模式：原有叙事回目（场景 / 跑团 / 冒险） -->
                  <template v-else>
                    <div class="beat-head"><span class="beat-tag">世界回应</span><small>局势变化</small></div>
                    <p>{{last.consequence}}</p>
                    <div class="hook-block">
                      <span class="beat-tag">悬念钩子</span>
                      <h3>{{last.hook}}</h3>
                    </div>
                    <!-- 跑团：专属检定台（保留 check-result / check-detail testid 与原三字段文本） -->
                    <TabletopStage v-if="activeMode === 'tabletop'" :view="checkView" :readouts="tabletopReadouts" />
                    <div v-else-if="last.check" class="check-result" data-testid="check-result"
                         :class="{success:last.check.success, reveal:true, failed:!last.check.success}">
                      <span class="dice" aria-hidden="true">{{last.check.roll}}</span>
                      <div class="check-body">
                        <div class="check-main">检定 {{last.check.roll}} / {{last.check.difficulty}} · {{last.check.success?'通过':'未通过'}}</div>
                        <dl v-if="checkDetailRows.length" class="check-detail" data-testid="check-detail">
                          <div v-for="row in checkDetailRows" :key="row.key" :data-field="row.key"><dt>{{ row.label }}</dt><dd>{{ row.value }}</dd></div>
                        </dl>
                      </div>
                    </div>
                  </template>

                  <!-- 非模拟保留旧 .sim-state；模拟由 console 的 #state 插槽承接同一块 -->
                  <div v-if="activeMode !== 'simulation'" class="sim-state"><small>世界引擎状态</small>{{last.state || stateHint}}</div>

                  <!-- 状态变化：优先引擎账本；被拒的单独以「未生效」列出；旧数据退回 changes 时明确标注 -->
                  <div v-if="ledgerView.origin === 'ledger' && (ledgerView.accepted.length || ledgerView.rejected.length)"
                       class="change-ledger ledger" data-testid="ledger">
                    <div v-if="ledgerView.accepted.length" class="ledger-group" data-testid="ledger-accepted">
                      <small class="ledger-title">状态变化 · 已生效（引擎账本）</small>
                      <div v-for="row in ledgerView.accepted" :key="row.key" class="change-row ledger-row"
                           data-testid="ledger-row" :data-accepted="true" :data-kind="row.kind">
                        <span class="change-kind">{{ row.kindLabel }}</span>
                        <b class="change-target">{{ row.target || "未命名对象" }}</b>
                        <span v-if="row.before" class="change-before">{{ row.before }}</span>
                        <span class="change-arrow" aria-hidden="true">→</span>
                        <span class="change-after">{{ row.after }}</span>
                        <small v-if="row.reason" class="row-reason">理由：{{ row.reason }}</small>
                      </div>
                    </div>
                    <div v-if="ledgerView.rejected.length" class="ledger-group is-rejected" data-testid="ledger-rejected">
                      <small class="ledger-title">未生效 · 引擎未采纳</small>
                      <div v-for="row in ledgerView.rejected" :key="row.key" class="change-row ledger-row rejected"
                           data-testid="ledger-rejected-row" :data-accepted="false" :data-kind="row.kind">
                        <span class="change-kind">{{ row.kindLabel }}</span>
                        <b class="change-target">{{ row.target || "未命名对象" }}</b>
                        <span class="reject-reason">未生效原因：{{ row.rejectReason || "引擎未采纳" }}</span>
                        <small v-if="row.reason" class="row-reason">模型原述：{{ row.reason }}</small>
                      </div>
                    </div>
                  </div>
                  <div v-else-if="ledgerView.origin === 'changes' && ledgerView.declared.length"
                       class="change-ledger ledger is-declared" data-testid="ledger-fallback">
                    <small class="ledger-title">模型声明（未经引擎核对）</small>
                    <div v-for="row in ledgerView.declared" :key="row.key" class="change-row ledger-row"
                         data-testid="ledger-fallback-row" data-accepted="false" :data-kind="row.kind">
                      <span class="change-kind">{{ row.kindLabel }}</span>
                      <b class="change-target">{{ row.target || "未命名对象" }}</b>
                      <span v-if="row.before" class="change-before">{{ row.before }}</span>
                      <span class="change-arrow" aria-hidden="true">→</span>
                      <span class="change-after">{{ row.after }}</span>
                      <small v-if="row.reason" class="row-reason">理由：{{ row.reason }}</small>
                    </div>
                    <p class="ledger-note">这段排演早于引擎账本：以上只是模型当时的声明，未经引擎核对，不代表已经生效。</p>
                  </div>

                  <div v-if="activeMode !== 'tavern' && activeMode !== 'simulation' && last.choices?.length" class="choices" data-testid="choices">
                    <small>你可以尝试</small>
                    <div v-if="adventureDetails" class="adventure-compass" data-testid="adventure-compass">
                      <b>岔路罗盘</b><small>三条路各有走法与风险；点选仍只是把行动填进下方输入框，可再改写。</small>
                    </div>
                    <div class="choice-grid" role="group" aria-label="可选行动">
                      <button v-for="(choice, idx) in last.choices" :key="choice" type="button" class="choice-card"
                        :class="{selected: action===choice, picked: action===choice}" :aria-pressed="action===choice"
                        :data-approach="adventureAt(idx)?.approach"
                        :data-risk="adventureAt(idx)?.risk"
                        :disabled="!!busy || !player || sealed" @click="pickChoice(choice)">
                        <span class="choice-letter" aria-hidden="true">{{ choiceLetter(idx) }}</span>
                        <span class="choice-text">{{ choice }}</span>
                        <span v-if="action===choice" class="choice-state">已填入</span>
                        <span v-if="adventureAt(idx)" class="choice-meta">
                          <span class="choice-approach" data-testid="choice-approach">{{ adventureAt(idx)?.approachLabel }}</span>
                          <span class="choice-risk" :class="'risk-'+adventureAt(idx)?.risk" data-testid="choice-risk">{{ adventureAt(idx)?.riskLabel }}</span>
                          <span v-if="adventureAt(idx)?.stakes" class="choice-stakes" data-testid="choice-stakes">{{ adventureAt(idx)?.stakes }}</span>
                        </span>
                      </button>
                    </div>
                    <p v-if="!player" class="choices-hint" data-testid="choices-hint">先在上方「我来扮演」里选择你要扮演的角色，才能把选项填进行动。</p>
                    <p v-else class="choices-hint">点选项会填入下方行动输入框，可再修改后开演。</p>
                  </div>
                </section>

                <details class="memory">
                  <summary>幕后 · 他们怎么想 <small>仅作者可见</small></summary>
                  <div v-for="m in last.memories" :key="m.name">
                    <b>{{m.name}}</b><p>判断　{{m.belief}}</p><p>打算　{{m.intent}}</p>
                    <p v-if="m.shift">对{{m.shift.target}} · {{m.shift.direction}}　{{m.shift.reason}}<br/>缘由　「{{m.shift.quote}}」</p>
                  </div>
                </details>
              </article>
            </div>

            <div v-if="room.history.some(r=>r.previous_id===last?.id)" class="branches">
              <small>从这里转场</small>
              <button v-for="r in room.history.filter(r=>r.previous_id===last?.id)" :key="r.id" class="link-btn" type="button" :disabled="!!busy" @click="open(r.id)">#{{r.id}}　{{r.place}} →</button>
            </div>
            <div v-if="branches.length" class="branches">
              <small>已有的后续 · 继续演会保留这些分支</small>
              <button v-for="r in branches" :key="r.id" class="link-btn" type="button" :disabled="!!busy" @click="open(r.id)">#{{r.id}}　{{r.hook}}</button>
            </div>
          </template>

          <p class="sr-only" role="status" aria-live="polite" data-testid="round-status">{{ roundAnnouncement }}</p>

          <div v-if="error" role="alert" class="notice err">{{error}}
            <router-link v-if="error.includes('模型')" to="/settings">模型设置</router-link>
            <button v-if="error.includes('重新加载')" class="link-btn" type="button" @click="refreshCards">重新加载</button>
          </div>
          <div v-if="bindingError" role="alert" class="notice warn binding-error" data-testid="binding-error">
            <span>{{ bindingError }}</span>
            <button class="link-btn" type="button" :disabled="!!busy" @click="retryBind">重试绑定</button>
          </div>

          <div v-if="last?.end && activeMode !== 'simulation'" class="end">本场落幕　·　{{last.reason}}。可带记忆转场，或回到任意上一轮。</div>
          <div v-if="simulationEnding" class="end sim-end" data-testid="simulation-end" role="status">
            <b>{{ simulationEnding.title }}</b>
            <span>{{ simulationEnding.note }}</span>
          </div>
          <div v-else-if="last?.end && activeMode === 'simulation'" class="end sim-end" data-testid="simulation-end" role="status">
            本场落幕　·　{{last.reason}}。
          </div>
          <div v-if="sealed" class="sealed-banner" data-testid="sealed-banner" role="status">
            <LockKeyhole :size="15"/>本局已封存，只读回看
          </div>

          <!-- 跑团检定声明：属性 + 技能选择（默认「按规则默认」）；旧后端/失败时只留默认项 -->
          <TabletopCheckOptions
            v-if="showPreview"
            v-model:attribute="declareAttribute"
            v-model:skill="declareSkill"
            :options="checkOptions"
            :state="checkOptionsState"
            :error="checkOptionsError"
            :actor="player"
          />

          <section v-if="!sealed && !last?.end && !simulationEnded" class="director">
            <fieldset :disabled="!!busy">
              <div class="director-head">
                <div>
                  <div class="section-kicker">{{ current ? (activeMode === 'simulation' ? '下一时段 · 模拟器' : '下一回') : '谁来开口' }}</div>
                  <h3>{{ current ? (activeMode === 'simulation' ? '施加外部条件，推进一个时段' : '这一回，你怎么做？') : '开演前，先决定谁登场' }}</h3>
                </div>
                <div ref="rolesEl" class="roles" role="group" aria-label="我来扮演">
                  <button type="button" :aria-pressed="!player" :disabled="!!busy || sealed || rolesLocked" @click="control('')">旁观</button>
                  <button v-for="c in present" :key="c.key" type="button" :aria-pressed="player===c.name" :disabled="!!busy || sealed || rolesLocked" @click="player!==c.name&&control(c.name)">扮演{{c.name}}</button>
                </div>
              </div>
              <small v-if="rolesLocked" class="roles-lock" data-testid="roles-lock">{{ activeMode === 'simulation' ? '模拟模式固定旁观，不能扮演角色。' : '开演后需持续扮演同一人，角色已锁定。' }}</small>
              <p v-else-if="!current" class="roles-hint">冒险 / 跑团 / 酒馆需要选一位扮演者；角色剧场可旁观；模拟模式只能旁观。</p>
              <!-- 酒馆社交快捷键：只填 action/speech，不直接发送 -->
              <div v-if="activeMode === 'tavern' && current && player && !last?.end" class="tavern-shortcuts" data-testid="tavern-shortcuts" role="group" aria-label="酒馆社交快捷键">
                <div class="tavern-shortcuts-head">
                  <small>桌边招法</small>
                  <span>点一下只填入行动与台词，不会直接发送。</span>
                </div>
                <div class="tavern-shortcut-row">
                  <button
                    v-for="move in TAVERN_SOCIAL_MOVES"
                    :key="move.key"
                    type="button"
                    class="tavern-shortcut"
                    :class="{'is-picked': action===move.action && speech===move.speech}"
                    :aria-label="move.ariaLabel"
                    :disabled="!!busy || sealed"
                    @click="applyTavernShortcut(move)"
                  >
                    <b>{{ move.label }}</b>
                    <small>{{ move.hint }}</small>
                  </button>
                </div>
              </div>
              <div v-if="player" class="act">
                <div class="two">
                  <label>你的行动<input ref="actionInput" v-model="action" class="input" maxlength="300" placeholder="这一回合由你先行动"/></label>
                  <label>你的台词<input v-model="speech" class="input" maxlength="300" placeholder="留空表示沉默"/></label>
                </div>
                <label class="leave-check"><input type="checkbox" v-model="leave"/> 行动后离场</label>
              </div>
              <label v-if="current">{{ activeMode === 'simulation' ? '施加外部条件' : '改变局势' }} <small>{{ activeMode === 'simulation' ? '可选，旁观者只能改变外部条件' : '可选，所有人可见' }}</small>
                <input ref="eventInput" v-model="event" class="input" maxlength="300" placeholder="例：门外传来一阵急促的敲门声。"/>
              </label>
              <p v-if="placeHint" class="place-hint" role="status" data-testid="place-hint">{{placeHint}}</p>
            </fieldset>

            <div v-if="activeMode === 'tabletop' && current && player && !last?.end" class="check-preview" data-testid="check-preview" role="status" aria-live="polite">
              <template v-if="previewState === 'loading'">
                <span class="preview-head"><LoaderCircle class="spin" :size="14"/>正在预估本次检定…</span>
              </template>
              <template v-else-if="previewState === 'ready' && preview">
                <div class="preview-head">
                  <small>下一次行动 · 检定预告</small>
                  <span class="risk-badge" :class="'risk-'+preview.risk" data-testid="preview-risk">{{ riskLabel(preview.risk) }}</span>
                </div>
                <dl class="preview-grid">
                  <div class="preview-cell"><dt>难度</dt><dd data-testid="preview-difficulty">{{ preview.difficulty }}</dd></div>
                  <div class="preview-cell"><dt>修正</dt><dd data-testid="preview-modifier">{{ formatSigned(preview.modifier) }}</dd></div>
                  <div class="preview-cell"><dt>需掷出</dt><dd data-testid="preview-need">{{ preview.need }}+</dd></div>
                  <div class="preview-cell"><dt>成功率</dt><dd data-testid="preview-probability">{{ formatPercent(preview.probability) }}</dd></div>
                </dl>
                <p v-if="declareAttribute || declareSkill" class="preview-declare" data-testid="preview-declare">
                  本次声明：属性 {{ declareAttribute || '按规则默认' }} · 技能 {{ declareSkill || '按规则默认' }}
                </p>
                <p class="preview-note">只读预告，不掷骰；实际结果以演下一回后的公开检定为准。</p>
              </template>
              <template v-else-if="previewState === 'error'">
                <span class="preview-error">检定预告暂不可用：{{ previewError }}</span>
              </template>
            </div>

            <div class="between controls">
              <small v-if="busy" role="status" aria-live="polite"><LoaderCircle class="spin" :size="15"/>{{busy}}</small>
              <small v-else class="play-warning" :class="{ 'has-warning': !!warning }" data-testid="play-warning" role="status" aria-live="polite">{{warning || (activeMode === 'simulation' && current ? '每场 6 个时段 · 只施加外部条件，不扮演角色 · 不改正文和角色卡' : '每场最多 '+room.limit+' 回 · 不改正文和角色卡')}}</small>
              <button v-if="running" class="btn" type="button" @click="running=false">本轮后停止</button>
              <div v-else class="buttons">
                <button v-if="!player" class="btn ghost" type="button" :disabled="!!busy || !!warning || simulationEnded" @click="play(3)">{{ activeMode === 'simulation' && current ? '连推三个时段' : '连演三回' }}</button>
                <button class="btn primary" type="button" :disabled="!!busy || !!warning || sealed || simulationEnded" @click="play()">
                  <Play v-if="!current" :size="14"/>{{current ? (activeMode === 'simulation' ? '推进一个时段' : branches.length?'另演一版':'演下一回') : '开演'}}<ArrowRight v-if="current" :size="15"/>
                </button>
              </div>
            </div>
          </section>
        </template>
      </main>
    </div>

    <!-- 舞台后方：故事之后再看仪表与归档；沉浸阅读时整块隐藏 -->
    <section v-if="!immersive && !sessionError" class="stage-backstage" aria-label="舞台后方">
      <header class="stage-backstage-head">
        <div class="section-kicker">舞台后方</div>
        <h2>世界状态、地图与运行记录</h2>
        <p>故事优先；这里的仪表与归档都来自引擎真实数据，可随时回看。</p>
      </header>

      <section v-if="current" class="state-dashboard" aria-label="当前世界状态">
        <div class="dashboard-heading"><div><div class="section-kicker">运行快照 · 第 {{roundNumber}} 回</div><h2>当前世界状态</h2></div><small>{{worldCount}} 个状态对象已追踪</small></div>
        <div class="dashboard-grid" :class="{ 'without-numbers': !statCharacters.length }">
          <article class="state-card characters-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">◉</span><b>角色</b><small>{{present.length}} 人在场</small></div><div class="character-state-list"><div v-for="item in characterStates" :key="item.name" class="character-state-row"><span class="mini-seal" aria-hidden="true" v-html="sealSvg(item.name)"></span><div><b>{{item.name}}</b><small>{{item.status}}{{item.text ? ' · '+item.text : ''}}</small></div></div></div></article>
          <article v-if="statCharacters.length" class="state-card numbers-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">◎</span><b>数值</b><small>{{statCharacters.length}} 名角色</small></div><StatPanel v-for="item in statCharacters" :key="'stat-'+item.name" :character="item.name" :attributes="item.sheet.attributes" :skills="item.sheet.skills" :unlocked="!absent.has(item.name)" /></article>
          <article class="state-card items-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">▣</span><b>物品栏</b><small>{{inventoryItems.length}} 项</small></div><ItemGrid v-if="inventoryItems.length" :items="inventoryItems" :highlight-key="highlightItemTarget" /><p v-else class="state-empty">还没有物品或资源。</p></article>
          <article class="state-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">↔</span><b>关系</b><small>{{worldGroups.relationship.length}} 项</small></div><div v-if="worldGroups.relationship.length" class="state-change-list"><div v-for="item in worldGroups.relationship" :key="item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">关系会在可观察的行动后更新。</p></article>
          <article class="state-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">◇</span><b>资源与道具</b><small>{{worldGroups.resource.length+worldGroups.item.length}} 项</small></div><div v-if="worldGroups.resource.length || worldGroups.item.length" class="state-change-list"><div v-for="item in [...worldGroups.resource,...worldGroups.item]" :key="item.kind+item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">还没有公开资源变化。</p></article>
          <article class="state-card"><div class="state-card-head"><span class="state-symbol" aria-hidden="true">⌁</span><b>规则与场景</b><small>{{worldGroups.rule.length+worldGroups.scene.length}} 项</small></div><div v-if="worldGroups.rule.length || worldGroups.scene.length" class="state-change-list"><div v-for="item in [...worldGroups.rule,...worldGroups.scene]" :key="item.kind+item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">规则卡会在满足条件时留下记录。</p></article>
        </div>
      </section>

      <!-- B16：地点面板（本场没有 `places` → 整段不渲染） -->
      <section v-if="places" class="places-panel" data-testid="places-panel" aria-label="地点">
        <div class="places-head">
          <div><div class="section-kicker">场景地图</div><h3>地点</h3></div>
          <small>当前在「{{places.current || "未知"}}」</small>
          <small v-if="places.adjacency === 'fallback_fully_connected'">未声明相邻关系（全联通）</small>
          <small v-else>只可前往相邻地点</small>
        </div>
        <PlaceMap :places="places" :reachable="reachable" :busy="!!busy" @go="goTo" />
        <p v-if="placeHint && (last?.end || sealed)" class="place-hint" role="status" data-testid="place-hint">{{placeHint}}</p>
        <div v-if="reachable.length" class="places-chips">
          <button v-for="name in reachable" :key="name" type="button" class="link-btn"
                  data-testid="place-chip" :disabled="!!busy" @click="goTo(name)">去{{name}}</button>
        </div>
        <p v-else class="places-empty">当前没有可直达的相邻地点。</p>
        <ul v-if="recentMoves.length" class="places-moves" data-testid="places-moves">
          <li v-for="move in recentMoves" :key="move.turn_id + '-' + move.seq">
            {{move.origin_from}} → {{move.to}}（代价 {{move.cost}}）
            <span v-if="move.reason" class="move-reason"> · 理由：{{move.reason}}</span>
            <span v-if="!move.accepted" class="move-rejected"> · 未成行：{{move.reject_reason}}</span>
          </li>
        </ul>
      </section>

      <div v-if="current && current.rounds.length > 1" class="archive-older" data-testid="older-rounds">
        <h3>往期回看</h3>
        <details v-for="(r,i) in current.rounds.slice(0,-1)" :key="r.id" class="older">
          <summary>第 {{i+1}} 回 <small>{{r.consequence}}</small></summary>
          <p v-if="r.event">{{r.event}}</p>
          <p v-for="m in r.moves" :key="m.name"><b>{{m.name}}</b>　{{m.action}} {{m.speech ? '「'+m.speech+'」':''}} {{m.leave?'（离场）':''}}</p>
          <p>{{r.consequence}}</p>
          <button class="link-btn" type="button" :disabled="!!busy" @click="open(r.id)">回到此处另演 →</button>
        </details>
      </div>

      <!-- B7：分支树（≥3 层可读、节点可跳转） -->
      <section v-if="branchNodes.length" class="branch-tree" data-testid="branch-tree" aria-label="分支树">
        <div class="branch-tree-head">
          <small>分支树 · {{branchNodes.length}} 个节点 · {{branchDepth}} 层</small>
          <button v-if="hasSession" class="link-btn" type="button" :disabled="checkpointBusy || !!busy || sealed || !current"
                  data-testid="mark-checkpoint" @click="markCheckpoint(current?.summary.id || 0)">存一个档</button>
        </div>
        <ul>
          <li v-for="node in branchNodes" :key="node.record.id"
              :class="{current: node.record.id === current?.summary.id}"
              :style="{marginLeft: (node.depth * 16) + 'px'}"
              :data-depth="node.depth">
            <button class="link-btn" type="button" :disabled="!!busy" @click="open(node.record.id)">
              <span class="branch-depth">{{node.depth + 1}}层</span>
              #{{node.record.id}}　{{node.record.place}}　{{node.record.hook}}
              <span v-if="node.record.end" class="branch-end">落幕</span>
            </button>
          </li>
        </ul>
      </section>

      <!-- B7：显式存档点（可从存档点继续；不继承存档点之后的变更） -->
      <section v-if="hasSession && checkpoints.length" class="checkpoints" data-testid="checkpoints" aria-label="存档点">
        <small>存档点 · 从这里继续不会带上之后的变更</small>
        <button v-for="mark in checkpoints" :key="mark.turn_id" class="link-btn" type="button"
                :disabled="!!busy" @click="open(mark.turn_id)">#{{mark.turn_id}}　{{mark.label || '存档点'}} →</button>
      </section>

      <!-- B18：一键送入正文 -->
      <div v-if="current" class="send-to-writing">
        <button class="link-btn" type="button" data-testid="theatre-to-writing"
                :disabled="!!busy" @click="sendToWriting(current.summary.id)">送入正文</button>
      </div>

      <section class="runtime-strip" aria-label="文游引擎状态">
        <div class="runtime-item"><span class="runtime-icon" aria-hidden="true">◈</span><div><small>当前模式</small><b>{{ modeLabels[activeMode] }}</b></div></div>
        <div class="runtime-item"><span class="runtime-icon" aria-hidden="true">⌁</span><div><small>场景</small><b>{{current?.scene.place || place || '等待开场'}}</b></div></div>
        <div class="runtime-item"><span class="runtime-icon" aria-hidden="true">◎</span><div><small>在场角色</small><b>{{current ? present.length+' 人' : cast.length+' / 4 已选'}}</b></div></div>
        <div class="runtime-item"><span class="runtime-icon" aria-hidden="true">▣</span><div><small>可用卡片</small><b>{{cardCount}} 张</b></div></div>
        <div class="runtime-state"><small>引擎状态</small><span>{{stateHint}}</span></div>
      </section>

      <section v-if="room.engine" class="model-transparency" :class="{fallback: room.engine.is_fallback}">
        <span class="model-pulse" :class="{fallback: room.engine.is_fallback}"></span>
        <div><b>{{room.engine.is_fallback ? '当前为离线模板模式' : '世界引擎已连接真实模型'}}</b><small>{{room.engine.label}} · {{room.engine.model}}</small></div>
        <router-link v-if="room.engine.is_fallback" to="/settings" class="link-btn">去配置模型</router-link>
        <small v-else class="model-note">每回合将产生真实模型调用</small>
      </section>

      <section class="engine-protocol" aria-label="引擎运行协议">
        <div class="protocol-lead"><span class="protocol-mark" aria-hidden="true">✦</span><div><b>幕后运行协议</b><small>你看到的是结果，复杂工作由引擎自动完成</small></div></div>
        <div v-if="lastProgress.length && progressView.steps.length" class="protocol-track" data-testid="round-progress" aria-label="上一回引擎实测进度">
          <div class="progress-overview">
            <span class="progress-total">总耗时 <b>{{ progressView.totalText }}</b></span>
            <span class="progress-count">{{ progressView.okCount }}/{{ progressView.steps.length }} 步完成<template v-if="progressView.failCount"> · {{ progressView.failCount }} 步失败</template></span>
            <span v-if="progressView.hasCount" class="progress-actors">{{ progressView.count }} 次角色行动</span>
          </div>
          <ol class="progress-steps">
            <li v-for="step in progressView.steps" :key="step.key" class="progress-step" :class="{ failed: !step.ok, ok: step.ok }">
              <span class="progress-index">{{ String(step.step).padStart(2, "0") }}</span>
              <span class="progress-label">{{ step.label }}</span>
              <span class="progress-state">{{ step.stateLabel }}</span>
              <small v-if="step.count !== null" class="progress-step-count">{{ step.count }} 次</small>
              <small class="progress-ms">{{ step.msText }}</small>
            </li>
          </ol>
        </div>
        <div v-else class="protocol-idle"><small>进度会在演完一回后显示：每一段都是引擎实测耗时。</small></div>
        <div v-if="inventory.length" class="inventory"><span v-for="item in inventory" :key="item.kind" class="inventory-chip"><b>{{item.enabled}}</b> {{item.label}}</span></div>
      </section>
    </section>

    <dialog ref="modal" :class="{wide:sheet==='compare'||sheet==='memory'}" aria-label="排演详情" @click.self="!busy&&modal?.close()" @cancel="busy && $event.preventDefault()" @close="excerptOpen=false;sheet='history'">
      <TheatreMemory v-if="sheet==='memory' && (current||memorySource)" :from="(current||memorySource)!"
        :initial="current?undefined:keep" :initial-plans="current?undefined:planKeep"
        :plans-first="plansFirst" :busy="!!busy" :error="error" @generate="loadPlans"
        :cards="current?room.cards:cast" @close="modal?.close()" @accept="prepare"/>
      <div class="sheet" v-else-if="excerptOpen && current">
        <TheatreExcerpt :key="sheet+'-'+current.summary.id" :pid="pid" :performance="current" :short="room.short"
          :alternative="sheet==='pair'?alternative:undefined" @close="modal?.close()"/>
      </div>
      <div class="sheet" v-else-if="sheet==='compare' && current && alternative">
        <div class="between">
          <h2>同一刻，两种走向</h2>
          <button class="btn ghost" aria-label="关闭" type="button" @click="modal?.close()"><X :size="17"/></button>
        </div>
        <p class="before">分歧之前　{{current.rounds.at(-2)?.consequence}}</p>
        <label v-if="siblings.length>1">选择另一版
          <select class="input" :value="alternative.summary.id" :disabled="!!busy" @change="compare(Number(($event.target as HTMLSelectElement).value))">
            <option v-for="s in siblings" :key="s.id" :value="s.id">#{{s.id}}　{{s.hook}}</option>
          </select>
        </label>
        <div class="two variants">
          <article v-for="(r,i) in [current.rounds.at(-1)!,alternative.rounds.at(-1)!]" :key="r.id">
            <h3>{{i?'乙':'甲'}}　<small>#{{r.id}} {{i?'':'· 当前'}}</small></h3>
            <p v-if="r.event" class="event">{{r.event}}</p>
            <p v-for="m in r.moves" :key="m.name"><b>{{m.name}}</b>　{{m.action}} {{m.speech?'「'+m.speech+'」':''}} {{m.leave?'（离场）':''}}</p>
            <div><small>局势变化</small><p>{{r.consequence}}</p></div>
          </article>
        </div>
        <p v-if="error" role="alert">{{error}}</p>
        <div class="between">
          <button class="btn" type="button" :disabled="!!busy" @click="open(alternative.summary.id)">切到乙版</button>
          <button class="btn primary" type="button" :disabled="!!busy" @click="show('pair')">摘录两版去讨论</button>
        </div>
      </div>
      <div class="sheet" v-else>
        <div class="between">
          <h2>{{sheet==='history'?'排演记录':'开场时的底牌'}}</h2>
          <button class="btn ghost" aria-label="关闭" type="button" @click="modal?.close()"><X :size="17"/></button>
        </div>
        <template v-if="sheet==='history'">
          <input class="input" aria-label="筛选已加载排演" placeholder="按地点、悬念筛选已加载排演" v-model="filter"/>
          <p v-if="!filteredHistory?.length">暂无匹配记录</p>
          <button v-for="r in filteredHistory" :key="r.id" class="record" type="button" :aria-current="r.id===last?.id" :disabled="!!busy" @click="open(r.id)">
            <small>#{{r.id}}　{{r.parent_id?'接 #'+r.parent_id:r.previous_id?'转场自 #'+r.previous_id:'开场'}}　·　第 {{r.number}} 回 {{r.end?'· 已落幕':''}}</small>
            <b>{{r.place}}</b>{{r.hook}}
          </button>
          <p v-if="error" role="alert">{{error}}</p>
          <button v-if="room.before" class="btn" type="button" :disabled="!!busy" @click="more">更早的回合</button>
        </template>
        <template v-else>
          <p class="premise">{{current?.scene.conflict}}</p>
          <button class="btn" type="button" :disabled="!!busy || sealed" @click="modal?.close(); restage()">调整开场再演</button>
          <section v-if="chosenPlans.length" class="ledger">
            <h3>开场前的计划</h3>
            <div v-for="p in chosenPlans" :key="p.id">
              <b>{{p.owner}} · {{p.objective}}</b>
              <small>　最迟第 {{p.horizon}} 章</small>
              <p>触发　{{p.trigger}}</p><p>行动　{{p.next_action}}</p>
              <p>风险　{{p.risk}}</p><p>迹象　{{p.signal}}</p>
            </div>
          </section>
          <div v-if="retained.length" class="ledger">
            <h3>从前场带来的记忆</h3>
            <div v-for="m in retained" :key="m.id">
              <small>{{m.owner}}　·　{{memoryKinds[m.kind]}} {{m.target}} {{m.direction}} {{matchingCard(m,members)?'':'· 暂存'}}</small>
              <p>{{m.text}}</p>
              <button class="link-btn" type="button" :disabled="!!busy" @click="open(m.evidence_turn||m.turn)">
                {{m.quote ? '「'+m.quote+'」 · ' : ''}}回看第 {{m.chapter}} 章 · {{m.place}} →
              </button>
            </div>
          </div>
        <section v-for="c in members" :key="c.key" class="dossier">
          <h3>{{c.name}}　<small>{{c.source}}</small></h3>
          <p v-if="c.goal">目标　{{c.goal}}</p><p v-if="c.secret">秘密　{{c.secret}}</p><p v-if="c.boundary">底线　{{c.boundary}}</p>
          <p v-for="(v,k) in c.profile" :key="k">{{profileLabels[k]||k}}　{{v}}</p>
        </section>
        </template>
      </div>
    </dialog>
  </template>
</div>
</template>

<style scoped>
.theatre{max-width:1140px;margin:auto;overflow-wrap:anywhere;padding:0 0 48px}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.topline,.between,.buttons,nav,.back,.roles,.ideas,.find,.line,.pick,.private h3,.controls small,.link-btn{display:flex;align-items:center;gap:10px}
.topline{margin:0 0 18px;gap:20px}
.topline h1,.theatre h2,.theatre h3,.seal,.bio b,blockquote,.premise,.scene-title,.speaker-name{font-family:var(--font-serif)}
.topline h1{font-size:25px;margin:0}
.title-lockup{display:flex;align-items:baseline;gap:10px}.title-lockup small{font-size:12px;color:var(--fg-muted);font-weight:500}
nav{margin-left:auto;gap:6px;flex-wrap:wrap}
.back{max-width:30%;font-size:13px;color:var(--fg-muted);gap:4px}
.between{justify-content:space-between;flex-wrap:wrap}
.link-btn{display:inline-flex;align-items:center}
.loading-note{color:var(--fg-muted);font-size:13px}

/* —— 叙事头图：真实场景底图 + 暗色可读蒙层 —— */
.engine-hero{position:relative;display:flex;justify-content:space-between;gap:24px;align-items:flex-end;margin:0 0 18px;padding:24px 28px;min-height:148px;border:1px solid #285d5b;border-radius:18px;color:#fffaf0;overflow:hidden;
  background:linear-gradient(112deg,rgba(8,29,31,.94) 0%,rgba(14,48,51,.84) 46%,rgba(24,66,64,.58) 100%),var(--hero-art,linear-gradient(135deg,#123c41,#1c5557)) center/cover no-repeat;
  box-shadow:0 18px 40px -24px #0b2b2c}
.engine-hero:after{content:"";position:absolute;inset:auto -8% -78% 38%;height:190px;border:1px solid #c8ead328;border-radius:50%;transform:rotate(-8deg);pointer-events:none}
.engine-hero-copy{max-width:640px;position:relative;z-index:1;min-width:0}
.engine-hero h2,.engine-hero .hero-title{font-family:var(--font-serif);font-size:clamp(26px,3.6vw,38px);letter-spacing:.03em;margin:8px 0 6px;line-height:1.25}
.engine-hero p{color:#d9ece6;max-width:62ch;line-height:1.75;margin:0;font-size:13.5px}
.eyebrow{display:flex;align-items:center;gap:8px;color:#b7ddd3;font-size:10px;letter-spacing:.16em;text-transform:uppercase}
.live-dot{width:7px;height:7px;border-radius:50%;background:#9cc6b8;box-shadow:0 0 0 4px #9cc6b82b}
.live-dot.ready{background:#a9e3b1;box-shadow:0 0 0 4px #a9e3b126}
.live-dot.running{background:#ffd38b;box-shadow:0 0 0 4px #ffd38b2b;animation:pulse 1.1s ease-in-out infinite}
.live-dot.sealed{background:#d2b78d}
.hero-tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}
.hero-tag{display:inline-flex;align-items:center;min-height:24px;padding:2px 9px;border-radius:999px;border:1px solid #c8ead338;background:rgba(7,28,30,.42);color:#f4efe4;font-size:11px;letter-spacing:.02em}
.engine-hero-actions{display:flex;align-items:flex-end;gap:12px;position:relative;z-index:1;flex-wrap:wrap;justify-content:flex-end}
.engine-status{display:grid;gap:2px;text-align:right;color:#e8f4ee;white-space:nowrap}
.engine-status span{font-size:13px;font-weight:700}.engine-status small{color:#b7ddd3;font-size:11px}
.hero-card-link{border-color:#b7ddd366 !important;color:#fffaf0 !important;background:#ffffff12 !important;min-height:36px}
.hero-card-link:hover{background:#ffffff20 !important}

/* —— 两栏布局：侧栏 + 故事舞台 —— */
.layout{display:grid;grid-template-columns:280px minmax(0,1fr);align-items:start;gap:26px}
aside,.stage{min-width:0;background:var(--bg-elev);border:1px solid var(--border);border-radius:16px;box-shadow:var(--shadow-sm)}
aside{position:sticky;top:74px;overflow:auto;max-height:calc(100vh - 92px)}
.bill{min-height:172px;display:flex;align-items:end;color:#fff9e5;background:linear-gradient(0deg,#0b2629ee,transparent 88%),var(--bill-art,url(/bindings/harbour.webp)) center 61%/cover}
.bill-inner{padding:22px 20px 18px;min-width:0}
.bill span{font-size:11px;letter-spacing:.12em}
.bill h2{font-size:23px;line-height:1.4;margin:7px 0 0}
.bill-sub{margin-top:8px !important;font-size:12px !important;line-height:1.7 !important;color:#d9ece6 !important;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.list{padding:18px;display:grid;gap:12px}
h3{font-size:17px;margin:0}
small,.muted,.ideas,.profile,p,.find input{color:var(--fg-muted);line-height:1.75}
small,.ideas{font-size:12px;font-weight:400}
p{margin:6px 0 0;font-size:14px;white-space:pre-line}
.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.roster{max-height:42vh;overflow:auto;padding:3px;display:grid;gap:3px}
.pick,.record,.roles button{font:inherit;cursor:pointer;color:inherit;background:none;border:1px solid transparent;text-align:left;padding:0}
.pick{padding:9px 0;width:100%;min-width:0;border-radius:9px}
button.pick{padding:9px 8px;transition:background .18s var(--ease-standard)}
button.pick:hover,.record:hover{background:var(--bg-sunken)}
button.pick[aria-pressed=true],.record[aria-current=true]{border-color:var(--accent-line);color:var(--accent-ink);background:var(--accent-soft)}
.seal{width:38px;height:38px;flex:none;display:grid;place-items:center;border-radius:48% 46% 52% 42%;color:#fffaf0;background:#2d6962;font-size:18px;overflow:hidden}
.seal :deep(svg){width:100%;height:100%;display:block}
.seal[data-i="1"]{border-radius:43% 52% 49% 51%}
.bio{flex:1;min-width:0}
.bio b{font-size:16px}
.bio small,.older summary small,.private summary small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}
.gone,button:disabled{opacity:.58;cursor:default}
.find{background:var(--bg-sunken);padding:7px 11px;border-radius:8px;color:var(--fg-muted)}
.find input{background:none;border:none;min-width:0;width:100%;outline:none}
.premise{font-size:15px;line-height:1.9;color:var(--fg);padding:14px 0 0;border-top:1px solid var(--border)}
.side-state>small{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--fg-faint)}
.compact{display:none}

/* —— 舞台 —— */
.stage{padding:18px clamp(20px,3vw,40px) 32px}
.stage-toolbar{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px;flex-wrap:wrap}
.stage-mode-pill{display:inline-flex;align-items:center;gap:6px;font-size:11px;letter-spacing:.08em;color:var(--fg-muted);text-transform:uppercase}
.mode-pip{width:6px;height:6px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.immersive-toggle{min-height:34px;font-size:12px;padding:5px 12px;border-radius:999px}
.immersive-toggle[aria-pressed=true]{border-color:var(--accent);color:var(--accent-ink);background:var(--accent-soft)}

fieldset{min-width:0;border:0;padding:0;margin:0}
.setting,.act,.director fieldset{display:grid;gap:16px}
.intro small,.outcome small,.review-title small{letter-spacing:.16em;font-weight:600;color:var(--accent-ink)}
.intro h2{font-size:26px;margin:8px 0;line-height:1.35}
.intro p{max-width:62ch}
.place,.two{display:grid;gap:12px;grid-template-columns:116px minmax(0,1fr)}
.two{grid-template-columns:repeat(2,minmax(0,1fr))}
label{display:block;min-width:0;font-size:13px;font-weight:600}
label small{margin-left:8px;font-weight:400}
.input{display:block;width:100%;min-width:0;font-size:14px;font-weight:400;line-height:1.75;margin-top:6px;resize:vertical;min-height:38px}
.ideas{margin-top:-8px;gap:14px;flex-wrap:wrap}
.ideas .link-btn,.list .link-btn,.current .link-btn{font-size:13px}
.template-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-top:14px}
.template-row>small{font-size:11px;color:var(--fg-faint);margin-right:2px}
.template-chip{border:1px solid var(--border);border-radius:999px;padding:5px 11px;color:var(--fg-muted);background:var(--bg-sunken);font:inherit;font-size:11px;cursor:pointer;transition:border-color .16s,color .16s,background .16s;min-height:32px}
.template-chip:hover{border-color:var(--accent-line);color:var(--accent-ink);background:var(--accent-soft)}
.template-chip[aria-pressed=true]{border-color:var(--accent);color:var(--accent-ink);background:var(--accent-soft);box-shadow:inset 0 0 0 1px var(--accent)}
.mode-select,.difficulty-select{display:grid;gap:9px}
.mode-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
.mode-head label{font-size:13px}.mode-head small{font-size:12px;text-align:right}
.mode-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}
.mode-card{display:grid;gap:5px;min-height:92px;padding:11px 10px;text-align:left;color:var(--fg);background:var(--bg-sunken);border:1px solid var(--border);border-radius:11px;cursor:pointer;transition:transform .18s ease,background .18s ease,border-color .18s ease,box-shadow .18s ease}
.mode-card:hover{transform:translateY(-2px);border-color:var(--accent-line);box-shadow:var(--shadow-sm)}
.mode-card.selected{background:var(--accent-soft);border-color:var(--accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent) 15%,transparent)}
.mode-card b{font-size:13px}.mode-card small{font-size:11px;line-height:1.45;font-weight:400}
.mode-glyph{font-size:19px;color:var(--accent-ink);font-family:var(--font-serif)}
.difficulty-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.difficulty-option{display:grid;gap:3px;min-width:0}
.difficulty-card{display:flex;align-items:center;justify-content:center;min-height:38px;padding:7px 10px;text-align:center;color:var(--fg);background:var(--bg-sunken);border:1px solid var(--border);border-radius:10px;cursor:pointer;font:inherit;font-size:13px;font-weight:600;transition:border-color .16s,background .16s,transform .16s}
.difficulty-card:hover{border-color:var(--accent-line);transform:translateY(-1px)}
.difficulty-card.selected{border-color:var(--accent);background:var(--accent-soft);box-shadow:inset 0 0 0 1px var(--accent)}
.difficulty-detail{display:block;text-align:center;font-size:10px;font-weight:400;line-height:1.4;color:var(--fg-faint)}
.private{border-top:1px solid var(--border);padding-top:18px}
.private>p{font-size:13px;margin-bottom:12px}
.private h3{display:flex;align-items:center;gap:8px;font-size:16px}
.blank{padding:16px;background:var(--bg-sunken);border-radius:8px;text-align:center}
details{border-top:1px solid var(--border)}
summary{cursor:pointer;padding:12px 0;line-height:1.8;font-weight:600}
.private summary small,.older summary small{display:inline-block;vertical-align:bottom;max-width:65%;margin-left:10px;line-height:25px}
.private details[open]{padding-bottom:12px}
.profile{border:0}
.profile summary{font-size:13px;padding:0;font-weight:400}
.private details>label,.private .two,.profile{margin:0 0 10px}
.signals{border:1px solid var(--border);border-radius:9px;padding:0 14px}
.signals small{margin-left:8px}
.signals>div{padding:8px 0 12px}
.bridge{background:linear-gradient(120deg,var(--accent-soft),var(--bg-sunken));border-radius:10px;padding:12px 15px;margin-bottom:14px}
.bridge p{font-size:13px;margin:4px 0 8px}
.bridge .sleep{color:var(--warn)}

/* —— 当前回：叙事标题卡 + 场记 → 行动/对白 → 世界回应 → 悬念 —— */
.review{margin:2px 0 14px;align-items:flex-end;gap:10px}
.review h2{font-size:24px;margin:5px 0 0}
.review-place{margin:2px 0 0;font-size:13px;color:var(--fg-muted)}
.review-tools{display:flex;align-items:center;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.review-tools .btn{min-height:34px;font-size:12px;padding:5px 10px}
.remember{background:var(--accent-soft);color:var(--accent-ink);border-color:var(--accent-line)}
.tag.accent{display:inline-flex;align-items:center;min-height:26px;padding:2px 9px;border-radius:999px;font-size:11px;color:var(--accent-ink);background:var(--accent-soft);border:1px solid var(--accent-line)}
.current{scroll-margin-top:80px;outline:none}
.current:focus-visible{outline:2px solid var(--accent-line);outline-offset:6px;border-radius:10px}
.scene-card{display:grid;gap:16px}
.scene-title-card{position:relative;padding:16px 18px 12px;border:1px solid var(--border);border-radius:14px;background:linear-gradient(150deg,var(--accent-soft),var(--bg-elev) 62%);overflow:hidden}
.scene-title-card:before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--accent)}
.scene-card-meta{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.badge{display:inline-flex;align-items:center;min-height:24px;padding:2px 9px;border-radius:999px;border:1px solid var(--border);background:var(--bg-elev);color:var(--fg-muted);font-size:10.5px;letter-spacing:.06em}
.badge.turn-badge{color:var(--accent-ink);border-color:var(--accent-line);background:var(--accent-soft);font-weight:700}
.badge.difficulty-badge{color:var(--warn);border-color:#d7b37c;background:var(--warn-soft,#fff7e8)}
.scene-title{margin:0;font-size:clamp(23px,3vw,30px);line-height:1.35;letter-spacing:.02em}
.scene-subtitle{margin:5px 0 0;font-size:13px;line-height:1.8;color:var(--fg-muted);max-width:64ch}
.scene-card-actions{border-top:1px dashed var(--border);margin-top:11px;padding-top:8px;align-items:center}
.scene-card-actions .link-btn{font-size:12px}
.beat{position:relative;padding-left:0}
.beat-tag{display:inline-flex;align-items:center;gap:6px;font-size:10px;font-weight:700;letter-spacing:.16em;color:var(--accent-ink);text-transform:uppercase;margin-bottom:4px}
.beat-tag:before{content:"";width:14px;height:1px;background:var(--accent-line)}
.stage-direction{padding:10px 14px;border-left:2px solid var(--border-strong);background:var(--bg-sunken);border-radius:0 10px 10px 0}
.stage-direction .event{margin:0;font-style:italic;font-family:var(--font-serif);font-size:15px;line-height:1.9;color:var(--fg)}
.beats-actions .line{margin:12px 0 0}
.line{align-items:flex-start;gap:14px;animation:enter .4s var(--ease-standard) both;animation-delay:calc(var(--n) * .1s)}
.speaker-seal{width:46px;height:46px;border-radius:46% 50% 48% 52%;margin-top:2px;box-shadow:0 2px 8px #0002;font-size:20px}
.line-body{flex:1;min-width:0}
.speaker-plate{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.speaker-name{font-size:17px;letter-spacing:.03em}
.speaker-role{font-size:10px;padding:1px 6px;border-radius:999px;border:1px solid var(--accent-line);color:var(--accent-ink);background:var(--accent-soft);line-height:1.6}
.speaker-role.gone-role{color:var(--fg-muted);border-color:var(--border);background:var(--bg-sunken)}
.move-action{margin:3px 0 0;font-size:15px;line-height:1.95;color:var(--fg)}
.speech{margin:8px 0 0;padding:2px 0 2px 14px;border-left:2px solid var(--accent-line);font-size:19px;line-height:1.9;color:var(--fg);position:relative;font-family:var(--font-serif);white-space:pre-line}
.outcome{padding:18px 20px;background:linear-gradient(120deg,var(--accent-soft),var(--bg-sunken));border-radius:14px;border:1px solid var(--border)}
.beat-head{display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap}
.beat-head small{font-size:10px;letter-spacing:.14em;color:var(--fg-faint);text-transform:uppercase}
.outcome>p{font-size:15px;line-height:1.95;color:var(--fg);margin-top:6px}
.hook-block{margin-top:12px;padding-top:10px;border-top:1px dashed var(--border)}
.hook-block h3{margin-top:4px;font-size:20px;line-height:1.7;color:var(--accent-ink)}
.sim-state{margin-top:12px;padding-top:10px;border-top:1px dashed var(--border);font-size:13px;line-height:1.7}
.sim-state small{display:block;font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--fg-faint)}

/* 检定徽章 */
.check-result{display:flex;align-items:center;gap:11px;margin-top:12px;padding:9px 11px;border:1px solid var(--border);border-radius:11px;background:var(--bg-elev);color:var(--warn)}
.check-result.success{color:var(--ok,var(--accent-ink))}
.dice{display:grid;place-items:center;width:40px;height:40px;flex:none;border-radius:10px;border:1px solid currentColor;background:var(--bg-sunken);font-family:var(--font-serif);font-size:19px;font-weight:700;font-variant-numeric:tabular-nums;transform:rotate(-3deg)}
.check-body{min-width:0}
.check-main{font-size:13px;font-weight:700;letter-spacing:.02em;line-height:1.6}
.check-detail{display:flex;flex-wrap:wrap;gap:3px 12px;margin:4px 0 0;font-size:11px;font-weight:400}
.check-detail>div{display:flex;gap:4px;align-items:baseline}
.check-detail dt{color:var(--fg-faint)}.check-detail dd{margin:0;color:var(--fg);font-variant-numeric:tabular-nums}
/* 检定结算揭示（upgrade2 / U-C / UC4）：只动 transform/opacity，数字始终在 DOM 里 */
.check-result.reveal{animation:check-reveal var(--dur-4) var(--ease-out) 1}
@keyframes check-reveal{0%{opacity:0;transform:scale(.96)}60%{opacity:1;transform:scale(1.02)}100%{opacity:1;transform:scale(1)}}

/* 引擎账本 */
.change-ledger{margin-top:13px;padding-top:11px;border-top:1px dashed var(--border)}
.ledger-group{padding:8px 10px;border:1px solid var(--border);border-radius:10px;background:var(--bg-elev)}
.ledger-group + .ledger-group{margin-top:8px}
.ledger-group.is-rejected{border-color:#e4b9b3;background:var(--danger-soft,#fae6e6)}
.ledger-title{display:block;font-size:10px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--fg-muted);margin-bottom:4px}
.ledger-group.is-rejected .ledger-title{color:var(--danger,#a33)}
.change-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:5px 0;font-size:12px;color:var(--fg);line-height:1.7}
.change-kind{flex:none;padding:2px 6px;border-radius:5px;background:var(--accent-soft);color:var(--accent-ink);font-size:10px}
.is-rejected .change-kind{background:#fff;color:var(--danger,#a33)}
.change-target{font-weight:700}
.change-before{color:var(--fg-muted);text-decoration:line-through;overflow-wrap:anywhere}
.change-arrow{color:var(--accent-ink);font-weight:700}
.change-after{overflow-wrap:anywhere}
.row-reason{flex-basis:100%;font-size:11px;color:var(--fg-muted)}
.reject-reason{flex-basis:100%;color:var(--danger,#a33);font-weight:600}
.ledger-note{margin:6px 0 0;font-size:11px;color:var(--fg-muted);line-height:1.7}
.ledger.is-declared{border:1px dashed var(--warn);border-radius:10px;padding:9px 10px;background:var(--warn-soft,#fbf5e9)}
.ledger.is-declared .ledger-title{color:var(--warn)}

/* 选项卡 */
.outcome .choices{display:grid;gap:7px;margin-top:13px;padding-top:11px;border-top:1px dashed var(--border)}
.outcome .choices>small{letter-spacing:.14em;text-transform:uppercase;font-size:10px;color:var(--fg-faint)}
.choice-grid{display:grid;gap:7px}
.choice-card{display:flex;align-items:center;gap:9px;width:100%;min-height:42px;padding:8px 11px;text-align:left;font:inherit;font-size:13px;line-height:1.65;color:var(--fg);background:var(--bg-elev);border:1px solid var(--border);border-radius:11px;cursor:pointer;transition:transform .16s var(--ease-standard),border-color .16s,background .16s,box-shadow .16s}
.choice-card:hover:not(:disabled){transform:translateX(2px);border-color:var(--accent-line);background:var(--bg-elev)}
.choice-card.selected{border-color:var(--accent);background:var(--accent-soft);box-shadow:inset 3px 0 var(--accent)}
.choice-letter{display:grid;place-items:center;width:24px;height:24px;flex:none;border-radius:7px;border:1px solid var(--accent-line);color:var(--accent-ink);background:var(--bg-elev);font-family:var(--font-serif);font-size:12px;font-weight:700}
.choice-card.selected .choice-letter{background:var(--accent);color:var(--accent-fg,#fff);border-color:var(--accent)}
.choice-text{flex:1;min-width:0}
.choice-state{flex:none;font-size:10px;padding:1px 6px;border-radius:999px;color:var(--accent-ink);background:var(--bg-elev);border:1px solid var(--accent-line)}
.choices-hint{font-size:11px;color:var(--fg-faint);line-height:1.6}

.memory{border:0;margin:4px 0 0}
.memory summary{font-size:12px;color:var(--fg-muted);padding:8px 0}
.memory summary:before{content:"幕后 · ";letter-spacing:.08em}
.memory>div{margin:0 0 14px 12px;border-left:2px solid var(--accent-line);padding-left:12px}
.memory p{font-size:13px;margin:2px 0}
.memory>div>b{font-family:var(--font-serif);font-size:14px}

/* 分支 / 提示 */
.branches{display:flex;align-items:center;flex-wrap:wrap;gap:6px 8px;padding:10px 0 0}
.branches>small{flex-basis:100%;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--fg-faint)}
.branches button{text-align:left;font-size:12px}
.notice{padding:10px 12px;border-radius:10px;font-size:13px;line-height:1.7;margin:12px 0}
.notice.err{display:flex;flex-wrap:wrap;align-items:center;gap:8px;border:1px solid #e4b9b3;background:var(--danger-soft,#fae6e6);color:var(--danger,#a33)}
.notice.warn{border:1px solid #d7b37c;background:var(--warn-soft,#fbf5e9);color:var(--warn)}
.binding-error{display:flex;flex-wrap:wrap;align-items:center;gap:8px;justify-content:space-between}
.end{border-top:1px solid var(--border);margin-top:14px;padding-top:16px;font-size:13px;line-height:1.8;color:var(--fg-muted)}
.sealed-banner{display:flex;align-items:center;gap:7px;margin-top:14px;padding:11px 14px;border:1px solid var(--accent-line);border-radius:11px;background:var(--accent-soft);color:var(--accent-ink);font-size:13px;font-weight:600;letter-spacing:.02em}
.session-error{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
.session-error b{display:block;font-family:var(--font-serif);font-size:17px;margin-bottom:2px}
.session-error p{margin:0;font-size:13px}
.session-error-actions{display:flex;gap:8px;flex-wrap:wrap}
.stage-toolbar + .session-error{margin-top:0}

/* —— 导演台 / 行动区 —— */
.director{border-top:1px solid var(--border);margin-top:18px;padding-top:18px;display:grid;gap:12px}
.director-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;flex-wrap:wrap}
.director-head h3{font-size:19px;margin:4px 0 0}
.director fieldset{display:grid;gap:12px}
.roles{gap:6px;flex-wrap:wrap}
.roles button{padding:5px 14px;min-height:36px;border-radius:999px;border:1px solid var(--border);font-size:13px;background:var(--bg-elev);transition:border-color .16s,background .16s,color .16s;white-space:nowrap}
.roles button:hover:not(:disabled){border-color:var(--accent-line)}
.roles button[aria-pressed=true]{border-color:var(--accent);color:var(--accent-ink);background:var(--accent-soft);box-shadow:inset 0 0 0 1px var(--accent)}
.roles-lock{font-size:11px;color:var(--fg-muted);display:block}
.roles-hint{font-size:11px;color:var(--fg-faint);margin:0}
.act{gap:10px}
.leave-check{display:inline-flex;align-items:center;gap:6px;font-weight:400;font-size:12px;color:var(--fg-muted)}
.leave-check input{width:16px;height:16px}
.place-hint{margin:0;padding:7px 10px;border-radius:8px;border:1px dashed var(--accent-line);background:var(--accent-soft);color:var(--accent-ink);font-size:12px;line-height:1.7}

/* 检定预告 */
.check-preview{border:1px solid var(--border);border-radius:12px;padding:11px 13px;background:linear-gradient(120deg,var(--bg-sunken),var(--bg-elev));display:grid;gap:8px;min-height:48px}
.preview-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12px;color:var(--fg-muted)}
.preview-head small{letter-spacing:.1em;text-transform:uppercase;font-size:10px;color:var(--fg-faint)}
.risk-badge{display:inline-flex;align-items:center;min-height:22px;padding:1px 8px;border-radius:999px;font-size:10px;font-weight:700;border:1px solid var(--border);background:var(--bg-elev)}
.risk-badge.risk-low{color:var(--ok,#2f7a5b);border-color:#9ccbb8;background:var(--ok-soft,#e6f5ee)}
.risk-badge.risk-mid{color:var(--warn);border-color:#d7b37c;background:var(--warn-soft,#fbf5e9)}
.risk-badge.risk-high{color:var(--danger,#a33);border-color:#e0b3ae;background:var(--danger-soft,#fae6e6)}
.preview-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:0}
.preview-cell{padding:6px 8px;border-radius:8px;background:var(--bg-elev);border:1px solid var(--border);min-width:0}
.preview-cell dt{font-size:10px;color:var(--fg-faint)}
.preview-cell dd{margin:1px 0 0;font-size:15px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--fg)}
.preview-note{margin:0;font-size:10.5px;color:var(--fg-faint);line-height:1.6}
.preview-error{font-size:12px;color:var(--warn);line-height:1.7}

.controls{margin-top:4px;gap:10px 12px;align-items:center}
.controls small{font-size:12px;line-height:1.65}
.play-warning{color:var(--fg-muted);flex:1;min-width:180px}
.play-warning.has-warning{color:var(--warn);font-weight:600}
.buttons{margin-left:auto;gap:8px}
.buttons .btn{min-height:40px}
.buttons .primary{font-weight:700;min-width:104px;justify-content:center;gap:6px}
.controls .spin{color:var(--accent)}

/* —— 舞台后方 —— */
.stage-backstage{margin-top:30px;padding-top:20px;border-top:1px solid var(--border);display:grid;grid-template-columns:minmax(0,1fr);gap:18px;min-width:0}
.stage-backstage>*{min-width:0}
.stage-backstage-head h2{font-size:22px;margin:5px 0 4px}
.stage-backstage-head p{font-size:12px;color:var(--fg-muted);margin:0}
.runtime-strip{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr)) minmax(220px,2fr);gap:1px;border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--border);box-shadow:var(--shadow-sm)}
.runtime-item,.runtime-state{display:flex;align-items:center;gap:10px;padding:12px 13px;background:var(--bg-elev);min-width:0}
.runtime-item small,.runtime-state small{display:block;font-size:10px;letter-spacing:.08em;color:var(--fg-faint);text-transform:uppercase}
.runtime-item b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:13px}
.runtime-icon{display:grid;place-items:center;width:27px;height:27px;flex:none;border-radius:8px;color:var(--accent-ink);background:var(--accent-soft);font-size:15px}
.runtime-state{display:block;background:linear-gradient(120deg,var(--bg-elev),var(--accent-soft))}
.runtime-state span{display:block;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--fg-muted);font-size:12px}
.model-transparency{display:flex;align-items:center;gap:10px;padding:10px 14px;border:1px solid var(--accent-line);border-radius:11px;color:var(--accent-ink);background:var(--accent-soft)}
.model-transparency.fallback{border-color:#d7b37c;background:#fff7e8;color:#7c5b2a}
.model-pulse{width:8px;height:8px;flex:none;border-radius:50%;background:#2f8f71;box-shadow:0 0 0 4px #2f8f7126}
.model-pulse.fallback{background:#bc7a27;box-shadow:0 0 0 4px #bc7a2726}
.model-transparency b,.model-transparency small{display:block}
.model-transparency b{font-size:12px}
.model-transparency small{font-size:10px;color:inherit;opacity:.78}
.model-transparency .link-btn{margin-left:auto;font-size:11px}
.model-note{margin-left:auto}
.state-dashboard{padding:16px;border:1px solid var(--border);border-radius:14px;background:var(--bg-elev);box-shadow:var(--shadow-sm)}
.dashboard-heading{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;margin-bottom:12px;flex-wrap:wrap}
.dashboard-heading h2{font-size:21px;margin:5px 0 0}
.dashboard-heading>small{color:var(--fg-faint);font-size:11px}
.dashboard-grid{display:grid;grid-template-columns:1.05fr 1fr 1fr 1fr;gap:9px}
.dashboard-grid.without-numbers{grid-template-columns:1.05fr 1fr 1fr 1fr}
.state-card{min-width:0;padding:11px;border:1px solid var(--border);border-radius:10px;background:var(--bg-sunken)}
.state-card-head{display:flex;align-items:center;gap:7px;margin-bottom:9px}
.state-card-head b{font-size:12px}
.state-card-head small{margin-left:auto;color:var(--fg-faint);font-size:10px}
.state-symbol{display:grid;place-items:center;width:21px;height:21px;border-radius:6px;color:var(--accent-ink);background:var(--accent-soft);font-size:12px}
.character-state-list,.state-change-list{display:grid;gap:6px}
.character-state-row{display:flex;align-items:center;gap:7px;min-width:0}
.mini-seal{display:grid;place-items:center;width:25px;height:25px;flex:none;border-radius:45%;overflow:hidden;background:#2d6962;font-family:var(--font-serif);font-size:12px}
.mini-seal :deep(svg){width:100%;height:100%;display:block}
.character-state-row:nth-child(2) .mini-seal{background:#a0503f}
.character-state-row:nth-child(3) .mini-seal{background:#4b647f}
.character-state-row div{min-width:0}
.character-state-row b,.character-state-row small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.character-state-row b{font-size:12px}
.character-state-row small{color:var(--fg-muted);font-size:10px}
.state-change-item{display:grid;gap:2px;padding:5px 0;border-bottom:1px solid var(--border)}
.state-change-item:last-child{border-bottom:0}
.state-change-item b{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px}
.state-change-item span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--fg-muted);font-size:11px}
.state-empty{margin:0;color:var(--fg-faint);font-size:11px}
.numbers-card :deep(.stat-panel){margin:0 0 6px;padding:8px;border:0;background:var(--bg-elev)}
.numbers-card :deep(.stat-row){font-size:11px}

/* 地图 / 分支 / 存档 */
.places-panel{padding:14px;border:1px solid var(--border);border-radius:14px;background:var(--bg-elev);display:grid;gap:10px}
.places-head{display:flex;align-items:baseline;flex-wrap:wrap;gap:6px 12px}
.places-head h3{font-size:18px;margin:3px 0 0}
.places-head>small{color:var(--fg-muted);font-size:11px}
.places-head>small:first-of-type{margin-left:auto}
.places-chips{display:flex;flex-wrap:wrap;gap:6px}
.places-chips .link-btn{font-size:12px;min-height:32px;padding:3px 9px;border:1px solid var(--border);border-radius:999px;background:var(--bg-sunken)}
.places-empty{margin:0;font-size:11px;color:var(--fg-faint)}
.places-moves{list-style:none;margin:0;padding:8px 0 0;border-top:1px dashed var(--border);display:grid;gap:4px;font-size:11.5px;color:var(--fg-muted);line-height:1.7}
.places-moves .move-reason{color:var(--fg-faint)}
.places-moves .move-rejected{color:var(--warn)}
.branch-tree,.checkpoints,.archive-older{padding:12px 14px;border:1px solid var(--border);border-radius:12px;background:var(--bg-elev)}
.archive-older h3{font-size:16px;margin-bottom:4px}
.branch-tree-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px;flex-wrap:wrap}
.branch-tree ul{list-style:none;margin:0;padding:0;display:grid;gap:2px}
.branch-tree li.current>button{color:var(--accent-ink);font-weight:600}
.branch-tree .link-btn{font-size:12px;text-align:left;line-height:1.8}
.branch-depth{display:inline-block;min-width:2.4em;color:var(--fg-faint);font-size:10px}
.branch-end{margin-left:6px;padding:1px 5px;border-radius:4px;background:var(--bg-sunken);color:var(--fg-muted);font-size:10px}
.checkpoints{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.checkpoints>small{width:100%;color:var(--fg-muted);font-size:11px}
.checkpoints .link-btn{font-size:12px}
.send-to-writing{display:flex;justify-content:flex-end}
.send-to-writing .link-btn{font-size:12px;padding:5px 11px;border:1px dashed var(--accent-line);border-radius:999px;color:var(--accent-ink);background:var(--accent-soft)}

/* 进度：真实时间轨道（不发明百分比） */
.engine-protocol{padding:14px 16px;border:1px solid var(--border);border-radius:14px;background:var(--bg-elev);box-shadow:var(--shadow-sm);display:grid;gap:10px}
.protocol-lead{display:flex;align-items:center;gap:10px}
.protocol-mark{display:grid;place-items:center;width:28px;height:28px;flex:none;border-radius:9px;color:var(--accent-ink);background:var(--accent-soft)}
.protocol-lead b,.protocol-lead small{display:block}
.protocol-lead b{font-size:12px}
.protocol-lead small{font-size:10px;color:var(--fg-muted);margin-top:2px}
.protocol-track{display:grid;gap:8px;padding:10px 12px;border-radius:11px;background:var(--bg-sunken);border:1px solid var(--border)}
.progress-overview{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 14px;font-size:11px;color:var(--fg-muted)}
.progress-total b{font-size:14px;color:var(--fg);font-variant-numeric:tabular-nums}
.progress-count{font-variant-numeric:tabular-nums}
.progress-actors{color:var(--accent-ink);font-weight:600}
.progress-steps{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.progress-step{display:flex;align-items:center;gap:7px;flex-wrap:wrap;font-size:12px;color:var(--fg)}
.progress-index{display:grid;place-items:center;min-width:26px;height:22px;border-radius:6px;background:var(--bg-elev);border:1px solid var(--border);font-size:9px;font-weight:700;color:var(--accent-ink);font-variant-numeric:tabular-nums}
.progress-label{font-weight:600}
.progress-state{font-size:10px;padding:1px 6px;border-radius:999px;color:var(--ok,#2f7a5b);background:var(--ok-soft,#e6f5ee);border:1px solid #9ccbb8}
.progress-step.failed .progress-state{color:var(--danger,#a33);background:var(--danger-soft,#fae6e6);border-color:#e0b3ae}
.progress-step-count{font-size:10px;color:var(--fg-muted)}
.progress-ms{margin-left:auto;font-variant-numeric:tabular-nums;font-size:11px;color:var(--fg-muted);font-weight:600}
.protocol-idle small{font-size:11px;color:var(--fg-faint)}
.inventory{display:flex;gap:5px;justify-content:flex-end;flex-wrap:wrap}
.inventory-chip{padding:4px 7px;border-radius:5px;background:var(--bg-sunken);color:var(--fg-muted);font-size:10px;white-space:nowrap}
.inventory-chip b{color:var(--accent-ink)}

/* dialog / 记录 */
dialog{width:min(600px,94vw);max-height:85vh;padding:0;border:1px solid var(--border);border-radius:14px;color:var(--fg);background:var(--bg-elev);box-shadow:var(--shadow-lg)}
dialog.wide{width:min(940px,94vw)}
dialog::backdrop{background:#091b1b76;backdrop-filter:blur(3px)}
.sheet{padding:24px}
.sheet .input{margin:18px 0}
.record{width:100%;display:grid;gap:4px;padding:14px;border-top:1px solid var(--border);overflow-wrap:anywhere}
.before{margin:14px 0}
.variants{margin:20px 0}
.variants article{display:flex;flex-direction:column;gap:10px;padding:20px;background:var(--bg-sunken);border-radius:10px;border-top:3px solid var(--accent)}
.variants article+article{border-color:var(--warn)}
.variants article div{margin-top:auto;padding-top:14px;border-top:1px solid var(--border-strong)}
.variants article div p{color:var(--fg)}
.ledger{margin:22px 0}
.ledger>div{border-left:2px solid var(--accent-line);margin:14px 0;padding-left:14px}
.ledger button{font-size:12px;text-align:left;margin-top:6px}
.dossier{padding:14px 0;border-bottom:1px solid var(--border)}
.older[open]{padding-bottom:14px}
.older button{margin-top:10px}
.older p{font-size:13px}

/* —— 沉浸阅读：760–820px 居中，只留章节标题 / 当前回 / 选择行动 / 退出 —— */
.theatre.immersive{max-width:900px;padding:16px 16px 48px}
.theatre.immersive .topline,
.theatre.immersive :deep(.project-nav),
.theatre.immersive .engine-hero,
.theatre.immersive .runtime-strip,
.theatre.immersive .model-transparency,
.theatre.immersive .state-dashboard,
.theatre.immersive .engine-protocol,
.theatre.immersive .stage-backstage,
.theatre.immersive aside{display:none !important}
.theatre.immersive .layout{display:block}
.theatre.immersive .stage{max-width:800px;margin:0 auto;padding:clamp(18px,3vw,38px);border-radius:18px;background:linear-gradient(180deg,var(--bg-elev),var(--paper,var(--bg-elev)))}
.theatre.immersive .stage-toolbar{position:sticky;top:10px;z-index:8;width:max-content;max-width:100%;margin:-6px 0 12px auto;padding:5px 8px;border:1px solid var(--border);border-radius:999px;background:color-mix(in srgb,var(--bg-elev) 88%,transparent);backdrop-filter:blur(8px);justify-content:flex-end;box-shadow:var(--shadow-sm)}
.theatre.immersive .stage-mode-pill{display:none}
.theatre.immersive .review-tools{display:none}
.theatre.immersive .branches,
.theatre.immersive .memory,
.theatre.immersive .scene-card-actions{display:none}
.theatre.immersive .review{margin-bottom:12px}
.theatre.immersive .scene-title-card{padding:18px 20px 14px;background:linear-gradient(150deg,var(--accent-soft),var(--bg-elev) 70%)}
.theatre.immersive .scene-card{gap:18px}
.theatre.immersive .outcome{padding:20px 22px}
.theatre.immersive .director{margin-top:22px}

/* —— upgrade3 模式体验：根 class mode-{activeMode} 的专属配色与材质语气 —— */
.theatre.mode-tabletop{
  --accent:color-mix(in srgb,#a7642d 72%,var(--fg));
  --accent-hover:color-mix(in srgb,#8c4f20 76%,var(--fg));
  --accent-ink:color-mix(in srgb,#8a4e21 52%,var(--fg));
  --accent-soft:color-mix(in srgb,#d9b279 18%,var(--bg-elev));
  --accent-line:color-mix(in srgb,#bb8248 45%,var(--border-strong));
  --accent-fg:var(--bg-elev);
}
.theatre.mode-tavern{
  --accent:color-mix(in srgb,#b35b32 72%,var(--fg));
  --accent-hover:color-mix(in srgb,#944526 76%,var(--fg));
  --accent-ink:color-mix(in srgb,#934b2a 50%,var(--fg));
  --accent-soft:color-mix(in srgb,#d18a54 20%,var(--bg-elev));
  --accent-line:color-mix(in srgb,#c07845 45%,var(--border-strong));
  --accent-fg:var(--bg-elev);
}
.theatre.mode-simulation{
  --accent:color-mix(in srgb,#2f7392 72%,var(--fg));
  --accent-hover:color-mix(in srgb,#255f7a 76%,var(--fg));
  --accent-ink:color-mix(in srgb,#286986 52%,var(--fg));
  --accent-soft:color-mix(in srgb,#6ba8c0 18%,var(--bg-elev));
  --accent-line:color-mix(in srgb,#5a9ab3 45%,var(--border-strong));
  --accent-fg:var(--bg-elev);
}
.theatre.mode-adventure{
  --accent:color-mix(in srgb,#3e7d4c 70%,var(--fg));
  --accent-hover:color-mix(in srgb,#2e6a3d 76%,var(--fg));
  --accent-ink:color-mix(in srgb,#2f6c3d 52%,var(--fg));
  --accent-soft:color-mix(in srgb,#82b487 18%,var(--bg-elev));
  --accent-line:color-mix(in srgb,#6da878 45%,var(--border-strong));
  --accent-fg:var(--bg-elev);
}
/* 材质：跑团是羊皮纸台面，酒馆是灯影暖光，模拟是仪器格栅，冒险是等高线走纸 */
.theatre.mode-tabletop .stage{
  background-color:var(--bg-elev);
  background-image:radial-gradient(circle at 1px 1px,color-mix(in srgb,#a7642d 17%,transparent) 1px,transparent 0);
  background-size:18px 18px;
}
.theatre.mode-tavern .stage{
  background-color:var(--bg-elev);
  background-image:
    radial-gradient(circle at 8% -2%,color-mix(in srgb,#e0a05e 16%,transparent),transparent 40%),
    radial-gradient(circle at 96% 8%,color-mix(in srgb,#c07845 11%,transparent),transparent 34%);
}
.theatre.mode-simulation .stage{
  background-color:var(--bg-elev);
  background-image:
    linear-gradient(color-mix(in srgb,#3a6f88 7%,transparent) 1px,transparent 1px),
    linear-gradient(90deg,color-mix(in srgb,#3a6f88 7%,transparent) 1px,transparent 1px);
  background-size:24px 24px;
}
.theatre.mode-adventure .stage{
  background-color:var(--bg-elev);
  background-image:repeating-linear-gradient(135deg,color-mix(in srgb,#3e7d4c 5%,transparent) 0 1px,transparent 1px 16px);
}
.theatre.mode-tavern .outcome,
.theatre.mode-simulation .outcome{
  display:grid;
  gap:12px;
  min-width:0;
  padding:0;
  border:0;
  border-radius:0;
  background:none;
}
.theatre.mode-tavern .outcome>*,
.theatre.mode-simulation .outcome>*{min-width:0}
.theatre.mode-simulation .outcome .sim-state{margin-top:0;padding-top:0;border-top:0}
.sim-end{display:grid;gap:3px;border:1px solid var(--accent-line);border-radius:11px;padding:12px 14px;background:color-mix(in srgb,var(--accent-soft) 60%,var(--bg-elev));color:var(--fg)}
.sim-end b{font-family:var(--font-serif);font-size:17px;color:var(--accent-ink)}
.sim-end span{font-size:12px;line-height:1.75;color:var(--fg-muted)}
.preview-declare{margin:0;padding:5px 8px;border-radius:7px;background:var(--bg-elev);border:1px dashed var(--accent-line);font-size:11px;color:var(--accent-ink);line-height:1.6}

/* 酒馆社交快捷键：只填输入框，不直接发送 */
.tavern-shortcuts{
  display:grid;
  gap:6px;
  min-width:0;
  padding:9px 10px;
  border:1px solid color-mix(in srgb,var(--accent-line) 70%,var(--border));
  border-radius:11px;
  background:color-mix(in srgb,var(--accent-soft) 45%,var(--bg-elev));
}
.tavern-shortcuts-head{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 8px}
.tavern-shortcuts-head small{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--accent-ink);font-weight:700}
.tavern-shortcuts-head span{font-size:10.5px;color:var(--fg-muted);line-height:1.6}
.tavern-shortcut-row{display:flex;flex-wrap:wrap;gap:6px;min-width:0}
.tavern-shortcut{
  display:inline-flex;
  flex-direction:column;
  align-items:flex-start;
  justify-content:center;
  gap:1px;
  min-width:0;
  min-height:42px;
  padding:6px 11px;
  text-align:left;
  font:inherit;
  cursor:pointer;
  color:var(--fg);
  background:var(--bg-elev);
  border:1px solid var(--border);
  border-radius:10px;
  transition:border-color .16s,background .16s,transform .16s;
}
.tavern-shortcut:hover:not(:disabled){border-color:var(--accent-line);transform:translateY(-1px)}
.tavern-shortcut:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.tavern-shortcut b{font-family:var(--font-serif);font-size:13px;color:var(--accent-ink)}
.tavern-shortcut small{font-size:9.5px;line-height:1.4;color:var(--fg-muted);font-weight:400}
.tavern-shortcut.is-picked{border-color:var(--accent);background:var(--accent-soft);box-shadow:inset 0 0 0 1px var(--accent)}

/* 冒险：岔路罗盘与三张选项卡的走法/风险/代价（旧行完全不渲染这些节点） */
.adventure-compass{
  display:flex;
  align-items:center;
  flex-wrap:wrap;
  gap:4px 8px;
  padding:7px 10px;
  border:1px solid var(--accent-line);
  border-radius:9px;
  background:color-mix(in srgb,var(--accent-soft) 60%,var(--bg-elev));
}
.adventure-compass b{font-family:var(--font-serif);font-size:12px;letter-spacing:.04em;color:var(--accent-ink)}
.adventure-compass b:before{content:"✦ ";font-size:10px}
.adventure-compass small{font-size:10.5px;color:var(--fg-muted);line-height:1.6}
.choice-card{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:5px 9px}
.choice-card .choice-state{grid-column:3;grid-row:1}
.choice-meta{display:flex;align-items:center;flex-wrap:wrap;gap:5px;grid-column:2 / -1;min-width:0}
.choice-approach{font-size:10px;font-weight:700;letter-spacing:.04em;color:var(--accent-ink)}
.choice-approach:before{content:"路线 · ";color:var(--fg-faint);font-weight:400}
.choice-risk{display:inline-flex;align-items:center;min-height:20px;padding:0 7px;border-radius:999px;font-size:9.5px;font-weight:700;border:1px solid var(--border);background:var(--bg-elev);color:var(--fg-muted)}
.choice-risk.risk-low{color:var(--ok,#2f7a5b);border-color:#9ccbb8;background:var(--ok-soft,#e6f5ee)}
.choice-risk.risk-mid{color:var(--warn);border-color:#d7b37c;background:var(--warn-soft,#fbf5e9)}
.choice-risk.risk-high{color:var(--danger,#a33);border-color:#e0b3ae;background:var(--danger-soft,#fae6e6)}
.choice-stakes{font-size:10.5px;line-height:1.6;color:var(--fg-muted);min-width:0}
.choice-stakes:before{content:"代价 · ";color:var(--fg-faint)}
.theatre.mode-adventure .choice-card{border-left:3px solid color-mix(in srgb,var(--accent) 55%,var(--border))}
.theatre.mode-adventure .choice-card.selected{border-left-color:var(--accent)}

@keyframes enter{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:translateY(0)}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes pulse{50%{opacity:.48;transform:scale(.82)}}
.spin{animation:spin 1s linear infinite}

@media(max-width:1040px){
  .review-tools{justify-content:flex-start}
}
@media(max-width:950px){
  .layout{grid-template-columns:236px minmax(0,1fr);gap:16px}
  .list{padding:14px}
  .topline{gap:10px}
  .stage{padding:20px}
  .dashboard-grid,.dashboard-grid.without-numbers{grid-template-columns:repeat(2,minmax(0,1fr))}
  .engine-protocol{grid-template-columns:1fr}
}
@media(max-width:760px){
  .theatre{padding:0 0 40px}
  .engine-hero{display:grid;gap:14px;padding:19px 18px;min-height:0;margin-bottom:14px}
  .engine-hero-actions{justify-content:space-between;align-items:center}
  .engine-status{text-align:left}
  .runtime-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
  .runtime-state{grid-column:span 2}
  .topline{flex-wrap:wrap;margin-bottom:12px}
  .back{max-width:50%}
  nav{width:100%;justify-content:flex-start}
  .topline h1{font-size:21px}
  .layout{display:block}
  .bill{min-height:112px;background-position:center 54%}
  .bill-inner{padding:13px 16px}
  .bill h2{font-size:20px}
  .bill-sub{display:none}
  aside{position:static;margin-bottom:14px;max-height:none}
  .watching .pick,.watching .premise,.watching .list>small,.watching .list>.btn,.watching .side-state,.watching .compact{display:none}
  .watching .list{display:flex;flex-direction:row;align-items:center;gap:8px;padding:11px 14px}
  .watching .list>.section-kicker{display:none}
  .watching .between{order:1;margin-left:auto;flex-shrink:0;gap:6px}
  .watching .between h3{display:none}
  .list{gap:8px}
  .roster{grid-template-columns:repeat(2,minmax(0,1fr));max-height:230px}
  .pick{gap:7px;padding:4px 0}
  button.pick{padding:7px}
  .pick svg{display:none}
  .seal{width:32px;height:32px;font-size:16px}
  .stage{padding:14px 13px 22px;border-radius:14px}
  .intro h2{font-size:22px}
  .place,.two{grid-template-columns:minmax(0,1fr)}
  .mode-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .mode-card:last-child{grid-column:span 2}
  .mode-head{display:grid;gap:3px}
  .mode-head small{text-align:left}
  .difficulty-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .difficulty-card{min-height:40px}
  .review{align-items:flex-start;flex-direction:column}
  .review h2{font-size:20px}
  .review-tools{justify-content:flex-start}
  .review-tools .btn{font-size:12px}
  .scene-title-card{padding:13px 14px 11px}
  .scene-title{font-size:22px}
  .line{gap:10px;margin:14px 0 0}
  .speaker-seal{width:36px;height:36px;font-size:16px}
  .move-action{font-size:14px}
  .speech{font-size:17px;padding-left:11px}
  .outcome{padding:14px}
  .check-result{align-items:flex-start}
  .preview-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .controls{align-items:flex-start}
  .buttons{margin-left:auto}
  .buttons .btn{min-height:42px}
  .roles button{padding:7px 14px;min-height:40px}
  .template-chip{min-height:40px;padding:7px 12px}
  .choice-card{min-height:44px}
  .link-btn{min-height:36px}
  .topline .btn,.topline .link-btn,.places-chips .link-btn,.branch-tree .link-btn,.checkpoints .link-btn,.branches .link-btn,.send-to-writing .link-btn{min-height:40px}
  .places-chips .link-btn{padding:6px 12px}
  .stage-toolbar{align-items:center}
  .immersive-toggle{min-height:40px}
  .stage-backstage{margin-top:22px}
  .engine-protocol{padding:12px}
  .progress-ms{margin-left:0}
  .session-error-actions .btn{min-height:40px}
  .sheet{padding:18px}
}
@media(max-width:520px){
  .dashboard-grid,.dashboard-grid.without-numbers{grid-template-columns:1fr}
  .dashboard-heading{display:grid;gap:4px}
  .dashboard-heading>small{margin:0}
  .hero-tags{gap:5px}
  .hero-tag{font-size:10px;padding:2px 7px}
  .scene-card-actions{align-items:flex-start;flex-direction:column}
  .progress-step{gap:5px}
  .engine-hero h2,.engine-hero .hero-title{font-size:25px}
}
@media(prefers-reduced-motion:reduce){
  .line,.check-result.reveal,.spin,.live-dot.running{animation:none !important}
  .seal,.pick,.mode-card,.difficulty-card,.template-chip,.choice-card,.roles button,.node,.budget-meter i,.engine-hero{transition:none !important}
  .mode-card:hover,.difficulty-card:hover,.choice-card:hover:not(:disabled),.node:hover:not(:disabled){transform:none !important}
}
@media(max-width:760px){
  .tavern-shortcuts{padding:8px;min-width:0}
  .tavern-shortcut{flex:1 1 100%;min-height:46px;padding:8px 11px}
  .tavern-shortcut small{font-size:10px}
  .adventure-compass{align-items:flex-start;padding:6px 8px}
  .adventure-compass small{flex-basis:100%}
  .choice-meta{gap:4px}
  .choice-card{padding:9px 10px}
  .sim-end{padding:11px 12px}
  .sim-end b{font-size:16px}
}
@media(max-width:520px){
  .theatre.mode-tavern .outcome,.theatre.mode-simulation .outcome{gap:10px}
  .choice-approach{flex-basis:100%}
  .choice-stakes{flex-basis:100%}
}
@media(prefers-reduced-motion:reduce){
  .tavern-shortcut,.tavern-shortcut:hover:not(:disabled){transition:none !important;transform:none !important}
  .tavern-shortcuts *,.adventure-compass *{animation:none !important;transition:none !important}
}
</style>
