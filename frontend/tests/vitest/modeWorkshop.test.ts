import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { flushPromises, mount } from "@vue/test-utils";
import ModeWorkshopView from "@/views/ModeWorkshopView.vue";
import type {
  ModePack, ModePackRecord, ModePackSimulation,
} from "@/api/modePacks";

const apiMock = vi.hoisted(() => ({
  modePacks: vi.fn(),
  generateModePack: vi.fn(),
  validateModePack: vi.fn(),
  simulateModePack: vi.fn(),
  enableModePack: vi.fn(),
  disableModePack: vi.fn(),
  importModePack: vi.fn(),
  exportModePack: vi.fn(),
}));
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
  useRoute: () => ({ params: { id: "7" }, path: "/projects/7/workshop", query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

import { ApiError } from "@/api/client";

function makePack(over: Partial<ModePack> = {}): ModePack {
  return {
    schema_version: "mode-pack.v2",
    id: "custom-pack",
    name: "测试宗门模拟器",
    description: "一个用于测试模式工坊的修仙经营规则包。",
    glyph: "炉",
    accent: "#166953",
    mode: "numeric_sim",
    groups: [
      { id: "core", label: "根基", description: "先天天赋" },
      { id: "risk", label: "风险", description: "心魔与伤势" },
    ],
    attributes: [
      { id: "root", label: "灵根", group: "core", initial: 62, min: 0, max: 100, display: "bar", unit: "" },
      { id: "cultivation", label: "修为", group: "core", initial: 20, min: 0, max: 100, display: "bar", unit: "" },
      { id: "realm", label: "境界", group: "core", initial: 1, min: 1, max: 10, display: "badge", labels: { "1": "炼气", "2": "筑基" } },
      { id: "inner_demon", label: "心魔", group: "risk", initial: 10, min: 0, max: 100, display: "bar", unit: "" },
    ],
    derived: [
      { id: "power", label: "战力", group: "core", formula: "root + cultivation * 2", display: "number", unit: "点", min: 0, max: 999 },
    ],
    actions: [
      { id: "meditate", label: "打坐吐纳", category: "修行", icon: "☯", description: "稳定积累修为。", requirements: [], effects: [{ target: "cultivation", add: "8" }], outcomes: [] },
      {
        id: "breakthrough", label: "冲击境界", category: "修行", icon: "⚡", description: "修为满后冲关。",
        requirements: [{ when: "cultivation >= 100", message: "修为不足 100" }],
        effects: [], outcomes: [{ id: "ok", label: "破境成功", weight: "0.7", effects: [{ target: "realm", add: "1" }], flavor: "关隘洞开。" }],
      },
      { id: "rest", label: "静室养息", category: "休整", icon: "息", description: "降低心魔。", requirements: [], effects: [{ target: "inner_demon", add: "-8" }], outcomes: [] },
    ],
    turn: { label: "年", max_turns: 20 },
    endings: [
      { id: "ascend", title: "白日飞升", summary: "境界圆满，霞光接引。", when: "realm >= 10", tone: "good" },
      { id: "limit", title: "道途未竟", summary: "二十年已过，故事暂歇。", when: "turn >= 20", tone: "neutral" },
    ],
    writer_projection: {
      focus: ["realm", "cultivation", "inner_demon"],
      max_events: 3,
      instruction: "只依据引擎投影叙事，不自行改数。",
      summary: "按年推进的宗门修行。",
    },
    permissions: {
      custom_panels: true, rule_hooks: true, scripts: false, network: false, filesystem: false,
    },
    panels: [
      {
        id: "overview", title: "本局总览", subtitle: "一眼看清当下",
        style: "cards", metrics: ["realm", "cultivation", "power"],
        footnote: "只读摘要，完整账本见下方。",
      },
      {
        id: "risk_bars", title: "风险条", subtitle: "心魔与修为",
        style: "bars", metrics: ["inner_demon", "cultivation"],
        footnote: "条长只反映比例。",
      },
    ],
    hooks: [
      {
        id: "second_wind", label: "回光返照", on: "after_action",
        when: "inner_demon >= 20", effects: [{ target: "inner_demon", add: "2" }],
        message: "心魔被触动，反噬道心。",
      },
    ],
    ...over,
  };
}

function makeSim(over: Partial<ModePackSimulation> = {}): ModePackSimulation {
  return {
    ok: true, runs: 24, completed_runs: 24, base_seed: 20261227, strategy: "mixed",
    avg_turns: 19.5, max_observed_turn: 20,
    endings: [{ id: "ascend", title: "白日飞升", count: 6 }, { id: "limit", title: "道途未竟", count: 18 }],
    actions: [{ id: "meditate", label: "打坐吐纳", count: 100 }, { id: "breakthrough", label: "冲击境界", count: 10 }, { id: "rest", label: "静室养息", count: 20 }],
    anomalies: [],
    checks: [
      { id: "engine_completed", label: "引擎完整跑完", ok: true, detail: "没有公式/效果/结局求值异常" },
      { id: "runs_finished", label: "全部模拟局正常结束", ok: true, detail: "24/24 局触达结局" },
    ],
    warnings: ["自动模拟只验证结构健壮性"],
    sample_events: [],
    sample_projection: "【文游状态投影 · 测试宗门模拟器】\n进度：第 20 年 / 共 20 年（已结束）\n当前重点：境界 炼气；修为 20",
    sample_text: "种子 20261227：共 20 手；结局「道途未竟」",
    ...over,
  };
}

function makeRecord(over: Partial<ModePackRecord> = {}): ModePackRecord {
  const pack = over.pack ?? makePack();
  return {
    id: pack.id,
    revision: 1,
    status: "draft",
    builtin: false,
    created_at: "2026-12-27T02:00:00+00:00",
    updated_at: "2026-12-27T02:01:00+00:00",
    enabled_at: null,
    validated_revision: 1,
    generation: {
      source: "local_template",
      prompt: "做一个修仙宗门模拟器",
      attempts: [{ attempt: 1, ok: true, phase: "local_template", errors: [], simulation_ok: true }],
      repaired: false,
      notes: ["离线模板生成（未调用真实模型）"],
      usage: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
      created_at: "2026-12-27T02:01:00+00:00",
    },
    validation: { ok: true, errors: [], warnings: [], validated_at: "2026-12-27T02:01:00+00:00" },
    simulation: makeSim(),
    pack,
    ...over,
    // over 里若替换了 pack，id 默认跟随它（显式 id 仍会覆盖上面字段）
    ...(over.pack && !("id" in over) ? { id: over.pack.id } : {}),
  };
}

const demoPack = makePack({
  id: "demo-pack", name: "内置修仙示范", glyph: "☯", description: "内置修仙示范包。", accent: "#166953",
});
const customPack = makePack({ id: "custom-pack", name: "测试宗门模拟器" });
const DEMO = makeRecord({
  pack: demoPack, status: "enabled", builtin: true,
  generation: {
    source: "builtin", prompt: "内置示范",
    attempts: [], notes: ["内置 ModePack v1 示范"], created_at: "2026-12-27T00:00:00+00:00",
  },
});
const CUSTOM = makeRecord({ pack: customPack, status: "draft" });

function mountShop() {
  return mount(ModeWorkshopView, {
    global: { stubs: { ProjectNav: true, RouterLink: { template: "<a><slot /></a>" } } },
  });
}

function buttonByText(wrapper: ReturnType<typeof mountShop>, text: string) {
  return wrapper.findAll("button").find(b => b.text().includes(text));
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.modePacks.mockResolvedValue({
    packs: [DEMO, CUSTOM], demo_pack_id: "demo-pack", schema_version: "mode-pack.v1",
  });
});

describe("模式工坊：读取与规则预览", () => {
  it("默认选中内置示范，并展示属性组/派生/动作/结局/写作投影（不伪造派生初值）", async () => {
    const wrapper = mountShop();
    await flushPromises();
    expect(wrapper.text()).toContain("模式工坊");
    expect(wrapper.text()).toContain("2 个可玩规则包");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("内置修仙示范");
    expect(wrapper.get(".mw-detail-badges").text()).toContain("内置示范");
    expect(wrapper.text()).toContain("内置示范模式包");
    // 预览：按组显示基础属性与派生公式
    const groups = wrapper.findAll(".mw-attr-group");
    expect(groups.length).toBe(2);
    expect(groups[0].text()).toContain("根基");
    expect(groups[0].text()).toContain("灵根");
    expect(groups[0].text()).toContain("62");
    expect(groups[0].text()).toContain("境界");
    expect(groups[0].text()).toContain("炼气");
    expect(groups[0].text()).toContain("战力");
    expect(groups[0].text()).toContain("派生");
    expect(groups[0].text()).toContain("root + cultivation * 2");
    // 公式是代码文本，不在前端假装算出“派生初值”
    expect(wrapper.text()).toContain("派生属性只展示公式，实际值由引擎实时计算");
    // 动作与条件、结局、投影 focus
    const actionCards = wrapper.findAll(".mw-action-card");
    expect(actionCards.length).toBe(3);
    expect(wrapper.text()).toContain("冲击境界");
    expect(wrapper.text()).toContain("修为不足 100");
    expect(wrapper.text()).toContain("白日飞升");
    expect(wrapper.text()).toContain("只依据引擎投影叙事，不自行改数。");
    expect(wrapper.text()).toContain("【文游状态投影 · 测试宗门模拟器】");
    // 内置已启用：有停用按钮和去文游入口，不显示启用按钮
    expect(buttonByText(wrapper, "停用")).toBeTruthy();
    expect(buttonByText(wrapper, "校验并启用")).toBeFalsy();
    wrapper.unmount();
  });

  it("切换模式包后详情、状态与按钮同步变化", async () => {
    const wrapper = mountShop();
    await flushPromises();
    const rows = wrapper.findAll(".mw-pack-row");
    expect(rows.length).toBe(2);
    await rows[1].trigger("click");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("测试宗门模拟器");
    expect(wrapper.get(".mw-detail-badges").text()).toContain("草稿 · 待启用");
    expect(buttonByText(wrapper, "校验并启用")).toBeTruthy();
    expect(wrapper.text()).not.toContain("去文游开局");
    wrapper.unmount();
  });
});

describe("模式工坊：自然语言生成与修改", () => {
  it("新建：只传自然语言需求，不带 pack_id；成功后新草稿进入列表并被选中", async () => {
    const created = makeRecord({
      pack: makePack({ id: "custom-pack-2", name: "新的宗门模拟器", accent: "#8a5a2b" }),
      status: "draft", revision: 1,
      generation: {
        source: "local_template", prompt: "新的需求",
        attempts: [{ attempt: 1, ok: true, phase: "local_template", errors: [], simulation_ok: true }],
        notes: ["离线模板生成（未调用真实模型）"], created_at: "2026-12-27T02:10:00+00:00",
      },
    });
    apiMock.generateModePack.mockResolvedValue({
      ok: true, created: true, edited: false, forked: false,
      record: created,
      authoring: { ok: true, source: "local_template", attempts: created.generation?.attempts, notes: created.generation?.notes },
    });
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.get("#mw-prompt").setValue("做一个种田修仙经营模拟器");
    await buttonByText(wrapper, "生成新模式包")!.trigger("click");
    await flushPromises();
    expect(apiMock.generateModePack).toHaveBeenCalledTimes(1);
    const body = apiMock.generateModePack.mock.calls[0][0];
    expect(body).toMatchObject({ prompt: "做一个种田修仙经营模拟器", simulate_runs: 12, max_attempts: 3 });
    expect(body).not.toHaveProperty("pack_id");
    expect(body).not.toHaveProperty("base_revision");
    expect(wrapper.text()).toContain("已生成新草稿「新的宗门模拟器」");
    expect(wrapper.text()).toContain("离线示范模板（未调用真实模型）");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("新的宗门模拟器");
    expect(wrapper.findAll(".mw-pack-row").length).toBe(3);
    expect(wrapper.text()).toContain("草稿 · 待启用");
    wrapper.unmount();
  });

  it("修改内置包：传 pack_id + base_revision，并提示已在副本上修改、内置原包保持", async () => {
    const forked = makeRecord({
      pack: makePack({ id: "demo-pack-custom", name: "内置修仙示范（定制）" }),
      status: "draft", revision: 1,
      generation: {
        source: "local_template", prompt: "增加魔道值", forked_from: "demo-pack",
        attempts: [{ attempt: 1, ok: true, phase: "local_template", errors: [], simulation_ok: true }],
        notes: ["新增属性「魔道值」"], created_at: "2026-12-27T02:11:00+00:00",
      },
    });
    apiMock.generateModePack.mockResolvedValue({
      ok: true, created: true, edited: false, forked: true, forked_from: "demo-pack",
      record: forked,
      authoring: { ok: true, source: "local_template", attempts: forked.generation?.attempts },
    });
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.get("#mw-prompt").setValue("增加魔道值");
    await buttonByText(wrapper, "修改当前模式包")!.trigger("click");
    await flushPromises();
    expect(apiMock.generateModePack).toHaveBeenCalledWith({
      prompt: "增加魔道值", pack_id: "demo-pack", base_revision: 1,
      simulate_runs: 12, max_attempts: 3,
    });
    expect(wrapper.text()).toContain("副本「内置修仙示范（定制）」");
    expect(wrapper.text()).toContain("内置原包保持不变");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("内置修仙示范（定制）");
    wrapper.unmount();
  });

  it("结构化失败展示 Agent 尝试/校验错误，不把对象显示成 [object Object]", async () => {
    const detail = {
      message: "模型连续输出了不合规的模式包",
      authoring: {
        ok: false, source: "llm", error: "模型连续输出了不合规的模式包",
        attempts: [
          { attempt: 1, ok: false, phase: "validate", errors: ["actions[0](bad): 至少要有一条效果"], simulation_ok: null },
          { attempt: 2, ok: false, phase: "simulate", errors: ["第 1 回合出现死路"], simulation_ok: false },
        ],
        notes: ["已回灌错误继续修复"],
        validation: { ok: false, errors: ["actions[0](bad): 至少要有一条效果"], warnings: [] },
        simulation: null,
      },
    };
    apiMock.generateModePack.mockRejectedValue(new ApiError(422, "模型连续输出了不合规的模式包", detail));
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.get("#mw-prompt").setValue("随便做一个");
    await buttonByText(wrapper, "生成新模式包")!.trigger("click");
    await flushPromises();
    const failure = wrapper.get(".mw-failure");
    expect(failure.text()).toContain("模型连续输出了不合规的模式包");
    expect(failure.text()).not.toContain("[object Object]");
    expect(failure.text()).toContain("#1");
    expect(failure.text()).toContain("规则校验");
    expect(failure.text()).toContain("至少要有一条效果");
    expect(failure.text()).toContain("自动模拟");
    expect(failure.text()).toContain("第 1 回合出现死路");
    expect(failure.text()).toContain("草稿没有被覆盖");
    // 原有选中模式包仍在，未被失败结果覆盖
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("内置修仙示范");
    wrapper.unmount();
  });
});

describe("模式工坊：模拟 / 启用 / 停用", () => {
  it("运行自动模拟：调用 simulateModePack(id, 24, mixed)，展示通过项与结局分布", async () => {
    apiMock.simulateModePack.mockResolvedValue({
      ok: true, record: CUSTOM, simulation: CUSTOM.simulation,
    });
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.findAll(".mw-pack-row")[1].trigger("click");
    await buttonByText(wrapper, "运行自动模拟")!.trigger("click");
    await flushPromises();
    expect(apiMock.simulateModePack).toHaveBeenCalledWith("custom-pack", 24, "mixed");
    expect(wrapper.text()).toContain("自动模拟通过");
    expect(wrapper.text()).toContain("24 局");
    expect(wrapper.text()).toContain("结局分布");
    expect(wrapper.text()).toContain("白日飞升");
    expect(wrapper.text()).toContain("6 局");
    expect(wrapper.text()).toContain("动作覆盖");
    expect(wrapper.text()).toContain("自动模拟只验证结构健壮性");
    expect(wrapper.text()).toContain("投影样例");
    expect(wrapper.text()).toContain("再跑 24 局");
    wrapper.unmount();
  });

  it("草稿启用：调用 enableModePack(id, revision, 24)，启用后才出现去文游入口", async () => {
    const enabled = makeRecord({
      pack: customPack, status: "enabled", validated_revision: 1,
      enabled_at: "2026-12-27T02:20:00+00:00",
      simulation: makeSim(),
    });
    apiMock.enableModePack.mockResolvedValue({
      ok: true, record: enabled, validation: enabled.validation,
      simulation: enabled.simulation,
    });
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.findAll(".mw-pack-row")[1].trigger("click");
    await buttonByText(wrapper, "校验并启用")!.trigger("click");
    await flushPromises();
    expect(apiMock.enableModePack).toHaveBeenCalledWith("custom-pack", 1, 24);
    expect(wrapper.text()).toContain("已启用「测试宗门模拟器」r1");
    expect(wrapper.get(".mw-detail-badges").text()).toContain("已启用");
    expect(wrapper.text()).toContain("去文游开局");
    expect(buttonByText(wrapper, "停用")).toBeTruthy();
    expect(buttonByText(wrapper, "校验并启用")).toBeFalsy();
    wrapper.unmount();
  });

  it("启用失败保留草稿并展示门禁证据", async () => {
    apiMock.enableModePack.mockRejectedValue(new ApiError(422, "自动模拟未通过，不能启用", {
      message: "自动模拟未通过，不能启用",
      validation: { ok: true, errors: [], warnings: [] },
      simulation: makeSim({ ok: false, anomalies: [{ kind: "dead_end", message: "第 3 回合无可用行动" }] }),
    }));
    const wrapper = mountShop();
    await flushPromises();
    await wrapper.findAll(".mw-pack-row")[1].trigger("click");
    await buttonByText(wrapper, "校验并启用")!.trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("自动模拟未通过，不能启用");
    expect(wrapper.get(".mw-failure").text()).toContain("第 3 回合无可用行动");
    expect(wrapper.get(".mw-detail-badges").text()).toContain("草稿 · 待启用");
    expect(wrapper.findAll(".mw-pack-row")[1].text()).toContain("草稿 · 待启用");
    wrapper.unmount();
  });

  it("已启用包可停用并保持列表/详情同步", async () => {
    const disabled = makeRecord({ pack: demoPack, status: "disabled", builtin: true });
    apiMock.disableModePack.mockResolvedValue({ ok: true, record: disabled });
    const wrapper = mountShop();
    await flushPromises();
    await buttonByText(wrapper, "停用")!.trigger("click");
    await flushPromises();
    expect(apiMock.disableModePack).toHaveBeenCalledWith("demo-pack");
    expect(wrapper.text()).toContain("已停用「内置修仙示范」");
    expect(wrapper.get(".mw-detail-badges").text()).toContain("已停用");
    expect(wrapper.text()).toContain("校验并启用");
    wrapper.unmount();
  });
});

describe("模式工坊：路由与隔离契约", () => {
  it("路由注册新工坊与模式包局舞台；旧 TheatreView / play 路由保持原样", () => {
    const router = readFileSync(resolve(__dirname, "../../src/router/index.ts"), "utf-8");
    expect(router).toContain('path: "/projects/:id/workshop"');
    expect(router).toContain('component: () => import("@/views/ModeWorkshopView.vue")');
    expect(router).toContain('path: "/projects/:id/pack-play/:sid"');
    expect(router).toContain('component: () => import("@/views/PackStageView.vue")');
    // 旧路由仍然指向 TheatreView，且旧模式名仍在
    expect(router).toContain('component: () => import("@/views/TheatreView.vue")');
    const stage = readFileSync(resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
    for (const mode of ["scene", "adventure", "tavern", "tabletop", "simulation"]) {
      expect(stage).toContain(mode);
    }
    const workshop = readFileSync(resolve(__dirname, "../../src/views/ModeWorkshopView.vue"), "utf-8");
    // 模式工坊不碰旧文游开局/排演接口
    expect(workshop).not.toContain("api.playSessions");
    expect(workshop).not.toContain("api.createPlaySession");
    expect(workshop).not.toContain("api.theatre");
  });
});

describe("模式工坊 v2：权限声明 / 自定义面板 / 规则钩子", () => {
  it("预览展示权限声明、声明式自定义面板（基础初值 + 派生公式）与局部规则钩子", async () => {
    const wrapper = mountShop();
    await flushPromises();
    const perm = wrapper.get(".mw-perm-bar");
    expect(perm.text()).toContain("权限声明");
    expect(perm.text()).toContain("自定义面板：已授权");
    expect(perm.text()).toContain("规则钩子：已授权");
    expect(perm.text()).toContain("不执行脚本");
    expect(perm.text()).toContain("无网络访问");
    expect(perm.text()).toContain("无文件访问");

    const panels = wrapper.findAll(".mw-custom-panel");
    expect(panels.length).toBe(2);
    expect(panels[0].classes()).toContain("is-cards");
    expect(panels[0].text()).toContain("本局总览");
    expect(panels[0].text()).toContain("境界");
    expect(panels[0].text()).toContain("炼气");
    expect(panels[0].text()).toContain("修为");
    expect(panels[0].text()).toContain("20");
    expect(panels[0].text()).toContain("战力");
    // 派生指标在工坊只显示公式，不伪造初值
    expect(panels[0].text()).toContain("派生");
    expect(panels[0].text()).toContain("root + cultivation * 2");
    // cards 版式只展示数值卡，不画条；bars 版式才按指标比例画条
    expect(panels[0].findAll(".mw-attr-bar").length).toBe(0);
    expect(panels[1].classes()).toContain("is-bars");
    expect(panels[1].text()).toContain("风险条");
    expect(panels[1].findAll(".mw-attr-bar").length).toBe(2);
    expect(panels[1].find(".mw-attr-bar i").attributes("style")).toContain("width: 10%");

    const hooks = wrapper.findAll(".mw-hook-card");
    expect(hooks.length).toBe(1);
    expect(hooks[0].text()).toContain("回光返照");
    expect(hooks[0].text()).toContain("每次行动后");
    expect(hooks[0].text()).toContain("inner_demon >= 20");
    expect(hooks[0].text()).toContain("心魔被触动，反噬道心。");
    expect(hooks[0].text()).toContain("inner_demon + (2)");
    expect(wrapper.text()).toContain("不是任意脚本");
    wrapper.unmount();
  });

  it("权限未启用的旧/简化模式包：回退为未授权提示，不渲染面板与钩子", async () => {
    const plainPack = makePack({
      id: "plain-pack", name: "未用扩展的模式",
      permissions: { custom_panels: false, rule_hooks: false, scripts: false, network: false, filesystem: false },
      panels: [], hooks: [],
    });
    apiMock.modePacks.mockResolvedValue({
      packs: [makeRecord({ pack: plainPack, status: "draft" })],
      demo_pack_id: "plain-pack", schema_version: "mode-pack.v2",
    });
    const wrapper = mountShop();
    await flushPromises();
    expect(wrapper.get(".mw-perm-bar").text()).toContain("自定义面板：未启用");
    expect(wrapper.get(".mw-perm-bar").text()).toContain("规则钩子：未启用");
    expect(wrapper.findAll(".mw-custom-panel").length).toBe(0);
    expect(wrapper.findAll(".mw-hook-card").length).toBe(0);
    wrapper.unmount();
  });
});

describe("模式工坊 v2：导出 / 导入", () => {
  it("导出 JSON：调用 exportModePack，触发浏览器下载，且提示不含存档/内部记录", async () => {
    const createSpy = vi.fn(() => "blob:mode-pack-export");
    const revokeSpy = vi.fn();
    const createDesc = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
    const revokeDesc = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
    Object.defineProperty(URL, "createObjectURL", { value: createSpy, configurable: true, writable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: revokeSpy, configurable: true, writable: true });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    apiMock.exportModePack.mockResolvedValue({
      format: "mode-pack-export.v1",
      exported_at: "2026-12-27T04:00:00+00:00",
      source: { id: "demo-pack", revision: 1, name: "内置修仙示范" },
      pack: demoPack,
    });
    const wrapper = mountShop();
    try {
      await flushPromises();
      await buttonByText(wrapper, "导出 JSON")!.trigger("click");
      await flushPromises();
      expect(apiMock.exportModePack).toHaveBeenCalledWith("demo-pack");
      expect(createSpy).toHaveBeenCalledTimes(1);
      expect(clickSpy).toHaveBeenCalledTimes(1);
      expect(revokeSpy).toHaveBeenCalledWith("blob:mode-pack-export");
      expect(clickSpy.mock.instances[0]).toBeInstanceOf(HTMLAnchorElement);
      const anchor = clickSpy.mock.instances[0] as HTMLAnchorElement;
      expect(anchor.download).toBe("demo-pack-r1.mode-pack.json");
      expect(wrapper.get(".notice.ok").text()).toContain("已导出「内置修仙示范」r1");
      expect(wrapper.get(".notice.ok").text()).toContain("不含存档、路径或内部记录");
      expect(wrapper.find(".notice.err").exists()).toBe(false);
    } finally {
      clickSpy.mockRestore();
      if (createDesc) Object.defineProperty(URL, "createObjectURL", createDesc);
      else delete (URL as unknown as Record<string, unknown>).createObjectURL;
      if (revokeDesc) Object.defineProperty(URL, "revokeObjectURL", revokeDesc);
      else delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
      wrapper.unmount();
    }
  });

  it("导入 JSON 文件：解析后交给 importModePack，展示迁移/副本提示并选中新草稿", async () => {
    const importedPack = makePack({
      id: "imported-pack", name: "导入的宗门模式", glyph: "入", accent: "#7a4b2a",
    });
    const importedRecord = makeRecord({
      pack: importedPack, status: "draft", revision: 1, builtin: false,
      generation: {
        source: "import", prompt: "导入模式包：demo-pack",
        attempts: [{ attempt: 1, ok: true, phase: "import", errors: [], simulation_ok: true }],
        repaired: false,
        notes: [
          "从模式包导出文件导入：已重新校验并自动模拟；保存为草稿，未自动启用。",
          "已将规则包从 mode-pack.v1 迁移到 mode-pack.v2（只补默认权限，不改数值与规则）。",
          "原 id「demo-pack」已存在，另存为「imported-pack」；已有模式包保持不变。",
        ],
        usage: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
        imported_from: {
          original_id: "demo-pack", original_name: "内置修仙示范",
          schema_version: "mode-pack.v1", format: "mode-pack-export.v1",
          source_id: "demo-pack", source_revision: 1, source_name: "内置修仙示范",
        },
        created_at: "2026-12-27T04:01:00+00:00",
      },
    });
    apiMock.importModePack.mockResolvedValue({
      ok: true, record: importedRecord, created: true, renamed: true,
      original_id: "demo-pack", migrated_from: "mode-pack.v1",
      notice: "已导入为草稿「导入的宗门模式」r1；原 id 已存在，已另存副本",
    });
    const wrapper = mountShop();
    await flushPromises();
    const uploaded = {
      format: "mode-pack-export.v1", exported_at: "2026-12-27T04:00:00+00:00",
      source: { id: "demo-pack", revision: 1, name: "内置修仙示范" },
      pack: demoPack,
    };
    const file = new File([JSON.stringify(uploaded)], "demo.mode-pack.json", { type: "application/json" });
    const input = wrapper.get('input[type="file"]');
    Object.defineProperty(input.element, "files", { value: [file], configurable: true });
    await input.trigger("change");
    await flushPromises();
    await new Promise(resolve => setTimeout(resolve, 0));
    await flushPromises();

    expect(apiMock.importModePack).toHaveBeenCalledTimes(1);
    expect(apiMock.importModePack.mock.calls[0][0]).toEqual(uploaded);
    expect(apiMock.importModePack.mock.calls[0][1]).toBe(12);
    const notice = wrapper.get(".notice.ok").text();
    expect(notice).toContain("已导入为草稿「导入的宗门模式」r1");
    expect(notice).toContain("未自动启用");
    expect(notice).toContain("mode-pack.v1 迁移到当前协议");
    expect(notice).toContain("已另存副本");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("导入的宗门模式");
    expect(wrapper.findAll(".mw-pack-row").length).toBe(3);
    expect(wrapper.get(".mw-pack-row.is-selected").text()).toContain("r1");
    expect(wrapper.get(".mw-detail-badges .is-source").text()).toContain("导入的规则包");
    expect(wrapper.find(".mw-failure").exists()).toBe(false);

    // 构建记录 tab 展示来源、原版本与导入迁移说明
    const buildTab = wrapper.findAll(".mw-tab").find(t => t.text().includes("生成与校验记录"))!;
    await buildTab.trigger("click");
    const buildText = wrapper.text();
    expect(buildText).toContain("导入的规则包");
    expect(buildText).toContain("导入来源 / 原版本");
    expect(buildText).toContain("mode-pack.v1");
    expect(buildText).toContain("导入校验");
    expect(buildText).toContain("从模式包导出文件导入");
    wrapper.unmount();
  });

  it("导入失败：展示后端校验错误证据，不覆盖原选中包、不显示 [object Object]", async () => {
    apiMock.importModePack.mockRejectedValue(new ApiError(422, "导入的模式包未通过校验", {
      message: "导入的模式包未通过校验", source: "import", error: "导入的模式包未通过校验",
      validation: {
        ok: false,
        errors: ["permissions.network: 当前运行时不允许授予 network 权限（必须保持 false）"],
        warnings: [],
      },
    }));
    const wrapper = mountShop();
    await flushPromises();
    const file = new File([JSON.stringify({ pack: demoPack })], "bad-import.json", { type: "application/json" });
    const input = wrapper.get('input[type="file"]');
    Object.defineProperty(input.element, "files", { value: [file], configurable: true });
    await input.trigger("change");
    await flushPromises();
    await new Promise(resolve => setTimeout(resolve, 0));
    await flushPromises();
    const failure = wrapper.get(".mw-failure");
    expect(failure.text()).toContain("导入的模式包未通过校验");
    expect(failure.text()).toContain("network 权限");
    expect(failure.text()).not.toContain("[object Object]");
    expect(wrapper.find(".mw-detail-copy h2").text()).toBe("内置修仙示范");
    expect(wrapper.findAll(".mw-pack-row").length).toBe(2);
    wrapper.unmount();
  });

  it("非法 JSON 文件在本地被拒，不调用导入接口", async () => {
    const wrapper = mountShop();
    await flushPromises();
    const file = new File(["{not valid json"], "broken.json", { type: "application/json" });
    const input = wrapper.get('input[type="file"]');
    Object.defineProperty(input.element, "files", { value: [file], configurable: true });
    await input.trigger("change");
    await flushPromises();
    await new Promise(resolve => setTimeout(resolve, 0));
    await flushPromises();
    expect(apiMock.importModePack).not.toHaveBeenCalled();
    expect(wrapper.get(".notice.err").text()).toContain("不是合法的 JSON");
    expect(wrapper.findAll(".mw-pack-row").length).toBe(2);
    wrapper.unmount();
  });
});
