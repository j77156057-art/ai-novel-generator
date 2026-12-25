<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, ref} from "vue";
import {useRoute, useRouter} from "vue-router";
import {ArrowRight, Check, ChevronLeft, CirclePlus, Feather, GitBranch, History, LoaderCircle, LockKeyhole, Play, Search, X} from "@lucide/vue";
import {api} from "@/api/client";
import type {CastMember, Lobby, Performance, PlayCheckpoint, TheatreCard, TheatreInput} from "@/api/theatre";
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

const route = useRoute();
const router = useRouter();
const pid = Number(route.params.id);
// 从分区首页（`/play/:sid`）进来时，把开演拿到的根回合回填给这一局。
// 没有 sid（旧的 `/play` 直链）时行为与改造前完全一致。
const sessionId = Number(route.params.sid);
const hasSession = Number.isFinite(sessionId) && sessionId > 0;
const room = ref<Lobby>();
const current = ref<Performance>();
const cast = ref<CastMember[]>([]);
const chapter = ref(1);
const place = ref("");
const conflict = ref("");
const mode = ref<"scene"|"adventure"|"tavern"|"tabletop"|"simulation">("scene");
const modeDescriptions: Record<string,string> = {
  scene:"作者可旁观，所有角色轮流行动。",
  tavern:"你持续扮演一个角色，专注对话与关系变化。",
  adventure:"你持续扮演一个角色，每回合获得三种可选行动。",
  tabletop:"你持续扮演一个角色，行动会经过一次公开检定。",
  simulation:"旁观一个六时段的局面，角色自主行动并消耗资源。",
};
const modeLabels: Record<string,string> = {
  scene:"角色剧场", tavern:"酒馆", adventure:"文字游戏", tabletop:"跑团", simulation:"模拟器",
};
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
const focus = ref("");
const filter = ref("");
const running = ref(false);
let retry: {signature:string; id:string} | undefined;
let planRetry: typeof retry;
function requestId(){
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("");
}
function applyTemplate(template: typeof openingTemplates[number]) {
  mode.value=template.mode;
  place.value=template.place;
  conflict.value=template.conflict;
}
let disposed = false;
onUnmounted(()=>{disposed=true; running.value=false;});

const groups = computed(()=>groupCards(room.value?.cards || []));
const visible = computed(()=>groups.value.filter(g=>g[0].name.toLowerCase().includes(search.value.trim().toLowerCase())));
const last = computed(()=>current.value?.rounds.at(-1));
const roundNumber = computed(()=>current.value?.rounds.length || 0);
const engineStatus = computed(()=>!current.value ? "待启动" : last.value?.end ? "本局已封存" : busy.value ? "世界引擎运行中" : "等待行动");
const engineTone = computed(()=>busy.value ? "running" : last.value?.end ? "sealed" : current.value ? "ready" : "idle");
const cardCount = computed(()=>room.value?.cards.length || 0);
const stateHint = computed(()=>last.value?.state || (current.value ? "角色、场景和规则已锁定，下一次行动将由世界引擎裁决。" : "先准备一组卡片，世界引擎会在开场时建立可恢复的运行状态。"));
const inventory = computed(()=>room.value?.card_inventory || []);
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
// —— B8：状态面板读**后端**投影（`world_state.objects`），前端不再自己折叠 ——
// 折叠（后写覆盖前写）只存在于 `play_world.aggregate()`；这里只分组 + 渲染。
const worldState = computed(()=>current.value?.world_state);
const worldGroups = computed(()=>stateGroups(worldState.value));
const worldCount = computed(()=>stateCount(worldState.value));
const characterStates = computed(()=>members.value.map(member=>{
  const item = worldGroups.value.character.find(entry=>entry.target===member.name);
  return {
    name: member.name,
    status: absent.value.has(member.name) ? "已离场" : "在场",
    text: item ? stateText(item) : "",
    sheet: item ? characterSheet(item) : {attributes:{}, skills:{}},
  };
}));
// —— B16：地图（无 `places` 时整段不渲染）——
// —— upgrade2（UC5 / UA9）：回合进度来自后端 `round.progress`（老回合没有 → 不渲染）——
const lastProgress = computed(()=>last.value?.progress || []);
// —— upgrade2（UC2）：物品栏来自 `world_state.objects.item/.resource` ——
const inventoryItems = computed(()=>{
  const objects = (worldState.value?.objects || {}) as Record<string, Record<string, any>>;
  const pick = (kind:string)=>{
    return Object.values(objects[kind] || {}).map((entry:any)=>{
      const after = entry?.after || {};
      const qty = typeof after.qty === "number" ? after.qty : null;
      return {
        name: String(entry?.target || after.name || ""),
        qty,
        unit: String(after.unit || "件"),
        owner: after.owner ? String(after.owner) : undefined,
        depleted: after.depleted === true,
        mixed: after.mixed === true || qty === null,
      };
    });
  };
  return [...pick("item"), ...pick("resource")];
});
const places = computed(()=>worldState.value?.places || null);
const reachable = computed(()=>{
  const data = places.value;
  if (!data) return [];
  const current = data.current || "";
  const node = data.nodes?.[current];
  if (node?.neighbors?.length) return node.neighbors;
  // 兜底全联通态：所有其它节点都可达
  return Object.keys(data.nodes || {}).filter(name=>name!==current);
});
const recentMoves = computed(()=>(places.value?.moves || []).slice(-3).reverse());
function goTo(name:string){
  // 只预填 action，**不自动发请求**（玩家自己再点行动）
  action.value = "去" + name;
}
// —— B18：一键送入正文 ——
function sendToWriting(roundId:number){
  void router.push({name:"workspace", params:{id:pid},
    query:{theatre_round:String(roundId)}});
}
// —— B7：分支树（≥3 层可读、节点可跳转）——
const branchNodes = computed(()=>flattenTree(branchTree(room.value?.history)));
const branchDepth = computed(()=>treeDepth(branchTree(room.value?.history)));
// —— B7：显式存档点（只有从分区首页进来、绑定了 session 才可用）——
const checkpoints = ref<PlayCheckpoint[]>([]);
const checkpointBusy = ref(false);
async function loadCheckpoints():Promise<void>{
  if (!hasSession) return;
  try { checkpoints.value = (await api.playSession(pid, sessionId)).session.checkpoints; }
  catch { /* 读不到存档点不阻塞排演 */ }
}
async function markCheckpoint(turnId:number):Promise<void>{
  if (!hasSession || checkpointBusy.value) return;
  checkpointBusy.value = true;
  try {
    const result = await api.addPlayCheckpoint(pid, sessionId, turnId, "第 "+turnId+" 回");
    checkpoints.value = result.session.checkpoints;
  } catch (err) {
    error.value = "存档点保存失败：" + errorText(err);
  } finally {
    checkpointBusy.value = false;
  }
}
const warning = computed(()=>{
  if (!current.value) {
    if (cast.value.length<2) return "请选 2 至 4 位人物";
    if (!Number.isInteger(chapter.value) || chapter.value<1 || chapter.value>9999) return "请填写有效章号";
    if (continuing.value && chapter.value<memorySource.value!.scene.chapter) return "不能把经历带回更早的章节";
    if (planWarnings.value.length) return planWarnings.value[0];
    const late = cast.value.find(c=>c.debut>chapter.value);
    if (late) return late.name+" 从第 "+late.debut+" 章出场";
    if (!place.value.trim() || !conflict.value.trim()) return "请写下地点和开场冲突";
  }
  if (player.value && !action.value.trim()) return "请写下你的行动";
  return "";
});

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
  player.value=name;
  action.value="";
  speech.value="";
  leave.value=false;
}
function clearMoves() {
  event.value="";
  control("");
  retry=undefined;
}
function startOver(){
  memorySource.value=undefined;
  keep.value=[];
  planKeep.value=[];
  current.value=undefined;
  cast.value=[];
  place.value=conflict.value=error.value=search.value="";
  chapter.value=1;
  mode.value="scene";
  clearMoves();
  window.scrollTo(0,0);
}
function prepare(ids:string[], planIds:string[]) {
  modal.value?.close();
  if (current.value) {
    const source=current.value;
    startOver();
    memorySource.value=source;
    chapter.value=source.scene.chapter;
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
  error.value="";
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
async function load() {
  await run("读取角色卡",async()=>{
    const data=await api.theatre(pid);
    room.value=data;
    const saved=window.history.state?.theatreRound;
    if (Number.isInteger(saved) && saved>0) {
      current.value=await api.performance(pid,saved);
    } else if (route.query.actor || route.query.card) {
      const card=data.cards.find(c=>c.key===route.query.card || (c.source===route.query.source && c.name===route.query.actor));
      if (card) {
        chapter.value=card.debut;
        toggle(card);
      } else error.value="邀请的卡未找到，请从名单重新选择。";
    } else if (data.history.length) {
      current.value=await api.performance(pid,data.history[0].id);
    }
  });
}
onMounted(async()=>{ await load(); await loadCheckpoints(); });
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
    current.value=await api.performance(pid,id);
    memorySource.value=undefined;
    keep.value=[];
    planKeep.value=[];
    window.history.replaceState({...window.history.state,theatreRound:id},"");
    clearMoves();
    await nextTick();
    panel.value?.scrollIntoView({block:"start"});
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
  mode.value=scene.mode || "scene";
  place.value=scene.place;
  conflict.value=scene.conflict;
  search.value="";
  clearMoves();
  error.value=scene.cast.some((c,i)=>updated[i]?.version!==c.version)
    ? "部分人物卡已变更。已载入现有版本，缺失的人物需重选，请核对后再开演。" : "";
  current.value=undefined;
  window.scrollTo(0,0);
}
async function play(count=1) {
  if (busy.value || warning.value || last.value?.end) return;
  running.value=count>1;
  await run("排演中",async()=>{
    for (let i=0;i<count;i++) {
      if (disposed || (i && !running.value)) break;
      const body: Omit<TheatreInput,"request_id"> = {
        event:event.value.trim(),
        ...(current.value ? {parent_id:current.value.summary.id} : {opening:{
          chapter:chapter.value,place:place.value.trim(),conflict:conflict.value.trim(),mode:mode.value,
          ...(continuing.value ? {continuity:{
            source:memorySource.value!.summary.id, keep:[...keep.value],
            ...(planKeep.value.length ? {plan_ids:[...planKeep.value]} : {}),
          }} : {}),
          seats:cast.value.map(({key,version,goal,secret,boundary})=>({key,version,goal,secret,boundary})),
        }}),
        ...(player.value ? {player:player.value,move:{action:action.value.trim(),speech:speech.value.trim(),leave:leave.value}} : {}),
      };
      const signature=JSON.stringify(body);
      if (signature!==retry?.signature) retry={signature,id:requestId()};
      busy.value=count>1 ? "连演 "+(i+1)+" / "+count : "人物行动与主持裁决中";
      const result=await api.playRound(pid,{...body,request_id:retry.id});
      if (disposed) break;
      const role=player.value;
      current.value=result;
      if (hasSession) {
        // 绑定失败（例如这一局已绑到别处）不打断排演：作者仍在演这一场。
        void api.bindPlaySession(pid,sessionId,result.summary.root).catch(()=>undefined);
      }
      memorySource.value=undefined;
      keep.value=[];
      planKeep.value=[];
      window.history.replaceState({...window.history.state,theatreRound:result.summary.id},"");
      room.value!.history=[result.summary,...room.value!.history.filter(r=>r.id!==result.summary.id)];
      clearMoves();
      if (role && !absent.value.has(role)) control(role);
      await nextTick();
      panel.value?.scrollIntoView({block:"start"});
      if (result.summary.end) break;
    }
  });
  running.value=false;
}
const ideas=[
  ["两难","两个人都答应过要保守秘密，此刻却只有说出真相才能帮到对方。"],
  ["误会","桌上有一件刚刚失而复得的东西。每个人都认为是对方拿走了它。"],
  ["告别","最后一班车快开了。有些话再不说，就得等到明年。"],
];
</script>

<template>
<div class="theatre">
  <ProjectNav :project-id="pid" />
  <header class="topline">
    <router-link :to="'/projects/'+pid" class="back"><ChevronLeft :size="16"/>{{room?.title || "写作台"}}</router-link>
    <div class="title-lockup"><h1>文游</h1><small>让角色自己活起来</small></div>
    <nav v-if="room">
      <button class="btn ghost" :disabled="!!busy" @click="show('history')"><History :size="16"/>排演记录</button>
      <button v-if="current" class="btn" :disabled="!!busy" @click="startOver"><CirclePlus :size="16"/>另开一场</button>
      <router-link v-else class="btn" :to="'/projects/'+pid+'/cards'">管理角色卡</router-link>
    </nav>
  </header>
  <section class="engine-hero" aria-labelledby="play-title">
    <div class="engine-hero-copy">
      <div class="eyebrow"><span class="live-dot" :class="engineTone"></span>世界引擎 · 文游工作区</div>
      <h1 id="play-title">让故事自己运行</h1>
      <p>卡片定义世界，行动改变状态，Agent 在幕后负责推理、检定与连续性。你只需要选择要做什么。</p>
    </div>
    <div class="engine-hero-actions">
      <div class="engine-status" :class="engineTone"><span>{{engineStatus}}</span><small>{{current ? '第 '+roundNumber+' 回合' : '尚未开局'}}</small></div>
      <router-link class="btn hero-card-link" :to="'/projects/'+pid+'/cards'">管理卡片 <ArrowRight :size="14"/></router-link>
    </div>
  </section>
  <section class="runtime-strip" aria-label="文游引擎状态">
    <div class="runtime-item"><span class="runtime-icon">◈</span><div><small>当前模式</small><b>{{current ? modeLabels[current.scene.mode || 'scene'] : modeLabels[mode]}}</b></div></div>
    <div class="runtime-item"><span class="runtime-icon">⌁</span><div><small>场景</small><b>{{current?.scene.place || place || '等待开场'}}</b></div></div>
    <div class="runtime-item"><span class="runtime-icon">◎</span><div><small>在场角色</small><b>{{current ? present.length+' 人' : cast.length+' / 4 已选'}}</b></div></div>
    <div class="runtime-item"><span class="runtime-icon">▣</span><div><small>可用卡片</small><b>{{cardCount}} 张</b></div></div>
    <div class="runtime-state"><small>引擎状态</small><span>{{stateHint}}</span></div>
  </section>
  <section v-if="room?.engine" class="model-transparency" :class="{fallback: room.engine.is_fallback}">
    <span class="model-pulse" :class="{fallback: room.engine.is_fallback}"></span>
    <div><b>{{room.engine.is_fallback ? '当前为离线模板模式' : '世界引擎已连接真实模型'}}</b><small>{{room.engine.label}} · {{room.engine.model}}</small></div>
    <router-link v-if="room.engine.is_fallback" to="/settings" class="link-btn">去配置模型</router-link>
    <small v-else class="model-note">每回合将产生真实模型调用</small>
  </section>
  <section v-if="current" class="state-dashboard" aria-label="当前世界状态">
    <div class="dashboard-heading"><div><div class="section-kicker">运行快照 · 第 {{roundNumber}} 回</div><h2>当前世界状态</h2></div><small>{{worldCount}} 个状态对象已追踪</small></div>
    <div class="dashboard-grid">
      <article class="state-card characters-card"><div class="state-card-head"><span class="state-symbol">◉</span><b>角色</b><small>{{present.length}} 人在场</small></div><div class="character-state-list"><div v-for="item in characterStates" :key="item.name" class="character-state-row"><span class="mini-seal">{{item.name[0]}}</span><div><b>{{item.name}}</b><small>{{item.status}}{{item.text ? ' · '+item.text : ''}}</small></div></div></div></article>
      <article class="state-card numbers-card"><div class="state-card-head"><span class="state-symbol">◎</span><b>数值</b><small>{{characterStates.length}} 名角色</small></div><StatPanel v-for="item in characterStates" :key="'stat-'+item.name" :character="item.name" :attributes="item.sheet.attributes" :skills="item.sheet.skills" :unlocked="!absent.has(item.name)" /></article>
      <article class="state-card items-card"><div class="state-card-head"><span class="state-symbol">▣</span><b>物品栏</b><small>{{inventoryItems.length}} 项</small></div><ItemGrid v-if="inventoryItems.length" :items="inventoryItems" /></article>
      <article class="state-card"><div class="state-card-head"><span class="state-symbol">↔</span><b>关系</b><small>{{worldGroups.relationship.length}} 项</small></div><div v-if="worldGroups.relationship.length" class="state-change-list"><div v-for="item in worldGroups.relationship" :key="item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">关系会在可观察的行动后更新。</p></article>
      <article class="state-card"><div class="state-card-head"><span class="state-symbol">◇</span><b>资源与道具</b><small>{{worldGroups.resource.length+worldGroups.item.length}} 项</small></div><div v-if="worldGroups.resource.length || worldGroups.item.length" class="state-change-list"><div v-for="item in [...worldGroups.resource,...worldGroups.item]" :key="item.kind+item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">还没有公开资源变化。</p></article>
      <article class="state-card"><div class="state-card-head"><span class="state-symbol">⌁</span><b>规则与场景</b><small>{{worldGroups.rule.length+worldGroups.scene.length}} 项</small></div><div v-if="worldGroups.rule.length || worldGroups.scene.length" class="state-change-list"><div v-for="item in [...worldGroups.rule,...worldGroups.scene]" :key="item.kind+item.target" class="state-change-item"><b>{{item.target}}</b><span>{{stateText(item)}}</span></div></div><p v-else class="state-empty">规则卡会在满足条件时留下记录。</p></article>
    </div>
  </section>
  <section class="engine-protocol" aria-label="引擎运行协议">
    <div class="protocol-lead"><span class="protocol-mark">✦</span><div><b>幕后运行协议</b><small>你看到的是结果，复杂工作由引擎自动完成</small></div></div>
    <div v-if="lastProgress.length" class="protocol-track" data-testid="round-progress">
      <template v-for="(step, index) in lastProgress" :key="step.key">
        <em v-if="index">→</em>
        <span><i>{{ String(step.step).padStart(2, '0') }}</i>{{ step.label }}<small> {{ step.ms }}ms</small></span>
      </template>
    </div>
    <div v-if="inventory.length" class="inventory"><span v-for="item in inventory" :key="item.kind" class="inventory-chip"><b>{{item.enabled}}</b> {{item.label}}</span></div>
  </section>
  <div v-if="!room">
    <p v-if="error" role="alert">{{error}} <button class="btn" @click="load">重新加载</button></p>
    <p v-else role="status">正在读取作品中的角色…</p>
  </div>
  <template v-else>
    <div class="layout">
      <aside :class="{watching:current}">
        <div class="bill">
          <div class="bill-inner">
            <span>第 {{current?.scene.chapter || chapter || '—'}} 章　 /　{{current ? last?.end ? '已落幕':'排演中' : '开场前'}}</span>
            <h2>{{current?.scene.place || place || '这一幕，谁在场？'}}</h2>
          </div>
        </div>
        <div v-if="!current" class="list">
          <div class="section-kicker">第一步 · 组装世界</div>
          <div class="between"><h3>挑选人物</h3><small>已选 {{cast.length}} / 4</small></div>
          <label v-if="groups.length>4" class="find"><Search :size="15"/><input type="search" v-model="search" aria-label="查找人物" placeholder="查找人物"/></label>
          <div class="roster">
            <button v-for="([c,...others],idx) in visible" :key="c.key" class="pick"
              :aria-pressed="!!byName(c.name)" :disabled="!!busy || (!byName(c.name) && cast.length>=4)" @click="toggle(c)">
              <span class="seal" :data-i="idx%4">{{c.name[0]}}</span>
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
          <div class="between"><h3>本场人物</h3><button class="link-btn" @click="show('cast')">查看底牌</button></div>
          <p class="compact">{{present.map(c=>c.name).join('、') || '全员离场'}}</p>
          <div v-for="(c,i) in members" :key="c.key" class="pick" :class="{gone:absent.has(c.name)}">
            <span class="seal" :data-i="i">{{c.name[0]}}</span>
            <span class="bio"><b>{{c.name}}</b><small>{{c.source}}</small></span>
            <small>{{absent.has(c.name)?'已离场':c.name===player?'你扮演':'在场'}}</small>
          </div>
          <div class="side-state"><small>公开冲突</small><p class="premise">{{current.scene.conflict}}</p>
            <div v-if="current.scene.engine_cards?.length" class="loaded-cards"><small>本场已加载卡片</small><span v-for="card in current.scene.engine_cards" :key="card.id" class="loaded-card" :title="card.title">{{card.title}}</span></div>
          </div>
          <small>沿用开场时的角色卡。每人只读自己的档案、记忆和台前经过。</small>
          <button class="btn" :disabled="!!busy" @click="restage">调整开场再演</button>
        </div>
      </aside>
      <main class="stage">
        <section v-if="continuing" class="bridge">
          <div class="between">
            <b>续接第 {{memorySource!.scene.chapter}} 章 · {{memorySource!.scene.place}}</b>
            <button class="link-btn" :disabled="!!busy" @click="cancelContinuation">返回原场</button>
          </div>
          <p>已选 {{keep.length}} 条记忆、{{planKeep.length}} 项计划。开演后保存，每人只读自己的部分。</p>
          <p v-if="dormant" class="sleep">{{dormant}} 条记忆因原卡缺席或版本改变暂存，本场无人能读取。</p>
          <p v-for="msg in planWarnings" :key="msg" class="sleep" role="alert">{{msg}}</p>
          <button class="link-btn" :disabled="!!busy" @click="showMemory(!!planKeep.length)">修改转场选择</button>
        </section>
        <fieldset v-if="!current" :disabled="!!busy" class="setting">
          <div class="intro">
            <div class="section-kicker">第二步 · 设定初始状态</div>
            <h2>{{continuing?'再相遇时，局面有何不同？':'把规则交给世界引擎'}}</h2>
            <p>只需提供公开条件和少量约束。人物目标、反应顺序、关系变化和后果会在每回合自动推理并留下可追溯记录。</p>
            <div class="template-row" aria-label="快速开局模板"><small>快速开局</small><button v-for="template in openingTemplates" :key="template.key" type="button" class="template-chip" @click="applyTemplate(template)">{{template.label}}</button></div>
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
                :class="{selected: mode===option.value}" :aria-pressed="mode===option.value" @click="mode=option.value">
                <span class="mode-glyph">{{option.glyph}}</span><b>{{option.label}}</b><small>{{option.detail}}</small>
              </button>
            </div>
          </section>
          <label>眼前的冲突 <small>在场的人都知道</small>
            <textarea class="input" v-model="conflict" rows="3" maxlength="600" placeholder="谁必须在什么时候做出什么选择？如果不做，会失去什么？"/>
          </label>
          <div class="ideas">灵感
            <button v-for="[label,text] in ideas" :key="label" class="link-btn" @click="conflict=text">{{label}}</button>
          </div>
          <details v-if="chosenPlans.length" class="signals">
            <summary>从计划找开场灵感 <small>仅作者可见</small></summary>
            <p>这些迹象还没发生。添加到冲突后，所有人都会看到，可以继续改写。</p>
            <div v-for="p in chosenPlans" :key="p.id">
              <p><b>{{p.owner}}</b>　{{p.signal}}</p>
              <button class="link-btn" :disabled="conflict.includes(p.signal) || (conflict+'\n'+p.owner+'：'+p.signal).trim().length>600"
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
          <template v-else>
          <div class="between bridge" v-if="current.scene.previous">
            <button class="link-btn" :disabled="!!busy" @click="open(current.scene.previous.id)">
              <ChevronLeft :size="15"/>第 {{current.scene.previous.chapter}} 章 · {{current.scene.previous.place}}
            </button>
            <button class="link-btn" @click="show('cast')">承接 {{retained.length}} 条记忆 · {{chosenPlans.length}} 项计划</button>
          </div>
          <div class="between review">
            <div><div class="section-kicker">事件轨迹 · 可恢复</div><h2>台前经过</h2></div>
            <span class="tag accent">{{modeLabels[current.scene.mode || "scene"]}}</span>
            <button v-if="current.recollections?.length" class="btn remember" :disabled="!!busy" @click="showMemory()">带记忆转场</button>
            <button class="btn backstage" :disabled="!!busy" @click="showMemory(true)"><LockKeyhole :size="14"/>幕后计划{{current.plans?.length?' · '+current.plans.length:''}}</button>
            <button class="btn compare" v-if="siblings.length" :disabled="!!busy" @click="compare(siblings[0].id)"><GitBranch :size="15"/>对照走向</button>
            <button class="btn" @click="show('excerpt')" :disabled="!!busy"><Feather :size="15"/>摘录去讨论</button>
          </div>
          <details v-for="(r,i) in current.rounds.slice(0,-1)" :key="r.id" class="older">
            <summary>第 {{i+1}} 回 <small>{{r.consequence}}</small></summary>
            <p v-if="r.event">{{r.event}}</p>
            <p v-for="m in r.moves" :key="m.name"><b>{{m.name}}</b>　{{m.action}} {{m.speech ? '「'+m.speech+'」':''}} {{m.leave?'（离场）':''}}</p>
            <p>{{r.consequence}}</p>
            <button class="link-btn" :disabled="!!busy" @click="open(r.id)">回到此处另演 →</button>
          </details>
          <div ref="panel" class="current" v-if="last">
            <article :key="last.id">
              <div class="between">
                <h3>第 {{current.rounds.length}} 回</h3>
                <button v-if="current.summary.parent_id" class="link-btn" :disabled="!!busy" @click="open(current.summary.parent_id)">
                  <GitBranch :size="14"/>回上轮另演
                </button>
              </div>
              <p v-if="last.event" class="event">{{last.event}}</p>
              <div class="line" v-for="(m,i) in last.moves" :key="m.name" :style="{'--n':i}">
                <span class="seal" :data-i="members.findIndex(c=>c.name===m.name)">{{m.name[0]}}</span>
                <div>
                  <b>{{m.name}}</b><small v-if="m.name===last.player">　你扮演</small><small v-if="m.leave">　已离场</small>
                  <p>{{m.action}}</p><blockquote v-if="m.speech">{{m.speech}}</blockquote>
                </div>
              </div>
              <section class="outcome">
                <small>局势变化</small><p>{{last.consequence}}</p>
                <h3>{{last.hook}}</h3>
                <div v-if="last.check" class="check-result" data-testid="check-result"
                     :class="{success:last.check.success, reveal:true}">
                  检定 {{last.check.roll}} / {{last.check.difficulty}} · {{last.check.success?'通过':'未通过'}}
                </div>
                <div class="sim-state"><small>世界引擎状态</small>{{last.state || stateHint}}</div>
                <div v-if="last.changes?.length" class="change-ledger">
                  <small>状态变化</small>
                  <div v-for="change in last.changes" :key="change.kind+'-'+change.target+'-'+change.after" class="change-row">
                    <span class="change-kind">{{change.kind==='resource'?'资源':change.kind==='relationship'?'关系':change.kind==='character'?'角色':change.kind==='item'?'道具':change.kind==='rule'?'规则':'场景'}}</span>
                    <b>{{change.target}}</b><span v-if="change.before" class="change-before">{{change.before}}</span><span class="change-arrow">→</span><span>{{change.after}}</span>
                  </div>
                </div>
                <div v-if="last.choices?.length" class="choices">
                  <small>你可以尝试</small>
                  <button v-for="choice in last.choices" :key="choice" class="link-btn" :disabled="!!busy || !player"
                    @click="action=choice">{{choice}}</button>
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
            <button v-for="r in room.history.filter(r=>r.previous_id===last?.id)" :key="r.id" class="link-btn" :disabled="!!busy" @click="open(r.id)">#{{r.id}}　{{r.place}} →</button>
          </div>
          <div v-if="branches.length" class="branches">
            <small>已有的后续 · 继续演会保留这些分支</small>
            <button v-for="r in branches" :key="r.id" class="link-btn" :disabled="!!busy" @click="open(r.id)">#{{r.id}}　{{r.hook}}</button>
          </div>
          <!-- B7：分支树（≥3 层可读、节点可跳转） -->
          <section v-if="branchNodes.length" class="branch-tree" data-testid="branch-tree" aria-label="分支树">
            <div class="branch-tree-head">
              <small>分支树 · {{branchNodes.length}} 个节点 · {{branchDepth}} 层</small>
              <button v-if="hasSession" class="link-btn" type="button" :disabled="checkpointBusy || !!busy"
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
          <!-- B16：地点面板（本场没有 `places` → 整段不渲染） -->
          <section v-if="places" class="places-panel" data-testid="places-panel" aria-label="地点">
            <div class="places-head">
              <small>地点 · 当前在「{{places.current || "未知"}}」</small>
              <small v-if="places.adjacency === 'fallback_fully_connected'">未声明相邻关系（全联通）</small>
            </div>
            <PlaceMap :places="places" :reachable="reachable" :busy="!!busy" @go="goTo" />
            <div v-if="reachable.length" class="places-chips">
              <button v-for="name in reachable" :key="name" type="button" class="link-btn"
                      data-testid="place-chip" :disabled="!!busy" @click="goTo(name)">去{{name}}</button>
            </div>
            <ul v-if="recentMoves.length" class="places-moves" data-testid="places-moves">
              <li v-for="move in recentMoves" :key="move.turn_id + '-' + move.seq">
                {{move.origin_from}} → {{move.to}}（代价 {{move.cost}}）
                <span v-if="!move.accepted">未成行：{{move.reject_reason}}</span>
              </li>
            </ul>
          </section>
          <!-- B18：一键送入正文 -->
          <div v-if="current" class="send-to-writing">
            <button class="link-btn" type="button" data-testid="theatre-to-writing"
                    :disabled="!!busy" @click="sendToWriting(current.summary.id)">送入正文</button>
          </div>
          <!-- B7：显式存档点（可从存档点继续；不继承存档点之后的变更） -->
          <section v-if="hasSession && checkpoints.length" class="checkpoints" data-testid="checkpoints" aria-label="存档点">
            <small>存档点 · 从这里继续不会带上之后的变更</small>
            <button v-for="mark in checkpoints" :key="mark.turn_id" class="link-btn" type="button"
                    :disabled="!!busy" @click="open(mark.turn_id)">#{{mark.turn_id}}　{{mark.label || '存档点'}} →</button>
          </section>
        </template>
        <div v-if="error" role="alert" class="notice err">{{error}}
          <router-link v-if="error.includes('模型')" to="/settings">模型设置</router-link>
          <button v-if="error.includes('重新加载')" class="link-btn" @click="refreshCards">重新加载</button>
        </div>
        <div v-if="last?.end" class="end">本场落幕　·　{{last.reason}}。可带记忆转场，或回到任意上一轮。</div>
        <section v-else class="director">
          <fieldset :disabled="!!busy">
            <div class="roles" role="group" aria-label="我来扮演">
              <button :aria-pressed="!player" @click="control('')">旁观</button>
              <button v-for="c in present" :key="c.key" :aria-pressed="player===c.name" @click="player!==c.name&&control(c.name)">扮演{{c.name}}</button>
            </div>
            <div v-if="player" class="act">
              <div class="two">
                <label>你的行动<input v-model="action" class="input" maxlength="300" placeholder="这一回合由你先行动"/></label>
                <label>你的台词<input v-model="speech" class="input" maxlength="300" placeholder="留空表示沉默"/></label>
              </div>
              <label><input type="checkbox" v-model="leave"/> 行动后离场</label>
            </div>
            <label v-if="current">改变局势 <small>可选，所有人可见</small>
              <input v-model="event" class="input" maxlength="300" placeholder="例：门外传来一阵急促的敲门声。"/>
            </label>
          </fieldset>
          <div class="between controls">
            <small v-if="busy" role="status"><LoaderCircle class="spin" :size="15"/>{{busy}}</small>
            <small v-else>{{warning || '每场最多 '+room.limit+' 回 · 不改正文和角色卡'}}</small>
            <button v-if="running" class="btn" @click="running=false">本轮后停止</button>
            <div v-else class="buttons">
              <button v-if="!player" class="btn ghost" :disabled="!!busy || !!warning" @click="play(3)">连演三回</button>
              <button class="btn primary" :disabled="!!busy || !!warning" @click="play()">
                <Play v-if="!current" :size="14"/>{{current ? branches.length?'另演一版':'演下一回' : '开演'}}<ArrowRight v-if="current" :size="15"/>
              </button>
            </div>
          </div>
        </section>
      </main>
    </div>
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
          <button class="btn ghost" aria-label="关闭" @click="modal?.close()"><X :size="17"/></button>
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
          <button class="btn" :disabled="!!busy" @click="open(alternative.summary.id)">切到乙版</button>
          <button class="btn primary" :disabled="!!busy" @click="show('pair')">摘录两版去讨论</button>
        </div>
      </div>
      <div class="sheet" v-else>
        <div class="between">
          <h2>{{sheet==='history'?'排演记录':'开场时的底牌'}}</h2>
          <button class="btn ghost" aria-label="关闭" @click="modal?.close()"><X :size="17"/></button>
        </div>
        <template v-if="sheet==='history'">
          <input class="input" aria-label="筛选已加载排演" placeholder="按地点、悬念筛选已加载排演" v-model="filter"/>
          <p v-if="!filteredHistory?.length">暂无匹配记录</p>
          <button v-for="r in filteredHistory" :key="r.id" class="record" :aria-current="r.id===last?.id" :disabled="!!busy" @click="open(r.id)">
            <small>#{{r.id}}　{{r.parent_id?'接 #'+r.parent_id:r.previous_id?'转场自 #'+r.previous_id:'开场'}}　·　第 {{r.number}} 回 {{r.end?'· 已落幕':''}}</small>
            <b>{{r.place}}</b>{{r.hook}}
          </button>
          <p v-if="error" role="alert">{{error}}</p>
          <button v-if="room.before" class="btn" :disabled="!!busy" @click="more">更早的回合</button>
        </template>
        <template v-else>
          <p class="premise">{{current?.scene.conflict}}</p>
          <button class="btn" :disabled="!!busy" @click="modal?.close(); restage()">调整开场再演</button>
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
              <button class="link-btn" :disabled="!!busy" @click="open(m.evidence_turn||m.turn)">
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
.theatre{max-width:1140px;margin:auto;overflow-wrap:anywhere}
.engine-hero{display:flex;justify-content:space-between;gap:24px;align-items:flex-end;margin:0 0 14px;padding:26px 30px;border:1px solid #285d5b;border-radius:16px;color:#fffaf0;background:radial-gradient(circle at 82% 18%,#337b7040,transparent 28%),linear-gradient(125deg,#123c41,#1c5557 55%,#234b4a);box-shadow:0 16px 34px #153f4324;overflow:hidden;position:relative}
.engine-hero:after{content:"";position:absolute;inset:auto -8% -75% 35%;height:180px;border:1px solid #c8ead326;border-radius:50%;transform:rotate(-8deg);pointer-events:none}
.engine-hero-copy{max-width:620px;position:relative;z-index:1}.engine-hero h1{font-family:var(--font-serif);font-size:clamp(29px,4vw,44px);letter-spacing:.02em;margin:8px 0 6px}.engine-hero p{color:#d9ece6;max-width:60ch;line-height:1.75;margin:0;font-size:14px}.eyebrow{display:flex;align-items:center;gap:8px;color:#b7ddd3;font-size:11px;letter-spacing:.14em;text-transform:uppercase}.live-dot{width:7px;height:7px;border-radius:50%;background:#9cc6b8;box-shadow:0 0 0 4px #9cc6b82b}.live-dot.ready{background:#a9e3b1;box-shadow:0 0 0 4px #a9e3b126}.live-dot.running{background:#ffd38b;box-shadow:0 0 0 4px #ffd38b2b;animation:pulse 1.1s ease-in-out infinite}.live-dot.sealed{background:#d2b78d}.engine-hero-actions{display:flex;align-items:flex-end;gap:12px;position:relative;z-index:1}.engine-status{display:grid;gap:2px;text-align:right;color:#e8f4ee}.engine-status span{font-size:13px;font-weight:700}.engine-status small{color:#b7ddd3;font-size:11px}.hero-card-link{border-color:#b7ddd366;color:#fffaf0;background:#ffffff12}.hero-card-link:hover{background:#ffffff20}
.runtime-strip{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr)) minmax(220px,2fr);gap:1px;margin-bottom:18px;border:1px solid var(--border);border-radius:12px;overflow:hidden;background:var(--border);box-shadow:var(--shadow-sm)}.runtime-item,.runtime-state{display:flex;align-items:center;gap:10px;padding:13px 14px;background:var(--bg-elev);min-width:0}.runtime-item small,.runtime-state small{display:block;font-size:10px;letter-spacing:.08em;color:var(--fg-faint);text-transform:uppercase}.runtime-item b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:13px}.runtime-icon{display:grid;place-items:center;width:27px;height:27px;flex:none;border-radius:8px;color:var(--accent-ink);background:var(--accent-soft);font-size:15px}.runtime-state{display:block;background:linear-gradient(120deg,var(--bg-elev),var(--accent-soft))}.runtime-state span{display:block;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--fg-muted);font-size:12px}.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}.side-state{margin-top:2px}.side-state>small{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--fg-faint)}
.topline,.between,.buttons,nav,.back,.roles,.ideas,.find,.line,.pick,.private h3,.controls small,.link-btn{
  display:flex;align-items:center;gap:10px
}
.topline{margin:0 0 22px;gap:20px}
.topline h1,.theatre h2,.theatre h3,.seal,.bio b,blockquote,.premise{font-family:var(--font-serif)}
.topline h1{font-size:25px}
.title-lockup{display:flex;align-items:baseline;gap:10px}.title-lockup small{font-size:12px;color:var(--fg-muted);font-weight:500}
nav{margin-left:auto;gap:6px}
.back{max-width:30%;font-size:13px;color:var(--fg-muted);gap:4px}
.between{justify-content:space-between;flex-wrap:wrap}
.layout{display:grid;grid-template-columns:286px minmax(0,1fr);align-items:start;gap:30px}
aside,.stage{min-width:0;background:var(--bg-elev);border:1px solid var(--border);border-radius:12px;box-shadow:var(--shadow-sm)}
aside{position:sticky;top:74px;overflow:auto;max-height:calc(100vh - 92px)}
.compact{display:none}
.bill{min-height:178px;display:flex;align-items:end;color:#fff9e5;background:linear-gradient(0deg,#0b2629eb,transparent 86%),url(/bindings/harbour.webp) center 61% /cover}
.bill-inner{padding:24px 22px 20px}
.bill span{font-size:12px;letter-spacing:.12em}
.bill h2{font-size:25px;line-height:1.4;margin-top:7px;white-space:pre-line}
.list{padding:20px;display:grid;gap:13px}
h3{font-size:17px}
small,.muted,.ideas,.profile,p,.find input{color:var(--fg-muted);line-height:1.75}
small,.ideas{font-size:12px;font-weight:400}
p{margin:6px 0 0;font-size:14px;white-space:pre-line}
.roster{max-height:43vh;overflow:auto;padding:3px;display:grid;gap:3px}
.pick,.record,.roles button{font:inherit;cursor:pointer;color:inherit;background:none;border:1px solid transparent;text-align:left;padding:0}
.pick{padding:10px 0;width:100%;min-width:0;border-radius:8px}
button.pick{padding:10px 8px;transition:background .18s}
button.pick:hover,.record:hover{background:var(--bg-sunken)}
button.pick[aria-pressed=true],.record[aria-current=true]{border-color:var(--accent-line);color:var(--accent-ink);background:var(--accent-soft)}
.seal{width:36px;height:36px;flex:none;display:grid;place-items:center;border-radius:48% 46% 52% 42%;color:#fffaf0;background:#2d6962;font-size:18px}
.seal[data-i="1"]{background:#a0503f;border-radius:43% 52% 49% 51%}
.seal[data-i="2"]{background:#4b647f}
.seal[data-i="3"]{background:#856035}
.bio{flex:1;min-width:0}
.bio b{font-size:16px}
.bio small,.older summary small,.private summary small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}
.gone,button:disabled{opacity:.58;cursor:default}
.find{background:var(--bg-sunken);padding:7px 11px;border-radius:6px;color:var(--fg-muted)}
.find input{background:none;border:none;min-width:0;width:100%}
.premise{font-size:16px;line-height:1.95;color:var(--fg);padding:16px 0 0;border-top:1px solid var(--border)}
.stage{padding:30px clamp(22px,3.5vw,54px)}
fieldset{min-width:0;border:0;padding:0;margin:0}
.setting,.act,.director fieldset{display:grid;gap:18px}
.intro small,.outcome small{letter-spacing:.16em;font-weight:600;color:var(--accent-ink)}
.intro h2{font-size:28px;margin:8px 0}
.place,.two{display:grid;gap:14px;grid-template-columns:116px minmax(0,1fr)}
.two{grid-template-columns:repeat(2,minmax(0,1fr))}
label{display:block;min-width:0;font-size:13px;font-weight:600}
label small{margin-left:8px}
.input{display:block;width:100%;min-width:0;font-size:14px;font-weight:400;line-height:1.75;margin-top:6px;resize:vertical}
.ideas{margin-top:-12px;gap:16px}
.ideas .link-btn,.list .link-btn,.current .link-btn{font-size:13px}
.private{border-top:1px solid var(--border);padding-top:20px}
.private>p{font-size:13px;margin-bottom:14px}
.blank{padding:18px;background:var(--bg-sunken);border-radius:6px;text-align:center}
details{border-top:1px solid var(--border)}
summary{cursor:pointer;padding:14px 0;line-height:1.8;font-weight:600}
.private summary small,.older summary small{display:inline-block;vertical-align:bottom;max-width:65%;margin-left:10px;line-height:25px}
.private details[open]{padding-bottom:14px}
.profile{border:0}
.profile summary{font-size:13px;padding:0;font-weight:400}
.private details>label,.private .two,.profile{margin:0 0 10px}
.review{margin-bottom:16px}
.review h2{font-size:24px}
.bridge{background:var(--accent-soft);border-radius:8px;padding:12px 16px;margin-bottom:16px}
.mode-select{display:grid;gap:10px}.mode-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px}.mode-head label{font-size:13px}.mode-head small{font-size:12px;text-align:right}
.mode-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}
.mode-card{display:grid;gap:5px;min-height:92px;padding:11px 10px;text-align:left;color:var(--fg);background:var(--bg-sunken);border:1px solid var(--border);border-radius:10px;cursor:pointer;transition:transform .18s ease,background .18s ease,border-color .18s ease,box-shadow .18s ease}
.mode-card:hover{transform:translateY(-2px);border-color:var(--accent-line);box-shadow:var(--shadow-sm)}
.mode-card.selected{background:var(--accent-soft);border-color:var(--accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent) 15%,transparent)}
.mode-card b{font-size:13px}.mode-card small{font-size:11px;line-height:1.45}.mode-glyph{font-size:19px;color:var(--accent-ink);font-family:var(--font-serif)}
.mode-select small{font-weight:400}
.bridge p{font-size:13px;margin:4px 0 8px}
.bridge .sleep{color:var(--warn)}
.signals{border:1px solid var(--border);border-radius:8px;padding:0 16px}
.signals small{margin-left:8px}
.signals>div{padding:10px 0 14px}
.signals button{font-size:13px;margin-top:6px}
.remember{margin-left:auto;background:var(--accent-soft);color:var(--accent-ink);border-color:var(--accent-line)}
.ledger{margin:22px 0}
.ledger>div{border-left:2px solid var(--accent-line);margin:14px 0;padding-left:14px}
.ledger button{font-size:12px;text-align:left;margin-top:6px}
dialog.wide{width:min(940px,94vw)}
.before{margin:14px 0}
.variants{margin:20px 0}
.variants article{display:flex;flex-direction:column;gap:10px;padding:20px;background:var(--bg-sunken);border-radius:8px;border-top:3px solid var(--accent)}
.variants article+article{border-color:var(--warn)}
.variants article div{margin-top:auto;padding-top:14px;border-top:1px solid var(--border-strong)}
.variants article div p{color:var(--fg)}
.older[open]{padding-bottom:18px}
.older button{margin-top:14px}
.current{scroll-margin-top:80px}
.current .between{border-top:1px solid var(--border);padding:19px 0 0}
.current h3{font-size:16px}
.event{font-style:italic;margin-top:15px}
.line{align-items:flex-start;gap:16px;margin:25px 0;animation:enter .4s ease both;animation-delay:calc(var(--n) * .12s)}
.line p{font-size:15px;line-height:1.9}
@media (max-width:760px){.mode-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.mode-card:last-child{grid-column:span 2}.mode-head{display:grid;gap:3px}.mode-head small{text-align:left}}
blockquote{margin:6px 0 0;font-size:19px;line-height:1.9;white-space:pre-line}
.outcome{padding:18px 22px;background:linear-gradient(115deg,var(--accent-soft),var(--bg-sunken));border-radius:8px}
.outcome p{color:var(--fg);line-height:1.9}
.outcome h3{margin-top:10px;line-height:1.8;color:var(--accent-ink)}
.check-result{margin-top:12px;color:var(--warn)}
.check-result.success{color:var(--ok,var(--accent-ink))}
/* 检定结算揭示（upgrade2 / U-C / UC4）：只动 transform/opacity，数字始终在 DOM 里 */
.check-result.reveal{animation:check-reveal var(--dur-4) var(--ease-out) 1}
@keyframes check-reveal{0%{opacity:0;transform:scale(.96)}60%{opacity:1;transform:scale(1.02)}100%{opacity:1;transform:scale(1)}}
.sim-state{margin-top:12px;padding-top:10px;border-top:1px dashed var(--border);font-size:14px}
.sim-state small{display:block}
.change-ledger{margin-top:13px;padding-top:11px;border-top:1px dashed var(--border)}.change-ledger>small{display:block;margin-bottom:7px}.change-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:5px 0;font-size:12px;color:var(--fg)}.change-kind{padding:2px 6px;border-radius:4px;background:var(--bg-elev);color:var(--accent-ink);font-size:10px}.change-before{color:var(--fg-muted);text-decoration:line-through}.change-arrow{color:var(--accent-ink);font-weight:700}
.outcome .choices{display:grid;gap:5px;margin-top:12px;padding-top:10px;border-top:1px dashed var(--border)}
.outcome .choices .link-btn{text-align:left}
.memory{border:0;margin:10px 0 0}
.memory summary{font-size:13px;color:var(--fg-muted)}
.memory div{margin:0 0 18px 14px;border-left:2px solid var(--accent-line);padding-left:14px}
.branches{display:grid;gap:6px;padding:12px 0}
.branches button{text-align:left}
.director,.end{border-top:1px solid var(--border);padding-top:20px;margin-top:10px}
.roles{gap:6px;flex-wrap:wrap}
.roles button{padding:5px 14px;border-radius:20px;border-color:var(--border);font-size:13px}
.roles button[aria-pressed=true]{border-color:var(--accent);color:var(--accent-ink);background:var(--accent-soft)}
.act{gap:10px}
.controls{margin-top:18px}
.spin{animation:spin 1s linear infinite}
dialog{width:min(600px,94vw);max-height:85vh;padding:0;border:1px solid var(--border);border-radius:12px;color:var(--fg);background:var(--bg-elev);box-shadow:var(--shadow-lg)}
dialog::backdrop{background:#091b1b76;backdrop-filter:blur(3px)}
.sheet{padding:24px}
.sheet .input{margin:18px 0}
.record{width:100%;display:grid;gap:4px;padding:14px;border-top:1px solid var(--border);overflow-wrap:anywhere}
.dossier{padding:14px 0;border-bottom:1px solid var(--border)}
@keyframes enter{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:translateY(0)}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes pulse{50%{opacity:.48;transform:scale(.82)}}
@media(prefers-reduced-motion:reduce){.line,.spin{animation:none}}
@media(max-width:950px){
  .layout{grid-template-columns:236px minmax(0,1fr);gap:16px}
  .list{padding:14px}
  .topline{gap:10px}
  .stage{padding:23px}
}
@media(max-width:760px){
  .engine-hero{display:grid;gap:18px;padding:21px 19px}.engine-hero-actions{justify-content:space-between;align-items:center}.engine-status{text-align:left}.runtime-strip{grid-template-columns:repeat(2,minmax(0,1fr))}.runtime-state{grid-column:span 2}
  .topline{flex-wrap:wrap;margin-bottom:14px}
  .back{max-width:50%}
  nav{width:100%;justify-content:space-between}
  .topline h1{font-size:21px}
  .layout{display:block}
  .bill{min-height:118px;background-position:center 54%}
  .bill-inner{padding:14px 18px}
  .bill h2{font-size:22px}
  aside{position:static;margin-bottom:16px;max-height:none}
  .watching .pick,.watching .premise,.watching .list>small,.watching .list>.btn{display:none}
  .watching .compact{display:block;margin:0}
  .watching .list{display:flex;flex-direction:row;align-items:center;gap:8px;padding:12px 15px}
  .watching .between{order:1;margin-left:auto;flex-shrink:0}
  .watching .between h3{display:none}
  .list{gap:8px}
  .roster{grid-template-columns:repeat(2,minmax(0,1fr));max-height:230px}
  .pick{gap:7px;padding:4px 0}
  button.pick{padding:7px}
  .pick svg{display:none}
  .seal{width:30px;height:30px;font-size:16px}
  .stage,.sheet{padding:18px}
  .intro h2{font-size:22px}
  .place,.two{grid-template-columns:minmax(0,1fr)}
  .current{scroll-margin-top:68px}
  .review h2{font-size:19px}
  .review h2{width:100%}
  .review .remember{margin-left:0}
  .review .compare{margin-left:0}
  .review .btn{font-size:12px;padding:6px 8px}
  .line{gap:10px;margin:18px 0}
  blockquote{font-size:17px}
  .line p{font-size:14px}
  .outcome{padding:14px}
  .buttons{margin-left:auto}
}
/* engine protocol and opening templates */
.model-transparency{display:flex;align-items:center;gap:10px;margin:0 0 14px;padding:10px 14px;border:1px solid var(--accent-line);border-radius:9px;color:var(--accent-ink);background:var(--accent-soft)}.model-transparency.fallback{border-color:#d7b37c;background:#fff7e8;color:#7c5b2a}.model-pulse{width:8px;height:8px;flex:none;border-radius:50%;background:#2f8f71;box-shadow:0 0 0 4px #2f8f7126}.model-pulse.fallback{background:#bc7a27;box-shadow:0 0 0 4px #bc7a2726}.model-transparency b,.model-transparency small{display:block}.model-transparency b{font-size:12px}.model-transparency small{font-size:10px;color:inherit;opacity:.78}.model-transparency .link-btn{margin-left:auto;font-size:11px}.model-note{margin-left:auto}
.state-dashboard{margin:0 0 18px;padding:18px;border:1px solid var(--border);border-radius:12px;background:var(--bg-elev);box-shadow:var(--shadow-sm)}.dashboard-heading{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;margin-bottom:13px}.dashboard-heading h2{font-size:21px;margin:5px 0 0}.dashboard-heading>small{color:var(--fg-faint);font-size:11px}.dashboard-grid{display:grid;grid-template-columns:1.05fr 1fr 1fr 1fr;gap:9px}.state-card{min-width:0;padding:12px;border:1px solid var(--border);border-radius:9px;background:var(--bg-sunken)}.state-card-head{display:flex;align-items:center;gap:7px;margin-bottom:10px}.state-card-head b{font-size:12px}.state-card-head small{margin-left:auto;color:var(--fg-faint);font-size:10px}.state-symbol{display:grid;place-items:center;width:21px;height:21px;border-radius:6px;color:var(--accent-ink);background:var(--accent-soft);font-size:12px}.character-state-list,.state-change-list{display:grid;gap:6px}.character-state-row{display:flex;align-items:center;gap:7px;min-width:0}.mini-seal{display:grid;place-items:center;width:23px;height:23px;flex:none;border-radius:45%;color:#fffaf0;background:#2d6962;font-family:var(--font-serif);font-size:12px}.character-state-row:nth-child(2) .mini-seal{background:#a0503f}.character-state-row:nth-child(3) .mini-seal{background:#4b647f}.character-state-row div{min-width:0}.character-state-row b,.character-state-row small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.character-state-row b{font-size:12px}.character-state-row small{color:var(--fg-muted);font-size:10px}.state-change-item{display:grid;gap:2px;padding:5px 0;border-bottom:1px solid var(--border)}.state-change-item:last-child{border-bottom:0}.state-change-item b{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px}.state-change-item span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--fg-muted);font-size:11px}.state-empty{margin:0;color:var(--fg-faint);font-size:11px;line-height:1.6}
.loaded-cards{display:grid;gap:6px;margin-top:13px;padding-top:11px;border-top:1px dashed var(--border)}.loaded-cards>small{font-size:10px;color:var(--fg-faint);letter-spacing:.1em;text-transform:uppercase}.loaded-card{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:5px 8px;border-radius:6px;color:var(--accent-ink);background:var(--accent-soft);font-size:11px}
.engine-protocol{display:grid;grid-template-columns:minmax(190px,1fr) minmax(330px,2fr) auto;gap:18px;align-items:center;margin:0 0 22px;padding:13px 16px;border:1px solid var(--border);border-radius:12px;background:var(--bg-elev);box-shadow:var(--shadow-sm)}.protocol-lead{display:flex;align-items:center;gap:10px}.protocol-mark{display:grid;place-items:center;width:28px;height:28px;border-radius:9px;color:var(--accent-ink);background:var(--accent-soft)}.protocol-lead b,.protocol-lead small{display:block}.protocol-lead b{font-size:12px}.protocol-lead small{font-size:10px;color:var(--fg-muted);margin-top:2px}.protocol-track{display:flex;align-items:center;justify-content:center;gap:9px;color:var(--fg-muted);font-size:11px}.protocol-track span{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}.protocol-track i{font-style:normal;color:var(--accent-ink);font-size:9px;font-weight:700}.protocol-track em{font-style:normal;color:var(--border-strong)}.inventory{display:flex;gap:5px;justify-content:flex-end;flex-wrap:wrap}.inventory-chip{padding:4px 7px;border-radius:5px;background:var(--bg-sunken);color:var(--fg-muted);font-size:10px;white-space:nowrap}.inventory-chip b{color:var(--accent-ink)}.template-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-top:15px}.template-row>small{font-size:11px;color:var(--fg-faint);margin-right:2px}.template-chip{border:1px solid var(--border);border-radius:20px;padding:5px 10px;color:var(--fg-muted);background:var(--bg-sunken);font:inherit;font-size:11px;cursor:pointer;transition:border-color .16s ease,color .16s ease,background .16s ease}.template-chip:hover{border-color:var(--accent-line);color:var(--accent-ink);background:var(--accent-soft)}
@media(max-width:760px){.engine-protocol{grid-template-columns:1fr;gap:10px}.protocol-track{justify-content:flex-start;overflow:auto;padding-bottom:2px}.inventory{justify-content:flex-start}}
@media(max-width:950px){.dashboard-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:520px){.dashboard-grid{grid-template-columns:1fr}.dashboard-heading{display:grid;gap:4px}.dashboard-heading>small{margin:0}}
.branch-tree,.checkpoints{margin:10px 0 0;padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:var(--bg-elev)}
.branch-tree-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px}
.branch-tree ul{list-style:none;margin:0;padding:0;display:grid;gap:2px}
.branch-tree li.current>button{color:var(--accent-ink);font-weight:600}
.branch-depth{display:inline-block;min-width:2.4em;color:var(--fg-faint);font-size:10px}
.branch-end{margin-left:6px;padding:1px 5px;border-radius:4px;background:var(--bg-sunken);color:var(--fg-muted);font-size:10px}
.checkpoints{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.checkpoints>small{width:100%;color:var(--fg-muted);font-size:11px}
</style>
