<script setup lang="ts">
import {computed} from "vue";
import {sections,type StoryHistory} from "@/api/storyPlan";
const props=defineProps<{history:StoryHistory[]; active?:number|null; current?:number; busy:boolean}>();
defineEmits<{select:[id:number]}>();
const graph=computed(()=>{
  const nodes=[...props.history].reverse();
  const columns=new Map<number,number>();
  const parents=new Set<number>();
  let lanes=0;
  return nodes.map((h,i)=>{
    const parent=nodes.findIndex(v=>v.id===h.parent_id);
    const lane=parent<0?0:parents.has(h.parent_id!)?++lanes:columns.get(h.parent_id!)!;
    if(h.parent_id)parents.add(h.parent_id);
    columns.set(h.id,lane);
    const x=14+lane*15;
    const from=14+(columns.get(h.parent_id!)||0)*15;
    const y=i*92+46;
    const start=parent*92+46;
    return {h,x,y,path:parent<0?"":"M"+from+" "+start+" Q"+from+" "+(start+24)+" "+x+" "+(start+24)+" V"+y};
  });
});
const width=computed(()=>Math.max(30,...graph.value.map(v=>v.x+16)));
</script>
<template>
<div class="versions" v-if="graph.length">
  <div class="lanes"><svg :width="width" :height="graph.length*92" aria-hidden="true">
    <path v-for="v in graph" :key="'p'+v.h.id" :d="v.path" fill="none" stroke="var(--accent-line)" stroke-width="2" :stroke-dasharray="v.h.restart?'4 4':undefined"/>
    <circle v-for="v in graph" :key="v.h.id" :cx="v.x" :cy="v.y" :r="v.h.id===current?7:5" stroke="var(--accent)" stroke-width="2" :fill="v.h.id===active?'var(--accent)':'var(--bg-elev)'"/>
  </svg></div>
  <div class="items">
    <button v-for="{h} in graph" :key="h.id" :disabled="busy" class="history" :aria-current="current===h.id" @click="$emit('select',h.id)" :title="h.message">
      <span>#{{h.id}} · {{h.mode==="discuss"?"讨论":h.mode==="draft"?"整理":"手改"}}{{h.parent_id?"　源自 #"+h.parent_id:""}}{{h.restart?" · 换稿":""}}
        <strong v-if="active===h.id"> 正在使用</strong></span>
      <b>{{h.message}}</b>
      <small>{{h.restart?'底稿 '+(h.draft_id?'#'+h.draft_id:'已重置')+' · ':''}}{{h.changed?.map(k=>sections[k]).join('、')||new Date(h.created_at).toLocaleString("zh-CN")}}</small>
    </button>
  </div>
</div>
</template>
<style scoped>
.versions{display:flex;align-items:flex-start}
.lanes{max-width:30%;overflow-x:auto;scrollbar-width:thin}
.lanes svg{display:block;max-width:none}
.items{min-width:0;flex:1}
.history{display:grid;align-content:center;gap:6px;text-align:left;cursor:pointer;padding:10px 12px;width:100%;height:92px;border:0;background:none;color:var(--fg);border-bottom:1px solid var(--border);font-size:14px;grid-template-columns:minmax(0,1fr)}
.history>*{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.history:hover,.history[aria-current=true]{background:var(--accent-soft);border-radius:8px}
span,small{font-size:12px;color:var(--fg-muted)}
strong{color:var(--accent-ink)}
</style>
