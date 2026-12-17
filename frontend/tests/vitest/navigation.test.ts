import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

import App from "@/App.vue";
import ProjectNav from "@/components/ProjectNav.vue";
import ProjectWorkspace from "@/views/ProjectWorkspace.vue";
import ProjectAssetsView from "@/views/ProjectAssetsView.vue";

/**
 * 信息架构收敛（2026-12-08）的守卫测试。
 *
 * - 全局导航只放书架、写作、文游、助手，诊断作为独立工具；
 * - 项目内导航只放助手、写作、文游；
 * - 被收敛的页面路由仍在：写作页「⋯ 更多」只留章纲 / 图谱 / 项目资产，
 *   其余资产页从「项目资产」进（该页必须列全，否则就没有可达路径）。
 */

const apiMock = vi.hoisted(() => ({
  listProjects: vi.fn(),
  getProject: vi.fn(),
  listNovels: vi.fn(),
  listGenerations: vi.fn(),
  listSnapshots: vi.fn(),
  listSnapshotGroups: vi.fn(),
  listProposals: vi.fn(),
  listStoryCards: vi.fn(),
  getBackground: vi.fn(),
  listForeshadows: vi.fn(),
  listAlerts: vi.fn(),
  listNarrativeTiers: vi.fn(),
  listDistillJobs: vi.fn(),
  listStyleDistills: vi.fn(),
  getLlmConfig: vi.fn(),
}));

vi.mock("@/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
  planGateStatus: () => null,
}));

/** 路由状态可切换：App 用「无项目 id」，写作页用「projectId=8」。 */
const routeState = vi.hoisted(() => ({
  params: {} as Record<string, string>,
  path: "/projects",
}));

/** push 断言用：页面把能力交给助手时应带 ?ask= 跳到助手页。 */
const routerPush = vi.hoisted(() => vi.fn());

vi.mock("vue-router", () => ({
  useRoute: () => ({
    params: routeState.params,
    path: routeState.path,
    query: {},
    meta: { title: "创作项目" },
  }),
  useRouter: () => ({ push: routerPush, replace: vi.fn() }),
}));

/** RouterLink 替身：输出真实 href，便于断言跳转目标。 */
const RouterLinkStub = {
  props: ["to"],
  template: `<a :href="typeof to === 'string' ? to : to?.path"><slot /></a>`,
};

function mountApp() {
  return mount(App, {
    global: {
      stubs: {
        RouterLink: RouterLinkStub,
        RouterView: { template: "<div />" },
      },
    },
  });
}

describe("全局导航：四页形态", () => {
  beforeEach(() => {
    routeState.params = {};
    routeState.path = "/projects";
    apiMock.listProjects.mockResolvedValue([]);
  });

  it("侧栏保留「书架 / 写作 / 文游 / 助手」四个入口", async () => {
    const wrapper = mountApp();
    await flushPromises();
    const links = wrapper.findAll("nav.nav a");
    expect(links.map((a) => a.text())).toEqual(["书架", "写作", "文游", "助手"]);
    expect(wrapper.get('.utilities a[aria-label="运行诊断"]').attributes("href")).toBe("/diagnostics");
    wrapper.unmount();
  });

  it("语料库与模型设置不再占全局导航", async () => {
    const wrapper = mountApp();
    await flushPromises();
    const text = wrapper.find("nav.nav").text();
    expect(text).not.toContain("语料库");
    expect(text).not.toContain("模型设置");
    wrapper.unmount();
  });

  it("没有当前作品时，「写作」回落到书架而不是猜一本书", async () => {
    const wrapper = mountApp();
    await flushPromises();
    const writing = wrapper.findAll("nav.nav a").find((a) => a.text() === "写作");
    expect(writing?.attributes("href")).toBe("/projects");
    wrapper.unmount();
  });
});

describe("返回上一页", () => {
  beforeEach(() => {
    routeState.params = { id: "8" };
    routeState.path = "/projects/8/outline";
    apiMock.listProjects.mockResolvedValue([]);
    // jsdom 的历史状态里没有站内上一页：按钮应回落到写作页而不是原地不动。
    window.history.replaceState(null, "");
  });

  it("没有站内历史时，回到本项目的写作页", async () => {
    const wrapper = mountApp();
    await flushPromises();
    const back = wrapper.find("button.back-btn");
    expect(back.exists()).toBe(true);
    routerPush.mockClear();
    await back.trigger("click");
    expect(routerPush).toHaveBeenCalledWith("/projects/8");
    wrapper.unmount();
  });

  it("书架上不显示返回按钮", async () => {
    routeState.params = {};
    routeState.path = "/projects";
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find("button.back-btn").exists()).toBe(false);
    wrapper.unmount();
  });
});

describe("项目导航：创作三项", () => {
  it("助手、写作和文游是唯一常驻入口", () => {
    const wrapper = mount(ProjectNav, {
      props: { projectId: 8 },
      global: { stubs: { RouterLink: RouterLinkStub } },
    });
    const links = wrapper.findAll("a");
    expect(links.map((a) => a.text())).toEqual(["助手", "写作", "文游"]);
    expect(links[0].attributes("href")).toBe("/projects/8/assistant");
    expect(links[1].attributes("href")).toBe("/projects/8");
    expect(links[2].attributes("href")).toBe("/projects/8/play");
    expect(links[2].classes()).toContain("featured");
    expect(links[2].find("svg").exists()).toBe(true);
    wrapper.unmount();
  });
});

describe("写作页「⋯ 更多」过渡入口", () => {
  function projectFixture() {
    return {
      id: 8,
      title: "测试项目",
      target_length: 5000,
      mode: "quick",
      status: "created",
      style_dims: null,
      outline: null,
      created_at: null,
      genre: "悬疑",
      style: "知乎盐选",
      premise: "测试前提",
      reference_novel_ids: [],
      plot_bible: null,
      generation_length: 3000,
      segment_count: 0,
      narrative_tier: null,
      style_narrative: null,
      active_novel_id: null,
      continuation_novel_id: null,
      work_type: "long",
    };
  }

  beforeEach(() => {
    routeState.params = { id: "8" };
    routeState.path = "/projects/8";
    apiMock.getProject.mockResolvedValue(projectFixture());
    apiMock.listNovels.mockResolvedValue([]);
    apiMock.listGenerations.mockResolvedValue([]);
    apiMock.listSnapshots.mockResolvedValue({ items: [] });
    apiMock.listSnapshotGroups.mockResolvedValue({ items: [] });
    apiMock.listProposals.mockResolvedValue({ proposals: [] });
    apiMock.listStoryCards.mockResolvedValue({ kinds: [], seeded: true, cards: [] });
    apiMock.getBackground.mockResolvedValue({ background: {} });
    apiMock.listForeshadows.mockResolvedValue({
      project_id: 8,
      entries: [],
      summary: { open: 0, resolved: 0, dropped: 0 },
      legacy: [],
      kg: { importable: [], resolvable: [] },
    });
    apiMock.listAlerts.mockResolvedValue({ items: [], by_severity: { err: 0, warn: 0 }, rules: {} });
    apiMock.listNarrativeTiers.mockResolvedValue({ tiers: [], default: "full" });
    apiMock.listDistillJobs.mockResolvedValue({ items: [] });
    apiMock.listStyleDistills.mockResolvedValue({ items: [] });
    apiMock.getLlmConfig.mockResolvedValue(null);
  });

  it("「⋯ 更多」先给「交给助手」，再保留页面入口", async () => {
    const wrapper = mount(ProjectWorkspace, {
      shallow: true,
      global: {
        stubs: {
          RouterLink: RouterLinkStub,
          RouterView: { template: "<div />" },
        },
      },
    });
    await flushPromises();
    await flushPromises();

    const details = wrapper.find("details.more-pages");
    expect(details.exists()).toBe(true);
    expect(details.text()).toContain("交给助手");
    // agent 已覆盖的能力走对话入口（按钮），不再是跳隐藏页的链接。
    const agentItems = details.findAll("button.more-pages-item");
    expect(agentItems.length).toBeGreaterThanOrEqual(4);
    // 页面入口只留三条：其余资产页统一从「项目资产」进。
    const pageLinks = details.findAll("a");
    expect(pageLinks.map((a) => a.text())).toEqual(["章纲", "知识图谱", "项目资产"]);
    expect(pageLinks.map((a) => a.attributes("href"))).toEqual([
      "/projects/8/outline",
      "/projects/8/kg",
      "/projects/8/assets",
    ]);

    routerPush.mockClear();
    await agentItems[0].trigger("click");
    expect(routerPush).toHaveBeenCalledWith({
      path: "/projects/8/assistant",
      query: { ask: expect.stringContaining("图谱") },
    });

    wrapper.unmount();
  });

  it("隐藏页仍可达：直接入口三条，其余资产页从「项目资产」列全", async () => {
    const wrapper = mount(ProjectWorkspace, {
      shallow: true,
      global: {
        stubs: {
          RouterLink: RouterLinkStub,
          RouterView: { template: "<div />" },
        },
      },
    });
    await flushPromises();
    await flushPromises();

    const details = wrapper.find("details.more-pages");
    expect(details.exists()).toBe(true);

    const hrefs = details
      .findAll("a")
      .map((a) => a.attributes("href"))
      .filter(Boolean) as string[];
    // 写作页只留三条直接入口。
    for (const path of ["outline", "kg", "assets"]) {
      expect(hrefs).toContain(`/projects/8/${path}`);
    }
    // 其余资产页不在写作页铺开，避免菜单变成一堵墙。
    for (const path of ["materials", "digest", "templates", "cards", "power", "dungeons", "genre-packs"]) {
      expect(hrefs).not.toContain(`/projects/8/${path}`);
    }
    wrapper.unmount();

    // 但它们必须还能从「项目资产」进，否则就成了藏起来打不开的页面。
    const assets = mount(ProjectAssetsView, {
      global: { stubs: { RouterLink: RouterLinkStub } },
    });
    await flushPromises();
    const assetHrefs = assets.findAll("a").map((a) => a.attributes("href"));
    for (const path of [
      "digest",
      "templates",
      "cards",
      "power",
      "dungeons",
      "genre-packs",
      "materials",
    ]) {
      expect(assetHrefs).toContain(`/projects/8/${path}`);
    }
    assets.unmount();
  });
});
