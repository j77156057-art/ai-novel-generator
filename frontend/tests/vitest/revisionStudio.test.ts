import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import RevisionStudio from "@/components/RevisionStudio.vue";
import { api } from "@/api/client";
import type { RevisionCandidate } from "@/api/types";
import { compareManuscripts } from "@/utils/revisionDiff";

vi.mock("@/api/client", () => ({
  api: { listRevisions: vi.fn(), decideRevision: vi.fn(), proposeRevision: vi.fn() },
  ApiError: class extends Error {},
}));
enableAutoUnmount(afterEach);
const segment = { id: 8, segment_no: 2, text: "　　信封没有署名。", text_version: "a".repeat(64) };
const item: RevisionCandidate = {
  id: 12, generation_id: 8, base_version: segment.text_version, instruction: "保留悬念",
  text: "　　信封上只写着<script>。", status: "pending", source: "model",
  snapshot_id: null, version: "b".repeat(64), warnings: [], neighbors: {}, created_at: "2026-12-14T18:30:00Z",
};
const history = { items: [item], before_id: null };
beforeEach(() => {
  sessionStorage.clear();
  vi.resetAllMocks();
  vi.mocked(api.listRevisions).mockResolvedValue(history);
});
function studio() {
  return mount(RevisionStudio, { props: { projectId: 1, segment, suggestion: "" }, attachTo: document.body });
}
async function click(page: ReturnType<typeof studio>, label: string) {
  await page.findAll("button").find(button => button.text() === label)!.trigger("click");
  await flushPromises();
}

it("按字与长稿回退均能完整还原原稿和候选稿", () => {
  for (const prefix of ["", "　　第一段。\n".repeat(3000), "雨".repeat(60000)]) {
    const parts = compareManuscripts(prefix + segment.text, prefix + item.text);
    expect(parts.filter(p => !p.added).map(p => p.value).join("")).toBe(prefix + segment.text);
    expect(parts.filter(p => !p.removed).map(p => p.value).join("")).toBe(prefix + item.text);
  }
});

it("差异按纯文本显示，二次确认后才替换", async () => {
  vi.mocked(api.decideRevision).mockResolvedValue({item: {...item, status:"applied"}});
  const page = studio();
  await click(page, "试改与比稿");
  expect(page.find("script").exists()).toBe(false);
  expect(page.findAll(".pane p")[1].element.textContent).toBe(item.text);
  await click(page, "采纳这版");
  expect(api.decideRevision).not.toHaveBeenCalled();
  await click(page, "确认替换本段");
  expect(api.decideRevision).toHaveBeenCalledWith(1, 8, 12, "apply");
  expect(page.emitted("applied")).toEqual([[[]]]);
});

it("上一处跳到末尾，讨论只带末尾改动附近的两段摘录", async () => {
  const middle = "\n　　窗外只有雾。".repeat(240);
  vi.mocked(api.listRevisions).mockResolvedValueOnce({
    items: [{ ...item, text: "清晨。" + middle + "她收起钥匙。" }], before_id: null,
  });
  const page = studio();
  await page.setProps({segment: {...segment, text: "夜里。" + middle + "她扔掉钥匙。"}});
  await click(page, "试改与比稿");
  await page.get('[aria-label="上一处改动"]').trigger("click");
  expect(page.get(".changes span").text()).toBe("2 / 2");
  await click(page, "讨论差异");
  const question = page.emitted("discuss")![0][0] as string;
  expect(question).toContain("她扔掉钥匙。");
  expect(question).toContain("她收起钥匙。");
  expect(question).not.toContain("清晨");
  expect(api.decideRevision).not.toHaveBeenCalled();
});

it("上下文变化后只能放弃，放弃也要确认", async () => {
  vi.mocked(api.listRevisions).mockResolvedValue({items: [{
    ...item, context_changed:true, context_change_reason:"作者确认的写作偏好已变化",
  }], before_id:null});
  vi.mocked(api.decideRevision).mockResolvedValue({item: {...item, status:"discarded"}});
  const page = studio();
  await click(page, "试改与比稿");
  expect(page.get(".past").text()).toContain("已过期");
  expect(page.get(".past").text()).toContain("作者确认的写作偏好已变化");
  await page.get(".past").trigger("click");
  expect(page.text()).toContain("作者确认的写作偏好已变化，仅供对照");
  expect(page.get("footer .primary").attributes("disabled")).toBeDefined();
  await click(page, "放弃");
  expect(api.decideRevision).not.toHaveBeenCalled();
  await click(page, "确认放弃");
  expect(api.decideRevision).toHaveBeenCalledWith(1, 8, 12, "discard");
  expect(page.emitted("applied")).toBeUndefined();
});

it("相邻段版本变化后不展示错误参考稿，重拟只继承改稿要求", async () => {
  const previous = {id: 2, segment_no: 1, text: "上一段的末尾。", text_version: "v1"};
  vi.mocked(api.listRevisions).mockResolvedValue({items:[{...item, neighbors:{
    previous:{id:2, segment_no:1, version:"v1"},
  }}], before_id:null});
  const page = studio();
  await page.setProps({manuscript: [previous, segment]});
  await click(page, "试改与比稿");
  expect(page.get(".sources").text()).toContain(previous.text);
  await page.setProps({manuscript: [{...previous, text_version:"v2", text:"后来写的。"}, segment]});
  expect(page.get(".sources").text()).not.toContain("后来写的");
  expect(page.text()).toContain("第 1 段已变化");
  expect(page.get("footer .primary").attributes("disabled")).toBeDefined();
  await click(page, "基于现稿重拟");
  expect(page.get<HTMLTextAreaElement>("#rev-note").element.value).toBe(item.instruction);
  await click(page, "自己改");
  expect(page.get<HTMLTextAreaElement>(".pane textarea").element.value).toBe(segment.text);
  expect(api.proposeRevision).not.toHaveBeenCalled();
});

it("历史加载和切换不能吞掉未保存的手稿", async () => {
  let resolve!: (v: typeof history) => void;
  vi.mocked(api.listRevisions).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  const page = studio();
  await page.get(".studio-entry").trigger("click");
  await page.get("#rev-note").setValue("动作写慢些");
  resolve(history);
  await flushPromises();
  expect(page.get<HTMLTextAreaElement>("#rev-note").element.value).toBe("动作写慢些");
  await click(page, "自己改");
  await page.get(".pane textarea").setValue("手稿。");
  await page.get(".past").trigger("click");
  await click(page, "继续编辑");
  await page.get('[aria-label="刷新候选"]').trigger("click");
  await flushPromises();
  expect(page.get<HTMLTextAreaElement>(".pane textarea").element.value).toBe("手稿。");
  await page.get(".past").trigger("click");
  await click(page, "放弃修改并切换");
  expect(page.get(".brief").text()).toContain(item.instruction);
});

it("刷新后可找回手稿，底稿发生变化时只允许查看复制", async () => {
  vi.mocked(api.listRevisions).mockResolvedValue({items:[],before_id:null});
  const first = studio();
  await click(first, "试改与比稿");
  await first.get("#rev-note").setValue("留住悬念");
  await click(first, "自己改");
  await first.get(".pane textarea").setValue("未写完的信。");
  first.unmount();
  const second = studio();
  await click(second, "试改与比稿");
  await click(second, "恢复草稿");
  expect(second.get<HTMLTextAreaElement>(".pane textarea").element.value).toBe("未写完的信。");
  second.unmount();
  const changed = studio();
  await changed.setProps({segment:{...segment, text_version:"updated"}});
  await click(changed, "试改与比稿");
  expect(changed.get(".recovery").text()).toContain("未写完的信。");
  expect(changed.text()).not.toContain("恢复草稿");
  expect(changed.text()).not.toContain("保存候选");
  await click(changed, "丢弃草稿");
  expect(changed.find(".recovery").exists()).toBe(false);
});

it("讨论只预填要求，生成失败保留要求，网络重试复用请求号", async () => {
  const page = studio();
  page.vm.fromDiscussion("只用动作表达犹豫");
  await flushPromises();
  expect(api.proposeRevision).not.toHaveBeenCalled();
  vi.mocked(api.proposeRevision).mockRejectedValue(new TypeError("Failed to fetch"));
  await click(page, "生成候选稿");
  expect(page.get('[role="alert"]').text()).toContain("连不上");
  expect(page.get<HTMLTextAreaElement>("#rev-note").element.value).toBe("只用动作表达犹豫");
  await click(page, "生成候选稿");
  const calls = vi.mocked(api.proposeRevision).mock.calls;
  expect(calls[0][2].request_id).toEqual(calls[1][2].request_id);
  expect(api.decideRevision).not.toHaveBeenCalled();
});
