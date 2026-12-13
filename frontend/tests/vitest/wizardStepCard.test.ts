import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import WizardStepCard from "@/components/WizardStepCard.vue";
import type { WizardQuestion } from "@/api/types";

/** 确认页是最容易把用户卡住的一步：这里必须能主动退出。 */
function confirmQuestion(): WizardQuestion {
  return {
    step: "confirm",
    title: "确认一下，准备开写",
    why: "",
    progress: { index: 8, total: 8 },
    can_back: true,
    can_skip: false,
    card: {
      type: "confirm",
      field: "confirm",
      action_label: "确认开始",
      summary: [{ step: "genre", label: "题材", value: "言情" }],
    },
  };
}

describe("WizardStepCard · 退出引导", () => {
  it("底部提供退出入口并向上抛出 cancel", async () => {
    const wrapper = mount(WizardStepCard, { props: { question: confirmQuestion() } });
    const exit = wrapper.findAll("button").find((b) => b.text() === "退出引导");
    expect(exit).toBeTruthy();
    await exit!.trigger("click");
    expect(wrapper.emitted("cancel")).toHaveLength(1);
  });

  it("已退出时收起操作区，只留一句说明", () => {
    const wrapper = mount(WizardStepCard, {
      props: { question: confirmQuestion(), cancelled: true },
    });
    expect(wrapper.text()).toContain("已退出引导");
    expect(wrapper.text()).not.toContain("确认开始");
    expect(wrapper.text()).not.toContain("上一步");
    expect(wrapper.find(".wz-foot").exists()).toBe(false);
  });
});
