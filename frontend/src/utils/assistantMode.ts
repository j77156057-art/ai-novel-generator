/**
 * 助手协作模式：`flow`（按现有流程逐题确认）与 `free`（交给 agent 自主创作）。
 *
 * 偏好按项目存在本机 localStorage：模式是「这本书怎么协作」的选择，
 * 不是全局设置——A 书走流程、B 书放手 是常见组合。AI 接管（autoPilot）
 * 与模式一起存，刷新后保持。
 */

export type AssistantMode = "flow" | "free";

export interface AssistantPrefs {
  mode: AssistantMode;
  autoPilot: boolean;
}

export const DEFAULT_ASSISTANT_PREFS: AssistantPrefs = {
  mode: "flow",
  autoPilot: false,
};

export const ASSISTANT_MODE_META: Record<
  AssistantMode,
  { label: string; hint: string }
> = {
  flow: {
    label: "流程",
    hint: "按现有创作引导逐题确认，适合第一次写或想逐项把关",
  },
  free: {
    label: "自由",
    hint: "由 agent 自主推进，只在题材、字数、段数等关键抉择时问你",
  },
};

export function assistantPrefsKey(projectId: number): string {
  return `assistant:prefs:v1:${projectId}`;
}

/** 该项目是否已显式保存过偏好（用于区分「默认值」与「用户选过」）。 */
export function hasAssistantPrefs(projectId: number): boolean {
  if (!Number.isFinite(projectId) || projectId <= 0) return false;
  try {
    return localStorage.getItem(assistantPrefsKey(projectId)) !== null;
  } catch {
    return false;
  }
}

/** 读取项目偏好；旧值/损坏值一律回落到默认，不让脏数据卡住界面。 */
export function loadAssistantPrefs(projectId: number): AssistantPrefs {
  if (!Number.isFinite(projectId) || projectId <= 0) {
    return { ...DEFAULT_ASSISTANT_PREFS };
  }
  try {
    const raw = localStorage.getItem(assistantPrefsKey(projectId));
    if (!raw) return { ...DEFAULT_ASSISTANT_PREFS };
    const parsed = JSON.parse(raw) as Partial<AssistantPrefs> | null;
    return {
      mode: parsed?.mode === "free" ? "free" : "flow",
      autoPilot: parsed?.autoPilot === true,
    };
  } catch {
    return { ...DEFAULT_ASSISTANT_PREFS };
  }
}

export function saveAssistantPrefs(
  projectId: number,
  prefs: AssistantPrefs,
): void {
  if (!Number.isFinite(projectId) || projectId <= 0) return;
  try {
    localStorage.setItem(
      assistantPrefsKey(projectId),
      JSON.stringify({ mode: prefs.mode, autoPilot: prefs.autoPilot }),
    );
  } catch {
    /* 隐私模式/额度满：偏好存不下不影响本次会话 */
  }
}

/** AI 接管时代答仍必须问用户的关键步骤（与后端 AI_KEY_STEPS 对齐）。 */
export const KEY_STEPS: ReadonlySet<string> = new Set([
  "genre",
  "length",
  "chapters",
]);

export function isKeyStep(step: string | null | undefined): boolean {
  return Boolean(step && KEY_STEPS.has(step));
}

/** 自由模式不启动向导；流程模式才把「写本小说」这类话交给状态机。 */
export function shouldStartWizard(mode: AssistantMode): boolean {
  return mode === "flow";
}
