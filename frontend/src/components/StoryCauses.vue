<script setup lang="ts">
import {computed,ref} from "vue";
import type {StoryPlan,StoryEdge} from "@/api/storyPlan";
const props=defineProps<{plan:StoryPlan;links:StoryEdge[];editable:boolean;busy:boolean}>();
const emit=defineEmits<{save:[links:StoryEdge[]];ask:[text:string]}>();
const selected=ref(0);
const target=ref(1);
const reason=ref("");
const nodes=ref<HTMLElement>();
const events=computed(()=>props.plan.timeline);
const node=computed(()=>events.value[selected.value]);
const edges=computed(()=>props.links.filter(e=>e.source===node.value.chapter||e.target===node.value.chapter));
const diagram=computed(()=>edges.value.map((edge,i)=>{
  const x=(n:number)=>20+events.value.findIndex(v=>v.chapter===n)*74;
  const y=25+i*14;
  return {...edge,d:"M"+x(edge.source)+" 0 V"+y+" H"+x(edge.target)+" V8 l-4 5 m4 -5 l4 5"};
}));
const duplicate=computed(()=>props.links.some(v=>v.source===node.value.chapter&&v.target===events.value[target.value]?.chapter));
function choose(i:number){
  selected.value=i;
  target.value=i+1;
  reason.value="";
  nodes.value?.querySelectorAll("button")[i]?.scrollIntoView?.({block:"nearest",inline:"center"});
}
function jump(chapter:number){choose(events.value.findIndex(e=>e.chapter===chapter))}
function add(){
  if(!reason.value.trim()||duplicate.value)return;
  emit("save",[...props.links,{source:node.value.chapter,target:events.value[target.value].chapter,reason:reason.value.trim()}]);
}
</script>
<template>
<section>
  <h3>因果图</h3>
  <small>选中一章查看前因与后果。连线只表示作者确认的因果关系。</small>
  <div class="flow">
    <div class="nodes" ref="nodes">
      <button v-for="(e,i) in events" :key="e.chapter" :aria-pressed="selected===i" @click="choose(i)" :title="e.event">{{e.chapter}} 章</button>
    </div>
    <svg v-if="diagram.length" :width="events.length*74" :height="diagram.length*14+20" aria-hidden="true">
      <path v-for="e in diagram" :key="e.source+'-'+e.target" :d="e.d" fill="none" stroke="currentColor" stroke-width="1.5"/>
    </svg>
  </div>
  <p><b>第 {{node.chapter}} 章</b>　{{node.cause}} → {{node.event}}</p>
  <p v-for="edge in edges" :key="edge.source+'-'+edge.target" class="edge">
    <button class="link-btn" @click="jump(edge.source)">{{edge.source}} 章</button> →
    <button class="link-btn" @click="jump(edge.target)">{{edge.target}} 章</button>　{{edge.reason}}
    <button class="link-btn" v-if="editable" :disabled="busy" @click="emit('save',links.filter(e=>e!==edge))">解除</button>
  </p>
  <form v-if="editable&&selected<events.length-1" @submit.prevent="add">
    <label>导致 <select v-model.number="target" class="input" aria-label="后果章节">
      <option v-for="(e,i) in events.slice(selected+1)" :key="e.chapter" :value="i+selected+1">第 {{e.chapter}} 章</option>
    </select></label>
    <input class="input" v-model="reason" maxlength="600" aria-label="因果理由" placeholder="哪个选择导致了后果？" required/>
    <button class="btn" :disabled="busy||duplicate||!reason.trim()">{{duplicate?'已连接':'连接'}}</button>
  </form>
  <button class="link-btn" @click="emit('ask','第'+node.chapter+'章的行动是「'+node.event+'」。请检查前因是否充分、后果是否不可逆，并指出应该在哪一章铺垫。')">讨论这处因果</button>
</section>
</template>
<style scoped>
section{padding:18px 0;border-bottom:1px solid var(--border);line-height:1.8;font-size:14px}
h3{margin:0;font:600 19px var(--font-serif)}
small{color:var(--fg-muted)}
.flow{overflow:auto;color:var(--accent);margin-top:14px}
.nodes{display:flex;gap:12px}
.nodes button{flex:0 0 62px;border:1px solid var(--border);background:var(--bg);color:var(--fg);padding:7px 0;border-radius:6px;cursor:pointer}
.nodes button[aria-pressed=true]{background:var(--accent);color:var(--accent-fg)}
.edge{border-left:2px solid var(--accent-line);padding-left:12px;color:var(--accent-ink)}
.edge button:last-child{margin-left:10px}
form{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:14px 0}
input{min-width:120px;flex:1}
select{width:auto}
</style>
