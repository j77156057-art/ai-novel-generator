import {afterEach,beforeEach,it,expect,vi} from "vitest";
import {mount,flushPromises,enableAutoUnmount} from "@vue/test-utils";
import StoryPlanView from "@/views/StoryPlanView.vue";
import {blankPlan,manuscript} from "@/utils/storyManuscript";
import {useStoryCheck} from "@/composables/useStoryCheck";
import {api} from "@/api/client";
import type {ConsistencyRepairCandidate,StoryRoom,StoryTurn} from "@/api/storyPlan";
vi.mock("vue-router",()=>({useRoute:()=>({params:{id:1}}),onBeforeRouteLeave:vi.fn()}));
vi.mock("@/api/client",()=>({ApiError:class extends Error{},api:{
  auditStory:vi.fn(),preserveStory:vi.fn(),tryStory:vi.fn(),
  decideStoryConsistency:vi.fn(),reviewStoryConsistencyRepair:vi.fn(),listChapterOutline:vi.fn(),draftChapterOutline:vi.fn(),putChapterOutline:vi.fn(),
  startDeepStoryPlan:vi.fn(),deepStoryPlanJob:vi.fn(),resumeDeepStoryPlan:vi.fn(),
  storyRoom:vi.fn(),storyRound:vi.fn(),discussStory:vi.fn(),adoptStory:vi.fn(),reviewThread:vi.fn(),storyAutomation:vi.fn(),storyLinks:vi.fn(),
}}));
enableAutoUnmount(afterEach);
const plan=blankPlan();
plan.overview={premise:"一封信",synopsis:"两次失约",ending:"一场迟到的告别"};
plan.characters[0]={name:"林秋",debut:1,desire:"寄信",motive:"执念",flaw:"胆怯",change:"直面过去"};
plan.volumes=[{title:"开端",start:1,end:5,goal:"离家",turn:"寄信"},{title:"归途",start:6,end:12,goal:"寄信",turn:"归乡"}];
plan.timeline=[1,6,12].map(chapter=>({chapter,time:"清晨",cause:"失约",event:"收信",tension:3}));
plan.threads=[{question:"谁寄信？",plant:1,clue:"墨迹",echo:7,escalation:"旧信",resolve:12,answer:"父亲寄信",evidence:["旧信"]}];
const draft:StoryTurn={id:1,mode:"draft",message:"整理",parent_id:null,base:"v1",section:null,plan,changed:[],
  memo:"备忘",conversation:[{id:1,message:"整理",answer:"两个方向"}],applied_at:null,restart:false};
const book:StoryRoom={base:"v1",active:null,checks:[],before:null,chapter_outline_count:0,history:[{...draft,created_at:"2026-12-15"}],title:"邮局"};
const active={...book,base:"v2",active:1,checks:[{state:"matched" as const,hits:["旧信"],chapter:12,question:"谁寄信？",review:null}]};
beforeEach(()=>{
  localStorage.clear();
  history.replaceState(null,"");
  vi.resetAllMocks();
  vi.mocked(api.storyRoom).mockResolvedValue(book);
  vi.mocked(api.storyRound).mockResolvedValue(draft);
  vi.mocked(api.adoptStory).mockResolvedValue(active);
  vi.mocked(api.discussStory).mockResolvedValue({...draft,id:2});
});

it("作品设置由服务端确认，历史图可见分支来源",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue({...active,automation:{enabled:false,revision:4},
    history:[{...book.history[0],id:2,parent_id:1,canonical_change:{counts:{chapter:{added:2,removed:0,changed:4},
      character_arc:{added:0,removed:0,changed:1},relationship:{added:0,removed:0,changed:0},
      thread:{added:0,removed:0,changed:1}},chapter_ranges:{changed:[[6,9]]},examples:[],omitted_examples:0}},book.history[0]]});
  vi.mocked(api.storyRound).mockImplementation(async(_,id)=>({...draft,id}));
  vi.mocked(api.storyAutomation).mockResolvedValue({...active,automation:{enabled:true,revision:5}});
  const page=await open();
  await page.get("header button").trigger("click");
  expect(page.get(".versions").text()).toContain("源自 #1");
  expect(page.findAll(".history")[1].text()).toContain("章节 6项");
  expect(page.findAll(".history small")[2].attributes("title")).toContain("调整章节 6-9");
  await page.get("dialog .link-btn").trigger("click");
  await page.get('.tabs button[aria-label="伏笔与回收"]').trigger("click");
  await page.get(".automatic input").setValue(true);
  await flushPromises();
  expect(api.storyAutomation).toHaveBeenCalledWith(1,1,true,4);
  expect(page.get<HTMLInputElement>(".automatic input").element.checked).toBe(true);
  expect(api.reviewThread).not.toHaveBeenCalled();
});
it("按章接入试读统计，因果图的终点可切换到对应事件",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue({...active,links:[{source:1,target:12,reason:"藏信导致误会"}],
    readers:[{chapter:12,anticipation:4.5,count:2,right:1,slow:1,fast:0,notes:["期待下文"]}]});
  const page=await open();
  await page.findAll(".tabs button")[2].trigger("click");
  await page.get("figcaption select").setValue("2");
  expect(page.get(".reading").text()).toContain("追读意愿 4.5");
  await page.findAll(".edge button")[1].trigger("click");
  expect(page.findAll(".nodes button")[2].attributes("aria-pressed")).toBe("true");
  expect(page.text()).toContain("期待下文");
});

async function open(){
  const wrapper=mount(StoryPlanView,{attachTo:document.body,global:{stubs:{RouterLink:{template:"<a><slot/></a>"}}}});
  await flushPromises();
  return wrapper;
}
it("助手转入构思时不自动请求，不替作者拍板",async()=>{
  history.replaceState({storyIdea:"想从结局出发",position:2},"");
  vi.mocked(api.storyRoom).mockResolvedValue({...book,history:[]});
  const page=await open();
  expect(history.state).toEqual({position:2});
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toBe("想从结局出发");
  expect(api.discussStory).not.toHaveBeenCalled();
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.discussStory).toHaveBeenCalledWith(1,expect.objectContaining({mode:"discuss",message:"想从结局出发"}));
  expect(api.adoptStory).not.toHaveBeenCalled();
});
it("明确确认后才启动深度规划，并将结果留在待确认草案",async()=>{
  const complete={job_id:7,status:"success" as const,stage:"completed",error:null,can_resume:false,turn_id:2,request_id:"req-0007"};
  vi.mocked(api.startDeepStoryPlan).mockResolvedValue(complete);
  vi.mocked(api.deepStoryPlanJob).mockResolvedValue(complete);
  vi.mocked(api.storyRound).mockImplementation(async(_pid,id)=>({...draft,id}));
  const page=await open();
  await page.get(".modes button:nth-child(2)").trigger("click");
  await page.get(".compose textarea").setValue("规划全书与跨卷伏笔");
  await page.get(".compose").trigger("submit");
  expect(api.startDeepStoryPlan).not.toHaveBeenCalled();
  await page.get(".compose input[type=checkbox]").setValue(true);
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.startDeepStoryPlan).toHaveBeenCalledOnce();
  expect(api.adoptStory).not.toHaveBeenCalled();
  expect(page.get(".book footer").text()).toContain("待确认");
});
it("刷新后仍可恢复任务，页面不会自行重启模型请求",async()=>{
  const interrupted={job_id:7,status:"running" as const,stage:"分章",error:null,can_resume:true,turn_id:null,request_id:"req-0007"};
  const complete={...interrupted,status:"success" as const,can_resume:false,turn_id:2};
  vi.mocked(api.storyRoom).mockResolvedValueOnce({...book,deep_jobs:[interrupted]});
  vi.mocked(api.deepStoryPlanJob).mockResolvedValue(interrupted);
  vi.mocked(api.resumeDeepStoryPlan).mockResolvedValue(complete);
  vi.mocked(api.storyRound).mockImplementation(async(_pid,id)=>({...draft,id}));
  const page=await open();
  expect(api.resumeDeepStoryPlan).not.toHaveBeenCalled();
  await page.get(".deep-progress button").trigger("click");
  await flushPromises();
  expect(api.resumeDeepStoryPlan).toHaveBeenCalledWith(1,7);
  expect(api.adoptStory).not.toHaveBeenCalled();
});
it("后台待复核候选仍会显示给作者，同时保留继续任务按钮",async()=>{
  const paused={job_id:7,status:"failed" as const,stage:"待处理审校",error:"剩一条可重试疑点",
    can_resume:true,turn_id:2,request_id:"req-0007"};
  vi.mocked(api.storyRoom).mockResolvedValue({...book,history:[],deep_jobs:[paused]});
  vi.mocked(api.deepStoryPlanJob).mockResolvedValue(paused);
  vi.mocked(api.storyRound).mockResolvedValue({...draft,id:2});
  const page=await open();
  expect(api.storyRound).toHaveBeenCalledWith(1,2);
  expect(page.text()).toContain("一封信");
  expect(page.get(".deep-progress button").text()).toContain("继续");
});
it("恢复接口仍在运行时继续轮询到同一个候选",async()=>{
  const running={job_id:7,status:"running" as const,stage:"分章扩展",error:null,
    can_resume:false,turn_id:null,request_id:"req-0007"};
  const complete={...running,status:"success" as const,stage:"completed",turn_id:2};
  vi.mocked(api.storyRoom).mockResolvedValue({...book,deep_jobs:[{...running,status:"running",can_resume:true}]});
  vi.mocked(api.deepStoryPlanJob).mockResolvedValueOnce(running).mockResolvedValueOnce(complete);
  vi.mocked(api.resumeDeepStoryPlan).mockResolvedValue(running);
  vi.mocked(api.storyRound).mockResolvedValue({...draft,id:2});
  const timer=vi.spyOn(window,"setTimeout").mockImplementation((handler)=>{(handler as ()=>void)();return 1 as never;});
  const page=await open();
  await page.get(".deep-progress button").trigger("click");
  await flushPromises();
  expect(api.deepStoryPlanJob).toHaveBeenCalledTimes(2);
  expect(api.storyRound).toHaveBeenCalledWith(1,2);
  timer.mockRestore();
});
it("在采用前按卷浏览千章蓝图，并从审读意见跳到远端章节",async()=>{
  const chapter_outline=Array.from({length:1000},(_,index)=>`第${index+1}章《线索》：候选蓝图`);
  vi.mocked(api.storyRound).mockResolvedValue({...draft,plan:{...plan,volumes:[
    {title:"埋设",start:1,end:400,goal:"启程",turn:"发现线索"},
    {title:"揭晓",start:401,end:1000,goal:"核对线索",turn:"真相公开"},
  ]},planning_pipeline:{version:"test",roles:[],findings:[],chapter_outline,
    chapter_outline_count:1000,blueprint_findings:[{
      chapter:997,thread:1,question:"谁寄信？",due:998,issue:"early_reveal",
      quote:"候选蓝图",reason:"提前公开",suggestion:"延后公开",
    }],blueprint_author_review:[{
      chapter:996,thread:1,question:"谁保存旧信？",due:998,issue:"missing_payoff",
      quote:"仅作为读者线索",reason:"作者已确认场景，仅提示人工核对",suggestion:"按创作意图判断",
    }]}});
  const page=await open();
  expect(page.findAll(".blueprint li")).toHaveLength(10);
  await page.get(".agent-summary details summary").trigger("click");
  expect(page.get(".author-review").text()).toContain("不会反复触发自动续跑");
  expect(page.get(".author-review").text()).toContain("仅作为读者线索");
  await page.get(".blueprint select").setValue("1");
  expect(page.get(".blueprint li").attributes("data-chapter")).toBe("401");
  await page.get('.blueprint button[aria-label="下一页章纲"]').trigger("click");
  expect(page.get(".blueprint li").attributes("data-chapter")).toBe("411");
  await page.get(".agent-summary article .link-btn").trigger("click");
  expect(page.get<HTMLDetailsElement>(".blueprint").element.open).toBe(true);
  expect(page.get('.blueprint [aria-current="location"]').attributes("data-chapter")).toBe("997");
  expect(page.findAll(".blueprint li")).toHaveLength(10);
  await page.get(".blueprint input").setValue("30");
  await page.get(".blueprint form").trigger("submit");
  expect(page.get('.blueprint [aria-current="location"]').attributes("data-chapter")).toBe("30");
  expect(api.adoptStory).not.toHaveBeenCalled();
});
it("同页核对跨伏笔的事实节点和返修引文，查看蓝图不会采用稿件",async()=>{
  const chapter_outline=Array.from({length:12},(_,i)=>`第${i+1}章候选蓝图`);
  vi.mocked(api.storyRound).mockResolvedValue({...draft,planning_pipeline:{
    version:"test",roles:["fact_registry","blueprint_repair"],findings:[],
    chapter_outline,chapter_outline_count:12,
    fact_registry:[{id:"fact-postmark",statement:"旧邮戳连接寄信顺序与身份线索",anchors:[
      {thread:1,chapter:1,stage:"plant",quote:"墨迹"},
      {thread:2,chapter:7,stage:"echo",quote:"第二封信从同一处寄出"},
    ],milestones:[
      {chapter:7,kind:"reader",character:"",note:"读者可认出相同邮戳"},
      {chapter:12,kind:"character",character:"林秋",note:"林秋直到此时才知道身份"},
    ]}],
    blueprint_repairs:[
      {chapter:7,thread:1,issue:"early_reveal",status:"applied",quote:"她认出寄信人",
        updated_quote:"她认出邮戳",reason:"保留读者可知的线索"},
      {chapter:9,thread:1,issue:"early_reveal",status:"author_locked",quote:"作者已确认章纲原句",
        updated_quote:"不应显示未采用的新句",reason:"仅标记，供作者核对"},
      {chapter:10,thread:1,issue:"early_reveal",status:"false_positive",quote:"人物只是猜测",reason:"未确认身份"},
      {chapter:12,thread:1,issue:"missing_payoff",status:"kept",quote:"她打开信封",reason:"语义核对未通过"},
    ],
  }});
  const page=await open();
  const [facts,repairs]=page.findAll(".planning-disclosure");
  expect(facts.attributes("open")).toBeUndefined();
  expect(repairs.attributes("open")).toBeUndefined();
  expect(facts.text()).toContain("读者获知");
  expect(facts.text()).toContain("人物获知 · 林秋");
  expect(facts.text()).toContain("第二封信从同一处寄出");
  expect(repairs.text()).toContain("1 项已调整 / 4 项核对");
  expect(repairs.text()).toContain("返修后引文她认出邮戳");
  expect(repairs.text()).toContain("已确认章纲，保持原样");
  expect(repairs.text()).toContain("复核未支持此疑点");
  expect(repairs.text()).toContain("保留原样，待核对");
  expect(repairs.text()).not.toContain("不应显示未采用的新句");
  await repairs.get('button[aria-label="定位第 7 章蓝图"]').trigger("click");
  expect(page.get('.blueprint [aria-current="location"]').attributes("data-chapter")).toBe("7");
  expect(api.adoptStory).not.toHaveBeenCalled();
});
it("跨伏笔核对不可用时公开提示，保留章纲查阅",async()=>{
  vi.mocked(api.storyRound).mockResolvedValue({...draft,planning_pipeline:{
    version:"test",roles:[],findings:[],fact_registry_issue:"暂时缺少可靠的跨线依据。",
    chapter_outline:["原候选章纲"],chapter_outline_count:1,
  }});
  const page=await open();
  expect(page.get(".planning-warning").text()).toContain("暂时缺少可靠的跨线依据");
  expect(page.find(".planning-disclosure").exists()).toBe(false);
  expect(page.get(".blueprint").text()).toContain("原候选章纲");
});
it("显示不完整复核覆盖和返修前计划证据，不将未核窗口当作通过",async()=>{
  vi.mocked(api.storyRound).mockResolvedValue({...draft,planning_pipeline:{
    version:"test",roles:[],findings:[],chapter_outline_count:3,
    chapter_outline:["第1章埋设","第2章公开推测","第3章最终回收"],
    blueprint_review_unchecked:2,
    blueprint_findings:[{
      chapter:2,thread:1,question:"谁寄信？",due:3,issue:"early_reveal",
      quote:"她已经知道寄信的是父亲。",basis_chapter:3,
      basis_quote:"她在第3章才从信纸压痕确认父亲的笔迹。",
      source:"before_repair",reason:"当前候选与返修前内容有差异，需比较。",
      suggestion:"保留为疑点，核对人物是否已获知。",
    }],
    chapter_consistency_findings:[{
      finding_id:"finding-1",
      chapter:2,related_chapter:1,category:"event_continuity",
      finding_type:"duplicate_event",
      quote:"她在第2章再次作出同一决定。",related_quote:"她在第1章已经完成这项决定。",
      plan_reference:"人物行动顺序",reason:"已完成动作又被写成当下决定。",suggestion:"调整第2章承接方式。",
    }],
  }});
  const page=await open();
  const review=page.findAll(".agent-summary > details").find(item=>item.text().includes("分章复核"))!;
  expect(review).toBeTruthy();
  expect(review.text()).toContain("1 项疑点");
  expect(review.text()).toContain("2 个窗口未核完");
  expect(review.text()).toContain("未核完的部分不代表通过");
  expect(review.text()).toContain("此意见引用的是返修前蓝图");
  expect(review.text()).toContain("她在第3章才从信纸压痕确认父亲的笔迹。");
  expect(review.text()).toContain("1 项姓名/时间/事件核查");
  expect(review.text()).toContain("重复剧情推进");
  expect(review.text()).toContain("事件连续性");
  expect(review.text()).toContain("她在第1章已经完成这项决定。");
  const basisLink=review.findAll("button").find(item=>item.text().includes("查看计划依据"));
  expect(basisLink).toBeTruthy();
  await basisLink!.trigger("click");
  expect(page.get('.blueprint [aria-current="location"]').attributes("data-chapter")).toBe("3");
});
it("作者确认连续性命中后可生成、复核并显式应用单章返修",async()=>{
  const finding={finding_id:"finding-1",chapter:2,related_chapter:1,category:"event_continuity" as const,
    finding_type:"duplicate_event" as const,quote:"第2章重复决定",related_quote:"第1章已经决定",
    plan_reference:"行动顺序",reason:"同一行动被重复推进",suggestion:"改为承担后果"};
  const pipeline={version:"test",roles:[],findings:[],chapter_outline_count:3,consistency_source_fingerprint:"a".repeat(64),chapter_outline:["第1章","第2章","第3章"],
    chapter_consistency_findings:[finding],consistency_decisions:{},consistency_repair_candidates:{}};
  vi.mocked(api.storyRound).mockResolvedValue({...draft,planning_pipeline:pipeline});
  vi.mocked(api.decideStoryConsistency).mockImplementation(async(_pid,_id,_findingId,decision)=>{
    const candidates:Record<string,ConsistencyRepairCandidate>={};
    if(decision==="repair_applied")candidates["finding-1"]={
      chapter:2,source_fingerprint:"a".repeat(64),candidate_entry:"第2章改为承担选择后果，收到回信。",
      validation:{},review:{verdict:"resolves" as const,evidence:"承担选择后果",reason:"重复已消除"},
      status:"applied" as const,updated_at:"now",stale:true,
    };
    return {...draft,planning_pipeline:{...pipeline,
      chapter_outline:decision==="repair_applied"?["第1章","第2章改为承担选择后果，收到回信。","第3章"]:pipeline.chapter_outline,
      consistency_decisions:{"finding-1":{decision,note:"用户确认",updated_at:"now"}},
      consistency_repair_candidates:candidates,
    }};
  });
  vi.mocked(api.draftChapterOutline).mockResolvedValue({source_fingerprint:"a".repeat(64),entries:[{chapter:2,entry:"第2章改为承担选择后果，收到回信。"}]} as never);
  vi.mocked(api.reviewStoryConsistencyRepair).mockResolvedValue({...draft,planning_pipeline:{...pipeline,
    consistency_decisions:{"finding-1":{decision:"confirmed",note:"用户确认",updated_at:"now"}},
    consistency_repair_candidates:{"finding-1":{chapter:2,source_fingerprint:"a".repeat(64),
      candidate_entry:"第2章改为承担选择后果，收到回信。",validation:{},review:{verdict:"resolves",evidence:"承担选择后果",reason:"重复已消除"},status:"pending",updated_at:"now",stale:false}}}});
  vi.mocked(api.putChapterOutline).mockResolvedValue({} as never);
  const page=await open();
  const review=page.findAll(".agent-summary > details").find(item=>item.text().includes("分章复核"))!;
  await review.get(".decision-actions button").trigger("click");
  await flushPromises();
  expect(api.decideStoryConsistency).toHaveBeenCalledWith(1,1,"finding-1","confirmed","");
  await review.findAll("button").find(button=>button.text().includes("生成本章定向返修"))!.trigger("click");
  await flushPromises();
  expect(api.draftChapterOutline).toHaveBeenCalledWith(1,expect.objectContaining({from_chapter:2,to_chapter:2}));
  await review.findAll("button").find(button=>button.text().includes("送独立复核"))!.trigger("click");
  await flushPromises();
  expect(api.reviewStoryConsistencyRepair).toHaveBeenCalledWith(1,1,"finding-1",expect.objectContaining({source_fingerprint:"a".repeat(64)}));
  await review.findAll("button").find(button=>button.text().includes("应用到当前方案第 2 章"))!.trigger("click");
  await flushPromises();
  expect(api.putChapterOutline).not.toHaveBeenCalled();
  expect(api.decideStoryConsistency).toHaveBeenLastCalledWith(1,1,"finding-1","repair_applied","作者已确认应用复核通过的返修");
  expect(review.findAll(".decision-actions button").some(button=>button.text().includes("应用到"))).toBe(false);
  expect(review.findAll(".finding-decision .decision-actions button").every(button=>button.attributes("disabled")!==undefined)).toBe(true);
});
it("局部人物修订沿用当前讨论，作者确认后才启用",async()=>{
  const page=await open();
  await page.findAll(".tabs button")[3].trigger("click");
  await page.get(".paper article button").trigger("click");
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.discussStory).toHaveBeenCalledWith(1,expect.objectContaining({parent_id:1,mode:"draft",section:"characters"}));
  await page.get(".book footer .primary").trigger("click");
  expect(api.adoptStory).not.toHaveBeenCalled();
  await page.get("dialog .primary").trigger("click");
  await flushPromises();
  expect(api.adoptStory).toHaveBeenCalledWith(1,2,false);
});
it("图谱呈现跨卷伏笔与张力，不能把计划或短词当作已兑现",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue(active);
  const page=await open();
  await page.get('.tabs button[aria-label="伏笔与回收"]').trigger("click");
  await page.findAll(".plot button")[1].trigger("click");
  expect(page.get(".reading").text()).toContain("1 个问题待解");
  expect(page.get(".proof").text()).toContain("发现线索词，尚未判断是否兑现");
  expect(page.get(".proof").text()).toContain("发现线索词「旧信」");
  expect(page.get(".proof").text()).not.toContain("已兑现");
  expect(page.get(".proof").text()).not.toContain("部分兑现");
  await page.get(".reading button").trigger("click");
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toContain("第6章");
  expect(api.reviewThread).not.toHaveBeenCalled();
});
it("语义复核没有原文引证时不展示兑现结论",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue({...active,checks:[{
    ...active.checks[0],review:{result:"resolved",quote:"",reason:"没有找到能够证明答案被揭开的原文。"},
  }]});
  const page=await open();
  await page.get('.tabs button[aria-label="伏笔与回收"]').trigger("click");
  await page.findAll(".plot button")[1].trigger("click");
  expect(page.get(".proof").text()).toContain("复核结果缺少原文引证");
  expect(page.get(".proof").text()).toContain("已复核，缺少原文引证");
  expect(page.get(".proof").text()).not.toContain("已兑现");
  expect(page.get(".proof").text()).not.toContain("语义复核 ·");
});
it("只在语义复核提供原文引证后展示兑现结论",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue({...active,checks:[{
    ...active.checks[0],review:{result:"partial",quote:"旧信",reason:"问题被提起了，但角色尚未得知答案。"},
  }]});
  const page=await open();
  await page.get('.tabs button[aria-label="伏笔与回收"]').trigger("click");
  await page.findAll(".plot button")[1].trigger("click");
  expect(page.get(".proof").text()).toContain("已复核，含原文引证");
  expect(page.get(".proof blockquote").text()).toBe("旧信");
  expect(page.get(".proof").text()).toContain("语义复核 · 部分兑现");
});
it("自动复核仅针对开启的总纲和确定的回收章",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue(active);
  vi.mocked(api.reviewThread).mockResolvedValue({result:"partial",quote:"旧信",reason:"缺少动作"});
  const check=useStoryCheck(1);
  await check.afterChapter("第12章");
  vi.mocked(api.storyRoom).mockResolvedValue({...active,automation:{enabled:true,revision:1},
    checks:[{...active.checks[0],task:"done",review:{result:"partial",quote:"旧信",reason:"缺少动作"}}]});
  await check.afterChapter("段12");
  await check.afterChapter("第11–12章");
  await check.afterChapter("第11章");
  expect(api.reviewThread).not.toHaveBeenCalled();
  await check.afterChapter("第12章");
  expect(api.reviewThread).not.toHaveBeenCalled();
  expect(check.status.value).toContain("1 条仍待推敲");
  vi.mocked(api.storyRoom).mockResolvedValue({...active,active:2,automation:{enabled:false,revision:0}});
  await check.afterChapter("第12章");
  expect(check.status.value).toBe("");
  expect(api.reviewThread).not.toHaveBeenCalled();
});
it("导出的总纲保留人物弧光与计划回收",()=>{
  const output=manuscript(plan,"邮局");
  for(const s of ["一场迟到的告别","归途","清晨","直面过去","第 12 章回收","父亲寄信"])expect(output).toContain(s);
});

const findings=[{
  title:"林秋提前知道答案",category:"伏笔",target:"timeline.0.event",why:"遗信被发现两次",
  original:{label:"第1章",text:"收信"},evidence:[{ref:"timeline.0.event",label:"第1章",quote:"收信"}],
  options:[{title:"隐去缘由",cost:"需要另留线索",replacement:"只看邮戳"},
           {title:"移走信件",cost:"信息更少",replacement:"见到空信封"}],
}];
const reviewed={...draft,audit:{revision:"review-v1",strength:"物件有回响",structural:[],preserve:{},findings}};
it("带着审读证据讨论，试改只提交服务器上的选项编号",async()=>{
  vi.mocked(api.storyRound).mockResolvedValue(reviewed);
  vi.mocked(api.tryStory).mockResolvedValue({...reviewed,id:7,parent_id:1,
    trial:{label:"第1章",before:"收信",after:"见到空信封",why:"重复",cost:"信息更少"},
    audit:{...reviewed.audit,revision:"trial-v1",strength:null,findings:[]}});
  const page=await open();
  await page.get(".audit-line").trigger("click");
  expect(page.get(".editor blockquote").text()).toContain("收信");
  await page.findAll(".editor .actions button")[0].trigger("click");
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toContain("遗信被发现两次");
  expect(api.discussStory).not.toHaveBeenCalled();
  await page.findAll(".editor .options button")[1].trigger("click");
  await flushPromises();
  expect(api.tryStory).toHaveBeenCalledWith(1,1,"review-v1",0,1);
  expect(page.get(".editor .diff").text()).toContain("见到空信封");
  expect(api.adoptStory).not.toHaveBeenCalled();
  vi.mocked(api.auditStory).mockResolvedValue({...reviewed,id:7});
  await page.get(".editor .deep").trigger("click");
  await flushPromises();
  expect(api.auditStory).toHaveBeenCalledWith(1,7,"trial-v1");
});
it("保留作者决定后不显示该处试改，深读失败时不丢保留标记",async()=>{
  vi.mocked(api.storyRound).mockResolvedValue(reviewed);
  vi.mocked(api.preserveStory).mockResolvedValue({...reviewed,audit:{...reviewed.audit,
      revision:"v2",preserve:{"timeline.0.event":findings[0].original}}});
  const page=await open();
  await page.get(".audit-tab").trigger("click");
  await page.findAll(".editor .actions button")[1].trigger("click");
  await flushPromises();
  expect(api.preserveStory).toHaveBeenCalledWith(1,1,"review-v1","timeline.0.event",true);
  expect(page.find(".editor .options").exists()).toBe(false);
  vi.mocked(api.auditStory).mockRejectedValue(new Error("模型暂不可用"));
  await page.get(".deep").trigger("click");
  await flushPromises();
  expect(page.get("[role=alert]").text()).toContain("模型暂不可用");
  expect(page.get(".editor").text()).toContain("解除保留");
});

// ── Upgrade4：复杂叙事织网（v3）真正从页面可启用、可见、可验证 ─────────────
const deepComplete={job_id:9,status:"success" as const,stage:"completed",error:null,can_resume:false,turn_id:2,request_id:"req-0009"};
function mockDeepSuccess(){
  vi.mocked(api.startDeepStoryPlan).mockResolvedValue(deepComplete);
  vi.mocked(api.deepStoryPlanJob).mockResolvedValue(deepComplete);
  vi.mocked(api.storyRound).mockImplementation(async(_pid,id)=>({...draft,id}));
}
it("深度规划默认勾选后发送通用复杂叙事织网 v3 与所选复杂度，不混入 closure v2 协议",async()=>{
  mockDeepSuccess();
  const page=await open();
  await page.get(".modes button:nth-child(2)").trigger("click");
  await page.get(".compose textarea").setValue("写一个时间循环里的恋爱悬疑：开头一张旧船票，中段每次循环都改变两人对彼此的理解，结局回收开篇的画面。");
  expect(page.find("[data-testid=planning-profile]").exists()).toBe(true);
  expect(page.find("[data-testid=planning-complexity]").exists()).toBe(true);
  await page.get(".compose input[type=checkbox]").setValue(true);
  await page.get("[data-testid=planning-complexity]").setValue("maximal");
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.startDeepStoryPlan).toHaveBeenCalledOnce();
  const body=vi.mocked(api.startDeepStoryPlan).mock.calls[0][1];
  expect(body.planning_profile).toBe("universal");
  expect(body.planning_complexity).toBe("maximal");
  expect(body.protocol_version).toBeUndefined();
  expect((body as unknown as Record<string, unknown>).confirm_deep_planning).toBeUndefined(); // 客户端封装才补，页面不越权
  expect(api.startDeepStoryPlan).toHaveBeenCalledWith(1,expect.objectContaining({request_id:expect.any(String)}));
});
it("切到严格闭合协议 v2 发送 protocol_version=2；经典引擎不发送任何新协议字段",async()=>{
  mockDeepSuccess();
  const page=await open();
  await page.get(".modes button:nth-child(2)").trigger("click");
  await page.get(".compose textarea").setValue("时间循环大纲，走严格闭合");
  await page.get("[data-testid=planning-profile]").setValue("closure_v2");
  expect(page.find("[data-testid=planning-complexity]").exists()).toBe(false);
  await page.get(".compose input[type=checkbox]").setValue(true);
  await page.get(".compose").trigger("submit");
  await flushPromises();
  let body=vi.mocked(api.startDeepStoryPlan).mock.calls[0][1];
  expect(body.protocol_version).toBe(2);
  expect(body.planning_profile).toBeUndefined();
  expect(body.planning_complexity).toBeUndefined();

  vi.resetAllMocks();
  vi.mocked(api.storyRoom).mockResolvedValue(book);
  vi.mocked(api.storyRound).mockResolvedValue(draft);
  mockDeepSuccess();
  const page2=await open();
  await page2.get(".modes button:nth-child(2)").trigger("click");
  await page2.get(".compose textarea").setValue("经典深度规划");
  await page2.get("[data-testid=planning-profile]").setValue("classic");
  await page2.get(".compose input[type=checkbox]").setValue(true);
  await page2.get(".compose").trigger("submit");
  await flushPromises();
  body=vi.mocked(api.startDeepStoryPlan).mock.calls[0][1];
  expect(body.protocol_version).toBeUndefined();
  expect(body.planning_profile).toBeUndefined();
  expect(body.planning_complexity).toBeUndefined();
});
it("结果页显示织网结构门禁摘要，同时明说语义质量未被结构通过替代",async()=>{
  const webTurn:StoryTurn={...draft,planning_pipeline:{
    version:"outline-agents.v3",roles:["story_web","time_review"],findings:[],
    chapter_outline:[],chapter_outline_count:0,planning_profile:"universal",
    story_web:{version:3,profile:"universal",complexity:"intricate",
      devices:["time_loop","romance_debt","fair_play_mystery"],layers:3,nested_layers:2,
      nodes:9,secrets:2,clues:5,promises:4,bonds:2,motifs:2,temporal_loop_required:true,
      web_hash:"a".repeat(64)},
  }};
  vi.mocked(api.storyRoom).mockResolvedValue({...book,history:[{...webTurn,created_at:"2026-12-26"}]});
  vi.mocked(api.storyRound).mockResolvedValue(webTurn);
  const page=await open();
  const summary=page.get("[data-testid=story-web-summary]");
  expect(summary.text()).toContain("结构门禁已通过");
  expect(summary.text()).toContain("3 层叙事（嵌套 2）");
  expect(summary.text()).toContain("5 条公平线索");
  expect(summary.text()).toContain("2 条关系弧");
  expect(summary.text()).toContain("时间循环同时通过 closure v2");
  expect(summary.text()).toContain("结构通过不等于文学质量通过");
  expect(page.text()).toContain("复杂叙事织网");
});
it("深规划停在待处理审校时显示未完成窗口原因与续跑范围",async()=>{
  const job={
    job_id:9,status:"failed" as const,stage:"待处理审校",
    error:"候选已生成，但仍有待处理审校：1 个逐线审校窗口未完成（逐线核查伏笔 5 的第 1–9 章）。点「从已保存阶段继续」只会重试未完成项；也可由作者审阅后直接应用候选。",
    can_resume:true,turn_id:null,request_id:"req-deep-1",
    pending_review:{
      blueprint_findings:0,unchecked_count:1,fact_registry_issue:null,advisory_count:2,
      unchecked_windows:[{key:"5/1",kind:"逐线核查",thread:5,window_start:1,
        label:"逐线核查伏笔 5 的第 1–9 章",code:"invalid_model_structure",
        error:"章纲引文与计划依据须分别逐字引用当前窗口的正文摘要和本线知识或到期节点",attempts:3}],
    },
  };
  vi.mocked(api.storyRoom).mockResolvedValue({...book,deep_jobs:[job]});
  const page=await open();
  const box=page.get("[data-testid=deep-review-pending]");
  expect(box.text()).toContain("逐线核查伏笔 5 的第 1–9 章");
  expect(box.text()).toContain("章纲引文与计划依据须分别逐字引用");
  expect(box.text()).toContain("已尝试 3 次");
  expect(box.text()).toContain("续跑只会重试这些窗口");
  expect(box.text()).toContain("2 条作者复核建议");
  expect(page.get("[data-testid=deep-progress]").text()).toContain("从已保存阶段继续");
  expect(api.resumeDeepStoryPlan).not.toHaveBeenCalled();
});
