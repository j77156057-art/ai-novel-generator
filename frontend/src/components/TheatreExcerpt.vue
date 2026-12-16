<script setup lang="ts">
import {computed, ref, watch} from "vue";
import {useRouter} from "vue-router";
import {X} from "@lucide/vue";
import type {Performance} from "@/api/theatre";
import {comparison, excerpt} from "@/utils/theatre";

const props = defineProps<{pid:number; performance:Performance; short:boolean; alternative?:Performance}>();
const emit = defineEmits<{close:[]}>();
const router = useRouter();
const selected = ref([props.performance.summary.id]);
const fromSelection = computed(()=>props.alternative ? comparison(props.performance,props.alternative)
  : excerpt(props.performance, props.performance.rounds.filter(r=>selected.value.includes(r.id))));
const draft = ref(fromSelection.value);
const edited = computed(()=>draft.value!==fromSelection.value);
const invalid = computed(()=>!selected.value.length || !draft.value.trim() || draft.value.length>3000);
watch(fromSelection, value=>{ draft.value=value; });
function send(path:"assistant"){
  if (invalid.value) return;
  const state = { manuscriptDraft: draft.value };
  void router.push({path:"/projects/"+props.pid+"/"+path, state});
}
function sendToWriting(){
  if (invalid.value) return;
  const instruction = [
    "把下面这段角色排演当作本章的剧情素材。",
    "先尊重作品现有总纲、人物卡和已经发生的事实，再把它改写成正式小说正文。",
    "不要照抄幕后判断、主持悬念或游戏说明。补足场景动作、感官和叙事连接，让冲突自然落地。",
    "",
    draft.value,
  ].join("\n");
  void router.push({path:"/projects/"+props.pid, state:{
    theatreDraft:instruction,
    theatreChapter:props.performance.scene.chapter,
    theatreSourceId:props.performance.summary.id,
  }});
}
</script>

<template>
  <header>
    <h2>{{alternative?'讨论两种走向':'摘录去讨论'}}</h2>
    <button class="btn ghost" aria-label="关闭" @click="emit('close')"><X :size="17"/></button>
  </header>
  <p>仅摘录台前经过。请先核对临场补出的细节，接下来还可以修改，需手动发送。</p>
  <div class="choices" v-if="!alternative">
    <label v-for="(r,i) in performance.rounds" :key="r.id">
      <input type="checkbox" :disabled="edited" v-model="selected" :value="r.id"/> 第 {{i+1}} 回
    </label>
    <button v-if="edited" class="link-btn" @click="draft=fromSelection">撤销编辑并重选</button>
  </div>
  <textarea aria-label="讨论草稿" v-model="draft" rows="12" class="input"/>
  <p :class="{over:draft.length>3000}">{{draft.length}} / 3000 {{draft.length>3000?'请删减后继续':''}}</p>
  <div class="choices">
    <button class="btn primary" :disabled="invalid" @click="send('assistant')">带给助手</button>
    <button class="btn" :disabled="invalid" @click="sendToWriting">带到正文</button>
  </div>
</template>
<style scoped>
header,.choices{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between}
p{font-size:13px;color:var(--fg-muted)}
.over{color:var(--danger)}
textarea{margin-top:14px;width:100%;line-height:1.9}
</style>
