/**
 * upgrade3 模式体验 · 跑团（tabletop）前端验收。
 *
 * 覆盖：
 * ① check-options → 属性/技能 select（默认「按规则默认」）→ 80ms 防抖预览 → declare 契约；
 * ② 新回合真实 check_detail：大骰面 / 公式 / 明细 / 来源中文映射 / 成长 / 世界状态读数；
 * ③ 旧回合（无 check_detail）只显示真实三字段并明确「没有明细」，不补算；
 * ④ 无检定结果 / 选项失败 / 旧后端（无 checkOptions）的降级，不阻塞提交；
 * ⑤ 可访问性 + 移动端不溢出 CSS 关键规则 + 模块接入源码断言。
 */
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

import TheatreView from "@/views/TheatreView.vue";
import TabletopStage from "@/components/play/modes/TabletopStage.vue";
import type {CheckOptions, Lobby, Performance, Round, WorldState} from "@/api/theatre";
import {
  attributeOptionLabel,
  buildTabletopDeclare,
  buildTabletopPreviewBody,
  checkSourceLabel,
  difficultyTierLabel,
  skillOptionLabel,
  tabletopCheckView,
} from "@/utils/playTabletop";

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
  profile: {identity: "身份" + i, speech: "私有语气" + i},
}));
const room: Lobby = {title: "旧港", short: false, cards, places: [], history: [], before: null, limit: 20};

const OPTIONS: CheckOptions = {
  actor: "舟", known_actor: true, rules_source: "card",
  default_attribute: "体魄", default_skill: "潜行",
  difficulty_tier: "hard", difficulty_offset: 3,
  attributes: [
    {name: "体魄", value: 14, modifier: 2, missing: false},
    {name: "心智", value: 9, modifier: 0, missing: false},
  ],
  skills: [{name: "潜行", rank: 1, modifier: 1, difficulty: 12}],
};

function round(id = 42, over: Partial<Round> = {}): Round {
  return {
    id, player: "舟", event: "门锁开始发烫",
    moves: [
      {name: "舟", action: "撬开档案柜的锁", speech: "再给我半分钟。", leave: false},
      {name: "明", action: "把风", speech: "快点。", leave: false},
    ],
    memories: [{name: "明", belief: "他在冒险", intent: "准备撤退"}],
    consequence: "柜门弹开了一条缝", hook: "里面只有一张旧船票", end: false, reason: "",
    state: "档案柜锁已松动",
    ...over,
  };
}

/** 新回合：check_detail 完整（修正与 breakdown 同源、可对账）。 */
function tabletopRound(id = 42, over: Partial<Round> = {}): Round {
  return round(id, {
    check: {roll: 16, difficulty: 15, success: true},
    check_detail: {
      modifier: 3, attribute: "体魄", skill: "潜行", total: 19,
      dc_source: "declared", rules_source: "card",
      breakdown: {
        attr_mod: 2, skill_mod: 1, total: 19,
        dc_source: "declared", rules_source: "card",
      },
      growth: {skill: "潜行", from: 1, to: 2},
    },
    ...over,
  });
}

function world(): WorldState {
  return {
    version: "play-world-v1",
    turn_count: 1,
    objects: {
      character: {
        舟: {
          after: {name: "舟", attributes: {体魄: 14, 心智: 9}, skills: {潜行: 1}},
          reason: "检定成长：潜行 +1", turn_id: 42, seq: 2,
        },
      },
    },
  };
}

function makePerformance(id = 42, over: Partial<Round> = {}, w?: WorldState): Performance {
  const cast = cards.map(c => ({...c, goal: "取回档案", secret: "旧船票的来历", boundary: "不伤人"}));
  return {
    scene: {
      chapter: 3, place: "档案室", conflict: "门锁会在巡逻前失效", mode: "tabletop",
      difficulty: "hard", cast,
    } as Performance["scene"],
    summary: {id, root: 1, parent_id: null, number: id, place: "档案室", hook: "旧船票", end: false, mode: "tabletop"},
    rounds: [tabletopRound(id, over)],
    ...(w ? {world_state: w} : {}),
  };
}

async function mountTabletop(perf: Performance = makePerformance()) {
  routeState.params = {id: "1"};
  routeState.query = {};
  apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
  apiMock.performance.mockResolvedValue(perf);
  const page = mount(TheatreView, {attachTo: document.body, global: {stubs: {RouterLink: true}}});
  await flushPromises();
  return page;
}

function wait(ms = 150) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "");
  apiMock.theatre.mockResolvedValue({...room, history: []});
  apiMock.performance.mockResolvedValue(makePerformance());
  apiMock.playRound.mockResolvedValue(makePerformance(43));
  apiMock.previewCheck.mockResolvedValue({difficulty: 15, modifier: 3, need: 12, probability: 0.45, risk: "mid"});
  apiMock.checkOptions.mockResolvedValue(OPTIONS);
});

// ───────────────────────────────────────────────────────────────────────────
// 纯逻辑：契约 / 中文映射 / 不补算
// ───────────────────────────────────────────────────────────────────────────
describe("playTabletop 纯逻辑", () => {
  it("来源中文映射：已知值双语可追溯，未知值原样显示；难度档也映射", () => {
    expect(checkSourceLabel("dc", "declared")).toContain("明示难度");
    expect(checkSourceLabel("dc", "declared")).toContain("declared");
    expect(checkSourceLabel("dc", "dc_table")).toContain("技能难度表");
    expect(checkSourceLabel("dc", "default")).toContain("规则默认");
    expect(checkSourceLabel("rules", "card")).toContain("规则卡");
    expect(checkSourceLabel("rules", "default")).toContain("内置默认规则");
    expect(checkSourceLabel("dc", "houserule")).toBe("houserule");
    expect(checkSourceLabel("dc", "")).toBe("");
    expect(difficultyTierLabel("hard")).toBe("困难");
    expect(difficultyTierLabel("brutal")).toBe("残酷");
    expect(difficultyTierLabel("custom")).toBe("custom");
    expect(difficultyTierLabel(undefined)).toBe("");
  });

  it("下拉项文案只拼后端真实字段；缺省属性明确标注", () => {
    const attr = attributeOptionLabel({name: "体魄", value: 14, modifier: 2, missing: false});
    expect(attr).toContain("体魄");
    expect(attr).toContain("14");
    expect(attr).toContain("+2");
    expect(attributeOptionLabel({name: "心智", value: 9, modifier: 0, missing: true})).toContain("角色卡缺省");
    const skill = skillOptionLabel({name: "潜行", rank: 1, modifier: 1, difficulty: 12});
    expect(skill).toContain("潜行");
    expect(skill).toContain("1 级");
    expect(skill).toContain("+1");
    expect(skill).toContain("难度 12");
  });

  it("预览请求体：默认只有 {actor}；显式选择才带 attribute / skill（空串不发）", () => {
    expect(buildTabletopPreviewBody("舟")).toEqual({actor: "舟"});
    expect(Object.keys(buildTabletopPreviewBody("舟", "", "  "))).toEqual(["actor"]);
    expect(buildTabletopPreviewBody("舟", "体魄")).toEqual({actor: "舟", attribute: "体魄"});
    expect(buildTabletopPreviewBody("舟", "", "潜行")).toEqual({actor: "舟", skill: "潜行"});
    expect(buildTabletopPreviewBody("舟", " 体魄 ", " 潜行 ")).toEqual({actor: "舟", attribute: "体魄", skill: "潜行"});
  });

  it("declare：默认 undefined；只带显式选中的键，空串不出现", () => {
    expect(buildTabletopDeclare("", "")).toBeUndefined();
    expect(buildTabletopDeclare("   ", undefined)).toBeUndefined();
    const attrOnly = buildTabletopDeclare("体魄", "");
    expect(attrOnly).toEqual({tabletop: {attribute: "体魄"}});
    expect(Object.keys(attrOnly!.tabletop)).toEqual(["attribute"]);
    const skillOnly = buildTabletopDeclare("", "潜行");
    expect(skillOnly).toEqual({tabletop: {skill: "潜行"}});
    expect(Object.keys(skillOnly!.tabletop)).toEqual(["skill"]);
    expect(buildTabletopDeclare("体魄", "潜行")).toEqual({tabletop: {attribute: "体魄", skill: "潜行"}});
  });

  it("check_detail 视图：新回合读真实 breakdown / growth；旧回合仅三字段且无明细", () => {
    const fresh = tabletopCheckView(tabletopRound());
    expect(fresh.hasCheck).toBe(true);
    expect(fresh.hasDetail).toBe(true);
    expect(fresh.legacy).toBe(false);
    expect(fresh.roll).toBe(16);
    expect(fresh.difficulty).toBe(15);
    expect(fresh.success).toBe(true);
    expect(fresh.modifier).toBe(3);
    expect(fresh.attribute).toBe("体魄");
    expect(fresh.skill).toBe("潜行");
    expect(fresh.attrMod).toBe(2);
    expect(fresh.skillMod).toBe(1);
    expect(fresh.total).toBe(19);
    expect(fresh.dcSourceLabel).toContain("明示难度");
    expect(fresh.rulesSourceLabel).toContain("规则卡");
    expect(fresh.growth).toEqual({skill: "潜行", from: 1, to: 2});
    expect(fresh.detailRows.map(r => r.label)).toEqual([
      "修正", "属性", "技能", "属性修正", "技能修正", "总值", "难度来源", "规则来源",
    ]);

    const old = tabletopCheckView(round(7, {check: {roll: 4, difficulty: 12, success: false}}));
    expect(old.hasCheck).toBe(true);
    expect(old.hasDetail).toBe(false);
    expect(old.legacy).toBe(true);
    expect(old.roll).toBe(4);
    expect(old.difficulty).toBe(12);
    expect(old.success).toBe(false);
    // 旧回合：所有明细字段都是 null / 空，不编造 0
    expect(old.modifier).toBeNull();
    expect(old.attrMod).toBeNull();
    expect(old.skillMod).toBeNull();
    expect(old.total).toBeNull();
    expect(old.attribute).toBe("");
    expect(old.skill).toBe("");
    expect(old.growth).toBeNull();
    expect(old.detailRows).toEqual([]);
  });

  it("部分明细缺字段时保持 null（不补 0），只有 total 在 breakdown 时也读取", () => {
    const partial = tabletopCheckView(round(8, {
      check: {roll: 12, difficulty: 12, success: true},
      check_detail: {modifier: 0, attribute: "心智", breakdown: {total: 12}},
    }));
    expect(partial.hasDetail).toBe(true);
    expect(partial.legacy).toBe(false);
    expect(partial.modifier).toBe(0);
    expect(partial.attrMod).toBeNull();
    expect(partial.skillMod).toBeNull();
    expect(partial.total).toBe(12);
    expect(partial.skill).toBe("");
    expect(partial.growth).toBeNull();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// TabletopStage 组件：骰面 / 公式 / 成长 / 旧回合 / 空态
// ───────────────────────────────────────────────────────────────────────────
describe("TabletopStage 检定台组件", () => {
  it("新回合：大骰面 + 公式 + 明细 + 成长 + 世界状态读数", () => {
    const wrapper = mount(TabletopStage, {
      props: {
        view: tabletopCheckView(tabletopRound()),
        readouts: [{name: "舟", attributes: {体魄: 14}, skills: {潜行: 1}}],
      },
    });
    const stage = wrapper.get("[data-testid=tabletop-stage]");
    expect(stage.text()).toContain("跑团");
    const die = wrapper.get(".tt-die");
    expect(die.attributes("role")).toBe("img");
    expect(die.attributes("aria-label")).toContain("d20");
    expect(die.attributes("aria-label")).toContain("16");
    expect(die.text()).toContain("16");

    const result = wrapper.get("[data-testid=check-result]");
    expect(result.text()).toContain("检定 16 / 15 · 通过");
    expect(result.classes()).toContain("success");
    expect(wrapper.get("[data-testid=tabletop-verdict]").text()).toBe("检定通过");

    const formula = wrapper.get("[data-testid=tabletop-formula]");
    expect(formula.text()).toContain("d20");
    expect(formula.text()).toContain("属性修正");
    expect(formula.text()).toContain("+2");
    expect(formula.text()).toContain("技能修正");
    expect(formula.text()).toContain("+1");
    expect(formula.text()).toContain("总值");
    expect(formula.text()).toContain("19");
    expect(formula.text()).toContain("难度");
    expect(formula.text()).toContain("15");
    expect(formula.text()).toContain("vs");

    const detail = wrapper.get("[data-testid=check-detail]");
    for (const token of ["修正", "+3", "属性", "体魄", "技能", "潜行", "属性修正", "技能修正", "总值", "19", "难度来源", "明示难度", "declared", "规则来源", "规则卡", "card"]) {
      expect(detail.text()).toContain(token);
    }
    const growth = wrapper.get("[data-testid=tabletop-growth]");
    expect(growth.text()).toContain("潜行");
    expect(growth.text()).toContain("1 → 2");
    const readouts = wrapper.get("[data-testid=tabletop-readouts]");
    expect(readouts.text()).toContain("属性 体魄 14");
    expect(readouts.text()).toContain("技能 潜行 1");
    expect(readouts.attributes("aria-label")).toContain("角色属性与技能读数");
    // 不出现假百分比
    expect(stage.text()).not.toContain("%");
    wrapper.unmount();
  });

  it("旧回合（无 check_detail）：只显示真实三字段并明说没有明细，不渲染公式/明细/成长", () => {
    const oldRound = round(7, {check: {roll: 4, difficulty: 12, success: false}});
    const wrapper = mount(TabletopStage, {props: {view: tabletopCheckView(oldRound)}});
    const result = wrapper.get("[data-testid=check-result]");
    expect(result.text()).toContain("检定 4 / 12 · 未通过");
    expect(result.classes()).toContain("failed");
    expect(wrapper.get("[data-testid=tabletop-verdict]").text()).toBe("检定未通过");
    const note = wrapper.get("[data-testid=tabletop-legacy-note]");
    expect(note.text()).toContain("没有检定明细");
    expect(note.text()).toContain("没有明细");
    expect(note.text()).toContain("不补算");
    expect(wrapper.find("[data-testid=tabletop-formula]").exists()).toBe(false);
    expect(wrapper.find("[data-testid=check-detail]").exists()).toBe(false);
    expect(wrapper.find("[data-testid=tabletop-growth]").exists()).toBe(false);
    expect(result.text()).not.toContain("修正");
    expect(result.text()).not.toContain("属性修正");
    expect(result.text()).not.toContain("技能修正");
    expect(wrapper.text()).not.toContain("总值");
    wrapper.unmount();
  });

  it("没有 check 的回合：明确空态，不补掷/不补算", () => {
    const wrapper = mount(TabletopStage, {props: {view: tabletopCheckView(round(9))}});
    const empty = wrapper.get("[data-testid=tabletop-empty]");
    expect(empty.text()).toContain("没有留下公开检定");
    expect(empty.text()).toContain("不补掷骰");
    expect(wrapper.find("[data-testid=check-result]").exists()).toBe(false);
    expect(wrapper.find("[data-testid=check-detail]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("明细缺 breakdown 数值：公式没有数值的项显示「—」，不补 0", () => {
    const partial = round(8, {
      check: {roll: 12, difficulty: 12, success: true},
      check_detail: {modifier: 0, attribute: "心智", dc_source: "rules", breakdown: {total: 12}},
    });
    const wrapper = mount(TabletopStage, {props: {view: tabletopCheckView(partial)}});
    const formula = wrapper.get("[data-testid=tabletop-formula]");
    expect(formula.text()).toContain("—");
    expect(formula.text()).not.toContain("+0");
    // 未知来源原样显示
    expect(wrapper.get("[data-testid=check-detail]").text()).toContain("rules");
    wrapper.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// TheatreView 集成：check-options → 防抖预览 → declare
// ───────────────────────────────────────────────────────────────────────────
describe("TheatreView 跑团桌面集成", () => {
  it("新回合展示跑团桌面：mode-tabletop、检定台、公式、成长、读数与 testid 保留", async () => {
    const page = await mountTabletop(makePerformance(42, {}, world()));
    await wait();
    await flushPromises();
    expect(page.get(".theatre").classes()).toContain("mode-tabletop");
    expect(page.find("[data-testid=tabletop-stage]").exists()).toBe(true);
    expect(page.find("[data-testid=tabletop-check-options]").exists()).toBe(true);
    expect(apiMock.checkOptions).toHaveBeenCalledWith(1, 42, "舟");
    const result = page.get("[data-testid=check-result]");
    expect(result.text()).toContain("检定 16 / 15 · 通过");
    expect(page.get("[data-testid=check-detail]").text()).toContain("明示难度");
    const formula = page.get("[data-testid=tabletop-formula]");
    expect(formula.text()).toContain("属性修正");
    expect(formula.text()).toContain("技能修正");
    expect(formula.text()).toContain("19");
    expect(page.get("[data-testid=tabletop-growth]").text()).toContain("1 → 2");
    const readouts = page.get("[data-testid=tabletop-readouts]");
    expect(readouts.text()).toContain("属性 体魄 14");
    expect(readouts.text()).toContain("技能 潜行 1");
    // 通用的 .sim-state（世界引擎状态）仍保留
    expect(page.get(".current .sim-state").text()).toContain("档案柜锁已松动");
    // 没有任何模拟/酒馆专属模块混入
    expect(page.find("[data-testid=simulation-console]").exists()).toBe(false);
    expect(page.find("[data-testid=tavern-salon]").exists()).toBe(false);
    page.unmount();
  });

  it("属性/技能选择：默认「按规则默认」；选择后 80ms 防抖只发一次带 attribute/skill 的 previewCheck", async () => {
    const page = await mountTabletop();
    await wait();
    await flushPromises();
    const attr = page.get("[data-testid=tabletop-option-attribute]");
    const skill = page.get("[data-testid=tabletop-option-skill]");
    expect(attr.element.tagName).toBe("SELECT");
    expect(skill.element.tagName).toBe("SELECT");
    expect(attr.attributes("aria-label")).toBe("检定属性");
    expect(skill.attributes("aria-label")).toBe("检定技能");
    expect(page.find('label[for="tt-attribute"]').exists()).toBe(true);
    expect(page.find('label[for="tt-skill"]').exists()).toBe(true);
    expect(page.get("[data-testid=tabletop-check-options]").attributes("aria-label")).toBe("检定属性与技能");
    expect(attr.findAll("option").map(n => n.text())).toEqual([
      "按规则默认", "体魄（14 · 修正 +2）", "心智（9 · 修正 0）",
    ]);
    expect(skill.findAll("option").map(n => n.text())).toEqual([
      "按规则默认", "潜行（1 级 · 修正 +1 · 难度 12）",
    ]);
    expect((attr.element as HTMLSelectElement).value).toBe("");
    expect((skill.element as HTMLSelectElement).value).toBe("");
    expect(attr.attributes("aria-busy")).toBeUndefined();

    // 初始预览只带 actor（默认无声明）
    const initial = apiMock.previewCheck.mock.calls.at(-1)!;
    expect(initial[0]).toBe(1);
    expect(initial[1]).toBe(42);
    expect(initial[2]).toEqual({actor: "舟"});
    expect(Object.keys(initial[2])).toEqual(["actor"]);

    apiMock.previewCheck.mockClear();
    await attr.setValue("体魄");
    await skill.setValue("潜行");
    await wait();
    await flushPromises();
    expect(apiMock.previewCheck).toHaveBeenCalledTimes(1);
    expect(apiMock.previewCheck).toHaveBeenCalledWith(1, 42, {actor: "舟", attribute: "体魄", skill: "潜行"});
    expect(page.get("[data-testid=preview-declare]").text()).toContain("属性 体魄");
    expect(page.get("[data-testid=preview-declare]").text()).toContain("技能 潜行");
    expect(page.get("[data-testid=preview-modifier]").text()).toBe("+3");
    page.unmount();
  });

  it("提交：显式选择才发送 declare（只含选中的键）；默认不出现 declare 键", async () => {
    const page = await mountTabletop();
    await wait();
    await flushPromises();
    // 只选属性 → 只带 attribute
    await page.get("[data-testid=tabletop-option-attribute]").setValue("体魄");
    await wait();
    await flushPromises();
    const attrPreview = apiMock.previewCheck.mock.calls.at(-1)!;
    expect(attrPreview[2]).toEqual({actor: "舟", attribute: "体魄"});
    await page.get(".act input").setValue("撬开档案柜");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    let body = apiMock.playRound.mock.calls[0][1];
    expect(body.declare).toEqual({tabletop: {attribute: "体魄"}});
    expect(Object.keys(body.declare.tabletop)).toEqual(["attribute"]);
    expect(body.player).toBe("舟");
    page.unmount();

    // 不选任何项：preview 只发 actor；提交体里没有 declare 这个键
    vi.clearAllMocks();
    apiMock.previewCheck.mockResolvedValue({difficulty: 15, modifier: 3, need: 12, probability: 0.45, risk: "mid"});
    apiMock.playRound.mockResolvedValue(makePerformance(43));
    apiMock.checkOptions.mockResolvedValue(OPTIONS);
    const fresh = await mountTabletop();
    await wait();
    await flushPromises();
    expect(apiMock.previewCheck).toHaveBeenCalledWith(1, 42, {actor: "舟"});
    await fresh.get(".act input").setValue("撬开档案柜");
    await fresh.get(".controls .primary").trigger("click");
    await flushPromises();
    body = apiMock.playRound.mock.calls[0][1];
    expect("declare" in body).toBe(false);
    expect(body.declare).toBeUndefined();
    fresh.unmount();
  });

  it("同时选了属性与技能：提交 declare 带两个键", async () => {
    const page = await mountTabletop();
    await wait();
    await flushPromises();
    await page.get("[data-testid=tabletop-option-attribute]").setValue("体魄");
    await page.get("[data-testid=tabletop-option-skill]").setValue("潜行");
    await page.get(".act input").setValue("撬开档案柜");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.playRound.mock.calls[0][1].declare).toEqual({
      tabletop: {attribute: "体魄", skill: "潜行"},
    });
    page.unmount();
  });

  it("checkOptions 失败：只留「按规则默认」并说明，不阻塞预览与提交", async () => {
    apiMock.checkOptions.mockRejectedValueOnce(new Error("规则服务离线"));
    const page = await mountTabletop();
    await wait();
    await flushPromises();
    const note = page.get("[data-testid=tabletop-options-note]");
    expect(note.text()).toContain("读取检定选项失败");
    expect(note.text()).toContain("规则服务离线");
    expect(note.text()).toContain("不会阻止提交");
    expect(page.get("[data-testid=tabletop-option-attribute]").findAll("option").map(n => n.text())).toEqual(["按规则默认"]);
    expect(page.get("[data-testid=tabletop-option-skill]").findAll("option").map(n => n.text())).toEqual(["按规则默认"]);
    // 预览仍是默认 {actor}
    expect(apiMock.previewCheck).toHaveBeenCalledWith(1, 42, {actor: "舟"});
    await page.get(".act input").setValue("撬开档案柜");
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    const body = apiMock.playRound.mock.calls[0][1];
    expect("declare" in body).toBe(false);
    expect(apiMock.playRound).toHaveBeenCalledTimes(1);
    page.unmount();
  });

  it("旧后端（api.checkOptions 不存在）：不发选项请求、不崩溃，只按规则默认提交", async () => {
    const original = apiMock.checkOptions;
    (apiMock as unknown as {checkOptions?: unknown}).checkOptions = undefined;
    try {
      const page = await mountTabletop();
      await wait();
      await flushPromises();
      const note = page.get("[data-testid=tabletop-options-note]");
      expect(note.text()).toContain("未提供检定选项");
      expect(note.text()).toContain("不会阻止提交");
      expect(page.get("[data-testid=tabletop-option-attribute]").findAll("option")).toHaveLength(1);
      expect(apiMock.previewCheck).toHaveBeenCalledWith(1, 42, {actor: "舟"});
      await page.get(".act input").setValue("撬开档案柜");
      await page.get(".controls .primary").trigger("click");
      await flushPromises();
      expect(apiMock.playRound).toHaveBeenCalledTimes(1);
      expect("declare" in apiMock.playRound.mock.calls[0][1]).toBe(false);
      page.unmount();
    } finally {
      (apiMock as unknown as {checkOptions?: unknown}).checkOptions = original;
    }
  });
});

// ───────────────────────────────────────────────────────────────────────────
// 源码 / 契约 / 移动端 CSS
// ───────────────────────────────────────────────────────────────────────────
describe("跑团模式接入与移动端 CSS 关键规则", () => {
  const view = READ("src/views/TheatreView.vue");
  const client = READ("src/api/client.ts");
  const stage = READ("src/components/play/modes/TabletopStage.vue");
  const opts = READ("src/components/play/modes/TabletopCheckOptions.vue");
  const util = READ("src/utils/playTabletop.ts");

  it("client.checkOptions：GET + actor query 编码", () => {
    expect(client).toContain("checkOptions:");
    expect(client).toContain("check-options?actor=");
    expect(client).toContain("encodeURIComponent(actor)");
    expect(client).toContain("CheckOptions");
  });

  it("TheatreView 接入模式根 class、TabletopStage、TabletopCheckOptions 与防抖", () => {
    expect(view).toContain("'mode-'+activeMode");
    expect(view).toContain("TabletopStage");
    expect(view).toContain("TabletopCheckOptions");
    expect(view).toContain("checkOptionsState");
    expect(view).toContain("declareAttribute");
    expect(view).toContain("declareSkill");
    expect(view).toContain("PREVIEW_DEBOUNCE_MS = 80");
    expect(view).toContain("buildTabletopPreviewBody");
    expect(view).toContain("buildTabletopDeclare");
    // 旧的三字段字面量与 testid 仍在（通用/旧分支）
    expect(view).toContain('data-testid="check-result"');
    expect(view).toContain("{{last.check.roll}}");
    expect(view).toContain("{{last.check.difficulty}}");
    expect(view).not.toMatch(/Math\.random/);
    expect(util).not.toMatch(/Math\.random/);
  });

  it("检定台组件：公式/d20/空态/仅作者旧数据说明；选项组件：默认项与可访问标签", () => {
    for (const token of ["d20", "属性修正", "技能修正", "总值", "tabletop-legacy-note", "tabletop-formula", "tabletop-empty", "tabletop-growth", "aria-label"]) {
      expect(stage).toContain(token);
    }
    for (const token of ["按规则默认", 'aria-label="检定属性"', 'aria-label="检定技能"', "tabletop-options-note", "不会阻止提交"]) {
      expect(opts).toContain(token);
    }
    // 绝不在没有明细时编造修正
    expect(stage).toContain("旧回合没有检定明细");
    expect(util).toContain("旧回合没有明细");
    expect(util).toContain("detailRows: TabletopDetailRow[]");
    // 没有假百分比 / 没有随机源
    expect(stage).not.toContain("Math.random");
    expect(stage).not.toContain("progressbar");
  });

  it("移动端不溢出：min-width:0 / wrap / 单列 / ≥40px 控件 / reduced-motion", () => {
    for (const source of [stage, opts]) {
      expect(source).toContain("min-width:0");
      expect(source).toMatch(/@media\(max-width:760px\)/);
      expect(source).toMatch(/@media\(prefers-reduced-motion:reduce\)/);
      expect(source).toMatch(/flex-wrap:wrap|grid-template-columns:minmax\(0,1fr\)/);
    }
    expect(opts).toContain("min-height:40px");
    expect(opts).toContain("grid-template-columns:minmax(0,1fr)");
    expect(opts).toContain("min-height:44px");
    expect(stage).toContain("overflow-wrap:anywhere");
    // 真浏览器 390px 回归：原生 select 会按最长 option 撑到 402px；必须显式约束宽度。
    expect(opts).toMatch(/\.tt-select\{[^}]*width:100%;max-width:100%;min-width:0;/);
    // 根页面：模式配色变量与 760px 下的换行/按钮 ≥40
    expect(view).toMatch(/\.theatre\.mode-tabletop\{[^}]*--accent:/);
    expect(stage).toContain(".tabletop-stage{");
    expect(view).toContain("min-width:0");
  });
});
