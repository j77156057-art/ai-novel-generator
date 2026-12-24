<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { Activity, CheckCircle2, CircleAlert, Coins, Gauge, Plus, RefreshCw, Trash2, TrendingUp, Wallet } from "@lucide/vue";
import { api } from "@/api/client";
import type { ProjectSummary, UsageConfig, UsageConfigIn, UsageDayRow, UsageModelRow, UsageProjectBudgetRow, UsageSummary } from "@/api/types";
import LoadingState from "@/components/LoadingState.vue";

const summary = ref<UsageSummary | null>(null);
const config = ref<UsageConfig | null>(null);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const notice = ref("");
const windowDays = ref(30);

/** 预算表单（保存前与看板数据解耦，避免刷新看板冲掉未保存的输入）。 */
const form = reactive({
  daily_limit_cny: 0,
  monthly_limit_cny: 0,
  enforce: true,
});
/** 单价行：键 = "渠道:模型"（渠道小写）；值 = 元 / 百万 token。 */
const priceRows = ref<Array<{ key: string; input: number; output: number }>>([]);
/** 项目预算行（阶段 B 扩展）：project_id + 日/月上限（元，0 = 不限）。 */
const projectBudgets = ref<Array<{ project_id: number | null; daily_limit_cny: number; monthly_limit_cny: number }>>([]);
/** 可选项：书架里的项目（供「添加项目预算」下拉）。 */
const projects = ref<ProjectSummary[]>([]);

const ROLE_LABELS: Record<string, string> = {
  writer: "正文（writer）",
  assistant: "助手（assistant）",
  distiller: "蒸馏（distiller）",
  kg_extract: "知识抽取（kg_extract）",
  unknown: "未知角色",
};

function roleLabel(role: string): string {
  return ROLE_LABELS[role] || role;
}

/** 金额显示：null = 未计价（不是 0 元）；很小的金额保留 4 位，避免显示成 ¥0.00。 */
function fmtCny(value: number | null | undefined): string {
  if (value == null) return "未计价";
  if (value !== 0 && Math.abs(value) < 0.01) return value.toFixed(4);
  return value.toFixed(2);
}

function fmtTokens(value: number | null | undefined): string {
  return value == null ? "—" : value.toLocaleString();
}

function fmtTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

async function loadSummary(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    summary.value = await api.getUsageSummary(windowDays.value);
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

function applyConfig(cfg: UsageConfig): void {
  config.value = cfg;
  form.daily_limit_cny = cfg.daily_limit_cny;
  form.monthly_limit_cny = cfg.monthly_limit_cny;
  form.enforce = cfg.enforce;
  priceRows.value = Object.entries(cfg.pricing).map(([key, price]) => ({
    key,
    input: price.input,
    output: price.output,
  }));
  projectBudgets.value = Object.entries(cfg.project_budgets || {}).map(([pid, limits]) => ({
    project_id: Number(pid),
    daily_limit_cny: limits.daily_limit_cny,
    monthly_limit_cny: limits.monthly_limit_cny,
  }));
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    const [s, cfg, list] = await Promise.all([api.getUsageSummary(windowDays.value), api.getUsageConfig(), api.listProjects()]);
    summary.value = s;
    projects.value = list;
    applyConfig(cfg);
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

function changeWindow(days: number): void {
  if (windowDays.value === days) return;
  windowDays.value = days;
  void loadSummary();
}

function addPriceRow(): void {
  priceRows.value.push({ key: "", input: 0, output: 0 });
}

function addRowFor(model: UsageModelRow): void {
  const key = `${model.provider}:${model.model}`;
  if (priceRows.value.some((row) => row.key.trim().toLowerCase() === key.toLowerCase())) return;
  priceRows.value.push({ key, input: 0, output: 0 });
}

/** 归一化一行单价键：渠道小写、模型保留原大小写（模型 id 大小写有意义）。 */
function normalizePriceKey(raw: string): string {
  const key = raw.trim();
  const at = key.indexOf(":");
  if (at <= 0 || at === key.length - 1) {
    throw new Error(`单价格式应为「渠道:模型」（如 dashscope:qwen-plus），收到「${raw}」`);
  }
  const provider = key.slice(0, at).trim().toLowerCase();
  const model = key.slice(at + 1).trim();
  if (!provider || !model) {
    throw new Error(`单价格式应为「渠道:模型」，收到「${raw}」`);
  }
  return `${provider}:${model}`;
}

async function save(): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  error.value = "";
  notice.value = "";
  try {
    const pricing: Record<string, { input: number; output: number }> = {};
    for (const row of priceRows.value) {
      if (!row.key.trim()) continue;
      pricing[normalizePriceKey(row.key)] = { input: Number(row.input) || 0, output: Number(row.output) || 0 };
    }
    const project_budgets: Record<string, { daily_limit_cny: number; monthly_limit_cny: number }> = {};
    for (const row of projectBudgets.value) {
      if (row.project_id == null) continue;
      const daily = Number(row.daily_limit_cny) || 0;
      const monthly = Number(row.monthly_limit_cny) || 0;
      if (daily === 0 && monthly === 0) continue; // 都为 0 = 不设项目限制（=删除）
      project_budgets[String(row.project_id)] = { daily_limit_cny: daily, monthly_limit_cny: monthly };
    }
    const body: UsageConfigIn = {
      daily_limit_cny: Number(form.daily_limit_cny) || 0,
      monthly_limit_cny: Number(form.monthly_limit_cny) || 0,
      enforce: Boolean(form.enforce),
      pricing,
      project_budgets,
    };
    const saved = await api.saveUsageConfig(body);
    applyConfig(saved);
    await loadSummary();
    notice.value = "预算与单价已保存，下一次生成请求即按新配置判断。";
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

// ---- 项目预算 ----
function addProjectBudget(): void {
  projectBudgets.value.push({ project_id: null, daily_limit_cny: 0, monthly_limit_cny: 0 });
}

function projectTitle(pid: number | null, title?: string | null): string {
  if (title) return title;
  const found = projects.value.find((p) => p.id === pid);
  return found ? found.title : `项目 #${pid}`;
}

/** 已配置项目预算的当前用量（来自 summary.project_budgets；刚加的行还没有统计）。 */
function budgetStat(pid: number | null): UsageProjectBudgetRow | null {
  if (pid == null) return null;
  return (summary.value?.project_budgets || []).find((row) => row.project_id === pid) || null;
}

/** 下拉里排除已选中的项目（当前行自己的保留）。 */
function projectOptions(current: number | null): ProjectSummary[] {
  const taken = new Set(projectBudgets.value.map((row) => row.project_id).filter((id): id is number => id != null && id !== current));
  return projects.value.filter((p) => !taken.has(p.id));
}

// ---- 预算状态展示 ----
const budgetTone = computed(() => {
  const b = summary.value?.budget;
  if (!b || b.status === "unset") return "unset";
  if (b.status === "blocked") return "blocked";
  if (b.status === "exceeded") return "exceeded";
  return "ok";
});

const budgetHeadline = computed(() => {
  const b = summary.value?.budget;
  if (!b) return "";
  if (b.status === "unset") return "尚未设置预算上限（不拦截）";
  if (b.status === "blocked") return b.scope === "monthly" ? "本月预算已用尽，生成已拦截" : "今日预算已用尽，生成已拦截";
  if (b.status === "exceeded") return b.scope === "monthly" ? "本月预算已超出（未开启拦截）" : "今日预算已超出（未开启拦截）";
  return "预算状态正常";
});

const budgetDetail = computed(() => {
  const b = summary.value?.budget;
  if (!b) return "";
  if (b.status === "unset") {
    return "在下方设置每日或每月上限（元）后，超出即按你的开关拦截生成；未设置时不做任何限制。";
  }
  const parts: string[] = [];
  if (b.daily_limit_cny > 0) parts.push(`今日已用 ¥${fmtCny(b.today_used_cny)} / 上限 ¥${fmtCny(b.daily_limit_cny)}`);
  if (b.monthly_limit_cny > 0) parts.push(`本月已用 ¥${fmtCny(b.month_used_cny)} / 上限 ¥${fmtCny(b.monthly_limit_cny)}`);
  parts.push(b.enforce ? "超限时拦截生成" : "超限时仅提醒、不拦截");
  return parts.join(" · ");
});

const dailyPct = computed(() => {
  const b = summary.value?.budget;
  if (!b || b.daily_limit_cny <= 0) return 0;
  return Math.min(100, (b.today_used_cny / b.daily_limit_cny) * 100);
});

const monthlyPct = computed(() => {
  const b = summary.value?.budget;
  if (!b || b.monthly_limit_cny <= 0) return 0;
  return Math.min(100, (b.month_used_cny / b.monthly_limit_cny) * 100);
});

// ---- 每日趋势（有成本画金额，没成本画调用次数——不把未计价画成 0 元） ----
const hasCost = computed(() => (summary.value?.totals.cost_cny ?? 0) > 0);
const hasActivity = computed(() => (summary.value?.totals.calls ?? 0) > 0);

function barValue(day: UsageDayRow): number {
  return hasCost.value ? day.cost_cny : day.calls;
}

const barMax = computed(() => {
  const rows = summary.value?.by_day ?? [];
  return Math.max(1, ...rows.map((day) => barValue(day)));
});

function barHeight(day: UsageDayRow): string {
  const value = barValue(day);
  if (value <= 0) return "0%";
  return `${Math.max(3, Math.round((value / barMax.value) * 100))}%`;
}

function showBarLabel(index: number): boolean {
  const n = summary.value?.by_day.length ?? 0;
  if (n <= 0) return false;
  const step = Math.max(1, Math.ceil(n / 8));
  return index % step === 0 || index === n - 1;
}

function dayTitle(day: UsageDayRow): string {
  return `${day.date}：${day.calls} 次调用 · 输入 ${fmtTokens(day.prompt_tokens)} / 输出 ${fmtTokens(day.completion_tokens)} token · ¥${fmtCny(day.cost_cny)}`;
}

const unpricedModels = computed<UsageModelRow[]>(() =>
  (summary.value?.by_model ?? []).filter((row) => !row.priced && row.calls > 0),
);

onMounted(load);
</script>

<template>
  <section class="usage-page">
    <header class="usage-hero">
      <div>
        <p class="eyebrow">阶段 B · 用量与花费</p>
        <h1>成本看板</h1>
        <p class="lede">
          每次真实模型调用都会记一行用量与估算成本（元）。没配单价的模型只显示 token、不显示金额——不猜价格，也不把未知当 0 元。
        </p>
      </div>
      <div class="hero-actions">
        <div class="window-switch" role="group" aria-label="统计窗口">
          <button v-for="d in [7, 30, 90]" :key="d" type="button" :class="{ current: windowDays === d }" @click="changeWindow(d)">
            {{ d }} 天
          </button>
        </div>
        <button class="btn ghost" type="button" :disabled="loading" @click="load">
          <RefreshCw :size="15" :class="{ spin: loading }" />刷新
        </button>
      </div>
    </header>

    <p v-if="error" class="notice error"><CircleAlert :size="16" />{{ error }}</p>
    <p v-if="notice" class="notice"><CheckCircle2 :size="16" />{{ notice }}</p>
    <LoadingState v-if="loading && !summary" variant="panel" label="正在统计用量" detail="正在读取调用记录、预算与单价配置" :rows="4" />

    <template v-if="summary">
      <!-- 预算状态 -->
      <section class="budget-banner" :class="`budget-${budgetTone}`">
        <Gauge :size="20" aria-hidden="true" />
        <div class="budget-copy">
          <strong>{{ budgetHeadline }}</strong>
          <span>{{ budgetDetail }}</span>
        </div>
        <div class="budget-meters">
          <div v-if="summary.budget.daily_limit_cny > 0" class="meter">
            <div class="meter-head">
              <span>今日 ¥{{ fmtCny(summary.budget.today_used_cny) }} / ¥{{ fmtCny(summary.budget.daily_limit_cny) }}</span>
              <b>{{ dailyPct.toFixed(0) }}%</b>
            </div>
            <div class="meter-track"><i :style="{ width: `${dailyPct}%` }"></i></div>
          </div>
          <div v-if="summary.budget.monthly_limit_cny > 0" class="meter">
            <div class="meter-head">
              <span>本月 ¥{{ fmtCny(summary.budget.month_used_cny) }} / ¥{{ fmtCny(summary.budget.monthly_limit_cny) }}</span>
              <b>{{ monthlyPct.toFixed(0) }}%</b>
            </div>
            <div class="meter-track"><i :style="{ width: `${monthlyPct}%` }"></i></div>
          </div>
        </div>
      </section>

      <!-- 总览 -->
      <section class="stat-strip" aria-label="用量总览">
        <article>
          <small>窗口调用次数</small>
          <strong>{{ summary.totals.calls.toLocaleString() }}</strong>
          <em>{{ summary.totals.unreported_calls }} 次未上报用量</em>
        </article>
        <article>
          <small>输入 / 输出 token</small>
          <strong>{{ fmtTokens(summary.totals.prompt_tokens) }} / {{ fmtTokens(summary.totals.completion_tokens) }}</strong>
          <em>含推理 {{ fmtTokens(summary.totals.reasoning_tokens) }} · 缓存命中 {{ fmtTokens(summary.totals.cached_tokens) }}</em>
        </article>
        <article>
          <small>估算成本（{{ windowDays }} 天）</small>
          <strong>¥{{ fmtCny(summary.totals.cost_cny) }}</strong>
          <em>{{ summary.totals.unpriced_calls }} 次调用未计价</em>
        </article>
        <article>
          <small>今日 / 本月已用</small>
          <strong>¥{{ fmtCny(summary.budget.today_used_cny) }}</strong>
          <em>本月 ¥{{ fmtCny(summary.budget.month_used_cny) }} · 时区 UTC{{ summary.utc_offset_hours >= 0 ? "+" : "" }}{{ summary.utc_offset_hours }}</em>
        </article>
      </section>

      <div class="grid">
        <!-- 每日趋势 -->
        <article class="panel wide">
          <div class="panel-title">
            <TrendingUp :size="17" /><h2>每日{{ hasCost ? "花费（元）" : "调用次数" }}</h2>
            <span class="panel-meta">
              {{ summary.by_day[0]?.date }} → {{ summary.by_day[summary.by_day.length - 1]?.date }}
              <template v-if="!hasCost && hasActivity"> · 尚未配置单价，按调用次数展示</template>
            </span>
          </div>
          <div class="bars" role="img" aria-label="每日用量趋势">
            <div v-for="(day, index) in summary.by_day" :key="day.date" class="bar-col" :title="dayTitle(day)">
              <div class="bar-track"><i :style="{ height: barHeight(day) }" :class="{ zero: barValue(day) <= 0 }"></i></div>
              <small v-if="showBarLabel(index)">{{ day.date.slice(5) }}</small>
            </div>
          </div>
          <p v-if="!hasActivity" class="hint">最近 {{ windowDays }} 天还没有模型调用记录。生成正文后这里会出现每天的用量。</p>
        </article>

        <!-- 按角色 -->
        <article class="panel">
          <div class="panel-title"><Coins :size="17" /><h2>按角色</h2><span class="panel-meta">窗口内</span></div>
          <p v-if="!summary.by_role.length" class="hint">暂无调用。</p>
          <div v-else class="table">
            <div class="tr th"><span>角色</span><span>调用</span><span>token</span><span>成本</span></div>
            <div v-for="row in summary.by_role" :key="row.role" class="tr">
              <span>{{ roleLabel(row.role) }}</span>
              <span>{{ row.calls }}</span>
              <span>{{ fmtTokens(row.prompt_tokens + row.completion_tokens) }}</span>
              <span>{{ row.cost_cny > 0 ? `¥${fmtCny(row.cost_cny)}` : (row.unpriced_calls > 0 ? "未计价" : "¥0.00") }}</span>
            </div>
          </div>
        </article>

        <!-- 按模型 -->
        <article class="panel">
          <div class="panel-title"><Wallet :size="17" /><h2>按模型</h2><span class="panel-meta">窗口内</span></div>
          <p v-if="!summary.by_model.length" class="hint">暂无调用。</p>
          <div v-else class="model-list">
            <div v-for="row in summary.by_model" :key="`${row.provider}:${row.model}`" class="model-row">
              <div>
                <strong>{{ row.model || "未记录模型" }}</strong>
                <span>{{ row.provider || "未知渠道" }} · {{ row.calls }} 次 · {{ fmtTokens(row.total_tokens) }} token</span>
              </div>
              <span class="model-side">
                <span class="pill" :class="row.priced ? 'priced' : 'unpriced'">{{ row.priced ? "已定价" : "未定价" }}</span>
                <b>{{ row.priced ? `¥${fmtCny(row.cost_cny)}` : "—" }}</b>
              </span>
            </div>
          </div>
        </article>

        <!-- 按项目用量（窗口内） -->
        <article class="panel wide">
          <div class="panel-title">
            <Wallet :size="17" /><h2>按项目用量</h2>
            <span class="panel-meta">窗口内 · 按生成入口的项目归属统计</span>
          </div>
          <p v-if="!summary.by_project.length" class="hint">
            窗口内还没有带项目归属的调用。正文生成（含流式 / 重写 / 连写）会自动归到当前项目；助手、蒸馏等其它入口暂未计入项目维度。
          </p>
          <div v-else class="table">
            <div class="tr th"><span>项目</span><span>调用</span><span>token</span><span>成本</span></div>
            <div v-for="row in summary.by_project" :key="row.project_id" class="tr">
              <span>{{ projectTitle(row.project_id, row.project_title) }} · #{{ row.project_id }}</span>
              <span>{{ row.calls }}</span>
              <span>{{ fmtTokens(row.prompt_tokens + row.completion_tokens) }}</span>
              <span>{{ row.cost_cny > 0 ? `¥${fmtCny(row.cost_cny)}` : (row.unpriced_calls > 0 ? "未计价" : "¥0.00") }}</span>
            </div>
          </div>
        </article>

        <!-- 最近调用 -->
        <article class="panel wide">
          <div class="panel-title">
            <Activity :size="17" /><h2>最近调用</h2>
            <span class="panel-meta">最近 {{ summary.recent.length }} 条（全部窗口）</span>
          </div>
          <p v-if="!summary.recent.length" class="hint">还没有调用记录——计量由 LLM 调用出口自动写入，产生真实模型调用后会出现。</p>
          <div v-else class="recent-wrap">
            <div class="recent-row th">
              <span>时间</span><span>角色</span><span>模型</span><span>输入 / 输出</span><span>成本</span>
            </div>
            <div v-for="call in summary.recent" :key="call.id" class="recent-row">
              <span :title="call.created_at || ''">{{ fmtTime(call.created_at) }}</span>
              <span>{{ roleLabel(call.role) }}<template v-if="call.project_id"> · 项目 {{ call.project_id }}</template></span>
              <span class="mono">{{ call.provider }}:{{ call.model }}</span>
              <span>{{ call.prompt_tokens == null ? "未上报" : `${fmtTokens(call.prompt_tokens)} / ${fmtTokens(call.completion_tokens)}` }}</span>
              <span>{{ call.cost_cny == null ? "—" : `¥${fmtCny(call.cost_cny)}` }}</span>
            </div>
          </div>
        </article>

        <!-- 预算与单价设置 -->
        <article class="panel wide">
          <div class="panel-title">
            <Gauge :size="17" /><h2>预算与单价设置</h2>
            <span class="panel-meta">预算单位：元；单价：元 / 百万 token</span>
          </div>
          <div class="settings-grid">
            <label>
              每日预算上限（元，0 = 不限）
              <input v-model.number="form.daily_limit_cny" type="number" min="0" step="0.01" />
            </label>
            <label>
              每月预算上限（元，0 = 不限）
              <input v-model.number="form.monthly_limit_cny" type="number" min="0" step="0.01" />
            </label>
            <label class="check">
              <input v-model="form.enforce" type="checkbox" />
              超出预算时拦截生成（关闭则只在看板提醒，不拦请求）
            </label>
          </div>

          <h3 class="sub-title">模型单价（元 / 百万 token）</h3>
          <p class="hint">
            键格式「渠道:模型」（渠道小写，如 <code>dashscope:qwen-plus</code>；<code>dashscope:*</code> 为该渠道统一价）。
            没配单价的调用只记 token，不计入成本与预算累计。
          </p>
          <ul v-if="priceRows.length" class="price-list">
            <li v-for="(row, index) in priceRows" :key="index">
              <input v-model="row.key" class="price-key" placeholder="渠道:模型" />
              <label>输入 <input v-model.number="row.input" type="number" min="0" step="0.01" /></label>
              <label>输出 <input v-model.number="row.output" type="number" min="0" step="0.01" /></label>
              <button class="icon-btn" type="button" title="删除该单价" aria-label="删除该单价" @click="priceRows.splice(index, 1)">
                <Trash2 :size="15" />
              </button>
            </li>
          </ul>
          <button class="text-action" type="button" @click="addPriceRow"><Plus :size="13" />添加一行单价</button>

          <template v-if="unpricedModels.length">
            <h3 class="sub-title">窗口内尚未定价的模型</h3>
            <ul class="unpriced-list">
              <li v-for="model in unpricedModels" :key="`${model.provider}:${model.model}`">
                <span><code>{{ model.provider }}:{{ model.model }}</code> · {{ model.calls }} 次 · {{ fmtTokens(model.total_tokens) }} token</span>
                <button class="text-action" type="button" @click="addRowFor(model)">填入单价</button>
              </li>
            </ul>
          </template>

          <h3 class="sub-title">项目预算（可选，与全局上限同时生效）</h3>
          <p class="hint">
            按项目设日/月上限（元，0 = 不限）。任一上限超限且开启「超限时拦截」时，该项目的写生成请求会回 402，其它项目不受影响。
            项目用量按生成入口的归属统计（正文生成 / 流式 / 重写 / 连写）。
          </p>
          <ul v-if="projectBudgets.length" class="price-list">
            <li v-for="(row, index) in projectBudgets" :key="index">
              <select v-model="row.project_id" class="price-key">
                <option :value="null" disabled>选择项目…</option>
                <option v-for="p in projectOptions(row.project_id)" :key="p.id" :value="p.id">{{ p.title }}（#{{ p.id }}）</option>
              </select>
              <label>日上限 <input v-model.number="row.daily_limit_cny" type="number" min="0" step="0.01" /></label>
              <label>月上限 <input v-model.number="row.monthly_limit_cny" type="number" min="0" step="0.01" /></label>
              <button class="icon-btn" type="button" title="删除该项目预算" aria-label="删除该项目预算" @click="projectBudgets.splice(index, 1)">
                <Trash2 :size="15" />
              </button>
              <small v-if="budgetStat(row.project_id)" class="project-stat" :class="{ danger: budgetStat(row.project_id)?.blocked }">
                {{ projectTitle(row.project_id) }}：今日已用 ¥{{ fmtCny(budgetStat(row.project_id)?.today_used_cny) }} · 本月已用 ¥{{ fmtCny(budgetStat(row.project_id)?.month_used_cny) }}
                <template v-if="budgetStat(row.project_id)?.blocked"> · 已拦截</template>
                <template v-else-if="budgetStat(row.project_id)?.exceeded"> · 已超出（未拦截）</template>
              </small>
            </li>
          </ul>
          <button class="text-action" type="button" @click="addProjectBudget"><Plus :size="13" />添加项目预算</button>

          <div class="save-row">
            <button class="btn primary" type="button" :disabled="saving" @click="save">
              {{ saving ? "保存中…" : "保存预算与单价" }}
            </button>
            <span class="hint">保存后预算立即生效（下一次生成请求就按新上限判断）；已产生的历史调用不会被重新计价。</span>
          </div>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.usage-page { max-width: 1120px; margin: 0 auto; padding: clamp(22px, 4vw, 54px) 3%; color: var(--fg); }
.usage-hero { display: flex; justify-content: space-between; gap: 24px; align-items: end; margin-bottom: 24px; }
.eyebrow { color: var(--accent); font-size: 12px; letter-spacing: .12em; text-transform: uppercase; margin: 0 0 8px; }
.usage-hero h1 { font: 700 clamp(30px, 5vw, 48px) var(--font-serif); margin: 0 0 10px; }
.lede { max-width: 640px; color: var(--fg-muted); line-height: 1.7; margin: 0; }
.hero-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.window-switch { display: inline-flex; border: 1px solid var(--border); border-radius: 99px; overflow: hidden; background: var(--bg-elev); }
.window-switch button { border: 0; background: none; padding: 7px 12px; font-size: 12px; color: var(--fg-muted); cursor: pointer; }
.window-switch button.current { background: var(--accent); color: #fff; }
.budget-banner { display: flex; gap: 14px; align-items: flex-start; padding: 16px 18px; border: 1px solid var(--border); border-radius: var(--radius-md); margin-bottom: 14px; background: var(--bg-elev); }
.budget-banner.budget-ok { border-color: color-mix(in srgb, #247b5a 32%, var(--border)); background: color-mix(in srgb, #247b5a 8%, var(--bg-elev)); color: #237354; }
.budget-banner.budget-exceeded { border-color: color-mix(in srgb, #b36b16 36%, var(--border)); background: color-mix(in srgb, #b36b16 10%, var(--bg-elev)); color: #9a5b12; }
.budget-banner.budget-blocked { border-color: color-mix(in srgb, #b04b3f 38%, var(--border)); background: color-mix(in srgb, #b04b3f 10%, var(--bg-elev)); color: #a3402f; }
.budget-copy { min-width: 0; flex: 1; }
.budget-copy strong, .budget-copy span { display: block; }
.budget-copy span { margin-top: 4px; font-size: 12px; color: var(--fg-muted); line-height: 1.6; }
.budget-meters { display: grid; gap: 10px; width: min(340px, 42%); }
.meter-head { display: flex; justify-content: space-between; font-size: 11px; color: var(--fg-muted); margin-bottom: 4px; }
.meter-head b { color: var(--fg); font-variant-numeric: tabular-nums; }
.meter-track { height: 7px; border-radius: 99px; background: var(--bg-sunken); overflow: hidden; }
.meter-track i { display: block; height: 100%; border-radius: 99px; background: var(--accent); }
.budget-blocked .meter-track i, .budget-exceeded .meter-track i { background: #b04b3f; }
.stat-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }
.stat-strip article { border: 1px solid var(--border); border-radius: 12px; background: var(--bg-elev); padding: 13px 14px; box-shadow: var(--shadow-sm); min-width: 0; }
.stat-strip small, .stat-strip strong, .stat-strip em { display: block; }
.stat-strip small { color: var(--fg-muted); font-size: 11px; }
.stat-strip strong { margin-top: 3px; font-size: 19px; font-variant-numeric: tabular-nums; }
.stat-strip em { margin-top: 3px; color: var(--fg-faint); font-size: 11px; font-style: normal; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.panel { border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--bg-elev); padding: 18px; min-width: 0; }
.panel.wide { grid-column: span 2; }
.panel-title { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; color: var(--accent-ink); flex-wrap: wrap; }
.panel-title h2 { font-size: 15px; margin: 0; }
.panel-meta { margin-left: auto; color: var(--fg-muted); font-size: 12px; }
.hint { font-size: 12px; color: var(--fg-muted); line-height: 1.6; margin: 8px 0; }
.hint code, .unpriced-list code { font-family: ui-monospace, monospace; font-size: 11px; background: var(--bg-sunken); padding: 1px 5px; border-radius: 4px; }
.bars { display: flex; align-items: flex-end; gap: 3px; height: 150px; padding-top: 6px; }
.bar-col { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; gap: 5px; height: 100%; }
.bar-track { flex: 1; width: 100%; display: flex; align-items: flex-end; background: var(--bg-sunken); border-radius: 4px; overflow: hidden; }
.bar-track i { display: block; width: 100%; background: linear-gradient(180deg, var(--accent), color-mix(in srgb, var(--accent) 55%, transparent)); border-radius: 4px 4px 0 0; transition: height .25s ease; }
.bar-track i.zero { background: transparent; }
.bar-col small { font-size: 10px; color: var(--fg-faint); white-space: nowrap; }
.table { display: grid; gap: 2px; }
.tr { display: grid; grid-template-columns: 1.5fr .6fr 1fr .9fr; gap: 8px; padding: 8px 10px; border-radius: 8px; font-size: 12px; align-items: center; }
.tr.th { color: var(--fg-muted); font-size: 11px; background: var(--bg-sunken); }
.tr:not(.th):nth-child(odd) { background: color-mix(in srgb, var(--bg-sunken) 55%, transparent); }
.tr span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-list { display: grid; gap: 8px; }
.model-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 12px; background: var(--bg-sunken); border-radius: 9px; }
.model-row strong, .model-row span { display: block; }
.model-row span { font-size: 12px; color: var(--fg-muted); margin-top: 2px; }
.model-side { text-align: right; flex: none; }
.model-side b { display: block; margin-top: 4px; font-size: 13px; font-variant-numeric: tabular-nums; }
.pill { display: inline-block; padding: 3px 8px; border-radius: 99px; font-size: 11px !important; margin: 0 !important; white-space: nowrap; }
.pill.priced { background: #d9eee4; color: #237354; }
.pill.unpriced { background: #f8e8d2; color: #9a5b12; }
.recent-wrap { display: grid; gap: 2px; overflow-x: auto; }
.recent-row { display: grid; grid-template-columns: 1fr 1.3fr 1.6fr 1.1fr .7fr; gap: 8px; padding: 8px 10px; border-radius: 8px; font-size: 12px; align-items: center; min-width: 560px; }
.recent-row.th { color: var(--fg-muted); font-size: 11px; background: var(--bg-sunken); }
.recent-row:not(.th):nth-child(odd) { background: color-mix(in srgb, var(--bg-sunken) 55%, transparent); }
.recent-row span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mono { font-family: ui-monospace, monospace; }
.settings-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px 16px; align-items: end; }
.settings-grid label { display: grid; gap: 5px; font-size: 12px; color: var(--fg-muted); }
.settings-grid label.check { grid-column: span 2; display: flex; align-items: center; gap: 8px; color: var(--fg); }
.settings-grid input[type="number"], .price-key { border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--fg); padding: 8px 10px; font-size: 13px; font-family: inherit; }
.sub-title { font-size: 13px; margin: 18px 0 6px; color: var(--accent-ink); }
.price-list { list-style: none; padding: 0; margin: 8px 0 0; display: grid; gap: 8px; }
.price-list li { display: grid; grid-template-columns: 1.6fr .8fr .8fr auto; gap: 8px; align-items: end; padding: 9px 10px; background: var(--bg-sunken); border-radius: 9px; }
.price-list label { display: grid; gap: 4px; font-size: 11px; color: var(--fg-muted); }
.price-list input { border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--fg); padding: 7px 9px; font-size: 12px; font-family: inherit; width: 100%; }
.price-list select { border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--fg); padding: 8px 9px; font-size: 12px; font-family: inherit; width: 100%; min-width: 0; }
.project-stat { grid-column: 1 / -1; color: var(--fg-muted); font-size: 11px; line-height: 1.5; }
.project-stat.danger { color: #a3402f; }
.icon-btn { border: 0; background: none; color: var(--fg-muted); cursor: pointer; padding: 7px; border-radius: 8px; }
.icon-btn:hover { color: #b04b3f; background: color-mix(in srgb, #b04b3f 10%, transparent); }
.text-action { display: inline-flex; align-items: center; gap: 4px; border: 0; background: none; color: var(--accent); padding: 10px 0 0; cursor: pointer; font-size: 12px; }
.unpriced-list { list-style: none; padding: 0; margin: 6px 0 0; display: grid; gap: 6px; }
.unpriced-list li { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 8px 10px; background: var(--bg-sunken); border-radius: 8px; font-size: 12px; }
.unpriced-list .text-action { padding: 0; white-space: nowrap; }
.save-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 18px; }
.notice { display: flex; align-items: center; gap: 7px; color: #237354; font-size: 13px; }
.notice.error { color: #b04b3f; }
.spin { animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 820px) {
  .usage-hero { display: block; }
  .hero-actions { margin-top: 16px; }
  .budget-banner { flex-wrap: wrap; }
  .budget-meters { width: 100%; }
  .stat-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .grid { grid-template-columns: 1fr; }
  .panel.wide { grid-column: auto; }
  .settings-grid { grid-template-columns: 1fr; }
  .settings-grid label.check { grid-column: auto; }
  .price-list li { grid-template-columns: 1fr 1fr; }
  .price-list .price-key { grid-column: span 2; }
}
</style>
