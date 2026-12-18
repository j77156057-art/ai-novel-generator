import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import LiteraryReading from "@/components/LiteraryReading.vue";

const reading = {
  axis: "留白", verdict: "调整" as const, paragraphs: [2], quotes: ["她把票留在窗台上。"],
  effect: "读者已经看懂她的选择。", edit: "省去下一句的解释。",
};

describe("文学细读", () => {
  it("保留引文、段号和只讨论的边界", async () => {
    const wrapper = mount(LiteraryReading, { props: {
      segment: 9, report: { status: "partial", readings: [reading] },
    } });
    expect(wrapper.text()).toContain("仅展示已核实引文");
    await wrapper.get("button").trigger("click");
    const message = String(wrapper.emitted("discuss")![0][0]);
    expect(message).toContain("第 9 段");
    expect(message).toContain("自然段 2「她把票留在窗台上。」");
    expect(message).toContain("先别改正文");
  });
  it("正文改动后不展示旧判断", () => {
    const wrapper = mount(LiteraryReading, { props: {
      segment: 9, report: { status: "stale", readings: [reading] },
    } });
    expect(wrapper.text()).toContain("旧批注已隐藏");
    expect(wrapper.find("button").exists()).toBe(false);
    expect(wrapper.text()).not.toContain(reading.effect);
  });
});
