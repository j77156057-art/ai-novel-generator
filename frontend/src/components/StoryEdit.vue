<script setup lang="ts">
import {computed,ref} from "vue";
import {sections,type Section,type StoryPlan} from "@/api/storyPlan";

const props=defineProps<{plan:StoryPlan; section:Section; busy:boolean}>();
const emit=defineEmits<{save:[value:StoryPlan]; cancel:[]}>();
const draft=ref<StoryPlan>(JSON.parse(JSON.stringify(props.plan)));
const tab=ref(props.section);
const fields={
  overview:{premise:"一句话故事",synopsis:"剧情概况",ending:"终局与余韵"},
  volumes:{title:"卷名",start:"起章",end:"末章",goal:"阶段目标",turn:"转折和代价"},
  timeline:{chapter:"章号",time:"故事时间",cause:"起因",event:"选择与后果",tension:"张力（1 到 5）"},
  characters:{name:"姓名",debut:"出场章",desire:"想得到什么",motive:"行动动机",flaw:"弱点",change:"人物转变"},
  threads:{question:"核心问题",plant:"埋设章",clue:"线索",echo:"强化章",escalation:"新变化",resolve:"回收章",answer:"答案与行动",evidence:"核对短词（用顿号分开）"},
};
type Row=Record<string,string|number|string[]>;
const rows=computed<Row[]>(()=>tab.value==="overview"?[draft.value.overview]:draft.value[tab.value]);
const labels=computed<Record<string,string>>(()=>fields[tab.value]);
const integers=["start","end","chapter","tension","debut","plant","echo","resolve"];
const problem=ref("");
function save(){
  const p=draft.value;
  for(const key of Object.keys(sections) as Section[]){
    const items=key==="overview"?[p.overview]:p[key];
    if(items.some(item=>Object.values(item).some(v=>typeof v==="string"?!v.trim():Array.isArray(v)?!v.length:false))){
      problem.value="请补齐「"+sections[key]+"」中的空白项。";
      tab.value=key;
      return;
    }
  }
  const last=p.volumes[p.volumes.length-1].end;
  if(p.volumes.some((v,i)=>v.start!==(i?p.volumes[i-1].end+1:1)||v.end<v.start)){
    problem.value="分卷须从第 1 章连续排列，不能跳章或重叠。";
    tab.value="volumes";
  }else if(p.timeline[0].chapter!==1||p.timeline[p.timeline.length-1].chapter!==last||
      p.timeline.some((e,i)=>i&&p.timeline[i-1].chapter>=e.chapter)){
    problem.value="时间线须从第 1 章递增到第 "+last+" 章，每章保留一个节点。";
    tab.value="timeline";
  }else if(p.characters.some(c=>c.debut>last)||new Set(p.characters.map(c=>c.name.trim())).size!==p.characters.length){
    problem.value="请检查人物是否重名，出场章不能晚于第 "+last+" 章。";
    tab.value="characters";
  }else if(p.threads.some(t=>t.plant>=t.echo||t.echo>=t.resolve||t.resolve>last||t.evidence.length>5)){
    problem.value="请按埋设、强化、回收的顺序填写章号，核对短词最多 5 个。";
    tab.value="threads";
  }else{
    problem.value="";
    emit("save",p);
  }
}
function add() {
  const item=Object.fromEntries(Object.keys(labels.value).map(k=>[k,integers.includes(k)?1:k==="evidence"?[]:""]));
  if(tab.value==="timeline"){
    const events=draft.value.timeline;
    item.chapter=events[events.length-2].chapter+1;
    rows.value.splice(-1,0,item);
  }else{
    if(tab.value==="volumes")item.start=item.end=draft.value.volumes.at(-1)!.end+1;
    rows.value.push(item);
  }
}
function words(row:Row,event:Event){
  row.evidence=(event.target as HTMLInputElement).value.split(/[、,，]/).map(s=>s.trim()).filter(Boolean);
}
</script>

<template>
<form @submit.prevent="save">
  <select v-model="tab" class="input" aria-label="编辑部分"><option v-for="(label,k) in sections" :key="k" :value="k">{{label}}</option></select>
  <p v-if="problem" role="alert">{{problem}}</p>
  <div class="sheets" :key="tab">
    <fieldset v-for="(row,i) in rows" :key="tab+i">
      <legend>{{sections[tab]}} {{i+1}}</legend>
      <label v-for="(label,key) in labels" :key="key">
        {{label}}
        <input class="input" v-if="integers.includes(key)" type="number" min="1" :max="key==='tension'?5:9999" required v-model.number="row[key]"/>
        <input class="input" v-else-if="key==='evidence'" required :value="(row[key] as string[]).join('、')" @change="words(row,$event)"/>
        <textarea class="input" v-else v-model="row[key]" required :rows="key==='synopsis'?7:2" :maxlength="key==='synopsis'?4000:600"/>
      </label>
      <button v-if="tab!=='overview' && (tab==='threads'||rows.length>(tab==='timeline'?2:1))" type="button" class="link-btn" @click="rows.splice(i,1)">移除这一项</button>
    </fieldset>
    <button type="button" class="btn" v-if="tab!=='overview'" @click="add">＋ 新增一项</button>
  </div>
  <footer><button class="btn" type="button" :disabled="busy" @click="emit('cancel')">取消</button>
    <button class="btn primary" :disabled="busy">另存一版</button></footer>
</form>
</template>

<style scoped>
.sheets { max-height:50dvh; overflow:auto; margin:14px 0 }
p { color:var(--warn); line-height:1.7 }
fieldset { border:1px solid var(--border); min-width:0; margin:8px 0; padding:12px; border-radius:8px }
legend { color:var(--accent-ink); font-weight:600 }
label { display:grid; gap:6px; color:var(--fg-muted); margin:8px 0 }
.input { width:100%; height:auto; line-height:1.7 }
footer { display:flex; justify-content:flex-end; gap:10px }
</style>
