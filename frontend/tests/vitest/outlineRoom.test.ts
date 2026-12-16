import { it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises, enableAutoUnmount } from "@vue/test-utils";
import OutlineRoomView from "@/views/OutlineRoomView.vue";
import { api } from "@/api/client";
import type { OutlineDiscussion, OutlineRoom } from "@/api/types";

vi.mock("vue-router", () => ({useRoute:()=>({params:{id:"1"}}),onBeforeRouteLeave:vi.fn()}));
vi.mock("@/api/client",()=>({ApiError:class extends Error{},api:{
  outlineRoom:vi.fn(),outlineRound:vi.fn(),discussOutline:vi.fn(),adoptOutline:vi.fn(),
}}));
enableAutoUnmount(afterEach);
const entries = [1,2,3].map(chapter=>({chapter,entry:"原稿"+chapter,hook:"",payoff_from:null,payoff:""}));
const book: OutlineRoom = {title:"夜航",base:"v1",length:3,written:0,history:[],entries,before:null};
function result(id:number, parent_id:number|null=null):OutlineDiscussion {
  const turn = {id,parent_id,base:"v1",count:3,start:1,mode:"refine" as const,arc:"信义",restart:false,
    message:"试改",answer:"保留火车",entries:entries.map(b=>b.chapter===2?{...b,hook:"一张车票"+id}:b),
    applied_at:null,created_at:"",preview:{changed:[2],errors:[],warnings:[],skipped:[]}};
  return {turn,conversation:[turn]};
}
beforeEach(()=>{
  vi.resetAllMocks();
  history.replaceState(null,"");
  vi.mocked(api.outlineRoom).mockResolvedValue(book);
  vi.mocked(api.outlineRound).mockImplementation(async (_,id)=>result(id));
  vi.mocked(api.discussOutline).mockResolvedValue(result(2,1));
});
async function open() {
  const wrapper=mount(OutlineRoomView,{attachTo:document.body,global:{stubs:{RouterLink:{template:"<a><slot/></a>"}}}});
  await flushPromises();
  return wrapper;
}
it("助手来稿只回填，不自动调用，作者能指定只改第二章钩子",async()=>{
  history.replaceState({outlineIdea:"钥匙换成车票",position:7},"");
  const page=await open();
  expect(history.state).toEqual({position:7});
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toBe("钥匙换成车票");
  expect(api.discussOutline).not.toHaveBeenCalled();
  await page.findAll("article .link-btn")[1].trigger("click");
  await page.findAll(".modes button")[2].trigger("click");
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.discussOutline).toHaveBeenCalledWith(1,expect.objectContaining({focus:2,mode:"hooks",base:"v1",message:"钥匙换成车票"}));
  expect(api.adoptOutline).not.toHaveBeenCalled();
});
it("剧场摘录单独讨论对应章，不接上次无关的草稿", async()=>{
  history.replaceState({outlineIdea:"只讨论这一幕",theatreChapter:3,position:2},"");
  vi.mocked(api.outlineRoom).mockResolvedValueOnce({...book,history:[result(1).turn]})
    .mockResolvedValueOnce({...book,entries:[entries[2]]});
  const page=await open();
  expect(api.outlineRound).not.toHaveBeenCalled();
  expect(api.outlineRoom).toHaveBeenLastCalledWith(1,3,3);
  expect(history.state).toEqual({position:2});
  expect(page.get<HTMLSelectElement>(".scope select").element.value).toBe("3");
  expect(api.discussOutline).not.toHaveBeenCalled();
});
it("查看上一轮，确认前不写正式稿", async()=>{
  vi.mocked(api.outlineRoom).mockResolvedValue({...book,history:[result(1).turn]});
  vi.mocked(api.adoptOutline).mockResolvedValue({...result(2).turn,applied_at:"now"});
  const page=await open();
  await page.findAll(".modes button")[1].trigger("click");
  await page.get(".compose textarea").setValue("修改车票");
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.discussOutline).toHaveBeenCalledWith(1,expect.objectContaining({parent_id:1}));
  expect(page.text()).toContain("一张车票1");
  await page.get(".board footer button").trigger("click");
  expect(page.get("dialog footer .primary").attributes("disabled")).toBeDefined();
  expect(api.adoptOutline).not.toHaveBeenCalled();
  await page.get("dialog .agree input").setValue(true);
  await page.get("dialog form").trigger("submit");
  await flushPromises();
  expect(api.adoptOutline).toHaveBeenCalledWith(1,2);
});
it("推敲回收只填入后续候选章和要求，等待作者决定", async()=>{
  vi.mocked(api.outlineRoom).mockResolvedValue({...book,history:[result(1).turn]});
  const page=await open();
  await page.get("#beat-2 .hook-tools button:last-child").trigger("click");
  expect(page.get<HTMLSelectElement>(".scope select").element.value).toBe("3");
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toContain("一张车票1");
  expect(api.discussOutline).not.toHaveBeenCalled();
  expect(api.adoptOutline).not.toHaveBeenCalled();
});
it("底稿变动后必须先接续正式稿，模型失败不丢输入",async()=>{
  vi.mocked(api.outlineRoom).mockResolvedValue({...book,base:"v2",history:[result(1).turn]});
  vi.mocked(api.discussOutline).mockRejectedValue(new Error("助手模型暂不可用"));
  const page=await open();
  expect(page.text()).toContain("底稿已更新");
  await page.get(".warn button").trigger("click");
  await flushPromises();
  await page.get(".compose textarea").setValue("留住原线索");
  await page.get(".compose").trigger("submit");
  await flushPromises();
  expect(api.discussOutline).toHaveBeenCalledWith(1,expect.objectContaining({base:"v2",restart:true,parent_id:1,mode:"discuss"}));
  expect(page.get('[role="alert"]').text()).toContain("助手模型暂不可用");
  expect(page.get<HTMLTextAreaElement>(".compose textarea").element.value).toBe("留住原线索");
});
