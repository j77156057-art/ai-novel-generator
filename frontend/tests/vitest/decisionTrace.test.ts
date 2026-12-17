import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import DecisionTrace from "@/components/DecisionTrace.vue";
import type { DecisionChain } from "@/api/types";

const step = (chapter: number, state: string, quote: string) => ({
  chapter, state, quote, segment: chapter + 10, generation_id: chapter, start: 0, ref: String(chapter),
});
const chains: DecisionChain[] = [
  { owner: "叶岚", kind: "belief", steps: [step(2, "suspected", "叶岚以为相册被卖了。"), step(7, "cleared", "叶岚终于弄清了缘由。")] },
  { owner: "余舟", kind: "promise", steps: [step(5, "pending", "余舟答应自己付钱。")] },
];

describe("人物选择与后果", () => {
  it("shows only later dependencies, filters people and opens the right segment", async () => {
    const panel = mount(DecisionTrace, { props: { chains, locked: false } });
    expect(panel.get("p").text()).toContain("第7章");
    await panel.findAll("button.quote")[1].trigger("click");
    expect(panel.get("p").text()).toContain("没有更晚");
    await panel.findAll("button.btn")[1].trigger("click");
    expect(panel.emitted("open")).toEqual([[17]]);
    await panel.get("select[aria-label=筛选人物]").setValue("余舟");
    expect(panel.get("ol").text()).toContain("自己付钱");
    expect(panel.get("ol").text()).not.toContain("相册");
    await panel.setProps({ locked: true });
    expect(panel.get("button.btn").attributes("disabled")).toBeDefined();
  });
});
