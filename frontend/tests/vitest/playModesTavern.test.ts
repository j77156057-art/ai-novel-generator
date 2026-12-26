/**
 * upgrade3 模式体验 · 酒馆（tavern）前端验收。
 *
 * 覆盖：
 * ① 对白第一视觉（TavernSalon）：speech 大字 / action 辅助 / 缺 speech 显示动作、话题氛围、回声与未说出口；
 * ② 公开关系（objects.relationship + accepted ledger）；rejected 不能冒充已发生关系；
 * ③ 私下 memories[].shift 仅作者可见 + 证据原样，绝不进入公开层；
 * ④ 旧数据（无 tavern / 无关系 / 无 shift）空态，不编造；
 * ⑤ 社交快捷键只填 action/speech 不直接发送，aria-label；原有表单/离场保留；
 * ⑥ 酒馆不出现跑团/模拟模块；根 mode-tavern、移动端 CSS、reduced-motion。
 */
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";

import TheatreView from "@/views/TheatreView.vue";
import TavernSalon from "@/components/play/modes/TavernSalon.vue";
import TavernRelations from "@/components/play/modes/TavernRelations.vue";
import type {Lobby, Performance, Round, WorldState} from "@/api/theatre";
import {
  TAVERN_SOCIAL_MOVES,
  tavernMeta,
  tavernRelations,
} from "@/utils/playTavern";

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

const cards = ["舟", "明", "秋"].map((name, i) => ({
  key: "k" + i, version: "v" + i, source: "角色卡", name, debut: 1,
  profile: {identity: "身份" + i, speech: "私有语气" + i},
}));
const room: Lobby = {title: "旧港", short: false, cards, places: [], history: [], before: null, limit: 20};

function round(id = 51, over: Partial<Round> = {}): Round {
  return {
    id, player: "舟", event: "灯芯爆了一下，门帘被风掀起。",
    moves: [
      {name: "明", action: "把酒杯往桌心推了推", speech: "你终于来了。那封信，你看了吗？", leave: false},
      {name: "舟", action: "沉默地坐下，把伞靠在桌边", speech: "", leave: false},
    ],
    memories: [
      {
        name: "明", belief: "他还在试探我", intent: "先把话接住",
        shift: {target: "舟", direction: "靠近", quote: "他愿意再听一句", reason: "对方的语气软了下来"},
      },
      {
        name: "秋", belief: "这事和我无关", intent: "别被卷进去",
        shift: {target: "舟", direction: "戒备", quote: "", reason: ""},
      },
    ],
    consequence: "酒杯停在半空，没有人先开口。",
    hook: "后门的风铃，刚才响过一声。",
    end: false, reason: "",
    tavern: {topic: "那封退回来的信", atmosphere: "烛火昏黄，木门半掩"},
    ...over,
  };
}

function world(): WorldState {
  return {
    version: "play-world-v1",
    turn_count: 2,
    objects: {
      relationship: {
        明: {after: "愿意听舟把话说完", reason: "接住了话头", turn_id: 51, seq: 2},
        秋: {after: "对舟保持戒备", reason: "旧事未清", turn_id: 47, seq: 1},
      },
    },
    ledger: [
      {turn_id: 51, seq: 2, kind: "relationship", target: "明", before: "戒备", after: "愿意听舟把话说完", reason: "接住了话头", accepted: true, reject_reason: ""},
      {turn_id: 51, seq: 1, kind: "relationship", target: "秋", before: "疏远", after: "当场翻脸", reason: "模型越界声明", accepted: false, reject_reason: "unknown: 未采纳"},
      {turn_id: 51, seq: 0, kind: "relationship", target: "幽灵", before: null, after: "突然亲近", reason: "模型编造", accepted: false, reject_reason: "unknown_actor：不在场"},
      {turn_id: 50, seq: 1, kind: "relationship", target: "阿岚", before: "陌生", after: "愿意同桌", reason: "替对方留台阶", accepted: true, reject_reason: ""},
      {turn_id: 51, seq: 3, kind: "item", target: "灯油", before: {qty: 1, unit: "罐"}, after: {qty: 2, unit: "罐"}, reason: "补货", accepted: true, reject_reason: ""},
    ],
  };
}

function makePerformance(id = 51, over: Partial<Round> = {}, w: WorldState | null = world()): Performance {
  const cast = cards.map(c => ({...c, goal: "问清那封信", secret: "信是我寄的", boundary: "不把话说死"}));
  return {
    scene: {
      chapter: 3, place: "打烊前的旧酒馆", conflict: "一封信被退回到桌上", mode: "tavern", cast,
    } as Performance["scene"],
    summary: {id, root: 1, parent_id: null, number: id, place: "打烊前的旧酒馆", hook: "风铃", end: false, mode: "tavern"},
    rounds: [round(id, over)],
    ...(w ? {world_state: w} : {}),
  };
}

async function mountTavern(perf: Performance = makePerformance()) {
  routeState.params = {id: "1"};
  routeState.query = {};
  apiMock.theatre.mockResolvedValue({...room, history: [perf.summary]});
  apiMock.performance.mockResolvedValue(perf);
  const page = mount(TheatreView, {attachTo: document.body, global: {stubs: {RouterLink: true}}});
  await flushPromises();
  return page;
}

function wait(ms = 120) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "");
  apiMock.theatre.mockResolvedValue({...room, history: []});
  apiMock.performance.mockResolvedValue(makePerformance());
  apiMock.playRound.mockResolvedValue(makePerformance(52, {event: "下一回", moves: []}));
  apiMock.previewCheck.mockResolvedValue({difficulty: 12, modifier: 0, need: 12, probability: 0.45, risk: "mid"});
  apiMock.checkOptions.mockResolvedValue({
    actor: "舟", known_actor: true, rules_source: "card", attributes: [], skills: [],
  });
});

// ───────────────────────────────────────────────────────────────────────────
// 纯逻辑：关系推导 / 私下证据 / 社交招法
// ───────────────────────────────────────────────────────────────────────────
describe("playTavern 纯逻辑", () => {
  it("tavernMeta：有才取，空/缺失返回空串，不编造话题或氛围", () => {
    expect(tavernMeta(round(1, {tavern: {topic: " 退回来的信 ", atmosphere: " 烛火昏黄 "}})))
      .toEqual({topic: "退回来的信", atmosphere: "烛火昏黄"});
    expect(tavernMeta(round(2, {tavern: undefined}))).toEqual({topic: "", atmosphere: ""});
    expect(tavernMeta(round(3, {tavern: {topic: "", atmosphere: "   "}}))).toEqual({topic: "", atmosphere: ""});
    expect(tavernMeta(round(4, {tavern: {topic: 42 as unknown as string}}))).toEqual({topic: "", atmosphere: ""});
    expect(tavernMeta(undefined)).toEqual({topic: "", atmosphere: ""});
  });

  it("公开关系：objects + accepted ledger 合并；rejected 不建卡、不进历史，也绝不冒充当前关系", () => {
    const view = tavernRelations(world(), round(51));
    const targets = view.publicRelations.map(item => item.target);
    expect(targets[0]).toBe("明"); // 本回合有公开变化 → 排在最前
    expect(targets).toContain("秋");
    expect(targets).toContain("阿岚"); // 旧数据只有 accepted ledger、没有 objects 时仍能还原
    expect(targets).not.toContain("幽灵"); // rejected 目标绝不出现
    expect(JSON.stringify(view.publicRelations)).not.toContain("幽灵");
    expect(JSON.stringify(view.publicRelations)).not.toContain("突然亲近");
    expect(JSON.stringify(view.publicRelations)).not.toContain("当场翻脸");

    const ming = view.publicRelations.find(item => item.target === "明")!;
    expect(ming.current).toBe("愿意听舟把话说完");
    expect(ming.reason).toBe("接住了话头");
    expect(ming.changedThisRound).toBe(true);
    expect(ming.acceptedChanges).toHaveLength(1);
    expect(ming.acceptedChanges[0]).toMatchObject({before: "戒备", after: "愿意听舟把话说完", reason: "接住了话头"});

    const qiu = view.publicRelations.find(item => item.target === "秋")!;
    // 秋只有 objects 的旧状态；本回合 rejected 的「当场翻脸」不能覆盖它
    expect(qiu.current).toBe("对舟保持戒备");
    expect(qiu.changedThisRound).toBe(false);
    expect(qiu.acceptedChanges).toHaveLength(0);

    const lan = view.publicRelations.find(item => item.target === "阿岚")!;
    expect(lan.current).toBe("愿意同桌");
    expect(lan.acceptedChanges).toHaveLength(1);
    expect(lan.acceptedChanges[0].before).toBe("陌生");

    // 非 relationship 的 accepted 条目不会被算进关系
    expect(view.publicRelations.some(item => item.target === "灯油")).toBe(false);
  });

  it("私下风向：只取本回 memories[].shift 且有 quote/reason 证据的项，不混入公开关系", () => {
    const view = tavernRelations(world(), round(51));
    expect(view.privateShifts).toEqual([
      {owner: "明", target: "舟", direction: "靠近", quote: "他愿意再听一句", reason: "对方的语气软了下来"},
    ]);
    // 秋的 shift 没有 quote/reason → 不列（不编造证据）
    expect(view.privateShifts.some(item => item.owner === "秋")).toBe(false);
    // 公开关系对象里不能出现私下证据
    const publicJson = JSON.stringify(view.publicRelations);
    expect(publicJson).not.toContain("他愿意再听一句");
    expect(publicJson).not.toContain("对方的语气软了下来");
    expect(publicJson).not.toContain("靠近");
  });

  it("空数据：没有关系对象 / 只有 rejected → 公开关系为空；没有 shift → 私下为空", () => {
    const rejectedOnly: WorldState = {
      version: "play-world-v1", objects: {}, turn_count: 1,
      ledger: [
        {turn_id: 60, seq: 1, kind: "relationship", target: "幽灵", before: null, after: "亲密", reason: "编造", accepted: false, reject_reason: "unknown"},
      ],
    };
    const view = tavernRelations(rejectedOnly, round(60, {memories: [{name: "明", belief: "x", intent: "y"}]}));
    expect(view.publicRelations).toEqual([]);
    expect(view.privateShifts).toEqual([]);
    expect(tavernRelations(undefined, undefined)).toEqual({publicRelations: [], privateShifts: []});
  });

  it("社交快捷键：三条、各有 aria-label 与可填内容；「只碰杯不接话」speech 为空", () => {
    expect(TAVERN_SOCIAL_MOVES.map(m => m.label)).toEqual(["轻轻追问", "替对方留台阶", "只碰杯不接话"]);
    for (const move of TAVERN_SOCIAL_MOVES) {
      expect(move.ariaLabel).toContain(move.label);
      expect(move.action.trim().length).toBeGreaterThan(0);
      expect(move.hint.trim().length).toBeGreaterThan(0);
    }
    expect(TAVERN_SOCIAL_MOVES[2].speech).toBe("");
  });
});

// ───────────────────────────────────────────────────────────────────────────
// TheatreView 酒馆集成
// ───────────────────────────────────────────────────────────────────────────
describe("TheatreView 酒馆桌边", () => {
  it("对白第一视觉：speech 大字、action 辅助、缺 speech 显示动作；话题/氛围/回响/未说出口都在", async () => {
    const page = await mountTavern();
    expect(page.get(".theatre").classes()).toContain("mode-tavern");
    const salon = page.get("[data-testid=tavern-salon]");
    expect(salon.attributes("aria-label")).toBe("酒馆桌边");
    expect(salon.text()).toContain("酒馆");
    expect(page.get("[data-testid=tavern-topic]").text()).toBe("那封退回来的信");
    expect(page.get("[data-testid=tavern-atmosphere]").text()).toBe("烛火昏黄，木门半掩");

    // speech 为主：明有 speech → blockquote；action 降为辅助
    const speeches = salon.findAll(".salon-speech");
    expect(speeches).toHaveLength(1);
    expect(speeches[0].text()).toContain("你终于来了。那封信，你看了吗？");
    const actions = salon.findAll(".salon-action");
    expect(actions).toHaveLength(1);
    expect(actions[0].text()).toContain("把酒杯往桌心推了推");
    // 缺 speech 的舟：动作/神态进入主位（.salon-gesture），不是隐藏也不是编台词
    const gestures = salon.findAll(".salon-gesture");
    expect(gestures).toHaveLength(1);
    expect(gestures[0].text()).toContain("沉默地坐下，把伞靠在桌边");
    expect(gestures[0].text()).not.toContain("你终于来了");
    expect(salon.findAll(".salon-turn")).toHaveLength(2);
    // 对白在余波/钩子之前
    const html = salon.html();
    expect(html.indexOf("salon-speech")).toBeGreaterThan(-1);
    expect(html.indexOf("salon-speech")).toBeLessThan(html.indexOf("tavern-consequence"));
    expect(html.indexOf("tavern-consequence")).toBeLessThan(html.indexOf("tavern-hook"));
    expect(page.get("[data-testid=tavern-consequence]").text()).toContain("世界回声");
    expect(page.get("[data-testid=tavern-consequence]").text()).toContain("酒杯停在半空");
    expect(page.get("[data-testid=tavern-hook]").text()).toContain("桌边未说出口");
    expect(page.get("[data-testid=tavern-hook]").text()).toContain("后门的风铃");
    // 旧通用钩子块/对白块不再重复出现（酒馆由沙龙接管）
    expect(page.find(".hook-block").exists()).toBe(false);
    expect(page.find(".speech").exists()).toBe(false);
    page.unmount();
  });

  it("公开层不泄露私下风向：salon 与公开关系都不含 memories / shift；旧 .memory 折叠块保留", async () => {
    const page = await mountTavern();
    const salonText = page.get("[data-testid=tavern-salon]").text();
    for (const secret of ["他还在试探我", "他愿意再听一句", "对方的语气软了下来", "先把话接住", "仅作者可见"]) {
      expect(salonText).not.toContain(secret);
    }
    const publicRelations = page.get("[data-testid=tavern-public-relations]");
    expect(publicRelations.text()).not.toContain("他愿意再听一句");
    expect(publicRelations.text()).not.toContain("对方的语气软了下来");
    expect(publicRelations.text()).not.toContain("他还在试探我");

    // 旧的 .memory 折叠块与文案原样保留（details + 仅作者可见 + 证据）
    const memory = page.get(".memory");
    expect(memory.element.tagName).toBe("DETAILS");
    expect(memory.text()).toContain("幕后 · 他们怎么想");
    expect(memory.text()).toContain("仅作者可见");
    expect(memory.text()).toContain("他还在试探我");
    expect(memory.text()).toContain("他愿意再听一句");
    expect(memory.text()).toContain("对方的语气软了下来");
    page.unmount();
  });

  it("关系与桌风：公开关系卡来自 objects+accepted；rejected 不进关系面板；私下风向独立 details 仅作者可见", async () => {
    const page = await mountTavern();
    const panel = page.get("[data-testid=tavern-relations]");
    expect(panel.text()).toContain("关系与桌风");
    const cards = panel.findAll("[data-testid=tavern-relation]");
    const targets = cards.map(card => card.attributes("data-target"));
    expect(targets).toContain("明");
    expect(targets).toContain("秋");
    expect(targets).toContain("阿岚");
    expect(targets).not.toContain("幽灵");
    const ming = panel.get('[data-testid=tavern-relation][data-target="明"]');
    expect(ming.attributes("data-changed")).toBe("true");
    expect(ming.text()).toContain("愿意听舟把话说完");
    expect(ming.text()).toContain("本回合变化");
    expect(ming.text()).toContain("接住了话头");
    const qiu = panel.get('[data-testid=tavern-relation][data-target="秋"]');
    expect(qiu.text()).toContain("对舟保持戒备");
    expect(qiu.text()).not.toContain("当场翻脸");
    // rejected 只在通用「未生效」账本里出现，绝不在关系面板里
    expect(panel.text()).not.toContain("幽灵");
    expect(panel.text()).not.toContain("突然亲近");
    expect(panel.text()).not.toContain("当场翻脸");

    // 私下风向：details、仅作者可见、证据 quote/reason 原样；无证据的秋不在列表里
    const privateBox = page.get("[data-testid=tavern-private-shifts]");
    expect(privateBox.element.tagName).toBe("DETAILS");
    expect(privateBox.text()).toContain("仅作者可见");
    expect(privateBox.text()).toContain("明");
    expect(privateBox.text()).toContain("靠近");
    expect(privateBox.text()).toContain("他愿意再听一句");
    expect(privateBox.text()).toContain("对方的语气软了下来");
    expect(privateBox.findAll("[data-testid=tavern-private-shift]")).toHaveLength(1);
    expect(privateBox.text()).not.toContain("秋");
    // 旧 .memory 仍在，两处仅作者可见并存
    expect(page.find(".memory").exists()).toBe(true);
    page.unmount();
  });

  it("旧数据降级：没有 tavern 话题/氛围就不显示任何标签；没有关系/没有证据 shift 给出明确空态", async () => {
    const legacyRound = round(61, {
      tavern: undefined,
      memories: [{name: "明", belief: "先看看", intent: "不说话"}],
    });
    const perf = makePerformance(61, legacyRound, null);
    const page = await mountTavern(perf);
    const salon = page.get("[data-testid=tavern-salon]");
    expect(page.find("[data-testid=tavern-topic]").exists()).toBe(false);
    expect(page.find("[data-testid=tavern-atmosphere]").exists()).toBe(false);
    expect(salon.text()).not.toContain("今晚的话题");
    expect(salon.text()).not.toContain("桌边氛围");
    // 话题/氛围无元素；但旧的对白/动作仍正常
    expect(salon.text()).toContain("你终于来了");
    const empty = page.get("[data-testid=tavern-relations-empty]");
    expect(empty.text()).toContain("尚无公开可观察的关系变化");
    expect(page.findAll("[data-testid=tavern-relation]")).toHaveLength(0);
    const privateBox = page.get("[data-testid=tavern-private-shifts]");
    expect(privateBox.text()).toContain("仅作者可见");
    expect(privateBox.text()).toContain("本回没有带证据的私下风向");
    page.unmount();
  });

  it("社交快捷键：只填 action/speech 不发送、不丢离场；aria-label 清楚；点击后聚焦行动输入", async () => {
    const page = await mountTavern();
    const box = page.get("[data-testid=tavern-shortcuts]");
    expect(box.attributes("role")).toBe("group");
    const buttons = box.findAll(".tavern-shortcut");
    expect(buttons).toHaveLength(3);
    expect(buttons.map(b => b.text())).toEqual(TAVERN_SOCIAL_MOVES.map(m =>
      m.label + m.hint));
    for (let i = 0; i < buttons.length; i += 1) {
      expect(buttons[i].attributes("aria-label")).toContain(TAVERN_SOCIAL_MOVES[i].label);
    }
    const inputs = page.findAll(".act .two input");
    expect(inputs).toHaveLength(2);
    const [actionInput, speechInput] = inputs;

    await buttons[0].trigger("click");
    await flushPromises();
    expect((actionInput.element as HTMLInputElement).value).toBe(TAVERN_SOCIAL_MOVES[0].action);
    expect((speechInput.element as HTMLInputElement).value).toBe(TAVERN_SOCIAL_MOVES[0].speech);
    expect(document.activeElement).toBe(actionInput.element);
    expect(apiMock.playRound).not.toHaveBeenCalled();
    expect(buttons[0].classes()).toContain("is-picked");

    // 只碰杯不接话：speech 被清空，action 替换；仍未发送
    await buttons[2].trigger("click");
    await flushPromises();
    expect((actionInput.element as HTMLInputElement).value).toBe(TAVERN_SOCIAL_MOVES[2].action);
    expect((speechInput.element as HTMLInputElement).value).toBe("");
    expect(apiMock.playRound).not.toHaveBeenCalled();

    // 原「行动后离场」仍生效：勾上再提交，move 带 leave:true；没有 declare
    const leave = page.get(".leave-check input");
    await leave.setValue(true);
    await page.get(".controls .primary").trigger("click");
    await flushPromises();
    expect(apiMock.playRound).toHaveBeenCalledTimes(1);
    const body = apiMock.playRound.mock.calls[0][1];
    expect(body.player).toBe("舟");
    expect(body.move).toEqual({action: TAVERN_SOCIAL_MOVES[2].action, speech: "", leave: true});
    expect("declare" in body).toBe(false);
    page.unmount();
  });

  it("酒馆不出现跑团骰子/模拟资源/通用选项模块，也不调用它们的接口", async () => {
    const page = await mountTavern();
    await wait();
    for (const selector of [
      "[data-testid=tabletop-stage]", "[data-testid=tabletop-check-options]",
      "[data-testid=check-preview]", "[data-testid=simulation-console]",
      "[data-testid=simulation-resources]", "[data-testid=simulation-trend]",
      "[data-testid=choices]",
    ]) {
      expect(page.find(selector).exists()).toBe(false);
    }
    expect(apiMock.previewCheck).not.toHaveBeenCalled();
    expect(apiMock.checkOptions).not.toHaveBeenCalled();
    page.unmount();
  });
});

// ───────────────────────────────────────────────────────────────────────────
// 源码 / 可访问性 / 移动端 CSS
// ───────────────────────────────────────────────────────────────────────────
describe("酒馆模式接入与移动端 CSS 关键规则", () => {
  const view = READ("src/views/TheatreView.vue");
  const salon = READ("src/components/play/modes/TavernSalon.vue");
  const relations = READ("src/components/play/modes/TavernRelations.vue");
  const util = READ("src/utils/playTavern.ts");

  it("TheatreView：mode-tavern 配色、专属组件接入、旧 .memory 与表单文案保留", () => {
    expect(view).toContain("'mode-'+activeMode");
    expect(view).toContain("TavernSalon");
    expect(view).toContain("TavernRelations");
    expect(view).toContain("tavernView");
    expect(view).toContain("tavernMood");
    expect(view).toContain("TAVERN_SOCIAL_MOVES");
    expect(view).toContain("applyTavernShortcut");
    expect(view).toMatch(/\.theatre\.mode-tavern\{[^}]*--accent:/);
    expect(view).toContain(".theatre.mode-tavern .stage");
    expect(view).toContain(".tavern-shortcut");
    expect(view).toContain("行动后离场");
    expect(view).toContain("幕后 · 他们怎么想");
    expect(view).toContain("仅作者可见");
    expect(view).not.toMatch(/Math\.random/);
  });

  it("TavernSalon：对白优先结构与公开 props；不含 memories/secret 数据源", () => {
    expect(salon).toContain("salon-speech");
    expect(salon).toContain("salon-gesture");
    expect(salon).toContain("salon-action");
    expect(salon).toContain("tavern-topic");
    expect(salon).toContain("tavern-atmosphere");
    expect(salon).toContain("tavern-consequence");
    expect(salon).toContain("tavern-hook");
    expect(salon).toContain("桌边未说出口");
    expect(salon).toContain("世界回声");
    expect(salon).toContain("对白");
    // 只接收公开 props：不出现 memories / shift / belief
    expect(salon).not.toContain("memories");
    expect(salon).not.toContain("shift");
    expect(salon).not.toContain("belief");
    expect(salon).not.toMatch(/Math\.random/);
  });

  it("TavernRelations：公开关系与私下风向分区、仅作者可见、空态文案", () => {
    expect(relations).toContain("仅作者可见");
    expect(relations).toContain("关系与桌风");
    expect(relations).toContain("tavern-public-relations");
    expect(relations).toContain("tavern-private-shifts");
    expect(relations).toContain("尚无公开可观察的关系变化");
    expect(relations).toContain("未生效/被拒的变化不会出现在这里");
    expect(relations).not.toMatch(/Math\.random/);
    // 工具函数只认 accepted 与 evidence
    expect(util).toContain("entry.accepted !== true");
    expect(util).toContain("if (!quote && !reason) continue");
    expect(util).not.toMatch(/Math\.random/);
  });

  it("移动端不溢出：min-width:0 / wrap / 单列 / 按钮≥40px / reduced-motion", () => {
    for (const source of [salon, relations]) {
      expect(source).toContain("min-width:0");
      expect(source).toContain("flex-wrap:wrap");
      expect(source).toMatch(/@media\(max-width:760px\)/);
      expect(source).toMatch(/@media\(prefers-reduced-motion:reduce\)/);
      expect(source).toContain("overflow-wrap:anywhere");
    }
    expect(salon).toMatch(/@media\(max-width:760px\)\{[\s\S]*?\.salon-speech\{/);
    expect(relations).toContain("grid-template-columns:minmax(0,1fr)");
    // 快捷键：基础 min-height:42px；移动端 46px（≥40px）
    expect(view).toContain("min-height:42px");
    expect(view).toMatch(/@media\(max-width:760px\)\{[\s\S]*?\.tavern-shortcut\{[^}]*min-height:46px/);
    expect(view).toContain("prefers-reduced-motion:reduce");
  });
});
