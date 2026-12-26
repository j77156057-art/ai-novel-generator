/**
 * upgrade3 模式体验 · 模拟经营（simulation）前端验收。
 *
 * 覆盖：
 * ① 新回合 simulation.{period,total_periods,previous_state} → 权威时段 / 六时段轴 / 状态对比；
 * ② 旧回合没有 simulation → 按 rounds 索引推 period，全界面标「旧记录按回合顺序」，不称权威时段；
 * ③ 资源仪表只读 world_state.objects；不用假百分比、不估容量，耗尽/未跟踪照实说；
 * ④ 资源趋势只取 accepted ledger 的结构化 qty；rejected 不计、不补零、缺账本/缺数据有明确空态；
 * ⑤ 时段记录（event / 各角色行动 / consequence）；第 6 段结束显示结束、推进按钮不可用；
 * ⑥ 导演区模拟器语义（施加外部条件 / 推进一个时段 / 连推三个时段），roles 仍在且锁定旁观；
 * ⑦ mode-simulation 根 class、移动端不溢出 CSS、reduced-motion、源码接入。
 */
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

import TheatreView from "@/views/TheatreView.vue";
import SimulationConsole from "@/components/play/modes/SimulationConsole.vue";
import type {Lobby, Performance, Round, WorldState} from "@/api/theatre";
import {
  LEGACY_PERIOD_NOTE,
  SIMULATION_TOTAL_PERIODS,
  SIM_TREND_NO_LEDGER,
  simulationClock,
  simulationPeriods,
  simulationResourceTrend,
  simulationResources,
  simulationRoundInfo,
  simulationView,
} from "@/utils/playSimulation";

const routeState = vi.hoisted(() => ({
  params: {id: "1"} as Record<string, string>,
  query: {} as Record<string, string>,
}));
const push = vi.hoisted(() => vi.fn());
vi.mock("vue-router", () => ({
  useRoute: () => routeState,
  useRouter: () => ({push}),
  RouterLink: {template: "<a><slot /></a>"},
}));
const apiMock = vi.hoisted(() => ({
  theatre: vi.fn(),
  performance: vi.fn(),
  playRound: vi.fn(),
  previewCheck: vi.fn(),
  checkOptions: vi.fn(),
}));
vi.mock("@/api/client", () => ({api: apiMock, ApiError: class ApiError extends Error {}}));

enableAutoUnmount(afterEach);

const ROOT = resolve(__dirname, "../..");
const READ = (rel: string) => readFileSync(resolve(ROOT, rel), "utf-8");

const cards = ["舟", "明"].map((name, i) => ({
  key: "k" + i, version: "v" + i, source: "角色卡", name, debut: 1,
  profile: {identity: "身份" + i},
}));
const room: Lobby = {title: "旧港", short: false, cards, places: [], history: [], before: null, limit: 20};

/** 新回合：带 simulation（权威时段）。 */
function simRound(id: number, period: number, over: Partial<Round> = {}): Round {
  return {
    id, player: null, event: `第${period}时段：暴雨压低了火苗`,
    moves: [
      {name: "明", action: `第${period}时段把湿柴往火里送`, speech: "还能再撑一会儿。", leave: false},
      {name: "舟", action: `第${period}时段清点灯油`, speech: "", leave: false},
    ],
    memories: [{name: "明", belief: "还能撑", intent: "守住火"}],
    consequence: `第${period}时段后果：火堆矮了一截`,
    hook: "夜还长", end: false, reason: "",
    state: `第${period}时段状态：营地还亮着`,
    simulation: {
      period, total_periods: 6,
      previous_state: period > 1 ? `第${period - 1}时段状态：营地还亮着` : "",
    },
    ...over,
  };
}

/** 旧回合：没有 simulation 块（靠 rounds 索引推导）。 */
function legacyRound(id: number, index: number, over: Partial<Round> = {}): Round {
  return {
    id, player: null, event: `第${index + 1}回合的雨`,
    moves: [{name: "明", action: `第${index + 1}回合把柴往火里送`, speech: "还能撑。", leave: false}],
    memories: [],
    consequence: `第${index + 1}回合后果：火堆矮了一截`,
    hook: "", end: false, reason: "",
    state: `第${index + 1}回合状态：营地还亮着`,
    ...over,
  };
}

function world(): WorldState {
  return {
    version: "play-world-v1",
    turn_count: 3,
    objects: {
      resource: {
        灯油: {after: {qty: 0, unit: "罐", depleted: true}, reason: "灯油耗尽", turn_id: 103, seq: 1},
        水: {after: {qty: 3, unit: "壶"}, reason: "清点", turn_id: 102, seq: 2},
      },
      item: {
        干粮: {after: {qty: 1, unit: "包"}, reason: "搜到", turn_id: 102, seq: 3},
        旧地图: {after: "纸页发黄", reason: "捡到", turn_id: 101, seq: 4},
        药草: {after: {qty: 2, unit: "把"}, reason: "混着自由文本", turn_id: 101, seq: 5, mixed: true},
      },
    },
    ledger: [
      {turn_id: 101, seq: 1, kind: "resource", target: "灯油", before: {qty: 3, unit: "罐"}, after: {qty: 4, unit: "罐"}, reason: "出发前清点", accepted: true, reject_reason: ""},
      {turn_id: 102, seq: 1, kind: "resource", target: "灯油", before: {qty: 4, unit: "罐"}, after: {qty: 2, unit: "罐"}, reason: "夜里添灯", accepted: true, reject_reason: ""},
      {turn_id: 102, seq: 2, kind: "item", target: "干粮", before: null, after: {qty: 1, unit: "包"}, reason: "搜到一包干粮", accepted: true, reject_reason: ""},
      {turn_id: 103, seq: 1, kind: "resource", target: "灯油", before: {qty: 2, unit: "罐"}, after: {qty: 0, unit: "罐"}, reason: "灯油耗尽", accepted: true, reject_reason: ""},
      {turn_id: 103, seq: 2, kind: "resource", target: "灯油", before: {qty: 2, unit: "罐"}, after: {qty: 99, unit: "罐"}, reason: "凭空补满", accepted: false, reject_reason: "qty_over_cap：不能凭空补满"},
      {turn_id: 103, seq: 3, kind: "resource", target: "幽灵资源", before: null, after: {qty: 1, unit: "份"}, reason: "模型编造", accepted: false, reject_reason: "unknown_item"},
      {turn_id: 103, seq: 4, kind: "resource", target: "雨水", before: null, after: "接了一盆", reason: "自由文本", accepted: true, reject_reason: ""},
      {turn_id: 103, seq: 5, kind: "scene", target: "营地", before: "", after: "雨更大了", reason: "场景", accepted: true, reject_reason: ""},
    ],
  };
}

function makePerformance(rounds: Round[], w: WorldState | null = world()): Performance {
  const last = rounds[rounds.length - 1];
  return {
    scene: {
      chapter: 3, place: "断粮后的临时营地", conflict: "补给只够撑过一个时段", mode: "simulation",
      difficulty: "default", cast: cards.map(c => ({...c, goal: "活下去", secret: "藏了半块饼", boundary: "不丢下同伴"})),
    } as Performance["scene"],
    summary: {
      id: last.id, root: 1, parent_id: null, number: last.id, place: "断粮后的临时营地",
      hook: "夜还长", end: last.end, mode: "simulation",
    },
    rounds,
    ...(w ? {world_state: w} : {}),
  };
}

async function mountSimulation(perf: Performance) {
  routeState.params = {id: "1"};
  routeState.query = {};
  apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
  apiMock.performance.mockResolvedValue(perf);
  const page = mount(TheatreView, {attachTo: document.body, global: {stubs: {RouterLink: true}}});
  await flushPromises();
  return page;
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "");
  apiMock.theatre.mockResolvedValue({...room, history: []});
  apiMock.performance.mockResolvedValue(makePerformance([simRound(101, 1)]));
  apiMock.playRound.mockResolvedValue(makePerformance([simRound(101, 1), simRound(102, 2)]));
  apiMock.previewCheck.mockResolvedValue({difficulty: 12, modifier: 0, need: 12, probability: 0.45, risk: "mid"});
  apiMock.checkOptions.mockResolvedValue({actor: "舟", known_actor: true, rules_source: "card", attributes: [], skills: []});
});

// ───────────────────────────────────────────────────────────────────────────
// 纯逻辑
// ───────────────────────────────────────────────────────────────────────────
describe("playSimulation 纯逻辑", () => {
  it("权威时段：新回合读 simulation.period/total_periods/previous_state；第 6 段 ended", () => {
    const rounds = [simRound(101, 1), simRound(102, 2), simRound(103, 3)];
    const clock = simulationClock(rounds);
    expect(clock.hasRounds).toBe(true);
    expect(clock.period).toBe(3);
    expect(clock.totalPeriods).toBe(6);
    expect(clock.authoritative).toBe(true);
    expect(clock.legacy).toBe(false);
    expect(clock.ended).toBe(false);
    expect(clock.sourceLabel).toBe("权威时段");
    expect(clock.label).toBe("第 3 / 6 时段");
    expect(clock.state).toBe("第3时段状态：营地还亮着");
    expect(clock.previousState).toBe("第2时段状态：营地还亮着");
    expect(clock.hasPreviousState).toBe(true);
    expect(simulationRoundInfo(rounds[0], 0).label).toBe("第 1 时段");
    expect(simulationRoundInfo(rounds[0], 0).note).toBe("");
    expect(simulationClock([simRound(106, 6)]).ended).toBe(true);
  });

  it("旧回合无 simulation：按 rounds 索引推 period，标旧记录按回合顺序，不称权威时段", () => {
    const rounds = [legacyRound(11, 0), legacyRound(12, 1), legacyRound(13, 2)];
    const clock = simulationClock(rounds);
    expect(clock.period).toBe(3);
    expect(clock.totalPeriods).toBe(SIMULATION_TOTAL_PERIODS);
    expect(clock.authoritative).toBe(false);
    expect(clock.legacy).toBe(true);
    expect(clock.sourceLabel).toBe(LEGACY_PERIOD_NOTE);
    expect(clock.label).toBe("第 3 / 6 段");
    expect(clock.previousState).toBe("");
    expect(clock.hasPreviousState).toBe(false);
    expect(clock.state).toBe("第3回合状态：营地还亮着");
    const info = simulationRoundInfo(rounds[2], 2);
    expect(info.label).toBe("第 3 段");
    expect(info.note).toBe("旧记录按回合顺序");
    // 旧记录 6 回合 → 推到末段即结束
    const six = [0, 1, 2, 3, 4, 5].map(i => legacyRound(20 + i, i));
    expect(simulationClock(six).ended).toBe(true);
  });

  it("六时段轴：真实 period/total，past/current/future 与标签正确；不造百分比", () => {
    const periods = simulationPeriods([simRound(101, 1), simRound(102, 2), simRound(103, 3)]);
    expect(periods).toHaveLength(6);
    expect(periods.map(p => p.period)).toEqual([1, 2, 3, 4, 5, 6]);
    expect(periods.map(p => p.state)).toEqual(["past", "past", "current", "future", "future", "future"]);
    expect(periods[2].label).toBe("第 3 时段");
    expect(periods[2].hasRound).toBe(true);
    expect(periods[3].hasRound).toBe(false);
    expect(periods[3].event).toBe("");
    expect(periods[3].moves).toEqual([]);

    const old = simulationPeriods([legacyRound(11, 0), legacyRound(12, 1)]);
    expect(old).toHaveLength(6);
    expect(old.map(p => p.label)).toEqual([1, 2, 3, 4, 5, 6].map(n => `第 ${n} 段`));
    expect(old[0].legacy).toBe(true);
    expect(old[0].note).toBe("旧记录按回合顺序");
    expect(old[2].moves).toEqual([]);
  });

  it("资源仪表：只读 objects；耗尽 / 数量未跟踪 / mixed 都不伪装成确定数字", () => {
    const list = simulationResources(world());
    expect(list.map(item => `${item.kind}:${item.name}`)).toEqual([
      "resource:水", "resource:灯油", "item:干粮", "item:旧地图", "item:药草",
    ]);
    const oil = list.find(i => i.name === "灯油")!;
    expect(oil.kindLabel).toBe("资源");
    expect(oil.qty).toBe(0);
    expect(oil.unit).toBe("罐");
    expect(oil.qtyText).toBe("0 罐");
    expect(oil.depleted).toBe(true);
    expect(oil.untracked).toBe(false);
    expect(oil.stateLabel).toBe("已耗尽");

    const water = list.find(i => i.name === "水")!;
    expect(water.qtyText).toBe("3 壶");
    expect(water.depleted).toBe(false);
    expect(water.stateLabel).toBe("已追踪");

    const map = list.find(i => i.name === "旧地图")!;
    expect(map.qty).toBeNull();
    expect(map.untracked).toBe(true);
    expect(map.qtyText).toBe("数量未跟踪");
    expect(map.detailText).toBe("纸页发黄");
    expect(map.stateLabel).toBe("数量未跟踪");

    const herb = list.find(i => i.name === "药草")!;
    expect(herb.qty).toBe(2);
    expect(herb.qtyText).toBe("2 把");
    expect(herb.untracked).toBe(true);
    expect(herb.stateLabel).toBe("数量未跟踪");
    expect(simulationResources(undefined)).toEqual([]);
    expect(simulationResources({version: "play-world-v1", objects: {}})).toEqual([]);
  });

  it("趋势：只取 accepted 且 after.qty 为数字的 item/resource；rejected 与自由文本不画", () => {
    const rounds = [simRound(101, 1), simRound(102, 2), simRound(103, 3)];
    const trend = simulationResourceTrend(world(), rounds);
    expect(trend.hasLedger).toBe(true);
    expect(trend.hasSeries).toBe(true);
    expect(trend.series.map(s => s.name)).toEqual(["灯油", "干粮"]);
    const oil = trend.series.find(s => s.name === "灯油")!;
    expect(oil.points.map(p => p.period)).toEqual([1, 2, 3]);
    expect(oil.points.map(p => p.qty)).toEqual([4, 2, 0]);
    expect(oil.points.map(p => p.qtyText)).toEqual(["4 罐", "2 罐", "0 罐"]);
    expect(oil.points.map(p => p.delta)).toEqual([1, -2, -2]);
    expect(oil.points.map(p => p.deltaText)).toEqual(["+1", "-2", "-2"]);
    expect(oil.points.map(p => p.periodLabel)).toEqual(["第 1 时段", "第 2 时段", "第 3 时段"]);
    expect(oil.points.every(p => p.authoritative && p.periodLabel.includes("时段"))).toBe(true);
    expect(oil.maxQty).toBe(4);

    const food = trend.series.find(s => s.name === "干粮")!;
    expect(food.points).toHaveLength(1);
    expect(food.points[0].period).toBe(2);
    expect(food.points[0].qtyText).toBe("1 包");
    expect(food.points[0].beforeText).toBe(""); // before=null → 不假设 0
    expect(food.points[0].delta).toBeNull();
    expect(food.points[0].deltaText).toBe("");

    const serialized = JSON.stringify(trend);
    expect(serialized).not.toContain("幽灵资源");
    expect(serialized).not.toContain("凭空补满");
    expect(serialized).not.toContain("99");
    expect(serialized).not.toContain("雨水");
    expect(trend.series.some(s => s.name === "雨水")).toBe(false);
  });

  it("趋势不补零造历史：没有账本记录的时段留空，不插 0 点", () => {
    const rounds = [simRound(101, 1), simRound(102, 2), simRound(103, 3)];
    const sparse: WorldState = {
      version: "play-world-v1", objects: {},
      ledger: [
        {turn_id: 101, seq: 1, kind: "resource", target: "灯油", before: null, after: {qty: 4, unit: "罐"}, reason: "起点", accepted: true, reject_reason: ""},
        {turn_id: 103, seq: 1, kind: "resource", target: "灯油", before: null, after: {qty: 1, unit: "罐"}, reason: "之后", accepted: true, reject_reason: ""},
      ],
    };
    const trend = simulationResourceTrend(sparse, rounds);
    const oil = trend.series[0];
    expect(oil.points.map(p => p.period)).toEqual([1, 3]);
    expect(oil.points.map(p => p.qty)).toEqual([4, 1]);
    expect(oil.points.some(p => p.qty === 0)).toBe(false);
  });

  it("旧回合趋势：按回合索引映射时段并标「旧记录按回合顺序」；未匹配账本保留真实 turn_id", () => {
    const rounds = [legacyRound(101, 0), legacyRound(102, 1), legacyRound(103, 2)];
    const trend = simulationResourceTrend(world(), rounds);
    const oil = trend.series.find(s => s.name === "灯油")!;
    expect(oil.points.map(p => p.period)).toEqual([1, 2, 3]);
    expect(oil.points.every(p => p.authoritative === false && p.legacy === true)).toBe(true);
    expect(oil.points[0].periodLabel).toBe(`第 1 段 · ${LEGACY_PERIOD_NOTE}`);
    expect(oil.points[0].periodLabel).not.toContain("权威");

    const unmatched: WorldState = {
      version: "play-world-v1", objects: {},
      ledger: [{turn_id: 999, seq: 1, kind: "item", target: "旧钥匙", before: null, after: {qty: 1, unit: "把"}, reason: "旧账", accepted: true, reject_reason: ""}],
    };
    const other = simulationResourceTrend(unmatched, rounds);
    expect(other.series[0].points[0].period).toBeNull();
    expect(other.series[0].points[0].periodLabel).toBe("记录 #999");
  });

  it("空态：缺账本 / 空账本 / 只有 rejected / 只有非结构化 → 明确空态，不造曲线", () => {
    const rounds = [simRound(101, 1)];
    const noLedger = simulationResourceTrend({version: "play-world-v1", objects: {}}, rounds);
    expect(noLedger.hasLedger).toBe(false);
    expect(noLedger.hasSeries).toBe(false);
    expect(noLedger.series).toEqual([]);
    expect(noLedger.emptyText).toBe(SIM_TREND_NO_LEDGER);

    const emptyLedger = simulationResourceTrend({version: "play-world-v1", objects: {}, ledger: []}, rounds);
    expect(emptyLedger.hasLedger).toBe(true);
    expect(emptyLedger.hasSeries).toBe(false);
    expect(emptyLedger.emptyText).toContain("还没有带结构化数量");

    const rejectedOnly: WorldState = {
      version: "play-world-v1", objects: {},
      ledger: [
        {turn_id: 101, seq: 1, kind: "resource", target: "幽灵资源", before: null, after: {qty: 9, unit: "份"}, reason: "编造", accepted: false, reject_reason: "unknown"},
        {turn_id: 101, seq: 2, kind: "resource", target: "雨水", before: null, after: "接了一盆", reason: "自由文本", accepted: true, reject_reason: ""},
      ],
    };
    const bad = simulationResourceTrend(rejectedOnly, rounds);
    expect(bad.hasLedger).toBe(true);
    expect(bad.hasSeries).toBe(false);
    expect(bad.skippedRejected).toBe(1);
    expect(JSON.stringify(bad)).not.toContain("幽灵资源");

    expect(simulationView(rounds, undefined).resources).toEqual([]);
    expect(simulationView(rounds, undefined).trend.hasLedger).toBe(false);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// SimulationConsole 组件
// ───────────────────────────────────────────────────────────────────────────
describe("SimulationConsole 组件", () => {
  function view(rounds: Round[] = [simRound(101, 1), simRound(102, 2), simRound(103, 3)], w: WorldState = world()) {
    return simulationView(rounds, w);
  }

  it("渲染六时段轴、状态对比、资源仪表、趋势与记录", () => {
    const wrapper = mount(SimulationConsole, {
      props: {view: view()},
      slots: {"state": '<div class="sim-state"><small>世界引擎状态</small>第3时段状态：营地还亮着</div>'},
    });
    expect(wrapper.get("[data-testid=simulation-console]").attributes("aria-label")).toBe("模拟六时段仪表盘");
    const clock = wrapper.get("[data-testid=simulation-clock]");
    expect(clock.text()).toContain("权威时段");
    expect(clock.text()).toContain("第 3 / 6 时段");
    const timeline = wrapper.get("[data-testid=simulation-timeline]");
    expect(timeline.findAll(".sim-period")).toHaveLength(6);
    expect(timeline.findAll(".sim-period").map(n => n.attributes("data-period"))).toEqual(["1", "2", "3", "4", "5", "6"]);
    const current = timeline.get(".sim-period.is-current");
    expect(current.attributes("data-period")).toBe("3");
    expect(current.attributes("aria-current")).toBe("step");
    expect(current.attributes("aria-label")).toContain("第 3 时段");
    expect(timeline.findAll(".sim-period.is-past")).toHaveLength(2);
    expect(timeline.findAll(".sim-period.is-future")).toHaveLength(3);

    const prev = wrapper.get("[data-testid=simulation-previous-state]");
    expect(prev.text()).toContain("上一时段状态");
    expect(prev.text()).toContain("第2时段状态：营地还亮着");
    const currentState = wrapper.get("[data-testid=simulation-current-state]");
    expect(currentState.text()).toContain("第3时段状态：营地还亮着");

    // 资源仪表：真实数字 + 单位 + 状态；没有 progressbar / 百分比
    const resources = wrapper.get("[data-testid=simulation-resources]");
    expect(resources.attributes("aria-label")).toBe("资源仪表");
    const oil = resources.get('[data-testid=sim-resource][data-name="灯油"]');
    expect(oil.attributes("data-kind")).toBe("resource");
    expect(oil.attributes("data-state")).toBe("已耗尽");
    expect(oil.text()).toContain("0 罐");
    expect(oil.text()).toContain("已耗尽");
    const water = resources.get('[data-testid=sim-resource][data-name="水"]');
    expect(water.text()).toContain("3 壶");
    expect(water.attributes("data-state")).toBe("已追踪");
    const mapItem = resources.get('[data-testid=sim-resource][data-name="旧地图"]');
    expect(mapItem.attributes("data-state")).toBe("数量未跟踪");
    expect(mapItem.text()).toContain("数量未跟踪");
    expect(mapItem.text()).toContain("纸页发黄");
    expect(resources.findAll("[role=progressbar]")).toHaveLength(0);
    expect(resources.text()).not.toContain("%");

    // 趋势：有数值、有 period 标签；rejected 不出现
    const trend = wrapper.get("[data-testid=simulation-trend]");
    const oilSeries = trend.get('[data-testid=trend-series][data-series="resource:灯油"]');
    const points = oilSeries.findAll("[data-testid=trend-point]");
    expect(points).toHaveLength(3);
    expect(points.map(n => n.attributes("data-period"))).toEqual(["1", "2", "3"]);
    expect(points.map(n => n.attributes("data-qty"))).toEqual(["4", "2", "0"]);
    expect(oilSeries.text()).toContain("4 罐");
    expect(oilSeries.text()).toContain("2 罐");
    expect(oilSeries.text()).toContain("0 罐");
    expect(oilSeries.text()).toContain("+1");
    expect(oilSeries.text()).toContain("-2");
    expect(trend.text()).toContain("只统计已生效（accepted）");
    expect(trend.text()).not.toContain("幽灵资源");
    expect(trend.text()).not.toContain("凭空补满");
    expect(trend.text()).not.toContain("99");
    expect(trend.text()).not.toContain("雨水");

    // 记录：事件 / 各角色行动 / consequence；未来时段只留「尚未推进」
    const records = wrapper.get("[data-testid=simulation-records]");
    expect(records.findAll("[data-testid=simulation-record]")).toHaveLength(3);
    expect(records.findAll("[data-testid=simulation-record-empty]")).toHaveLength(3);
    expect(records.text()).toContain("第1时段：暴雨压低了火苗");
    expect(records.text()).toContain("第3时段把湿柴往火里送");
    expect(records.text()).toContain("还能再撑一会儿。");
    expect(records.text()).toContain("第3时段后果：火堆矮了一截");
    expect(records.text()).toContain("尚未推进");
    expect(wrapper.text()).not.toContain("%");
    wrapper.unmount();
  });

  it("旧记录：标「旧记录按回合顺序」，不出现权威时段字样；previous_state 不编造", () => {
    const wrapper = mount(SimulationConsole, {
      props: {view: view([legacyRound(11, 0), legacyRound(12, 1), legacyRound(13, 2)])},
      slots: {"state": '<div class="sim-state"><small>世界引擎状态</small>第3回合状态：营地还亮着</div>'},
    });
    expect(wrapper.text()).toContain("旧记录按回合顺序");
    expect(wrapper.text()).not.toContain("权威时段");
    expect(wrapper.get("[data-testid=simulation-clock]").text()).toContain("第 3 / 6 段");
    expect(wrapper.get("[data-testid=simulation-legacy-note]").text()).toContain("由回合先后推导");
    expect(wrapper.get("[data-testid=simulation-previous-state]").text()).toContain("旧记录没有保存上一时段状态");
    // 时间轴标签用「段」
    expect(wrapper.get('[data-testid="sim-period-1"]').text()).toContain("段");
    // 记录也逐段标注旧记录
    expect(wrapper.get("[data-testid=simulation-records]").text()).toContain("旧记录按回合顺序");
    wrapper.unmount();
  });

  it("第 6 段结束：显示结束徽章；空账本/空资源给出明确空态，不补 0", () => {
    const rounds = [simRound(101, 1), simRound(102, 2), simRound(103, 3), simRound(104, 4), simRound(105, 5), simRound(106, 6)];
    const wrapper = mount(SimulationConsole, {
      props: {view: view(rounds, {version: "play-world-v1", objects: {}} as WorldState)},
      slots: {"state": '<div class="sim-state"><small>世界引擎状态</small>第6时段状态：营地还亮着</div>'},
    });
    expect(wrapper.get("[data-testid=simulation-ended]").text()).toBe("六个时段已走完");
    expect(wrapper.get("[data-testid=simulation-clock]").text()).toContain("第 6 / 6 时段");
    expect(wrapper.get("[data-testid=simulation-resources-empty]").text()).toContain("还没有可追踪的资源或道具");
    const empty = wrapper.get("[data-testid=simulation-trend-empty]");
    expect(empty.text()).toBe(SIM_TREND_NO_LEDGER);
    expect(wrapper.find("[data-testid=trend-point]").exists()).toBe(false);
    expect(wrapper.find("[data-testid=trend-series]").exists()).toBe(false);
    // 六个时段都已有回合 → 没有「尚未推进」空位
    expect(wrapper.findAll("[data-testid=simulation-record]")).toHaveLength(6);
    expect(wrapper.findAll("[data-testid=simulation-record-empty]")).toHaveLength(0);
    wrapper.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// TheatreView 模拟经营集成
// ───────────────────────────────────────────────────────────────────────────
describe("TheatreView 模拟器", () => {
  it("当前第 3 时段：mode-simulation、六时段轴、资源/趋势/记录、state 与 previous_state、模拟器导演文案", async () => {
    const perf = makePerformance([
      simRound(101, 1),
      simRound(102, 2),
      simRound(103, 3, {state: "灯油耗尽，火堆只剩暗红", simulation: {period: 3, total_periods: 6, previous_state: "营地只剩两罐灯油"}}),
    ]);
    const page = await mountSimulation(perf);
    expect(page.get(".theatre").classes()).toContain("mode-simulation");
    expect(page.find("[data-testid=simulation-console]").exists()).toBe(true);
    const clock = page.get("[data-testid=simulation-clock]");
    expect(clock.text()).toContain("权威时段");
    expect(clock.text()).toContain("第 3 / 6 时段");
    expect(page.findAll("[data-testid=simulation-timeline] .sim-period")).toHaveLength(6);
    expect(page.get("[data-testid=sim-period-3]").attributes("aria-current")).toBe("step");

    // 顶层 state 仍显示（旧 .sim-state 块通过 console 的 #state 插槽承接）
    const currentState = page.get("[data-testid=simulation-current-state]");
    expect(currentState.find(".sim-state").exists()).toBe(true);
    expect(currentState.text()).toContain("灯油耗尽，火堆只剩暗红");
    expect(page.get("[data-testid=simulation-previous-state]").text()).toContain("营地只剩两罐灯油");

    // 资源：灯油耗尽、数量未跟踪等都在
    expect(page.get('[data-testid=sim-resource][data-name="灯油"]').attributes("data-state")).toBe("已耗尽");
    expect(page.get('[data-testid=sim-resource][data-name="旧地图"]').attributes("data-state")).toBe("数量未跟踪");
    expect(page.find("[data-testid=simulation-resources-empty]").exists()).toBe(false);

    // 趋势：真实数值；rejected 不入图
    const oil = page.get('[data-testid=trend-series][data-series="resource:灯油"]');
    expect(oil.findAll("[data-testid=trend-point]").map(n => n.attributes("data-qty"))).toEqual(["4", "2", "0"]);
    expect(page.get("[data-testid=simulation-trend]").text()).not.toContain("幽灵资源");
    expect(page.get("[data-testid=simulation-trend]").text()).not.toContain("99");

    // 记录：当前第 3 时段 + 未来 3 个空位
    expect(page.findAll("[data-testid=simulation-record]")).toHaveLength(3);
    expect(page.findAll("[data-testid=simulation-record-empty]")).toHaveLength(3);
    expect(page.get("[data-testid=simulation-records]").text()).toContain("第3时段清点灯油");
    expect(page.get("[data-testid=simulation-records]").text()).toContain("第3时段后果：火堆矮了一截");

    // 模拟器语义：施加外部条件 / 推进一个时段；roles 仍在但锁定旁观；无扮演输入
    const director = page.get(".director");
    expect(director.text()).toContain("下一时段");
    expect(page.get(".director h3").text()).toBe("施加外部条件，推进一个时段");
    expect(director.text()).toContain("施加外部条件");
    expect(page.get(".controls .primary").text()).toContain("推进一个时段");
    expect(page.get(".controls .primary").attributes("disabled")).toBeUndefined();
    expect(page.find(".roles").exists()).toBe(true);
    expect(page.findAll(".roles button").every(b => b.attributes("disabled") !== undefined)).toBe(true);
    expect(page.get(".roles [aria-pressed=true]").text()).toBe("旁观");
    expect(page.get("[data-testid=roles-lock]").text()).toContain("模拟模式固定旁观");
    expect(page.find(".act").exists()).toBe(false);
    expect(page.get("[data-testid=play-warning]").text()).toContain("6 个时段");

    // 没有跑团/酒馆专属模块混入
    expect(page.find("[data-testid=tabletop-stage]").exists()).toBe(false);
    expect(page.find("[data-testid=tavern-salon]").exists()).toBe(false);
    expect(apiMock.previewCheck).not.toHaveBeenCalled();
    expect(apiMock.checkOptions).not.toHaveBeenCalled();

    // 推进：只发 event + parent_id，不带 player / move / declare
    apiMock.playRound.mockResolvedValue(makePerformance([
      simRound(101, 1), simRound(102, 2), simRound(103, 3),
      simRound(104, 4, {event: "暴雨冲垮了柴棚", state: "第4时段状态：火灭了", simulation: {period: 4, total_periods: 6, previous_state: "灯油耗尽，火堆只剩暗红"}}),
    ]));
    await page.get(".director input").setValue("暴雨冲垮了柴棚");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.playRound).toHaveBeenCalledTimes(1);
    const body = apiMock.playRound.mock.calls[0][1];
    expect(body.event).toBe("暴雨冲垮了柴棚");
    expect(body.parent_id).toBe(103);
    expect("player" in body).toBe(false);
    expect("move" in body).toBe(false);
    expect("declare" in body).toBe(false);
    expect(page.get("[data-testid=simulation-clock]").text()).toContain("第 4 / 6 时段");
    page.unmount();
  });

  it("第 6 时段结束（end=true）：显示真实结束、导演台与推进按钮都不再可用", async () => {
    const perf = makePerformance([simRound(101, 1), simRound(102, 2), simRound(103, 3), simRound(104, 4), simRound(105, 5), simRound(106, 6, {end: true, reason: "六个时段已结束"})]);
    const page = await mountSimulation(perf);
    const end = page.get("[data-testid=simulation-end]");
    expect(end.text()).toContain("第 6 / 6 时段已结束");
    expect(end.text()).toContain("本场落幕");
    expect(end.text()).toContain("六个时段已结束");
    expect(page.get("[data-testid=simulation-ended]").text()).toBe("六个时段已走完");
    expect(page.find(".director").exists()).toBe(false);
    expect(page.find(".controls .primary").exists()).toBe(false);
    expect(page.get(".engine-status").text()).toContain("本场落幕");
    page.unmount();
  });

  it("第 6 段但后端未置 end：仍按真实时段结束，不再让推进按钮可用（不编造结束原因）", async () => {
    const perf = makePerformance([simRound(101, 1), simRound(102, 2), simRound(103, 3), simRound(104, 4), simRound(105, 5), simRound(106, 6, {end: false, reason: ""})]);
    const page = await mountSimulation(perf);
    const end = page.get("[data-testid=simulation-end]");
    expect(end.text()).toContain("第 6 / 6 时段已结束");
    expect(end.text()).toContain("六个时段已走完，本轮模拟结束。");
    expect(page.find(".director").exists()).toBe(false);
    expect(page.find(".controls .primary").exists()).toBe(false);
    expect(page.get(".engine-status").text()).toContain("六时段已走完");
    page.unmount();
  });

  it("旧记录（无 simulation）：按回合顺序推时段，全界面不出现「权威时段」；previous_state 不补造", async () => {
    const perf = makePerformance([legacyRound(101, 0), legacyRound(102, 1), legacyRound(103, 2)], world());
    const page = await mountSimulation(perf);
    const console = page.get("[data-testid=simulation-console]");
    expect(console.text()).toContain("旧记录按回合顺序");
    expect(console.text()).not.toContain("权威时段");
    expect(page.get("[data-testid=simulation-legacy-note]").text()).toContain("第 3 / 6 段");
    expect(page.get("[data-testid=simulation-previous-state]").text()).toContain("旧记录没有保存上一时段状态");
    expect(page.get("[data-testid=simulation-current-state]").text()).toContain("第3回合状态：营地还亮着");
    // 旧记录的趋势点标注「旧记录按回合顺序」
    expect(page.get("[data-testid=simulation-trend]").text()).toContain("旧记录按回合顺序");
    // 模拟器语义仍生效（current 已开演、simulation）
    expect(page.get(".director h3").text()).toBe("施加外部条件，推进一个时段");
    expect(page.get("[data-testid=roles-lock]").text()).toContain("模拟模式固定旁观");
    page.unmount();
  });

  it("旧记录 6 段结束：按旧记录口径显示结束，不称权威时段", async () => {
    const rounds = [0, 1, 2, 3, 4, 5].map(i => legacyRound(30 + i, i));
    rounds[5].end = true;
    rounds[5].reason = "六个时段已结束";
    const page = await mountSimulation(makePerformance(rounds, world()));
    const end = page.get("[data-testid=simulation-end]");
    expect(end.text()).toContain("旧记录按回合顺序排到第 6 / 6 段");
    expect(end.text()).not.toContain("权威时段");
    expect(page.get("[data-testid=simulation-console]").text()).not.toContain("权威时段");
    expect(page.find(".director").exists()).toBe(false);
    page.unmount();
  });

  it("缺账本/缺资源：明确空态，不画趋势/数值；period 1 的上一时段状态为真实空态", async () => {
    const perf = makePerformance([simRound(101, 1)], {version: "play-world-v1", objects: {}, turn_count: 1} as WorldState);
    const page = await mountSimulation(perf);
    expect(page.get("[data-testid=simulation-trend-empty]").text()).toBe(SIM_TREND_NO_LEDGER);
    expect(page.find("[data-testid=trend-series]").exists()).toBe(false);
    expect(page.find("[data-testid=trend-point]").exists()).toBe(false);
    expect(page.get("[data-testid=simulation-resources-empty]").text()).toContain("还没有可追踪的资源或道具");
    expect(page.find("[data-testid=sim-resource]").exists()).toBe(false);
    expect(page.get("[data-testid=simulation-previous-state]").text()).toContain("第一时段，没有上一时段状态");
    expect(page.get("[data-testid=simulation-records]").findAll("[data-testid=simulation-record-empty]")).toHaveLength(5);
    // 当前 state 仍显示
    expect(page.get("[data-testid=simulation-current-state]").text()).toContain("第1时段状态：营地还亮着");
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// 源码 / 移动端 CSS
// ───────────────────────────────────────────────────────────────────────────
describe("模拟模式接入与移动端 CSS 关键规则", () => {
  const view = READ("src/views/TheatreView.vue");
  const consoleSource = READ("src/components/play/modes/SimulationConsole.vue");
  const util = READ("src/utils/playSimulation.ts");

  it("TheatreView 接入：mode-simulation、SimulationConsole、simulationView/Ended/Ending、旧 .sim-state 保留", () => {
    expect(view).toContain("'mode-'+activeMode");
    expect(view).toContain("SimulationConsole");
    expect(view).toContain("simulationView");
    expect(view).toContain("simulationEnded");
    expect(view).toContain("simulationEnding");
    expect(view).toContain("simulation-end");
    expect(view).toContain("推进一个时段");
    expect(view).toContain("施加外部条件");
    expect(view).toContain("连推三个时段");
    expect(view).toContain('class="sim-state"');
    expect(view).toContain("{{last.state || stateHint}}");
    expect(view).toMatch(/\.theatre\.mode-simulation\{[^}]*--accent:/);
    expect(view).toContain(".theatre.mode-simulation .stage");
    expect(view).not.toMatch(/Math\.random/);
  });

  it("SimulationConsole：六时段轴、aria-current、真实数值与空态；不出现假百分比进度条", () => {
    for (const token of [
      "simulation-console", "simulation-clock", "simulation-timeline", "simulation-state",
      "simulation-previous-state", "simulation-current-state", "simulation-resources",
      "simulation-trend", "simulation-records", "simulation-ended", "aria-current",
      "trend-point", "data-qty", "simulation-resources-empty", "simulation-trend-empty",
      "旧记录按回合顺序",
    ]) {
      expect(consoleSource).toContain(token);
    }
    expect(consoleSource).not.toContain("role=\"progressbar\"");
    expect(consoleSource).not.toContain("Math.random");
    // 「权威时段」只来自计算视图的 sourceLabel，不写死在模板
    expect(consoleSource).toContain("view.sourceLabel");
    expect(util).toContain("entry.accepted !== true");
    expect(util).toContain("afterData.qty");
    expect(util).toContain("旧记录按回合顺序");
    // 旧数据绝不被工具层称为权威时段：只有 authoritative 才输出「权威时段」
    expect(util).toContain('last.authoritative ? "权威时段" : LEGACY_PERIOD_NOTE');
    expect(util).not.toMatch(/Math\.random/);
  });

  it("移动端不溢出：min-width:0 / wrap / 六列 minmax(0,1fr) / 单列状态 / 按钮≥40px / reduced-motion", () => {
    expect(consoleSource).toContain("min-width:0");
    expect(consoleSource).toContain("flex-wrap:wrap");
    expect(consoleSource).toContain("overflow-wrap:anywhere");
    expect(consoleSource).toContain("grid-template-columns:repeat(6,minmax(0,1fr))");
    expect(consoleSource).toMatch(/@media\(max-width:760px\)/);
    expect(consoleSource).toMatch(/@media\(prefers-reduced-motion:reduce\)/);
    expect(consoleSource).toMatch(/@media\(max-width:760px\)\{[\s\S]*?\.sim-states\{grid-template-columns:minmax\(0,1fr\)\}/);
    expect(consoleSource).toMatch(/\.sim-point\{[^}]*min-width:0/);
    // 现有页面在 760px 下：推进/连演按钮 42px、roles 40px（≥40px）
    expect(view).toContain(".buttons .btn{min-height:42px}");
    expect(view).toContain(".roles button{padding:7px 14px;min-height:40px}");
    expect(view).toContain(".theatre.mode-tavern .outcome,.theatre.mode-simulation .outcome{gap:10px}");
  });
});
