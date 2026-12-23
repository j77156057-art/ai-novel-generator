<script setup lang="ts">
import {computed, nextTick, ref} from "vue";
import type {ReaderStat,StoryPlan} from "@/api/storyPlan";
import {MessagesSquare} from "@lucide/vue";

const props = defineProps<{plan:StoryPlan; compact?:boolean;readers?:ReaderStat[]}>();
const emit = defineEmits<{ask:[text:string]; thread:[index:number]}>();
const last = computed(()=>props.plan.volumes[props.plan.volumes.length-1].end);
const selected = ref(0);
const plot=ref<HTMLElement>();
function reveal(){
  void nextTick(()=>{
    plot.value?.querySelectorAll("button")[selected.value]?.scrollIntoView?.({block:"nearest",inline:"center"});
  });
}
const node = computed(()=>props.plan.timeline[selected.value] || props.plan.timeline[0]);
const reactions=computed(()=>props.readers?.filter(r=>r.chapter<=last.value)||[]);
const sample=computed(()=>reactions.value.find(r=>r.chapter===node.value.chapter));
function x(n:number) { return (n-1)/(last.value-1)*100; }
const path = computed(()=>props.plan.timeline.map(e=>x(e.chapter)+","+(110-e.tension*20)).join(" "));
const pending = computed(()=>props.plan.threads.filter(t=>t.plant<=node.value.chapter && t.resolve>node.value.chapter));
const resolved = computed(()=>props.plan.threads.filter(t=>t.resolve===node.value.chapter));
const gaps = computed(()=>pending.value.filter(t=>node.value.chapter-(t.echo<=node.value.chapter?t.echo:t.plant)>=Math.max(3, Math.ceil(last.value/4))));
const advice = computed(()=>{
  if(gaps.value.length) return "「"+gaps.value[0].question+"」已有至少四分之一篇幅没有新线索，可以补一次呼应。";
  if(pending.value.length>=4) return "读者要同时记住多条线索，可以先解开其中一条。";
  if(resolved.value.length) return "本章计划回答「"+resolved.value[0].question+"」，让答案改变人物的下一步。";
  if(!pending.value.length) return "此处没有悬而未决的伏笔，可以靠人物的选择维持阅读动力。";
  return "读者可能还在等一个答案，"+pending.value[0].question;
});
</script>

<template>
  <figure>
    <figcaption><b>全书节奏</b>
      <select v-model.number="selected" aria-label="选择时间节点" @change="reveal">
        <option v-for="(e,i) in plan.timeline" :key="i" :value="i">第 {{e.chapter}} 章 · 张力 {{e.tension}} / 5</option>
      </select>
    </figcaption>
    <div class="scroll">
      <div class="canvas" :style="{minWidth:Math.max(plan.timeline.length*36,plan.volumes.length*80)+'px'}">
        <div class="volumes">
          <span v-for="(v,i) in plan.volumes" :key="i" :title="v.title" :style="{flex:v.end-v.start+1}">卷 {{i+1}}　{{v.title}}</span>
        </div>
        <div class="plot" ref="plot">
          <svg viewBox="0 0 100 120" preserveAspectRatio="none" aria-hidden="true">
            <defs><linearGradient id="storyInk" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stop-color="currentColor" stop-opacity=".22"/>
              <stop offset="100%" stop-color="currentColor" stop-opacity="0"/>
            </linearGradient></defs>
            <path v-for="y in [10,50,90]" :key="y" :d="'M0 '+y+' h100'" stroke="var(--border)" vector-effect="non-scaling-stroke" stroke-dasharray="3 4"/>
            <polygon :points="'0,110 '+path+' 100,110'" fill="url(#storyInk)"/>
            <polyline :points="path" stroke="currentColor" fill="none" stroke-width="2" vector-effect="non-scaling-stroke"/>
          </svg>
          <i v-for="r in reactions" :key="r.chapter" :style="{left:x(r.chapter)+'%',top:(110-r.anticipation*20)/1.2+'%'}"
             :title="'第'+r.chapter+'章 · '+r.count+'份试读 · 追读意愿 '+r.anticipation"/>
          <button v-for="(e,i) in plan.timeline" :key="e.chapter" :aria-pressed="i===selected"
            :title="'第'+e.chapter+'章 · '+e.event" :aria-label="'第'+e.chapter+'章，张力'+e.tension"
            :style="{left:x(e.chapter)+'%',top:(110-e.tension*20)/1.2+'%'}" @click="selected=i">
          </button>
        </div>
        <div class="axis"><span>第 1 章</span><span>第 {{last}} 章</span></div>
        <template v-if="!compact">
          <button class="track" v-for="(t,i) in plan.threads" :key="i" @click="emit('thread',i)" :title="t.question">
            <span>{{i+1}}　{{t.question}}　·　{{t.plant}} → {{(t.echo_points||[]).map(p=>p.chapter).join(' → ')||t.echo}} → {{t.resolve}} 章</span>
            <i :style="{left:x(t.plant)+'%', width:(x(t.resolve)-x(t.plant))+'%'}">
              <b v-for="(point,j) in (t.echo_points?.length?t.echo_points:[{chapter:t.echo}])" :key="j" :style="{left:(point.chapter-t.plant)/(t.resolve-t.plant)*100+'%'}" :title="'第'+point.chapter+'章回响'"/>
            </i>
          </button>
        </template>
      </div>
    </div>
    <small v-if="reactions.length">橙色方点为试读追读意愿均值，曲线为计划张力。两项均按 1 到 5 标示。</small>
    <small v-if="!compact && plan.threads.length">○ 埋设　◆ 强化　● 回收　·　选择伏笔查看原委</small>
    <div class="reading" aria-live="polite">
      <b>第 {{node.chapter}} 章　{{node.time}}</b><small>张力 {{node.tension}} / 5</small>
      <p>{{node.event}}</p>
      <p v-if="sample">本章 {{sample.count}} 份试读 · 追读意愿 {{sample.anticipation}} / 5　偏慢 {{sample.slow}} · 合适 {{sample.right}} · 偏快 {{sample.fast}}</p>
      <div>读者期待 · {{pending.length}} 个问题待解　{{resolved.length}} 个计划回收</div>
      <p>{{advice}}</p>
      <small>按悬念数量与等待章数推算，仅供创作参考。</small>
      <button class="link-btn" @click="emit('ask','第'+node.chapter+'章，'+advice+' 讨论一下怎样调整张力和读者预期，保留人物动机。')"><MessagesSquare :size="14"/>聊聊这一章</button>
    </div>
  </figure>
</template>

<style scoped>
figure { margin:24px 0 12px; color:var(--fg); font-size:14px }
figcaption,.axis,.volumes { display:flex; justify-content:space-between; align-items:center; gap:6px }
figcaption b { font:600 19px var(--font-serif) }
select { font:inherit; font-size:13px; background:var(--bg-elev); color:var(--accent-ink); border:1px solid var(--border); border-radius:5px; padding:6px; min-width:0; max-width:62% }
small,.axis { color:var(--fg-muted); font-size:12px }
.scroll { overflow-x:auto; margin:0 -12px; scrollbar-width:thin }
.canvas { margin:16px 16px 8px }
.volumes span { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; background:var(--bg-sunken); padding:5px 6px; text-align:center; font-size:12px; color:var(--fg-muted) }
.volumes span:nth-child(odd) { color:var(--accent-ink); background:var(--accent-soft) }
.plot { height:118px; position:relative; margin-top:10px; color:var(--accent) }
.plot svg { width:100%; height:100%; overflow:visible }
.plot i { position:absolute; width:11px; height:11px; transform:translate(-50%,-50%); background:var(--warn); box-shadow:0 0 0 2px var(--bg-elev); z-index:1; pointer-events:none }
.plot button { position:absolute; width:28px; height:28px; transform:translate(-50%,-50%); border:0; background:none; cursor:pointer; padding:0 }
.plot button:after { content:""; display:block; margin:auto; width:8px; height:8px; background:var(--bg-elev); border:2px solid var(--accent); border-radius:100%; transition:.18s }
.plot button:is(:hover,[aria-pressed=true]):after { background:var(--accent); box-shadow:0 0 0 5px var(--accent-soft) }
.track { width:100%; position:relative; display:block; background:none; border:0; text-align:left; color:var(--accent-ink); margin-top:14px; padding:0 0 13px; cursor:pointer; font-size:13px }
.track span { display:block; position:sticky; left:16px; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; max-width: min(100%,55ch,70vw) }
.track:nth-child(even) { color:var(--warn) }
.track i { position:absolute; bottom:0; height:2px; background:currentColor }
.track i:before,.track i:after,.track b { content:""; position:absolute; top:-3px; width:8px; height:8px; background:currentColor; border-radius:100%; transform:translateX(-50%) }
.track i:before { left:0; border:2px solid; background:var(--bg-elev); box-sizing:border-box }
.track i:after { left:100% }
.track b { transform:translateX(-50%) rotate(45deg); border-radius:0 }
.track:hover span { text-decoration:underline }
.reading { margin-top:14px; padding:15px 18px; background:var(--bg-sunken); border-left:2px solid var(--accent-line); line-height:1.8 }
.reading b+small { margin-left:12px }
.reading div { color:var(--accent-ink); font-weight:600 }
.reading p { margin:4px 0 10px }
.reading button { display:inline-flex; align-items:center; gap:5px; margin-left:10px; white-space:nowrap }
</style>
