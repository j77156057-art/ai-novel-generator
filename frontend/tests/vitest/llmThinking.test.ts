import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import {
  controlForProvider,
  defaultThinkingLevel,
  thinkingLabel,
  thinkingLevels,
} from "@/utils/llmThinking";
import { roleSavePayloadToConfigIn } from "@/utils/llmRoles";
import RoleModelPanel from "@/components/RoleModelPanel.vue";
import ThinkingQuickSelect from "@/components/ThinkingQuickSelect.vue";
import type {
  LlmProviderMeta, LlmRoleConfig, LlmThinkingControl,
} from "@/api/types";

const apiMock = vi.hoisted(() => ({
  getLlmConfig: vi.fn(),
  saveLlmConfig: vi.fn(),
  listLocalModels: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  api: apiMock,
  blockedDetailText: () => "",
  ApiError: class ApiError extends Error {},
}));

const OPENCODE_CONTROL: LlmThinkingControl = {
  mode: "disable",
  field: "thinking",
  levels: ["off", "default"],
  default: "off",
  note: "可关闭思考：默认关（推荐）；切到「渠道默认」= 开思考。",
  verification: "verified",
  evidence: "2026-12-27 实测",
};
const ZHIPU_CONTROL: LlmThinkingControl = {
  mode: "none",
  field: null,
  levels: [],
  default: "high",
  note: "智谱渠道没有思考开关（未验证）。",
  verification: "unverified",
  evidence: "",
};

const PROVIDERS: Record<string, LlmProviderMeta> = {
  "opencode-go": {
    label: "OpenCode Go", key_hint: "oc_sk-...", free_note: "按量计费；DeepSeek Flash",
    default_models: ["deepseek-v4.1-flash"],
  },
  zhipu: {
    label: "智谱 GLM", key_hint: "open.bigmodel.cn", free_note: "GLM-4-Flash 免费",
    default_models: ["glm-4-flash-250414", "glm-4-flash"],
  },
};
const THINKING_OPTIONS = {
  "opencode-go": OPENCODE_CONTROL,
  zhipu: ZHIPU_CONTROL,
};

function opencodeCfg(over: Partial<LlmRoleConfig> = {}): LlmRoleConfig {
  return {
    provider: "opencode-go",
    model: "deepseek-v4.1-flash",
    api_key_masked: "oc_***",
    has_key: true,
    base_url: "",
    max_tokens: 8192,
    timeout: 180,
    thinking: "off",
    budget_floor: false,
    thinking_control: OPENCODE_CONTROL,
    is_fallback: false,
    label: "OpenCodeGo",
    ...over,
  };
}
function zhipuCfg(): LlmRoleConfig {
  return {
    provider: "zhipu", model: "glm-4-flash-250414", api_key_masked: "95***", has_key: true,
    base_url: "", max_tokens: 4096, timeout: 120, thinking: "high", budget_floor: true,
    thinking_control: ZHIPU_CONTROL, is_fallback: false, label: "Zhipu",
  };
}

function mountPanel(over: Record<string, unknown> = {}) {
  return mount(RoleModelPanel, {
    props: {
      role: "assistant",
      config: opencodeCfg(),
      providers: PROVIDERS,
      thinkingOptions: THINKING_OPTIONS,
      busy: null,
      notice: null,
      testResult: null,
      ...over,
    },
  });
}

function mountQuick(over: Record<string, unknown> = {}) {
  return mount(ThinkingQuickSelect, {
    props: { role: "assistant", config: opencodeCfg(), ...over },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getLlmConfig.mockResolvedValue(null);
  apiMock.saveLlmConfig.mockResolvedValue(null);
  apiMock.listLocalModels.mockResolvedValue({ ok: true, base_url: "", models: [], error: null });
});

describe("思考档位工具：标签 / 选项 / 换渠道回填 / 保存载荷", () => {
  it("标签与可选项：off=关、default=渠道默认；mode=none 不给开关", () => {
    expect(thinkingLabel("off")).toBe("关");
    expect(thinkingLabel("default")).toBe("渠道默认");
    expect(thinkingLabel("high")).toBe("高");
    expect(thinkingLabel("")).toBe("默认");
    expect(thinkingLabel("weird-level")).toBe("weird-level");
    expect(thinkingLevels(opencodeCfg())).toEqual(["off", "default"]);
    expect(thinkingLevels(zhipuCfg())).toEqual([]);
    expect(thinkingLevels(null)).toEqual([]);
    // 已保存档位不在新表的 levels 里时也要显示出来，避免下拉空白
    expect(thinkingLevels(opencodeCfg({ thinking: "high" }))).toEqual(["high", "off", "default"]);
  });

  it("换渠道未保存时使用该渠道的 thinking_options，默认档由后端下发", () => {
    const zhipu = zhipuCfg();
    expect(controlForProvider(zhipu, THINKING_OPTIONS, "opencode-go", "deepseek-v4.1-flash"))
      .toEqual(OPENCODE_CONTROL);
    expect(controlForProvider(opencodeCfg(), THINKING_OPTIONS, "zhipu", "glm-4-flash-250414"))
      .toEqual(ZHIPU_CONTROL);
    expect(controlForProvider(opencodeCfg(), THINKING_OPTIONS, "opencode-go", "deepseek-v4.1-flash"))
      .toEqual(OPENCODE_CONTROL);
    expect(defaultThinkingLevel(OPENCODE_CONTROL)).toBe("off");
    expect(defaultThinkingLevel(ZHIPU_CONTROL)).toBe("high");
    expect(defaultThinkingLevel(undefined)).toBe("high");
  });

  it("角色保存载荷 → PUT /settings/llm：thinking 与 budget_floor 必须保留", () => {
    const body = roleSavePayloadToConfigIn({
      role: "assistant", provider: "opencode-go", api_key: null, model: "deepseek-v4.1-flash",
      thinking: "off", budget_floor: false,
    });
    expect(body).toMatchObject({
      role: "assistant", provider: "opencode-go", model: "deepseek-v4.1-flash",
      thinking: "off", budget_floor: false,
    });
    const withThinking = roleSavePayloadToConfigIn({
      role: "assistant", provider: "opencode-go", api_key: null, model: "deepseek-v4.1-flash",
      thinking: "default", budget_floor: true, timeout: 180, max_tokens: 8192,
    });
    expect(withThinking.thinking).toBe("default");
    expect(withThinking.budget_floor).toBe(true);
    expect(withThinking.max_tokens).toBe(8192);
    expect(withThinking.timeout).toBe(180);
  });
});

describe("模型设置面板：OpenCode Go 默认/切换思考档并真正随保存提交", () => {
  it("默认显示 off，选「渠道默认」后保存载荷带 thinking=default；保存按钮载荷保留思考与预算地板", async () => {
    const wrapper = mountPanel();
    const select = wrapper.get("select");
    expect(select.findAll("option").map(o => o.text())).toEqual(["关", "渠道默认"]);
    expect((select.element as HTMLSelectElement).value).toBe("off");
    expect(wrapper.text()).toContain("可关闭思考");

    await select.setValue("default");
    const saveBtn = wrapper.findAll("button").find(b => b.text().includes("保存助手模型"));
    expect(saveBtn).toBeTruthy();
    await saveBtn!.trigger("click");
    const emitted = wrapper.emitted("save")!;
    expect(emitted.length).toBe(1);
    expect(emitted[0][0]).toMatchObject({
      role: "assistant",
      provider: "opencode-go",
      model: "deepseek-v4.1-flash",
      thinking: "default",
      budget_floor: false,
      max_tokens: 8192,
      timeout: 180,
    });
    wrapper.unmount();
  });

  it("切换到没有思考开关的渠道：select 消失、默认回填 high；切回 OpenCode Go：select 恢复且默认 off", async () => {
    const wrapper = mountPanel();
    const chips = () => wrapper.findAll("button.chip");
    await chips().find(b => b.text().includes("智谱 GLM"))!.trigger("click");
    expect(wrapper.find("select").exists()).toBe(false);
    const disabledInput = wrapper.findAll("input").find(
      i => (i.element as HTMLInputElement).disabled && (i.element as HTMLInputElement).value === "high",
    );
    expect(disabledInput, "zhipu should fall back to disabled high input").toBeTruthy();

    await chips().find(b => b.text().includes("OpenCode Go"))!.trigger("click");
    const select = wrapper.get("select");
    expect(select.findAll("option").map(o => o.text())).toEqual(["关", "渠道默认"]);
    expect((select.element as HTMLSelectElement).value).toBe("off");
    const saveBtn = wrapper.findAll("button").find(b => b.text().includes("保存助手模型"));
    await saveBtn!.trigger("click");
    expect(wrapper.emitted("save")![0][0]).toMatchObject({
      provider: "opencode-go",
      model: "deepseek-v4.1-flash",
      thinking: "off",
      // 切渠道只重置渠道/模型/默认档位；预算地板保留用户当前表单值（原配置 false）。
      budget_floor: false,
    });
    wrapper.unmount();
  });
});

describe("ThinkingQuickSelect：对话框/写作面板快捷切换思考档", () => {
  it("传入 config：不额外请求配置；渲染 关/渠道默认；切换调用 saveLlmConfig 并刷新", async () => {
    const reload = vi.fn().mockResolvedValue(undefined);
    const wrapper = mount(ThinkingQuickSelect, {
      props: { role: "assistant", config: opencodeCfg(), reload },
    });
    await flushPromises();
    expect(apiMock.getLlmConfig).not.toHaveBeenCalled();
    const root = wrapper.get('[data-testid="thinking-quick"]');
    expect(root.attributes("data-role")).toBe("assistant");
    const select = wrapper.get('[data-testid="thinking-quick-select"]');
    expect(select.findAll("option").map(o => o.text())).toEqual(["关", "渠道默认"]);
    expect((select.element as HTMLSelectElement).value).toBe("off");

    await select.setValue("default");
    await flushPromises();
    expect(apiMock.saveLlmConfig).toHaveBeenCalledWith({
      role: "assistant", provider: "opencode-go", model: "deepseek-v4.1-flash", thinking: "default",
    });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(wrapper.find(".thinking-quick-err").exists()).toBe(false);
    wrapper.unmount();
  });

  it("不传 config：自己 GET /settings/llm，保存成功后重新加载；没有思考开关时什么都不渲染", async () => {
    apiMock.getLlmConfig.mockResolvedValue({
      provider: "opencode-go", model: "deepseek-v4.1-flash",
      writer: opencodeCfg(), assistant: opencodeCfg(), distiller: opencodeCfg(),
      providers: PROVIDERS, thinking_options: THINKING_OPTIONS,
      keys: {}, effective: { provider: "opencode-go", model: "deepseek-v4.1-flash", label: "OpenCodeGo", is_fallback: false },
    });
    const wrapper = mount(ThinkingQuickSelect, { props: { role: "writer" } });
    await flushPromises();
    expect(apiMock.getLlmConfig).toHaveBeenCalledTimes(1);
    const select = wrapper.get('[data-testid="thinking-quick-select"]');
    expect(select.attributes("aria-label")).toBe("写作思考档位");
    await select.setValue("default");
    await flushPromises();
    expect(apiMock.saveLlmConfig).toHaveBeenCalledWith({
      role: "writer", provider: "opencode-go", model: "deepseek-v4.1-flash", thinking: "default",
    });
    expect(apiMock.getLlmConfig).toHaveBeenCalledTimes(2);
    wrapper.unmount();

    apiMock.getLlmConfig.mockResolvedValue({
      provider: "zhipu", model: "glm-4-flash-250414",
      writer: zhipuCfg(), assistant: zhipuCfg(), distiller: zhipuCfg(),
      providers: PROVIDERS, thinking_options: THINKING_OPTIONS,
      keys: {}, effective: { provider: "zhipu", model: "glm-4-flash-250414", label: "Zhipu", is_fallback: false },
    });
    const none = mount(ThinkingQuickSelect, { props: { role: "writer" } });
    await flushPromises();
    expect(none.find('[data-testid="thinking-quick"]').exists()).toBe(false);
    none.unmount();
  });

  it("保存失败显示可读提示并回拉真实配置，不抛未处理异常", async () => {
    apiMock.saveLlmConfig.mockRejectedValueOnce(new Error("thinking 必须是白名单档位"));
    const reload = vi.fn().mockResolvedValue(undefined);
    const wrapper = mount(ThinkingQuickSelect, {
      props: { role: "assistant", config: opencodeCfg(), reload },
    });
    await flushPromises();
    await wrapper.get('[data-testid="thinking-quick-select"]').setValue("default");
    await flushPromises();
    expect(wrapper.find(".thinking-quick-err").text()).toContain("档位未保存");
    expect(wrapper.find(".thinking-quick-err").attributes("title")).toContain("白名单");
    expect(reload).toHaveBeenCalled();
    wrapper.unmount();
  });

  it("旧 mock 缺少 getLlmConfig/saveLlmConfig 时静默不渲染、不抛错", async () => {
    const savedGet = apiMock.getLlmConfig;
    const savedSave = apiMock.saveLlmConfig;
    (apiMock as Record<string, unknown>).getLlmConfig = undefined;
    (apiMock as Record<string, unknown>).saveLlmConfig = undefined;
    const wrapper = mount(ThinkingQuickSelect, { props: { role: "writer" } });
    await flushPromises();
    expect(wrapper.find('[data-testid="thinking-quick"]').exists()).toBe(false);
    wrapper.unmount();
    (apiMock as Record<string, unknown>).getLlmConfig = savedGet;
    (apiMock as Record<string, unknown>).saveLlmConfig = savedSave;
  });
});
