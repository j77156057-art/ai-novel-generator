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
});

describe("文游分区首页（B6）", () => {
  it("V1：分区首页可见 4 款游戏，每款都有开一局入口", async () => {
    const wrapper = mountHub();
    await flushPromises();
    const games = wrapper.findAll(".ph-game");
    expect(games.map(g => g.find("h2").text())).toEqual(
      ["文字冒险", "跑团", "模拟经营", "角色剧场"]);
    // 角色剧场内部保留两个 mode（Q12），因此有两个入口。
    expect(games[3].findAll("button").map(b => b.text())).toEqual(
      ["开一局（scene）", "开一局（tavern）"]);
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
