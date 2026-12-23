<script setup lang="ts">
import {computed} from "vue";
import {ArrowUpRight} from "@lucide/vue";
import type {BlueprintRepair,SharedStoryFact,StoryPlan} from "@/api/storyPlan";

const props=defineProps<{
  facts?:SharedStoryFact[];
  issue?:string;
  repairs?:BlueprintRepair[];
  threads:StoryPlan["threads"];
  chapterCount:number;
}>();
const emit=defineEmits<{locate:[chapter:number]}>();
const revisedCount=computed(()=>props.repairs?.filter(item=>item.status==="applied").length??0);
const anchorLabels={plant:"埋设",echo:"回响",resolve:"回收"};
const milestoneLabels={hint:"伏笔出现",reader:"读者获知",character:"人物获知",public:"公开",consequence:"行动后果"};
const repairLabels={
  applied:"已调整候选蓝图",
  kept:"保留原样，待核对",
  author_locked:"已确认章纲，保持原样",
  false_positive:"复核未支持此疑点",
};
const issueLabels={early_reveal:"可能提前揭晓",missing_payoff:"可能缺少兑现"};
function chapterExists(chapter:number){
  return Number.isInteger(chapter)&&chapter>0&&chapter<=props.chapterCount;
}
function threadLabel(thread:number){
  return props.threads[thread-1]?.question||`伏笔 ${thread}`;
}
</script>

<template>
  <p v-if="issue" class="planning-warning" role="status">
    <strong>本次未完成跨伏笔核对。</strong> {{issue}}
  </p>
  <details v-if="facts?.length" class="planning-disclosure">
    <summary>跨伏笔事实 <span class="count">{{facts.length}} 条</span></summary>
    <p class="planning-note">这里记录总纲打算在哪一章给出线索、让谁得知，以及它将引发什么后果。采用前可以逐条核对。</p>
    <details v-for="fact in facts" :key="fact.id" class="planning-item">
      <summary>{{fact.statement}}</summary>
      <ul v-if="fact.milestones.length" class="milestones" aria-label="事实节点">
        <li v-for="(milestone,i) in fact.milestones" :key="i">
          <b>第 {{milestone.chapter}} 章 · {{milestoneLabels[milestone.kind]}}</b>
          <span v-if="milestone.character" class="muted"> · {{milestone.character}}</span>
          <p>{{milestone.note}}</p>
          <button v-if="chapterExists(milestone.chapter)" class="locate" type="button"
            :aria-label="`定位第 ${milestone.chapter} 章蓝图`" @click="emit('locate',milestone.chapter)">
            定位蓝图 <ArrowUpRight :size="14" aria-hidden="true"/>
          </button>
        </li>
      </ul>
      <div v-for="(anchor,i) in fact.anchors" :key="i" class="anchor">
        <b>「{{threadLabel(anchor.thread)}}」</b>
        <span class="muted">第 {{anchor.chapter}} 章 · {{anchorLabels[anchor.stage]}}</span>
        <blockquote>{{anchor.quote}}</blockquote>
      </div>
    </details>
  </details>
  <details v-if="repairs?.length" class="planning-disclosure">
    <summary>章纲返修 <span class="count">{{revisedCount}} 项已调整 / {{repairs.length}} 项核对</span></summary>
    <p class="planning-note">返修只作用于候选蓝图，已确认章纲和正文保持原样。采用前仍可检查每项依据。</p>
    <details v-for="(repair,i) in repairs" :key="i" class="planning-item">
      <summary>
        第 {{repair.chapter}} 章 · {{issueLabels[repair.issue]}}
        <span class="status" :data-status="repair.status">{{repairLabels[repair.status]}}</span>
      </summary>
      <p v-if="repair.thread>0" class="muted">「{{threadLabel(repair.thread)}}」</p>
      <figure v-if="repair.quote">
        <figcaption>原候选引文</figcaption>
        <blockquote>{{repair.quote}}</blockquote>
      </figure>
      <figure v-if="repair.status==='applied'&&repair.updated_quote">
        <figcaption>返修后引文</figcaption>
        <blockquote>{{repair.updated_quote}}</blockquote>
      </figure>
      <p>{{repair.reason}}</p>
      <button v-if="chapterExists(repair.chapter)" class="locate" type="button"
        :aria-label="`定位第 ${repair.chapter} 章蓝图`" @click="emit('locate',repair.chapter)">
        定位蓝图 <ArrowUpRight :size="14" aria-hidden="true"/>
      </button>
    </details>
  </details>
</template>

<style scoped>
.planning-disclosure,.planning-warning { margin:12px 0 8px; padding-top:10px; border-top:1px solid var(--border); }
.planning-warning strong,.planning-disclosure > summary { color:var(--fg); }
summary { cursor:pointer; overflow-wrap:anywhere; }
summary:focus-visible,.locate:focus-visible { outline:2px solid var(--accent); outline-offset:3px; border-radius:3px; }
.planning-note,.planning-warning,.muted { color:var(--fg-muted); }
.count { color:var(--fg-muted); font-size:12px; margin-inline-start:6px; font-variant-numeric:tabular-nums; }
.planning-item { border-radius:6px; border:1px solid var(--border); padding:8px 10px; margin:7px 0; }
.planning-item[open] > summary { margin-bottom:8px; }
.planning-item > summary { color:var(--fg); min-height:24px; line-height:1.6; }
.milestones { margin:8px 0; padding:0 0 0 14px; display:grid; gap:8px; }
.milestones p { margin:4px 0; }
.anchor { border-top:1px solid var(--border); margin-top:8px; padding-top:7px; }
.anchor .muted { display:block; }
figure { margin:8px 0; }
blockquote { color:var(--fg); margin:4px 0; padding-inline-start:9px; border-inline-start:2px solid var(--border); overflow-wrap:anywhere; }
.status { display:inline-block; margin-inline-start:6px; color:var(--fg-muted); font-size:12px; }
.status[data-status="applied"] { color:var(--accent-ink); }
.locate { display:inline-flex; min-height:30px; gap:4px; align-items:center; padding:0; font:inherit; border:0; background:none; cursor:pointer; color:var(--accent-ink); }
</style>
