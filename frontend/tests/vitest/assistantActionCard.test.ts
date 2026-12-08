import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import AssistantActionCard from "@/components/AssistantActionCard.vue";
import type { AssistantPendingAction } from "@/api/types";

function card(action: AssistantPendingAction) {
  return {
    key: "c1",
    action,
    state: "pending" as const,
    rows: [],
    notice: "",
    result: null,
    trace: [],
  };
}

function ingestAction(detail: Record<string, unknown>): AssistantPendingAction {
  return {
    kind: "ingest_attachment",
    title: "清洗并投放附件：参考书.txt",
    detail,
    endpoint: "/api/assistant/attachments/ingest",
    method: "POST",
    body: { project_id: 1, attachment_id: "a" },
  };
}

const baseProps = {
  elapsed: "0 秒",
  approving: false,
  primaryLabel: "确认执行",
  proposalId: null,
  isOpen: () => false,
};

describe("AssistantActionCard · 附件投放", () => {
  it("检出混书时渲染体检块与剔除勾选框", () => {
    const wrapper = mount(AssistantActionCard, {
      props: {
        ...baseProps,
        card: card(
          ingestAction({
            filename: "参考书.txt",
            foreign_blocks: {
              detected: true,
              block_count: 2,
              chars: 3000,
              ratio: 0.12,
              blocks: [
                {
                  start: 0,
                  end: 100,
                  chars: 3000,
                  ratio: 0.12,
                  chapter_count: 2,
                  chapter_titles: ["第一章", "第二章"],
                  terms: ["唐三", "美公子"],
                  sample: "斗罗大陆之上……",
                },
              ],
            },
          }),
        ),
      },
    });
    expect(wrapper.text()).toContain("混进了别的书");
    expect(wrapper.text()).toContain("唐三");
    // 只报不删是默认：勾选框存在且未勾选
    const checkbox = wrapper.find('input[type="checkbox"]');
    expect(checkbox.exists()).toBe(true);
    expect((checkbox.element as HTMLInputElement).checked).toBe(false);
  });

  it("没检出混书时不出现体检块（不制造噪音）", () => {
    const wrapper = mount(AssistantActionCard, {
      props: {
        ...baseProps,
        card: card(
          ingestAction({
            filename: "参考书.txt",
            foreign_blocks: { detected: false, block_count: 0, chars: 0, ratio: 0 },
          }),
        ),
      },
    });
    expect(wrapper.text()).not.toContain("混进了别的书");
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false);
  });

  it("勾选剔除时向父组件抛出事件", async () => {
    const wrapper = mount(AssistantActionCard, {
      props: {
        ...baseProps,
        card: card(
          ingestAction({
            foreign_blocks: {
              detected: true,
              block_count: 1,
              chars: 100,
              ratio: 0.01,
              blocks: [],
            },
          }),
        ),
      },
    });
    await wrapper.find('input[type="checkbox"]').setValue(true);
    expect(wrapper.emitted("drop-foreign-blocks")?.[0]).toEqual([true]);
  });

  it("非投放卡片不渲染体检块（即使 detail 里带了同名字段）", () => {
    const wrapper = mount(AssistantActionCard, {
      props: {
        ...baseProps,
        card: card({
          kind: "proposal",
          title: "改一段正文",
          detail: {
            foreign_blocks: { detected: true, block_count: 1, chars: 10, ratio: 0.1 },
          },
          endpoint: "/api/assistant/proposals",
          method: "POST",
          body: {},
        }),
      },
    });
    expect(wrapper.text()).not.toContain("混进了别的书");
  });
});
