import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import PackStageView from "@/views/PackStageView.vue";
import type {
  ModePackLogEvent, PackSessionView, PackSnapshot, PackSnapshotPanel,
} from "@/api/modePacks";

const apiMock = vi.hoisted(() => ({
  packPlaySession: vi.fn(),
  packPlayAction: vi.fn(),
  createPackPlaySession: vi.fn(),
}));
const routerPush = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(status: number, message: string, detail?: unknown) {
      super(message);
      this.status = status;
      this.detail = detail === undefined ? message : detail;
    }
  },
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7", sid: "3" }, path: "/projects/7/pack-play/3" }),
  useRouter: () => ({ push: routerPush }),
}));

function event(over: Partial<ModePackLogEvent> = {}): ModePackLogEvent {
  return {
    seq: 1, turn: 1, action_id: "meditate", action_label: "打坐吐纳",
    outcome_id: "steady", outcome_label: "周天运转", flavor: "灵气沿经脉缓缓游走。",
    text: "第 1 年 · 打坐吐纳 → 周天运转（修为 +12，寿元 -1 载）",
    changes: [
      { id: "cultivation", label: "修为", unit: "", before: 12, after: 24, delta: 12 },
      { id: "lifespan", label: "寿元", unit: "载", before: 80, after: 79, delta: -1 },
    ],
    ended: false, ending_id: null, ...over,
  };
}

function snapshot(over: Partial<PackSnapshot> = {}): PackSnapshot {
  return {
    pack_id: "xiuxian-sect-sim", pack_name: "修仙宗门模拟器",
    pack_glyph: "☯", pack_accent: "#166953", pack_revision: 1, pack_status: "enabled",
    session_id: 3, schema_version: "mode-pack.v1", mode: "numeric_sim",
    turn: 1, max_turns: 60, turn_label: "年", turns_left: 59,
    status: "active", ending: null,
    groups: [
      {
        id: "talent", label: "天赋根骨", description: "先天底子", base_count: 1, derived_count: 1,
        items: [
          { id: "spirit_root", label: "灵根", kind: "attribute", value: 62, value_text: "62", display: "bar", min: 1, max: 100, unit: "", ratio: 0.6162, labels: {}, description: "先天灵气亲和" },
          { id: "aptitude_score", label: "天资总评", kind: "derived", value: 58.4, value_text: "58.4 点", display: "number", min: 0, max: 100, unit: "点", ratio: null, labels: {}, description: "综合天赋" },
        ],
      },
      {
        id: "cultivation", label: "修行境界", description: "当下修为", base_count: 2, derived_count: 0,
        items: [
          { id: "realm", label: "境界", kind: "attribute", value: 1, value_text: "炼气", display: "badge", min: 1, max: 10, unit: "", ratio: null, labels: { "1": "炼气" }, description: "境界" },
          { id: "cultivation", label: "修为", kind: "attribute", value: 20, value_text: "20", display: "bar", min: 0, max: 100, unit: "", ratio: 0.2, labels: {}, description: "当前境界积累" },
        ],
      },
    ],
    actions: [
      { id: "meditate", label: "打坐吐纳", description: "稳定积累修为。", icon: "☯", category: "修行", available: true, reasons: [] },
      { id: "breakthrough", label: "冲击境界", description: "修为满 100 后冲关。", icon: "⚡", category: "修行", available: false, reasons: ["修为需积满 100 才能冲关"] },
    ],
    log: [],
    values: { spirit_root: 62, cultivation: 20, realm: 1 },
    base_attributes: { spirit_root: 62, cultivation: 20, realm: 1 },
    derived_values: { aptitude_score: 58.4 },
    writer_projection: {
      pack_id: "xiuxian-sect-sim", pack_name: "修仙宗门模拟器",
      text: "【文游状态投影 · 修仙宗门模拟器】\n进度：第 1 年 / 共 60 年（进行中）\n当前重点：境界 炼气；修为 20\n写作要求：只依据投影写叙事。",
      focus: [{ id: "realm", label: "境界", value_text: "炼气", value: 1 }, { id: "cultivation", label: "修为", value_text: "20", value: 20 }],
      turn: 1, max_turns: 60, turn_label: "年", status: "active", ending: null,
      recent_events: [], instruction: "只依据投影写叙事。",
    },
    pack: {
      id: "xiuxian-sect-sim", name: "修仙宗门模拟器",
      description: "从炼气到飞升的六十年修行。", glyph: "☯", accent: "#166953",
      turn: { label: "年", max_turns: 60 },
      writer_projection: { focus: ["realm", "cultivation"], max_events: 3, instruction: "只依据投影写叙事。" },
      endings: [
        { id: "ascend", title: "白日飞升", summary: "天门洞开。", when: "realm >= 10", tone: "good" },
        { id: "turn_limit", title: "道途未竟", summary: "六十年已过。", when: "turn >= 60", tone: "neutral" },
      ],
    },
    session_title: "我的修仙局",
    read_only: false,
    ...over,
  };
}

function view(over: Partial<PackSnapshot> = {}, overSession: Partial<PackSessionView["session"]> = {}): PackSessionView {
  const snap = snapshot(over);
  return {
    session: {
      id: 3, project_id: 7, pack_id: "xiuxian-sect-sim", pack_revision: 1,
      pack_name: "修仙宗门模拟器", pack_glyph: "☯", pack_accent: "#166953",
      title: "我的修仙局", status: snap.status, turn: snap.turn, max_turns: snap.max_turns,
      turn_label: snap.turn_label, ending: snap.ending, event_count: snap.log.length,
      created_at: "2026-12-27T02:00:00Z", updated_at: "2026-12-27T02:01:00Z",
      ...overSession,
    },
    snapshot: snap,
  };
}

function mountStage() {
  return mount(PackStageView, {
    global: { stubs: { ProjectNav: true, RouterLink: { template: "<a><slot /></a>" } } },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.packPlaySession.mockResolvedValue(view());
});

describe("模式包局舞台（通用数值模拟）", () => {
  it("按组渲染 30 类属性中的基础/派生值，不把未满足条件的动作当可点", async () => {
    const wrapper = mountStage();
    await flushPromises();
    expect(apiMock.packPlaySession).toHaveBeenCalledWith(7, 3);
    expect(wrapper.find(".stage-hero h1").text()).toBe("修仙宗门模拟器");
    expect(wrapper.text()).toContain("第 1 年 / 共 60 年");
    expect(wrapper.text()).toContain("进行中");
    expect(wrapper.text()).toContain("天赋根骨");
    expect(wrapper.text()).toContain("修行境界");
    expect(wrapper.text()).toContain("灵根");
    expect(wrapper.text()).toContain("62");
    expect(wrapper.text()).toContain("天资总评");
    expect(wrapper.text()).toContain("58.4 点");
    expect(wrapper.text()).toContain("派生");
    expect(wrapper.text()).toContain("炼气");
    // 动作：可用按钮 + 不可用按钮（禁用并显示原因）
    const actionButtons = wrapper.findAll(".action-card");
    expect(actionButtons.length).toBe(2);
    expect(actionButtons[0].text()).toContain("打坐吐纳");
    expect(actionButtons[0].attributes("disabled")).toBeUndefined();
    expect(actionButtons[1].text()).toContain("冲击境界");
    expect(actionButtons[1].attributes("disabled")).toBeDefined();
    expect(actionButtons[1].text()).toContain("修为需积满 100 才能冲关");
    // 空日志提示与写作投影
    expect(wrapper.text()).toContain("还没有行动");
    expect(wrapper.text()).toContain("【文游状态投影 · 修仙宗门模拟器】");
    expect(wrapper.text()).toContain("只依据投影写叙事。");
    expect(wrapper.text()).toContain("只读事实块");
    // 未结束：不显示结局横幅；结局图鉴列举定义
    expect(wrapper.find(".stage-ending").exists()).toBe(false);
    expect(wrapper.text()).toContain("白日飞升");
    wrapper.unmount();
  });

  it("点击可用行动：带幂等 request_id 提交，用后端新快照更新回合/数值/日志", async () => {
    const after = view({
      turn: 2, turns_left: 58,
      groups: snapshot().groups.map(g => g.id === "cultivation" ? {
        ...g,
        items: g.items.map(it => it.id === "cultivation" ? { ...it, value: 32, value_text: "32", ratio: 0.32 } : it),
      } : g),
      log: [event()],
      writer_projection: {
        ...snapshot().writer_projection,
        text: "【文游状态投影 · 修仙宗门模拟器】\n进度：第 2 年 / 共 60 年（进行中）\n当前重点：境界 炼气；修为 32\n最近事件：\n- 第 1 年 · 打坐吐纳",
        turn: 2, recent_events: ["第 1 年 · 打坐吐纳 → 周天运转"],
      },
    });
    apiMock.packPlayAction.mockResolvedValue(after);
    const wrapper = mountStage();
    await flushPromises();
    await wrapper.findAll(".action-card")[0].trigger("click");
    await flushPromises();
    expect(apiMock.packPlayAction).toHaveBeenCalledTimes(1);
    const [pid, sid, body] = apiMock.packPlayAction.mock.calls[0];
    expect(pid).toBe(7); expect(sid).toBe(3);
    expect(body.action_id).toBe("meditate");
    expect(body.request_id).toMatch(/^pack-act-3-[a-z0-9]+-[a-z0-9]+$/);
    expect(wrapper.text()).toContain("第 2 年 / 共 60 年");
    expect(wrapper.text()).toContain("32");
    const entries = wrapper.findAll(".log-entry");
    expect(entries.length).toBe(1);
    expect(entries[0].text()).toContain("打坐吐纳");
    expect(entries[0].text()).toContain("周天运转");
    expect(entries[0].text()).toContain("灵气沿经脉缓缓游走。");
    expect(entries[0].text()).toContain("修为 +12");
    expect(entries[0].text()).toContain("寿元 -1载");
    expect(wrapper.text()).toContain("最近事件");
    wrapper.unmount();
  });

  it("行动失败显示后端中文原因，不拿本地状态硬更新", async () => {
    apiMock.packPlayAction.mockRejectedValue(new Error("这一局已经结束，不能再执行行动"));
    const wrapper = mountStage();
    await flushPromises();
    await wrapper.findAll(".action-card")[0].trigger("click");
    await flushPromises();
    const alert = wrapper.get(".stage-alert.is-error");
    expect(alert.text()).toContain("这一局已经结束，不能再执行行动");
    expect(wrapper.text()).toContain("第 1 年 / 共 60 年");
    expect(wrapper.findAll(".log-entry").length).toBe(0);
    // 409/404 后同步真实状态：第二次 GET 仍返回当前 view
    expect(apiMock.packPlaySession.mock.calls.length).toBeGreaterThanOrEqual(2);
    wrapper.unmount();
  });

  it("结束态：显示结局横幅、隐藏行动、只读回看，并可另开一局", async () => {
    const ended = view({
      status: "ended", turn: 60, turns_left: 0,
      ending: { id: "turn_limit", title: "道途未竟", summary: "六十载春秋掠过，你的道途仍在更远的山川之后。", tone: "neutral", when: "turn >= 60" },
      log: [event({ turn: 60, ended: true, ending_id: "turn_limit" })],
      writer_projection: {
        ...snapshot().writer_projection,
        text: "【文游状态投影】\n进度：第 60 年 / 共 60 年（已结束）\n结局：道途未竟 — 六十载春秋掠过。",
        status: "ended", turn: 60,
        ending: { id: "turn_limit", title: "道途未竟", summary: "六十载春秋掠过，你的道途仍在更远的山川之后。", tone: "neutral", when: "turn >= 60" },
      },
    });
    apiMock.packPlaySession.mockResolvedValue(ended);
    apiMock.createPackPlaySession.mockResolvedValue({ ...ended, session: { ...ended.session, id: 9 }, snapshot: { ...ended.snapshot, session_id: 9 } });
    const wrapper = mountStage();
    await flushPromises();
    const banner = wrapper.get(".stage-ending");
    expect(banner.text()).toContain("本局结局 · 道途未竟");
    expect(banner.text()).toContain("六十载春秋掠过");
    expect(wrapper.findAll(".action-card").length).toBe(0);
    expect(wrapper.text()).toContain("这一局已结束");
    expect(wrapper.text()).toContain("只读回看");
    expect(wrapper.text()).toContain("结局：道途未竟");
    expect(wrapper.get(".endings-count").text()).toContain("1 个已触达");
    const newBtn = wrapper.findAll("button").find(b => b.text().includes("另开一局"))!;
    await newBtn.trigger("click");
    await flushPromises();
    expect(apiMock.createPackPlaySession).toHaveBeenCalledWith(7, expect.objectContaining({
      pack_id: "xiuxian-sect-sim", request_id: expect.stringMatching(/^pack-new-3-/),
    }));
    expect(routerPush).toHaveBeenCalledWith("/projects/7/pack-play/9");
    wrapper.unmount();
  });

  it("加载失败给出重试与返回文游，不渲染假状态", async () => {
    apiMock.packPlaySession.mockRejectedValue(new Error("找不到这一局模式包存档"));
    const wrapper = mountStage();
    await flushPromises();
    expect(wrapper.text()).toContain("这一局读不出来");
    expect(wrapper.text()).toContain("找不到这一局模式包存档");
    expect(wrapper.find(".stage-hero").exists()).toBe(false);
    wrapper.unmount();
  });

  it("v2：按快照渲染自定义面板（cards/bars、派生标识），并在日志显示规则钩子触发", async () => {
    const panels: PackSnapshotPanel[] = [
      {
        id: "path_overview", title: "道途总览", subtitle: "这一世走到哪里",
        style: "cards", footnote: "只读摘要。",
        metrics: [
          { id: "realm", label: "境界", kind: "attribute", value: 1, value_text: "炼气", display: "badge", unit: "", ratio: 0.0, description: "" },
          { id: "cultivation", label: "修为", kind: "attribute", value: 32, value_text: "32", display: "bar", unit: "", ratio: 0.32, description: "" },
          { id: "aptitude_score", label: "天资总评", kind: "derived", value: 58.4, value_text: "58.4 点", display: "number", unit: "点", ratio: null, description: "" },
        ],
      },
      {
        id: "body_mind", title: "身心状态", subtitle: "丹毒、伤势与道心",
        style: "bars", footnote: "",
        metrics: [
          { id: "inner_demon", label: "心魔", kind: "attribute", value: 12, value_text: "12", display: "bar", unit: "", ratio: 0.12, description: "" },
          { id: "mind_stability", label: "心境稳定", kind: "derived", value: 64, value_text: "64 %", display: "bar", unit: "%", ratio: 0.64, description: "" },
        ],
      },
    ];
    const triggered = event({
      action_id: "meditate", action_label: "打坐吐纳",
      triggers: [{ id: "demonic_erosion", label: "魔性侵蚀", on: "after_action", message: "魔气在经脉里翻涌，侵蚀道心（心魔 +2）。" }],
      text: "第 1 年 · 打坐吐纳 → 周天运转（修为 +12） ；触发：魔性侵蚀：魔气在经脉里翻涌。",
    });
    apiMock.packPlaySession.mockResolvedValue(view({
      panels,
      log: [triggered],
      permissions: { custom_panels: true, rule_hooks: true, scripts: false, network: false, filesystem: false },
    }));
    const wrapper = mountStage();
    await flushPromises();
    const section = wrapper.get(".cp-section");
    expect(section.attributes("aria-label")).toBe("自定义面板");
    const cards = wrapper.findAll(".cp-card");
    expect(cards.length).toBe(2);
    expect(cards[0].classes()).toContain("style-cards");
    expect(cards[0].text()).toContain("道途总览");
    expect(cards[0].text()).toContain("这一世走到哪里");
    expect(cards[0].text()).toContain("炼气");
    expect(cards[0].text()).toContain("32");
    expect(cards[0].text()).toContain("天资总评");
    expect(cards[0].text()).toContain("派生");
    expect(cards[0].text()).toContain("58.4 点");
    // cards 面板只显示指标卡（不画条）；bars 面板才按 ratio 画条
    expect(cards[0].findAll(".cp-bar").length).toBe(0);
    expect(cards[1].classes()).toContain("style-bars");
    expect(cards[1].text()).toContain("身心状态");
    expect(cards[1].findAll(".cp-bar").length).toBe(2);
    expect(cards[1].findAll(".cp-metric.is-derived").length).toBe(1);
    expect(cards[1].findAll(".cp-bar i")[0].attributes("style")).toContain("width: 12%");
    expect(cards[1].findAll(".cp-bar i")[1].attributes("style")).toContain("width: 64%");
    // 日志中显式标出钩子触发（不是前端算的，来自事件 triggers）
    const trigger = wrapper.get(".log-trigger");
    expect(trigger.text()).toContain("触发 · 魔性侵蚀");
    expect(trigger.text()).toContain("魔气在经脉里翻涌，侵蚀道心（心魔 +2）。");
    wrapper.unmount();
  });
});
