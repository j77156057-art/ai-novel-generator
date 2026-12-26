/**
 * upgrade3 文游前端验收（独立验证，不复用既有测试的断言口径）。
 *
 * 覆盖：
 * ① `/play/:sid` 真读这一局（playSession.performance；不回落 lobby.history[0]）
 * ② session.mode 初始化与 sealed 只读；会话存档点标签用「第 N 回」
 * ③ declared 可达性不再 fallback 全联通
 * ④ 引擎账本 accepted / rejected 渲染（无 [object Object]；被拒不伪装生效）；旧数据回退标注
 * ⑤ 模式/扮演前置校验（warning + 禁用开演；开演后角色锁定）
 * ⑥ tabletop 检定预告 previewCheck 接线、风险文案与失败提示；难度四档随 opening 发送
 * ⑦ PlaceMap 真节点图：坐标、详情、预算、移动 reason
 * ⑧ PlayHub 邀入 query 保留 / 中文模式标签 / 节点文案 / 错误 role=alert；既有回归
 * ⑨ 源码级：characterSeal / sceneBackdrop 在 TheatreView 使用、单一 h1、沉浸开关
 */
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

import TheatreView from "@/views/TheatreView.vue";
import PlayHub from "@/views/PlayHub.vue";
import PlaceMap from "@/components/play/PlaceMap.vue";
import ItemGrid from "@/components/play/ItemGrid.vue";
import type {
  CastMember, Lobby, Performance, PlayGenreSpec, PlaySession, Recollection, Round,
  TheatreRecord, WorldPlaces, WorldState,
} from "@/api/theatre";
import {
  changedItemTarget, formatStateValue, modeWarning, roundProgress, turnLedger,
  type TurnLedgerView,
} from "@/utils/playStage";
import {budgetPercent, budgetText, mapEdgeViews, mapNodeViews, reachablePlaces} from "@/utils/playMap";
import {cssBackdrop, formatPercent, formatSigned, riskLabel} from "@/utils/playVisual";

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
  playSession: vi.fn(),
  bindPlaySession: vi.fn(),
  addPlayCheckpoint: vi.fn(),
  playSessions: vi.fn(),
  createPlaySession: vi.fn(),
  sealPlaySession: vi.fn(),
}));
vi.mock("@/api/client", () => ({api: apiMock, ApiError: class ApiError extends Error {}}));

enableAutoUnmount(afterEach);

const ROOT = resolve(__dirname, "../..");
const READ = (rel: string) => readFileSync(resolve(ROOT, rel), "utf-8");

const cards = ["舟", "明", "舟"].map((name, i) => ({
  key: "k" + i, version: "v" + i, source: i === 2 ? "设定卡" : "角色卡", name,
  debut: i === 1 ? 3 : 1, profile: {identity: "身份" + i, speech: "私有语气" + i},
}));
const room: Lobby = {title: "旧港", short: false, cards, places: [], history: [], before: null, limit: 20};

function round(id = 1, over: Partial<Round> = {}): Round {
  return {
    id, player: null, event: "落雨" + id,
    moves: [
      {name: "明", action: "放下杯子", speech: "等一下", leave: false},
      {name: "舟", action: "站起身", speech: "", leave: false},
    ],
    memories: [{name: "舟", belief: "说谎", intent: "找证据"}],
    consequence: "茶水溢出", hook: "未解之谜", end: false, reason: "",
    ...over,
  };
}

interface PerfOptions {
  mode?: "scene"|"adventure"|"tavern"|"tabletop"|"simulation";
  place?: string;
  chapter?: number;
  rounds?: Round[];
  summary?: Partial<TheatreRecord>;
  world_state?: WorldState;
  recollections?: Recollection[];
  scene?: Partial<Performance["scene"]>;
}
function makePerformance(id = 1, opts: PerfOptions = {}): Performance {
  const cast: CastMember[] = cards.slice(0, 2).map(c => ({
    ...c, goal: "拉拢", secret: "未寄出的信", boundary: "隐忍",
  }));
  const scene = {
    chapter: opts.chapter ?? 3,
    place: opts.place ?? "旧港",
    conflict: "误会",
    mode: opts.mode ?? "scene",
    cast,
    ...(opts.scene || {}),
  } as Performance["scene"];
  const summary: TheatreRecord = {
    id, root: 1, parent_id: id === 1 ? null : id - 1,
    number: opts.summary?.number ?? id, place: opts.place ?? "旧港",
    hook: "未解之谜", end: false, mode: opts.mode ?? "scene", ...(opts.summary || {}),
  };
  return {
    scene, summary,
    rounds: opts.rounds ?? [round(id)],
    ...(opts.world_state ? {world_state: opts.world_state} : {}),
    ...(opts.recollections ? {recollections: opts.recollections} : {}),
  };
}

function makeSession(over: Partial<PlaySession> = {}): PlaySession {
  return {
    id: 11, genre: "theatre", mode: "scene", title: "北港夜话", root_id: 5,
    status: "active", turn_count: 1, last_turn_id: 5, checkpoints: [],
    created_at: "2026-12-26T00:00:00Z", sealed_at: null, ...over,
  };
}

function makePlaces(over: Partial<WorldPlaces> = {}): WorldPlaces {
  return {
    current: "北港",
    adjacency: "declared",
    spent: 2,
    budget: 5,
    origin: "card",
    moves: [],
    nodes: {
      北港: {location: "渡口", time: "黄昏", atmosphere: "潮湿", senses: "浪声与铁链", card_id: 1, neighbors: ["码头", "码头"], origin: "card"},
      码头: {location: "石阶码头", time: "入夜", atmosphere: "起雾", senses: "汽笛", card_id: 2, neighbors: ["北港"], origin: "card"},
      灯塔: {location: "远岸灯塔", time: "深夜", atmosphere: "孤寂", senses: "风声", card_id: 3, neighbors: [], origin: "card"},
    },
    ...over,
  };
}

function setRoute(id: string, sid?: string, query: Record<string, string> = {}) {
  routeState.params = {id, ...(sid ? {sid} : {})};
  routeState.query = query;
}

async function mountTheatre(id = "1", sid?: string, query: Record<string, string> = {}) {
  setRoute(id, sid, query);
  const page = mount(TheatreView, {attachTo: document.body, global: {stubs: {RouterLink: true}}});
  await flushPromises();
  return page;
}

function wait(ms = 140) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "");
  setRoute("1");
  apiMock.theatre.mockResolvedValue({...room, history: []});
  apiMock.performance.mockImplementation(async (_pid: number, id: number) => makePerformance(id));
  apiMock.playRound.mockImplementation(async () => makePerformance(2));
  apiMock.previewCheck.mockResolvedValue({difficulty: 15, modifier: 2, need: 13, probability: 0.4, risk: "high"});
  apiMock.playSession.mockResolvedValue({session: makeSession(), performance: null});
  apiMock.bindPlaySession.mockImplementation(async (_pid: number, sid: number, rootId: number) => ({
    session: makeSession({id: sid, root_id: rootId}),
  }));
  apiMock.addPlayCheckpoint.mockImplementation(async (_pid: number, sid: number, turnId: number, label: string) => ({
    session: makeSession({id: sid, checkpoints: [{turn_id: turnId, label, created_at: "2026-12-26T00:00:00Z"}]}),
  }));
});

// ───────────────────────────────────────────────────────────────────────────
// ① /play/:sid 真读这一局
// ───────────────────────────────────────────────────────────────────────────
describe("① /play/:sid 真读这一局", () => {
  it("用 playSession.performance 作为 current，不回落 lobby.history[0]", async () => {
    const lobbyLatest = makePerformance(99, {place: "大厅最新的旧事"});
    apiMock.theatre.mockResolvedValue({...room, history: [lobbyLatest.summary]});
    const real = makePerformance(5, {
      mode: "adventure", place: "雾港", chapter: 4,
      rounds: [round(5, {player: "舟", event: "雾里有人招手"})],
    });
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, genre: "adventure", mode: "adventure", root_id: 5, turn_count: 1, last_turn_id: 5}),
      performance: real,
    });
    const page = await mountTheatre("1", "11");
    expect(apiMock.playSession).toHaveBeenCalledWith(1, 11);
    expect(apiMock.performance).not.toHaveBeenCalled();
    expect(page.get(".scene-title").text()).toBe("雾港");
    expect(page.text()).toContain("雾里有人招手");
    expect(page.get(".current").text()).not.toContain("大厅最新的旧事");
    // session.mode 初始化：adventure → 角色锁定在舟
    expect(page.get(".hero-tags").text()).toContain("文字冒险");
    expect(page.text()).toContain("开演后需持续扮演同一人");
    page.unmount();
  });

  it("这一局还没有 performance 时停在开场，绝不拿大厅历史顶替", async () => {
    const lobbyLatest = makePerformance(99, {place: "大厅最新的旧事"});
    apiMock.theatre.mockResolvedValue({...room, history: [lobbyLatest.summary]});
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, mode: "tavern", root_id: null, turn_count: 0, last_turn_id: null}),
      performance: null,
    });
    const page = await mountTheatre("1", "11");
    expect(apiMock.performance).not.toHaveBeenCalled();
    expect(page.find(".setting").exists()).toBe(true);
    expect(page.find(".scene-title").exists()).toBe(false);
    expect(page.find(".current").exists()).toBe(false);
    expect(page.get(".setting").text()).not.toContain("大厅最新的旧事");
    // session.mode = tavern 初始化开场模式
    expect(page.get(".mode-card.selected").text()).toContain("酒馆");
    page.unmount();
  });

  it("session 404 / 错误显示可见 alert，不吞、不回退", async () => {
    apiMock.theatre.mockResolvedValue({...room, history: [makePerformance(99).summary]});
    apiMock.playSession.mockRejectedValue(new Error("找不到这一局"));
    const page = await mountTheatre("1", "404");
    expect(apiMock.performance).not.toHaveBeenCalled();
    const alert = page.get("[role=alert]");
    expect(alert.text()).toContain("读取这一局失败");
    expect(alert.text()).toContain("找不到这一局");
    expect(page.find("[data-testid=session-error]").exists()).toBe(true);
    // 错误态不显示开场表单，避免误开新场
    expect(page.find(".setting").exists()).toBe(false);
    page.unmount();
  });

  it("首次成功回合后 bind 到这一局（hasSession 才发 bind）", async () => {
    apiMock.theatre.mockResolvedValue({...room, history: []});
    apiMock.playSession.mockResolvedValue({session: makeSession({id: 11, mode: "scene", root_id: null}), performance: null});
    const page = await mountTheatre("1", "11");
    await page.findAll(".pick")[0].trigger("click");
    await page.findAll(".pick")[1].trigger("click");
    await page.get(".place input[type=number]").setValue(3);
    await page.get(".place input:not([type])").setValue("旧港");
    await page.get(".setting textarea").setValue("桥断了");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.bindPlaySession).toHaveBeenCalledWith(1, 11, 1);
    expect(page.find("[data-testid=binding-error]").exists()).toBe(false);
    page.unmount();
  });

  it("bind 失败给可见告警、不吞，本回保留且可重试绑定", async () => {
    apiMock.theatre.mockResolvedValue({...room, history: []});
    apiMock.playSession.mockResolvedValue({session: makeSession({id: 11, mode: "scene", root_id: null}), performance: null});
    apiMock.bindPlaySession.mockRejectedValueOnce(new Error("这场排演已经属于另一局"));
    const page = await mountTheatre("1", "11");
    await page.findAll(".pick")[0].trigger("click");
    await page.findAll(".pick")[1].trigger("click");
    await page.get(".place input[type=number]").setValue(3);
    await page.get(".place input:not([type])").setValue("旧港");
    await page.get(".setting textarea").setValue("桥断了");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    const alert = page.get("[data-testid=binding-error]");
    expect(alert.text()).toContain("未能绑定");
    expect(alert.text()).toContain("这场排演已经属于另一局");
    // 本回仍然保留可见
    expect(page.find(".scene-title").exists()).toBe(true);
    // 重试绑定成功 → 告警消失
    await alert.find("button").trigger("click");
    await flushPromises();
    expect(apiMock.bindPlaySession).toHaveBeenCalledTimes(2);
    expect(page.find("[data-testid=binding-error]").exists()).toBe(false);
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ② session.mode / sealed 只读 / 存档点标签
// ───────────────────────────────────────────────────────────────────────────
describe("② session 模式与封存只读", () => {
  it("session.mode=tabletop 初始化开场：跑团选中 + 四档难度默认标准", async () => {
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, genre: "tabletop", mode: "tabletop", root_id: null}),
      performance: null,
    });
    const page = await mountTheatre("1", "11");
    expect(page.get(".mode-card.selected").text()).toContain("跑团");
    expect(page.findAll(".difficulty-card")).toHaveLength(4);
    expect(page.get(".difficulty-card.selected").text()).toContain("标准");
    expect(page.findAll(".difficulty-card").map(n => n.text())).toEqual([
      "标准", "轻松", "困难", "残酷",
    ]);
    expect(page.findAll(".difficulty-detail").map(n => n.text())).toEqual([
      "按规则默认", "检定更宽松", "检定更严苛", "容错最低",
    ]);
    await page.findAll(".difficulty-card")[3].trigger("click");
    expect(page.get(".difficulty-card.selected").text()).toContain("残酷");
    page.unmount();
  });

  it("sealed：显示「本局已封存，只读回看」，隐藏导演台、禁用存档与重演", async () => {
    const perf = makePerformance(5, {mode: "scene"});
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, status: "sealed", root_id: 5, sealed_at: "2026-12-26T01:00:00Z"}),
      performance: perf,
    });
    const page = await mountTheatre("1", "11");
    expect(page.get("[data-testid=sealed-banner]").text()).toContain("本局已封存，只读回看");
    expect(page.find(".director").exists()).toBe(false);
    expect(page.find(".controls .primary").exists()).toBe(false);
    const mark = page.get("[data-testid=mark-checkpoint]");
    expect(mark.attributes("disabled")).toBeDefined();
    const restage = page.findAll("aside .list > .btn").find(b => b.text().includes("调整开场再演"))!;
    expect(restage.attributes("disabled")).toBeDefined();
    // 只读仍可回看正文
    expect(page.get(".scene-title").text()).toBe("旧港");
    page.unmount();
  });

  it("普通落幕只说「本场落幕」，不写成「本局已封存」", async () => {
    const perf = makePerformance(5, {rounds: [round(5, {end: true, reason: "已达回合上限"})]});
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    expect(page.text()).toContain("本场落幕");
    expect(page.text()).not.toContain("本局已封存");
    expect(page.find(".director").exists()).toBe(false);
    page.unmount();
  });

  it("存档点 label 用「第 N 回」（summary.number），不是 turn_id", async () => {
    const perf = makePerformance(11, {summary: {number: 3}});
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, root_id: 11, turn_count: 3, last_turn_id: 11}),
      performance: perf,
    });
    const page = await mountTheatre("1", "11");
    await page.get("[data-testid=mark-checkpoint]").trigger("click");
    await flushPromises();
    expect(apiMock.addPlayCheckpoint).toHaveBeenCalledWith(1, 11, 11, "第 3 回");
    expect(apiMock.addPlayCheckpoint.mock.calls[0][3]).not.toBe("第 11 回");
    expect(page.get("[data-testid=checkpoints]").text()).toContain("第 3 回");
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ③ 可达性
// ───────────────────────────────────────────────────────────────────────────
describe("③ declared 可达性（不再 fallback 全联通）", () => {
  it("纯逻辑：declared 只看当前节点 neighbors 且过滤不存在节点；空就空；fallback 才全联通", () => {
    const declared = makePlaces();
    expect(reachablePlaces(declared)).toEqual(["码头"]);

    const empty = makePlaces({
      nodes: {
        北港: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: [], origin: "card"},
        码头: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: ["北港"], origin: "card"},
        灯塔: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: [], origin: "card"},
      },
    });
    expect(reachablePlaces(empty)).toEqual([]);
    expect(reachablePlaces(makePlaces({adjacency: "fallback_fully_connected"}))).toEqual(["北港", "灯塔", "码头"].filter(n => n !== "北港"));
    expect(reachablePlaces(null)).toEqual([]);
    // 节点 neighbors 含不存在节点：过滤
    expect(reachablePlaces(makePlaces({
      nodes: {
        北港: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: ["码头", "幽灵地点"], origin: "card"},
        码头: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: ["北港"], origin: "card"},
      },
    }))).toEqual(["码头"]);
  });

  it("渲染：declared 下非邻居节点锁定不可点，chip 不出现未可达地点", async () => {
    const perf = makePerformance(5, {world_state: {version: "play-world-v1", objects: {}, turn_id: 2, turn_count: 1} as any});
    const places = makePlaces();
    perf.world_state = {version: "play-world-v1", objects: {}, places, turn_count: 1};
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    const map = page.get("[data-testid=places-panel]");
    const nodes = map.findAll(".node");
    expect(nodes.map(n => n.attributes("data-name"))).toEqual(["北港", "灯塔", "码头"]);
    const locked = map.findAll(".node.is-locked").map(n => n.attributes("data-name"));
    expect(locked).toEqual(["灯塔"]);
    expect(map.get('.node[data-name="灯塔"]').attributes("disabled")).toBeDefined();
    expect(map.get('.node[data-name="灯塔"]').attributes("aria-disabled")).toBe("true");
    expect(map.get('.node[data-name="码头"]').attributes("disabled")).toBeUndefined();
    expect(map.findAll("[data-testid=place-chip]").map(n => n.text())).toEqual(["去码头"]);
    expect(map.get(".node.is-current").attributes("aria-current")).toBe("location");
    page.unmount();
  });

  it("declared 且当前节点没有邻居时：没有任何可达 chip，不兜底全联通", async () => {
    const perf = makePerformance(5);
    perf.world_state = {
      version: "play-world-v1", objects: {}, turn_count: 1,
      places: makePlaces({
        nodes: {
          北港: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: [], origin: "card"},
          码头: {location: "", time: "", atmosphere: "", senses: "", card_id: null, neighbors: ["北港"], origin: "card"},
        },
      }),
    };
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    expect(page.findAll("[data-testid=place-chip]")).toHaveLength(0);
    expect(page.findAll("[data-testid=places-panel] .node.is-locked").map(n => n.attributes("data-name"))).toEqual(["码头"]);
    expect(page.get("[data-testid=places-panel]").text()).toContain("当前没有可直达的相邻地点");
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ④ 引擎账本
// ───────────────────────────────────────────────────────────────────────────
describe("④ 状态变化读引擎账本", () => {
  const ledgerWorld = (): WorldState => ({
    version: "play-world-v1",
    turn_count: 2,
    objects: {
      item: {
        旧船票: {after: {name: "旧船票", qty: 2, unit: "张", owner: "秋"}, reason: "捡到", turn_id: 5, seq: 1},
      },
      character: {
        舟: {after: {name: "舟", attributes: {体魄: 14}, skills: {潜行: 2}}, reason: "成长", turn_id: 5, seq: 2},
      },
    },
    ledger: [
      {turn_id: 5, seq: 1, kind: "item", target: "旧船票", before: "1张", after: {name: "旧船票", qty: 2, unit: "张", owner: "秋"}, reason: "捡到", accepted: true, reject_reason: ""},
      {turn_id: 5, seq: 2, kind: "character", target: "舟", before: null, after: {name: "舟", attributes: {体魄: 14}, skills: {潜行: 2}}, reason: "成长", accepted: true, reject_reason: ""},
      {turn_id: 5, seq: 0, kind: "item", target: "幽灵钥匙", before: null, after: "一把钥匙", reason: "模型编造", accepted: false, reject_reason: "unknown_item：道具卡与既有状态里都没有「幽灵钥匙」"},
      {turn_id: 4, seq: 1, kind: "scene", target: "旧港", before: "", after: "上一回的夜色", reason: "旧账", accepted: true, reject_reason: ""},
    ],
  });

  it("纯逻辑：按 turn_id 过滤，accepted/rejected 分开；对象/数值归一不含 [object Object]", () => {
    const view = turnLedger(ledgerWorld(), round(5, {changes: [{kind: "item", target: "模型声明物", before: "", after: "不该出现", reason: "旧字段"}]}));
    expect(view.origin).toBe("ledger");
    expect(view.accepted.map(r => r.target)).toEqual(["旧船票", "舟"]);
    expect(view.rejected.map(r => r.target)).toEqual(["幽灵钥匙"]);
    expect(view.accepted[1].after).toContain("属性 体魄 14");
    expect(view.accepted[1].after).toContain("技能 潜行 2");
    expect(view.accepted[0].after).toBe("2张 · 秋");
    expect(view.rejected[0].rejectReason).toContain("unknown_item");
    expect(changedItemTarget(view)).toBe("旧船票");
    expect(JSON.stringify(view)).not.toContain("[object Object]");
    expect(formatStateValue({attributes: {体魄: 14}, skills: {机敏: 2}})).toBe("属性 体魄 14；技能 机敏 2");
    expect(formatStateValue({name: "秋", attributes: {体魄: 16}})).toBe("属性 体魄 16");
    expect(formatStateValue({name: "旧船票", qty: 0, unit: "张", depleted: true})).toBe("0张（已用尽）");
    expect(formatStateValue(null)).toBe("");
  });

  it("渲染：已生效进「已生效」，被拒进「未生效」带 reject_reason，绝不混入已生效", async () => {
    const perf = makePerformance(5, {
      world_state: ledgerWorld(),
      rounds: [round(5, {changes: [{kind: "item", target: "模型声明物", before: "", after: "不该出现", reason: "旧字段"}]})],
    });
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    const accepted = page.get("[data-testid=ledger-accepted]");
    const rejected = page.get("[data-testid=ledger-rejected]");
    expect(accepted.text()).toContain("旧船票");
    expect(accepted.text()).toContain("2张 · 秋");
    expect(accepted.text()).toContain("属性 体魄 14");
    expect(accepted.text()).toContain("技能 潜行 2");
    expect(accepted.text()).not.toContain("幽灵钥匙");
    expect(rejected.text()).toContain("幽灵钥匙");
    expect(rejected.text()).toContain("未生效");
    expect(rejected.text()).toContain("unknown_item");
    expect(page.find("[data-testid=ledger-rejected-row]").attributes("data-accepted")).toBe("false");
    // 账本存在时，旧 changes 不再作为兜底出现
    expect(page.find("[data-testid=ledger-fallback]").exists()).toBe(false);
    expect(page.text()).not.toContain("模型声明物");
    expect(page.text()).not.toContain("[object Object]");
    expect(page.text()).not.toContain("上一回的夜色");
    // 本轮 item target 传给 ItemGrid 高亮；数值存在时渲染 StatPanel
    expect(page.get(".item-card.is-highlight").attributes("data-name")).toBe("旧船票");
    expect(page.findAll("[data-testid=stat-panel]").length).toBeGreaterThanOrEqual(1);
    page.unmount();
  });

  it("旧数据没有 ledger：退回 last.changes 但明确标注「模型声明（未经引擎核对）」，对象也不出 [object Object]", async () => {
    const legacy: WorldState = {version: "play-world-v1", objects: {}, turn_count: 1};
    const perf = makePerformance(8, {
      world_state: legacy,
      rounds: [round(8, {
        changes: [
          {kind: "character", target: "秋", before: "旧伤", after: {name: "秋", attributes: {体魄: 16}} as any, reason: "旧数据"},
          {kind: "item", target: "旧船票", before: "一张", after: "两张", reason: "捡到"},
        ],
      })],
    });
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    const fallback = page.get("[data-testid=ledger-fallback]");
    expect(fallback.text()).toContain("模型声明（未经引擎核对）");
    expect(fallback.text()).toContain("属性 体魄 16");
    expect(fallback.text()).toContain("旧船票");
    expect(fallback.text()).toContain("模型声明");
    expect(page.find("[data-testid=ledger-accepted]").exists()).toBe(false);
    expect(page.find("[data-testid=ledger-rejected]").exists()).toBe(false);
    expect(page.text()).not.toContain("[object Object]");
    // 旧 changes 不是「已生效」：不渲染已生效区
    expect(page.text()).not.toContain("状态变化 · 已生效");
    page.unmount();
  });

  it("没有结构化数值时不渲染空 StatPanel /「数值」卡；同名 item/resource 不撞 key 且都能渲染", async () => {
    const world: WorldState = {
      version: "play-world-v1", turn_count: 1,
      objects: {
        character: {秋: {after: {name: "秋", status: "在场"}, reason: "", turn_id: 5, seq: 1}},
        item: {灯油: {after: {name: "灯油", qty: 2, unit: "罐"}, reason: "", turn_id: 5, seq: 2}},
        resource: {灯油: {after: {name: "灯油", qty: 1, unit: "罐", owner: "秋"}, reason: "", turn_id: 5, seq: 3}},
      },
      ledger: [],
    };
    const perf = makePerformance(5, {world_state: world});
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    expect(page.find("[data-testid=stat-panel]").exists()).toBe(false);
    expect(page.get(".state-dashboard").text()).not.toContain("数值");
    expect(page.findAll(".item-card")).toHaveLength(2);
    expect(page.findAll('.item-card[data-name="灯油"]')).toHaveLength(2);
    expect(page.findAll('.item-card[data-name="灯油"]').map(n => n.attributes("data-kind"))).toEqual(["item", "resource"]);
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ⑤ 模式 / 扮演前置校验与角色锁
// ───────────────────────────────────────────────────────────────────────────
describe("⑤ 模式/扮演前置校验", () => {
  it("纯逻辑：玩家模式需要扮演者；simulation 必须旁观；开演后需持续同一人；scene 可旁观", () => {
    const cast = ["舟", "明"];
    expect(modeWarning({mode: "adventure", player: "", castNames: cast})).toContain("需要先选择你要扮演的角色");
    expect(modeWarning({mode: "tabletop", player: "", castNames: cast})).toContain("扮演");
    expect(modeWarning({mode: "tavern", player: "", castNames: cast})).toContain("扮演");
    expect(modeWarning({mode: "adventure", player: "舟", castNames: cast})).toBe("");
    expect(modeWarning({mode: "tabletop", player: "明", castNames: cast})).toBe("");
    expect(modeWarning({mode: "simulation", player: "", castNames: cast})).toBe("");
    expect(modeWarning({mode: "simulation", player: "舟", castNames: cast})).toContain("必须旁观");
    expect(modeWarning({mode: "scene", player: "", castNames: cast})).toBe("");
    expect(modeWarning({mode: "scene", player: "舟", castNames: cast})).toBe("");
    expect(modeWarning({mode: "adventure", player: "舟", castNames: cast, started: true, firstPlayer: "明"})).toContain("持续扮演");
    expect(modeWarning({mode: "adventure", player: "舟", castNames: cast, started: true, firstPlayer: "舟"})).toBe("");
  });

  it("开场选冒险/跑团但没选扮演者：warning 明确提示且禁用开演；不会发 422", async () => {
    const page = await mountTheatre();
    await page.findAll(".pick")[0].trigger("click");
    await page.findAll(".pick")[1].trigger("click");
    await page.get(".place input[type=number]").setValue(3);
    await page.get(".place input:not([type])").setValue("旧港");
    await page.get(".setting textarea").setValue("桥断了");
    const adventure = page.findAll(".mode-card").find(n => n.text().includes("冒险"))!;
    await adventure.trigger("click");
    const warning = page.get("[data-testid=play-warning]").text();
    expect(warning).toContain("扮演");
    expect(page.get(".controls .primary").attributes("disabled")).toBeDefined();
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.playRound).not.toHaveBeenCalled();

    // 选了扮演者 + 行动后可以开演
    const playBtn = page.findAll(".roles button").find(b => b.text() === "扮演舟")!;
    await playBtn.trigger("click");
    await page.get(".act input").setValue("推门进去");
    expect(page.get(".controls .primary").attributes("disabled")).toBeUndefined();

    // 切到模拟：已扮演舟 → 必须旁观，warning + 禁用
    const simulation = page.findAll(".mode-card").find(n => n.text().includes("模拟"))!;
    await simulation.trigger("click");
    expect(page.get("[data-testid=play-warning]").text()).toContain("旁观");
    expect(page.get(".controls .primary").attributes("disabled")).toBeDefined();
    await page.findAll(".roles button").find(b => b.text() === "旁观")!.trigger("click");
    expect(page.get("[data-testid=play-warning]").text()).not.toContain("必须旁观");
    expect(page.get(".controls .primary").attributes("disabled")).toBeUndefined();
    page.unmount();
  });

  it("session 以冒险模式开场且尚未选角：warning 仍明确提示需要扮演者并禁用开演", async () => {
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, genre: "adventure", mode: "adventure", root_id: null}),
      performance: null,
    });
    const page = await mountTheatre("1", "11");
    const warning = page.get("[data-testid=play-warning]").text();
    expect(warning).toContain("扮演");
    expect(warning).toContain("2 至 4 位人物");
    expect(page.get(".controls .primary").attributes("disabled")).toBeDefined();
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.playRound).not.toHaveBeenCalled();
    page.unmount();
  });

  it("开演后锁定角色选择：adventure 当前回由舟扮演时，不能切到明或旁观", async () => {
    const perf = makePerformance(5, {
      mode: "adventure", place: "雾港",
      rounds: [round(5, {player: "舟", event: "雾里有人招手"})],
    });
    perf.scene.mode = "adventure";
    apiMock.playSession.mockResolvedValue({
      session: makeSession({id: 11, genre: "adventure", mode: "adventure", root_id: 5}),
      performance: perf,
    });
    const page = await mountTheatre("1", "11");
    const roles = page.findAll(".roles button");
    expect(roles.every(b => b.attributes("disabled") !== undefined)).toBe(true);
    expect(page.get(".roles [aria-pressed=true]").text()).toContain("舟");
    expect(page.get("[data-testid=roles-lock]").text()).toContain("持续扮演同一人");
    // 即使绕过 disabled 触发 click，control() 也不允许换人
    await roles.find(b => b.text() === "扮演明")!.trigger("click");
    expect(page.get(".roles [aria-pressed=true]").text()).toContain("舟");
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ⑥ 检定预告 + 难度
// ───────────────────────────────────────────────────────────────────────────
describe("⑥ tabletop 检定预告与难度", () => {
  it("previewCheck 接线：last.id + actor；展示真实难度/修正/需掷出/成功率/风险", async () => {
    const perf = makePerformance(42, {
      mode: "tabletop", place: "档案室",
      rounds: [round(42, {player: "舟", event: "推门"})],
    });
    perf.scene.mode = "tabletop";
    perf.scene.difficulty = "hard";
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    apiMock.previewCheck.mockResolvedValue({difficulty: 15, modifier: 2, need: 13, probability: 0.4, risk: "high"});
    const page = await mountTheatre();
    await wait(150);
    await flushPromises();
    expect(apiMock.previewCheck).toHaveBeenCalledWith(1, 42, {actor: "舟"});
    const box = page.get("[data-testid=check-preview]");
    expect(box.text()).toContain("检定预告");
    expect(page.get("[data-testid=preview-difficulty]").text()).toBe("15");
    expect(page.get("[data-testid=preview-modifier]").text()).toBe("+2");
    expect(page.get("[data-testid=preview-need]").text()).toBe("13+");
    expect(page.get("[data-testid=preview-probability]").text()).toBe("40%");
    expect(page.get("[data-testid=preview-risk]").text()).toBe("高风险");
    expect(box.text()).toContain("只读预告，不掷骰");
    page.unmount();
  });

  it("预告失败显示小提示，不伪造数据；非 tabletop 不调用 previewCheck", async () => {
    const tabletop = makePerformance(42, {mode: "tabletop", rounds: [round(42, {player: "舟"})]});
    tabletop.scene.mode = "tabletop";
    apiMock.theatre.mockResolvedValue({...room, history: [tabletop.summary]});
    apiMock.performance.mockResolvedValue(tabletop);
    apiMock.previewCheck.mockRejectedValueOnce(new Error("预告服务不可用"));
    const page = await mountTheatre();
    await wait(150);
    await flushPromises();
    expect(apiMock.previewCheck).toHaveBeenCalledTimes(1);
    const box = page.get("[data-testid=check-preview]");
    expect(box.text()).toContain("检定预告暂不可用");
    expect(box.text()).toContain("预告服务不可用");
    expect(box.find("[data-testid=preview-difficulty]").exists()).toBe(false);
    expect(box.find("[data-testid=preview-risk]").exists()).toBe(false);
    page.unmount();

    // 非 tabletop：不调用
    vi.clearAllMocks();
    apiMock.theatre.mockResolvedValue({...room, history: []});
    const scene = makePerformance(43, {mode: "scene", rounds: [round(43, {player: "舟"})]});
    apiMock.performance.mockResolvedValue(scene);
    apiMock.theatre.mockResolvedValue({...room, history: [scene.summary]});
    const another = await mountTheatre();
    await wait(130);
    expect(apiMock.previewCheck).not.toHaveBeenCalled();
    expect(another.find("[data-testid=check-preview]").exists()).toBe(false);
    another.unmount();
  });

  it("难度四档：tabletop 显示，选择「残酷」后随 opening.difficulty 发送", async () => {
    const page = await mountTheatre();
    await page.findAll(".pick")[0].trigger("click");
    await page.findAll(".pick")[1].trigger("click");
    await page.get(".place input[type=number]").setValue(3);
    await page.get(".place input:not([type])").setValue("旧港");
    await page.get(".setting textarea").setValue("桥断了");
    expect(page.find(".difficulty-select").exists()).toBe(false);
    await page.findAll(".mode-card").find(n => n.text().includes("跑团"))!.trigger("click");
    expect(page.find("[data-testid=difficulty-select]").exists()).toBe(true);
    await page.findAll(".difficulty-card").find(n => n.text().includes("残酷"))!.trigger("click");
    await page.findAll(".roles button").find(b => b.text() === "扮演舟")!.trigger("click");
    await page.get(".act input").setValue("撬开档案柜");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    const body = apiMock.playRound.mock.calls[0][1];
    expect(body.opening.mode).toBe("tabletop");
    expect(body.opening.difficulty).toBe("brutal");
    expect(body.player).toBe("舟");
    expect(body.opening.seats).toHaveLength(2);
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ⑦ PlaceMap 真节点图
// ───────────────────────────────────────────────────────────────────────────
describe("⑦ PlaceMap 节点图", () => {
  it("纯函数：坐标确定、在画布内、同数据同图；边无重复；预算文案真实", () => {
    const places = makePlaces();
    const a = mapNodeViews(places, reachablePlaces(places));
    const b = mapNodeViews(places, reachablePlaces(places));
    expect(a.map(n => n.name)).toEqual(["北港", "灯塔", "码头"]);
    expect(a).toEqual(b);
    for (const node of a) {
      expect(node.x).toBeGreaterThanOrEqual(0);
      expect(node.x).toBeLessThanOrEqual(280);
      expect(node.y).toBeGreaterThanOrEqual(0);
      expect(node.y).toBeLessThanOrEqual(280);
    }
    expect(a.find(n => n.name === "北港")!.current).toBe(true);
    expect(a.find(n => n.name === "北港")!.unlocked).toBe(true);
    expect(a.find(n => n.name === "码头")!.unlocked).toBe(true);
    expect(a.find(n => n.name === "灯塔")!.unlocked).toBe(false);
    const edges = mapEdgeViews(a);
    expect(edges.map(e => [e.a, e.b]).sort()).toEqual([["北港", "码头"]]);
    expect(budgetText(places)).toBe("已用 2 / 预算 5");
    expect(budgetPercent(places)).toBe(40);
    expect(budgetText(makePlaces({budget: null, spent: 0}))).toBe("已用 0");
    expect(budgetPercent(makePlaces({budget: null}))).toBeNull();
  });

  it("组件：按钮与 SVG 共用坐标；hover/focus 显示详情；当前节点 aria-current；预算与 reason", async () => {
    const places = makePlaces({
      moves: [
        {turn_id: 4, seq: 1, to: "北港", origin_from: "码头", cost: 1, reason: "绕到后巷", accepted: true, reject_reason: ""},
        {turn_id: 5, seq: 2, to: "灯塔", origin_from: "北港", cost: 2, reason: "想抄近路", accepted: false, reject_reason: "not_adjacent：「北港」与「灯塔」不相邻"},
      ],
    });
    const wrapper = mount(PlaceMap, {props: {places, reachable: ["码头"]}, attachTo: document.body});
    const pure = mapNodeViews(places, ["码头"]);
    const nodes = wrapper.findAll(".node");
    expect(nodes).toHaveLength(3);
    for (const view of pure) {
      const el = wrapper.get(`.node[data-name="${view.name}"]`);
      expect(Number(el.attributes("data-x"))).toBeCloseTo(view.x, 2);
      expect(Number(el.attributes("data-y"))).toBeCloseTo(view.y, 2);
      // 节点绝对定位百分比与 x/y 同一坐标系（280 画布）
      expect((el.element as HTMLElement).style.left).toBe(`${(view.x / 280) * 100}%`);
      expect((el.element as HTMLElement).style.top).toBe(`${(view.y / 280) * 100}%`);
    }
    // SVG 连线数与纯函数一致
    expect(wrapper.findAll("svg .place-edge")).toHaveLength(mapEdgeViews(pure).length);
    // 当前节点 aria-current
    expect(wrapper.get(".node.is-current").attributes("aria-current")).toBe("location");
    // 锁定节点 disabled + aria-disabled
    const locked = wrapper.get('.node[data-name="灯塔"]');
    expect(locked.attributes("disabled")).toBeDefined();
    expect(locked.attributes("aria-disabled")).toBe("true");
    // hover 显示地点详情（来自 props.places.nodes）
    await wrapper.get('.node[data-name="码头"]').trigger("mouseenter");
    const detail = wrapper.get("[data-testid=place-detail]");
    expect(detail.text()).toContain("码头");
    expect(detail.text()).toContain("石阶码头");
    expect(detail.text()).toContain("入夜");
    expect(detail.text()).toContain("起雾");
    expect(detail.text()).toContain("汽笛");
    await wrapper.get('.node[data-name="码头"]').trigger("mouseleave");
    // focus 显示详情
    await wrapper.get('.node[data-name="北港"]').trigger("focus");
    expect(wrapper.get("[data-testid=place-detail]").text()).toContain("渡口");
    expect(wrapper.get("[data-testid=place-detail]").text()).toContain("浪声与铁链");
    // 预算与移动记录 reason
    const budget = wrapper.get("[data-testid=place-budget]");
    expect(budget.text()).toContain("已用 2 / 预算 5");
    expect(wrapper.get("[role=progressbar]").attributes("aria-valuenow")).toBe("2");
    const moves = wrapper.get("[data-testid=place-map-moves]");
    expect(moves.text()).toContain("绕到后巷");
    expect(moves.text()).toContain("想抄近路");
    expect(moves.text()).toContain("not_adjacent");
    // 点击可达节点 emit go；锁定节点不发
    await wrapper.get('.node[data-name="码头"]').trigger("click");
    await locked.trigger("click");
    expect(wrapper.emitted("go")).toEqual([["码头"]]);
    // 预算为空时不显示进度条
    await wrapper.setProps({places: makePlaces({budget: null, spent: 0})});
    expect(wrapper.find("[role=progressbar]").exists()).toBe(false);
    expect(wrapper.get("[data-testid=place-budget]").text()).toContain("已用 0");
    wrapper.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ⑧ 交互细节：goTo / 选项 / 沉浸 / 进度 / ItemGrid / PlayHub 回归
// ───────────────────────────────────────────────────────────────────────────
describe("⑧ 交互与回归", () => {
  it("故事优先：hero 之后先看到 current 正文，再是世界状态/协议；DOM 只有一个 h1", async () => {
    const perf = makePerformance(5, {
      mode: "scene",
      world_state: {version: "play-world-v1", objects: {}, places: makePlaces(), turn_count: 1},
    });
    apiMock.theatre.mockResolvedValue({
      ...room, history: [perf.summary],
      engine: {label: "测试模型", model: "mock-model", provider: "mock", is_fallback: false, ready: true},
    });
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    const html = page.html();
    const hero = html.indexOf('class="engine-hero"');
    const layout = html.indexOf('class="layout"');
    const current = html.indexOf('class="current"');
    expect(hero).toBeGreaterThan(-1);
    expect(layout).toBeGreaterThan(hero);
    expect(current).toBeGreaterThan(layout);
    // 世界状态 / 地图 / 运行时条 / 协议 / 模型透明都移到故事之后（舞台后方）
    for (const selector of [
      'class="state-dashboard"', 'class="places-panel"', 'class="runtime-strip"',
      'class="model-transparency"', 'class="engine-protocol"',
    ]) {
      expect(html.indexOf(selector)).toBeGreaterThan(current);
    }
    expect(page.findAll("h1")).toHaveLength(1);
    expect(page.get("h1").text()).toBe("文游");
    expect(page.get("h1").element.closest("header.topline")).not.toBeNull();
    page.unmount();
  });

  it("goTo 无 player：不写隐藏 action，给出可见提示并聚焦角色区；有 player 才预填并聚焦行动输入", async () => {
    const perf = makePerformance(5, {world_state: {version: "play-world-v1", objects: {}, turn_count: 1, places: makePlaces()}});
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    await page.get("[data-testid=place-chip]").trigger("click");
    await flushPromises();
    expect(page.find(".act").exists()).toBe(false);
    const hint = page.get("[data-testid=place-hint]");
    expect(hint.text()).toContain("先");
    expect(hint.text()).toContain("扮演");
    expect(page.find(".act input").exists()).toBe(false);

    await page.findAll(".roles button").find(b => b.text() === "扮演舟")!.trigger("click");
    await page.get("[data-testid=place-chip]").trigger("click");
    await flushPromises();
    expect((page.get(".act input").element as HTMLInputElement).value).toBe("去码头");
    expect(document.activeElement).toBe(page.get(".act input").element);
    page.unmount();
  });

  it("busy 语义：只有 playRound 进行中才显示「世界引擎运行中」，结束后回到等待行动", async () => {
    const perf = makePerformance(5);
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    let resolveRound: (value: Performance) => void = () => {};
    apiMock.playRound.mockImplementation(() => new Promise<Performance>((resolve) => { resolveRound = resolve; }));
    const page = await mountTheatre();
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(page.get(".engine-status").text()).toContain("世界引擎运行中");
    expect(page.get(".controls").text()).toContain("世界引擎正在推演下一回");
    expect(page.find("[role=status]").exists()).toBe(true);
    resolveRound(makePerformance(6));
    await flushPromises();
    expect(page.get(".engine-status").text()).not.toContain("世界引擎运行中");
    expect(page.get(".engine-status").text()).toContain("等待行动");
    page.unmount();
  });

  it("选项卡：A/B/C + 原文本；点击填入 action 并聚焦行动输入；无 player 时说明原因并禁用", async () => {
    const adventure = makePerformance(5, {
      mode: "adventure", place: "雾港",
      rounds: [round(5, {player: "舟", choices: ["直接问他", "先找线索", "绕到后巷"], event: "雾里有人招手"})],
    });
    adventure.scene.mode = "adventure";
    apiMock.theatre.mockResolvedValue({...room, history: [adventure.summary]});
    apiMock.performance.mockResolvedValue(adventure);
    const page = await mountTheatre();
    const choices = page.findAll(".choice-card");
    expect(choices).toHaveLength(3);
    expect(choices.map(n => n.find(".choice-letter").text())).toEqual(["A", "B", "C"]);
    expect(choices.map(n => n.find(".choice-text").text())).toEqual(["直接问他", "先找线索", "绕到后巷"]);
    expect(choices.every(n => n.attributes("disabled") === undefined)).toBe(true);
    await choices[1].trigger("click");
    await flushPromises();
    expect((page.get(".act input").element as HTMLInputElement).value).toBe("先找线索");
    expect(page.findAll(".choice-card")[1].classes()).toContain("selected");
    expect(page.findAll(".choice-card")[1].attributes("aria-pressed")).toBe("true");
    expect(page.findAll(".choice-card")[1].text()).toContain("已填入");
    expect(document.activeElement).toBe(page.get(".act input").element);
    page.unmount();

    // 无 player（scene 可旁观）：选项禁用 + 说明原因
    vi.clearAllMocks();
    const scene = makePerformance(6, {mode: "scene", rounds: [round(6, {player: null, choices: ["直接问他", "先找线索", "绕到后巷"]})]});
    apiMock.theatre.mockResolvedValue({...room, history: [scene.summary]});
    apiMock.performance.mockResolvedValue(scene);
    const observer = await mountTheatre();
    const observerChoices = observer.findAll(".choice-card");
    expect(observerChoices).toHaveLength(3);
    expect(observerChoices.every(n => n.attributes("disabled") !== undefined)).toBe(true);
    expect(observer.get("[data-testid=choices-hint]").text()).toContain("先");
    expect(observer.get("[data-testid=choices-hint]").text()).toContain("扮演");
    await observerChoices[0].trigger("click");
    expect(observer.find(".act input").exists()).toBe(false);
    observer.unmount();
  });

  it("沉浸阅读开关：开启后隐藏侧栏/头图/舞台后方（只留正文、选择/行动与退出）", async () => {
    const perf = makePerformance(5, {mode: "scene"});
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    expect(page.find(".stage-backstage").exists()).toBe(true);
    expect(page.find("aside").exists()).toBe(true);
    expect(page.find(".engine-hero").exists()).toBe(true);
    const toggle = page.get("[data-testid=immersive-toggle]");
    expect(toggle.attributes("aria-pressed")).toBe("false");
    await toggle.trigger("click");
    expect(page.get(".theatre").classes()).toContain("immersive");
    expect(toggle.attributes("aria-pressed")).toBe("true");
    expect(toggle.text()).toContain("退出沉浸阅读");
    // 舞台后方整块移出 DOM（地图/仪表/协议在沉浸模式下隐藏）
    expect(page.find(".stage-backstage").exists()).toBe(false);
    expect(page.find(".state-dashboard").exists()).toBe(false);
    expect(page.find(".engine-hero").exists()).toBe(false);
    expect(page.find("aside").exists()).toBe(false);
    // 正文、行动区、退出按钮仍在
    expect(page.find(".current").exists()).toBe(true);
    expect(page.find(".director").exists()).toBe(true);
    expect(page.find("[data-testid=immersive-toggle]").text()).toContain("退出");
    await toggle.trigger("click");
    expect(page.get(".theatre").classes()).not.toContain("immersive");
    expect(page.find(".stage-backstage").exists()).toBe(true);
    expect(page.find("aside").exists()).toBe(true);
    expect(page.find(".engine-hero").exists()).toBe(true);
    page.unmount();
  });

  it("检定结算保留三字段字面量；check_detail 可选字段存在时才显示，缺省不编造修正", async () => {
    const withDetail = makePerformance(5, {
      mode: "tabletop",
      rounds: [round(5, {
        player: "舟",
        check: {roll: 16, difficulty: 15, success: true},
        check_detail: {modifier: 2, attribute: "体魄", skill: "潜行", dc_source: "rules", breakdown: {total: 18}},
      })],
    });
    withDetail.scene.mode = "tabletop";
    apiMock.theatre.mockResolvedValue({...room, history: [withDetail.summary]});
    apiMock.performance.mockResolvedValue(withDetail);
    const page = await mountTheatre();
    const result = page.get("[data-testid=check-result]");
    expect(result.text()).toContain("检定 16 / 15 · 通过");
    expect(result.classes()).toContain("success");
    const detail = page.get("[data-testid=check-detail]");
    expect(detail.text()).toContain("修正");
    expect(detail.text()).toContain("+2");
    expect(detail.text()).toContain("属性");
    expect(detail.text()).toContain("体魄");
    expect(detail.text()).toContain("技能");
    expect(detail.text()).toContain("潜行");
    expect(detail.text()).toContain("总值");
    expect(detail.text()).toContain("18");
    expect(detail.text()).toContain("难度来源");
    expect(detail.text()).toContain("rules");
    page.unmount();

    // 没有 check_detail：三字段照常渲染，不显示 detail、也不编造「修正」
    vi.clearAllMocks();
    const plain = makePerformance(6, {
      rounds: [round(6, {check: {roll: 4, difficulty: 12, success: false}})],
    });
    apiMock.theatre.mockResolvedValue({...room, history: [plain.summary]});
    apiMock.performance.mockResolvedValue(plain);
    const another = await mountTheatre();
    const plainResult = another.get("[data-testid=check-result]");
    expect(plainResult.text()).toContain("检定 4 / 12 · 未通过");
    expect(plainResult.classes()).toContain("failed");
    expect(another.find("[data-testid=check-detail]").exists()).toBe(false);
    expect(plainResult.text()).not.toContain("修正");
    another.unmount();
  });

  it("回合进度：真实 step 状态/耗时/次数/总耗时；不出现百分比", async () => {
    const steps = [
      {step: 1, key: "read_cards", label: "读取设定", ok: true, ms: 1200},
      {step: 2, key: "actor_turns", label: "角色推演", ok: true, ms: 340, count: 2},
      {step: 3, key: "apply_state", label: "状态落库", ok: false, ms: 60},
    ];
    const perf = makePerformance(5, {rounds: [round(5, {progress: steps})]});
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    const track = page.get("[data-testid=round-progress]");
    expect(track.text()).toContain("1.2s");
    expect(track.text()).toContain("340ms");
    expect(track.text()).toContain("60ms");
    expect(track.text()).toContain("总耗时");
    expect(track.text()).toContain("1.6s");
    expect(track.text()).toContain("2/3 步完成");
    expect(track.text()).toContain("1 步失败");
    expect(track.text()).toContain("2 次角色行动");
    expect(track.text()).not.toContain("%");
    expect(track.findAll(".progress-step")).toHaveLength(3);
    expect(track.findAll(".progress-step")[2].classes()).toContain("failed");
    expect(track.findAll(".progress-step")[2].text()).toContain("失败");
    // 纯函数
    const view = roundProgress(steps as any);
    expect(view.totalText).toBe("1.6s");
    expect(view.failCount).toBe(1);
    expect(view.count).toBe(2);
    expect(roundProgress(undefined).steps).toEqual([]);
    page.unmount();
  });

  it("重开/调整开场不会让旧 theatreRound 在刷新时复活", async () => {
    const perf = makePerformance(5, {rounds: [round(5), round(6)]});
    perf.summary.parent_id = 4;
    const parent = makePerformance(4);
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary, parent.summary]});
    apiMock.performance.mockImplementation(async (_pid: number, id: number) => id === 5 ? perf : parent);
    const page = await mountTheatre();
    // 回上轮另演 → history.state 写入 theatreRound=4
    await page.get(".current .link-btn").trigger("click");
    await flushPromises();
    expect((window.history.state as any)?.theatreRound).toBe(4);
    // 另开一场 → 清掉旧 theatreRound
    const restart = page.findAll("nav button").find(b => b.text().includes("另开一场"))!;
    await restart.trigger("click");
    await flushPromises();
    expect((window.history.state as any)?.theatreRound).toBeUndefined();
    expect(page.find(".setting").exists()).toBe(true);
    page.unmount();
  });

  it("prepare 带记忆转场恢复原场的模式与难度，并清掉旧 theatreRound", async () => {
    const perf = makePerformance(5, {
      mode: "tabletop", place: "档案室",
      recollections: [
        {id: "m1", turn: 5, chapter: 3, place: "档案室", owner: "舟", card: "k0", version: "v0", kind: "outcome", text: "柜门开了", evidence_turn: 5},
      ],
      rounds: [round(5, {player: "舟", event: "撬锁"})],
    });
    perf.scene.mode = "tabletop";
    perf.scene.difficulty = "brutal";
    perf.scene.chapter = 3;
    apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
    apiMock.performance.mockResolvedValue(perf);
    const page = await mountTheatre();
    window.history.replaceState({...window.history.state, theatreRound: 5}, "");
    await page.get(".remember").trigger("click");
    await flushPromises();
    await page.get(".album .primary").trigger("click");
    await flushPromises();
    expect(page.find(".setting").exists()).toBe(true);
    expect(page.get(".mode-card.selected").text()).toContain("跑团");
    expect(page.find("[data-testid=difficulty-select]").exists()).toBe(true);
    expect(page.get(".difficulty-card.selected").text()).toContain("残酷");
    expect((window.history.state as any)?.theatreRound).toBeUndefined();
    page.unmount();
  });

  it("ItemGrid：key 按 name+kind+owner 区分；高亮由 highlightKey 控制", async () => {
    const wrapper = mount(ItemGrid, {
      props: {
        items: [
          {name: "灯油", kind: "item", qty: 2, unit: "罐"},
          {name: "灯油", kind: "resource", qty: 1, unit: "罐", owner: "秋"},
          {name: "旧船票", kind: "item", qty: 1, unit: "张"},
        ],
        highlightKey: "旧船票",
      },
    });
    expect(wrapper.findAll(".item-card")).toHaveLength(3);
    expect(wrapper.findAll(".item-card.is-highlight").map(n => n.attributes("data-name"))).toEqual(["旧船票"]);
    expect(wrapper.findAll(".item-card").map(n => n.attributes("data-kind"))).toEqual(["item", "resource", "item"]);
    expect(wrapper.text()).toContain("数量未跟踪".repeat(0)); // no-op: 数量都在
    wrapper.unmount();
  });

  it("PlayHub：邀入 actor/source/card 原样带到 /play/:sid；中文模式标签与节点文案；错误 role=alert", async () => {
    vi.clearAllMocks();
    setRoute("7", undefined, {actor: "舟", source: "角色卡", card: "k0"});
    const genres: PlayGenreSpec[] = [
      {genre: "adventure", label: "文字冒险", description: "一个场景、几次选择", modes: ["adventure"]},
      {genre: "theatre", label: "角色剧场", description: "多人同场", modes: ["scene", "tavern"]},
    ];
    const session = makeSession({id: 11, genre: "theatre", mode: "tavern", title: "北港夜话", root_id: 5, turn_count: 3, last_turn_id: 9});
    apiMock.playSessions.mockResolvedValue({genres, sessions: [session]});
    apiMock.createPlaySession.mockResolvedValue({session: makeSession({id: 21, genre: "theatre", mode: "tavern"})});
    push.mockResolvedValue(undefined);
    const page = mount(PlayHub, {global: {stubs: {ProjectNav: true, RouterLink: true}}});
    await flushPromises();
    expect(page.text()).toContain("本局共 3 节点");
    expect(page.text()).toContain("角色剧场 · 酒馆");
    expect(page.text()).not.toContain("3 回合");
    const actions = page.find(".ph-session-actions");
    expect(actions.findAll("button").map(b => b.text())).toEqual(["继续", "另开", "封存"]);
    expect(actions.findAll("button")[0].attributes("aria-label")).toContain("继续");
    await actions.findAll("button")[0].trigger("click");
    expect(push).toHaveBeenCalledWith({
      path: "/projects/7/play/11",
      query: {actor: "舟", source: "角色卡", card: "k0"},
    });
    await actions.findAll("button")[1].trigger("click");
    await flushPromises();
    expect(apiMock.createPlaySession).toHaveBeenCalledWith(7, expect.objectContaining({genre: "theatre", mode: "tavern"}));
    expect(push).toHaveBeenLastCalledWith({
      path: "/projects/7/play/21",
      query: {actor: "舟", source: "角色卡", card: "k0"},
    });
    page.unmount();

    // 读取失败：role=alert 可见错误
    vi.clearAllMocks();
    apiMock.playSessions.mockRejectedValue(new Error("网络断了"));
    const failed = mount(PlayHub, {global: {stubs: {ProjectNav: true, RouterLink: true}}});
    await flushPromises();
    const alert = failed.get("[role=alert]");
    expect(alert.text()).toContain("读取失败");
    expect(alert.text()).toContain("网络断了");
    failed.unmount();
  });

  it("TheatreView 的 invite 分支仍生效（PlayHub 带过来的 actor/source/card）", async () => {
    apiMock.theatre.mockResolvedValue({...room, history: [makePerformance(99).summary]});
    const page = await mountTheatre("1", "11", {actor: "舟", source: "角色卡", card: "k0"});
    // 这一局没有 performance：停在开场，但邀请的卡被预选，不回落大厅历史
    expect(apiMock.performance).not.toHaveBeenCalled();
    expect(page.findAll(".pick").map(n => n.text())).toHaveLength(2);
    expect(page.findAll(".pick")[0].html()).toContain("舟");
    expect(page.findAll(".pick")[0].attributes("aria-pressed")).toBe("true");
    expect(page.text()).not.toContain("大厅最新的旧事");
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// ⑨ 源码级 + 纯函数断言
// ───────────────────────────────────────────────────────────────────────────
describe("⑨ 源码级与展示口径", () => {
  const view = READ("src/views/TheatreView.vue");
  const client = READ("src/api/client.ts");

  it("TheatreView 使用 characterSeal / sceneBackdrop（确定性，无 Math.random）", () => {
    expect(view).toContain("characterSeal");
    expect(view).toContain("sceneBackdrop");
    expect(view).toMatch(/characterSeal\(/);
    expect(view).toMatch(/sceneBackdrop\(/);
    expect(view).toContain("sealSvg");
    expect(view).toContain("heroBackdrop");
    expect(view).not.toMatch(/Math\.random/);
  });

  it("TheatreView 只有一个 h1（「文游」），hero 标题改为 h2", () => {
    expect((view.match(/<h1[\s>]/g) ?? []).length).toBe(1);
    expect(view).toContain("<h1>文游</h1>");
    expect(view).toMatch(/<h2 id="play-title"/);
    expect(view).not.toMatch(/<h1 id="play-title"/);
  });

  it("移动端舞台后方不撑破视口：grid 显式 minmax(0,1fr)，沉浸工具栏不拉满空条", () => {
    // 真浏览器回归发现：隐式 grid 列会按最长内容的 min-content 宽（约 508px）撑开，
    // 390px 视口溢出 136px。用源码级断言锁住修复，真实布局由 headless Chromium 复核。
    expect(view).toMatch(/\.stage-backstage\{[^}]*grid-template-columns:minmax\(0,1fr\)/);
    expect(view).toContain(".stage-backstage>*{min-width:0}");
    expect(view).toContain("overflow-wrap:anywhere");
    expect(view).toMatch(/\.theatre\.immersive \.stage-toolbar\{[^}]*width:max-content/);
  });

  it("保留既有 testid/字面量与关键选择器（回归）", () => {
    for (const literal of [
      'data-testid="check-result"', "{{last.check.roll}}", "{{last.check.difficulty}}",
      "lastProgress", 'data-testid="places-panel"', 'data-testid="place-chip"',
      'data-testid="places-moves"', 'data-testid="branch-tree"', 'data-testid="mark-checkpoint"',
      'data-testid="checkpoints"', 'data-testid="theatre-to-writing"', "open(mark.turn_id)",
      "addPlayCheckpoint", "bindPlaySession", "playSession", "previewCheck", "world_state",
      "stateGroups", "characterSheet", "StatPanel", "ItemGrid", "PlaceMap",
      ".slice(-3)", "reject_reason", "fallback_fully_connected", "node?.neighbors?.length",
      "theatre_round:String(roundId)", 'data-testid="immersive-toggle"',
      'data-testid="sealed-banner"', 'data-testid="binding-error"', 'role="alert"',
    ]) {
      expect(view).toContain(literal);
    }
    // 旧静态流程条四段字面量已删
    for (const word of ["读取卡片", "推理行动", "裁决后果", "记账与续接"]) {
      expect(view).not.toContain(word);
    }
    // 不让普通落幕说成已封存
    expect(view).toContain("本场落幕");
    expect(view).not.toContain("last.end ? \"本局已封存\"");
  });

  it("previewCheck：client.ts 新增只读 POST /theatre/{tid}/preview-check 接线", () => {
    expect(client).toContain("previewCheck:");
    expect(client).toMatch(/preview-check/);
    expect(client).toContain("previewCheck: (pid: number, tid: number, body: import(\"./theatre\").CheckPreviewRequest)");
    expect(client).toContain("CheckPreview");
    // 仅新增 theatre 方法，未触碰 streamSse / assistant 部分
    expect(client).toContain("streamSse");
  });

  it("PlayHub 源码保留 query 透传与 role=alert/节点文案", () => {
    const hub = READ("src/views/PlayHub.vue");
    for (const literal of ["actor", "source", "card", "query", "role=\"alert\"", "本局共", "节点", "回看"]) {
      expect(hub).toContain(literal);
    }
    expect(hub).not.toMatch(/Math\.random\(\)\s*[^;]*node/);
  });

  it("纯函数：概率/修正/风险/背景 data URI/计时格式化", () => {
    expect(formatPercent(0.4)).toBe("40%");
    expect(formatPercent(0.456)).toBe("46%");
    expect(formatPercent(1.2)).toBe("100%");
    expect(formatPercent(undefined)).toBe("");
    expect(formatSigned(2)).toBe("+2");
    expect(formatSigned(-1)).toBe("-1");
    expect(formatSigned(0)).toBe("0");
    expect(riskLabel("low")).toBe("低风险");
    expect(riskLabel("mid")).toBe("中等风险");
    expect(riskLabel("high")).toBe("高风险");
    expect(riskLabel("weird")).toBe("风险未知");
    expect(cssBackdrop("url(/bindings/harbour.webp)")).toBe("url(/bindings/harbour.webp)");
    const inline = cssBackdrop('<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>');
    expect(inline).toMatch(/^url\("data:image\/svg\+xml;charset=utf-8,/);
    expect(inline).toContain(encodeURIComponent("<svg"));
    expect(inline).not.toContain("[object");
    expect(cssBackdrop("")).toBe("none");
  });

  it("既有 theatre / playPanels / playHub / qaUpgrade2 回归选择器仍在 TheatreView 中", () => {
    // theatre.test.ts 依赖的 DOM 钩子
    for (const token of [
      "pick", "setting", "place", "private", "director", "controls", "buttons", "current",
      "bridge", "review", "engine-hero", "runtime-strip", "model-transparency",
      "state-dashboard", "engine-protocol", "remember", "compare", "variants", "backstage",
    ]) {
      expect(view).toMatch(new RegExp(`class="[^"]*\\b${token}\\b`));
    }
    expect(view).toContain("TheatreMemory");
    expect(view).toContain("TheatreExcerpt");
    expect(view).toContain("dialog.wide");
    // 单 h1 与 hero h2 已在上方断言
  });
});
