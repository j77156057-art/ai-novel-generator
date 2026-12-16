<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref} from "vue";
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
import {api} from "@/api/client";
import {sections,type StoryRoom,type StoryTurn,type StoryPlan,type Section} from "@/api/storyPlan";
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
const compactSections:Record<Section,string>={overview:"概况",volumes:"分卷",timeline:"时间线",characters:"人物",threads:"伏笔"};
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
const mode=ref<"discuss"|"draft">("discuss");
const scope=ref<Section|"">("");
const busy=ref("");
const message=ref("");
const error=ref("");
const pane=ref<"book"|"chat">("book");
const modal=ref<HTMLDialogElement>();
const sheet=ref<"history"|"apply"|"edit">();
const feed=ref<HTMLElement>();
const manuscript=ref<HTMLElement>();
const input=ref<HTMLTextAreaElement>();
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
  restart.value=false;
  scope.value="";
  mode.value="discuss";
  modal.value?.close();
  selectTab(next?.section||"overview");
  await nextTick();
  if(feed.value)feed.value.scrollTop=feed.value.scrollHeight;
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
onMounted(async()=>{
  const state=window.history.state;
  if(typeof state?.storyIdea==="string"){
    const {storyIdea,...rest}=state;
    message.value=storyIdea;
    window.history.replaceState(rest,"");
    pane.value="chat";
  }
  await load();
  if(route.query?.view==="editor"&&turn.value?.audit){
    if(route.query?.active==="1"&&room.value?.active&&!active.value)await load(room.value.active);
    openEditor();
  }
  if(route.query?.view==="threads"&&room.value?.active){
    if(!active.value)await load(room.value.active);
    selectTab("threads");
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
  return run(manual?"保存手改":mode.value==="draft"?"整理总纲":"思考中",async()=>{
    const result=await api.discussStory(pid,{...body,request_id});
    retry=undefined;
    if(!manual)message.value="";
    const {id,message:idea,mode:kind,section,applied_at,parent_id,changed,restart:renew,draft_id}=result;
    room.value!.history.unshift({id,message:idea,mode:kind,section,applied_at,parent_id,changed,restart:renew,draft_id,created_at:new Date().toISOString()});
    if(result.mode!=="discuss")pane.value="book";
    await setTurn(result);
  });
}
function adopt(){
  return run("启用中",async()=>{
    room.value=await api.adoptStory(pid,turn.value!.id);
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
  <nav class="switch"><button :aria-pressed="pane==='book'" @click="pane='book'">总纲</button><button :aria-pressed="pane==='chat'" @click="pane='chat'">共创讨论</button></nav>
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
              <button class="link-btn" @click="suggest('只调整'+c.name+'的人物弧光，其他人保持原样。用一个日常习惯表露弱点，再让同一习惯在终局发生变化。','characters')">细化{{c.name}}的转变</button>
              <router-link v-if="active" class="btn sm ghost" :to="{path:'/projects/'+pid+'/theatre',query:{actor:c.name,source:'全书总纲'}}">邀入剧场</router-link>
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
                <dt>强化 · {{t.echo}} 章</dt><dd>{{t.escalation}}</dd>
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
          <select v-if="mode==='draft'&&plan&&!restart" v-model="scope" aria-label="调整范围">
            <option value="">全书</option>
            <option v-for="(label,k) in sections" :key="k" :value="k">只改{{label}}</option>
          </select>
        </div>
        <textarea ref="input" v-model="message" :disabled="!!busy" rows="3" maxlength="3000" aria-label="本轮想法"
          :placeholder="mode==='discuss'?'我想写一个关于失约的故事……':'按刚才讨论的方向整理，保留原来的结局……'"
          @keydown.ctrl.enter.prevent="send()" @keydown.meta.enter.prevent="send()"/>
        <div class="actions"><small>{{message.length>3000?"超出 "+(message.length-3000)+" 字，请精简":mode==="discuss"?"保留底稿，只聊想法":"另存草案，等你确认"}}</small>
          <button class="btn primary" :disabled="!!busy||!message.trim()||message.length>3000" aria-label="发送"><ArrowUp :size="18"/></button></div>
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
