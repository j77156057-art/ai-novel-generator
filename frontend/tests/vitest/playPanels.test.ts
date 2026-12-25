import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import StatPanel from "@/components/play/StatPanel.vue";
import ItemGrid from "@/components/play/ItemGrid.vue";
import PlaceMap from "@/components/play/PlaceMap.vue";
import type { WorldPlaces } from "@/api/theatre";

function places(): WorldPlaces {
  return {
    current: "北港",
    adjacency: "declared",
    spent: 0,
    budget: null,
    origin: "B16",
    moves: [],
    nodes: {
      北港: { location: "北港", time: "黄昏", atmosphere: "", senses: "",
        card_id: null, neighbors: ["码头"], origin: "declared" },
      码头: { location: "码头", time: "黄昏", atmosphere: "", senses: "",
        card_id: null, neighbors: ["北港"], origin: "declared" },
      灯塔: { location: "灯塔", time: "夜", atmosphere: "", senses: "",
        card_id: null, neighbors: [], origin: "declared" },
    },
  };
}

describe("StatPanel（VC1）", () => {
  it("渲染 ≥2 条属性条，数值等于传入值（不是前端算的）", () => {
    const wrapper = mount(StatPanel, {
      props: {
        character: "秋",
        attributes: { 体魄: 14, 机敏: 9 },
        skills: { 潜行: 3 },
      },
    });
    const values = wrapper.findAll('[data-testid="stat-value"]').map((node) => node.text());
    expect(values).toEqual(["14", "9"]);
    expect(wrapper.findAll('[data-testid="stat-row"]').length).toBeGreaterThanOrEqual(2);
    expect(wrapper.text()).toContain("秋");
  });

  it("unlocked=false 时灰显", () => {
    const wrapper = mount(StatPanel, {
      props: { character: "宋", attributes: { 体魄: 10 }, skills: {}, unlocked: false },
    });
    expect(wrapper.find('[data-testid="stat-panel"]').classes()).toContain("is-locked");
    expect(wrapper.text()).toContain("未解锁");
  });
});

describe("ItemGrid（UC2）", () => {
  it("数量、数量未跟踪与已用尽三种态", () => {
    const wrapper = mount(ItemGrid, {
      props: {
        items: [
          { name: "旧船票", qty: 2, unit: "张" },
          { name: "铜钱", qty: null, unit: "枚", mixed: true },
          { name: "灯油", qty: 0, unit: "罐", depleted: true },
        ],
      },
    });
    const qty = wrapper.findAll('[data-testid="item-qty"]').map((node) => node.text());
    expect(qty[0]).toContain("2 张");
    expect(qty[1]).toContain("数量未跟踪");
    expect(qty[2]).toContain("已用尽");
  });
});

describe("PlaceMap（VC2）", () => {
  it("nodes 全量渲染；不可达节点 disabled + is-locked", () => {
    const wrapper = mount(PlaceMap, {
      props: { places: places(), reachable: ["北港"] },
    });
    const nodes = wrapper.findAll(".node");
    expect(nodes).toHaveLength(3);
    const names = nodes.map((node) => node.attributes("data-name"));
    // 节点按名字排序（确定性遍历顺序，见 proceduralArt 的确定性约定）。
    expect(names).toEqual(["北港", "灯塔", "码头"]);
    const locked = wrapper.findAll(".node.is-locked");
    expect(locked).toHaveLength(2);
    for (const node of locked) {
      expect(node.attributes("disabled")).toBeDefined();
      expect(node.attributes("aria-disabled")).toBe("true");
    }
  });

  it("点被锁节点不发 go；点可达节点发 go", async () => {
    const wrapper = mount(PlaceMap, {
      props: { places: places(), reachable: ["码头"] },
    });
    const locked = wrapper.find('.node[data-name="灯塔"]');
    await locked.trigger("click");
    expect(wrapper.emitted("go")).toBeUndefined();
    const open = wrapper.find('.node[data-name="码头"]');
    await open.trigger("click");
    expect(wrapper.emitted("go")).toEqual([["码头"]]);
  });
});

describe("TheatreView 源码级（VC3 / VC5）", () => {
  const source = readFileSync(
    resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");

  it("VC3：检定结算的数字始终在 DOM 里（不是只做动画）", () => {
    expect(source).toContain('data-testid="check-result"');
    expect(source).toContain("{{last.check.roll}}");
    expect(source).toContain("{{last.check.difficulty}}");
  });

  it("VC5：静态流程条的四段字面量已不再出现", () => {
    for (const word of ["读取卡片", "推理行动", "裁决后果", "记账与续接"]) {
      expect(source).not.toContain(word);
    }
    expect(source).toContain("lastProgress");
  });
});
