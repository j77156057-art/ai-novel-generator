import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { flushPromises, mount } from "@vue/test-utils";

import PlayHub from "@/views/PlayHub.vue";
import type { PlayGenreSpec, PlaySession } from "@/api/theatre";

const apiMock = vi.hoisted(() => ({
  playSessions: vi.fn(),
  createPlaySession: vi.fn(),
  sealPlaySession: vi.fn(),
  packPlayOverview: vi.fn(),
  createPackPlaySession: vi.fn(),
}));
vi.mock("@/api/client", () => ({ api: apiMock, ApiError: class ApiError extends Error {} }));

const push = vi.hoisted(() => vi.fn());
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7" }, path: "/projects/7/play", query: {} }),
  useRouter: () => ({ push }),
  RouterLink: { template: "<a><slot /></a>" },
}));

const GENRES: PlayGenreSpec[] = [
  { genre: "adventure", label: "文字冒险", description: "一个场景、几次选择", modes: ["adventure"] },
  { genre: "tabletop", label: "跑团", description: "按检定裁决行动", modes: ["tabletop"] },
  { genre: "simulation", label: "模拟经营", description: "六个时段推进一段经营", modes: ["simulation"] },
  { genre: "theatre", label: "角色剧场", description: "多人同场，各演各的角色", modes: ["scene", "tavern"] },
];

function session(over: Partial<PlaySession> = {}): PlaySession {
  return {
    id: 11, genre: "theatre", mode: "scene", title: "北港夜话", root_id: 5,
    status: "active", turn_count: 3, last_turn_id: 9, checkpoints: [],
    created_at: "2026-12-25T00:00:00Z", sealed_at: null, ...over,
  };
}

function mountHub() {
  return mount(PlayHub, { global: { stubs: { ProjectNav: true, RouterLink: true } } });
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.playSessions.mockResolvedValue({ genres: GENRES, sessions: [session()] });
  apiMock.createPlaySession.mockResolvedValue({ session: session({ id: 21 }) });
  apiMock.sealPlaySession.mockResolvedValue({ session: session({ status: "sealed" }) });
  apiMock.packPlayOverview.mockResolvedValue({ packs: [], sessions: [] });
  apiMock.createPackPlaySession.mockResolvedValue({
    session: { id: 31, pack_id: "demo-pack", pack_name: "修仙宗门模拟器", title: "修仙宗门模拟器" },
    snapshot: {},
  });
});

describe("文游分区首页（B6）", () => {
  it("V1：分区首页可见 4 款游戏，每款都有开一局入口", async () => {
    const wrapper = mountHub();
    await flushPromises();
    const games = wrapper.findAll(".ph-game");
    expect(games.map(g => g.find("h2").text())).toEqual(
      ["文字冒险", "跑团", "模拟经营", "角色剧场"]);
    // 角色剧场内部保留两个 mode（Q12），因此有一个「开一局」标签 + 两个中文模式入口；
    // 不把 scene / tavern 这类内部键暴露到用户可见文案。
    expect(games[3].find(".ph-modes").text()).toContain("开一局");
    expect(games[3].findAll("button").map(b => b.text())).toEqual(["场景", "酒馆"]);
    expect(games[3].findAll("button").map(b => b.attributes("aria-label"))).toEqual([
      "开一局：角色剧场 · 场景",
      "开一局：角色剧场 · 酒馆",
    ]);
    expect(apiMock.playSessions).toHaveBeenCalledWith(7);
    wrapper.unmount();
  });

  it("每局可继续 / 另开 / 封存", async () => {
    const wrapper = mountHub();
    await flushPromises();
    const actions = wrapper.find(".ph-session-actions");
    expect(actions.findAll("button").map(b => b.text())).toEqual(["继续", "另开", "封存"]);

    await actions.findAll("button")[0].trigger("click");
    expect(push).toHaveBeenCalledWith("/projects/7/play/11");

    await actions.findAll("button")[1].trigger("click");
    await flushPromises();
    expect(apiMock.createPlaySession).toHaveBeenCalledWith(
      7, expect.objectContaining({ genre: "theatre", mode: "scene" }));
    expect(push).toHaveBeenLastCalledWith("/projects/7/play/21");

    await actions.findAll("button")[2].trigger("click");
    await flushPromises();
    expect(apiMock.sealPlaySession).toHaveBeenCalledWith(7, 11);
    expect(wrapper.find(".ph-session.sealed").exists()).toBe(true);
    wrapper.unmount();
  });

  it("开一局先建 session 再跳到排演页（不自动开演）", async () => {
    const wrapper = mountHub();
    await flushPromises();
    await wrapper.findAll(".ph-game")[0].find("button").trigger("click");
    await flushPromises();
    expect(apiMock.createPlaySession).toHaveBeenCalledWith(
      7, expect.objectContaining({ genre: "adventure" }));
    expect(Object.keys(apiMock.createPlaySession.mock.calls[0][1])).not.toContain("root_id");
    expect(push).toHaveBeenCalledWith("/projects/7/play/21");
    wrapper.unmount();
  });

  it("还没有开局时给出可读提示，不画空白", async () => {
    apiMock.playSessions.mockResolvedValue({ genres: GENRES, sessions: [] });
    const wrapper = mountHub();
    await flushPromises();
    expect(wrapper.text()).toContain("还没有开局");
    wrapper.unmount();
  });

  it("读取失败显示原因而不是空白分区", async () => {
    apiMock.playSessions.mockRejectedValue(new Error("网络断了"));
    const wrapper = mountHub();
    await flushPromises();
    expect(wrapper.text()).toContain("读取失败");
    wrapper.unmount();
  });

  it("路由：/play 是分区首页，/play/:sid 仍是既有 TheatreView，/theatre 重定向保留", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/router/index.ts"), "utf-8");
    expect(source).toContain('path: "/projects/:id/play"');
    expect(source).toContain('component: () => import("@/views/PlayHub.vue")');
    expect(source).toContain('path: "/projects/:id/play/:sid"');
    expect(source).toContain('name: "play-session"');
    // 既有 TheatreView 承载排演，且 5 模式下拉没有被动过。
    const theatre = readFileSync(
      resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
    for (const mode of ["scene", "adventure", "tavern", "tabletop", "simulation"]) {
      expect(theatre).toContain(mode);
    }
    expect(source).toMatch(/path: "\/projects\/:id\/theatre"[\s\S]{0,200}redirect:/);
  });
});

describe("文游分区首页 · 自定义模式（模式工坊）", () => {
  const PACKS = [{
    id: "demo-pack", name: "修仙宗门模拟器", description: "从炼气到飞升的六十年。",
    glyph: "☯", accent: "#166953", status: "enabled", builtin: false, revision: 1,
    attribute_count: 24, derived_count: 6, action_count: 10, ending_count: 6,
    turn_label: "年", max_turns: 60,
  }];
  const PACK_SESSIONS = [
    { id: 5, project_id: 7, pack_id: "demo-pack", pack_revision: 1, pack_name: "修仙宗门模拟器",
      pack_glyph: "☯", pack_accent: "#166953", title: "我的修仙局", status: "active" as const,
      turn: 12, max_turns: 60, turn_label: "年", ending: null, event_count: 11,
      created_at: "2026-12-27T02:00:00Z", updated_at: "2026-12-27T02:10:00Z" },
    { id: 4, project_id: 7, pack_id: "demo-pack", pack_revision: 1, pack_name: "修仙宗门模拟器",
      pack_glyph: "☯", pack_accent: "#166953", title: "上一世", status: "ended" as const,
      turn: 60, max_turns: 60, turn_label: "年",
      ending: { id: "turn_limit", title: "道途未竟", summary: "六十年已过。", when: "turn >= 60", tone: "neutral" as const },
      event_count: 60, created_at: "2026-12-26T02:00:00Z", updated_at: "2026-12-26T03:00:00Z" },
  ];

  it("启用后的自定义模式与既有四款游戏并列出现，不替换旧入口", async () => {
    apiMock.packPlayOverview.mockResolvedValue({ packs: PACKS, sessions: PACK_SESSIONS });
    const wrapper = mountHub();
    await flushPromises();
    expect(apiMock.packPlayOverview).toHaveBeenCalledWith(7);
    // 旧 4 款游戏与旧局仍在
    expect(wrapper.findAll(".ph-game").length).toBe(4);
    expect(wrapper.text()).toContain("北港夜话");
    // 自定义模式区
    const custom = wrapper.get('[data-testid="play-custom-packs"]');
    expect(custom.text()).toContain("自定义模式");
    expect(custom.text()).toContain("修仙宗门模拟器");
    expect(custom.text()).toContain("30 项属性");
    expect(custom.text()).toContain("10 行动");
    expect(custom.text()).toContain("60 年");
    expect(custom.findAll(".ph-custom-card").length).toBe(1);
    expect(custom.text()).toContain("我的修仙局");
    expect(custom.text()).toContain("第 12 年 / 共 60 年");
    expect(custom.text()).toContain("上一世");
    expect(custom.text()).toContain("已结束 · 道途未竟");
    // 已结束的存档只提供回看，不提供另开
    const endedRow = custom.findAll(".ph-pack-session")[1];
    expect(endedRow.text()).toContain("回看");
    expect(endedRow.text()).not.toContain("另开");
    // 分区顶部始终有模式工坊入口（测试里 RouterLink 被 stub，插槽文本不渲染，检查入口存在）
    expect(wrapper.find(".ph-workshop-link").exists()).toBe(true);
    wrapper.unmount();
  });

  it("开一局自定义模式：创建模式包局并跳到独立舞台 /pack-play/:sid", async () => {
    apiMock.packPlayOverview.mockResolvedValue({ packs: PACKS, sessions: [] });
    const wrapper = mountHub();
    await flushPromises();
    await wrapper.get(".ph-pack-open").trigger("click");
    await flushPromises();
    expect(apiMock.createPackPlaySession).toHaveBeenCalledTimes(1);
    const [pid, body] = apiMock.createPackPlaySession.mock.calls[0];
    expect(pid).toBe(7);
    expect(body.pack_id).toBe("demo-pack");
    expect(body.request_id).toMatch(/^pack-open-/);
    expect(push).toHaveBeenCalledWith("/projects/7/pack-play/31");
    wrapper.unmount();
  });

  it("继续/另开自定义存档：回看已结束局、另开生成新局", async () => {
    apiMock.packPlayOverview.mockResolvedValue({ packs: PACKS, sessions: PACK_SESSIONS });
    const wrapper = mountHub();
    await flushPromises();
    const rows = wrapper.findAll(".ph-pack-session");
    // 活动局「继续」→ 舞台
    await rows[0].findAll("button")[0].trigger("click");
    expect(push).toHaveBeenCalledWith("/projects/7/pack-play/5");
    // 活动局「另开」→ 创建新局后跳转
    push.mockClear();
    apiMock.createPackPlaySession.mockResolvedValueOnce({
      session: { id: 33, pack_id: "demo-pack", pack_name: "修仙宗门模拟器", title: "修仙宗门模拟器" },
      snapshot: {},
    });
    await rows[0].findAll("button")[1].trigger("click");
    await flushPromises();
    expect(apiMock.createPackPlaySession).toHaveBeenCalledWith(7, expect.objectContaining({
      pack_id: "demo-pack", request_id: expect.stringMatching(/^pack-reopen-/),
    }));
    expect(push).toHaveBeenCalledWith("/projects/7/pack-play/33");
    wrapper.unmount();
  });

  it("自定义模式接口失败不拖垮旧四款游戏", async () => {
    apiMock.packPlayOverview.mockRejectedValue(new Error("模式包服务暂时不可用"));
    const wrapper = mountHub();
    await flushPromises();
    expect(wrapper.findAll(".ph-game").length).toBe(4);
    expect(wrapper.find('[data-testid="play-custom-packs"]').exists()).toBe(false);
    expect(wrapper.text()).not.toContain("读取失败");
    wrapper.unmount();
  });
});
