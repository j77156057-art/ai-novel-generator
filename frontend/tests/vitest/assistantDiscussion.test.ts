import { afterEach, expect, it, vi } from "vitest";
import { reactive } from "vue";
import { enableAutoUnmount, flushPromises, shallowMount } from "@vue/test-utils";
import AssistantWorkspace from "@/views/AssistantWorkspace.vue";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  getWizard: vi.fn().mockResolvedValue({ session: null }),
  assistantChatStream: vi.fn().mockResolvedValue({
    answer: "保留邮戳这个细节。",
    pending_actions: [{ kind: "invoke_generation", body: { action: "generate_next" } }],
  }),
  assistantRunPendingAction: vi.fn(),
}));

const route = reactive({ params: { id: "1" }, path: "/projects/1/assistant", query: { ask: "" } });
vi.mock("vue-router", () => ({
  useRoute: () => route,
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@/api/client", () => ({
  ApiError: class extends Error {},
  api: {
    ...mocks,
    listProjects: async () => [{ id: 1, title: "旧邮局" }],
    getProject: async () => ({ id: 1, title: "旧邮局" }),
    listGenerations: async () => [{ id: 1, segment_no: 1, text: "上文。\n\n门开了。\n", text_version: "v1" }],
    getLlmConfig: async () => null,
    listWizardMessages: async () => ({ items: [] }),
    listWizardNotices: async () => ({ items: [], distill: null }),
    listToolInvocations: async () => ({ items: [] }),
    listCreativeFeedback: async () => ({ items: [] }),
    listChapterOutline: async () => [],
    generationStatus: async () => ({}),
    getWorkflow: async () => null,
    writingProgress: async () => null,
    assistantSuggestions: async () => ({ suggestions: [] }),
    listAssistantMemories: async () => ({ items: [] }),
  },
}));

enableAutoUnmount(afterEach);
afterEach(() => {
  vi.clearAllMocks();
  route.query.ask = "";
  localStorage.clear();
  history.replaceState(null, "");
});

function workspace() {
  return shallowMount(AssistantWorkspace, {
    attachTo: document.body,
    global: { stubs: { AssistantComposer: false, RouterLink: true } },
  });
}

const manuscriptDraft = "只讨论这一段的修改方向。";

it("从讨论带回试改，只传编辑后的要求和段落版本，不执行写作", async () => {
  const page = workspace();
  await flushPromises();
  const input = page.get<HTMLTextAreaElement>(".composer-input");
  await input.setValue("只讨论第 1 段，给出建议。");
  await input.trigger("keydown", {key: "Enter"});
  await flushPromises();
  await page.findAll(".message-actions button").find(b => b.text().includes("带去试改"))!.trigger("click");
  const note = page.get<HTMLTextAreaElement>(".transfer textarea");
  expect(note.element.value).toBe("保留邮戳这个细节。");
  await note.setValue("只保留邮戳。");
  await page.get(".transfer").trigger("submit");
  expect(mocks.push).toHaveBeenCalledWith({path: "/projects/1", state: {
    revisionDraft: {projectId: 1, id: 1, version: "v1", instruction: "只保留邮戳。"},
  }});
  expect(mocks.assistantRunPendingAction).not.toHaveBeenCalled();
});

it("审阅意见不进 URL，保留路由状态。即使作者启用接管也不执行续写", async () => {
  localStorage.setItem("assistant:prefs:v1:1", JSON.stringify({ mode: "free", autoPilot: true }));
  history.replaceState({ manuscriptDraft, position: 8 }, "");
  const page = workspace();
  const input = page.get<HTMLTextAreaElement>(".composer-input");
  expect(page.get(".new-chat").attributes("disabled")).toBeDefined();
  await input.trigger("keydown", { key: "Enter" });
  await flushPromises();
  expect(input.element.value).toBe(manuscriptDraft);
  expect(history.state).toEqual({ position: 8 });
  expect(page.get(".discuss-only").text()).toContain("本轮只讨论");
  expect(mocks.assistantChatStream).not.toHaveBeenCalled();
  await input.setValue("我想生成一本小说");
  await input.trigger("keydown", { key: "Enter" });
  await flushPromises();
  expect(mocks.assistantChatStream).toHaveBeenCalledTimes(1);
  expect(mocks.assistantChatStream.mock.calls[0][0]).toMatchObject({
    query: "只讨论，先别改正文。\n我想生成一本小说", auto_pilot: false, mode: "free",
  });
  expect(page.text()).toContain("保留邮戳");
  expect(mocks.assistantRunPendingAction).not.toHaveBeenCalled();
  expect(page.find(".cards").exists()).toBe(false);
  expect(page.get<HTMLInputElement>(".auto-pilot input").element.checked).toBe(true);
});

it("切换会话分别保留未发草稿，支持按回答内容筛选和引用", async () => {
  const page = workspace();
  await flushPromises();
  const input = page.get<HTMLTextAreaElement>(".composer-input");
  expect(page.get(".opening-excerpt").text()).toContain("门开了。");
  expect(page.get(".opening-excerpt").text()).not.toContain("上文");
  await input.setValue("只讨论如何埋下伏笔。");
  await input.trigger("keydown", { key: "Enter", isComposing: true });
  await input.trigger("keydown", { key: "Enter", shiftKey: true });
  expect(mocks.assistantChatStream).not.toHaveBeenCalled();
  await input.trigger("keydown", { key: "Enter" });
  await flushPromises();
  await input.setValue("先别揭露真相。");
  await page.findAll(".message-actions button").find(b => b.text().includes("引用讨论"))!.trigger("click");
  const quote = input.element.value;
  expect(quote).toContain("先别揭露真相。");
  expect(quote).toContain("> 保留邮戳");
  await page.get(".new-chat").trigger("click");
  expect(input.element.value).toBe("");
  await input.setValue("第二篇");
  await page.get(".session-filter input").setValue("邮戳");
  expect(page.findAll(".session-pick")).toHaveLength(1);
  await page.get(".session-pick").trigger("click");
  expect(input.element.value).toBe(quote);
  expect(page.find(".discuss-only").exists()).toBe(true);
  await input.setValue("");
  expect(page.find(".discuss-only").exists()).toBe(false);
  await page.get(".session-filter input").setValue("");
  await page.get(".session-item:not(.on) .session-pick").trigger("click");
  expect(input.element.value).toBe("第二篇");
});

it("恢复创作引导时将审阅意见留在普通讨论中，避免误作引导回答", async () => {
  history.replaceState({ manuscriptDraft }, "");
  mocks.getWizard.mockResolvedValueOnce({ session: { id: 8, status: "active", mode: "flow" } });
  const page = workspace();
  await flushPromises();
  expect(page.get<HTMLTextAreaElement>(".composer-input").element.value).toBe("");
  expect(page.get(".draft-choice").text()).toContain("讨论稿已暂存");
  expect(page.get(".send-btn").attributes("disabled")).toBeDefined();
});

it("手动选只讨论时跳过开书引导，只影响本轮，不改写用户的接管偏好", async () => {
  localStorage.setItem("assistant:prefs:v1:1", JSON.stringify({ mode: "flow", autoPilot: true }));
  const page = workspace();
  await flushPromises();
  const input = page.get<HTMLTextAreaElement>(".composer-input");
  await input.setValue("帮我写一本小说");
  await page.get(".start-discussion").trigger("click");
  await page.get(".exit-discussion").trigger("click");
  expect(input.element.value).toBe("帮我写一本小说");
  expect(page.get<HTMLInputElement>(".auto-pilot input").element.checked).toBe(true);
  await page.get(".start-discussion").trigger("click");
  await input.trigger("keydown", { key: "Enter" });
  await flushPromises();
  expect(mocks.assistantChatStream.mock.calls[0][0]).toMatchObject({
    query: "只讨论，先别改正文。\n帮我写一本小说", auto_pilot: false, mode: "flow",
  });
  expect(page.get<HTMLInputElement>(".auto-pilot input").element.checked).toBe(true);
  expect(page.find(".discuss-only").exists()).toBe(false);
});

it("同书新问题到达时保留原稿，待作者确认后再合并，忽略议题不会误清原稿", async () => {
  const page = workspace();
  await flushPromises();
  const input = page.get<HTMLTextAreaElement>(".composer-input");
  await input.setValue("旧信里没有署名。");
  route.query.ask = "先看看人设。";
  await flushPromises();
  expect(input.element.value).toBe("旧信里没有署名。");
  await page.get(".draft-choice button:last-child").trigger("click");
  expect(input.element.value).toBe("旧信里没有署名。");
  expect(page.find(".draft-choice").exists()).toBe(false);
  route.query.ask = manuscriptDraft;
  await flushPromises();
  expect(input.element.value).toBe("旧信里没有署名。");
  await page.get(".draft-choice button").trigger("click");
  expect(input.element.value).toBe("旧信里没有署名。\n" + manuscriptDraft);
  expect(page.find(".draft-choice").exists()).toBe(false);
  expect(page.find(".discuss-only").exists()).toBe(true);
  expect(mocks.assistantChatStream).not.toHaveBeenCalled();
});
