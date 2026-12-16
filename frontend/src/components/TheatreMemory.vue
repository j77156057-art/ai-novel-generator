<script setup lang="ts">
import {computed, ref, watch} from "vue";
import {ArrowRight, BookmarkCheck, LockKeyhole, X} from "@lucide/vue";
import type {Recollection, Performance, TheatreCard, TheatrePlan} from "@/api/theatre";
import {matchingCard, memoryKinds, suggestedMemories} from "@/utils/theatreMemory";

const props=defineProps<{from:Performance; cards:TheatreCard[]; initial?:string[]; initialPlans?:string[];
  plansFirst:boolean; busy:boolean; error:string}>();
const emit=defineEmits<{close:[]; accept:[ids:string[],planIds:string[]]; generate:[horizon:number, focus:string]}>();
const items=computed(()=>props.from.recollections || []);
const keep=ref(props.initial?.slice() || (props.plansFirst ? [] : suggestedMemories(items.value)));
const owners=computed(()=>Array.from(new Set(items.value.map(m=>m.owner))));
const who=ref(items.value.findLast(m=>m.kind==="shift")?.owner || owners.value[0]);
const category=ref<"all"|"selected"|"shift">("all");
const picked=computed(()=>new Set(keep.value));
const planKeep=ref<string[]>(props.initialPlans?.slice() || []);
const plans=computed(()=>props.from.plans || []);
const backstage=ref(props.plansFirst);
const configuring=ref(!plans.value.length);
const horizon=ref(Math.min(9999,props.from.scene.chapter+3));
const focus=ref("");
const valid=computed(()=>Number.isInteger(horizon.value) && horizon.value>=props.from.scene.chapter && horizon.value<=9999);
watch(plans,()=>{
  configuring.value=false;
  planKeep.value=[];
});
function selectPlan(plan:TheatrePlan){
  const old=planKeep.value.includes(plan.id);
  planKeep.value=planKeep.value.filter(id=>!plans.value.some(p=>p.id===id && p.card===plan.card));
  if(!old) planKeep.value.push(plan.id);
}
const filtered=computed(()=>items.value.filter(m=>m.owner===who.value &&
  (category.value==="all" || (category.value==="shift" ? m.kind==="shift" : picked.value.has(m.id)))).reverse());
function count(owner:string){
  return items.value.filter(m=>m.owner===owner && picked.value.has(m.id)).length;
}
function locked(m:Recollection){
  return !picked.value.has(m.id) && (count(m.owner)>=12 || keep.value.length>=48);
}
function origin(m:Recollection){
  const i=props.from.rounds.findIndex(r=>r.id===m.turn);
  return i>=0 ? "本场 · 第 "+(i+1)+" 回" : "第 "+m.chapter+" 章 · "+m.place;
}
function choose(name:string){
  who.value=name;
  category.value="all";
}
</script>

<template>
  <section class="album">
    <header>
      <div>
        <small>第 {{from.scene.chapter}} 章　/　{{from.scene.place}}　/　第 {{from.rounds.length}} 回</small>
        <h2>{{backstage?'散场以后，他们各有什么打算？':'有哪些事，值得记到下一场？'}}</h2>
      </div>
      <button class="btn ghost" :disabled="busy" aria-label="关闭" @click="emit('close')"><X :size="18"/></button>
    </header>
    <div class="filters tabs" v-if="!initial || plans.length">
      <button :disabled="busy" :aria-pressed="!backstage" @click="backstage=false">人物记忆 · {{keep.length}}</button>
      <button :disabled="busy" :aria-pressed="backstage" @click="backstage=true">幕后计划 · {{planKeep.length}}</button>
      <button class="reroll" v-if="backstage && !initial && plans.length" :disabled="busy" @click="configuring=!configuring">{{configuring?'返回计划':'重新推演'}}</button>
    </div>
    <p v-if="!backstage">每人只会收到自己的记忆。推荐保留最近的局势变化和对每个人的最新态度。判断可能出错，旧心愿也可能已经过时。</p>
    <template v-if="backstage">
      <form v-if="configuring && !initial" @submit.prevent="valid && !busy && emit('generate',horizon,focus.trim())">
        <p>{{from.scene.cast.map(c=>c.name).join('、')}} 将各自推演一次，只依据个人档案、判断和亲历。离场后发生的事不会传给本人。</p>
        <div class="questions">
          <label>最迟行动章节<input class="input" type="number" v-model.number="horizon" required :min="from.scene.chapter" max="9999" :disabled="busy"/></label>
          <label>关注点 <small>可选 · 所有角色都能看到</small><input class="input" v-model="focus" maxlength="300" placeholder="例如，谁会先追查那封退回的旧信？" :disabled="busy"/></label>
        </div>
        <p v-if="plans.length">新计划会替换本轮候选，已开演的场次保留原版。</p>
        <p v-if="!valid" role="alert">请填写第 {{from.scene.chapter}} 至 9999 章之间的整数。</p>
        <p v-if="error" role="alert">{{error}}</p>
        <button class="btn primary generate" type="submit" :disabled="busy||!valid">
          <LockKeyhole :size="15"/>{{busy?'正在逐人推演…':'推演 '+from.scene.cast.length+' 人的计划'}}
        </button>
      </form>
      <template v-else>
        <p>勾选后，只有本人会收到计划。局面有变时，他们仍能放弃或改主意。每人只带一版，可单独带计划转场。</p>
        <div class="plans">
          <label v-for="p in plans" :key="p.id" :class="{chosen:planKeep.includes(p.id)}">
            <span class="plan-head">
              <b>{{p.owner}}</b><small>最迟第 {{p.horizon}} 章</small>
              <input type="checkbox" :checked="planKeep.includes(p.id)" @change="selectPlan(p)"
                :disabled="!planKeep.includes(p.id) && !matchingCard(p,cards)" :aria-label="'带上'+p.owner+'的计划'"/>
            </span>
            <small class="aside" v-if="!matchingCard(p,cards)">原卡缺席或已更新，无法执行。</small>
            <small v-else-if="plans.some(other=>other.card===p.card && other.id!==p.id)">{{initialPlans?.includes(p.id)?'原场选用':'最新推演'}}</small>
            <strong>{{p.objective}}</strong>
            <span class="step"><b>触发</b>{{p.trigger}}</span>
            <span class="step"><b>行动</b>{{p.next_action}}</span>
            <span class="step"><b>风险</b>{{p.risk}}</span>
            <span class="signal"><small>旁人可能看到</small>{{p.signal}}</span>
          </label>
        </div>
      </template>
    </template>
    <div class="book" v-else>
      <nav aria-label="人物记忆">
        <button v-for="owner in owners" :key="owner" :aria-pressed="owner===who" @click="choose(owner)">
          <b>{{owner}}</b><small>{{count(owner)}} / 12</small>
        </button>
      </nav>
      <div class="page">
        <div class="filters">
          <button :aria-pressed="category==='all'" @click="category='all'">全部经历</button>
          <button :aria-pressed="category==='shift'" @click="category='shift'">关系变化</button>
          <button :aria-pressed="category==='selected'" @click="category='selected'">已选</button>
        </div>
        <div class="pages" :key="who+category">
          <p v-if="!filtered.length" class="empty">这里暂无记录</p>
          <label v-for="m in filtered" :key="m.id" :class="{chosen:picked.has(m.id)}" :data-kind="m.kind">
            <input type="checkbox" v-model="keep" :value="m.id" :disabled="locked(m)"/>
            <span>
              <small>{{origin(m)}}　·　{{memoryKinds[m.kind]}}</small>
              <template v-if="m.kind==='shift'">
                <strong>{{m.owner}} <ArrowRight :size="15"/> {{m.target}} <em>{{m.direction}}</em></strong>
                <q>{{m.quote}}</q>
                <small v-if="m.turn!==m.evidence_turn">引自上一回合</small>
              </template>
              <span class="text">{{m.text}}</span>
              <small v-if="!matchingCard(m,cards)" class="aside">原卡缺席或已更新。保留后暂存，其他卡无法读取。</small>
            </span>
          </label>
        </div>
      </div>
    </div>
    <footer v-if="!backstage || !configuring">
      <div>
        <button class="link-btn" @click="keep=suggestedMemories(items)">推荐记忆</button>
        <button class="link-btn" @click="keep=[];planKeep=[]">全部清空</button>
      </div>
      <button class="btn primary" :disabled="!keep.length&&!planKeep.length" @click="emit('accept',keep.slice(),planKeep.slice())">
        <BookmarkCheck :size="16"/>{{keep.length}} 条记忆 · {{planKeep.length}} 项计划　{{initial?'确认修改':'筹备下一场'}}
      </button>
    </footer>
  </section>
</template>
<style scoped>
.album{padding:25px;display:flex;flex-direction:column;max-height:min(84vh,820px);overflow:auto}
header,footer,footer div,.filters,nav button,strong{display:flex;align-items:center;gap:12px}
header,footer,nav button{justify-content:space-between}
header,footer,.album>p{flex:none}
header{align-items:flex-start}
h2{font:600 24px/1.4 var(--font-serif);margin-top:6px}
small,p{font-size:12px;line-height:1.75;color:var(--fg-muted)}
p{font-size:13px;margin:12px 0 18px}
.book{display:grid;grid-template-columns:168px minmax(0,1fr);min-height:180px;border-block:1px solid var(--border);overflow:hidden}
nav{background:var(--bg-sunken);padding:14px 10px;overflow:auto}
nav button,.filters button{border:none;background:none;font:inherit;color:var(--fg-muted);cursor:pointer}
nav button{border-radius:6px;width:100%;padding:12px;gap:6px}
nav b,strong{font:600 17px var(--font-serif);overflow-wrap:anywhere}
nav button[aria-pressed=true]{background:var(--bg-elev);color:var(--accent-ink);box-shadow:var(--shadow-sm)}
.page{display:flex;flex-direction:column;min-height:0}
.filters{border-bottom:1px solid var(--border);padding:0 18px;gap:20px}
.filters button{padding:13px 0;border-bottom:2px solid transparent;font-size:13px}
.filters button[aria-pressed=true]{color:var(--accent-ink);border-color:var(--accent);font-weight:600}
.pages{overflow-y:auto;overscroll-behavior:contain}
.pages label{display:flex;padding:16px 20px;gap:12px;cursor:pointer;border-bottom:1px solid var(--border)}
.chosen{background:color-mix(in srgb,var(--accent-soft) 54%,var(--bg-elev))}
.pages label:hover{box-shadow:inset 3px 0 var(--accent-line)}
input[type=checkbox]{flex:none;width:16px;height:16px;margin:3px 0 0;accent-color:var(--accent)}
.text,q{display:block;font-size:14px;line-height:1.85;margin-top:5px;white-space:pre-line}
strong{flex-wrap:wrap;color:var(--accent-ink);margin-top:8px}
em{border-radius:4px;background:var(--warn-soft);color:var(--warn);font:600 12px var(--font-sans);padding:3px 8px}
q{font-family:var(--font-serif);font-size:16px;color:var(--fg-muted);quotes:"「" "」"}
.aside{color:var(--warn)}
.empty{padding:16px}
footer{margin-top:18px;flex-wrap:wrap}
.tabs{padding:0;margin-top:8px;flex:none}
.tabs .reroll{margin-left:auto}
.questions{display:grid;grid-template-columns:140px minmax(0,1fr);gap:18px}
.questions label{font-size:13px;font-weight:600}
.questions small{font-weight:400}
.questions input{width:100%;margin-top:7px}
.generate{margin:22px 0 0 auto;display:flex}
[role=alert]{color:var(--warn)}
.plans{overflow:auto;overscroll-behavior:contain;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;min-height:180px;padding:1px 4px 2px 1px}
.plans label{cursor:pointer;display:flex;flex-direction:column;gap:14px;padding:20px 22px;border:1px solid var(--border);border-radius:8px;transition:background .2s,border-color .2s}
.plans label:hover,.plans .chosen{border-color:var(--accent)}
.plans .chosen{box-shadow:inset 0 3px var(--accent)}
.plan-head{display:flex;align-items:center;gap:12px}
.plan-head b{font:600 21px var(--font-serif)}
.plan-head input{margin-left:auto}
.plans strong{margin:0 0 4px;line-height:1.65}
.step,.signal{font-size:14px;line-height:1.8}
.step{display:grid;grid-template-columns:34px minmax(0,1fr);gap:8px}
.step b{font-size:12px;line-height:25px;color:var(--fg-muted)}
.signal{margin-top:auto;border-top:1px dashed var(--border-strong);padding-top:12px;font-family:var(--font-serif)}
.signal small{display:block;font:12px var(--font-sans);margin-bottom:6px}
@media(prefers-reduced-motion:reduce){.plans label{transition:none}}
@media(max-width:680px){
  .album{padding:16px;max-height:84dvh}
  h2{font-size:19px}
  .book{display:flex;flex-direction:column}
  nav{display:flex;flex:none;padding:6px;gap:6px}
  nav button{white-space:nowrap;padding:8px;width:auto}
  nav b{font-size:14px}
  .pages label{padding:12px 5px;gap:8px}
  .questions,.plans{grid-template-columns:minmax(0,1fr)}
  .plans label{padding:14px;gap:10px}
  .tabs{gap:8px;padding:0}
  .tabs button{font-size:12px}
  p{margin:8px 0 12px;font-size:12px}
  .filters{padding:0 6px;gap:14px}
  .filters button{padding:8px 0}
  footer{margin-top:12px;gap:8px}
  footer .primary{width:100%}
}
@media(max-width:360px){.filters.tabs{gap:6px;padding:0;flex-wrap:wrap}footer .primary{font-size:12px;padding-inline:5px}}
</style>
