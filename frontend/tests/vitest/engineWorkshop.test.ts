import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import EngineWorkshopView from "@/views/EngineWorkshopView.vue";
import type {
  EngineGateResult, EngineProposal, EngineTaskTypeInfo, EngineWorkshopOverview,
} from "@/api/engineWorkshop";

const apiMock = vi.hoisted(() => ({
  engineWorkshopOverview: vi.fn(),
  engineProposal: vi.fn(),
  createEngineProposal: vi.fn(),
  runEngineProposal: vi.fn(),
  approveEngineProposal: vi.fn(),
  rejectEngineProposal: vi.fn(),
  abandonEngineProposal: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(status: number, message: string, detail?: unknown) {
      super(message);
      this.status = status;
      this.detail = detail === undefined ? message : detail;
    }
  },
}));
vi.mock("vue-router", () => ({
  useRoute: () => ({ params: { id: "7" }, path: "/projects/7/engine-workshop", query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

const TASK_TYPES: EngineTaskTypeInfo[] = [
  {
    task_type: "runtime_primitive", label: "补运行时原语", description: "在安全公式 DSL 中补受限纯函数。",
    allowed_files: ["backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py"],
    default_target: "backend/app/mode_packs/expressions.py", gate_profile: "backend",
  },
  {
    task_type: "mode_ui", label: "修模式 UI", description: "修复模式包局舞台展示。",
    allowed_files: ["frontend/src/views/PackStageView.vue", "frontend/src/api/modePacks.ts", "frontend/src/views/ModeWorkshopView.vue"],
    default_target: "frontend/src/views/PackStageView.vue", gate_profile: "frontend",
  },
  {
    task_type: "state_type", label: "加通用状态类型", description: "跨 schema、引擎快照与舞台增加状态类型。",
    allowed_files: ["backend/app/mode_packs/schema.py", "backend/app/mode_packs/engine.py", "frontend/src/views/PackStageView.vue", "frontend/src/api/modePacks.ts"],
    default_target: "backend/app/mode_packs/schema.py", gate_profile: "auto",
  },
];

function makeGate(ok = true): EngineGateResult {
  return {
    ok,
    profiles: ["backend"],
    checks: [{
      name: "backend.pytest", ok,
      summary: ok ? "94 passed, 12 warnings in 67.90s" : "2 failed, 92 passed in 61.00s",
      duration_ms: 67900, command: "python -m pytest -q --tb=short tests/test_mode_packs.py tests/test_engine_workshop_demo_x.py",
      tail: ok ? "94 passed" : "FAILED tests/test_engine_workshop_demo_x.py::test_sqrt_negative",
    }],
    new_tests: ["tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py"],
    executed_tests: ["tests/test_mode_packs.py", "tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py"],
    duration_ms: 68000,
  };
}

function makeProposal(over: Partial<EngineProposal> = {}): EngineProposal {
  return {
    id: "ep-a1b2c3d4e5", task_type: "runtime_primitive", task_label: "补运行时原语",
    title: "补 sqrt 公式原语", request: "为公式 DSL 补一个 sqrt(x) 纯函数原语并新增定向测试。",
    target_file: null, runner_mode: "demo", runner_label: "离线演示执行器（仅 sqrt 原语）",
    status: "pending_review", revision: 2,
    created_at: "2026-12-27T06:00:00+00:00", updated_at: "2026-12-27T06:01:00+00:00",
    base_head: "9e190cfd6c526b7ef022ad2d27bb90a078c87138", base_commit: "8fe37f5ac79e1234567890abcdef1234567890ab",
    summary: "新增 sqrt(x) 公式原语并补定向 pytest 测试。", notes: ["离线演示执行器：未调用真实模型。"],
    usage: { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
    runner_info: { mode: "demo", label: "离线演示执行器（仅 sqrt 原语）", touched_files: ["backend/app/mode_packs/expressions.py", "tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py"] },
    changed_files: [
      { status: "M", path: "backend/app/mode_packs/expressions.py" },
      { status: "M", path: "backend/app/mode_packs/schema.py" },
      { status: "A", path: "tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py" },
    ],
    source_files: ["backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py"],
    new_test_files: ["tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py"],
    diff: "diff --git a/backend/app/mode_packs/expressions.py b/backend/app/mode_packs/expressions.py\n@@ -190,6 +190,12 @@\n+        if name == \"sqrt\":\n+            return math.sqrt(args[0])\n",
    gate: makeGate(true), error: "", applied_files: [],
    approved_at: null, approval_note: "", rejected_at: null, reject_reason: "", abandoned_at: null,
    run_count: 1, last_run_at: "2026-12-27T06:01:00+00:00",
    can_run: false, can_approve: true, can_reject: true, can_abandon: false,
    ...over,
  };
}

function makeOverview(proposals: EngineProposal[]): EngineWorkshopOverview {
  return {
    proposals,
    task_types: TASK_TYPES,
    runner_modes: [
      { mode: "agent", label: "助手模型（受限补丁）", description: "由配置的助手模型生成受限补丁；未配置时明确失败。" },
      { mode: "demo", label: "离线演示执行器（仅 sqrt 原语）", description: "本地确定性 sqrt 补丁，不调用模型。" },
    ],
    safety_summary: "引擎工坊只接受三类受限任务：补运行时原语 / 修模式 UI / 加通用状态类型。执行器只能在隔离 worktree 内修改白名单源文件并新增定向测试；批准前不改主工作区；批准只把补丁应用到工作树，不自动 commit 或 push。",
    base: { git_ready: true, branch: "feat/resume-push-2026-10", head: "9e190cfd6c526b7ef022ad2d27bb90a078c87138", head_short: "9e190cfd6c" },
    stats: {},
    limits: { max_title_chars: 60, max_request_chars: 1200, max_diff_bytes: 200 * 1024 },
  };
}

function mountView() {
  return mount(EngineWorkshopView, {
    global: { stubs: { ProjectNav: true, RouterLink: { template: "<a><slot /></a>" } } },
  });
}

async function settle(): Promise<void> {
  await flushPromises();
  await new Promise(resolve => setTimeout(resolve, 0));
  await flushPromises();
}

function buttonByText(wrapper: ReturnType<typeof mountView>, text: string) {
  return wrapper.findAll("button").find(b => b.text().replace(/\s+/g, " ").trim().includes(text));
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("引擎工坊：总览、示例与创建运行", () => {
  it("加载总览：展示三类受限任务、执行器与安全边界；空态引导", async () => {
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([]));
    const wrapper = mountView();
    await settle();
    expect(apiMock.engineWorkshopOverview).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("引擎工坊");
    expect(wrapper.text()).toContain("阶段三 · 受限提案审批制");
    expect(wrapper.text()).toContain("受限任务");
    expect(wrapper.find("#ew-task").exists()).toBe(true);
    const taskOptions = wrapper.findAll("#ew-task option").map(o => o.text());
    expect(taskOptions).toEqual(["补运行时原语", "修模式 UI", "加通用状态类型"]);
    expect(wrapper.text()).toContain("临时 worktree 隔离");
    expect(wrapper.text()).toContain("真实门禁退出码");
    expect(wrapper.text()).toContain("不自动 commit / push");
    expect(wrapper.text()).toContain("feat/resume-push-2026-10");
    expect(wrapper.find('[data-testid="ew-runner-demo"]').text()).toContain("离线演示执行器");
    expect(wrapper.find('[data-testid="ew-runner-agent"]').text()).toContain("助手模型");
    expect(wrapper.text()).toContain("还没有提案");
    expect(wrapper.text()).toContain("未配置真实助手模型");
    // 默认 agent + 非演示示例不会自动创建/运行
    expect(wrapper.find('[data-testid="ew-target"]').exists()).toBe(true);
    expect(apiMock.createEngineProposal).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("离线演示示例：demo 自动切到 runtime 且隐藏 target_file；创建后自动运行并停在待审批（不自动批准）", async () => {
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([]));
    const draft = makeProposal({
      status: "draft", revision: 1, diff: "", gate: null, summary: "", notes: [], base_commit: null,
      changed_files: [], new_test_files: [], source_files: [], run_count: 0,
      can_run: true, can_approve: false, can_reject: false, can_abandon: true,
    });
    const pending = makeProposal();
    apiMock.createEngineProposal.mockResolvedValue(draft);
    apiMock.runEngineProposal.mockResolvedValue(pending);
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ew-example-0"]').trigger("click");
    expect((wrapper.get('[data-testid="ew-title"]').element as HTMLInputElement).value).toBe("补 sqrt 公式原语");
    expect((wrapper.get('[data-testid="ew-request"]').element as HTMLTextAreaElement).value).toContain("sqrt(x)");
    expect((wrapper.get("#ew-task").element as HTMLSelectElement).value).toBe("runtime_primitive");
    expect(wrapper.find('[data-testid="ew-runner-demo"]').classes()).toContain("active");
    // 离线演示不需要 target_file（隐藏），提交时也不带
    expect(wrapper.find('[data-testid="ew-target"]').exists()).toBe(false);

    await wrapper.get('[data-testid="ew-submit"]').trigger("click");
    await settle();
    expect(apiMock.createEngineProposal).toHaveBeenCalledTimes(1);
    const body = apiMock.createEngineProposal.mock.calls[0][0];
    expect(body).toMatchObject({
      task_type: "runtime_primitive", title: "补 sqrt 公式原语", runner_mode: "demo",
    });
    expect(body.request).toContain("sqrt(x)");
    expect(body).not.toHaveProperty("target_file");
    expect(apiMock.runEngineProposal).toHaveBeenCalledTimes(1);
    expect(apiMock.runEngineProposal).toHaveBeenCalledWith(draft.id, 1);
    expect(apiMock.approveEngineProposal).not.toHaveBeenCalled();

    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("待审批");
    expect(wrapper.get('[data-testid="ew-pending-callout"]').text()).toContain("批准前基地工作区保持原样");
    expect(wrapper.get('[data-testid="ew-gate"]').text()).toContain("通过");
    expect(wrapper.get('[data-testid="ew-diff"]').text()).toContain('if name == "sqrt":');
    expect(wrapper.text()).toContain("tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py");
    expect(wrapper.text()).toContain("待审批 ≠ 已应用");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="ew-reject"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="ew-notice"]').text()).toContain("进入待审批");
    wrapper.unmount();
  });

  it("助手模型任务：按任务类型展示 target_file 选项并随创建请求提交", async () => {
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([]));
    const draft = makeProposal({
      id: "ep-aa11bb22cc", title: "改进舞台面板空值提示", task_type: "mode_ui", task_label: "修模式 UI",
      runner_mode: "agent", runner_label: "助手模型（受限补丁）", target_file: "frontend/src/views/PackStageView.vue",
      status: "draft", revision: 1, diff: "", gate: null, summary: "", notes: [], base_commit: null,
      changed_files: [], new_test_files: [], source_files: [], can_run: true, can_approve: false, can_reject: false, can_abandon: true,
    });
    apiMock.createEngineProposal.mockResolvedValue(draft);
    apiMock.runEngineProposal.mockResolvedValue({
      ...draft, status: "failed", revision: 2, error: "未配置可用的助手模型（当前是本地离线占位）。", can_run: true, can_abandon: true,
    });
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ew-example-1"]').trigger("click");
    expect((wrapper.get("#ew-task").element as HTMLSelectElement).value).toBe("mode_ui");
    expect(wrapper.find('[data-testid="ew-runner-agent"]').classes()).toContain("active");
    expect(wrapper.find('[data-testid="ew-target"]').exists()).toBe(true);
    const targetSelect = wrapper.get('[data-testid="ew-target"]');
    const optionValues = targetSelect.findAll("option").map(o => (o.element as HTMLOptionElement).value);
    expect(optionValues).toEqual([
      "", "frontend/src/views/PackStageView.vue", "frontend/src/api/modePacks.ts", "frontend/src/views/ModeWorkshopView.vue",
    ]);
    expect((targetSelect.element as HTMLSelectElement).value).toBe("frontend/src/views/PackStageView.vue");
    await wrapper.get('[data-testid="ew-submit"]').trigger("click");
    await settle();
    expect(apiMock.createEngineProposal.mock.calls[0][0]).toMatchObject({
      task_type: "mode_ui", runner_mode: "agent", target_file: "frontend/src/views/PackStageView.vue",
    });
    expect(apiMock.runEngineProposal).toHaveBeenCalledWith("ep-aa11bb22cc", 1);
    // 运行失败：停为失败态，显示错误与「重新运行」，不出现批准按钮
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("失败");
    expect(wrapper.get('[data-testid="ew-detail-error"]').text()).toContain("未配置可用的助手模型");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="ew-run"]').text()).toContain("重新运行");
    wrapper.unmount();
  });
});

describe("引擎工坊：人工审批与拒绝/放弃", () => {
  it("加载已有待审批提案；批准必须二次确认，带 revision 与备注，批准后不再显示批准按钮", async () => {
    const pending = makeProposal();
    const approved = makeProposal({
      status: "approved", revision: 3, approved_at: "2026-12-27T06:03:00+00:00", approval_note: "已核对 diff 与门禁",
      applied_files: ["backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py", "tests/test_engine_workshop_demo_ep_a1b2c3d4e5.py"],
      can_run: false, can_approve: false, can_reject: false, can_abandon: false,
    });
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([pending]));
    apiMock.engineProposal.mockResolvedValue(pending);
    apiMock.approveEngineProposal.mockResolvedValue(approved);
    const wrapper = mountView();
    await settle();
    expect(apiMock.engineProposal).toHaveBeenCalledWith(pending.id);
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("待审批");
    expect(wrapper.get('[data-testid="ew-gate"]').text()).toContain("通过");
    expect(wrapper.text()).toContain("94 passed");

    await wrapper.get('[data-testid="ew-approve"]').trigger("click");
    expect(wrapper.find('[data-testid="ew-decision-panel"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="ew-decision-panel"]').text()).toContain("不暂存、不 commit、不 push");
    expect(apiMock.approveEngineProposal).not.toHaveBeenCalled();
    await wrapper.get('[data-testid="ew-decision-note"]').setValue("已核对 diff 与门禁");
    await wrapper.get('[data-testid="ew-confirm-approve"]').trigger("click");
    await settle();
    expect(apiMock.approveEngineProposal).toHaveBeenCalledTimes(1);
    expect(apiMock.approveEngineProposal).toHaveBeenCalledWith(pending.id, 2, "已核对 diff 与门禁");
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("已批准");
    expect(wrapper.get('[data-testid="ew-notice"]').text()).toContain("未 commit、未 push");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="ew-reject"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="ew-decision-panel"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("已应用文件");
    expect(wrapper.text()).toContain("已核对 diff 与门禁");
    wrapper.unmount();
  });

  it("拒绝：必须先填理由；确认后调用 reject 并展示已拒绝与理由；不调用 approve", async () => {
    const pending = makeProposal();
    const rejected = makeProposal({
      status: "rejected", revision: 3, rejected_at: "2026-12-27T06:04:00+00:00", reject_reason: "测试覆盖不足，请补负数边界",
      can_run: false, can_approve: false, can_reject: false, can_abandon: false,
    });
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([pending]));
    apiMock.engineProposal.mockResolvedValue(pending);
    apiMock.rejectEngineProposal.mockResolvedValue(rejected);
    const wrapper = mountView();
    await settle();
    await wrapper.get('[data-testid="ew-reject"]').trigger("click");
    expect(apiMock.rejectEngineProposal).not.toHaveBeenCalled();
    await wrapper.get('[data-testid="ew-confirm-reject"]').trigger("click");
    await settle();
    expect(apiMock.rejectEngineProposal).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="ew-decision-error"]').text()).toContain("请填写拒绝理由");
    await wrapper.get('[data-testid="ew-decision-note"]').setValue("测试覆盖不足，请补负数边界");
    await wrapper.get('[data-testid="ew-confirm-reject"]').trigger("click");
    await settle();
    expect(apiMock.rejectEngineProposal).toHaveBeenCalledTimes(1);
    expect(apiMock.rejectEngineProposal).toHaveBeenCalledWith(pending.id, 2, "测试覆盖不足，请补负数边界");
    expect(apiMock.approveEngineProposal).not.toHaveBeenCalled();
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("已拒绝");
    expect(wrapper.get('[data-testid="ew-notice"]').text()).toContain("主工作区未改动");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(false);
    expect(wrapper.text()).toContain("测试覆盖不足，请补负数边界");
    wrapper.unmount();
  });

  it("失败提案可重跑：展示失败门禁与错误、无批准按钮；重跑通过后转为待审批", async () => {
    const failed = makeProposal({
      status: "failed", revision: 2, gate: makeGate(false), error: "门禁未通过：backend.pytest",
      can_run: true, can_approve: false, can_reject: false, can_abandon: true, run_count: 1,
    });
    const passed = makeProposal({ status: "pending_review", revision: 3, run_count: 2 });
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([failed]));
    apiMock.engineProposal.mockResolvedValue(failed);
    apiMock.runEngineProposal.mockResolvedValue(passed);
    const wrapper = mountView();
    await settle();
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("失败");
    expect(wrapper.get('[data-testid="ew-detail-error"]').text()).toContain("门禁未通过");
    expect(wrapper.get('[data-testid="ew-gate"]').text()).toContain("未通过");
    expect(wrapper.get('[data-testid="ew-check"]').text()).toContain("2 failed");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(false);
    await wrapper.get('[data-testid="ew-run"]').trigger("click");
    await settle();
    expect(apiMock.runEngineProposal).toHaveBeenCalledWith(failed.id, 2);
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("待审批");
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(true);
    wrapper.unmount();
  });

  it("草稿与失败可放弃：确认后调用 abandon，进入已放弃终态", async () => {
    const draft = makeProposal({
      id: "ep-dd11ee22ff", status: "draft", revision: 1, diff: "", gate: null, summary: "", notes: [],
      can_run: true, can_approve: false, can_reject: false, can_abandon: true, run_count: 0,
    });
    const abandoned = { ...draft, status: "abandoned" as const, revision: 2, abandoned_at: "2026-12-27T06:05:00+00:00", can_run: false, can_abandon: false };
    apiMock.engineWorkshopOverview.mockResolvedValue(makeOverview([draft]));
    apiMock.engineProposal.mockResolvedValue(draft);
    apiMock.abandonEngineProposal.mockResolvedValue(abandoned);
    const wrapper = mountView();
    await settle();
    expect(wrapper.find('[data-testid="ew-run"]').exists()).toBe(true);
    await wrapper.get('[data-testid="ew-abandon"]').trigger("click");
    expect(apiMock.abandonEngineProposal).not.toHaveBeenCalled();
    await wrapper.get('[data-testid="ew-confirm-abandon"]').trigger("click");
    await settle();
    expect(apiMock.abandonEngineProposal).toHaveBeenCalledWith(draft.id, 1);
    expect(wrapper.get('[data-testid="ew-status"]').text()).toBe("已放弃");
    expect(wrapper.text()).toContain("已放弃");
    expect(wrapper.find('[data-testid="ew-run"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="ew-approve"]').exists()).toBe(false);
    wrapper.unmount();
  });
});
