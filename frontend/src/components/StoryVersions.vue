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
    const y=i*110+55;
    const start=parent*110+55;
    return {h,x,y,path:parent<0?"":"M"+from+" "+start+" Q"+from+" "+(start+24)+" "+x+" "+(start+24)+" V"+y};
  });
});
const width=computed(()=>Math.max(30,...graph.value.map(v=>v.x+16)));
function impact(h:StoryHistory){
  const counts=h.canonical_change?.counts;
  if(!counts)return "";
  const chapter=counts.chapter||{added:0,removed:0,changed:0};
  const characters=counts.character_arc||{added:0,removed:0,changed:0};
  const relationships=counts.relationship||{added:0,removed:0,changed:0};
  const threads=counts.thread||{added:0,removed:0,changed:0};
  const volumes=counts.volume||{added:0,removed:0,changed:0};
  const overview=counts.overview||{added:0,removed:0,changed:0};
  const facts=counts.shared_fact||{added:0,removed:0,changed:0};
  const format=(label:string,value:{added:number;removed:number;changed:number})=>{
    const total=value.added+value.removed+value.changed;
    return total?`${label} ${total}项`:"";
  };
  return [format("概况",overview),format("分卷",volumes),format("章节",chapter),format("人物弧",characters),format("关系",relationships),format("伏笔",threads),format("共享事实",facts)]
    .filter(Boolean).join(" · ")||"本版未改动核心剧情节点";
}
function details(h:StoryHistory){
  const chapterRanges=h.canonical_change?.chapter_ranges||{};
  const rangeText=(action:string,label:string)=>{
    const ranges=chapterRanges[action]||[];
    return ranges.length?`${label}章节 ${ranges.map(([start,end])=>start===end?start:`${start}-${end}`).join(", ")}`:"";
  };
  const chapters=[rangeText("added","新增"),rangeText("removed","移除"),rangeText("changed","调整")].filter(Boolean).join("\n");
  const actionNames:{[key:string]:string}={added:"新增",removed:"移除",changed:"调整"};
  const examples=h.canonical_change?.examples?.map(item=>`${actionNames[item.action]||"更新"} ${item.label}\n${item.before} → ${item.after}`).join("\n\n")||"";
  return [chapters,examples].filter(Boolean).join("\n\n");
}
</script>
<template>
<div class="versions" v-if="graph.length">
  <div class="lanes"><svg :width="width" :height="graph.length*110" aria-hidden="true">
    <path v-for="v in graph" :key="'p'+v.h.id" :d="v.path" fill="none" stroke="var(--accent-line)" stroke-width="2" :stroke-dasharray="v.h.restart?'4 4':undefined"/>
    <circle v-for="v in graph" :key="v.h.id" :cx="v.x" :cy="v.y" :r="v.h.id===current?7:5" stroke="var(--accent)" stroke-width="2" :fill="v.h.id===active?'var(--accent)':'var(--bg-elev)'"/>
  </svg></div>
  <div class="items">
    <button v-for="{h} in graph" :key="h.id" :disabled="busy" class="history" :aria-current="current===h.id" @click="$emit('select',h.id)" :title="h.message">
      <span>#{{h.id}} · {{h.mode==="discuss"?"讨论":h.mode==="draft"?"整理":"手改"}}{{h.parent_id?"　源自 #"+h.parent_id:""}}{{h.restart?" · 换稿":""}}
        <strong v-if="active===h.id"> 正在使用</strong></span>
      <b>{{h.message}}</b>
      <small>{{h.restart?'底稿 '+(h.draft_id?'#'+h.draft_id:'已重置')+' · ':''}}{{h.changed?.map(k=>sections[k]).join('、')||new Date(h.created_at).toLocaleString("zh-CN")}}</small>
      <small v-if="h.canonical_change" :title="details(h)">剧情差异 · {{impact(h)}}<template v-if="h.canonical_change.omitted_examples"> · 另有 {{h.canonical_change.omitted_examples}} 项</template></small>
    </button>
  </div>
</div>
</template>
<style scoped>
.versions{display:flex;align-items:flex-start}
.lanes{max-width:30%;overflow-x:auto;scrollbar-width:thin}
.lanes svg{display:block;max-width:none}
.items{min-width:0;flex:1}
.history{display:grid;align-content:center;gap:6px;text-align:left;cursor:pointer;padding:10px 12px;width:100%;height:110px;border:0;background:none;color:var(--fg);border-bottom:1px solid var(--border);font-size:14px;grid-template-columns:minmax(0,1fr)}
.history>*{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.history:hover,.history[aria-current=true]{background:var(--accent-soft);border-radius:8px}
span,small{font-size:12px;color:var(--fg-muted)}
strong{color:var(--accent-ink)}
</style>
