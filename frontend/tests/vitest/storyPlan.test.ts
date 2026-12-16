import {afterEach,beforeEach,it,expect,vi} from "vitest";
import {mount,flushPromises,enableAutoUnmount} from "@vue/test-utils";
import StoryPlanView from "@/views/StoryPlanView.vue";
import {blankPlan,manuscript} from "@/utils/storyManuscript";
import {useStoryCheck} from "@/composables/useStoryCheck";
import {api} from "@/api/client";
import type {StoryRoom,StoryTurn} from "@/api/storyPlan";
vi.mock("vue-router",()=>({useRoute:()=>({params:{id:1}}),onBeforeRouteLeave:vi.fn()}));
vi.mock("@/api/client",()=>({ApiError:class extends Error{},api:{
  auditStory:vi.fn(),preserveStory:vi.fn(),tryStory:vi.fn(),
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
const book:StoryRoom={base:"v1",active:null,checks:[],before:null,history:[{...draft,created_at:"2026-12-15"}],title:"邮局"};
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
    history:[{...book.history[0],id:2,parent_id:1},book.history[0]]});
  vi.mocked(api.storyRound).mockImplementation(async(_,id)=>({...draft,id}));
  vi.mocked(api.storyAutomation).mockResolvedValue({...active,automation:{enabled:true,revision:5}});
  const page=await open();
  await page.get("header button").trigger("click");
  expect(page.get(".versions").text()).toContain("源自 #1");
  await page.get("dialog .link-btn").trigger("click");
  await page.findAll(".tabs button")[4].trigger("click");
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
  expect(api.adoptStory).toHaveBeenCalledWith(1,2);
});
it("图谱呈现跨卷伏笔与张力，不能把计划或短词当作已兑现",async()=>{
  vi.mocked(api.storyRoom).mockResolvedValue(active);
  const page=await open();
  await page.findAll(".tabs button")[4].trigger("click");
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
  await page.findAll(".tabs button")[4].trigger("click");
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
  await page.findAll(".tabs button")[4].trigger("click");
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
