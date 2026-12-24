<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { CheckCircle2, CircleAlert, ClipboardCheck, FlaskConical, RefreshCw, TriangleAlert } from "@lucide/vue";
import { api } from "@/api/client";
import type { EvalMetricMeta, EvalRunDetail, EvalRunIn, EvalRunSummary, ProjectSummary } from "@/api/types";
import LoadingState from "@/components/LoadingState.vue";

const RATIO_KEYS = new Set(["repetition_coverage", "unique_sentence_ratio", "dup20", "dialogue_ratio"]);

const runs = ref<EvalRunSummary[]>([]);
const meta = ref<EvalMetricMeta[]>([]);
const selected = ref<EvalRunDetail | null>(null);
const projects = ref<ProjectSummary[]>([]);
const loading = ref(false);
const running = ref(false);
const detailLoading = ref(false);
const error = ref("");
const notice = ref("");
const scope = ref<"all" | number>("all");
const label = ref("");

function fmtTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

/** 指标显示格式（比率类转百分比，其余按各自量纲）。 */
function fmtMetricValue(key: string, value: number | null | undefined): string {
  if (value == null) return "—";
  if (RATIO_KEYS.has(key)) return `${(value * 100).toFixed(1)}%`;
  if (key === "avg_chars") return Math.round(value).toLocaleString();
  if (key === "avg_sentence_len") return value.toFixed(1);
  return value.toFixed(2);
}

function fmtDeltaValue(key: string, delta: number): string {
  const sign = delta > 0 ? "+" : delta < 0 ? "-" : "";
  const abs = Math.abs(delta);
  if (RATIO_KEYS.has(key)) return `${sign}${(abs * 100).toFixed(1)}pp`;
  if (key === "avg_chars") return `${sign}${Math.round(abs).toLocaleString()}`;
  if (key === "avg_sentence_len") return `${sign}${abs.toFixed(1)}`;
  return `${sign}${abs.toFixed(2)}`;
}

function scopeLabel(run: { scope: "project" | "all"; project_id: number | null; project_title: string | null }): string {
  if (run.scope === "all") return "全部项目";
  return run.project_title ? `${run.project_title}（#${run.project_id}）` : `项目 #${run.project_id}`;
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  try {
    const [list, projectList] = await Promise.all([api.listEvalRuns(20), api.listProjects()]);
    runs.value = list.runs;
    meta.value = list.metrics_meta;
    projects.value = projectList;
    const keep = selected.value ? runs.value.find((r) => r.id === selected.value?.id) : null;
    if (keep) {
      await selectRun(keep.id);
    } else if (runs.value.length) {
      await selectRun(runs.value[0].id);
    } else {
      selected.value = null;
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function selectRun(runId: number): Promise<void> {
  detailLoading.value = true;
  try {
    selected.value = await api.getEvalRun(runId);
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    detailLoading.value = false;
  }
}

async function runEval(): Promise<void> {
  if (running.value) return;
  running.value = true;
  error.value = "";
  notice.value = "";
  try {
    const body: EvalRunIn = {
      project_id: scope.value === "all" ? null : Number(scope.value),
      label: label.value.trim() || null,
    };
    const created = await api.runEvaluation(body);
    notice.value = created.regressed.length
      ? `评测完成：相对基线 #${created.baseline_run_id} 发现 ${created.regressed.length} 项回归。`
      : created.baseline_run_id
        ? `评测完成：相对基线 #${created.baseline_run_id} 无回归。`
        : "评测完成（首次评测，无基线可对比）。";
    label.value = "";
    const list = await api.listEvalRuns(20);
    runs.value = list.runs;
    meta.value = list.metrics_meta;
    selected.value = created;
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    running.value = false;
  }
}

interface MetricRow extends EvalMetricMeta {
  value: number;
  delta: number | null;
  bad: boolean;
}

const metricRows = computed<MetricRow[]>(() => {
  const run = selected.value;
  if (!run) return [];
  const metas = run.metrics_meta?.length ? run.metrics_meta : meta.value;
  return metas.map((m) => ({
    ...m,
    value: run.metrics?.[m.key] ?? 0,
    delta: run.delta ? (run.delta[m.key] ?? null) : null,
    bad: run.regressed.some((r) => r.metric === m.key),
  }));
});

/** 回归项按方向给好/坏色；中性指标只给 delta 不判定。 */
function deltaInfo(row: MetricRow): { text: string; tone: string } | null {
  if (row.delta == null) return null;
  if (row.delta === 0) return { text: "与基线持平", tone: "flat" };
  const text = `较基线 ${fmtDeltaValue(row.key, row.delta)}`;
  if (row.direction === "neutral") return { text, tone: "flat" };
  const improved = row.direction === "lower" ? row.delta < 0 : row.delta > 0;
  return { text, tone: improved ? "good" : "bad" };
}

const chapterRows = computed(() => selected.value?.details ?? []);

onMounted(load);
</script>

<template>
  <section class="eval-page">
    <header class="eval-hero">
      <div>
        <p class="eyebrow">阶段 C · 质量评测</p>
        <h1>评测看板</h1>
        <p class="lede">
          对已落库的正文逐章计算确定性指标（不调模型、不依赖参考语料），并与同范围上一次评测自动对比：
          方向性指标朝坏方向变化即标为回归；中性指标只给变化量、不判好坏。
        </p>
      </div>
      <div class="hero-actions">
        <button class="btn ghost" type="button" :disabled="loading" @click="load">
          <RefreshCw :size="15" :class="{ spin: loading }" />刷新
        </button>
      </div>
    </header>

    <p v-if="error" class="notice error"><CircleAlert :size="16" />{{ error }}</p>
    <p v-if="notice" class="notice"><CheckCircle2 :size="16" />{{ notice }}</p>

    <article class="panel run-bar">
      <div class="run-form">
        <label>
          评测范围
          <select v-model="scope">
            <option value="all">全部项目</option>
            <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.title }}（#{{ p.id }}）</option>
          </select>
        </label>
        <label class="grow">
          本次标签（可选）
          <input v-model="label" type="text" maxlength="128" placeholder="如：调参后 / 模型 B / 提示词 v3" />
        </label>
        <button class="btn primary" type="button" :disabled="running" @click="runEval">
          <FlaskConical :size="15" />{{ running ? "评测中…" : "运行评测" }}
        </button>
      </div>
      <p class="hint">评测对象是数据库里已生成的章节正文（非空）。无正文时不会创建空评测；评测本身不消耗模型额度。</p>
    </article>

    <LoadingState v-if="loading && !selected && !runs.length" variant="panel" label="正在读取评测记录" detail="正在加载历史评测与可选项目" :rows="4" />

    <template v-if="selected">
      <section class="verdict" :class="selected.regressed.length ? 'bad' : selected.baseline_run_id ? 'good' : 'none'">
        <TriangleAlert v-if="selected.regressed.length" :size="20" aria-hidden="true" />
        <CheckCircle2 v-else :size="20" aria-hidden="true" />
        <div class="verdict-copy">
          <strong v-if="selected.regressed.length">检测到 {{ selected.regressed.length }} 项回归</strong>
          <strong v-else-if="selected.baseline_run_id">相对基线无回归</strong>
          <strong v-else>首次评测（无基线可对比）</strong>
          <span>
            #{{ selected.id }} · {{ scopeLabel(selected) }} · {{ selected.chapters }} 章
            <template v-if="selected.label"> · {{ selected.label }}</template>
            <template v-if="selected.baseline_run_id"> · 基线 #{{ selected.baseline_run_id }}</template>
          </span>
          <span v-if="selected.regressed.length" class="regressed-list">
            <b v-for="item in selected.regressed" :key="item.metric">
              {{ item.label }}：{{ fmtMetricValue(item.metric, item.baseline) }} → {{ fmtMetricValue(item.metric, item.current) }}
            </b>
          </span>
        </div>
      </section>

      <section class="metric-grid" aria-label="聚合指标">
        <article v-for="row in metricRows" :key="row.key" class="metric-card" :class="{ regressed: row.bad }">
          <small>{{ row.label }}<span v-if="row.bad" class="tag">回归</span></small>
          <strong>{{ fmtMetricValue(row.key, row.value) }}</strong>
          <em v-if="deltaInfo(row)" :class="deltaInfo(row)?.tone">{{ deltaInfo(row)?.text }}</em>
          <em v-else class="muted">暂无基线</em>
          <p>{{ row.description }}</p>
        </article>
      </section>

      <div class="grid">
        <article class="panel wide">
          <div class="panel-title">
            <ClipboardCheck :size="17" /><h2>逐章明细</h2>
            <span class="panel-meta">{{ selected.chapters }} 章 · 来自已落库正文</span>
          </div>
          <div class="table-wrap">
            <div class="erow th">
              <span>章节</span><span>项目</span><span>字数</span><span>套路词/千字</span>
              <span>重复句覆盖</span><span>句去重率</span><span>20-gram 重复</span><span>对白占比</span>
            </div>
            <div v-for="d in chapterRows" :key="d.generation_id" class="erow">
              <span>{{ d.chapter_range || `段 ${d.segment_no}` }}<small> · #{{ d.generation_id }}</small></span>
              <span>#{{ d.project_id }}</span>
              <span>{{ d.chars.toLocaleString() }}</span>
              <span>{{ fmtMetricValue("template_per_k", d.metrics.template_per_k) }}</span>
              <span>{{ fmtMetricValue("repetition_coverage", d.metrics.repetition_coverage) }}</span>
              <span>{{ fmtMetricValue("unique_sentence_ratio", d.metrics.unique_sentence_ratio) }}</span>
              <span>{{ fmtMetricValue("dup20", d.metrics.dup20) }}</span>
              <span>{{ fmtMetricValue("dialogue_ratio", d.metrics.dialogue_ratio) }}</span>
            </div>
          </div>
        </article>

        <article class="panel wide">
          <div class="panel-title">
            <ClipboardCheck :size="17" /><h2>历史评测</h2>
            <span class="panel-meta">最近 {{ runs.length }} 次 · 点击查看详情</span>
          </div>
          <p v-if="!runs.length" class="hint">还没有评测记录。选择范围后点「运行评测」。</p>
          <div v-else class="run-list">
            <button
              v-for="run in runs"
              :key="run.id"
              type="button"
              class="run-row"
              :class="{ current: run.id === selected.id }"
              :disabled="detailLoading"
              @click="selectRun(run.id)"
            >
              <span class="run-id">#{{ run.id }}</span>
              <span>{{ fmtTime(run.created_at) }}</span>
              <span>{{ scopeLabel(run) }}</span>
              <span>{{ run.chapters }} 章</span>
              <span class="run-label">{{ run.label || "—" }}</span>
              <span class="run-state" :class="run.regressed.length ? 'bad' : run.baseline_run_id ? 'good' : ''">
                {{ run.regressed.length ? `回归 ${run.regressed.length}` : run.baseline_run_id ? "无回归" : "首次" }}
              </span>
            </button>
          </div>
        </article>
      </div>
    </template>
    <p v-else-if="!loading" class="hint">还没有评测记录。选择范围后点「运行评测」。</p>
  </section>
</template>

<style scoped>
.eval-page { max-width: 1120px; margin: 0 auto; padding: clamp(22px, 4vw, 54px) 3%; color: var(--fg); }
.eval-hero { display: flex; justify-content: space-between; gap: 24px; align-items: end; margin-bottom: 22px; }
.eyebrow { color: var(--accent); font-size: 12px; letter-spacing: .12em; text-transform: uppercase; margin: 0 0 8px; }
.eval-hero h1 { font: 700 clamp(30px, 5vw, 48px) var(--font-serif); margin: 0 0 10px; }
.lede { max-width: 680px; color: var(--fg-muted); line-height: 1.7; margin: 0; }
.hero-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.panel { border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--bg-elev); padding: 18px; min-width: 0; }
.panel.wide { grid-column: span 2; }
.panel-title { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; color: var(--accent-ink); flex-wrap: wrap; }
.panel-title h2 { font-size: 15px; margin: 0; }
.panel-meta { margin-left: auto; color: var(--fg-muted); font-size: 12px; }
.run-bar { margin-bottom: 14px; }
.run-form { display: flex; gap: 12px; align-items: end; flex-wrap: wrap; }
.run-form label { display: grid; gap: 5px; font-size: 12px; color: var(--fg-muted); min-width: 170px; }
.run-form label.grow { flex: 1; min-width: 220px; }
.run-form select, .run-form input { border: 1px solid var(--border); border-radius: 8px; background: var(--bg); color: var(--fg); padding: 8px 10px; font-size: 13px; font-family: inherit; width: 100%; }
.hint { font-size: 12px; color: var(--fg-muted); line-height: 1.6; margin: 10px 0 0; }
.verdict { display: flex; gap: 12px; align-items: flex-start; padding: 16px 18px; border: 1px solid var(--border); border-radius: var(--radius-md); margin-bottom: 14px; background: var(--bg-elev); }
.verdict.good { border-color: color-mix(in srgb, #247b5a 32%, var(--border)); background: color-mix(in srgb, #247b5a 8%, var(--bg-elev)); color: #237354; }
.verdict.bad { border-color: color-mix(in srgb, #b04b3f 38%, var(--border)); background: color-mix(in srgb, #b04b3f 10%, var(--bg-elev)); color: #a3402f; }
.verdict.none { color: var(--fg-muted); }
.verdict-copy strong, .verdict-copy span { display: block; }
.verdict-copy span { margin-top: 4px; font-size: 12px; color: var(--fg-muted); line-height: 1.6; }
.regressed-list { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
.regressed-list b { font-size: 12px; padding: 3px 8px; border-radius: 99px; background: color-mix(in srgb, #b04b3f 14%, transparent); color: #a3402f; font-weight: 600; }
.metric-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }
.metric-card { border: 1px solid var(--border); border-radius: 12px; background: var(--bg-elev); padding: 13px 14px; min-width: 0; box-shadow: var(--shadow-sm); }
.metric-card.regressed { border-color: color-mix(in srgb, #b04b3f 45%, var(--border)); background: color-mix(in srgb, #b04b3f 6%, var(--bg-elev)); }
.metric-card small { display: flex; align-items: center; gap: 6px; color: var(--fg-muted); font-size: 11px; }
.metric-card .tag { padding: 1px 6px; border-radius: 99px; background: #b04b3f; color: #fff; font-size: 10px; }
.metric-card strong { display: block; margin-top: 4px; font-size: 20px; font-variant-numeric: tabular-nums; }
.metric-card em { display: block; margin-top: 3px; font-size: 11px; font-style: normal; }
.metric-card em.good { color: #237354; }
.metric-card em.bad { color: #a3402f; }
.metric-card em.flat, .metric-card em.muted { color: var(--fg-muted); }
.metric-card p { margin: 6px 0 0; font-size: 11px; line-height: 1.5; color: var(--fg-faint); }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.table-wrap { overflow-x: auto; }
.erow { display: grid; grid-template-columns: 1.5fr .6fr .7fr .9fr .9fr .9fr 1fr .8fr; gap: 8px; align-items: center; padding: 8px 10px; border-radius: 8px; font-size: 12px; min-width: 720px; }
.erow.th { color: var(--fg-muted); font-size: 11px; background: var(--bg-sunken); }
.erow:not(.th):nth-child(odd) { background: color-mix(in srgb, var(--bg-sunken) 55%, transparent); }
.erow span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.erow small { color: var(--fg-faint); }
.run-list { display: grid; gap: 4px; }
.run-row { display: grid; grid-template-columns: .5fr 1fr 1.5fr .6fr 1fr .8fr; gap: 8px; align-items: center; width: 100%; text-align: left; border: 1px solid transparent; background: none; color: var(--fg); font-size: 12px; padding: 9px 10px; border-radius: 9px; cursor: pointer; font-family: inherit; }
.run-row:hover { background: color-mix(in srgb, var(--bg-sunken) 70%, transparent); }
.run-row.current { background: var(--bg-sunken); border-color: color-mix(in srgb, var(--accent) 35%, var(--border)); }
.run-row:disabled { opacity: .6; cursor: wait; }
.run-row span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.run-id { font-family: ui-monospace, monospace; color: var(--fg-muted); }
.run-state { font-size: 11px; text-align: right; }
.run-state.good { color: #237354; }
.run-state.bad { color: #a3402f; font-weight: 600; }
.notice { display: flex; align-items: center; gap: 7px; color: #237354; font-size: 13px; }
.notice.error { color: #b04b3f; }
.spin { animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 900px) {
  .metric-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 820px) {
  .eval-hero { display: block; }
  .hero-actions { margin-top: 14px; }
  .grid { grid-template-columns: 1fr; }
  .panel.wide { grid-column: auto; }
  .run-row { grid-template-columns: .5fr 1fr 1.3fr .6fr 1fr; }
  .run-label { display: none; }
}
</style>
