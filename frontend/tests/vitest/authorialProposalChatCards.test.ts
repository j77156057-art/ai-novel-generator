import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import AuthorialProposalChatCards from "@/components/AuthorialProposalChatCards.vue";
import type { AuthorialContractResponse, AuthorialEntry } from "@/api/types";

const apiMock = vi.hoisted(() => ({
  getAuthorialContract: vi.fn(),
  decideAuthorialEntry: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
  blockedDetailText: () => "",
}));

function entry(over: Partial<AuthorialEntry> = {}): AuthorialEntry {
  return {
    id: "ae_chat1",
    kind: "silence",
    text: "不解释两人真正的感情，让动作停在凉茶上",
    source: "agent",
    status: "proposed",
    scope: "book",
    scope_ref: null,
    confidence: 0.82,
    expires_when: null,
    evidence: ["第2章：她把凉透的茶推过去，谁都没提那封信"],
    created_at: "2026-12-27T12:00:00+00:00",
    updated_at: "2026-12-27T12:00:00+00:00",
    decided_at: null,
    decided_by: null,
    ...over,
  };
}

function snapshot(entries: AuthorialEntry[], revision = 1): AuthorialContractResponse {
  return {
    schema_version: 1,
    project_id: 7,
    revision,
    updated_at: null,
    updated_by: "agent",
    entries,
    chapter_policies: {},
    effective: {
      chapter: 1, source: "confirmed_only", scene_priority: null, obsession: [],
      pov_attention: { notices: [], ignores: [], misreads: [] },
      silence: [], underwrite: [], chapter_role: "normal", closure_level: "medium",
      linger_budget: 0.3, focus_count: 1, chapter_policy_source: "default",
    },
    counts: {
      entries: entries.length,
      proposed: entries.filter(e => e.status === "proposed").length,
      confirmed: entries.filter(e => e.status === "confirmed").length,
      pinned: entries.filter(e => e.status === "pinned").length,
      retired: entries.filter(e => e.status === "retired").length,
      chapter_policies: 0,
    },
    meta: {
      schema_version: 1, kinds: [], scopes: [], statuses: [], sources: [],
      chapter_roles: [], closure_levels: [],
      limits: { max_entries: 80, max_active: 50, max_proposed: 20, max_evidence: 5, text_max_chars: 240 },
    },
  };
}

function toolResults(added: Partial<AuthorialEntry>[] = [{}]) {
  return {
    "propose_authorial_contract:1": {
      ok: true,
      revision: 1,
      added: added.map(item => entry(item)),
      skipped: [],
      pending_count: added.length,
      note: "已保存为 Agent 提议（status=proposed），尚未生效。",
    },
  };
}

async function mountCards(results: Record<string, unknown> = toolResults()) {
  const wrapper = mount(AuthorialProposalChatCards, {
    props: { projectId: 7, toolResults: results },
  });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getAuthorialContract.mockResolvedValue(snapshot([entry()], 1));
});

describe("AuthorialProposalChatCards（助手对话内作者确认）", () => {
  it("在对话流里展示 Agent 提议、证据、置信度；作者点确认后调用作者接口并保留 Agent 来源", async () => {
    const confirmed = entry({
      status: "confirmed", source: "agent", decided_by: "author",
      decided_at: "2026-12-27T12:05:00+00:00",
    });
    apiMock.decideAuthorialEntry.mockResolvedValue(snapshot([confirmed], 2));
    const wrapper = await mountCards();
    // 挂载时同步了一次状态（DOM 文件已带 confirmed）；随后刷新为确认结果
    expect(apiMock.getAuthorialContract).toHaveBeenCalledWith(7, 1);
    const root = wrapper.get('[data-testid="authorial-chat-cards"]');
    expect(root.text()).toContain("作者性提议");
    expect(root.text()).toContain("1 条待你确认");
    const item = wrapper.get('[data-testid="authorial-chat-item-ae_chat1"]');
    expect(item.attributes("data-status")).toBe("proposed");
    expect(item.text()).toContain("Agent 提议");
    expect(item.text()).toContain("待作者确认");
    expect(item.text()).toContain("不解释的内容");
    expect(item.text()).toContain("不解释两人真正的感情，让动作停在凉茶上");
    expect(item.text()).toContain("置信度 82%");
    expect(item.get('[data-testid="authorial-chat-evidence"]').text())
      .toContain("第2章：她把凉透的茶推过去，谁都没提那封信");
    const confirm = item.get('[data-testid="authorial-chat-confirm"]');
    expect(confirm.text()).toBe("确认并启用");

    await confirm.trigger("click");
    await flushPromises();
    expect(apiMock.getAuthorialContract).toHaveBeenCalledTimes(2);
    expect(apiMock.decideAuthorialEntry).toHaveBeenCalledWith(7, "ae_chat1", {
      action: "confirm", expected_revision: 1,
    });
    const after = wrapper.get('[data-testid="authorial-chat-item-ae_chat1"]');
    expect(after.attributes("data-status")).toBe("confirmed");
    expect(after.text()).toContain("作者已确认");
    // 确认后来源仍然是 Agent 提议，不是作者新建
    expect(after.text()).toContain("Agent 提议");
    expect(after.find('[data-testid="authorial-chat-confirm"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="authorial-chat-notice"]').text()).toContain("来源仍保留为 Agent 提议");
    expect(wrapper.get('[data-testid="authorial-chat-pending"]').text()).toContain("0 条待你确认");
    wrapper.unmount();
  });

  it("重新挂载/历史记录中已确认的提议不再显示确认按钮（状态从合约同步）", async () => {
    apiMock.getAuthorialContract.mockResolvedValue(
      snapshot([entry({ status: "confirmed", decided_by: "author" })], 2),
    );
    const wrapper = await mountCards();
    const item = wrapper.get('[data-testid="authorial-chat-item-ae_chat1"]');
    expect(item.attributes("data-status")).toBe("confirmed");
    expect(item.text()).toContain("作者已确认");
    expect(item.text()).toContain("已由作者确认");
    expect(item.find('[data-testid="authorial-chat-confirm"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="authorial-chat-pending"]').text()).toContain("0 条待你确认");
    wrapper.unmount();
  });

  it("确认接口失败时展示错误且不把提议误标为已确认", async () => {
    apiMock.decideAuthorialEntry.mockRejectedValue(new Error("作者性合约已被更新，请刷新后再试"));
    const wrapper = await mountCards();
    await wrapper.get('[data-testid="authorial-chat-confirm"]').trigger("click");
    await flushPromises();
    expect(apiMock.decideAuthorialEntry).toHaveBeenCalledTimes(1);
    const err = wrapper.get('[data-testid="authorial-chat-error"]');
    expect(err.text()).toContain("确认失败");
    expect(err.text()).toContain("请刷新后再试");
    const item = wrapper.get('[data-testid="authorial-chat-item-ae_chat1"]');
    expect(item.attributes("data-status")).toBe("proposed");
    expect(item.find('[data-testid="authorial-chat-confirm"]').exists()).toBe(true);
    wrapper.unmount();
  });

  it("没有作者性提议工具结果时完全不渲染（不影响普通对话）", async () => {
    const wrapper = await mountCards({ "search_novel_chunks": { hits: [] } });
    expect(wrapper.find('[data-testid="authorial-chat-cards"]').exists()).toBe(false);
    expect(apiMock.getAuthorialContract).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
