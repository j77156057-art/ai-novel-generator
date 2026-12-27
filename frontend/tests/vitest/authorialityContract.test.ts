import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import AuthorialContractPanel from "@/components/AuthorialContractPanel.vue";
import type {
  AuthorialChapterPolicyRequest,
  AuthorialChapterPolicy,
  AuthorialContractResponse,
  AuthorialEntry,
  AuthorialEntryStatus,
} from "@/api/types";

const apiMock = vi.hoisted(() => ({
  getAuthorialContract: vi.fn(),
  createAuthorialEntry: vi.fn(),
  decideAuthorialEntry: vi.fn(),
  saveAuthorialChapterPolicy: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
  blockedDetailText: () => "",
}));

const META = {
  schema_version: 1,
  kinds: [
    { key: "scene_priority", label: "非写不可的瞬间" },
    { key: "obsession", label: "偏爱锚点（道具/动作/关系）" },
    { key: "silence", label: "不解释的内容" },
    { key: "underwrite", label: "允许省略的设定" },
    { key: "pov_notice", label: "视角人物会注意" },
    { key: "pov_ignore", label: "视角人物会忽略" },
    { key: "pov_misread", label: "视角人物会误读" },
  ],
  scopes: [
    { key: "book", label: "全书" },
    { key: "volume", label: "整卷" },
    { key: "chapter", label: "单章" },
    { key: "scene", label: "单场" },
  ],
  statuses: [
    { key: "proposed", label: "待作者确认" },
    { key: "confirmed", label: "作者已确认" },
    { key: "pinned", label: "作者已置顶" },
    { key: "retired", label: "已停用" },
  ],
  sources: [
    { key: "author", label: "作者" },
    { key: "agent", label: "Agent 提议" },
  ],
  chapter_roles: [
    { key: "normal", label: "常规推进", defaults: { closure_level: "medium", linger_budget: 0.3, focus_count: 1 } },
    { key: "aftermath", label: "余波", defaults: { closure_level: "low", linger_budget: 0.35, focus_count: 1 } },
    { key: "quiet", label: "安静 / 日常", defaults: { closure_level: "none", linger_budget: 0.2, focus_count: 1 } },
    { key: "climax", label: "高潮", defaults: { closure_level: "high", linger_budget: 0.7, focus_count: 2 } },
  ],
  closure_levels: [
    { key: "none", label: "不强行收束（停在动作/画面/留白）" },
    { key: "low", label: "弱收束" },
    { key: "medium", label: "常规收束" },
    { key: "high", label: "集中兑现 / 收束" },
  ],
  limits: { max_entries: 80, max_active: 50, max_proposed: 20, max_evidence: 5, text_max_chars: 240 },
} as unknown as AuthorialContractResponse["meta"];

function entry(over: Partial<AuthorialEntry> = {}): AuthorialEntry {
  return {
    id: "ae_agent1",
    kind: "obsession",
    text: "雨夜里修坏掉的收音机",
    source: "agent",
    status: "proposed",
    scope: "book",
    scope_ref: null,
    confidence: 0.82,
    expires_when: null,
    evidence: ["第2章：他把耳朵贴在收音机壳上"],
    created_at: "2026-12-27T12:00:00+00:00",
    updated_at: "2026-12-27T12:00:00+00:00",
    decided_at: null,
    decided_by: null,
    ...over,
  };
}

function policy(over: Partial<AuthorialChapterPolicy> = {}): AuthorialChapterPolicy {
  return {
    chapter: 2,
    chapter_role: "quiet",
    closure_level: "none",
    linger_budget: 0.2,
    focus_count: 1,
    required_change: null,
    must_not: [],
    ending_action: null,
    scope: "chapter",
    source: "author",
    status: "confirmed",
    confidence: 1,
    expires_when: null,
    evidence: [],
    updated_at: "2026-12-27T12:00:00+00:00",
    decided_at: "2026-12-27T12:00:00+00:00",
    decided_by: "author",
    ...over,
  };
}

function snapshot(
  entries: AuthorialEntry[] = [entry()],
  chapterPolicies: Record<string, AuthorialChapterPolicy> = {},
  revision = 3,
): AuthorialContractResponse {
  const count = (status: AuthorialEntryStatus) => entries.filter(e => e.status === status).length;
  return {
    schema_version: 1,
    project_id: 7,
    revision,
    updated_at: "2026-12-27T12:00:00+00:00",
    updated_by: "author",
    entries,
    chapter_policies: chapterPolicies,
    effective: {
      chapter: 1,
      source: "confirmed_only",
      scene_priority: null,
      obsession: entries.filter(e => e.status === "confirmed" || e.status === "pinned").map(e => e.text),
      pov_attention: { notices: [], ignores: [], misreads: [] },
      silence: [],
      underwrite: [],
      chapter_role: "normal",
      closure_level: "medium",
      linger_budget: 0.3,
      focus_count: 1,
      required_change: null,
      chapter_policy_source: "default",
    },
    counts: {
      entries: entries.length,
      proposed: count("proposed"),
      confirmed: count("confirmed"),
      pinned: count("pinned"),
      retired: count("retired"),
      chapter_policies: Object.keys(chapterPolicies).length,
    },
    meta: META,
  };
}

async function mountPanel(initialChapter = 2) {
  const wrapper = mount(AuthorialContractPanel, {
    props: { projectId: 7, initialChapter },
  });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getAuthorialContract.mockResolvedValue(snapshot());
});

describe("AuthorialContractPanel（项目设置 · 作者性合约）", () => {
  it("显示 Agent 提议来源、待确认状态、置信度、作用域与证据，且不冒充作者确认", async () => {
    const wrapper = await mountPanel();
    expect(apiMock.getAuthorialContract).toHaveBeenCalledWith(7, 2);
    const root = wrapper.get('[data-testid="authorial-contract"]');
    const text = root.text();
    expect(text).toContain("作者性合约");
    expect(text).toContain("Agent 只能提议");
    expect(text).toContain("硬事实与安全约束优先");
    const card = wrapper.get('[data-testid="authorial-entry-ae_agent1"]');
    expect(card.attributes("data-source")).toBe("agent");
    expect(card.attributes("data-status")).toBe("proposed");
    expect(card.get('[data-testid="entry-source"]').text()).toBe("Agent 提议");
    expect(card.get('[data-testid="entry-status"]').text()).toBe("待作者确认");
    expect(card.get('[data-testid="entry-confidence"]').text()).toBe("置信度 82%");
    expect(card.text()).toContain("雨夜里修坏掉的收音机");
    expect(card.text()).toContain("全书");
    expect(card.get('[data-testid="entry-evidence"]').text()).toContain("第2章：他把耳朵贴在收音机壳上");
    // 只有作者能点的操作按钮：待确认 → 确认 / 置顶 / 停用
    expect(card.find('[data-testid="entry-confirm"]').exists()).toBe(true);
    expect(card.find('[data-testid="entry-pin"]').exists()).toBe(true);
    expect(card.find('[data-testid="entry-retire"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="authorial-summary"]').text()).toContain("1 条待确认");
    wrapper.unmount();
  });

  it("作者确认/置顶/停用/恢复逐次带 expected_revision，并保留 Agent 来源", async () => {
    let current = entry();
    let revision = 3;
    apiMock.decideAuthorialEntry.mockImplementation(
      async (_projectId: number, _entryId: string, body: { action: string; expected_revision: number }) => {
        if (body.action === "confirm") {
          current = {
            ...current,
            status: "confirmed",
            decided_by: "author",
            decided_at: "2026-12-27T12:05:00+00:00",
            source: "agent",
          };
        } else if (body.action === "pin") {
          current = { ...current, status: "pinned", decided_by: "author", source: "agent" };
        } else if (body.action === "retire") {
          current = { ...current, status: "retired", decided_by: "author", source: "agent" };
        }
        revision += 1;
        return snapshot([current], {}, revision);
      },
    );
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="entry-confirm"]').trigger("click");
    await flushPromises();
    expect(apiMock.decideAuthorialEntry).toHaveBeenNthCalledWith(1, 7, "ae_agent1", {
      action: "confirm", expected_revision: 3,
    });
    let card = wrapper.get('[data-testid="authorial-entry-ae_agent1"]');
    expect(card.attributes("data-status")).toBe("confirmed");
    expect(card.get('[data-testid="entry-source"]').text()).toBe("Agent 提议");
    expect(card.get('[data-testid="entry-status"]').text()).toBe("作者已确认");
    expect(wrapper.get('[data-testid="authorial-notice"]').text()).toContain("来源仍保留为 Agent");

    await card.get('[data-testid="entry-pin"]').trigger("click");
    await flushPromises();
    expect(apiMock.decideAuthorialEntry).toHaveBeenNthCalledWith(2, 7, "ae_agent1", {
      action: "pin", expected_revision: 4,
    });
    card = wrapper.get('[data-testid="authorial-entry-ae_agent1"]');
    expect(card.get('[data-testid="entry-status"]').text()).toBe("作者已置顶");
    expect(card.get('[data-testid="entry-pin"]').text()).toBe("取消置顶");

    await card.get('[data-testid="entry-retire"]').trigger("click");
    await flushPromises();
    expect(apiMock.decideAuthorialEntry).toHaveBeenNthCalledWith(3, 7, "ae_agent1", {
      action: "retire", expected_revision: 5,
    });
    card = wrapper.get('[data-testid="authorial-entry-ae_agent1"]');
    expect(card.get('[data-testid="entry-status"]').text()).toBe("已停用");
    expect(card.find('[data-testid="entry-confirm"]').exists()).toBe(false);
    expect(card.find('[data-testid="entry-restore"]').exists()).toBe(true);

    await card.get('[data-testid="entry-restore"]').trigger("click");
    await flushPromises();
    expect(apiMock.decideAuthorialEntry).toHaveBeenNthCalledWith(4, 7, "ae_agent1", {
      action: "confirm", expected_revision: 6,
    });
    card = wrapper.get('[data-testid="authorial-entry-ae_agent1"]');
    expect(card.get('[data-testid="entry-status"]').text()).toBe("作者已确认");
    expect(card.get('[data-testid="entry-source"]').text()).toBe("Agent 提议");
    wrapper.unmount();
  });

  it("作者新增条目：填类型/内容/作用域/依据后提交，并校验非全书作用域引用", async () => {
    apiMock.createAuthorialEntry.mockResolvedValue(
      snapshot([
        entry({
          id: "ae_author1", source: "author", status: "confirmed", kind: "scene_priority",
          text: "雨夜修收音机的瞬间", scope: "chapter", scope_ref: "3",
          confidence: 1, evidence: ["作者原话：这碟醋"], decided_by: "author",
          decided_at: "2026-12-27T12:10:00+00:00",
        }),
        entry(),
      ], {}, 4),
    );
    const wrapper = await mountPanel(1);
    const kind = wrapper.get('[data-testid="authorial-draft-kind"]');
    await kind.setValue("scene_priority");
    await wrapper.get('[data-testid="authorial-draft-text"]').setValue("雨夜修收音机的瞬间");
    await wrapper.get('[data-testid="authorial-draft-scope"]').setValue("chapter");
    await flushPromises();
    // 缺 scope_ref：前端先拦截，不请求
    await wrapper.get('[data-testid="authorial-add-submit"]').trigger("click");
    await flushPromises();
    expect(apiMock.createAuthorialEntry).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="authorial-error"]').text()).toContain("非全书作用域需要填写作用域引用");

    await wrapper.get('[data-testid="authorial-draft-scope-ref"]').setValue("3");
    await wrapper.get('[data-testid="authorial-draft-evidence"]').setValue("作者原话：这碟醋");
    await wrapper.get('[data-testid="authorial-add-submit"]').trigger("click");
    await flushPromises();
    expect(apiMock.createAuthorialEntry).toHaveBeenCalledWith(7, {
      kind: "scene_priority",
      text: "雨夜修收音机的瞬间",
      scope: "chapter",
      scope_ref: "3",
      expires_when: null,
      evidence: ["作者原话：这碟醋"],
      pinned: false,
      expected_revision: 3,
    });
    const added = wrapper.get('[data-testid="authorial-entry-ae_author1"]');
    expect(added.get('[data-testid="entry-source"]').text()).toBe("作者");
    expect(added.get('[data-testid="entry-status"]').text()).toBe("作者已确认");
    expect(added.text()).toContain("单章 · 第 3 章");
    expect(added.text()).toContain("置信度 100%");
    expect(wrapper.get('[data-testid="authorial-notice"]').text()).toContain("已新增为作者确认条目");
    expect(wrapper.get('[data-testid="authorial-summary"]').text()).toContain("1 条待确认 · 1 条已确认/置顶");
    wrapper.unmount();
  });

  it("章节策略按章载入/切换默认值，保存时按当前章与当前 revision 发送", async () => {
    const saved = policy({
      chapter: 2,
      required_change: "老周把信放到桌上",
      must_not: ["不得让老周说出“我原谅你”", "不得新增第二个知情者"],
      ending_action: "老周把修好的收音机放在石阶上",
    });
    apiMock.getAuthorialContract.mockResolvedValue(snapshot([entry()], { "2": saved }, 5));
    apiMock.saveAuthorialChapterPolicy.mockImplementation(
      async (_pid: number, chapter: number, body: AuthorialChapterPolicyRequest) =>
        snapshot([entry()], {
          "2": saved,
          [String(chapter)]: policy({
            chapter,
            chapter_role: body.chapter_role,
            closure_level: body.closure_level,
            linger_budget: body.linger_budget,
            focus_count: body.focus_count,
            required_change: body.required_change ?? null,
            must_not: body.must_not ?? [],
            ending_action: body.ending_action ?? null,
            expires_when: body.expires_when,
          }),
        }, 6),
    );
    const wrapper = await mountPanel(2);
    expect((wrapper.get('[data-testid="authorial-policy-chapter"]').element as HTMLInputElement).value).toBe("2");
    expect((wrapper.get('[data-testid="authorial-policy-role"]').element as HTMLSelectElement).value).toBe("quiet");
    expect((wrapper.get('[data-testid="authorial-policy-closure"]').element as HTMLSelectElement).value).toBe("none");
    expect((wrapper.get('[data-testid="authorial-policy-linger"]').element as HTMLInputElement).value).toBe("0.2");
    expect((wrapper.get('[data-testid="authorial-policy-required-change"]').element as HTMLInputElement).value)
      .toBe("老周把信放到桌上");
    expect((wrapper.get('[data-testid="authorial-policy-must-not"]').element as HTMLTextAreaElement).value)
      .toBe("不得让老周说出“我原谅你”\n不得新增第二个知情者");
    expect((wrapper.get('[data-testid="authorial-policy-ending-action"]').element as HTMLInputElement).value)
      .toBe("老周把修好的收音机放在石阶上");
    expect(wrapper.get('[data-testid="authorial-policy"]').text()).toContain("已由作者设置");

    // 切到未设置的第 3 章 → 回到默认 normal/medium/0.3/1
    const chapterInput = wrapper.get('[data-testid="authorial-policy-chapter"]');
    await chapterInput.setValue("3");
    await flushPromises();
    expect((wrapper.get('[data-testid="authorial-policy-role"]').element as HTMLSelectElement).value).toBe("normal");
    expect((wrapper.get('[data-testid="authorial-policy-closure"]').element as HTMLSelectElement).value).toBe("medium");
    expect((wrapper.get('[data-testid="authorial-policy-linger"]').element as HTMLInputElement).value).toBe("0.3");
    expect((wrapper.get('[data-testid="authorial-policy-required-change"]').element as HTMLInputElement).value)
      .toBe("");
    expect((wrapper.get('[data-testid="authorial-policy-must-not"]').element as HTMLTextAreaElement).value).toBe("");
    expect((wrapper.get('[data-testid="authorial-policy-ending-action"]').element as HTMLInputElement).value).toBe("");
    expect(wrapper.get('[data-testid="authorial-policy"]').text()).toContain("尚未设置");

    // 选高潮 → 自动套用建议值（high / 0.7 / 2），但焦点数/收束仍可改
    await wrapper.get('[data-testid="authorial-policy-role"]').setValue("climax");
    await wrapper.get('[data-testid="authorial-policy-role"]').trigger("change");
    await flushPromises();
    expect((wrapper.get('[data-testid="authorial-policy-closure"]').element as HTMLSelectElement).value).toBe("high");
    expect((wrapper.get('[data-testid="authorial-policy-linger"]').element as HTMLInputElement).value).toBe("0.7");
    expect((wrapper.get('[data-testid="authorial-policy-focus"]').element as HTMLSelectElement).value).toBe("2");

    // 作者手动改成弱收束/0.45/1，再保存
    await wrapper.get('[data-testid="authorial-policy-closure"]').setValue("low");
    await wrapper.get('[data-testid="authorial-policy-linger"]').setValue("0.45");
    await wrapper.get('[data-testid="authorial-policy-focus"]').setValue(1);
    await wrapper.get('[data-testid="authorial-policy-required-change"]').setValue("老周拆开信并承认那晚没拦姐姐");
    // 空行剔除、重复行去重，仍按原顺序提交
    await wrapper.get('[data-testid="authorial-policy-must-not"]').setValue(
      "不得让老周说出“我原谅你”\n\n不得让阿宁替老周道歉\n不得让老周说出“我原谅你”\n",
    );
    await wrapper.get('[data-testid="authorial-policy-ending-action"]')
      .setValue("老周把修好的收音机放在渡口石阶上，转身离开");
    await wrapper.get('[data-testid="authorial-policy-save"]').trigger("click");
    await flushPromises();
    expect(apiMock.saveAuthorialChapterPolicy).toHaveBeenCalledWith(7, 3, {
      chapter_role: "climax",
      closure_level: "low",
      linger_budget: 0.45,
      focus_count: 1,
      required_change: "老周拆开信并承认那晚没拦姐姐",
      must_not: ["不得让老周说出“我原谅你”", "不得让阿宁替老周道歉"],
      ending_action: "老周把修好的收音机放在渡口石阶上，转身离开",
      expires_when: null,
      expected_revision: 5,
    });
    expect(wrapper.get('[data-testid="authorial-notice"]').text()).toContain("第 3 章策略已保存");
    expect(wrapper.get('[data-testid="authorial-policy"]').text()).toContain("已由作者设置");
    wrapper.unmount();
  });

  it("must_not 超过 8 条或单条超过 240 字时给出中文错误并阻止保存；ending_action 同样限长", async () => {
    const wrapper = await mountPanel(2);
    const mustNot = wrapper.get('[data-testid="authorial-policy-must-not"]');
    const ending = wrapper.get('[data-testid="authorial-policy-ending-action"]');

    await mustNot.setValue(Array.from({ length: 9 }, (_, index) => `负向约束 ${index + 1}`).join("\n"));
    await wrapper.get('[data-testid="authorial-policy-save"]').trigger("click");
    await flushPromises();
    expect(apiMock.saveAuthorialChapterPolicy).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="authorial-error"]').text()).toContain("最多 8 条");

    await mustNot.setValue("长".repeat(241));
    await wrapper.get('[data-testid="authorial-policy-save"]').trigger("click");
    await flushPromises();
    expect(apiMock.saveAuthorialChapterPolicy).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="authorial-error"]').text()).toContain("超过 240 字");

    await mustNot.setValue("不得让老周说出原谅");
    await ending.setValue("动".repeat(241));
    await wrapper.get('[data-testid="authorial-policy-save"]').trigger("click");
    await flushPromises();
    expect(apiMock.saveAuthorialChapterPolicy).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="authorial-error"]').text()).toContain("ending_action 不能超过 240 字");

    // 合法输入（8 条边界 + 240 字边界）可以通过；ending_action 可选，留空传 null
    await mustNot.setValue(Array.from({ length: 8 }, (_, index) => `第 ${index + 1} 条`).join("\n"));
    await ending.setValue("");
    apiMock.saveAuthorialChapterPolicy.mockResolvedValue(snapshot([entry()], {}, 4));
    await wrapper.get('[data-testid="authorial-policy-save"]').trigger("click");
    await flushPromises();
    expect(apiMock.saveAuthorialChapterPolicy).toHaveBeenCalledTimes(1);
    expect(apiMock.saveAuthorialChapterPolicy).toHaveBeenCalledWith(7, 2, expect.objectContaining({
      must_not: Array.from({ length: 8 }, (_, index) => `第 ${index + 1} 条`),
      ending_action: null,
    }));
    wrapper.unmount();
  });

  it("旧数据缺少 must_not / ending_action 时按空值载入", async () => {
    const legacy = {
      chapter: 2,
      chapter_role: "quiet",
      closure_level: "none",
      linger_budget: 0.2,
      focus_count: 1,
      required_change: null,
      scope: "chapter",
      source: "author",
      status: "confirmed",
      confidence: 1,
      expires_when: null,
      evidence: [],
      updated_at: "2026-12-27T12:00:00+00:00",
      decided_at: "2026-12-27T12:00:00+00:00",
      decided_by: "author",
    } as unknown as AuthorialChapterPolicy;
    apiMock.getAuthorialContract.mockResolvedValue(snapshot([entry()], { "2": legacy }, 5));
    const wrapper = await mountPanel(2);
    expect((wrapper.get('[data-testid="authorial-policy-must-not"]').element as HTMLTextAreaElement).value).toBe("");
    expect((wrapper.get('[data-testid="authorial-policy-ending-action"]').element as HTMLInputElement).value).toBe("");
    wrapper.unmount();
  });

  it("新增 pov_misread 需同时填写视角人物/误读对象/可见行动，并展示结构化误读", async () => {
    const structured = entry({
      id: "ae_author_misread", source: "author", status: "confirmed", kind: "pov_misread",
      text: "把阿宁的沉默误认为责怪",
      pov_character: "老周", misread_target: "阿宁的沉默与避开不谈",
      misread_action: "他故意背过身去收网，把茶杯推远",
      confidence: 1, evidence: [], decided_by: "author",
    });
    apiMock.createAuthorialEntry.mockResolvedValue(snapshot([structured, entry()], {}, 4));
    const wrapper = await mountPanel(1);
    await wrapper.get('[data-testid="authorial-draft-kind"]').setValue("pov_misread");
    await flushPromises();
    await wrapper.get('[data-testid="authorial-draft-text"]').setValue("把阿宁的沉默误认为责怪");
    // 只填一部分 → 前端拦截，不请求
    await wrapper.get('[data-testid="authorial-draft-pov-character"]').setValue("老周");
    await wrapper.get('[data-testid="authorial-draft-misread-target"]').setValue("阿宁的沉默与避开不谈");
    await wrapper.get('[data-testid="authorial-add-submit"]').trigger("click");
    await flushPromises();
    expect(apiMock.createAuthorialEntry).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="authorial-error"]').text()).toContain("需要同时填写");

    await wrapper.get('[data-testid="authorial-draft-misread-action"]')
      .setValue("他故意背过身去收网，把茶杯推远");
    await wrapper.get('[data-testid="authorial-add-submit"]').trigger("click");
    await flushPromises();
    expect(apiMock.createAuthorialEntry).toHaveBeenCalledWith(7, {
      kind: "pov_misread",
      text: "把阿宁的沉默误认为责怪",
      scope: "book",
      scope_ref: null,
      expires_when: null,
      evidence: [],
      pinned: false,
      expected_revision: 3,
      pov_character: "老周",
      misread_target: "阿宁的沉默与避开不谈",
      misread_action: "他故意背过身去收网，把茶杯推远",
    });
    const card = wrapper.get('[data-testid="authorial-entry-ae_author_misread"]');
    expect(card.get('[data-testid="entry-pov-structured"]').text()).toContain("视角人物：老周");
    expect(card.get('[data-testid="entry-pov-structured"]').text()).toContain("误读对象：阿宁的沉默与避开不谈");
    expect(card.get('[data-testid="entry-pov-structured"]').text()).toContain("可见行动：他故意背过身去收网");
    wrapper.unmount();
  });

  it("旧后端 404 时显示温和降级；网络错误可重试恢复", async () => {
    apiMock.getAuthorialContract.mockRejectedValueOnce(Object.assign(new Error("Not Found"), { status: 404 }));
    const first = await mountPanel();
    expect(first.get('[data-testid="authorial-unavailable"]').text()).toContain("当前后端未提供作者性合约");
    expect(first.find('[role="alert"]').exists()).toBe(false);
    first.unmount();

    vi.clearAllMocks();
    apiMock.getAuthorialContract
      .mockRejectedValueOnce(new Error("Failed to fetch"))
      .mockResolvedValueOnce(snapshot());
    const second = await mountPanel();
    expect(second.find('[role="alert"]').text()).toContain("读取作者性合约失败");
    expect(second.text()).toContain("重试");
    await second.get('[role="alert"] button').trigger("click");
    await flushPromises();
    expect(second.find('[data-testid="authorial-entry-ae_agent1"]').exists()).toBe(true);
    expect(second.find('[role="alert"]').exists()).toBe(false);
    second.unmount();
  });
});
