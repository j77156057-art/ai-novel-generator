<script setup lang="ts">
import {computed,ref} from "vue";
import {ArrowLeft,Bookmark,Check,Feather,MessagesSquare,ScanText} from "@lucide/vue";
import type {EditorNote,StoryAudit,StoryTurn} from "@/api/storyPlan";

const props=defineProps<{audit:StoryAudit;trial?:StoryTurn["trial"];busy:string;stale:boolean;parent?:number|null}>();
const emit=defineEmits<{deep:[];keep:[ref:string,value:boolean];ask:[text:string];try:[finding:number,option:number];back:[id:number]}>();
const locked=computed(()=>props.stale||!!props.busy);
const open=computed(()=>props.audit.findings.map((f,i)=>({...f,i})).filter(f=>!props.audit.preserve[f.target]));
const notes=computed(()=>props.audit.structural.filter(n=>!props.audit.preserve[n.target]&&!open.value.some(f=>f.target===n.target)));
const selected=ref(0);
const focus=computed(()=>open.value[selected.value]||open.value[0]);
function discuss(note:EditorNote){
  const f=props.audit.findings.find(s=>s.target===note.target);
  const choices=f?.options.map(o=>o.title+"（"+o.cost+"）").join("、");
  emit("ask","关于「"+note.original.label+"」，原稿写的是「"+note.original.text.slice(0,420)+"」。审读疑点为「"+note.why+"」。"+
    (choices?"请比较保留原稿和这两种方向的得失，"+choices+"。":"请判断这是有意的叙事安排还是需要补足的铺垫。")+"先讨论，别改稿。");
}
</script>

<template>
<section class="editor">
  <header>
    <div><small><Feather :size="14"/> 剧情编辑</small><h2>{{trial?"试改对照":"全书审读"}}</h2></div>
    <button v-if="!stale" class="btn primary deep" :disabled="locked" @click="emit('deep')">
      <ScanText :size="15"/>{{busy==="深读总纲"?"审读中…":audit.strength?"重新深读":trial?"复查试改":"请助手深读"}}
    </button>
  </header>
  <p class="hint" v-if="stale">这是历史稿。可回到启用版继续审读。</p>
  <template v-if="trial">
    <b>{{trial.label}}</b>
    <div class="diff"><div><small>原稿</small>{{trial.before}}</div><div><small>试改稿</small>{{trial.after}}</div></div>
    <p>取舍　{{trial.cost}}</p>
    <button class="link-btn" v-if="parent" :disabled="!!busy" @click="emit('back',parent)"><ArrowLeft :size="14"/>回原稿比较其他方向</button>
  </template>
  <p v-if="!audit.strength" class="hint">结构检查自动运行。深读会把本版总纲、创作备忘和因果连线交给助手，结合题材检查人物选择、线索与结局。</p>
  <p v-else class="strength"><b>值得保留</b>　{{audit.strength}}</p>
  <template v-if="focus">
    <nav v-if="open.length>1" aria-label="深读意见">
      <button v-for="(f,i) in open" :key="f.target" :aria-pressed="f.i===focus.i" @click="selected=i">{{i+1}}　{{f.category}}</button>
    </nav>
    <article :key="focus.target">
      <small>{{focus.category}}　/　{{focus.original.label}}</small>
      <h3>{{focus.title}}</h3>
      <p>{{focus.why}}</p>
      <blockquote v-for="(e,i) in focus.evidence" :key="i"><small v-if="e.ref!==focus.target">{{e.label}}</small>“{{e.quote}}”</blockquote>
      <div class="actions" v-if="!stale">
        <button class="link-btn" :disabled="locked" @click="discuss(focus)"><MessagesSquare :size="14"/>和助手推敲</button>
        <button class="link-btn" :disabled="locked" @click="emit('keep',focus.target,true)"><Bookmark :size="14"/>有意保留原稿</button>
      </div>
      <div class="options">
        <div v-for="(o,j) in focus.options" :key="j">
          <b><em>{{j?'B':'A'}}</em> {{o.title}}</b>
          <p>{{o.replacement}}</p>
          <small>取舍　{{o.cost}}</small>
          <button v-if="!stale" class="btn" :disabled="locked" @click="emit('try',focus.i,j)">另存试改 {{j?'B':'A'}}</button>
        </div>
      </div>
      <p class="hint">试改只替换上面标明的一处，生成新分支。启用前，当前写作依据保持不变。</p>
    </article>
  </template>
  <p v-else-if="audit.strength" class="hint">本轮没有其他可单独试改的深读意见。</p>
  <h3>结构检查 <small>· {{notes.length}} 处待斟酌</small></h3>
  <p class="hint" v-if="!notes.length">未发现其他结构信号。重复、停顿和留白也可以是有意的安排。</p>
  <article v-for="(n,i) in notes" :key="n.target+i" class="note">
    <small>{{n.category}}　/　{{n.original.label}}</small>
    <h4>{{n.title}}</h4>
    <p>{{n.why}}</p>
    <div class="actions" v-if="!stale">
      <button class="link-btn" :disabled="locked" @click="discuss(n)">讨论这一处</button>
      <button class="link-btn" :disabled="locked" @click="emit('keep',n.target,true)">有意保留</button>
    </div>
  </article>
  <template v-if="Object.keys(audit.preserve).length">
    <h3>作者保留</h3>
    <article class="note" v-for="(item,key) in audit.preserve" :key="key">
      <small><Check :size="14"/> {{item.label}}</small>
      <p>{{item.text}}</p>
      <button class="link-btn" v-if="!stale" :disabled="locked" @click="emit('keep',key,false)">解除保留</button>
    </article>
  </template>
</section>
</template>

<style scoped>
.editor{line-height:1.8;font-size:15px}
header,nav,.actions,.link-btn,small{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:12px}
h2,h3,h4,p{margin:0}
h2{font:600 27px/1.6 var(--font-serif)}
h3{font:600 21px/1.6 var(--font-serif);margin:10px 0 6px}
h3 small{display:inline}
small,.hint{color:var(--fg-muted);font-size:13px;line-height:1.7}
p{margin:8px 0 14px}
.strength{padding:10px 16px;background:var(--accent-soft);color:var(--accent-ink);border-radius:6px;margin-bottom:16px}
nav{margin:20px 0 14px}
nav button{border:none;background:var(--bg-sunken);color:var(--fg-muted);border-radius:6px;padding:7px 12px;cursor:pointer}
nav [aria-pressed=true]{background:var(--accent);color:var(--accent-fg)}
article>small,header small{color:var(--accent-ink);font-weight:600}
blockquote{margin:8px 0;padding:4px 14px;border-left:2px solid var(--accent-line);font:16px/1.85 var(--font-serif)}
.actions{gap:18px;margin:10px 0}
.options,.diff{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:14px;margin:18px 0}
.options>div,.diff>div{display:flex;flex-direction:column;border-top:2px solid var(--accent);background:var(--bg-sunken);padding:17px}
.options>div+div,.diff>div:first-child{border-color:var(--warn)}
.options small{margin-bottom:14px}
.options button{margin-top:auto;align-self:flex-start;background:var(--bg-elev)}
em{color:var(--accent);font:italic 20px Georgia,serif;margin-right:6px}
.options>div+div em{color:var(--warn)}
.note{border-top:1px solid var(--border);padding:16px 0 6px}
.note h4{margin-top:6px}
@media(max-width:540px){header{align-items:flex-end}h2{font-size:21px}.editor{font-size:14px}.deep{font-size:13px;padding:7px 10px}}
</style>
