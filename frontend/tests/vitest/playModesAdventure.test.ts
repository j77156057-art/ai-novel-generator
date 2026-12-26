/**
 * upgrade3 模式体验 · 冒险（adventure）前端验收。
 *
 * 覆盖：
 * ① choice_details 与 choices 恰好同长 3 且三条都合法 → 显示 approach 中文 / risk 中文 / stakes；
 * ② 缺失、长度不匹配、任一条不合法 → 整块退回纯 A/B/C 文本，不编造风险或百分比；
 * ③ 既有交互保留：A/B/C、点击填 action + 聚焦、无 player 禁用 + 提示、旧 testid；
 * ④ 冒险专属「岔路罗盘」与 mode-adventure 配色/材质；移动端不溢出与 reduced-motion。
 */
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

import TheatreView from "@/views/TheatreView.vue";
import type {Lobby, Performance, Round} from "@/api/theatre";
import {
  ADVENTURE_APPROACH_LABELS,
  ADVENTURE_RISK_LABELS,
  adventureChoiceDetails,
} from "@/utils/playAdventure";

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

const CHOICES = ["直接问他", "先找线索", "绕到后巷"];
const DETAILS = [
  {approach: "direct" as const, risk: "high" as const, stakes: "他可能当场翻脸"},
  {approach: "probe" as const, risk: "low" as const},
  {approach: "detour" as const, risk: "mid" as const, stakes: "会多绕一刻钟"},
];

function round(id = 71, over: Partial<Round> = {}): Round {
  return {
    id, player: "舟", event: "雾里有人招手",
    moves: [
      {name: "舟", action: "停下脚步", speech: "那边有人。", leave: false},
      {name: "明", action: "握紧伞柄", speech: "", leave: false},
    ],
    memories: [{name: "明", belief: "雾里有陷阱", intent: "先别过去"}],
    consequence: "雾更浓了，两条路都看不清尽头。",
    hook: "招手的人没有影子",
    end: false, reason: "", choices: [...CHOICES], choice_details: DETAILS.map(d => ({...d})),
    ...over,
  };
}

function makePerformance(over: Partial<Round> = {}): Performance {
  return {
    scene: {
      chapter: 3, place: "雾港", conflict: "潮声里有人在等", mode: "adventure",
      difficulty: "default", cast: cards.map(c => ({...c, goal: "找到灯塔", secret: "怕黑", boundary: "不丢下同伴"})),
    } as Performance["scene"],
    summary: {id: 71, root: 1, parent_id: null, number: 71, place: "雾港", hook: "没有影子的人", end: false, mode: "adventure"},
    rounds: [round(71, over)],
  };
}

async function mountAdventure(perf: Performance = makePerformance()) {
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
  apiMock.performance.mockResolvedValue(makePerformance());
  apiMock.playRound.mockResolvedValue(makePerformance());
  apiMock.previewCheck.mockResolvedValue({difficulty: 12, modifier: 0, need: 12, probability: 0.45, risk: "mid"});
  apiMock.checkOptions.mockResolvedValue({actor: "舟", known_actor: true, rules_source: "card", attributes: [], skills: []});
});

// ───────────────────────────────────────────────────────────────────────────
// 纯逻辑
// ───────────────────────────────────────────────────────────────────────────
describe("playAdventure 纯逻辑", () => {
  it("approach / risk 中文映射固定，不编造百分比", () => {
    expect(ADVENTURE_APPROACH_LABELS).toEqual({direct: "直接争取", probe: "试探", detour: "另辟蹊径"});
    expect(ADVENTURE_RISK_LABELS).toEqual({low: "低风险", mid: "中风险", high: "高风险"});
    for (const value of Object.values(ADVENTURE_RISK_LABELS)) expect(value).not.toContain("%");
  });

  it("choices 与 details 恰好同长 3 且都合法：返回逐项中文标签与 stakes（可选）", () => {
    const view = adventureChoiceDetails(CHOICES, DETAILS);
    expect(view).toHaveLength(3);
    expect(view!.map(v => v.approachLabel)).toEqual(["直接争取", "试探", "另辟蹊径"]);
    expect(view!.map(v => v.riskLabel)).toEqual(["高风险", "低风险", "中风险"]);
    expect(view!.map(v => v.stakes)).toEqual(["他可能当场翻脸", "", "会多绕一刻钟"]);
    expect(view!.map(v => v.index)).toEqual([0, 1, 2]);
    expect(view![0].approach).toBe("direct");
    expect(view![0].risk).toBe("high");
  });

  it("长度不匹配 / 缺失 / 非数组 → null（整块不消费）", () => {
    expect(adventureChoiceDetails(CHOICES, DETAILS.slice(0, 2))).toBeNull();
    expect(adventureChoiceDetails(CHOICES, [...DETAILS, {...DETAILS[0]}])).toBeNull();
    expect(adventureChoiceDetails(CHOICES.slice(0, 2), DETAILS.slice(0, 2))).toBeNull();
    expect(adventureChoiceDetails([...CHOICES, "第四条"], DETAILS)).toBeNull();
    expect(adventureChoiceDetails(CHOICES, undefined)).toBeNull();
    expect(adventureChoiceDetails(undefined, DETAILS)).toBeNull();
    expect(adventureChoiceDetails(null, null)).toBeNull();
    expect(adventureChoiceDetails("abc", DETAILS)).toBeNull();
  });

  it("任一条不合法 → 整体 null（部分数据完全退回 A/B/C，不显示任何风险）", () => {
    const badApproach = DETAILS.map((d, i) => i === 1 ? {...d, approach: "magic"} : d);
    expect(adventureChoiceDetails(CHOICES, badApproach)).toBeNull();
    const badRisk = DETAILS.map((d, i) => i === 2 ? {...d, risk: "extreme"} : d);
    expect(adventureChoiceDetails(CHOICES, badRisk)).toBeNull();
    const missingRisk = [DETAILS[0], {approach: "probe"}, DETAILS[2]];
    expect(adventureChoiceDetails(CHOICES, missingRisk)).toBeNull();
    const nullDetail = [DETAILS[0], null, DETAILS[2]];
    expect(adventureChoiceDetails(CHOICES, nullDetail)).toBeNull();
    // stakes 可选，非字符串忽略但不影响整块合法性
    const noStakes = DETAILS.map(d => ({approach: d.approach, risk: d.risk}));
    expect(adventureChoiceDetails(CHOICES, noStakes)!.map(v => v.stakes)).toEqual(["", "", ""]);
    const numericStakes = DETAILS.map(d => ({...d, stakes: 7}));
    expect(adventureChoiceDetails(CHOICES, numericStakes)!.map(v => v.stakes)).toEqual(["", "", ""]);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// TheatreView 冒险集成
// ───────────────────────────────────────────────────────────────────────────
describe("TheatreView 冒险岔路罗盘", () => {
  it("合法 3 项：三张选项卡显示 approach/risk/stakes，A/B/C 与原文本、点击填 action + 聚焦都保留", async () => {
    const page = await mountAdventure();
    expect(page.get(".theatre").classes()).toContain("mode-adventure");
    const choices = page.findAll(".choice-card");
    expect(choices).toHaveLength(3);
    expect(choices.map(n => n.find(".choice-letter").text())).toEqual(["A", "B", "C"]);
    expect(choices.map(n => n.find(".choice-text").text())).toEqual(CHOICES);
    expect(choices.map(n => n.attributes("data-approach"))).toEqual(["direct", "probe", "detour"]);
    expect(choices.map(n => n.attributes("data-risk"))).toEqual(["high", "low", "mid"]);

    expect(choices[0].text()).toContain("直接争取");
    expect(choices[0].text()).toContain("高风险");
    expect(choices[0].text()).toContain("他可能当场翻脸");
    expect(choices[0].get("[data-testid=choice-approach]").text()).toBe("直接争取");
    expect(choices[0].get("[data-testid=choice-risk]").text()).toBe("高风险");
    expect(choices[0].get("[data-testid=choice-stakes]").text()).toBe("他可能当场翻脸");
    expect(choices[0].get(".choice-risk").classes()).toContain("risk-high");

    expect(choices[1].text()).toContain("试探");
    expect(choices[1].text()).toContain("低风险");
    expect(choices[1].get(".choice-risk").classes()).toContain("risk-low");
    expect(choices[1].find("[data-testid=choice-stakes]").exists()).toBe(false);

    expect(choices[2].text()).toContain("另辟蹊径");
    expect(choices[2].text()).toContain("中风险");
    expect(choices[2].text()).toContain("会多绕一刻钟");

    // 岔路罗盘提示存在；没有百分比风险
    const compass = page.get("[data-testid=adventure-compass]");
    expect(compass.text()).toContain("岔路罗盘");
    expect(compass.text()).toContain("三条路");
    expect(page.get("[data-testid=choices]").text()).not.toContain("%");

    // 点 B：填入纯 choice 文本（不带标签），并聚焦行动输入
    await choices[1].trigger("click");
    await flushPromises();
    expect((page.get(".act input").element as HTMLInputElement).value).toBe("先找线索");
    expect(page.findAll(".choice-card")[1].classes()).toContain("selected");
    expect(page.findAll(".choice-card")[1].attributes("aria-pressed")).toBe("true");
    expect(page.findAll(".choice-card")[1].text()).toContain("已填入");
    expect(document.activeElement).toBe(page.get(".act input").element);
    expect(apiMock.playRound).not.toHaveBeenCalled();
    page.unmount();
  });

  it("冒险不调用跑团/模拟接口，也不出现骰子或模拟仪表", async () => {
    const page = await mountAdventure();
    expect(page.find("[data-testid=tabletop-stage]").exists()).toBe(false);
    expect(page.find("[data-testid=tabletop-check-options]").exists()).toBe(false);
    expect(page.find("[data-testid=check-preview]").exists()).toBe(false);
    expect(page.find("[data-testid=simulation-console]").exists()).toBe(false);
    expect(apiMock.previewCheck).not.toHaveBeenCalled();
    expect(apiMock.checkOptions).not.toHaveBeenCalled();
    page.unmount();
  });

  it("choice_details 长度不匹配：整块退回纯 A/B/C 文本，不出现任何风险/走法/代价", async () => {
    const perf = makePerformance({choice_details: DETAILS.slice(0, 2) as Round["choice_details"]});
    const page = await mountAdventure(perf);
    const choices = page.findAll(".choice-card");
    expect(choices).toHaveLength(3);
    expect(choices.map(n => n.find(".choice-letter").text())).toEqual(["A", "B", "C"]);
    expect(choices.map(n => n.find(".choice-text").text())).toEqual(CHOICES);
    for (const card of choices) {
      expect(card.find("[data-testid=choice-approach]").exists()).toBe(false);
      expect(card.find("[data-testid=choice-risk]").exists()).toBe(false);
      expect(card.find("[data-testid=choice-stakes]").exists()).toBe(false);
      expect(card.attributes("data-approach")).toBeUndefined();
      expect(card.attributes("data-risk")).toBeUndefined();
    }
    expect(page.find("[data-testid=adventure-compass]").exists()).toBe(false);
    const choicesBox = page.get("[data-testid=choices]");
    for (const word of ["低风险", "中风险", "高风险", "直接争取", "试探", "另辟蹊径", "代价", "他可能当场翻脸"]) {
      expect(choicesBox.text()).not.toContain(word);
    }
    // 仍可点选填入 action 并聚焦
    await choices[0].trigger("click");
    await flushPromises();
    expect((page.get(".act input").element as HTMLInputElement).value).toBe("直接问他");
    expect(document.activeElement).toBe(page.get(".act input").element);
    page.unmount();
  });

  it("部分详情不合法（第 3 条缺 risk）：整体退回纯 A/B/C，不显示前两条的合法风险", async () => {
    const partial = [DETAILS[0], DETAILS[1], {approach: "detour"}];
    const perf = makePerformance({choice_details: partial as Round["choice_details"]});
    const page = await mountAdventure(perf);
    expect(page.findAll(".choice-card")).toHaveLength(3);
    expect(page.find("[data-testid=adventure-compass]").exists()).toBe(false);
    expect(page.findAll("[data-testid=choice-risk]")).toHaveLength(0);
    expect(page.findAll("[data-testid=choice-approach]")).toHaveLength(0);
    expect(page.get("[data-testid=choices]").text()).not.toContain("高风险");
    expect(page.get("[data-testid=choices]").text()).not.toContain("直接争取");
    page.unmount();
  });

  it("旧行没有 choice_details：仍保留 A/B/C 与旧提示；无 player 时禁用并说明原因", async () => {
    const legacy = makePerformance({choices: [...CHOICES], choice_details: undefined});
    const page = await mountAdventure(legacy);
    const cards = page.findAll(".choice-card");
    expect(cards).toHaveLength(3);
    expect(cards.map(n => n.find(".choice-letter").text())).toEqual(["A", "B", "C"]);
    expect(cards.map(n => n.find(".choice-text").text())).toEqual(CHOICES);
    expect(page.find("[data-testid=adventure-compass]").exists()).toBe(false);
    expect(page.get("[data-testid=choices]").text()).not.toContain("风险");
    page.unmount();

    // 无 player：冒险模式需要扮演者 → 选项禁用 + 旧提示，不出现行动输入
    const observer = makePerformance({player: null});
    const page2 = await mountAdventure(observer);
    expect(page2.findAll(".choice-card")).toHaveLength(3);
    expect(page2.findAll(".choice-card").every(n => n.attributes("disabled") !== undefined)).toBe(true);
    const hint = page2.get("[data-testid=choices-hint]");
    expect(hint.text()).toContain("先");
    expect(hint.text()).toContain("扮演");
    expect(page2.find(".act input").exists()).toBe(false);
    await page2.findAll(".choice-card")[0].trigger("click");
    expect(page2.find(".act input").exists()).toBe(false);
    expect(page2.get("[data-testid=play-warning]").text()).toContain("扮演");
    expect(page2.get(".controls .primary").attributes("disabled")).toBeDefined();
    page2.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// 源码 / 移动端 CSS
// ───────────────────────────────────────────────────────────────────────────
describe("冒险模式接入与移动端 CSS 关键规则", () => {
  const view = READ("src/views/TheatreView.vue");
  const util = READ("src/utils/playAdventure.ts");

  it("TheatreView：mode-adventure 配色、罗盘与卡片详情节点、旧 choices testid 全部保留", () => {
    expect(view).toContain("'mode-'+activeMode");
    expect(view).toContain("adventureChoiceDetails");
    expect(view).toContain("adventureAt");
    expect(view).toContain("adventure-compass");
    expect(view).toContain("choice-meta");
    expect(view).toContain("choice-approach");
    expect(view).toContain("choice-risk");
    expect(view).toContain("choice-stakes");
    expect(view).toContain('data-testid="choices"');
    expect(view).toContain("choice-card");
    expect(view).toContain("choice-letter");
    expect(view).toContain("choice-text");
    expect(view).toContain("choices-hint");
    expect(view).toMatch(/\.theatre\.mode-adventure\{[^}]*--accent:/);
    expect(view).toContain(".theatre.mode-adventure .stage");
    expect(view).toContain(".theatre.mode-adventure .choice-card");
    expect(view).not.toMatch(/Math\.random/);
  });

  it("工具：严格 3 项且全合法才消费；已知映射只来自常量；不含随机/百分比", () => {
    expect(util).toContain("choices.length !== 3");
    expect(util).toContain("details.length !== 3");
    expect(util).toContain("直接争取");
    expect(util).toContain("试探");
    expect(util).toContain("另辟蹊径");
    expect(util).toContain("低风险");
    expect(util).toContain("中风险");
    expect(util).toContain("高风险");
    expect(util).not.toContain("%");
    expect(util).not.toMatch(/Math\.random/);
  });

  it("移动端不溢出：choice-meta wrap / stakes 可折行 / 卡片单列布局 / 触控高度 / reduced-motion", () => {
    expect(view).toContain(".choice-card{display:grid;grid-template-columns:auto minmax(0,1fr) auto;");
    expect(view).toMatch(/\.choice-meta\{[^}]*flex-wrap:wrap/);
    expect(view).toMatch(/\.choice-stakes\{[^}]*min-width:0/);
    expect(view).toContain(".choice-card{min-height:44px}");
    expect(view).toMatch(/@media\(max-width:760px\)\{[\s\S]*?\.choice-meta\{gap:4px\}/);
    expect(view).toMatch(/@media\(max-width:520px\)\{[\s\S]*?\.choice-stakes\{flex-basis:100%\}/);
    expect(view).toContain("prefers-reduced-motion:reduce");
  });
});
