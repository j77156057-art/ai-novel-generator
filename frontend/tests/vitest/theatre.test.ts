import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {api} from "@/api/client";
import type {Lobby, Performance} from "@/api/theatre";
import TheatreView from "@/views/TheatreView.vue";
import TheatreExcerpt from "@/components/TheatreExcerpt.vue";

const {push, query} = vi.hoisted(()=>({push:vi.fn(),query:{} as Record<string,string>}));
vi.mock("vue-router",()=>({useRoute:()=>({params:{id:"1"},query}),useRouter:()=>({push})}));
vi.mock("@/api/client",()=>({ApiError:class extends Error{},api:{
  theatre:vi.fn(), performance:vi.fn(), playRound:vi.fn(),
}}));
enableAutoUnmount(afterEach);

const cards=["舟","明","舟"].map((name,i)=>({
  key:"k"+i,version:"v"+i,source:i===2?"设定卡":"角色卡",name,debut:i===1?3:1,
  profile:{identity:"身份"+i,speech:"私有语气"+i},
}));
const room:Lobby={title:"旧港",short:false,cards,places:[],history:[],before:null,limit:20};
function scene(id=1,end=false):Performance {
  return {
    scene:{chapter:3,place:"旧港",conflict:"误会",cast:cards.slice(0,2).map(c=>({
      ...c,goal:"拉拢",boundary:"隐忍",secret:"未寄出的信",
    }))},
    summary:{id,root:1,parent_id:id===1?null:id-1,number:id,place:"旧港",hook:"未解之谜",end},
    rounds:Array.from({length:id},(_,index)=>({
      id:index+1,player:null,event:"落雨"+(index+1),moves:[
        {name:"明",action:"放下杯子",speech:"等一下",leave:false},
        {name:"舟",action:"站起身",speech:"",leave:end},
      ], memories:[{name:"舟",belief:"说谎",intent:"找证据"}],
      consequence:"茶水溢出",hook:"未解之谜",end,reason:end?"已落幕":"",
    })),
  };
}
beforeEach(()=>{
  vi.resetAllMocks();
  history.replaceState(null,"");
  for (const k in query) delete query[k];
  vi.mocked(api.theatre).mockResolvedValue({...room,history:[]});
  vi.mocked(api.performance).mockImplementation(async(_,id)=>scene(id));
  vi.mocked(api.playRound).mockResolvedValue(scene());
});
async function open(current?:Performance){
  if(current) vi.mocked(api.theatre).mockResolvedValue({...room,history:[current.summary]});
  const page=mount(TheatreView,{attachTo:document.body,global:{stubs:{RouterLink:true}}});
  await flushPromises();
  return page;
}

it("从卡片邀入时保留指定版本，同名合并，出场章和作者动作都阻断误发",async()=>{
  query.card="k2";
  const page=await open(scene(2));
  expect(page.findAll(".pick")).toHaveLength(2);
  expect(page.get<HTMLSelectElement>(".private select").element.value).toBe("k2");
  await page.findAll(".pick")[1].trigger("click");
  await page.get(".place input[type=text],.place input:not([type])").setValue("旧港");
  await page.get(".setting textarea").setValue("桥断了");
  expect(page.text()).toContain("从第 3 章出场");
  await page.get(".place input[type=number]").setValue(3);
  await page.findAll(".roles button")[1].trigger("click");
  expect(page.get(".primary").attributes("disabled")).toBeDefined();
  expect(page.text()).not.toContain("连演三回");
  await page.findAll(".act input")[0].setValue("收起雨伞");
  await page.get(".primary").trigger("click");
  await flushPromises();
  const body=vi.mocked(api.playRound).mock.calls[0][1];
  expect(body.opening?.seats[0]).toEqual({key:"k2",version:"v2",goal:"",secret:"",boundary:""});
  expect(body.move).toEqual({action:"收起雨伞",speech:"",leave:false});
  expect(body.player).toBe("舟");
  expect(page.get(".roles [aria-pressed=true]").text()).toContain("舟");
  expect(page.findAll(".act input")[0].element).toHaveProperty("value","");
  expect(api.performance).not.toHaveBeenCalled();
});

it("模型失败后不丢作者输入，同一请求重试不重复创建回合",async()=>{
  const page=await open(scene());
  vi.mocked(api.playRound).mockRejectedValueOnce(new Error("本轮未保存"));
  await page.get(".director input").setValue("汽笛");
  await page.get(".primary").trigger("click");
  await flushPromises();
  expect(page.get("[role=alert]").text()).toContain("本轮未保存");
  await page.get(".primary").trigger("click");
  await flushPromises();
  const calls=vi.mocked(api.playRound).mock.calls;
  expect(calls[0][1]).toEqual({request_id:expect.any(String),parent_id:1,event:"汽笛"});
  expect(calls[1]).toEqual(calls[0]);
});

it("旁观连演按上一轮衔接，外部事件仅生效一次，提前落幕停止调用",async()=>{
  const page=await open(scene());
  vi.mocked(api.playRound).mockResolvedValueOnce(scene(2)).mockResolvedValueOnce(scene(3,true));
  await page.get(".director input").setValue("门开了");
  await page.get(".buttons .ghost").trigger("click");
  await flushPromises();
  const calls=vi.mocked(api.playRound).mock.calls;
  expect(calls).toHaveLength(2);
  expect(calls[0][1]).toMatchObject({parent_id:1,event:"门开了"});
  expect(calls[1][1]).toMatchObject({parent_id:2,event:""});
  expect(page.find(".director").exists()).toBe(false);
  expect(page.text()).toContain("本场落幕");
});
it("从上轮重演保留后续分支",async()=>{
  const page=await open(scene(2));
  await page.get(".current .link-btn").trigger("click");
  await flushPromises();
  expect(page.get(".branches").text()).toContain("#2");
  await page.get(".primary").trigger("click");
  await flushPromises();
  expect(api.playRound).toHaveBeenCalledWith(1,expect.objectContaining({parent_id:1}));
});
it("摘录仅含勾选的公开场面，带着章号进入讨论，作者修改后不因误选丢失",async()=>{
  const page=mount(TheatreExcerpt,{props:{pid:1,performance:scene(2),short:false}});
  const input=page.get<HTMLTextAreaElement>("textarea");
  expect(input.element.value).toContain("落雨2");
  expect(input.element.value).not.toMatch(/未寄出|私有|拉拢|隐忍|说谎|找证据|未解之谜|落雨1/);
  await page.findAll("input")[0].setValue(true);
  expect(input.element.value).toContain("落雨1");
  await input.setValue("我的讨论稿");
  expect(page.get("input").attributes("disabled")).toBeDefined();
  await page.findAll(".choices button").find(b=>b.text()==="带给助手")!.trigger("click");
  expect(push).toHaveBeenCalledWith({path:"/projects/1/assistant",state:{manuscriptDraft:"我的讨论稿"}});
  await page.setProps({short:true});
  expect(page.text()).not.toMatch(/章纲|讨论全书/);
  await input.setValue("字".repeat(3001));
  expect(page.get(".primary").attributes("disabled")).toBeDefined();
});


it("从共同上一回合比较两条分支，保留两份台前经过，排除私下判断",async()=>{
  const a=scene(2);
  const b=scene(2);
  b.summary.id=7;
  b.rounds[1].id=7;
  b.rounds[1].moves[0].speech="我先走了";
  b.rounds[1].memories[0].belief="他是骗子";
  vi.mocked(api.theatre).mockResolvedValue({...room,history:[a.summary,b.summary]});
  vi.mocked(api.performance).mockImplementation(async(_,id)=>id===2?a:b);
  const page=await open();
  await page.get(".compare").trigger("click");
  await flushPromises();
  expect(page.get(".variants").text()).toContain("我先走了");
  await page.get(".wide .primary").trigger("click");
  const draft=page.get<HTMLTextAreaElement>("dialog textarea").element.value;
  expect(draft).toContain("等一下");
  expect(draft).toContain("我先走了");
  expect(draft).not.toMatch(/说谎|骗子|未寄出|找证据/);
  expect(api.playRound).not.toHaveBeenCalled();
});


function connectedScene(){
  const data=scene(1,true);
  const base={card:"k0",owner:"舟",version:"v0",chapter:3,turn:1,place:"旧港"};
  data.recollections=[
    {...base,id:"first",kind:"shift",direction:"靠近",target:"明",quote:"等一下",text:"他关心我"},
    {...base,id:"recent",kind:"shift",direction:"戒备",target:"明",quote:"放下杯子",text:"好像有人跟踪"},
    {...base,id:"judgement",kind:"belief",text:"他在说谎"},
    {...base,id:"observed",kind:"outcome",text:"茶水溢出"},
    {...base,id:"wish",kind:"intent",text:"试探"},
  ];
  return data;
}
it("落幕后按人保留亲历及最新关系，只发送来源和选中的标识，不复制旧底牌",async()=>{
  const data=connectedScene();
  vi.mocked(api.performance).mockResolvedValue(data);
  const page=await open(data);
  await page.get(".remember").trigger("click");
  expect(page.findAll(".album .chosen")).toHaveLength(2);
  expect(page.get('.album .chosen[data-kind="shift"]').text()).toContain("戒备");
  await page.get('.album [data-kind="belief"] input').setValue(true);
  await page.get(".album .primary").trigger("click");
  expect(page.get(".bridge").text()).toContain("已选 3 条");
  await page.get(".place input").setValue(2);
  expect(page.text()).toContain("更早的章节");
  await page.get(".place input").setValue(5);
  await page.findAll(".place input")[1].setValue("花园");
  await page.get(".setting textarea").setValue("一把伞");
  await page.findAll(".bridge button")[1].trigger("click");
  expect(page.findAll(".album .chosen")).toHaveLength(3);
  await page.get(".album .primary").trigger("click");
  await page.get(".controls .primary").trigger("click");
  await flushPromises();
  const body=vi.mocked(api.playRound).mock.calls[0][1];
  expect(body.parent_id).toBeUndefined();
  expect(body.opening?.continuity?.source).toBe(1);
  expect(body.opening?.continuity?.keep.sort()).toEqual(["judgement","observed","recent"]);
  expect(JSON.stringify(body)).not.toMatch(/未寄出的信|试探|戒备|他在说谎|拉拢|隐忍/);
});
it("原卡缺席时提示暂存，返回仍能查看原场",async()=>{
  const data=connectedScene();
  vi.mocked(api.performance).mockResolvedValue(data);
  const page=await open(data);
  await page.get(".remember").trigger("click");
  await page.get(".album .primary").trigger("click");
  await page.findAll(".pick")[0].trigger("click");
  expect(page.get(".sleep").text()).toContain("2 条记忆");
  await page.get(".bridge button").trigger("click");
  expect(page.text()).toContain("本场落幕");
  expect(api.playRound).not.toHaveBeenCalled();
});
it("调整已有续场时仍按原分支关联，错位时保留原场",async()=>{
  const data=connectedScene();
  data.summary.id=data.rounds[0].id=9;
  data.scene.previous={id:8,chapter:2,place:"钟表铺"};
  data.scene.retained=data.recollections!.slice(1,2);
  const previous=connectedScene();
  previous.summary.id=previous.rounds[0].id=8;
  previous.scene.chapter=2;
  previous.scene.place="钟表铺";
  vi.mocked(api.performance).mockResolvedValueOnce(data).mockResolvedValueOnce(data).mockResolvedValueOnce(previous);
  const page=await open(data);
  await page.get("aside .list>.btn").trigger("click");
  await flushPromises();
  expect(page.get("[role=alert]").text()).toContain("已保留当前排演");
  expect(api.playRound).not.toHaveBeenCalled();
  await page.get("aside .list>.btn").trigger("click");
  await flushPromises();
  expect(api.performance).toHaveBeenCalledWith(1,8);
  await page.get(".controls .primary").trigger("click");
  await flushPromises();
  expect(vi.mocked(api.playRound).mock.calls[0][1].opening?.continuity).toEqual({source:8,keep:["recent"]});
});
