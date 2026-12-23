<script setup lang="ts">
import {computed,nextTick,ref} from "vue";
import {ChevronLeft,ChevronRight} from "@lucide/vue";
import type {StoryPlan} from "@/api/storyPlan";

const props=defineProps<{chapters:string[];volumes:StoryPlan["volumes"]}>();
const pageSize=10;
const volumeIndex=ref(0);
const page=ref(0);
const chapterInput=ref<number|string>("");
const selected=ref(0);
const details=ref<HTMLDetailsElement>();
const ranges=computed(()=>{
  const available=props.volumes
    .filter(volume=>volume.start<=props.chapters.length)
    .map(volume=>({...volume,end:Math.min(volume.end,props.chapters.length)}));
  return available.length?available:[{title:"全书",start:1,end:props.chapters.length}];
});
const current=computed(()=>ranges.value[volumeIndex.value]??ranges.value[0]);
const start=computed(()=>current.value.start+page.value*pageSize);
const end=computed(()=>Math.min(start.value+pageSize-1,current.value.end));
const visible=computed(()=>props.chapters.slice(start.value-1,end.value));

function chooseVolume(){
  page.value=0;
  selected.value=0;
  chapterInput.value="";
}
function step(delta:number){
  page.value+=delta;
  selected.value=0;
}
async function focusChapter(chapter:number){
  if(!Number.isInteger(chapter)||chapter<1||chapter>props.chapters.length)return;
  const index=ranges.value.findIndex(volume=>volume.start<=chapter&&chapter<=volume.end);
  if(index<0)return;
  volumeIndex.value=index;
  page.value=Math.floor((chapter-current.value.start)/pageSize);
  chapterInput.value=chapter;
  selected.value=chapter;
  if(details.value)details.value.open=true;
  await nextTick();
  const row=details.value?.querySelector<HTMLElement>(`[data-chapter="${chapter}"]`);
  row?.focus({preventScroll:true});
  row?.scrollIntoView?.({block:"nearest"});
}
defineExpose({focusChapter});
</script>

<template>
  <details ref="details" class="blueprint">
    <summary>分章蓝图 · {{chapters.length}} 章</summary>
    <div class="toolbar">
      <label v-if="ranges.length>1">
        <span>分卷</span>
        <select v-model.number="volumeIndex" @change="chooseVolume">
          <option v-for="(range,index) in ranges" :key="range.start" :value="index">第 {{index+1}} 卷 · {{range.title}}</option>
        </select>
      </label>
      <form class="jump" @submit.prevent="focusChapter(Number(chapterInput))">
        <label>
          <span>定位章号</span>
          <input v-model.number="chapterInput" type="number" inputmode="numeric" required :min="1" :max="chapters.length" placeholder="章号">
        </label>
        <button type="submit">查看</button>
      </form>
    </div>
    <div class="pager">
      <button type="button" aria-label="上一页章纲" :disabled="page===0" @click="step(-1)"><ChevronLeft :size="15"/></button>
      <span aria-live="polite">第 {{start}}–{{end}} 章 / 本卷第 {{current.start}}–{{current.end}} 章</span>
      <button type="button" aria-label="下一页章纲" :disabled="end>=current.end" @click="step(1)"><ChevronRight :size="15"/></button>
    </div>
    <ol :start="start">
      <li v-for="(text,index) in visible" :key="start+index" :data-chapter="start+index"
          tabindex="-1" :aria-current="selected===start+index?'location':undefined">
        <span class="chapter-number">{{start+index}}</span>
        <span>{{text}}</span>
      </li>
    </ol>
  </details>
</template>

<style scoped>
.blueprint { border-top:1px solid var(--border); margin:12px 0; padding-top:10px; }
summary { cursor:pointer; font-weight:600; color:var(--fg); }
.toolbar,.pager,.jump,label { display:flex; align-items:center; gap:8px; }
.toolbar { justify-content:space-between; flex-wrap:wrap; margin:12px 0 8px; }
label { min-width:0; }
label span { white-space:nowrap; }
select,input,button { font:inherit; color:var(--fg); border:1px solid var(--border); border-radius:6px; background:var(--bg); min-height:34px; }
select,input { padding:0 7px; }
select { max-width:min(44vw,240px); }
input { width:72px; }
button { padding:0 8px; cursor:pointer; }
button:disabled { cursor:default; opacity:.45; }
.pager { justify-content:space-between; text-align:center; padding:7px 0; font-variant-numeric:tabular-nums; }
.pager button { display:grid; place-items:center; min-width:34px; }
ol { padding:0; margin:0; list-style:none; }
li { display:grid; grid-template-columns:30px minmax(0,1fr); gap:9px; padding:9px 5px; border-top:1px solid var(--border); color:var(--fg); line-height:1.65; white-space:pre-wrap; }
.chapter-number { color:var(--fg-muted); text-align:right; font-variant-numeric:tabular-nums; }
li[aria-current] { background:var(--bg); box-shadow:inset 3px 0 var(--accent); }
:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
</style>
