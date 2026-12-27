<script setup lang="ts">
/**
 * 思考档位快捷开关：助手对话框 / 写作面板用，不必跳去模型设置页。
 *
 * - 传入 `config`（父级已有的角色配置）时不重复请求；不传时自己 GET /settings/llm。
 * - 可选项与当前值来自后端 `thinking_control`（实测表）与角色配置，不在前端硬编码渠道知识；
 *   没有思考开关的渠道（mode=none）不渲染。
 * - 保存走 PUT /settings/llm（role + provider + model + thinking）；成功后刷新配置。
 */
import { computed, onMounted, ref, watch } from "vue";
import { api } from "@/api/client";
import { useLlmConfig } from "@/composables/useLlmConfig";
import type { LlmRoleConfig, LlmRole } from "@/api/types";
import { thinkingLabel, thinkingLevels } from "@/utils/llmThinking";
import { errorText } from "@/utils/errors";

type QuickRole = Extract<LlmRole, "assistant" | "writer">;

const props = defineProps<{
  role: QuickRole;
  /** 父级已有配置时直传；不传（undefined）则自己加载。显式传 null 表示「已知无配置」。 */
  config?: LlmRoleConfig | null;
  /** 保存成功后通知父级刷新它持有的配置（可选）。 */
  reload?: () => Promise<void>;
}>();

const { roleConfig, load } = useLlmConfig();
const busy = ref(false);
const err = ref("");

const cfg = computed<LlmRoleConfig | null>(() => {
  if (props.config !== undefined) return props.config;
  return roleConfig(props.role);
});
const levels = computed<string[]>(() => thinkingLevels(cfg.value));
const ariaLabel = computed(() =>
  props.role === "assistant" ? "助手思考档位" : "写作思考档位");

async function reloadAll(): Promise<void> {
  if (props.config === undefined) await load();
  if (props.reload) await props.reload();
}

async function onChange(event: Event): Promise<void> {
  const value = (event.target as HTMLSelectElement).value;
  const current = cfg.value;
  if (!current || busy.value) return;
  const saver = (api as unknown as {
    saveLlmConfig?: (body: Record<string, unknown>) => Promise<unknown>;
  }).saveLlmConfig;
  if (typeof saver !== "function") return;
  busy.value = true;
  err.value = "";
  try {
    await saver({
      role: props.role,
      provider: current.provider,
      model: current.model,
      thinking: value,
    });
    await reloadAll();
  } catch (e) {
    err.value = errorText(e);
    // 保存失败时把界面拉回后端真实值，别让下拉停在一个没保存成功的档位上。
    await reloadAll().catch(() => {});
  } finally {
    busy.value = false;
  }
}

function loadSelf(): void {
  if (props.config !== undefined) return;
  // useLlmConfig.load 自己会捕获错误；旧 mock 没有 getLlmConfig 时这里也不抛。
  void load();
}

watch(() => props.role, () => { if (props.config === undefined) loadSelf(); });
onMounted(loadSelf);
</script>

<template>
  <label
    v-if="levels.length"
    class="thinking-quick"
    data-testid="thinking-quick"
    :data-role="role"
    :title="cfg?.thinking_control?.note || '思考档位'"
  >
    <span class="thinking-quick-label">思考</span>
    <select
      class="thinking-quick-select"
      :value="cfg?.thinking || ''"
      :disabled="busy"
      :aria-label="ariaLabel"
      :title="cfg?.thinking_control?.note || ariaLabel"
      data-testid="thinking-quick-select"
      @change="onChange"
    >
      <option v-for="level in levels" :key="level" :value="level">
        {{ thinkingLabel(level) }}
      </option>
    </select>
    <span v-if="busy" class="thinking-quick-busy" aria-hidden="true">…</span>
    <span v-if="err" class="thinking-quick-err" role="alert" :title="err">档位未保存</span>
  </label>
</template>

<style scoped>
.thinking-quick {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  min-width: 0;
  color: var(--fg-muted);
  font-size: 11px;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
}
.thinking-quick-label { color: var(--fg-faint); font-size: 10px; }
.thinking-quick-select {
  height: 23px;
  max-width: 92px;
  padding: 1px 4px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-elev);
  color: var(--fg);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}
.thinking-quick-select:focus-visible {
  outline: 2px solid color-mix(in srgb, var(--accent) 50%, transparent);
  outline-offset: 1px;
}
.thinking-quick-select:disabled { opacity: 0.6; cursor: progress; }
.thinking-quick-busy { color: var(--fg-faint); font-size: 11px; }
.thinking-quick-err { color: var(--danger, #b42318); font-size: 10px; }
@media (max-width: 760px) {
  /* 窄屏助手页头已有多枚按钮：快捷档位让位给模型设置页，避免挤压标题/输入区。 */
  .thinking-quick { display: none; }
}
</style>
