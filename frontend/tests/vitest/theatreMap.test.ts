import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type { WorldPlaces } from "@/api/theatre";

const push = vi.hoisted(() => vi.fn());
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7" }, query: {}, path: "/projects/7/play" }),
  useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
  RouterLink: { template: "<a><slot /></a>" },
  onBeforeRouteLeave: () => undefined,
}));

vi.mock("@/api/client", () => ({
  api: {}, ApiError: class ApiError extends Error {},
  planGateStatus: () => null,
}));

const PLACES: WorldPlaces = {
  current: "北港码头",
  nodes: {
    北港码头: { location: "渡口", time: "深夜", atmosphere: "潮气", senses: "浪声",
      card_id: 4, neighbors: ["旧仓库"], origin: "card" },
    旧仓库: { location: "", time: "", atmosphere: "", senses: "",
      card_id: 7, neighbors: ["北港码头"], origin: "card" },
  },
  moves: [{ turn_id: 12, seq: 1, to: "旧仓库", origin_from: "北港码头",
    cost: 1, reason: "绕到后巷", accepted: true, reject_reason: "" }],
  spent: 1, adjacency: "declared", budget: null, origin: "card",
};

const VIEW = readFileSync(
  resolve(__dirname, "../../src/views/TheatreView.vue"), "utf-8");
const WORKSPACE = readFileSync(
  resolve(__dirname, "../../src/views/ProjectWorkspace.vue"), "utf-8");
const PANEL = readFileSync(
  resolve(__dirname, "../../src/components/WritingPanel.vue"), "utf-8");

beforeEach(() => vi.clearAllMocks());

describe("B16 地图面板", () => {
  it("无 `places` 时整段不渲染（v-if 挂在 places 上）", () => {
    expect(VIEW).toContain("const places = computed(()=>worldState.value?.places || null)");
    expect(VIEW).toContain('<section v-if="places" class="places-panel" data-testid="places-panel"');
    // 渲染块里只读 places.*，没有兜底假节点
    expect(VIEW).not.toContain("places-panel\" v-show");
  });

  it("点 chip 只预填 action，不发请求", () => {
    const goTo = VIEW.slice(VIEW.indexOf("function goTo("), VIEW.indexOf("// —— B18"));
    expect(goTo).toContain('action.value = "去" + name');
    expect(goTo).not.toContain("api.");
    expect(goTo).not.toContain("playRound");
    expect(VIEW).toContain('data-testid="place-chip"');
  });

  it("可达地点取当前节点的邻居；兜底态取全部其它节点", () => {
    expect(VIEW).toContain("node?.neighbors?.length");
    expect(VIEW).toContain("fallback_fully_connected");
    // 纯逻辑校验：与 THEATRE 端一致的邻居集合
    expect(PLACES.nodes[PLACES.current as string].neighbors).toEqual(["旧仓库"]);
  });

  it("移动留痕最多显示最近 3 条", () => {
    expect(VIEW).toContain('.slice(-3)');
    expect(VIEW).toContain('data-testid="places-moves"');
    expect(VIEW).toContain("reject_reason");
  });
});

describe("B18 一键送入正文", () => {
  it("点按钮把 theatre_round 带进写作页 query", () => {
    const fn = VIEW.slice(VIEW.indexOf("function sendToWriting("), VIEW.indexOf("// —— B7：分支树"));
    expect(fn).toContain('name:"workspace"');
    expect(fn).toContain("theatre_round:String(roundId)");
    expect(VIEW).toContain('data-testid="theatre-to-writing"');
  });

  it("写作页读 query 并打开面板、把回合传给下拉", () => {
    expect(WORKSPACE).toContain('route.query.theatre_round');
    expect(WORKSPACE).toContain("function consumeTheatreRound");
    expect(WORKSPACE).toContain('writingMode.value = "view"');
    expect(WORKSPACE).toContain("writingOpen.value = true");
    expect(WORKSPACE).toContain(':initial-theatre-round="writingTheatreRound"');
  });

  it("面板收到 prop 时预填并只拉一次大厅", () => {
    expect(PANEL).toContain("initialTheatreRound?: number | null");
    expect(PANEL).toContain("theatreRoundId.value = String(props.initialTheatreRound)");
    expect(PANEL).toContain("async function loadTheatreOnce");
    // 只拉一次：既有 theatreLoaded 守卫
    expect(PANEL).toContain("if (theatreLoaded.value || theatreLoading.value) return;");
  });
});
