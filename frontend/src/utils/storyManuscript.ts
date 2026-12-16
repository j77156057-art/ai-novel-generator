import type {StoryPlan} from "@/api/storyPlan";

export function blankPlan():StoryPlan {
  return {
    overview:{premise:"",synopsis:"",ending:""},
    volumes:[{title:"",start:1,end:12,goal:"",turn:""}],
    timeline:[1,12].map(chapter=>({chapter,time:"",cause:"",event:"",tension:3})),
    characters:[{name:"",debut:1,desire:"",motive:"",flaw:"",change:""}],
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
    "**欲望**　"+c.desire,"**动机**　"+c.motive,"**弱点**　"+c.flaw,"**转变**　"+c.change);
  lines.push("## 伏笔与计划回收");
  for(const t of plan.threads) lines.push("### "+t.question,"第 "+t.plant+" 章埋设　"+t.clue,"第 "+t.echo+" 章强化　"+t.escalation,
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
