<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref,watch} from "vue";
import {onBeforeRouteLeave,useRoute} from "vue-router";
import {ArrowRight,ArrowUp,ChevronLeft,Feather,History,MessagesSquare,PenLine,X,Check,LoaderCircle,Download} from "@lucide/vue";
import {downloadPlan,blankPlan} from "@/utils/storyManuscript";
import StoryVersions from "@/components/StoryVersions.vue";
import StoryReaders from "@/components/StoryReaders.vue";
import StoryCauses from "@/components/StoryCauses.vue";
import type {StoryEdge} from "@/api/storyPlan";
import StoryMap from "@/components/StoryMap.vue";
import StoryEdit from "@/components/StoryEdit.vue";
import StoryEditor from "@/components/StoryEditor.vue";
import ChapterBlueprint from "@/components/ChapterBlueprint.vue";
import StoryPlanningDetails from "@/components/StoryPlanningDetails.vue";
import {api} from "@/api/client";
import {sections,type StoryRoom,type StoryTurn,type StoryPlan,type DeepStoryJob,type StoryRequest,type Section,type ChapterConsistencyFinding} from "@/api/storyPlan";
import type {OutlineProposal} from "@/api/types";
import {errorText} from "@/utils/errors";

const route=useRoute();
const pid=Number(route.params.id);
function toggleReview(e:Event){
  const checkbox=e.target as HTMLInputElement;
  const enabled=checkbox.checked;
  checkbox.checked=!enabled;
  void run("更新复核安排",async()=>{
    room.value=await api.storyAutomation(pid,turn.value!.id,enabled,room.value!.automation?.revision||0);
  });
}
function connect(links:StoryEdge[]){
  void run("保存因果关系",async()=>{
    room.value=await api.storyLinks(pid,turn.value!.id,links,room.value!.link_revision||0);
    turn.value=await api.storyRound(pid,turn.value!.id);
  });
}
const room=ref<StoryRoom>();
const turn=ref<StoryTurn>();
const plan=computed(()=>turn.value?.plan);
const active=computed(()=>!!turn.value && room.value?.active===turn.value.id);
const stale=computed(()=>!!turn.value && !active.value && room.value?.base!==turn.value.base);
const restart=ref(false);
const tab=ref<Section>("overview");
const editing=ref(false);
const compactSections:Record<Section,string>={overview:"概况",volumes:"分卷",timeline:"时间线",characters:"人物",relationships:"关系",threads:"伏笔"};
const auditCount=computed(()=>{
  const a=turn.value?.audit;
  return a?new Set([...a.structural,...a.findings].filter(n=>!a.preserve[n.target]).map(n=>n.target)).size:0;
});
function openEditor(){
  pane.value="book";
  editing.value=true;
  if(manuscript.value)manuscript.value.scrollTop=0;
}
function deep(){
  return run("深读总纲",async()=>{
    const t=turn.value!;
    turn.value=await api.auditStory(pid,t.id,t.audit!.revision);
    openEditor();
  });
}
function keep(ref:string,value:boolean){
  return run("保存作者选择",async()=>{
    const t=turn.value!;
    turn.value=await api.preserveStory(pid,t.id,t.audit!.revision,ref,value);
  });
}
function tryOption(finding:number,option:number){
  return run("准备试改",async()=>{
    const t=turn.value!;
    const child=await api.tryStory(pid,t.id,t.audit!.revision,finding,option);
    const data=await api.storyRoom(pid);
    room.value=data;
    await setTurn(child);
    openEditor();
  });
}
async function backToAudit(id:number){
  await load(id);
  if(turn.value?.id===id)openEditor();
}
const mode=ref<"discuss"|"draft"|"propose">("discuss");
const scope=ref<Section|"">("");
const busy=ref("");
const message=ref("");
const error=ref("");
const applyChapterOutline=ref(false);
const deepConsent=ref(false);
const planningProfile=ref<"universal"|"closure_v2"|"classic">("universal");
const planningComplexity=ref<"standard"|"intricate"|"maximal">("intricate");
const deepMode=computed(()=>mode.value==="draft"&&!scope.value);
const pane=ref<"book"|"chat">("book");
const modal=ref<HTMLDialogElement>();
const sheet=ref<"history"|"apply"|"edit">();
const feed=ref<HTMLElement>();
const manuscript=ref<HTMLElement>();
const input=ref<HTMLTextAreaElement>();
watch([message,mode,scope,()=>room.value?.base],()=>{deepConsent.value=false});
const seeds=[
  ["从结局倒推","如果最后一页只留下一个画面，你希望读者看见什么？","我想从最后一幕倒推。请问我一个问题，再和我一起找两种情感走向。"],
  ["找到主角的软肋","他拼命想要的东西，和他真正需要的东西，哪里不同？","和我一起设计主角的欲望、深层动机和错误信念。先讨论一次最难的选择。"],
  ["藏一条长线","有什么细节，读到最后才会让人想起第一章？","请给我两种首尾呼应的长线伏笔，讨论埋设、误读、强化和最终代价。"],
];
const questions:Record<Section,string>={
  overview:"这部小说最重要的一次选择是什么？如果结局反过来，主题和人物要付出什么代价？",
  volumes:"检查各卷之间的因果关系，哪一次转折还缺少代价？给我两种衔接方法。",
  timeline:"检查故事时间、人物行动和信息先后，找出节奏最松的一段，讨论怎么调整。",
  characters:"人物的欲望是否互相冲突？找出动机最薄弱的选择，讨论怎么铺垫。",
  relationships:"检查人物关系中的依赖、误解、边界和代价。哪一次互动会让双方之后做出不同选择？",
  threads:"哪条伏笔最容易被遗忘或被猜中？给出一次不提前揭底的呼应。",
};
const angles=[
  ["读者此刻知道了什么？","请按时间节点做一次盲读推演。分别列出读者已经目睹的事实、可能产生的误解、主角尚不知道的事。找出第一次提前泄底或缺少线索的地方，引用对应总纲短句。只讨论。"],
  ["如果主角拒绝这样做呢？","找出推动故事的一个关键决定。站在人物自己的立场，给出拒绝这个决定的最强理由。如果拒绝，哪些后果依然会发生？请用它判断人物有没有真正改变剧情。只讨论。"],
  ["把最后一幕放回第一章","把开篇和结尾放在一起读。找出一个首尾都能出现、含义已经改变的动作或物件。给出两种回响方式，解释各自带给读者的余味，避免强行揭谜。只讨论。"],
  ["让配角也有自己的计划","选一位配角，让他在主角不在场时也有想完成的事。用三次有因果的行动推演他的暗线，指出哪一处会改变主角的选择。区分现有事实和新设想。只讨论。"],
];
const stateLabels={missing:"尚无可定位的回收章正文",ambiguous:"合章或章号重复，需人工核对",matched:"发现线索词，尚未判断是否兑现",check:"未发现线索词，建议语义复核",oversized:"超过三万字，请分章后复核"};
const tasks={pending:"已排队",running:"正在复核",waiting:"等待重试",failed:"已暂停，可手动重试",done:"已完成"};
const verdicts={resolved:"已兑现",partial:"部分兑现",unresolved:"未见兑现"};
const planningRoles:Record<string,string>={
  architecture:"全书架构",characters:"人物弧光",relationships:"人物关系",threads:"伏笔回响",
  story_web:"复杂叙事织网",time:"时间/因果结构",
  causal_review:"因果审查",character_review:"人物审查",callback_review:"长线审查",integrator:"整合",
  time_review:"叙事结构审阅",
  chapter_expansion:"分章规划",blueprint_review:"章纲伏笔复核",
  fact_registry:"跨伏笔核对",blueprint_repair:"章纲定向返修",
};
const planningRoleNames=computed(()=>turn.value?.planning_pipeline?.roles.map(role=>planningRoles[role]||role).join(" · ")||"");
const latestDeepJob=computed(()=>room.value?.deep_jobs?.[0]);
const blueprint=ref<InstanceType<typeof ChapterBlueprint>>();
const consistencyCategoryNames:Record<string,string>={character_name:"姓名或身份",timeline:"时间线",countdown:"倒计时",event_continuity:"事件连续性"};
const consistencyTypeNames:Record<string,string>={hard_conflict:"硬性矛盾",duplicate_event:"重复剧情推进",identity_mismatch:"姓名/身份未对齐",needs_author_context:"需要作者补充背景"};
const consistencyDecisionNames:Record<string,string>={confirmed:"确认问题",false_positive:"误报",needs_context:"需要背景",deferred:"暂缓",repair_applied:"已应用返修"};
const repairDraft=ref<{findingId:string;fingerprint:string;entry:string;reviewing:boolean}>();
const decisionNotes=ref<Record<string,string>>({});
async function decideConsistency(findingId:string,decision:"confirmed"|"false_positive"|"needs_context"|"deferred"){
  return run("保存作者裁决",async()=>{
    turn.value=await api.decideStoryConsistency(pid,turn.value!.id,findingId,decision,decisionNotes.value[findingId]||"");
    if(decision!=="confirmed"&&repairDraft.value?.findingId===findingId)repairDraft.value=undefined;
  });
}
async function prepareConsistencyRepair(finding:ChapterConsistencyFinding){
  return run("生成单章返修草案",async()=>{
    const current=turn.value!;
    const pipeline=current.planning_pipeline;
    if(pipeline?.consistency_decisions?.[finding.finding_id]?.decision!=="confirmed")throw new Error("请先确认这条问题");
    const sourceFingerprint=pipeline?.consistency_source_fingerprint;
    const outline=pipeline?.chapter_outline||[];
    if(!sourceFingerprint||finding.chapter>outline.length)throw new Error("当前候选蓝图缺少本章内容，请刷新方案后重试");
    const previous=finding.chapter>1?`第${finding.chapter-1}章：${outline[finding.chapter-2]}`:"无前章";
    const next=finding.chapter<outline.length?`第${finding.chapter+1}章：${outline[finding.chapter]}`:"无后章";
    const direction=[
      `这是针对已确认的第${finding.chapter}章问题的定向返修。`,
      `当前候选蓝图原文：${outline[finding.chapter-1]}`,
      `前章候选蓝图：${previous}`,
      `后章候选蓝图（只用于避让重复与冲突，不得提前写入本章）：${next}`,
      `问题类型：${finding.finding_type}；类别：${finding.category}。`,
      `原审查意见：${finding.reason}`,
      finding.plan_reference?`计划依据：${finding.plan_reference}`:"",
      finding.quote?`正文证据：${finding.quote}`:"",
      finding.related_quote?`对照证据：${finding.related_quote}`:"",
      `作者备注：${decisionNotes.value[finding.finding_id]||"无"}`,
      "只修改本章章纲，解决指定问题，保留已成立的人物动机与因果，不扩展无关剧情。",
    ].filter(Boolean).join("\n");
    const drafted=await api.draftChapterOutline(pid,{from_chapter:finding.chapter,to_chapter:finding.chapter,direction});
    const entry=drafted.entries.find(x=>x.chapter===finding.chapter)?.entry;
    if(!entry)throw new Error("模型没有返回本章返修内容");
    repairDraft.value={findingId:finding.finding_id,fingerprint:sourceFingerprint,entry,reviewing:false};
  });
}
async function reviewConsistencyRepair(){
  const draft=repairDraft.value;
  if(!draft||!draft.entry.trim())return;
  return run("独立复核返修草案",async()=>{
    draft.reviewing=true;
    try{
      turn.value=await api.reviewStoryConsistencyRepair(pid,turn.value!.id,draft.findingId,
        {source_fingerprint:draft.fingerprint,candidate_entry:draft.entry.trim()});
      repairDraft.value=undefined;
    }finally{if(repairDraft.value)repairDraft.value.reviewing=false;}
  });
}
function reviseConsistencyRepair(findingId:string){
  const candidate=turn.value?.planning_pipeline?.consistency_repair_candidates?.[findingId];
  if(candidate&&!candidate.stale&&candidate.status==="pending")
    repairDraft.value={findingId,fingerprint:candidate.source_fingerprint,entry:candidate.candidate_entry,reviewing:false};
}
async function applyConsistencyRepair(findingId:string){
  return run("应用单章返修",async()=>{
    const candidate=turn.value?.planning_pipeline?.consistency_repair_candidates?.[findingId];
    if(!candidate||candidate.stale||candidate.review.verdict!=="resolves")throw new Error("草案尚未通过复核或已过期");
    turn.value=await api.decideStoryConsistency(pid,turn.value!.id,findingId,"repair_applied","作者已确认应用复核通过的返修");
  });
}
function hasReviewQuote(review:{quote?:string}|null|undefined){return !!review?.quote?.trim()}
function vol(n:number){return (plan.value?.volumes.findIndex(v=>n>=v.start&&n<=v.end)??-1)+1}
function selectTab(key:Section){
  editing.value=false;
  tab.value=key;
  if(manuscript.value) manuscript.value.scrollTop=0;
}
async function focusThread(i:number){
  selectTab("threads");
  await nextTick();
  document.getElementById("thread-"+i)?.scrollIntoView({block:"nearest"});
}
function show(kind:typeof sheet.value){
  sheet.value=kind;
  error.value="";
  if(kind==="apply")applyChapterOutline.value=false;
  modal.value?.showModal();
}
function suggest(text:string,section?:Section){
  if(busy.value) return;
  message.value=[message.value.trim(),text].filter(Boolean).join("\n");
  mode.value=section?"draft":"discuss";
  scope.value=section||"";
  pane.value="chat";
  void nextTick(()=>input.value?.focus());
}
async function run(label:string,action:()=>Promise<void>){
  if(busy.value)return;
  busy.value=label;
  error.value="";
  try{ await action(); }
  catch(e){ error.value=errorText(e); }
  finally{ busy.value=""; }
}
async function setTurn(next?:StoryTurn){
  turn.value=next;
  applyChapterOutline.value=false;
  restart.value=false;
  scope.value="";
  mode.value="discuss";
  modal.value?.close();
  selectTab(next?.section||"overview");
  await nextTick();
  if(feed.value)feed.value.scrollTop=feed.value.scrollHeight;
}
function updateDeepJob(job:DeepStoryJob){
  if(!room.value)return;
  const jobs=room.value.deep_jobs||[];
  const index=jobs.findIndex(item=>item.job_id===job.job_id);
  if(index>=0)jobs[index]=job;
  else jobs.unshift(job);
  room.value.deep_jobs=jobs.slice(0,5);
}
async function waitDeepJob(jobId:number, resume=false):Promise<StoryTurn>{
  let job=await api.deepStoryPlanJob(pid,jobId);
  if(resume&&job.can_resume)job=await api.resumeDeepStoryPlan(pid,jobId);
  updateDeepJob(job);
  while(job.status==="pending"||job.status==="running"){
    if(job.can_resume)throw new Error("规划已中断。可以从上次保存的阶段继续。");
    busy.value=job.stage||"多 Agent 正在完善全书计划";
    await new Promise(resolve=>window.setTimeout(resolve,1600));
    job=await api.deepStoryPlanJob(pid,jobId);
    updateDeepJob(job);
  }
  if(job.status==="failed"&&job.turn_id){
    room.value=await api.storyRoom(pid);
    return api.storyRound(pid,job.turn_id);
  }
  if(job.status!=="success"||!job.turn_id){
    throw new Error(job.error||"多 Agent 大纲任务未完成，可从已保存阶段恢复。" );
  }
  room.value=await api.storyRoom(pid);
  return api.storyRound(pid,job.turn_id);
}
async function acceptStoryTurn(result:StoryTurn){
  const {id,message:idea,mode:kind,section,applied_at,parent_id,changed,restart:renew,draft_id}=result;
  if(!room.value!.history.some(item=>item.id===id)){
    room.value!.history.unshift({id,message:idea,mode:kind,section,applied_at,parent_id,changed,restart:renew,draft_id,created_at:new Date().toISOString()});
  }
  if(result.mode!=="discuss")pane.value="book";
  await setTurn(result);
  // C9：提案分支产出的是提案行 —— 刷新提案面板，让作者在同一页确认 / 改一改。
  if(result.proposal) await loadProposals();
}
async function resumeDeep(jobId:number){
  return run("恢复大纲规划",async()=>acceptStoryTurn(await waitDeepJob(jobId,true)));
}
function load(id?:number){
  return run("读取总纲",async()=>{
    const data=await api.storyRoom(pid);
    const selected=id||data.history[0]?.id;
    const detail=selected?await api.storyRound(pid,selected):undefined;
    room.value=data;
    if(!id&&detail&&data.active&&detail.id!==data.active&&detail.base!==data.base){
      await setTurn(await api.storyRound(pid,data.active));
    }else await setTurn(detail);
    if(!id)selectTab("overview");
  });
}
function more(){
  return run("读取记录",async()=>{
    if(!room.value?.before)return;
    const page=await api.storyRoom(pid,room.value.before);
    room.value.history.push(...page.history);
    room.value.before=page.before;
  });
}
let polling=false;
const timer=window.setInterval(async()=>{
  if(polling||busy.value||!active.value||tab.value!=="threads"||document.hidden)return;
  const previous=room.value;
  polling=true;
  try{
    const data=await api.storyRoom(pid);
    if(previous&&room.value===previous&&!busy.value&&data.active===previous.active&&data.base===previous.base){
      previous.checks=data.checks;
      previous.automation=data.automation;
    }else if(room.value===previous&&data.base!==previous?.base){
      error.value="另一处已更新总纲或因果关系，请重新加载。";
    }
  }catch{ /* 读取失败时保留原稿，下一次轮询重试 */ }
  finally{polling=false}
},8000);
onUnmounted(()=>clearInterval(timer));
// —— 大纲两段式提案（C8）：先定方向，确认后才展开细节 ——
const proposals=ref<OutlineProposal[]>([]);
const proposalBusy=ref(false);
const proposalNote=ref("");
const proposalMessage=ref("再收一点，方向不变");
const proposalStatusLabels:Record<string,string>={pending:"待确认",accepted:"已确认",rejected:"先不要",superseded:"已被新版取代"};
function proposalRequestId(){return "proposal-"+Date.now().toString(36)+"-"+Math.random().toString(36).slice(2,10);}
async function loadProposals(){
  try{ proposals.value=(await api.outlineProposals(pid)).proposals; }
  catch{ /* 读不到提案不阻塞总纲页 */ }
}
async function acceptProposal(item:OutlineProposal,deep:boolean){
  if(proposalBusy.value) return;
  proposalBusy.value=true; proposalNote.value="";
  try{
    const result=await api.acceptOutlineProposal(pid,item.id,item.base_fingerprint,deep);
    proposals.value=proposals.value.map(p=>p.id===result.proposal.id?result.proposal:p);
    proposalNote.value=deep?"已开始深入构造：时间线骨架由分卷走向自动生成，深入构造时会被细化。":"已按分卷走向写出粗纲。";
    if(!deep) await load();
  }catch(err){ proposalNote.value="确认失败："+errorText(err); await loadProposals(); }
  finally{ proposalBusy.value=false; }
}
async function reviseProposal(item:OutlineProposal){
  if(proposalBusy.value) return;
  proposalBusy.value=true; proposalNote.value="";
  try{
    const result=await api.reviseOutlineProposal(pid,item.id,proposalRequestId(),proposalMessage.value.trim()||"再收一点，方向不变");
    proposals.value=[result.proposal,...proposals.value.map(p=>p.id===result.previous.id?result.previous:p)];
  }catch(err){ proposalNote.value="改一改失败："+errorText(err); }
  finally{ proposalBusy.value=false; }
}
async function rejectProposal(item:OutlineProposal){
  if(proposalBusy.value) return;
  proposalBusy.value=true; proposalNote.value="";
  try{
    const result=await api.rejectOutlineProposal(pid,item.id);
    proposals.value=proposals.value.map(p=>p.id===result.proposal.id?result.proposal:p);
  }catch(err){ proposalNote.value="操作失败："+errorText(err); }
  finally{ proposalBusy.value=false; }
}

onMounted(async()=>{
  const state=window.history.state;
  if(typeof state?.storyIdea==="string"){
    const {storyIdea,...rest}=state;
    message.value=storyIdea;
    window.history.replaceState(rest,"");
    pane.value="chat";
  }
  await load();
  await loadProposals();
  if(route.query?.view==="editor"&&turn.value?.audit){
    if(route.query?.active==="1"&&room.value?.active&&!active.value)await load(room.value.active);
    openEditor();
  }
  if(route.query?.view==="threads"&&room.value?.active){
    if(!active.value)await load(room.value.active);
    selectTab("threads");
  }
  const newest=latestDeepJob.value;
  if(newest&&((!newest.can_resume&&(newest.status==="pending"||newest.status==="running"))
      ||(newest.status==="failed"&&!!newest.turn_id&&!turn.value))){
    void run("读取规划进度",async()=>acceptStoryTurn(await waitDeepJob(newest.job_id)));
  }
});
onBeforeRouteLeave(()=>!busy.value && (!message.value.trim() || window.confirm("离开会丢失未发送的想法，确定离开？")));
let retry:{signature:string;id:string}|undefined;
function send(manual?:StoryPlan){
  if(!room.value||(stale.value&&!restart.value)||(!manual&&!message.value.trim()))return;
  const body={
    base:room.value.base, parent_id:turn.value?.id, message:manual?"手动调整总纲":message.value.trim(),
    mode:manual?"manual" as const:mode.value, plan:manual, restart:restart.value,
    section:!manual&&!restart.value&&mode.value==="draft"&&plan.value&&scope.value?scope.value:undefined,
  };
  const signature=JSON.stringify(body);
  if(retry?.signature!==signature)retry={signature,id:Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("")};
  const request_id=retry.id;
  const deepDraft=!manual&&body.mode==="draft"&&!body.section;
  if(deepDraft&&!deepConsent.value)return;
  return run(manual?"保存手改":deepDraft?"启动多 Agent 总纲规划":mode.value==="draft"?"整理总纲":"思考中",async()=>{
    let result:StoryTurn;
    if(deepDraft){
      const deepBody:StoryRequest={...body,request_id};
      if(planningProfile.value==="closure_v2")deepBody.protocol_version=2;
      else if(planningProfile.value==="universal"){
        deepBody.planning_profile="universal";
        deepBody.planning_complexity=planningComplexity.value;
      }
      const job=await api.startDeepStoryPlan(pid,deepBody);
      updateDeepJob(job);
      result=await waitDeepJob(job.job_id);
    }else result=await api.discussStory(pid,{...body,request_id});
    retry=undefined;
    if(!manual)message.value="";
    await acceptStoryTurn(result);
  });
}
function adopt(){
  return run("启用中",async()=>{
    room.value=await api.adoptStory(pid,turn.value!.id,applyChapterOutline.value);
    turn.value=await api.storyRound(pid,turn.value!.id);
    modal.value?.close();
  });
}
function review(i:number){
  return run("核对第 "+plan.value!.threads[i].resolve+" 章",async()=>{
    await api.reviewThread(pid,turn.value!.id,i);
    room.value=await api.storyRoom(pid);
  });
}
function askThread(i:number){
  const t=plan.value!.threads[i], review=active.value&&room.value?.checks[i]?.review;
  suggest("关于「"+t.question+"」"+(review?"，第"+t.resolve+"章复核意见是「"+review.reason+"」。":"，")+"讨论如何从第"+t.plant+"章铺垫到第"+t.resolve+"章，让答案改变人物的行动。");
}
</script>

<template>
<div class="story">
  <header>
    <router-link class="back" :to="'/projects/'+pid"><ChevronLeft :size="16"/>{{room?.title||"写作台"}}</router-link>
    <h1>全书总纲</h1>
    <div class="tools">
      <button class="btn" :disabled="!!busy" @click="show('history')"><History :size="15"/>讨论记录</button>
      <router-link class="btn" :to="'/projects/'+pid+'/outline-room'">章纲共创 <ArrowRight :size="15"/></router-link>
    </div>
  </header>
  <div class="notice err" role="alert" v-if="error&&!modal?.open">{{error}}
    <button class="link-btn" @click="load()">重新加载</button>
    <router-link v-if="error.includes('模型')" to="/settings">模型设置</router-link>
  </div>
  <div v-if="latestDeepJob&&(latestDeepJob.status==='pending'||latestDeepJob.status==='running'||latestDeepJob.status==='failed')" class="deep-progress" role="status" aria-live="polite" data-testid="deep-progress">
    <span><b>{{latestDeepJob.can_resume||latestDeepJob.status==='failed'?"规划已暂停":"多 Agent 正在规划"}}</b>　{{latestDeepJob.stage||"准备阶段"}}</span>
    <small v-if="latestDeepJob.error">{{latestDeepJob.error}}</small>
    <div v-if="latestDeepJob.status==='failed'&&latestDeepJob.pending_review?.unchecked_windows?.length" class="deep-review-list" data-testid="deep-review-pending">
      <b>未完成的逐线审校窗口（续跑只会重试这些窗口，不会重跑已完成阶段）</b>
      <ul>
        <li v-for="win in latestDeepJob.pending_review.unchecked_windows" :key="win.key">
          <span>{{win.label}}</span>：{{win.error}}<template v-if="win.attempts">（已尝试 {{win.attempts}} 次）</template>
        </li>
      </ul>
      <small v-if="latestDeepJob.pending_review.advisory_count">另有 {{latestDeepJob.pending_review.advisory_count}} 条作者复核建议，不会阻塞续跑，可在候选审阅里查看。</small>
    </div>
    <button v-if="latestDeepJob.can_resume" class="btn sm" :disabled="!!busy" @click="resumeDeep(latestDeepJob.job_id)">从已保存阶段继续</button>
  </div>
  <nav class="switch"><button :aria-pressed="pane==='book'" @click="pane='book'">总纲</button><button :aria-pressed="pane==='chat'" @click="pane='chat'">共创讨论</button></nav>
  <section v-if="proposals.length" class="proposal-panel" data-testid="outline-proposals" aria-label="大纲提案">
    <div class="proposal-head">
      <b>提案 · 先定方向，再展开细节</b>
      <small>时间线骨架由分卷走向自动生成，深入构造时会被细化</small>
    </div>
    <div v-if="proposalNote" class="notice">{{proposalNote}}</div>
    <article v-for="item in proposals" :key="item.id" class="proposal" :class="item.status">
      <header>
        <span class="tag">{{proposalStatusLabels[item.status]||item.status}}</span>
        <b>{{item.overview.premise}}</b>
        <small>{{item.volumes.length}} 卷 · {{item.chars}} 字</small>
        <small v-if="item.truncated" class="warn">模型越界，已截断</small>
      </header>
      <p>{{item.answer}}</p>
      <p class="synopsis">{{item.overview.synopsis}}</p>
      <ul>
        <li v-for="v in item.volumes" :key="v.start">第{{v.start}}-{{v.end}}章《{{v.title}}》：{{v.goal}} → {{v.turn}}</li>
      </ul>
      <div v-if="item.status==='pending'" class="proposal-actions">
        <button class="btn" :disabled="proposalBusy" @click="acceptProposal(item,true)">同意并深入</button>
        <button class="btn ghost" :disabled="proposalBusy" @click="acceptProposal(item,false)">快速出粗纲</button>
        <input v-model="proposalMessage" class="input" maxlength="300" placeholder="改一改：想怎么调" />
        <button class="btn ghost" :disabled="proposalBusy" @click="reviseProposal(item)">改一改</button>
        <button class="btn ghost" :disabled="proposalBusy" @click="rejectProposal(item)">先不要</button>
      </div>
    </article>
  </section>
  <div class="spread" v-if="room">
    <section class="book" :class="{hide:pane!=='book'}">
      <nav v-if="plan" class="tabs">
        <button v-for="(label,k) in sections" :key="k" :aria-label="label" :aria-pressed="!editing&&tab===k" @click="selectTab(k)">
          <span class="wide">{{label}}</span><span class="compact">{{compactSections[k]}}</span>
        </button>
        <button v-if="turn?.audit" class="audit-tab" :aria-pressed="editing" @click="openEditor">审读 {{auditCount||''}}</button>
      </nav>
      <div class="pages" ref="manuscript">
        <template v-if="!plan">
          <div class="hero">
            <small>开篇之前</small>
            <h2>故事从哪里开始？</h2>
            <p>一句话、一个人，或一个一直忘不掉的画面。</p>
          </div>
          <div class="paper start">
            <template v-if="turn">
              <h3>创作备忘</h3><p>{{turn.memo}}</p>
              <button class="btn primary" @click="suggest('按刚才的讨论整理第一版全书总纲。未决定的内容请标明假设。','overview');scope=''">整理成全书总纲 <ArrowRight :size="14"/></button>
            </template>
            <h3 v-else>选一个切口，开始讨论</h3>
            <button class="seed" v-for="(s,i) in seeds" :key="i" @click="suggest(s[2])">
              <em>0{{i+1}}</em><span><b>{{s[0]}}</b><small>{{s[1]}}</small></span><ArrowRight :size="16"/>
            </button>
            <button v-if="!stale" class="link-btn" @click="show('edit')">自己填写总纲</button>
          </div>
        </template>
        <div v-else-if="editing&&turn?.audit" class="paper audit-paper" :key="'audit'+turn.id">
          <StoryEditor :audit="turn.audit" :trial="turn.trial" :parent="turn.parent_id" :busy="busy" :stale="stale"
            @deep="deep" @keep="keep" @try="tryOption" @back="backToAudit" @ask="suggest"/>
        </div>
        <div v-else class="paper" :key="tab+turn!.id">
          <template v-if="tab==='overview'">
            <div class="title">
              <small>{{plan.volumes.length}} 卷　·　{{plan.volumes.at(-1)?.end}} 章　·　{{plan.characters.length}} 位人物</small>
              <h2>{{room.title}}</h2>
              <p>{{plan.overview.premise}}</p>
            </div>
            <button v-if="turn?.audit" class="audit-line" @click="openEditor">
              <Feather :size="17"/><span>{{turn.trial?"查看试改对照":auditCount?"编辑发现 "+auditCount+" 处值得推敲":"查看全书审读"}}</span>
              <ArrowRight :size="16"/>
            </button>
            <h3>剧情概况</h3><p class="synopsis">{{plan.overview.synopsis}}</p>
            <h3>终局与余韵</h3><p>{{plan.overview.ending}}</p>
            <section v-if="turn?.planning_pipeline" class="agent-summary">
              <small>分工规划</small>
              <h3>架构、人物、伏笔与审读分阶段协作</h3>
              <p>{{planningRoleNames}}</p>
              <section v-if="turn.planning_pipeline.story_web" class="story-web-summary" data-testid="story-web-summary">
                <b>题材无关叙事织网 v3 · 结构门禁已通过</b>
                <p>
                  {{turn.planning_pipeline.story_web.layers}} 层叙事（嵌套 {{turn.planning_pipeline.story_web.nested_layers}}）·
                  {{turn.planning_pipeline.story_web.nodes}} 个承重节点 ·
                  {{turn.planning_pipeline.story_web.secrets}} 个秘密 /
                  {{turn.planning_pipeline.story_web.clues}} 条公平线索 ·
                  {{turn.planning_pipeline.story_web.promises}} 条承诺 ·
                  {{turn.planning_pipeline.story_web.bonds}} 条关系弧 ·
                  {{turn.planning_pipeline.story_web.motifs}} 个母题
                </p>
                <small>
                  装置：{{turn.planning_pipeline.story_web.devices.join("、")}}
                  <template v-if="turn.planning_pipeline.story_web.temporal_loop_required">（时间循环同时通过 closure v2）</template>。
                  结构通过不等于文学质量通过；语义层仍由独立审阅与作者判断。
                </small>
              </section>
              <details v-if="turn.planning_pipeline.findings.length">
                <summary>审查发现 {{turn.planning_pipeline.findings.length}} 项</summary>
                <article v-for="(finding,i) in turn.planning_pipeline.findings" :key="i">
                  <b>{{finding.reference}} · {{finding.issue}}</b>
                  <p>{{finding.consequence}}</p>
                  <small>建议 · {{finding.suggestion}}</small>
                </article>
              </details>
              <ChapterBlueprint v-if="turn.planning_pipeline.chapter_outline?.length" :key="turn.id"
                ref="blueprint" :chapters="turn.planning_pipeline.chapter_outline" :volumes="plan.volumes"/>
              <details v-if="turn.planning_pipeline.blueprint_findings?.length||turn.planning_pipeline.blueprint_author_review?.length||turn.planning_pipeline.chapter_consistency_findings?.length||turn.planning_pipeline.blueprint_review_unchecked">
                <summary>
                  分章复核
                  <template v-if="turn.planning_pipeline.blueprint_findings?.length"> · {{turn.planning_pipeline.blueprint_findings.length}} 项疑点</template>
                  <template v-if="turn.planning_pipeline.blueprint_author_review?.length"> · {{turn.planning_pipeline.blueprint_author_review.length}} 项作者建议</template>
                  <template v-if="turn.planning_pipeline.chapter_consistency_findings?.length"> · {{turn.planning_pipeline.chapter_consistency_findings.length}} 项姓名/时间/事件核查</template>
                  <template v-if="turn.planning_pipeline.blueprint_review_unchecked"> · {{turn.planning_pipeline.blueprint_review_unchecked}} 个窗口未核完</template>
                </summary>
                <p v-if="turn.planning_pipeline.blueprint_review_unchecked" class="review-warning" role="status">
                  目前只有部分分段取得了合格复核结果。未核完的部分不代表通过；点上方「从已保存阶段继续」只会重试未完成窗口，不会重跑已完成阶段。作者也可以先看已返回的疑点。
                </p>
                <ul v-if="turn.planning_pipeline.blueprint_unchecked_windows?.length" class="unchecked-window-list" data-testid="unchecked-windows">
                  <li v-for="win in turn.planning_pipeline.blueprint_unchecked_windows" :key="win.key">
                    <b>{{win.label}}</b>：{{win.error}}<template v-if="win.attempts">（已尝试 {{win.attempts}} 次）</template>
                  </li>
                </ul>
                <article v-for="(finding,i) in turn.planning_pipeline.blueprint_findings" :key="i">
                  <b>第 {{finding.chapter}} 章 · {{finding.issue==="early_reveal"?"可能提前揭晓":"可能缺少兑现"}}</b>
                  <p>{{finding.question}}（计划第 {{finding.due}} 章回收）</p>
                  <blockquote>{{finding.quote}}</blockquote>
                  <small v-if="finding.source==='before_repair'" class="review-warning">
                    此意见引用的是返修前蓝图；当前候选可能已有改动，请按下面的计划依据重新核对。
                  </small>
                  <template v-if="finding.basis_quote">
                    <small class="basis-label">第 {{finding.basis_chapter||finding.due}} 章计划依据</small>
                    <blockquote>{{finding.basis_quote}}</blockquote>
                  </template>
                  <p>{{finding.reason}}</p><small>{{finding.suggestion}}</small>
                  <button v-if="turn.planning_pipeline.chapter_outline?.length" class="link-btn" type="button"
                    @click="blueprint?.focusChapter(finding.chapter)">查看本章蓝图</button>
                  <button v-if="finding.basis_chapter&&turn.planning_pipeline.chapter_outline?.length" class="link-btn" type="button"
                    @click="blueprint?.focusChapter(finding.basis_chapter)">查看计划依据</button>
                </article>
                <section v-if="turn.planning_pipeline.blueprint_author_review?.length" class="author-review" aria-label="留给作者判断的分章疑点">
                  <h4>作者复核建议 · 不会反复触发自动续跑</h4>
                  <article v-for="(finding,i) in turn.planning_pipeline.blueprint_author_review" :key="'author'+i">
                    <b>第 {{finding.chapter}} 章 · {{finding.issue==="early_reveal"?"可能提前揭晓":"可能缺少兑现"}}</b>
                    <p>{{finding.question}}（计划第 {{finding.due}} 章回收）</p>
                    <blockquote>{{finding.quote}}</blockquote>
                    <small v-if="finding.basis_quote" class="basis-label">第 {{finding.basis_chapter||finding.due}} 章计划依据</small>
                    <blockquote v-if="finding.basis_quote">{{finding.basis_quote}}</blockquote>
                    <p>{{finding.reason}}</p><small>{{finding.suggestion}}</small>
                    <button v-if="turn.planning_pipeline.chapter_outline?.length" class="link-btn" type="button"
                      @click="blueprint?.focusChapter(finding.chapter)">查看本章蓝图</button>
                  </article>
                </section>
                <section v-if="turn.planning_pipeline.chapter_consistency_findings?.length" class="author-review consistency-review" aria-label="姓名、时间线和事件连续性复核">
                  <h4>姓名与时间线核查 · 需作者确认后再改稿</h4>
                  <article v-for="(finding,i) in turn.planning_pipeline.chapter_consistency_findings" :key="'continuity'+i">
                    <b>第 {{finding.chapter}} 章 · {{consistencyTypeNames[finding.finding_type]||"待核实"}} · {{consistencyCategoryNames[finding.category]||finding.category}}
                      <template v-if="finding.related_chapter"> · 对照第 {{finding.related_chapter}} 章</template>
                    </b>
                    <small v-if="finding.plan_reference" class="basis-label">计划依据 · {{finding.plan_reference}}</small>
                    <blockquote>{{finding.quote}}</blockquote>
                    <template v-if="finding.related_quote">
                      <small class="basis-label">对照原文</small>
                      <blockquote>{{finding.related_quote}}</blockquote>
                    </template>
                    <p>{{finding.reason}}</p><small>{{finding.suggestion}}</small>
                    <button v-if="turn.planning_pipeline.chapter_outline?.length" class="link-btn" type="button"
                      @click="blueprint?.focusChapter(finding.chapter)">查看本章蓝图</button>
                    <button v-if="finding.related_chapter&&turn.planning_pipeline.chapter_outline?.length" class="link-btn" type="button"
                      @click="blueprint?.focusChapter(finding.related_chapter)">查看对照章节</button>
                    <div class="finding-decision">
                      <small v-if="turn.planning_pipeline.consistency_decisions?.[finding.finding_id]" class="basis-label">
                        作者裁决 · {{consistencyDecisionNames[turn.planning_pipeline.consistency_decisions[finding.finding_id].decision]}}
                      </small>
                      <label class="decision-note-label">作者备注
                        <textarea v-model="decisionNotes[finding.finding_id]" rows="2" maxlength="600" placeholder="补充判断依据或返修约束"/>
                      </label>
                      <div class="decision-actions">
                        <button class="btn sm" type="button" :disabled="!!busy||turn.planning_pipeline.consistency_decisions?.[finding.finding_id]?.decision==='repair_applied'" @click="decideConsistency(finding.finding_id,'confirmed')">确认问题</button>
                        <button class="btn sm ghost" type="button" :disabled="!!busy||turn.planning_pipeline.consistency_decisions?.[finding.finding_id]?.decision==='repair_applied'" @click="decideConsistency(finding.finding_id,'false_positive')">误报</button>
                        <button class="btn sm ghost" type="button" :disabled="!!busy||turn.planning_pipeline.consistency_decisions?.[finding.finding_id]?.decision==='repair_applied'" @click="decideConsistency(finding.finding_id,'needs_context')">需要背景</button>
                        <button class="btn sm ghost" type="button" :disabled="!!busy||turn.planning_pipeline.consistency_decisions?.[finding.finding_id]?.decision==='repair_applied'" @click="decideConsistency(finding.finding_id,'deferred')">暂缓</button>
                      </div>
                      <button v-if="turn.planning_pipeline.consistency_decisions?.[finding.finding_id]?.decision==='confirmed'"
                        class="link-btn" type="button" :disabled="!!busy" @click="prepareConsistencyRepair(finding)">生成本章定向返修</button>
                      <section v-if="repairDraft?.findingId===finding.finding_id" class="repair-preview">
                        <label>返修草案 · 可先手动调整
                          <textarea v-model="repairDraft.entry" rows="5" maxlength="5000"/>
                        </label>
                        <button class="btn sm" type="button" :disabled="!!busy||!repairDraft.entry.trim()" @click="reviewConsistencyRepair">送独立复核</button>
                      </section>
                      <section v-if="turn.planning_pipeline.consistency_repair_candidates?.[finding.finding_id]" class="repair-preview">
                        <template v-for="candidate in [turn.planning_pipeline.consistency_repair_candidates[finding.finding_id]]" :key="candidate.updated_at">
                          <b>定向返修 · {{candidate.review.verdict==='resolves'?'复核通过':candidate.review.verdict==='regresses'?'发现回归风险':'仍未解决'}}</b>
                          <p>{{candidate.review.reason}}</p>
                          <small>复核证据 · {{candidate.review.evidence}}</small>
                          <blockquote>{{candidate.candidate_entry}}</blockquote>
                          <p v-if="candidate.stale&&candidate.status!=='applied'" class="review-warning">章纲在复核后发生变化，此候选已过期。</p>
                          <p v-if="candidate.status==='withdrawn'" class="review-warning">作者已撤回问题确认，这份返修草案不可应用。</p>
                          <button v-if="candidate.review.verdict!=='resolves'&&!candidate.stale&&candidate.status==='pending'"
                            class="link-btn" type="button" :disabled="!!busy" @click="reviseConsistencyRepair(finding.finding_id)">调整候选并重新复核</button>
                          <div class="decision-actions" v-if="candidate.review.verdict==='resolves'&&!candidate.stale&&candidate.status==='pending'">
                            <button class="btn sm" type="button" :disabled="!!busy" @click="applyConsistencyRepair(finding.finding_id)">应用到当前方案第 {{candidate.chapter}} 章</button>
                          </div>
                          <small v-if="candidate.status==='applied'">已应用于第 {{candidate.chapter}} 章</small>
                        </template>
                      </section>
                    </div>
                  </article>
                </section>
              </details>
              <StoryPlanningDetails :facts="turn.planning_pipeline.fact_registry"
                :issue="turn.planning_pipeline.fact_registry_issue" :repairs="turn.planning_pipeline.blueprint_repairs"
                :threads="plan.threads" :chapter-count="turn.planning_pipeline.chapter_outline?.length||0"
                @locate="blueprint?.focusChapter($event)"/>
              <small>审查建议只作为讨论依据，整合结果仍是待作者确认的草案。</small>
            </section>
            <StoryMap :plan="plan" @ask="suggest" @thread="focusThread"/>
          </template>
          <template v-if="tab==='volumes'">
            <article v-for="(v,i) in plan.volumes" :key="i">
              <small>卷 {{i+1}}　/　第 {{v.start}} — {{v.end}} 章</small>
              <h3>{{v.title}}</h3><p>{{v.goal}}</p>
              <b>转折与代价</b><p>{{v.turn}}</p>
              <button class="link-btn" @click="suggest('推敲第'+(i+1)+'卷「'+v.title+'」的转折，下一卷的行动能否顺势发生？')">推敲这一卷</button>
            </article>
          </template>
          <template v-if="tab==='timeline'">
            <StoryMap :plan="plan" compact :readers="active?room.readers:undefined" @ask="suggest"/>
            <StoryCauses :plan="plan" :links="(active?room.links:turn?.links)||[]" :editable="active" :busy="!!busy" @save="connect" @ask="suggest"/>
            <StoryReaders v-if="active" :pid="pid" :room="room" :last="plan.volumes.at(-1)!.end" @saved="room=$event" @ask="suggest"/>
            <small v-else>启用后可连接因果、录入试读反馈。</small>
            <article class="event" v-for="e in plan.timeline" :key="e.chapter">
              <small>第 {{e.chapter}} 章　·　张力 {{e.tension}} / 5</small><h3>{{e.time}}</h3>
              <p class="cause">{{e.cause}}</p><p>{{e.event}}</p>
            </article>
          </template>
          <template v-if="tab==='characters'">
            <article v-for="c in plan.characters" :key="c.name">
              <small>第 {{c.debut}} 章出场</small><h3>{{c.name}}</h3>
              <dl><dt>欲望</dt><dd>{{c.desire}}</dd><dt>动机</dt><dd>{{c.motive}}</dd><dt>弱点</dt><dd>{{c.flaw}}</dd><dt>转变</dt><dd>{{c.change}}</dd></dl>
              <section v-if="c.arc_checkpoints?.length" class="arc-checkpoints">
                <h4>人物选择与代价</h4>
                <article v-for="point in c.arc_checkpoints" :key="point.chapter" class="event">
                  <small>第 {{point.chapter}} 章　{{point.spotlight==='primary'?"核心选择":point.spotlight==='secondary'?"关系影响":"场外变化"}}</small>
                  <p><b>压力</b>　{{point.pressure}}</p>
                  <p><b>选择</b>　{{point.choice}}</p>
                  <p v-if="point.cost"><b>代价</b>　{{point.cost}}</p>
                  <p v-if="point.belief_before||point.belief_after"><b>信念变化</b>　{{point.belief_before||"未注明"}} → {{point.belief_after||"待发生"}}</p>
                  <p v-if="point.relationship_shift"><b>关系变化</b>　{{point.relationship_shift}}</p>
                  <small v-if="point.evidence?.length">可观察证据　{{point.evidence.join("；")}}</small>
                </article>
              </section>
              <button class="link-btn" @click="suggest('只调整'+c.name+'的人物弧光，其他人保持原样。用一个日常习惯表露弱点，再让同一习惯在终局发生变化。','characters')">细化{{c.name}}的转变</button>
              <router-link v-if="active" class="btn sm ghost" :to="{path:'/projects/'+pid+'/theatre',query:{actor:c.name,source:'全书总纲'}}">邀入剧场</router-link>
            </article>
          </template>
          <template v-if="tab==='relationships'">
            <p v-if="!plan.relationships?.length">目前没有结构化关系线。让 Agent 从依赖、冲突和关键选择中补出会影响剧情的关系变化。</p>
            <article v-for="(relation,i) in plan.relationships||[]" :key="i">
              <small>关系线 {{i+1}}　·　双方各有目标</small>
              <h3>{{relation.left}} × {{relation.right}}</h3>
              <dl>
                <dt>关系起点</dt><dd>{{relation.initial_state}}</dd>
                <dt>双方欲望</dt><dd>{{relation.each_desire}}</dd>
                <dt>依赖</dt><dd>{{relation.dependency}}</dd>
                <dt>张力</dt><dd>{{relation.tension}}</dd>
                <dt>目标状态</dt><dd>{{relation.target_state}}</dd>
              </dl>
              <div v-for="point in relation.checkpoints" :key="point.chapter" class="event relation-point">
                <small>第 {{point.chapter}} 章关系检查点</small><p>{{point.pressure}}</p>
                <p v-if="point.choice">双方选择 · {{point.choice}}</p><p>{{point.effect}}</p>
                <small v-if="point.cost">代价 · {{point.cost}}</small>
              </div>
              <button class="link-btn" @click="suggest('以'+relation.left+'和'+relation.right+'的当前关系为起点，讨论一次会改变双方行动方式的选择。请给两个都说得通的版本，并分别写出代价。','relationships')">讨论这段关系</button>
            </article>
          </template>
          <template v-if="tab==='threads'">
            <label v-if="active&&plan.threads.length" class="automatic"><input type="checkbox" :disabled="!!busy" :checked="room.automation?.enabled" @change="toggleReview"/>
              <span>自动复核本书的回收章
                <small>服务运行时会将已有和新写的回收章正文交给助手模型。关闭页面后继续，启用新版总纲需重新开启。</small>
              </span>
            </label>
            <StoryMap :plan="plan" @ask="suggest" @thread="focusThread"/>
            <p v-if="!plan.threads.length">还没有安排贯穿全书的伏笔。</p>
            <article v-for="(t,i) in plan.threads" :key="i" :id="'thread-'+i">
              <small>伏笔 {{i+1}}　/　卷 {{vol(t.plant)}} → 卷 {{vol(t.resolve)}}</small>
              <h3>{{t.question}}</h3>
              <dl><dt>埋设 · {{t.plant}} 章</dt><dd>{{t.clue}}</dd>
                <template v-if="t.echo_points?.length">
                  <template v-for="(point,j) in t.echo_points" :key="j">
                    <dt>第 {{point.chapter}} 章回响 {{j+1}}</dt>
                    <dd>{{point.escalation}}<span v-if="point.interpretation_shift"> · 新含义：{{point.interpretation_shift}}</span></dd>
                    <dt v-if="point.cost">回响代价</dt><dd v-if="point.cost">{{point.cost}}</dd>
                    <dt v-if="point.reader_knows">读者知道</dt><dd v-if="point.reader_knows">{{point.reader_knows}}</dd>
                    <dt v-if="point.character_knows">人物知道</dt><dd v-if="point.character_knows">{{point.character_knows}}</dd>
                  </template>
                </template>
                <template v-else><dt>强化 · {{t.echo}} 章</dt><dd>{{t.escalation}}</dd></template>
                <dt>回收 · {{t.resolve}} 章</dt><dd>{{t.answer}}</dd>
              </dl>
              <div v-if="active&&room.checks[i]" class="proof">
                <b>正文核对</b>　{{room.checks[i].review?(hasReviewQuote(room.checks[i].review)?"已复核，含原文引证":"已复核，缺少原文引证"):stateLabels[room.checks[i].state]}}
                <p v-if="room.checks[i].task&&!room.checks[i].review">{{tasks[room.checks[i].task!]}} {{room.checks[i].error}}</p>
                <p v-if="room.checks[i].hits.length">发现线索词「{{room.checks[i].hits.join('」「')}}」</p>
                <template v-if="room.checks[i].review">
                  <blockquote v-if="hasReviewQuote(room.checks[i].review)">{{room.checks[i].review!.quote}}</blockquote>
                  <p v-if="hasReviewQuote(room.checks[i].review)">语义复核 · {{verdicts[room.checks[i].review!.result]}}　{{room.checks[i].review!.reason}}</p>
                  <p v-else>复核结果缺少原文引证，暂不显示兑现结论。　{{room.checks[i].review!.reason}}</p>
                </template>
                <button v-else-if="['matched','check'].includes(room.checks[i].state)&&(!room.checks[i].task||room.checks[i].task==='failed')" class="btn" :disabled="!!busy" @click="review(i)">请助手复核原文</button>
              </div>
              <small v-else>启用后可核对回收章正文</small>
              <button class="link-btn" @click="askThread(i)">讨论这条伏笔</button>
            </article>
          </template>
          <button class="btn discuss" @click="suggest(questions[tab])"><MessagesSquare :size="15"/>聊聊{{sections[tab]}}</button>
        </div>
      </div>
      <footer v-if="turn&&plan">
        <span v-if="active" class="used"><Check :size="16"/>正在使用</span>
        <span v-else>{{stale?"历史版本":turn.mode==="discuss"?"讨论底稿":"待确认"}}<small v-if="turn.changed.length===1"> · 本轮仅改{{sections[turn.changed[0]]}}</small></span>
        <div class="tools">
          <button class="btn" aria-label="导出总纲" title="导出 Markdown 总纲" @click="downloadPlan(plan,room.title)"><Download :size="14"/></button>
          <button v-if="!stale" class="btn" :disabled="!!busy" @click="show('edit')"><PenLine :size="14"/>手改</button>
          <button v-if="!active&&!stale&&turn.mode!=='discuss'" class="btn primary" :disabled="!!busy" @click="show('apply')">启用这版</button>
          <button v-else-if="!active&&room.active" class="btn" @click="load(room.active)">查看启用版</button>
        </div>
      </footer>
    </section>
    <aside :class="{hide:pane!=='chat'}">
      <div class="chat-head"><Feather :size="18"/> 共创讨论
        <button class="link-btn" v-if="room.active&&!active" @click="load(room.active)">回到启用版</button>
      </div>
      <div class="feed" ref="feed">
        <div class="hello" v-if="!turn">
          <h3>你已经想好了什么？</h3>
          <p>哪怕只有一个片段也可以。我们先聊它为什么打动你，再一起找主角、时间线和结局。</p>
          <p>想好方向后，选「整理总纲」。每一版都会保留，等你确认后再用于写作。</p>
          <button class="link-btn" @click="suggest('我们先讨论整部小说的剧情走向、主要人物和最后的选择。请先问我最关键的一个问题。')">让助手先问我一个问题 →</button>
        </div>
        <article v-for="c in turn?.conversation" :key="c.id" class="exchange">
          <p class="mine">{{c.message}}</p><b><Feather :size="14"/> 剧情编辑</b>
          <p>{{c.answer}}</p>
        </article>
        <details v-if="turn"><summary>创作备忘与未决问题</summary><p>{{turn.memo}}</p></details>
        <section v-if="editing&&turn?.audit&&!stale" class="rehearse">
          <h3>换个角度读</h3>
          <button v-for="entry in angles" :key="entry[0]" :disabled="!!busy" @click="suggest(entry[1])">
            <span>{{entry[0]}}</span><ArrowRight :size="14"/>
          </button>
        </section>
      </div>
      <div v-if="busy" class="pending" role="status"><LoaderCircle :size="15"/>{{busy}}…</div>
      <div v-if="stale&&!restart" class="pending">底稿已更新。<button class="link-btn" @click="restart=true;mode='discuss'">沿用讨论，从当前底稿继续</button></div>
      <form v-else class="compose" @submit.prevent="send()">
        <p v-if="restart">本轮沿用旧讨论，底稿以当前启用版为准。<button type="button" class="link-btn" @click="restart=false">取消</button></p>
        <div class="modes">
          <button type="button" :aria-pressed="mode==='discuss'" @click="mode='discuss'">只讨论</button>
          <button type="button" :aria-pressed="mode==='draft'" @click="mode='draft'">整理总纲</button>
          <button type="button" data-testid="propose-mode" :aria-pressed="mode==='propose'"
                  title="只出全书简介与分卷走向，确认后再展开细节"
                  @click="mode='propose'">先出提案</button>
          <select v-if="mode==='draft'&&plan&&!restart" v-model="scope" aria-label="调整范围">
            <option value="">全书</option>
            <option v-for="(label,k) in sections" :key="k" :value="k">只改{{label}}</option>
          </select>
        </div>
        <textarea ref="input" v-model="message" :disabled="!!busy" rows="3" maxlength="3000" aria-label="本轮想法"
          :placeholder="mode==='discuss'?'我想写一个关于失约的故事……':'按刚才讨论的方向整理，保留原来的结局……'"
          @keydown.ctrl.enter.prevent="send()" @keydown.meta.enter.prevent="send()"/>
        <label v-if="deepMode" class="deep-consent">
          <input v-model="deepConsent" type="checkbox" :disabled="!!busy"/>
          <span>同意启用多 Agent 深度规划
            <small>架构、人物、关系、伏笔、叙事织网/结构、独立审查和整合 Agent 会分别调用模型，并按每 10 章一段扩写全书章纲。实际调用次数随篇幅增加；织网未通过确定性门禁时会自动有界重试，不会把坏大纲交给你。</small>
          </span>
        </label>
        <div v-if="deepMode" class="deep-engine" role="group" aria-label="深度规划引擎">
          <label>叙事引擎
            <select v-model="planningProfile" data-testid="planning-profile" :disabled="!!busy">
              <option value="universal">复杂叙事织网 v3 · 题材无关（推荐）</option>
              <option value="closure_v2">严格闭合协议 v2 · 时间/因果</option>
              <option value="classic">经典多 Agent 规划</option>
            </select>
          </label>
          <label v-if="planningProfile==='universal'">织网复杂度
            <select v-model="planningComplexity" data-testid="planning-complexity" :disabled="!!busy">
              <option value="standard">标准 · 轻量多层</option>
              <option value="intricate">复杂 · 默认</option>
              <option value="maximal">极致 · 多层嵌套/多母题</option>
            </select>
          </label>
          <small v-if="planningProfile==='universal'">
            适用于时间循环 × 恋爱、双线悬疑、群像、都市奇幻等任意混合题材：开卷公平线索、读者/角色知情边界、
            关系债与母题变奏、终章收束均有确定性门禁；提到循环/轮回会自动叠加时间闭合校验，不强制时间题材。
          </small>
          <small v-else-if="planningProfile==='closure_v2'">
            只对显式时间/因果闭合协议做严格校验；旧版非时间故事可改用 v3 或经典规划。
          </small>
          <small v-else>不额外启用闭合/织网门禁，保持既有六段大纲流程。</small>
        </div>
        <div class="actions"><small>{{message.length>3000?"超出 "+(message.length-3000)+" 字，请精简":mode==="discuss"?"保留底稿，只聊想法":mode==="propose"?"只出全书简介与分卷走向":"另存草案，等你确认"}}</small>
          <button class="btn primary" :disabled="!!busy||!message.trim()||message.length>3000||deepMode&&!deepConsent" aria-label="发送"><ArrowUp :size="18"/></button></div>
      </form>
    </aside>
  </div>
  <dialog ref="modal" aria-labelledby="sheet-title" @cancel="busy&&$event.preventDefault()" @close="sheet=undefined">
    <div class="chat-head"><h2 id="sheet-title">{{sheet==="history"?"讨论记录":sheet==="edit"?"手动修改总纲":"启用这版总纲？"}}</h2>
      <button class="link-btn" aria-label="关闭" :disabled="!!busy" @click="modal?.close()"><X :size="18"/></button></div>
    <p class="notice err" v-if="error" role="alert">{{error}}</p>
    <template v-if="sheet==='history'">
      <p v-if="!room?.history.length">还没有讨论记录。</p>
      <button v-if="room?.before" class="btn" :disabled="!!busy" @click="more">更早的讨论</button>
      <small>版本图 · 实心为启用版，虚线表示沿用讨论换稿</small>
      <StoryVersions v-if="room" :history="room.history" :active="room.active" :current="turn?.id" :busy="!!busy" @select="load"/>
    </template>
    <StoryEdit v-if="sheet==='edit'" :plan="plan||blankPlan()" :section="tab" :busy="!!busy" @cancel="modal?.close()" @save="send"/>
    <template v-if="sheet==='apply'">
      <p>整份总纲将用于后续章纲共创、续写与改写。已有章纲、时间线、设定和正文保持原样。</p>
      <p v-if="turn?.planning_pipeline?.blueprint_findings?.length">
        分章蓝图还有 {{turn.planning_pipeline.blueprint_findings.length}} 项伏笔待核对。可以先启用总纲，再决定是否采用蓝图。
      </p>
      <label v-if="turn?.planning_pipeline?.chapter_outline?.length&&!room?.chapter_outline_count" class="automatic">
        <input v-model="applyChapterOutline" type="checkbox" :disabled="!!busy"/>
        <span>同时把 {{turn.planning_pipeline.chapter_outline_count}} 章分章蓝图放入章纲区
          <small>只在项目尚无章纲时写入。蓝图由分章 Agent 分段生成并经过结构与节奏检查。</small>
        </span>
      </label>
      <p v-else-if="turn?.planning_pipeline?.chapter_outline?.length&&room?.chapter_outline_count">当前项目已有 {{room.chapter_outline_count}} 条章纲，保存在候选中供审阅，不会覆盖现有内容。</p>
      <p v-if="room?.active">自动复核需重新开启。时间线有变动时，旧版因果连线只在旧版保留。</p>
      <p>启用前请核对创作备忘中的假设。</p><blockquote>{{turn?.memo}}</blockquote>
      <button class="btn primary" :disabled="!!busy" @click="adopt">确认启用</button>
    </template>
  </dialog>
</div>
</template>

<style scoped>
:global(.main:has(> .story)) { max-width:1610px; padding:0 clamp(12px,3vw,54px) }
.story { height:calc(100dvh - 58px); min-height:520px; display:flex; flex-direction:column; padding-bottom:22px; font-size:14px; color:var(--fg); overflow-wrap:anywhere }
header,footer,.tools,.back,.chat-head,.tabs,.used,.exchange b,.pending,.actions,.modes,.switch { display:flex; align-items:center; gap:10px }
header { flex-wrap:wrap; padding:18px 0 }
h1,h2,h3,p,dd { margin:0 }
h1 { border-left:1px solid var(--border-strong); padding-left:14px; font:600 23px var(--font-serif) }
h2 { font:600 34px/1.4 var(--font-serif); letter-spacing:.06em }
h3 { font:600 20px/1.55 var(--font-serif); margin:20px 0 9px }
p { white-space:pre-line; line-height:1.95; margin:8px 0 15px }
small { font-size:12px; color:var(--fg-muted); font-weight:400 }
.tools,.chat-head button,.actions button,.modes select { margin-left:auto }
.back { font-size:16px; color:var(--accent-ink); max-width:42%; overflow:hidden; white-space:nowrap }
.switch { display:none }
.spread { display:grid; grid-template-columns:minmax(0,1.58fr) minmax(368px,1fr); flex:1; gap:20px; min-height:0 }
.book,aside { display:flex; flex-direction:column; overflow:hidden; border-radius:10px; background:var(--bg-elev); border:1px solid var(--border); box-shadow:var(--shadow-sm) }
.tabs,.chat-head,footer { min-height:57px; flex-shrink:0; padding:0 24px; border-bottom:1px solid var(--border) }
.tabs { gap:clamp(12px,1.8vw,32px); overflow-x:auto; scrollbar-width:thin; flex-wrap:nowrap }
.tabs .compact { display:none }
.pages .audit-paper { padding-top:20px }
.rehearse { margin-top:18px; border-top:1px solid var(--border) }
.rehearse h3 { font-size:17px }
.rehearse button { display:flex; align-items:center; justify-content:space-between; text-align:left; width:100%; background:none; color:var(--fg-muted); border:0; padding:10px 0; font:inherit; font-size:13px; cursor:pointer }
.rehearse button:hover { color:var(--accent-ink) }
.tabs button,.switch button,.modes button,.seed,.history { cursor:pointer; color:var(--fg-muted); font:inherit; background:none; border:0; padding:0 }
.tabs button,.switch button { white-space:nowrap; border-bottom:2px solid transparent; align-self:stretch }
.tabs button[aria-pressed=true],.switch button[aria-pressed=true] { color:var(--accent-ink); border-bottom-color:var(--accent); font-weight:600 }
.pages,.feed { flex:1; overflow:auto; scrollbar-width:thin; overscroll-behavior:contain }
.paper { padding:28px clamp(24px,3.4vw,64px) 44px; max-width:860px; margin:auto; font-size:15px; animation:arrive .26s ease }
.hero,.title { position:relative; isolation:isolate; overflow:hidden }
.hero:before,.title:before { content:""; position:absolute; inset:0; z-index:-1; background:linear-gradient(90deg,var(--bg-elev) 1%,transparent 95%),url(/bindings/lake.webp) center 57% / cover; opacity:.65 }
.hero { padding:clamp(36px,6vw,110px) 6% 54px }
.hero small,.title small,.paper article small { color:var(--accent-ink); letter-spacing:.1em; font-weight:600 }
.hero h2,.title h2 { margin-top:10px }
.hero p { font:16px/2 var(--font-serif) }
.start h3 { margin-top:0; margin-bottom:20px }
.seed { width:100%; text-align:left; padding:20px 0; border-top:1px solid var(--border); display:flex; align-items:center; gap:20px; transition:.2s }
.seed em { font:italic 24px Georgia,serif; color:var(--accent); white-space:nowrap }
.start>.link-btn { margin-top:14px }
.seed b { color:var(--fg); font-size:16px }
.seed small { display:block; margin-top:6px; font-size:14px; line-height:1.65 }
.seed svg { margin-left:auto; flex-shrink:0 }
.seed:hover { padding-left:8px; color:var(--accent-ink) }
.title { padding:20px 22% 20px 0; border-bottom:1px solid var(--border) }
.title:before { background:linear-gradient(90deg,var(--bg-elev) 40%,transparent),url(/bindings/mist.webp) center 48% / cover; opacity:.4 }
.title p { margin-bottom:0; color:var(--fg-muted); font:16px/1.9 var(--font-serif) }
.synopsis { text-align:justify; font-size:16px; line-height:2.05 }
.agent-summary { margin:22px 0 8px; padding:16px 18px; border:1px solid var(--border); border-left:3px solid var(--accent); border-radius:7px; background:var(--bg-sunken) }
.agent-summary>small { color:var(--accent-ink); letter-spacing:.08em }
.agent-summary h3 { margin:4px 0; font-size:17px }
.agent-summary p { margin:5px 0 9px; font-size:13px; line-height:1.7 }
.agent-summary article { padding:9px 0; border-top:1px solid var(--border) }
.agent-summary article b { color:var(--fg); font-size:13px }
.agent-summary article p { margin:3px 0 }
.agent-summary article small { color:var(--fg-muted) }
.review-warning { display:block; margin:7px 0; color:var(--warning-ink,var(--accent-ink)); line-height:1.6 }
.author-review { margin-top:18px; padding:12px 14px; border-left:2px solid var(--warning-ink,var(--accent-ink)); background:var(--bg-elev); border-radius:5px }
.author-review h4 { margin:0 0 8px; color:var(--warning-ink,var(--accent-ink)); font-size:13px }
.finding-decision { margin-top:14px; padding:12px; border:1px solid var(--border); border-radius:7px; background:var(--bg-sunken) }
.decision-note-label,.repair-preview label { display:block; margin:8px 0; color:var(--fg-muted); font-size:12px; font-weight:600 }
.finding-decision textarea,.repair-preview textarea { display:block; min-height:54px; margin:6px 0; padding:8px 10px; border:1px solid var(--border); border-radius:5px; background:var(--bg-elev); color:var(--fg); font-size:13px }
.decision-actions { display:flex; gap:7px; flex-wrap:wrap; margin:9px 0 }
.repair-preview { margin-top:12px; padding:12px; border-left:2px solid var(--accent-line); background:var(--bg-elev); border-radius:5px }
.repair-preview blockquote { white-space:pre-line }
.basis-label { display:block; margin-top:10px; font-weight:600; color:var(--fg-muted) }
.deep-progress { display:flex; align-items:center; gap:14px; flex-wrap:wrap; margin:8px 0 14px; padding:10px 14px; border:1px solid var(--border); border-radius:7px; background:var(--bg-sunken); color:var(--fg-muted); font-size:13px }
.deep-progress b { color:var(--fg) }
.deep-progress small { flex:1 1 100%; color:var(--fg-muted) }
.deep-review-list { flex:1 1 100%; padding:8px 10px; border-left:2px solid var(--warning-ink,var(--accent-ink)); background:var(--bg-elev); border-radius:5px; line-height:1.6 }
.deep-review-list b { color:var(--warning-ink,var(--accent-ink)); font-size:12px }
.deep-review-list ul,.unchecked-window-list { margin:5px 0 0; padding-left:18px; line-height:1.65 }
.unchecked-window-list { margin:7px 0 10px; color:var(--fg-muted); font-size:12px }
.unchecked-window-list b { color:var(--warning-ink,var(--accent-ink)) }
.arc-checkpoints { margin:16px 0 }
.arc-checkpoints h4 { margin:0 0 8px; font-size:13px; color:var(--fg-muted) }
.audit-line { display:flex; align-items:center; width:100%; gap:10px; margin-top:14px; padding:12px 15px; border:0; color:var(--accent-ink); background:var(--accent-soft); border-radius:6px; font:inherit; cursor:pointer; text-align:left }
.audit-line svg:last-child { margin-left:auto; transition:transform .18s }
.audit-line:hover svg:last-child { transform:translateX(3px) }
.tabs .audit-tab { margin-left:auto; color:var(--accent-ink); font-weight:600 }
.paper article { padding:18px 0 24px; border-bottom:1px solid var(--border); line-height:1.85 }
.paper article h3 { margin:7px 0 }
.paper article b,.paper dt,.cause { color:var(--fg-muted); font-size:14px }
.paper article .link-btn { display:block; margin-top:10px }
.event { border-left:2px solid var(--accent-line); padding-left:22px!important }
dl { display:grid; grid-template-columns: auto 1fr; gap:8px 22px }
.proof,blockquote { background:var(--bg-sunken); padding:14px; font-size:14px; border-radius:5px; margin:14px 0; line-height:1.9 }
.proof button { margin:6px }
blockquote { border-left:2px solid var(--accent-line) }
.discuss { margin-top:18px }
.automatic { display:flex; gap:10px; align-items:baseline; cursor:pointer; font-size:14px; line-height:1.65 }
.automatic small { display:block; margin-top:4px }
.deep-consent { display:flex; align-items:flex-start; gap:9px; margin:8px 0 2px; color:var(--accent-ink); font-size:13px; line-height:1.5 }
.deep-consent input { margin-top:3px; accent-color:var(--accent) }
.deep-consent small { display:block; margin-top:3px; line-height:1.5 }
.deep-engine { display:flex; flex-direction:column; gap:8px; margin:8px 0 10px; padding:11px 12px; border:1px solid var(--border); border-radius:8px; background:var(--bg-sunken); font-size:12px; color:var(--fg-muted) }
.deep-engine label { display:flex; flex-wrap:wrap; align-items:center; gap:8px; color:var(--fg); font-size:12px }
.deep-engine select { flex:1 1 180px; min-height:36px; padding:5px 8px; border:1px solid var(--border); border-radius:6px; background:var(--bg-elev); color:var(--fg); font:inherit; font-size:12px }
.deep-engine small { line-height:1.6 }
.story-web-summary { margin:10px 0; padding:11px 13px; border:1px solid var(--accent-line,var(--border)); border-radius:9px; background:var(--accent-soft,var(--bg-sunken)); display:grid; gap:5px }
.story-web-summary b { font-size:12px; color:var(--accent-ink,var(--fg)) }
.story-web-summary p { margin:0; font-size:12px; line-height:1.65; color:var(--fg) }
.story-web-summary small { font-size:11px; line-height:1.6; color:var(--fg-muted) }
.paper>figure:first-child { margin-top:4px }
footer { border:0; border-top:1px solid var(--border); padding:10px 24px; font-size:13px }
.used,.chat-head,.exchange b { color:var(--accent-ink); font-weight:600 }
.chat-head { font-size:16px }
.feed { padding:18px 24px; line-height:1.85 }
.hello { padding:15px 0 }
.mine { margin:6px 0 20px auto; width:fit-content; max-width:90%; background:var(--accent-soft); color:var(--accent-ink); padding:10px 15px; border-radius:12px 12px 2px 12px }
.exchange { padding-bottom:10px }
details { color:var(--fg-muted); font-size:13px; margin-bottom:10px }
summary { cursor:pointer }
.compose { border:1px solid var(--border-strong); border-radius:10px; margin:0 16px 16px; padding:12px 14px; background:var(--bg-elev) }
.compose:focus-within { border-color:var(--accent); box-shadow:0 0 0 3px var(--accent-soft) }
.modes { font-size:13px; flex-wrap:wrap; gap:4px }
.modes button,.modes select { padding:6px 8px; border-radius:5px; color:var(--fg-muted) }
.modes select { border:1px solid var(--border); background:var(--bg-elev); max-width:140px }
.modes button[aria-pressed=true] { background:var(--accent-soft); color:var(--accent-ink); font-weight:600 }
textarea { width:100%; border:0; background:none; outline:0; margin:12px 0 4px; font:inherit; color:inherit; resize:vertical; line-height:1.7; max-height:24vh }
.actions button { min-width:36px; border-radius:50%; padding:8px }
.pending { margin:8px 20px; color:var(--accent-ink) }
.pending svg { animation:spin 1.5s linear infinite }
dialog { width:min(560px,94vw); max-height:85dvh; overflow:auto; padding:22px; border:1px solid var(--border); border-radius:12px; background:var(--bg-elev); color:var(--fg); box-shadow:var(--shadow-lg) }
dialog::backdrop { background:#11272466; backdrop-filter:blur(4px) }
dialog .chat-head { padding:0; margin-bottom:12px }
dialog h2 { font-size:21px }
@keyframes spin { to { transform:rotate(360deg) } }
@keyframes arrive { from { opacity:0; transform:translateY(4px) } }
@media(max-width:880px){
  .story { padding-bottom:10px }
  header { gap:8px; padding:10px 0 0 }
  h1 { font-size:19px }
  .spread { grid-template-columns:minmax(0,1fr) }
  .switch { display:flex; min-height:44px; gap:26px; padding:0 10px }
  .hide { display:none }
  .paper,.feed { padding:18px }
  .tabs,footer,.chat-head { padding:8px 14px; min-height:48px }
  .tabs { padding-block:0; gap:18px; font-size:13px }
  .title { padding:10px 4% 14px 0 }
  .hero h2,.title h2 { font-size:26px }
  .compose { margin:0 8px 8px; padding:10px }
  .seed { gap:10px }
  .seed small { font-size:13px }
  dl { gap:6px 12px }
}
@media(max-width:540px){
  .book .tabs { justify-content:space-between; padding:0 10px; gap:5px; font-size:12px }
  .tabs .wide { display:none }
  .tabs .compact { display:inline }
  .tabs .audit-tab { margin-left:0 }
  header .tools { width:100%; justify-content:space-between }
  header .btn,footer .btn { font-size:13px; padding:6px 10px; white-space:nowrap }
  footer small { display:none }
  footer { flex-wrap:wrap; padding:7px 10px; gap:4px }
  footer .tools { gap:4px }
}
@media(prefers-reduced-motion:reduce){ * { animation:none!important; transition:none!important } }
</style>
