import { beforeEach, describe, expect, it } from "vitest";

import {
  ASSISTANT_MODE_META,
  DEFAULT_ASSISTANT_PREFS,
  assistantPrefsKey,
  hasAssistantPrefs,
  isKeyStep,
  loadAssistantPrefs,
  saveAssistantPrefs,
  shouldStartWizard,
} from "@/utils/assistantMode";

/**
 * 助手协作模式偏好的守卫测试。
 *
 * 三件事：默认值是「流程 + 不接管」；偏好按项目隔离并能跨刷新恢复；
 * 脏数据/隐私模式不能把界面卡死（一律回落默认）。
 */

describe("assistantMode 偏好", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("默认流程、不接管", () => {
    expect(loadAssistantPrefs(8)).toEqual(DEFAULT_ASSISTANT_PREFS);
    expect(DEFAULT_ASSISTANT_PREFS).toEqual({ mode: "flow", autoPilot: false });
  });

  it("按项目隔离保存与恢复", () => {
    saveAssistantPrefs(8, { mode: "free", autoPilot: true });
    expect(loadAssistantPrefs(8)).toEqual({ mode: "free", autoPilot: true });
    // 另一本书不受影响。
    expect(loadAssistantPrefs(9)).toEqual(DEFAULT_ASSISTANT_PREFS);
  });

  it("损坏值回落默认，不抛错", () => {
    localStorage.setItem(assistantPrefsKey(8), "{not-json");
    expect(loadAssistantPrefs(8)).toEqual(DEFAULT_ASSISTANT_PREFS);
    localStorage.setItem(assistantPrefsKey(8), JSON.stringify({ mode: "wat" }));
    expect(loadAssistantPrefs(8)).toEqual({ mode: "flow", autoPilot: false });
  });

  it("能区分「默认值」与「用户显式选过」", () => {
    expect(hasAssistantPrefs(8)).toBe(false);
    saveAssistantPrefs(8, { mode: "free", autoPilot: false });
    expect(hasAssistantPrefs(8)).toBe(true);
    // 其他项目、非法 id 不受影响。
    expect(hasAssistantPrefs(9)).toBe(false);
    expect(hasAssistantPrefs(0)).toBe(false);
  });

  it("只有流程模式才启动向导", () => {
    expect(shouldStartWizard("flow")).toBe(true);
    expect(shouldStartWizard("free")).toBe(false);
  });

  it("关键步骤与后端 AI_KEY_STEPS 对齐", () => {
    for (const step of ["genre", "length", "chapters"]) {
      expect(isKeyStep(step)).toBe(true);
    }
    for (const step of ["pov", "premise", "outline", "cards", null]) {
      expect(isKeyStep(step)).toBe(false);
    }
  });

  it("两种模式都有可读文案", () => {
    expect(ASSISTANT_MODE_META.flow.label).toBe("流程");
    expect(ASSISTANT_MODE_META.free.label).toBe("自由");
    expect(ASSISTANT_MODE_META.free.hint).toContain("关键");
  });
});
