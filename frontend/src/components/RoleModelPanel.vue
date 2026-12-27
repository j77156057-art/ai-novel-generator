<script setup lang="ts">
/**
 * 单个模型角色的配置面板（RoleModelPanel）。
 *
 * 设计约束（来自产品需求）：
 *   1. 三个面板（writer / assistant / distiller）**不许共用同一份表单状态**——
 *      本组件以三个独立实例使用，每个实例自带一份 reactive 表单，
 *      改 A 不可能影响 B 的未保存值。
 *   2. 本组件只持有表单与展示状态；保存 / 测试的 API 调用与错误映射
 *      上抛给父级（模型设置页），结果以 props 回流。
 *   3. key 输入框默认脱敏（type=password），可切换显示；留空 = 不改变已存 key。
 *   4. 降级状态（is_fallback）用「文字 + 色标」双编码，不只靠颜色。
 *   5. 角色能力（能否改候选链 / 能否改 max_tokens 与 timeout）由
 *      `utils/llmRoles.ts` 的映射表决定，**不在本组件里写
 *      `role === "writer" ? … : …`** —— 那种二元判断加第三个角色时必漏。
 */
import { computed, reactive, ref, useId, watch } from "vue";
import { api } from "@/api/client";
import type {
  LlmProviderMeta,
  LlmRole,
  LlmRoleConfig,
  LlmRoleSavePayload,
  LlmRoleTestPayload,
  LlmThinkingControl,
  LlmTestResult,
} from "@/api/types";
import {
  controlForProvider,
  defaultThinkingLevel,
  thinkingLabel,
} from "@/utils/llmThinking";
import { needsBaseUrl, roleMeta } from "@/utils/llmRoles";
import { splitCsv as splitChain } from "@/utils/text";

interface RoleNotice {
  kind: "ok" | "err" | "warn";
  text: string;
}

const props = defineProps<{
  role: LlmRole;
  /** 面板标题，如「生成模型（Writer）」。缺省用角色元数据里的标题。 */
  title?: string;
  /** 这个角色干什么用的一句话说明。缺省用角色元数据里的说明。 */
  purpose?: string;
  /** 当前生效配置（null = 还没取到）。 */
  config: LlmRoleConfig | null;
  providers: Record<string, LlmProviderMeta>;
  /** 各渠道默认模型的思考控制契约（换渠道未保存时用于显示选项/默认档）。 */
  thinkingOptions?: Record<string, LlmThinkingControl>;
  /** 父级持有的异步忙态："save" | "test" | null。 */
  busy: "save" | "test" | null;
  /** 父级持有的保存 / 测试结果提示。 */
  notice: RoleNotice | null;
  testResult: LlmTestResult | null;
}>();

const emit = defineEmits<{
  save: [payload: LlmRoleSavePayload];
  test: [payload: LlmRoleTestPayload];
}>();

// 每个实例独立的 useId：同屏三个面板，label/for 与 datalist id 不能撞。
const uid = useId();

/** 本角色的能力开关与文案（单一事实来源在 utils/llmRoles.ts）。 */
const meta = computed(() => roleMeta(props.role));
const supportsChain = computed(() => meta.value.supportsChain);
const supportsLimits = computed(() => meta.value.supportsLimits);
const saveLabel = computed(() => meta.value.saveLabel);
const heading = computed(() => props.title ?? meta.value.title);
const purposeText = computed(() => props.purpose ?? meta.value.purpose);

// ==================================================================
// 表单状态（每实例一份，绝不共享）
// ==================================================================

interface RoleFormState {
  provider: string;
  /** 空 = 保留已存 key（脱敏输入框的约定）。 */
  apiKey: string;
  model: string;
  /** 候选模型链，逗号分隔（限流时按序切换）。 */
  chainText: string;
  /** 自定义端点（仅「通用 OpenAI 接口」等无厂商默认地址的渠道可见）。 */
  baseUrl: string;
  maxTokens: string;
  timeout: string;
  /** 思考档位（low/medium/high/xhigh/max/off/default）；空串 = 不改已存值。 */
  thinking: string;
  /** 预算地板：开 = 不足 32768/300 自动抬高；关 = 严格按用户值。 */
  budgetFloor: boolean;
  showKey: boolean;
}

function createForm(): RoleFormState {
  return {
    provider: "local",
    apiKey: "",
    model: "",
    chainText: "",
    baseUrl: "",
    maxTokens: "",
    timeout: "",
    thinking: "",
    budgetFloor: true,
    showKey: false,
  };
}

const form = reactive(createForm());
/** 最近一次从 config 同步进来的「基线」，用于脏值比较。 */
const synced = ref<LlmRoleConfig | null>(null);
/** 仅客户端校验错误（API 结果的提示走 props.notice）。 */
const localError = ref<string | null>(null);

function applyConfig(c: LlmRoleConfig | null): void {
  localError.value = null;
  if (!c) {
    Object.assign(form, createForm());
    synced.value = null;
    return;
  }
  form.provider = c.provider || "local";
  form.apiKey = "";
  form.model = c.model ?? "";
  form.baseUrl = c.base_url ?? "";
  form.maxTokens = c.max_tokens != null ? String(c.max_tokens) : "";
  form.timeout = c.timeout != null ? String(c.timeout) : "";
  form.thinking = c.thinking ?? "";
  form.budgetFloor = c.budget_floor !== false;
  // GET 不返回已存切换链：用该渠道默认链填充（与旧版模型设置页一致，
  // 用户可在高级区改；保存时按文本原样提交）。
  form.chainText = (props.providers[form.provider]?.default_models ?? []).join(", ");
  form.showKey = false;
  synced.value = c;
}

// config 到位后同步表单；内容没变（如同一次 PUT 响应里另一个角色换了
// 对象引用）时不重置——否则保存 A 会清掉 B 未保存的编辑。
watch(
  () => props.config,
  (c) => {
    if (!c) return;
    if (synced.value && sameRole(c)) return;
    applyConfig(c);
  },
  { immediate: true },
);

function sameRole(c: LlmRoleConfig): boolean {
  const s = synced.value;
  if (!s) return false;
  return (
    s.provider === c.provider &&
    s.model === c.model &&
    s.base_url === c.base_url &&
    s.max_tokens === c.max_tokens &&
    s.timeout === c.timeout &&
    s.thinking === c.thinking &&
    s.budget_floor === c.budget_floor &&
    s.has_key === c.has_key &&
    s.api_key_masked === c.api_key_masked &&
    s.is_fallback === c.is_fallback &&
    s.label === c.label
  );
}

// ==================================================================
// 交互
// ==================================================================

function switchProvider(p: string): void {
  if (form.provider === p) return;
  form.provider = p;
  // 换渠道即换该渠道的默认模型与默认链；key 不跨渠道复用，清空重填。
  form.apiKey = "";
  form.model = props.providers[p]?.default_models?.[0] ?? "";
  form.chainText = (props.providers[p]?.default_models ?? []).join(", ");
  // 端点也不跨渠道复用：换回需要自定义端点的渠道时让用户重新填，
  // 否则会拿着 A 渠道的地址去打 B 渠道（表现为莫名其妙的 404）。
  form.baseUrl = "";
  // 思考档位与渠道相关：换渠道后回到该渠道的默认档（OpenCode Go=off，其余 high），
  // 不拿 A 渠道的档位去打 B；等保存后后端会再次确认实际默认值。
  form.thinking = defaultThinkingLevel(props.thinkingOptions?.[p]);
  // 本机模型清单属于上一个渠道的探测结果，换渠道即作废。
  localModels.value = [];
  localModelsError.value = null;
}

/** 当前渠道是否要求自定义端点（通用 OpenAI 接口 / 本地 Ollama）。 */
const showBaseUrl = computed(() => needsBaseUrl(form.provider));

/** 不需要在页面填 key 的渠道：本地模板、本地模型（Ollama 不校验鉴权）。 */
const hideKeyField = computed(
  () => form.provider === "local" || form.provider === "ollama",
);

/** Command Code 的 key 默认来自环境变量，输入框只是可选的临时覆盖。 */
const keyPlaceholder = computed(() => {
  if (props.config?.has_key) {
    return `已保存 ${props.config.api_key_masked}，输入新 key 可替换`;
  }
  if (form.provider === "command-code") {
    return "留空 = 使用环境变量 COMMAND_CODE_GOAT_KEY";
  }
  return "粘贴 API Key";
});

/** 解析非负整数输入：空 → null（不改）；非法 → undefined（调用方报错）。 */
function parseCount(raw: string): number | null | undefined {
  const t = raw.trim();
  if (!t) return null;
  const n = Number(t);
  if (!Number.isInteger(n) || n <= 0) return undefined;
  return n;
}

const modelOptions = computed(() => {
  const opts = new Set<string>(props.providers[form.provider]?.default_models ?? []);
  if (form.model.trim()) opts.add(form.model.trim());
  for (const m of splitChain(form.chainText)) opts.add(m);
  // 本机 Ollama 实际安装的模型：只在这一轮探测成功后加入候选。
  for (const m of localModels.value) opts.add(m);
  return [...opts];
});

// —— 本地模型探测（仅 Ollama）：把「本机已安装」直接变成可选项 ——
const localModels = ref<string[]>([]);
const localBusy = ref(false);
const localModelsError = ref<string | null>(null);

async function fetchLocalModels(): Promise<void> {
  if (localBusy.value) return;
  localBusy.value = true;
  localModelsError.value = null;
  try {
    const res = await api.listLocalModels(form.baseUrl.trim() || undefined);
    if (!res.ok) {
      localModelsError.value = res.error || "读取失败";
      return;
    }
    localModels.value = res.models;
    if (!form.model.trim() && res.models.length) form.model = res.models[0];
    if (!res.models.length) localModelsError.value = "本机还没有安装模型（先 ollama pull）";
  } catch (err) {
    localModelsError.value = err instanceof Error ? err.message : String(err);
  } finally {
    localBusy.value = false;
  }
}

/** 该渠道+模型可选的思考档位（后端实测表下发，前端不重复渠道知识）。 */
const thinkingControl = computed(() => controlForProvider(
  props.config, props.thinkingOptions, form.provider, form.model,
));
const thinkingOptions = computed(() => {
  // mode=none：该渠道没有可用的思考开关，不给下拉（避免「选了但没效果」的假象）。
  if (!thinkingControl.value || thinkingControl.value.mode === "none") return [];
  const levels = [...(thinkingControl.value.levels ?? [])];
  // 已保存的档位若不在实测表里（例如换过模型），也要能显示出来而不是变成空白。
  if (form.thinking && !levels.includes(form.thinking)) levels.unshift(form.thinking);
  return levels;
});
const thinkingNote = computed(() => {
  const c = thinkingControl.value;
  if (!c) return "";
  if (c.mode === "none") {
    return c.verification === "verified"
      ? `${c.note || "该模型没有思考开关"}（当前记录 ${thinkingLabel(form.thinking || "high")}，不会发给模型）`
      : `${c.note || "该模型没有思考开关（未验证）"}（当前记录 ${thinkingLabel(form.thinking || "high")}，不会发给模型）`;
  }
  return c.note;
});

/** 有未保存修改：与同步基线比较（key 输入框非空即视为待保存）。 */
const dirty = computed(() => {
  const s = synced.value;
  if (form.provider !== (s?.provider ?? "")) return true;
  if (form.model.trim() !== (s?.model ?? "")) return true;
  if (form.apiKey.trim() !== "") return true;
  // 只比较该角色**可改**的字段：只读字段不存在「未保存」。
  if (supportsChain.value) {
    const chain = splitChain(form.chainText).join(",");
    const baseChain = splitChain(
      (props.providers[form.provider]?.default_models ?? []).join(","),
    ).join(",");
    if (chain !== baseChain) return true;
  }
  if (supportsLimits.value) {
    if (form.maxTokens.trim() !== (s?.max_tokens != null ? String(s.max_tokens) : "")) return true;
    if (form.timeout.trim() !== (s?.timeout != null ? String(s.timeout) : "")) return true;
    if (form.thinking !== (s?.thinking ?? "")) return true;
    if (form.budgetFloor !== (s?.budget_floor !== false)) return true;
  }
  if (showBaseUrl.value && form.baseUrl.trim() !== (s?.base_url ?? "")) return true;
  return false;
});

function submitSave(): void {
  localError.value = null;
  const payload: LlmRoleSavePayload = {
    role: props.role,
    provider: form.provider,
    api_key: form.apiKey.trim() || null,
    model: form.model.trim() || null,
  };
  // base_url 只给「需要自定义端点」的渠道带：其余渠道带上去后端虽然不报错，
  // 但会覆盖掉该渠道的默认地址（留空即覆盖成空 = 静默失效）。
  if (showBaseUrl.value) {
    payload.base_url = form.baseUrl.trim() || null;
  }
  if (supportsChain.value) {
    const chain = splitChain(form.chainText);
    payload.models = chain.length ? chain : null;
  }
  if (supportsLimits.value) {
    const maxTokens = parseCount(form.maxTokens);
    if (maxTokens === undefined) {
      localError.value = "单次上限必须是正整数（留空 = 不改变）。";
      return;
    }
    const timeout = parseCount(form.timeout);
    if (timeout === undefined) {
      localError.value = "超时必须是正整数（秒；留空 = 不改变）。";
      return;
    }
    // 关地板 = 严格按用户值执行：两项都必须是明确数字，否则后端也会 400。
    if (!form.budgetFloor && (maxTokens === null || timeout === null)) {
      localError.value =
        "关闭最低输出预算时必须同时填写单次上限与超时（严格按你的值执行，不再自动抬高）。";
      return;
    }
    payload.max_tokens = maxTokens;
    payload.timeout = timeout;
    payload.thinking = form.thinking.trim() || null;
    payload.budget_floor = form.budgetFloor;
  }
  emit("save", payload);
}

function submitTest(): void {
  localError.value = null;
  emit("test", {
    role: props.role,
    provider: form.provider,
    api_key: form.apiKey.trim() || null,
    model: form.model.trim() || null,
  });
}
</script>

<template>
  <section class="role-panel" :class="role" :aria-label="heading">
    <header class="role-head">
      <div class="role-head-text">
        <h3 class="role-title">{{ heading }}</h3>
        <p class="role-purpose">{{ purposeText }}</p>
      </div>
      <span v-if="dirty" class="tag warn">有未保存修改</span>
    </header>

    <!-- 当前实际生效值（含是否降级为本地模板：文字 + 色标双编码） -->
    <div class="role-effective">
      <template v-if="config">
        <span class="tag" :class="config.is_fallback ? 'warn' : 'info'">
          {{ config.is_fallback ? "已降级 · 本地模板" : "生效中" }}
        </span>
        <span class="mono effective-line">{{ config.label }} · {{ config.model }}</span>
        <span class="faint effective-line">
          单次上限 {{ config.max_tokens ?? "未设" }} · 超时 {{ config.timeout ?? "未设" }} 秒
          · 思考强度 {{ thinkingLabel(config.thinking || "high") }} · 最低输出预算 {{ config.budget_floor ? "开" : "关" }}
        </span>
        <span v-if="config.base_url" class="faint effective-line">
          接口地址 <span class="mono">{{ config.base_url }}</span>
        </span>
      </template>
      <span v-else class="faint">尚未取到该角色配置。</span>
    </div>

    <!-- 渠道 -->
    <div class="field">
      <label>渠道</label>
      <div class="chips">
        <button
          v-for="(m, key) in providers"
          :key="key"
          type="button"
          class="chip"
          :class="{ on: form.provider === key }"
          :aria-pressed="form.provider === key"
          @click="switchProvider(key)"
        >
          {{ m.label }}
        </button>
      </div>
      <p class="faint provider-note">{{ providers[form.provider]?.free_note ?? "" }}</p>
    </div>

    <!-- 自定义端点：只有「通用 OpenAI 接口」这类无厂商默认地址的渠道需要 -->
    <div v-if="showBaseUrl" class="field">
      <label :for="`${uid}-baseurl`">
        Base URL<span class="faint">（留空 = 用该渠道的默认地址）</span>
      </label>
      <input
        :id="`${uid}-baseurl`"
        class="input"
        v-model="form.baseUrl"
        autocomplete="off"
        spellcheck="false"
        placeholder="https://your-host/v1"
      />
      <p class="faint chain-note">
        获取方式：{{ providers[form.provider]?.key_hint ?? "" }}
      </p>
    </div>

    <!-- API key（脱敏显示，可切换；空 = 不改） -->
    <div v-if="!hideKeyField" class="field">
      <label :for="`${uid}-key`">API Key（留空 = 保持不变）</label>
      <div class="key-row">
        <input
          :id="`${uid}-key`"
          class="input"
          :type="form.showKey ? 'text' : 'password'"
          v-model="form.apiKey"
          autocomplete="off"
          :placeholder="keyPlaceholder"
        />
        <button type="button" class="btn ghost" @click="form.showKey = !form.showKey">
          {{ form.showKey ? "隐藏" : "显示" }}
        </button>
      </div>
      <span v-if="config?.has_key" class="faint key-saved">
        当前已保存（脱敏）：<span class="mono">{{ config.api_key_masked }}</span>
      </span>
      <p v-if="!showBaseUrl" class="faint chain-note">
        获取方式：{{ providers[form.provider]?.key_hint ?? "" }}
      </p>
    </div>

    <!-- 模型 ID -->
    <div class="field">
      <label :for="`${uid}-model`">模型 ID</label>
      <input
        :id="`${uid}-model`"
        class="input"
        v-model="form.model"
        :list="`${uid}-models`"
        :placeholder="providers[form.provider]?.default_models?.[0] ?? '模型 id'"
      />
      <datalist :id="`${uid}-models`">
        <option v-for="m in modelOptions" :key="m" :value="m" />
      </datalist>
      <div v-if="form.provider === 'ollama'" class="local-model-row">
        <button
          type="button"
          class="btn ghost sm"
          :disabled="localBusy"
          @click="fetchLocalModels"
        >
          {{ localBusy ? "读取中…" : "读取本机已安装模型" }}
        </button>
        <span v-if="localModels.length" class="faint">
          找到 {{ localModels.length }} 个模型，可直接从下拉候选里选
        </span>
      </div>
      <p v-if="localModelsError" class="faint chain-note local-model-error">{{ localModelsError }}</p>
    </div>

    <!-- 候选模型链：仅 Writer 有（限流切换）；助手 / 蒸馏是单模型配置 -->
    <details v-if="supportsChain" class="advanced">
      <summary>高级：候选模型链（逗号分隔，限流时按序切换）</summary>
      <textarea class="input" v-model="form.chainText" rows="2"></textarea>
    </details>
    <div v-else class="chain-locked">
      <span class="blk-head">候选模型链</span>
      <p class="faint chain-note">
        {{ meta.short }}是<strong>单模型配置</strong>，没有限流切换链
        ——同一个任务只用一个模型跑到底，避免两次问出两个答案。
      </p>
    </div>

    <!-- max_tokens / timeout：三角色统一可改（默认地板会兜住过小的值） -->
    <div class="grid-2">
      <div class="field">
        <label :for="`${uid}-maxtok`">单次上限{{ supportsLimits ? "（留空 = 不改变）" : "" }}</label>
        <input
          v-if="supportsLimits"
          :id="`${uid}-maxtok`"
          class="input"
          v-model="form.maxTokens"
          inputmode="numeric"
          placeholder="如 1024"
        />
        <input v-else :id="`${uid}-maxtok`" class="input" :value="form.maxTokens" disabled />
        <span v-if="!supportsLimits" class="faint limit-note">
          该角色不支持改写预算，此处显示生效值。
        </span>
      </div>
      <div class="field">
        <label :for="`${uid}-timeout`">超时（秒）{{ supportsLimits ? "（留空 = 不改变）" : "" }}</label>
        <input
          v-if="supportsLimits"
          :id="`${uid}-timeout`"
          class="input"
          v-model="form.timeout"
          inputmode="numeric"
          placeholder="如 60"
        />
        <input v-else :id="`${uid}-timeout`" class="input" :value="form.timeout" disabled />
        <span v-if="!supportsLimits" class="faint limit-note">
          该角色不支持改写超时，此处显示生效值。
        </span>
        <span v-else-if="role === 'distiller'" class="faint limit-note">
          提炼是长任务：语料越多越慢，建议 ≥180 秒。
        </span>
      </div>
    </div>

    <!-- 思考强度 + 最低输出预算：三角色统一可配，默认都是「高的那一档」 -->
    <div class="grid-2">
      <div class="field">
        <label :for="`${uid}-thinking`">思考强度</label>
        <select
          v-if="thinkingOptions.length"
          :id="`${uid}-thinking`"
          class="input"
          v-model="form.thinking"
        >
          <option v-for="l in thinkingOptions" :key="l" :value="l">{{ thinkingLabel(l) }}</option>
        </select>
        <input
          v-else
          :id="`${uid}-thinking`"
          class="input"
          :value="form.thinking || 'high'"
          disabled
        />
        <p class="faint limit-note">{{ thinkingNote }}</p>
      </div>
      <div class="field">
        <label :for="`${uid}-floor`">最低输出预算</label>
        <label class="floor-toggle" :for="`${uid}-floor`">
          <input :id="`${uid}-floor`" v-model="form.budgetFloor" type="checkbox" />
          <span>{{ form.budgetFloor ? "开：输出预算不足时自动抬高" : "关：严格按你填的值" }}</span>
        </label>
        <p class="faint limit-note">
          默认开（避免思考占用把正文预算吃光）。关闭时单次上限与超时
          必须都填，否则保存会被拒绝。
        </p>
      </div>
    </div>

    <!-- 操作：测试只测这一个角色；保存只保存这一个角色 -->
    <div class="row tight role-actions">
      <button type="button" class="btn" :disabled="busy !== null" @click="submitTest">
        {{ busy === "test" ? "测试中…" : "测试连接（只测此角色）" }}
      </button>
      <button
        type="button"
        class="btn primary"
        :disabled="busy !== null"
        @click="submitSave"
      >
        {{ busy === "save" ? "保存中…" : saveLabel }}
      </button>
    </div>

    <div v-if="localError" class="notice err">{{ localError }}</div>
    <div v-if="testResult" class="notice" :class="testResult.ok ? 'ok' : 'err'">
      <template v-if="testResult.ok">
        连通正常 · 模型 <span class="mono">{{ testResult.model }}</span> ·
        延迟 {{ testResult.latency_ms }}ms · 回复：「{{ testResult.reply }}」
      </template>
      <template v-else>连通失败：{{ testResult.error }}</template>
    </div>
    <div v-if="notice" class="notice" :class="notice.kind">{{ notice.text }}</div>
  </section>
</template>

<style scoped>
.role-panel {
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-elev);
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  box-shadow: var(--shadow-sm);
}
/* 三个角色用不同的左侧色带 + 标题文案双编码，一眼看出「这是三件事」 */
.role-panel.writer {
  border-left: 3px solid var(--accent);
}
.role-panel.assistant {
  border-left: 3px solid var(--info);
}
.role-panel.distiller {
  border-left: 3px solid var(--warn, #b7791f);
}
.role-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--gap);
}
.role-head-text {
  min-width: 0;
}
.role-title {
  font-family: var(--font-display);
  font-size: var(--fs-2xl);
  font-weight: 600;
  margin: 0;
}
.role-purpose {
  margin: 4px 0 0;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
  max-width: 46ch;
}
.role-effective {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-sm);
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  font-size: var(--fs-sm);
}
.effective-line {
  font-size: var(--fs-xs);
}
.provider-note {
  font-size: var(--fs-xs);
  margin: 2px 0 0;
}
.key-row {
  display: flex;
  gap: 10px;
  align-items: stretch;
}
.key-row .input {
  flex: 1;
}
.key-saved {
  font-size: var(--fs-xs);
}
.advanced {
  font-size: var(--fs-sm);
}
.advanced summary {
  cursor: pointer;
  color: var(--accent-ink);
  font-weight: 600;
  margin-bottom: var(--gap-sm);
}
.advanced summary:hover {
  color: var(--accent);
}
.chain-locked {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: var(--border-w) dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
}
.chain-note,
.limit-note {
  font-size: var(--fs-xs);
  margin: 0;
  line-height: 1.6;
}
.local-model-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
  flex-wrap: wrap;
}
.local-model-error {
  color: var(--warn, #b7791f);
}
.floor-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.role-actions {
  margin-top: 2px;
}
/* .chips 容器本组件自含；.chip 本身已提到全局 style/base.css
   （此前本组件与 ProjectWorkspace 各存了一份逐字相同的副本）。 */
.chips {
  display: flex;
  gap: var(--gap-sm);
  flex-wrap: wrap;
}
</style>
