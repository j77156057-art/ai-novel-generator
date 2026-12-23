import type {StoryPlan} from "@/api/storyPlan";

export function blankPlan():StoryPlan {
  return {
    overview:{premise:"",synopsis:"",ending:""},
    volumes:[{title:"",start:1,end:12,goal:"",turn:""}],
    timeline:[1,12].map(chapter=>({chapter,time:"",cause:"",event:"",tension:3})),
    characters:[{name:"",debut:1,desire:"",motive:"",flaw:"",change:""}],
    relationships:[],
    threads:[],
  };
}

export function manuscript(plan:StoryPlan,title:string) {
  const lines=["# "+title+" · 全书总纲",plan.overview.premise,"## 剧情概况",plan.overview.synopsis,
    "## 终局与余韵",plan.overview.ending,"## 分卷推进"];
  plan.volumes.forEach((v,i)=>lines.push("### 卷 "+(i+1)+"　"+v.title+"（第 "+v.start+" — "+v.end+" 章）",v.goal,v.turn));
  lines.push("## 时间线");
  for(const e of plan.timeline) lines.push("### 第 "+e.chapter+" 章　"+e.time+"　张力 "+e.tension+"/5",e.cause+" → "+e.event);
  lines.push("## 人物弧光");
  for(const c of plan.characters) lines.push("### "+c.name+"（第 "+c.debut+" 章出场）",
    "**欲望**　"+c.desire,"**动机**　"+c.motive,"**弱点**　"+c.flaw,"**转变**　"+c.change,
    ...(c.arc_checkpoints||[]).map(p=>[
      "第 "+p.chapter+" 章　压力："+p.pressure,
      "选择："+p.choice,
      p.cost?"代价："+p.cost:"",
      p.belief_before||p.belief_after?"信念："+(p.belief_before||"未注明")+" → "+(p.belief_after||"待发生"):"",
      p.relationship_shift?"关系变化："+p.relationship_shift:"",
      p.evidence?.length?"可观察证据："+p.evidence.join("、"):"",
    ].filter(Boolean).join("；")));
  lines.push("## 人物关系");
  for(const r of plan.relationships||[]) lines.push("### "+r.left+" × "+r.right,
    "**起点**　"+r.initial_state,"**各自欲望**　"+r.each_desire,"**依赖**　"+r.dependency,
    "**张力**　"+r.tension,"**目标变化**　"+r.target_state,
    ...r.checkpoints.map(p=>"第 "+p.chapter+" 章　"+p.pressure+(p.choice?" → 选择："+p.choice:"")+"；变化："+p.effect+(p.cost?"；代价："+p.cost:"")));
  lines.push("## 伏笔与计划回收");
  for(const t of plan.threads) lines.push("### "+t.question,"第 "+t.plant+" 章埋设　"+t.clue,
    ...(t.echo_points?.length?t.echo_points.map(p=>[
      "第 "+p.chapter+" 章回响　"+p.escalation,
      p.interpretation_shift?"旧线索新含义："+p.interpretation_shift:"",
      p.reader_knows?"读者知道："+p.reader_knows:"",
      p.character_knows?"人物知道："+p.character_knows:"",
      p.cost?"本次代价："+p.cost:"",
    ].filter(Boolean).join("；")): ["第 "+t.echo+" 章强化　"+t.escalation]),
    "第 "+t.resolve+" 章回收　"+t.answer,"核对短词　"+t.evidence.join("、"));
  return lines.join("\n\n")+"\n";
}

export function downloadPlan(plan:StoryPlan,title:string){
  const url=URL.createObjectURL(new Blob([manuscript(plan,title)],{type:"text/markdown;charset=utf-8"}));
  const a=document.createElement("a");
  a.href=url;
  a.download=title.replace(/[\\/:*?"<>|]/g,"_")+"-全书总纲.md";
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
