<script setup lang="ts">
import {computed,ref} from "vue";
import {sections,type CharacterCheckpoint,type ThreadEcho,type Section,type StoryPlan} from "@/api/storyPlan";

const props=defineProps<{plan:StoryPlan; section:Section; busy:boolean}>();
const emit=defineEmits<{save:[value:StoryPlan]; cancel:[]}>();
const draft=ref<StoryPlan>(JSON.parse(JSON.stringify(props.plan)));
draft.value.relationships ||= [];
for(const character of draft.value.characters)character.arc_checkpoints ||= [];
for(const thread of draft.value.threads)thread.echo_points ||= [];
const tab=ref(props.section);
const fields={
  overview:{premise:"一句话故事",synopsis:"剧情概况",ending:"终局与余韵"},
  volumes:{title:"卷名",start:"起章",end:"末章",goal:"阶段目标",turn:"转折和代价"},
  timeline:{chapter:"章号",time:"故事时间",cause:"起因",event:"选择与后果",tension:"张力（1 到 5）"},
  characters:{name:"姓名",debut:"出场章",desire:"想得到什么",motive:"行动动机",flaw:"弱点",change:"人物转变"},
  relationships:{left:"人物 A",right:"人物 B",initial_state:"关系起点",each_desire:"双方各自想要什么",dependency:"为何彼此需要",tension:"分歧或误解",target_state:"预期关系变化"},
  threads:{question:"核心问题",plant:"埋设章",clue:"线索",echo:"强化章",escalation:"新变化",resolve:"回收章",answer:"答案与行动",evidence:"核对短词（用顿号分开）"},
};
type RelationshipCheckpoint=NonNullable<StoryPlan["relationships"]>[number]["checkpoints"][number];
type Row=Record<string,string|number|string[]|CharacterCheckpoint[]|ThreadEcho[]|RelationshipCheckpoint[]>;
const rows=computed<Row[]>(()=>tab.value==="overview"?[draft.value.overview as Row]:
  tab.value==="relationships"?(draft.value.relationships||[]) as unknown as Row[]:
  draft.value[tab.value] as unknown as Row[]);
const labels=computed<Record<string,string>>(()=>fields[tab.value]);
const integers=["start","end","chapter","tension","debut","plant","echo","resolve"];
function isInteger(key:string){return integers.includes(key)&&!(key==="tension"&&tab.value==="relationships")}
const echoFields={chapter:"回响章",escalation:"新线索或变化",interpretation_shift:"旧线索的新含义",reader_knows:"读者知道",character_knows:"人物知道",cost:"本次代价"};
const problem=ref("");
function save(){
  const p=draft.value;
  for(const thread of p.threads){
    const first=thread.echo_points?.[0];
    if(first){thread.echo=first.chapter;thread.escalation=first.escalation}
  }
  for(const key of Object.keys(sections) as Section[]){
    const items=key==="overview"?[p.overview]:(p[key]||[]);
    if(items.some(item=>Object.entries(item).some(([field,v])=>typeof v==="string"?!v.trim():Array.isArray(v)?field==="evidence"&&!v.length:false))){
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
  }else if(p.characters.some(c=>c.debut>last||(c.arc_checkpoints||[]).some((point,j,all)=>point.chapter<c.debut||point.chapter>last||!point.pressure.trim()||!point.choice.trim()||j>0&&all[j-1].chapter>=point.chapter))||new Set(p.characters.map(c=>c.name.trim())).size!==p.characters.length){
    problem.value="请检查人物是否重名，出场章不能晚于第 "+last+" 章。";
    tab.value="characters";
  }else if((p.relationships||[]).some(r=>r.left===r.right||!p.characters.some(c=>c.name===r.left)||!p.characters.some(c=>c.name===r.right)||r.checkpoints.some((point,j,all)=>point.chapter>last||point.chapter<Math.max(...p.characters.filter(c=>c.name===r.left||c.name===r.right).map(c=>c.debut))||j>0&&all[j-1].chapter>=point.chapter))||new Set((p.relationships||[]).map(r=>[r.left,r.right].sort().join("::"))).size!==(p.relationships||[]).length){
      problem.value="关系线必须连接已登记的两位不同人物，同一对人物保留一条双向关系。";
      tab.value="relationships";
  }else if(p.threads.some(t=>t.plant>=t.echo||t.echo>=t.resolve||t.resolve>last||t.evidence.length>5||(t.echo_points||[]).some((point,j,all)=>point.chapter<=t.plant||point.chapter>=t.resolve||j>0&&all[j-1].chapter>=point.chapter)||(t.echo_points?.length||0)>0&&(t.echo_points![0].chapter!==t.echo||t.echo_points![0].escalation!==t.escalation))){
    problem.value="请按埋设、强化、回收的顺序填写章号，核对短词最多 5 个。";
    tab.value="threads";
  }else{
    problem.value="";
    emit("save",p);
  }
}
function add() {
  const item=Object.fromEntries(Object.keys(labels.value).map(k=>[k,isInteger(k)?1:k==="evidence"?[]:""]));
  if(tab.value==="timeline"){
    const events=draft.value.timeline;
    item.chapter=events[events.length-2].chapter+1;
    rows.value.splice(-1,0,item);
  }else if(tab.value==="relationships"){
    (draft.value.relationships ||= []).push({
      left:"",right:"",initial_state:"",each_desire:"",dependency:"",tension:"",target_state:"",checkpoints:[],
    });
  }else{
    if(tab.value==="volumes")item.start=item.end=draft.value.volumes.at(-1)!.end+1;
    rows.value.push(item);
  }
}
function words(row:Row,event:Event){
  row.evidence=(event.target as HTMLInputElement).value.split(/[、,，]/).map(s=>s.trim()).filter(Boolean);
}
function setText(row:Row,key:string,event:Event){
  row[key]=(event.target as HTMLTextAreaElement).value;
}
function checkpointWords(point:CharacterCheckpoint,event:Event){
  point.evidence=(event.target as HTMLInputElement).value.split(/[、,，]/).map(s=>s.trim()).filter(Boolean);
}
function echoRows(row:Row){
  if(!Array.isArray(row.echo_points))row.echo_points=[];
  return row.echo_points as ThreadEcho[];
}
function setEcho(row:Row){
  const points=echoRows(row);
  if(!points.length)points.push({chapter:Number(row.echo)||1,escalation:String(row.escalation||""),interpretation_shift:"",reader_knows:"",character_knows:"",cost:""});
}
function addEcho(row:Row){
  const points=echoRows(row);
  if(!points.length){setEcho(row);return}
  const previous=points.at(-1);
  if(Number(previous?.chapter)>=Number(row.resolve)-1)return;
  points.push({chapter:(previous?Number(previous.chapter):Number(row.plant))+1,escalation:"",interpretation_shift:"",reader_knows:"",character_knows:"",cost:""});
}
function relationRows(row:Row){
  if(!Array.isArray(row.checkpoints))row.checkpoints=[];
  return row.checkpoints as RelationshipCheckpoint[];
}
function addRelationCheckpoint(row:Row){
  const points=relationRows(row);
  const previous=points.at(-1);
  const debut=Math.max(...draft.value.characters.filter(c=>c.name===row.left||c.name===row.right).map(c=>c.debut),1);
  points.push({chapter:previous?Number(previous.chapter)+1:debut,pressure:"",choice:"",effect:"",cost:""});
}
function characterRows(row:Row){
  if(!Array.isArray(row.arc_checkpoints))row.arc_checkpoints=[];
  return row.arc_checkpoints as CharacterCheckpoint[];
}
function addCharacterCheckpoint(row:Row){
  const points=characterRows(row);
  const previous=points.at(-1);
  const debut=Number(row.debut)||1;
  points.push({chapter:previous?Number(previous.chapter)+1:debut,pressure:"",choice:"",cost:"",belief_before:"",belief_after:"",relationship_shift:"",spotlight:"primary",evidence:[]});
}
</script>

<template>
<form @submit.prevent="save">
  <select v-model="tab" class="input" aria-label="编辑部分"><option v-for="(label,k) in sections" :key="k" :value="k">{{label}}</option></select>
  <p v-if="problem" role="alert">{{problem}}</p>
  <div class="sheets" :key="tab">
      <fieldset v-for="(row,i) in rows" :key="tab+i">
      <legend>{{sections[tab]}} {{i+1}}</legend>
      <template v-for="(label,key) in labels" :key="key">
      <label v-if="tab!=='threads'||!echoRows(row).length||!['echo','escalation'].includes(key)">
        {{label}}
        <input class="input" v-if="isInteger(key)" type="number" min="1" :max="key==='tension'?5:9999" required v-model.number="row[key]"/>
        <input class="input" v-else-if="key==='evidence'" required :value="(row[key] as string[]).join('、')" @change="words(row,$event)"/>
        <textarea class="input" v-else :value="String(row[key]??'')" @input="setText(row,key,$event)" required :rows="key==='synopsis'?7:2" :maxlength="key==='synopsis'?4000:600"/>
      </label>
      </template>
        <button v-if="tab!=='overview' && (tab==='threads'||tab==='relationships'||rows.length>(tab==='timeline'?2:1))" type="button" class="link-btn" @click="rows.splice(i,1)">移除这一项</button>
        <template v-if="tab==='threads'">
          <button v-if="!echoRows(row).length" type="button" class="link-btn" @click="setEcho(row)">编辑完整回响节点</button>
          <section v-if="echoRows(row).length" class="echo-list">
            <article v-for="(echo,j) in echoRows(row)" :key="j">
              <h4>第 {{j+1}} 次回响</h4>
              <label v-for="(label,key) in echoFields" :key="key">{{label}}
                <input v-if="key==='chapter'" class="input" type="number" min="1" max="9999" required v-model.number="echo[key]"/>
                <textarea v-else class="input" rows="2" maxlength="600" :required="key==='escalation'" v-model="echo[key]"/>
              </label>
              <button v-if="echoRows(row).length>1" type="button" class="link-btn" @click="echoRows(row).splice(j,1)">移除这次回响</button>
            </article>
            <button type="button" class="btn" @click="addEcho(row)">＋ 再加一次回响</button>
          </section>
        </template>
        <template v-if="tab==='characters'">
          <section class="echo-list">
            <article v-for="(point,j) in characterRows(row)" :key="j">
              <h4>人物选择节点 {{j+1}}</h4>
              <label v-for="(label,key) in {chapter:'章节',pressure:'迫使人物表态的压力',choice:'人物亲自做出的选择',cost:'可见代价',belief_before:'行动前的信念',belief_after:'行动后的信念',relationship_shift:'关系变化',spotlight:'本章注意力'}" :key="key">{{label}}
                <select v-if="key==='spotlight'" class="input" v-model="point[key]"><option value="primary">主场</option><option value="secondary">次要</option><option value="offscreen">场外</option></select>
                <input v-else-if="key==='chapter'" class="input" type="number" min="1" max="9999" required v-model.number="point[key]"/>
                <textarea v-else class="input" rows="2" maxlength="600" :required="key==='pressure'||key==='choice'" v-model="point[key]"/>
              </label>
              <label>可观察证据（用顿号分开）
                <input class="input" :value="point.evidence.join('、')" @change="checkpointWords(point,$event)"/>
              </label>
              <button type="button" class="link-btn" @click="characterRows(row).splice(j,1)">移除选择节点</button>
            </article>
            <button type="button" class="btn" @click="addCharacterCheckpoint(row)">＋ 加入人物选择节点</button>
          </section>
        </template>
        <template v-if="tab==='relationships'">
          <section class="echo-list">
            <article v-for="(point,j) in relationRows(row)" :key="j">
              <h4>关系变化检查点 {{j+1}}</h4>
              <label v-for="(label,key) in {chapter:'章节',pressure:'关系压力',choice:'双方选择',effect:'关系变化的可见结果',cost:'付出代价'}" :key="key">{{label}}
                <input v-if="key==='chapter'" class="input" type="number" min="1" max="9999" required v-model.number="point[key]"/>
                <textarea v-else class="input" rows="2" maxlength="600" :required="key==='pressure'||key==='effect'" v-model="point[key]"/>
              </label>
              <button type="button" class="link-btn" @click="relationRows(row).splice(j,1)">移除检查点</button>
            </article>
            <button type="button" class="btn" @click="addRelationCheckpoint(row)">＋ 加入关系变化节点</button>
          </section>
        </template>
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
