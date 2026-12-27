import { createRouter, createWebHistory, type RouteLocationGeneric } from "vue-router";
import { ApiError, api, setUnauthorizedHandler } from "@/api/client";

const routes = [
  {
    // 登录页：只有后端设了 APP_PASSWORD 才会被用到（没设则守卫直接放行，
    // 直接访问 /login 也只是看到一个「未启用登录」的提示页）。
    path: "/login",
    name: "login",
    component: () => import("@/views/LoginView.vue"),
    meta: { title: "登录" },
  },
  // 书架是应用入口。先让作者确认当前作品，再进入正文、助手或文游，
  // 避免启动时静默挑选一个项目作为对话上下文。
  { path: "/", redirect: "/projects" },
  {
    path: "/corpus",
    name: "corpus",
    component: () => import("@/views/CorpusView.vue"),
    meta: { title: "语料库", idx: "01" },
  },
  {
    path: "/projects",
    name: "projects",
    component: () => import("@/views/ProjectsView.vue"),
    meta: { title: "创作项目", idx: "02" },
  },
  {
    path: "/projects/:id",
    name: "workspace",
    component: () => import("@/views/ProjectWorkspace.vue"),
    meta: { title: "项目工作台", idx: "02" },
  },
  {
    // 助手工作台是**项目级**资源，所以挂在 /projects/:id 之下而不是顶层
    // /assistant/:projectId：与既有的 /projects/:id 保持同一参数名（id），
    // 项目相关 URL 聚在一处，也不会和未来顶层路由抢命名空间。
    path: "/projects/:id/assistant",
    name: "assistant",
    component: () => import("@/views/AssistantWorkspace.vue"),
    meta: { title: "助手工作台", idx: "02" },
  },
  {
    // KG v3.0 工作台：9 表读侧可视化（切片/情报/时间线/Judge/关系）。
    // 项目级资源，与助手工作台同逻辑挂在 /projects/:id 之下。
    path: "/projects/:id/kg",
    name: "kg-workspace",
    component: () => import("@/views/KgWorkspace.vue"),
    meta: { title: "知识图谱", idx: "02" },
  },
  {
    // 分区首页（B6）：四款游戏 + 已开的局。
    path: "/projects/:id/play",
    name: "play",
    component: () => import("@/views/PlayHub.vue"),
    meta: { title: "文游", idx: "02" },
  },
  {
    // 一局的排演：既有 TheatreView 原样承载（路由与 5 模式下拉一行未改）。
    path: "/projects/:id/play/:sid",
    name: "play-session",
    component: () => import("@/views/TheatreView.vue"),
    meta: { title: "文游", idx: "02" },
  },
  {
    // 模式工坊（ModePack v1）：自然语言生成/修改可玩数值模式 → 校验/自动模拟 → 预览 → 启用。
    path: "/projects/:id/workshop",
    name: "mode-workshop",
    component: () => import("@/views/ModeWorkshopView.vue"),
    meta: { title: "模式工坊", idx: "02" },
  },
  {
    // 模式包局舞台：与旧 /play/:sid 的 TheatreView 完全独立（通用数值模拟运行时）。
    path: "/projects/:id/pack-play/:sid",
    name: "pack-play-session",
    component: () => import("@/views/PackStageView.vue"),
    meta: { title: "模式包局", idx: "02" },
  },
  {
    // 引擎工坊（阶段三）：受限任务提案 → 隔离 worktree → 门禁 → 待审批 → 人工批准/拒绝。
    path: "/projects/:id/engine-workshop",
    name: "engine-workshop",
    component: () => import("@/views/EngineWorkshopView.vue"),
    meta: { title: "引擎工坊", idx: "02" },
  },
  {
    // 创作工坊（写作包 WritingPack v1）：把「包 + 工坊」推广到写作工作流 / 章节视图 / 设定面板。
    path: "/projects/:id/writing-workshop",
    name: "writing-workshop",
    component: () => import("@/views/WritingWorkshopView.vue"),
    meta: { title: "创作工坊", idx: "02" },
  },
  {
    // 章节视图（只读一等页面）：按本作品启用的 chapter_view 写作包渲染真实章纲/进度/正文字数。
    path: "/projects/:id/chapter-view",
    name: "chapter-view",
    component: () => import("@/views/WritingPackSurfaceView.vue"),
    props: { surface: "chapter_view" },
    meta: { title: "章节视图", idx: "02" },
  },
  {
    // 设定面板（只读一等页面）：按本作品启用的 setting_panel 写作包渲染真实剧情圣经/伏笔/设定卡。
    path: "/projects/:id/setting-panel",
    name: "setting-panel",
    component: () => import("@/views/WritingPackSurfaceView.vue"),
    props: { surface: "setting_panel" },
    meta: { title: "设定面板", idx: "02" },
  },
  {
    path: "/projects/:id/theatre",
    name: "theatre",
    redirect: (to: RouteLocationGeneric) => ({ name: "play", params: to.params, query: to.query }),
    meta: { title: "角色剧场", idx: "02" },
  },
  {
    path: "/projects/:id/story-plan",
    name: "story-plan",
    component: () => import("@/views/StoryPlanView.vue"),
    meta: { title: "全书总纲", idx: "02" },
  },
  {
    path: "/projects/:id/outline-room",
    name: "outline-room",
    component: () => import("@/views/OutlineRoomView.vue"),
    meta: { title: "大纲共创", idx: "02" },
  },
  {
    // 章纲写入/编辑：逐章状态（已确认/缺失/超出末章）、校验回执、AI 起草。
    // 独立页而不是塞进工作台：章纲是长列表，编辑与生成正文的节奏也不同。
    path: "/projects/:id/outline",
    name: "chapter-outline",
    component: () => import("@/views/ChapterOutlineView.vue"),
    meta: { title: "章纲", idx: "02" },
  },
  {
    // 全书摘要：书级产物（跨项目复用），提交挂在项目下（后台任务表项目列必填）。
    path: "/projects/:id/digest",
    name: "book-digest",
    component: () => import("@/views/BookDigestView.vue"),
    meta: { title: "全书摘要", idx: "02" },
  },
  {
    // 人物塑造模板：库里按档位存多份，应用后才进入本项目生成提示。
    path: "/projects/:id/templates",
    name: "character-template",
    component: () => import("@/views/CharacterTemplateView.vue"),
    meta: { title: "人物模板", idx: "02" },
  },
  {
    // 角色卡：身份 / 能力 / 声纹 / 关系的静态档案（与角色状态分开）。
    path: "/projects/:id/cards",
    name: "character-cards",
    component: () => import("@/views/CharacterCardsView.vue"),
    meta: { title: "角色卡", idx: "02" },
  },
  {
    // 力量体系：修炼体系 + 档位分层 + 角色修炼档案。
    path: "/projects/:id/power",
    name: "power-system",
    component: () => import("@/views/PowerSystemView.vue"),
    meta: { title: "力量体系", idx: "02" },
  },
  {
    // 副本结构：无限流 / 规则怪谈这类题材的骨架（存在 plot_bible.dungeons）。
    path: "/projects/:id/dungeons",
    name: "dungeons",
    component: () => import("@/views/DungeonView.vue"),
    meta: { title: "副本结构", idx: "02" },
  },
  {
    // 流派方法包：内置包没有的流派，让 agent 联网研究后生成草稿，确认启用。
    path: "/projects/:id/genre-packs",
    name: "genre-packs",
    component: () => import("@/views/GenrePacksView.vue"),
    meta: { title: "流派方法包", idx: "02" },
  },
  {
    // 每本书专属素材包：后台调研、年份/用途标注、手动增删改与目录浏览。
    path: "/projects/:id/materials",
    name: "project-materials",
    component: () => import("@/views/MaterialPackView.vue"),
    meta: { title: "素材包", idx: "02" },
  },
  {
    // 项目资产：摘要 / 人物模板 / 角色卡 / 力量体系的统一入口，
    // 不再把四个按钮直接堆在项目工作台头部。
    path: "/projects/:id/assets",
    name: "project-assets",
    component: () => import("@/views/ProjectAssetsView.vue"),
    meta: { title: "项目资产", idx: "02" },
  },
  {
    // 顶层助手入口：自动挑一个项目后 replace 到上面的项目级助手页。
    // 让「助手工作台」导航与首屏都能直达对话，不必先经项目列表。
    path: "/assistant",
    name: "assistant-root",
    component: () => import("@/views/AssistantResolver.vue"),
    meta: { title: "助手工作台", idx: "05" },
  },
  {
    // 「我的小说」与「创作项目」是同一份书单，已合并到 /projects；
    // 旧链接直接重定向，避免书签 404。
    path: "/mine",
    redirect: "/projects",
  },
  {
    path: "/settings",
    name: "settings",
    component: () => import("@/views/LlmSettings.vue"),
    meta: { title: "模型设置", idx: "04" },
  },
  {
    path: "/diagnostics",
    name: "diagnostics",
    component: () => import("@/views/DiagnosticsView.vue"),
    meta: { title: "诊断中心", idx: "05" },
  },
  {
    // 阶段 B · 成本看板：LLM 用量、估算成本（元）、预算状态与单价配置。
    path: "/usage",
    name: "usage",
    component: () => import("@/views/UsageView.vue"),
    meta: { title: "成本看板", idx: "06" },
  },
  {
    // 阶段 C · 评测/回归看板：确定性质量指标 + 同范围基线对比（不调模型）。
    path: "/eval",
    name: "eval",
    component: () => import("@/views/EvalView.vue"),
    meta: { title: "评测看板", idx: "07" },
  },
];

export const router = createRouter({
  history: createWebHistory(),
  routes,
});

/**
 * 登录态缓存（进程内，刷新即重探）：
 *
 * - `unknown`  → 还没问过后端，守卫会探一次 `GET /api/auth/session`；
 * - `ok`       → 已确认可访问（含「后端没设口令」这一种，此时同样 ok）；
 * - `required` → 上次收到过 401，先去登录页；下次导航会再探一次会话，
 *                好让「刚在登录页登进来」能自愈，不用整页刷新。
 */
type AuthState = "unknown" | "ok" | "required";
let authState: AuthState = "unknown";

/** 登录页跳到原地时带上 `?next=`，避免登录成功把人丢回首页。 */
function loginTarget(fullPath: string): { name: string; query?: Record<string, string> } {
  const next = fullPath && fullPath !== "/" && !fullPath.startsWith("/login") ? fullPath : "";
  return next ? { name: "login", query: { next } } : { name: "login" };
}

router.beforeEach(async (to) => {
  // 登录页本身不拦：否则 401 → 跳 /login → 401 → 跳 /login，无限跳。
  if (to.name === "login") return true;
  if (authState === "ok") return true;
  try {
    await api.getAuthSession();
    authState = "ok";
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      authState = "required";
      return loginTarget(to.fullPath);
    }
    // 后端不可达 / 其它错误：不拦，让页面自己把错误显示出来（别把离线变成锁死）。
    return true;
  }
});

// 任何一次接口 401（会话过期 / 被踢下线）都回登录页；已经在登录页就不再跳。
setUnauthorizedHandler(() => {
  authState = "required";
  const current = router.currentRoute.value;
  if (current.name === "login") return;
  void router.replace(loginTarget(current.fullPath));
});
