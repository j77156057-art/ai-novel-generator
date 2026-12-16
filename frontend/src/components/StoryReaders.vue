<script setup lang="ts">
import {ref} from "vue";
import {api} from "@/api/client";
import type {StoryRoom,ReaderVote} from "@/api/storyPlan";
import {errorText} from "@/utils/errors";
const props=defineProps<{pid:number;room:StoryRoom;last:number}>();
const emit=defineEmits<{saved:[room:StoryRoom];ask:[text:string]}>();
const chapter=ref(1);
const draft=ref<ReaderVote>();
const excerpt=ref("");
const notice=ref("");
const busy=ref(false);
async function lookup(){
  busy.value=true;
  notice.value="";
  try{
    const r=await api.storyReading(props.pid,props.room.active!,chapter.value);
    excerpt.value=r.excerpt;
    draft.value={chapter:r.chapter,version:r.version,pace:"right",reader:"",anticipation:3,note:""};
  }catch(e){notice.value=errorText(e)}
  finally{busy.value=false}
}
async function save(){
  if(!draft.value)return;
  busy.value=true;
  try{
    emit("saved",await api.storyReader(props.pid,props.room.active!,draft.value));
    draft.value=undefined;
    notice.value="已更新当前稿的试读统计";
  }catch(e){notice.value=errorText(e)}
  finally{busy.value=false}
}
</script>
<template>
<section>
  <h3>试读反馈</h3>
  <small>按当前章节原文统计。同一代号重复录入会更新评分，改稿后旧评分不再计入。</small>
  <article v-for="r in room.readers" :key="r.chapter">
    <b>第 {{r.chapter}} 章 · {{r.count}} 份反馈</b>　追读意愿 {{r.anticipation}} / 5
    <div class="bar" aria-hidden="true"><i :style="{flex:r.slow}"/><i :style="{flex:r.right}"/><i :style="{flex:r.fast}"/></div>
    偏慢 {{r.slow}}　合适 {{r.right}}　偏快 {{r.fast}}
    <p v-for="(note,i) in r.notes" :key="i">“{{note}}”</p>
    <button class="link-btn" @click="emit('ask','第'+r.chapter+'章收到了'+r.count+'份试读反馈，追读意愿均值为'+r.anticipation+'/5，其中偏慢'+r.slow+'、合适'+r.right+'、偏快'+r.fast+'。请结合时间线分析节奏，说明哪些意见值得采纳，哪些需要更多样本。')">讨论这组反馈</button>
  </article>
  <form v-if="!draft" @submit.prevent="lookup">
    <label>章节 <input aria-label="试读章号" class="input" type="number" v-model.number="chapter" min="1" :max="last" required/></label>
    <button class="btn" :disabled="busy">录入试读反馈</button>
  </form>
  <form v-else @submit.prevent="save">
    <p>第 {{draft.chapter}} 章 · {{excerpt}}</p>
    <input aria-label="试读代号" class="input" v-model="draft.reader" placeholder="试读代号，避免使用真名" maxlength="48" required/>
    <label>节奏 <select class="input" v-model="draft.pace"><option value="slow">偏慢</option><option value="right">合适</option><option value="fast">偏快</option></select></label>
    <label>追读意愿 <select class="input" v-model.number="draft.anticipation"><option v-for="n in 5" :key="n">{{n}}</option></select> / 5</label>
    <textarea aria-label="试读意见" class="input" v-model="draft.note" maxlength="300" placeholder="可选，记录读者在哪个情节想继续读或放下书"/>
    <button class="btn primary" :disabled="busy">保存反馈</button>
    <button class="btn" type="button" :disabled="busy" @click="draft=undefined;notice=''">取消</button>
  </form>
  <p role="status">{{notice}}</p>
</section>
</template>
<style scoped>
section{font-size:14px;line-height:1.85;margin:22px 0}
h3{font:600 19px var(--font-serif);margin:0}
small,p{color:var(--fg-muted)}
article{padding:14px 0;border-bottom:1px solid var(--border)}
article button{margin-left:12px}
.bar,form{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}
.bar{gap:0;height:6px;margin:10px 0;background:var(--bg-sunken);border-radius:5px;overflow:hidden}
.bar i{height:100%;background:var(--warn)}
.bar i:nth-child(2){background:var(--accent)}
.bar i:last-child{background:var(--info)}
input[type=number]{width:90px}
select{width:auto}
textarea{width:100%;min-height:80px}
</style>
