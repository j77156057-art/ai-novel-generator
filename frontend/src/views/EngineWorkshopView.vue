<script setup lang="ts">
/**
 * 引擎工坊（阶段三，实验性）：
 * 受限任务（补运行时原语 / 修模式 UI / 加通用状态类型）→ 隔离 worktree 生成补丁 →
 * 真实门禁 → 待审批 → 人工批准/拒绝。批准前不改基地工作区；批准只把补丁应用到
 * 工作树，不自动 commit / push；不调用真实模型时可用「离线演示执行器」验证 sqrt 原语。
 *
 * 本页只渲染后端事实（状态机、变更文件、diff、门禁检查与输出），不自行判定门禁通过。
 */
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  ArrowLeft, CircleAlert, CircleCheck, FlaskConical, GitBranch,
  LoaderCircle, LockKeyhole, Play, RefreshCw, X,
} from "@lucide/vue";
import { api } from "@/api/client";
import type {
  CreateEngineProposalBody, EngineProposal, EngineRunnerMode, EngineTaskType,
  EngineWorkshopOverview,
} from "@/api/engineWorkshop";
import ProjectNav from "@/components/ProjectNav.vue";
import { errorText } from "@/utils/errors";

const route = useRoute();
const pid = Number(route.params.id);

const overview = ref<EngineWorkshopOverview | null>(null);
const proposals = ref<EngineProposal[]>([]);
const selectedId = ref("");
const detail = ref<EngineProposal | null>(null);
const loading = ref(true);
const detailLoading = ref(false);
const loadError = ref("");
const actionError = ref("");
const notice = ref<{ kind: "ok" | "bad" | "warn" | "info"; text: string } | null>(null);
const creating = ref(false);
const running = ref(false);
const deciding = ref<"" | "approve" | "reject" | "abandon">("");
const decision = ref<"" | "approve" | "reject" | "abandon">("");
const decisionNote = ref("");
const decisionError = ref("");

type ListFilter = "all" | "pending_review" | "approved" | "failed" | "rejected";
const listFilter = ref<ListFilter>("all");

const form = reactive({
  task_type: "runtime_primitive" as EngineTaskType,
  title: "",
  request: "",
  target_file: "",
  runner_mode: "agent" as EngineRunnerMode,
});

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿", running: "运行中", pending_review: "待审批",
  approved: "已批准", rejected: "已拒绝", failed: "失败", abandoned: "已放弃",
};
const STATUS_TONES: Record<string, string> = {
  draft: "neutral", running: "running", pending_review: "pending",
  approved: "ok", rejected: "bad", failed: "bad", abandoned: "muted",
};
const FILTERS: { value: ListFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "pending_review", label: "待审批" },
  { value: "failed", label: "失败" },
  { value: "approved", label: "已批准" },
  { value: "rejected", label: "已拒绝" },
];

interface Example {
  label: string; hint: string; task_type: EngineTaskType; runner_mode: EngineRunnerMode;
  target_file: string; title: string; request: string;
}
const EXAMPLES: Example[] = [
  {
    label: "补 sqrt 原语", hint: "离线演示 · 不调用模型", task_type: "runtime_primitive",
    runner_mode: "demo", target_file: "",
    title: "补 sqrt 公式原语",
    request: "为公式 DSL 补一个 sqrt(x) 纯函数原语：非负数求平方根，负数给出可读的公式错误，并新增定向 pytest 测试。",
  },
  {
    label: "修舞台面板提示", hint: "需助手模型", task_type: "mode_ui",
    runner_mode: "agent", target_file: "frontend/src/views/PackStageView.vue",
    title: "改进舞台面板空值提示",
    request: "在 PackStageView 的自定义面板中，为缺失的指标值显示清晰的占位提示，避免空白或 undefined 文本；保持现有卡片/条形样式与通用渲染不变，并新增前端定向测试。",
  },
  {
    label: "加通用状态类型", hint: "需助手模型", task_type: "state_type",
    runner_mode: "agent", target_file: "backend/app/mode_packs/schema.py",
    title: "新增通用进度环状态类型",
    request: "为数值模拟状态新增一种通用 state_type（先支持后端 schema 校验与前端 PackStageView 渲染，例如 progress_ring 进度环），同步类型定义并新增定向测试。",
  },
];

const busy = computed(() => creating.value || running.value || !!deciding.value);
const selectedTask = computed(() => overview.value?.task_types.find(t => t.task_type === form.task_type) ?? null);
const targetOptions = computed(() => selectedTask.value?.allowed_files ?? []);
const runnerModes = computed(() => overview.value?.runner_modes ?? []);
const baseReady = computed(() => overview.value?.base?.git_ready === true);
const canSubmit = computed(() =>
  !busy.value && baseReady.value
  && form.title.trim().length >= 2 && form.request.trim().length >= 4);
const counts = computed<Record<string, number>>(() => {
  const out: Record<string, number> = {};
  for (const p of proposals.value) out[p.status] = (out[p.status] ?? 0) + 1;
  return out;
});
const filteredProposals = computed(() =>
  listFilter.value === "all" ? proposals.value : proposals.value.filter(p => p.status === listFilter.value));
const busyLabel = computed(() => {
  if (creating.value) return "正在创建提案…";
  if (running.value) return "正在隔离 worktree 中生成受限补丁并运行真实门禁（pytest / vue-tsc + vitest），可能需要数十秒…";
  if (deciding.value === "approve") return "正在校验基线并应用补丁到工作树…";
  if (deciding.value === "reject") return "正在记录拒绝…";
  if (deciding.value === "abandon") return "正在放弃提案…";
  return "";
});

watch(() => form.task_type, (task) => {
  if (form.target_file && !(targetOptions.value ?? []).includes(form.target_file)) form.target_file = "";
  if (form.runner_mode === "demo" && task !== "runtime_primitive") form.runner_mode = "agent";
});
watch(() => form.runner_mode, (mode) => {
  if (mode === "demo") {
    form.task_type = "runtime_primitive";
    form.target_file = "";
  }
});

function statusLabel(status: string): string { return STATUS_LABELS[status] ?? status; }
function statusTone(status: string): string { return STATUS_TONES[status] ?? "neutral"; }
function shortHash(value?: string | null): string { return value ? value.slice(0, 10) : "—"; }
function shortTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}
function filterCount(value: ListFilter): number {
  return value === "all" ? proposals.value.length : (counts.value[value] ?? 0);
}
function runnerDescription(mode: string): string {
  const found = runnerModes.value.find(r => r.mode === mode);
  if (found) return found.description;
  return mode === "demo" ? "离线演示：仅生成 sqrt 原语示例，不调用模型" : "由配置的助手模型生成受限补丁";
}
function gateLabel(ok: boolean): string { return ok ? "通过" : "未通过"; }

function upsert(rec: EngineProposal): void {
  const idx = proposals.value.findIndex(p => p.id === rec.id);
  if (idx >= 0) proposals.value.splice(idx, 1, rec);
  else proposals.value.unshift(rec);
  proposals.value.sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
}

async function loadInitial(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    const data = await api.engineWorkshopOverview();
    overview.value = data;
    proposals.value = data.proposals ?? [];
    if (proposals.value.length && !selectedId.value) await selectProposal(proposals.value[0].id);
  } catch (err) {
    loadError.value = errorText(err);
  } finally {
    loading.value = false;
  }
}

async function selectProposal(id: string): Promise<void> {
  if (busy.value) return;
  selectedId.value = id;
  decision.value = "";
  decisionNote.value = "";
  decisionError.value = "";
  actionError.value = "";
  const cached = proposals.value.find(p => p.id === id);
  if (cached) detail.value = cached;
  detailLoading.value = true;
  try {
    const rec = await api.engineProposal(id);
    upsert(rec);
    if (selectedId.value === id) detail.value = rec;
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    detailLoading.value = false;
  }
}

async function refreshDetail(): Promise<void> {
  if (!detail.value || busy.value) return;
  await selectProposal(detail.value.id);
}

function applyExample(ex: Example): void {
  if (busy.value) return;
  form.task_type = ex.task_type;
  form.runner_mode = ex.runner_mode;
  form.target_file = ex.target_file;
  form.title = ex.title;
  form.request = ex.request;
  actionError.value = "";
  notice.value = null;
  decision.value = "";
}

async function submitProposal(): Promise<void> {
  if (busy.value) return;
  actionError.value = "";
  decision.value = "";
  decisionError.value = "";
  notice.value = null;
  const title = form.title.trim();
  const request = form.request.trim();
  if (title.length < 2) { actionError.value = "请填写提案标题（2–60 字）。"; return; }
  if (request.length < 4) { actionError.value = "请填写需求说明（4–1200 字）。"; return; }
  if (!baseReady.value) { actionError.value = "基地 git 仓库不可用，暂时无法创建隔离提案。"; return; }
  creating.value = true;
  let created: EngineProposal | null = null;
  try {
    const body: CreateEngineProposalBody = {
      task_type: form.task_type, title, request, runner_mode: form.runner_mode,
    };
    if (form.runner_mode === "agent" && form.target_file) body.target_file = form.target_file;
    created = await api.createEngineProposal(body);
    upsert(created);
    selectedId.value = created.id;
    detail.value = created;
    form.title = "";
    form.request = "";
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    creating.value = false;
  }
  if (created) await runProposal(created.id, created.revision);
}

async function runProposal(id: string, revision: number): Promise<void> {
  if (running.value || deciding.value) return;
  running.value = true;
  actionError.value = "";
  decision.value = "";
  decisionError.value = "";
  notice.value = { kind: "info", text: "正在隔离 worktree 中生成补丁并运行门禁；完成前不会改动基地工作区。" };
  try {
    const rec = await api.runEngineProposal(id, revision);
    upsert(rec);
    selectedId.value = id;
    detail.value = rec;
    if (rec.status === "pending_review") {
      notice.value = { kind: "ok", text: `门禁通过，提案 ${rec.id} 进入待审批。请先审阅 diff 与门禁结果，再决定批准或拒绝。` };
    } else if (rec.status === "failed") {
      notice.value = { kind: "bad", text: rec.error || "提案运行失败，未进入待审批；主工作区未改动。" };
    } else {
      notice.value = null;
    }
  } catch (err) {
    actionError.value = errorText(err);
    try {
      const fresh = await api.engineProposal(id);
      upsert(fresh);
      if (selectedId.value === id) detail.value = fresh;
    } catch { /* 保留原始错误提示 */ }
  } finally {
    running.value = false;
  }
}

function askDecision(kind: "approve" | "reject" | "abandon"): void {
  if (!detail.value || busy.value) return;
  decision.value = kind;
  decisionNote.value = "";
  decisionError.value = "";
}

function cancelDecision(): void {
  if (deciding.value) return;
  decision.value = "";
  decisionNote.value = "";
  decisionError.value = "";
}

async function confirmDecision(): Promise<void> {
  const rec = detail.value;
  const kind = decision.value;
  if (!rec || !kind || deciding.value) return;
  const note = decisionNote.value.trim();
  if (kind === "reject" && note.length < 2) {
    decisionError.value = "请填写拒绝理由（2–500 字），便于审计。";
    return;
  }
  if (kind === "approve" && note.length > 400) {
    decisionError.value = "批准备注最多 400 字。";
    return;
  }
  deciding.value = kind;
  decisionError.value = "";
  actionError.value = "";
  try {
    let updated: EngineProposal;
    if (kind === "approve") updated = await api.approveEngineProposal(rec.id, rec.revision, note);
    else if (kind === "reject") updated = await api.rejectEngineProposal(rec.id, rec.revision, note);
    else updated = await api.abandonEngineProposal(rec.id, rec.revision);
    upsert(updated);
    detail.value = updated;
    decision.value = "";
    decisionNote.value = "";
    if (kind === "approve") {
      notice.value = {
        kind: "ok",
        text: `已批准 ${updated.id}：补丁已应用到基地工作树（${updated.applied_files.length} 个文件），未 commit、未 push。`,
      };
    } else if (kind === "reject") {
      notice.value = { kind: "warn", text: `已拒绝 ${updated.id}：主工作区未改动，拒绝理由已记录。` };
    } else {
      notice.value = { kind: "warn", text: `已放弃 ${updated.id}；主工作区未改动。` };
    }
  } catch (err) {
    decisionError.value = errorText(err);
    try {
      const fresh = await api.engineProposal(rec.id);
      upsert(fresh);
      if (selectedId.value === rec.id) detail.value = fresh;
    } catch { /* 保留冲突错误提示 */ }
  } finally {
    deciding.value = "";
  }
}

onMounted(() => { void loadInitial(); });
</script>

<template>
  <div class="ew-page">
    <ProjectNav :project-id="pid" />

    <header class="ew-hero">
      <div class="ew-hero-copy">
        <div class="ew-eyebrow"><span class="ew-dot"></span>文游分区 · 引擎工坊</div>
        <div class="ew-title-row">
          <span class="ew-mark" aria-hidden="true"><FlaskConical :size="18" /></span>
          <h1>引擎工坊</h1>
          <span class="ew-schema">阶段三 · 受限提案审批制</span>
        </div>
        <p class="ew-lead">
          把「补运行时原语、修模式 UI、加通用状态类型」变成可审阅的受限提案：执行器只在隔离 worktree 里改白名单文件，
          门禁跑真实 pytest / vue-tsc + vitest；通过后停在待审批，只有你批准才把补丁应用到工作树，且不自动 commit 或 push。
        </p>
        <div class="ew-safety-chips" aria-label="安全边界">
          <span><GitBranch :size="13" />临时 worktree 隔离</span>
          <span><CircleCheck :size="13" />真实门禁退出码</span>
          <span><LockKeyhole :size="13" />待审批 ≠ 已应用</span>
          <span><RefreshCw :size="13" />不自动 commit / push</span>
        </div>
      </div>
      <div class="ew-hero-side">
        <router-link class="btn" :to="`/projects/${pid}/workshop`">
          <ArrowLeft :size="15" /> 返回模式工坊
        </router-link>
        <router-link class="btn" :to="`/projects/${pid}/play`">返回文游</router-link>
      </div>
    </header>

    <div v-if="loadError && !overview" class="ew-alert bad" role="alert">
      <CircleAlert :size="16" />
      <span>{{ loadError }}</span>
      <button class="btn ghost" type="button" @click="loadInitial">重试</button>
    </div>

    <div v-if="loading && !overview" class="ew-loading" role="status">
      <LoaderCircle :size="18" class="ew-spin" /> 正在读取引擎工坊提案与基地状态…
    </div>

    <template v-else-if="overview">
      <div v-if="!overview.base.git_ready" class="ew-alert bad" role="alert">
        <CircleAlert :size="16" />
        <span>基地 git 仓库不可用：{{ overview.base.error || "未知原因" }}。当前不能创建或运行隔离提案。</span>
      </div>
      <div class="ew-basebar">
        <span><GitBranch :size="14" /> 基地 <code>{{ overview.base.branch || "detached" }}</code> · HEAD <code>{{ overview.base.head_short || "—" }}</code></span>
        <span>提案只在隔离 worktree 运行；批准前当前工作区不变。批准只改工作树，不提交、不推送。</span>
      </div>
      <p class="ew-rules"><LockKeyhole :size="13" /><span>{{ overview.safety_summary }}</span></p>

      <div v-if="notice" class="ew-alert" :class="notice.kind" role="status" data-testid="ew-notice">
        <CircleCheck v-if="notice.kind === 'ok'" :size="16" />
        <CircleAlert v-else :size="16" />
        <span>{{ notice.text }}</span>
        <button class="ew-x" type="button" aria-label="关闭提示" @click="notice = null"><X :size="14" /></button>
      </div>
      <div v-if="actionError" class="ew-alert bad" role="alert" data-testid="ew-action-error">
        <CircleAlert :size="16" /><span>{{ actionError }}</span>
      </div>
      <div v-if="busyLabel" class="ew-progress" role="status" data-testid="ew-progress">
        <LoaderCircle :size="16" class="ew-spin" /><span>{{ busyLabel }}</span>
      </div>

      <div class="ew-layout">
        <aside class="ew-left">
          <section class="card ew-card ew-composer" data-testid="ew-composer">
            <div class="ew-card-head">
              <div>
                <div class="ew-kicker">新建提案</div>
                <h2>提一个受限改动</h2>
              </div>
              <span class="ew-pill">r1 草稿</span>
            </div>
            <p class="ew-hint">
              先创建草稿，再自动在 worktree 中运行执行器与门禁；成功仅进入待审批，不会直接落到工作区。
            </p>

            <div class="ew-field">
              <label for="ew-task">任务类型</label>
              <select id="ew-task" v-model="form.task_type" :disabled="busy" data-testid="ew-task">
                <option v-for="t in overview.task_types" :key="t.task_type" :value="t.task_type">
                  {{ t.label }}
                </option>
              </select>
              <p v-if="selectedTask" class="ew-field-hint">
                {{ selectedTask.description }}
                <span class="ew-gate-tag">门禁：{{ selectedTask.gate_profile === "auto" ? "按变更自动" : selectedTask.gate_profile === "backend" ? "pytest" : "vue-tsc + vitest" }}</span>
              </p>
            </div>

            <div class="ew-field">
              <span class="ew-label">执行器</span>
              <div class="ew-runner-grid">
                <button
                  v-for="r in runnerModes" :key="r.mode" type="button"
                  class="ew-runner-opt" :class="{ active: form.runner_mode === r.mode }"
                  :disabled="busy" :data-testid="`ew-runner-${r.mode}`"
                  @click="form.runner_mode = r.mode as EngineRunnerMode"
                >
                  <strong>{{ r.label }}</strong>
                  <small>{{ r.description }}</small>
                </button>
              </div>
              <p class="ew-field-hint">
                {{ runnerDescription(form.runner_mode) }}
                <template v-if="form.runner_mode === 'demo'">；仅支持含 sqrt / 平方根 的「补运行时原语」需求。</template>
              </p>
            </div>

            <div v-if="form.runner_mode === 'agent'" class="ew-field">
              <label for="ew-target">允许修改的源文件</label>
              <select id="ew-target" v-model="form.target_file" :disabled="busy" data-testid="ew-target">
                <option value="">自动（任务类型默认范围）</option>
                <option v-for="f in targetOptions" :key="f" :value="f">{{ f }}</option>
              </select>
              <p class="ew-field-hint">此外只允许新增一个符合命名规则的定向测试文件；不能改已有测试、DB、安全或其它文件。</p>
            </div>

            <div class="ew-field">
              <label for="ew-title">提案标题</label>
              <input
                id="ew-title" v-model="form.title" type="text" maxlength="60" :disabled="busy"
                placeholder="例如：补 sqrt 公式原语" autocomplete="off" data-testid="ew-title"
              />
            </div>

            <div class="ew-field">
              <div class="ew-label-row">
                <label for="ew-request">需求说明</label>
                <span class="ew-counter">{{ form.request.length }}/1200</span>
              </div>
              <textarea
                id="ew-request" v-model="form.request" rows="4" maxlength="1200" :disabled="busy"
                placeholder="写清要补的原语 / 要修的模式 UI / 要加的状态类型，以及希望新增哪些边界测试。"
                data-testid="ew-request"
              ></textarea>
            </div>

            <div class="ew-examples">
              <span class="ew-label">示例需求</span>
              <div class="ew-example-list">
                <button
                  v-for="(ex, idx) in EXAMPLES" :key="ex.label" type="button" class="ew-example"
                  :disabled="busy" :data-testid="`ew-example-${idx}`" @click="applyExample(ex)"
                >
                  <strong>{{ ex.label }}</strong><small>{{ ex.hint }}</small>
                </button>
              </div>
            </div>

            <button
              class="btn primary ew-submit" type="button" :disabled="!canSubmit"
              data-testid="ew-submit" @click="submitProposal"
            >
              <Play v-if="!creating && !running" :size="15" />
              <LoaderCircle v-else :size="15" class="ew-spin" />
              {{ creating ? "创建中…" : running ? "运行中…" : "创建并运行提案" }}
            </button>
            <p class="ew-hint ew-submit-hint">
              创建 → 基线快照 → 临时 worktree → 受限补丁 → 真实门禁 → 待审批。失败不会自动应用，可重试或放弃。
            </p>
          </section>

          <section class="card ew-card ew-list" aria-label="提案记录">
            <div class="ew-card-head">
              <div>
                <div class="ew-kicker">提案记录</div>
                <h2>隔离审计队列</h2>
              </div>
              <button class="btn ghost ew-refresh" type="button" :disabled="busy || loading" title="刷新提案列表" @click="loadInitial">
                <RefreshCw :size="14" />
              </button>
            </div>
            <div class="ew-filters" role="tablist" aria-label="按状态筛选提案">
              <button
                v-for="f in FILTERS" :key="f.value" type="button" class="ew-filter"
                :class="{ active: listFilter === f.value }" role="tab"
                :aria-selected="listFilter === f.value" :disabled="busy"
                @click="listFilter = f.value"
              >
                {{ f.label }} <span>{{ filterCount(f.value) }}</span>
              </button>
            </div>
            <p v-if="!proposals.length" class="ew-empty-inline">
              还没有提案。在左侧选一个示例或写一句需求，点「创建并运行提案」开始。
            </p>
            <p v-else-if="!filteredProposals.length" class="ew-empty-inline">该状态下暂无提案。</p>
            <div v-else class="ew-proposal-list">
              <button
                v-for="p in filteredProposals" :key="p.id" type="button" class="ew-proposal-item"
                :class="{ selected: p.id === selectedId }" :disabled="busy"
                :aria-current="p.id === selectedId ? 'true' : undefined"
                data-testid="ew-proposal-item" @click="selectProposal(p.id)"
              >
                <div class="ew-proposal-top">
                  <span class="ew-status" :class="statusTone(p.status)" data-testid="ew-item-status">{{ statusLabel(p.status) }}</span>
                  <code>{{ p.id }}</code>
                  <span class="ew-item-rev">r{{ p.revision }}</span>
                </div>
                <strong class="ew-proposal-title">{{ p.title }}</strong>
                <div class="ew-proposal-meta">
                  <span>{{ p.task_label }}</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ p.runner_mode === "demo" ? "离线演示" : "助手模型" }}</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ shortTime(p.updated_at) }}</span>
                </div>
              </button>
            </div>
            <p class="ew-footnote">
              提案、补丁与门禁证据仅存本地文件目录；不写入小说库 / 真实数据库。
            </p>
          </section>
        </aside>

        <section v-if="detail" class="card ew-card ew-detail" data-testid="ew-detail">
          <div class="ew-detail-head">
            <div class="ew-detail-title">
              <div class="ew-kicker">{{ detail.task_label }} · 提案 {{ detail.id }}</div>
              <h2>{{ detail.title }}</h2>
              <div class="ew-badges">
                <span class="ew-status big" :class="statusTone(detail.status)" data-testid="ew-status">{{ statusLabel(detail.status) }}</span>
                <span class="ew-pill">r{{ detail.revision }}</span>
                <span class="ew-pill">{{ detail.runner_mode === "demo" ? "离线演示执行器" : "助手模型执行器" }}</span>
                <span v-if="detail.gate" class="ew-pill" :class="detail.gate.ok ? 'ok' : 'bad'" data-testid="ew-gate-pill">
                  门禁{{ gateLabel(detail.gate.ok) }}
                </span>
              </div>
            </div>
            <div class="ew-detail-actions">
              <button
                v-if="detail.can_run" class="btn primary" type="button" :disabled="busy"
                data-testid="ew-run" @click="runProposal(detail.id, detail.revision)"
              >
                <Play :size="14" />{{ detail.status === "failed" ? "重新运行" : "运行提案" }}
              </button>
              <button
                v-if="detail.can_approve" class="btn primary" type="button" :disabled="busy"
                data-testid="ew-approve" @click="askDecision('approve')"
              >
                <CircleCheck :size="15" /> 批准并应用
              </button>
              <button
                v-if="detail.can_reject" class="btn ew-danger-btn" type="button" :disabled="busy"
                data-testid="ew-reject" @click="askDecision('reject')"
              >
                拒绝
              </button>
              <button
                v-if="detail.can_abandon" class="btn ghost" type="button" :disabled="busy"
                data-testid="ew-abandon" @click="askDecision('abandon')"
              >
                放弃
              </button>
              <button class="btn ghost" type="button" :disabled="busy || detailLoading" title="刷新当前提案" @click="refreshDetail">
                <RefreshCw :size="14" :class="{ 'ew-spin': detailLoading }" />
              </button>
            </div>
          </div>

          <div v-if="detail.status === 'pending_review'" class="ew-callout pending" data-testid="ew-pending-callout">
            <LockKeyhole :size="15" />
            <span>待人工审批：门禁通过，但<strong>批准前基地工作区保持原样</strong>。请审阅下面的变更、diff 与门禁输出后再决定。</span>
          </div>
          <div v-if="detail.status === 'approved'" class="ew-callout ok">
            <CircleCheck :size="15" />
            <span>已批准并应用：补丁已通过 <code>git apply</code> 写入基地工作树；<strong>未暂存、未 commit、未 push</strong>，仍需你自行审阅与提交。</span>
          </div>
          <div v-if="detail.status === 'rejected'" class="ew-callout bad">
            <CircleAlert :size="15" />
            <span>已拒绝：主工作区未改动。拒绝理由：{{ detail.reject_reason || "—" }}</span>
          </div>
          <div v-if="detail.status === 'abandoned'" class="ew-callout muted">
            <X :size="15" />
            <span>已放弃：该提案不会再运行，主工作区未改动。</span>
          </div>
          <div v-if="detail.error" class="ew-alert bad" role="alert" data-testid="ew-detail-error">
            <CircleAlert :size="16" /><span>{{ detail.error }}</span>
          </div>

          <div v-if="decision" class="ew-confirm" :class="decision" data-testid="ew-decision-panel">
            <div class="ew-confirm-copy">
              <strong v-if="decision === 'approve'">确认批准并应用这个提案？</strong>
              <strong v-else-if="decision === 'reject'">确认拒绝这个提案？</strong>
              <strong v-else>确认放弃这个提案？</strong>
              <p v-if="decision === 'approve'">
                将按已有门禁结果把该补丁 <code>git apply</code> 到基地工作树；应用前再次逐文件校验基线哈希，若文件已变化会拒绝并保持待审批。
                不暂存、不 commit、不 push。批准不代表你已审阅完成——请确认上面的 diff 与门禁输出。
              </p>
              <p v-else-if="decision === 'reject'">拒绝不改动基地工作区；理由会记录在提案审计里，便于之后重新提案。</p>
              <p v-else>放弃后提案进入终态，不再可运行或批准；不触碰基地工作区。</p>
            </div>
            <label v-if="decision !== 'abandon'" class="ew-decision-label" for="ew-decision-note">
              {{ decision === "approve" ? "批准备注（可选，最多 400 字）" : "拒绝理由（必填，2–500 字）" }}
            </label>
            <textarea
              v-if="decision !== 'abandon'" id="ew-decision-note" v-model="decisionNote"
              rows="2" :maxlength="decision === 'approve' ? 400 : 500" :disabled="!!deciding"
              :placeholder="decision === 'approve' ? '例如：已核对 diff 与门禁结果，同意应用。' : '例如：测试覆盖不足 / 改动范围需要缩小，请重新提案。'"
              data-testid="ew-decision-note"
            ></textarea>
            <div v-if="decisionError" class="ew-alert bad compact" role="alert" data-testid="ew-decision-error">
              <CircleAlert :size="15" /><span>{{ decisionError }}</span>
            </div>
            <div class="ew-confirm-actions">
              <button
                class="btn primary" type="button" :disabled="!!deciding"
                :data-testid="`ew-confirm-${decision}`" @click="confirmDecision"
              >
                <LoaderCircle v-if="deciding" :size="14" class="ew-spin" />
                {{ deciding ? "处理中…" : decision === "approve" ? "确认批准并应用" : decision === "reject" ? "确认拒绝" : "确认放弃" }}
              </button>
              <button class="btn ghost" type="button" :disabled="!!deciding" data-testid="ew-cancel-decision" @click="cancelDecision">取消</button>
            </div>
          </div>

          <div class="ew-detail-body">
            <section class="ew-block">
              <h3>需求与执行器</h3>
              <p class="ew-request-text">{{ detail.request }}</p>
              <dl class="ew-facts">
                <div><dt>提案编号</dt><dd><code>{{ detail.id }}</code></dd></div>
                <div><dt>执行器</dt><dd>{{ detail.runner_label }}</dd></div>
                <div><dt>运行次数</dt><dd>{{ detail.run_count }} 次</dd></div>
                <div><dt>基线 HEAD</dt><dd><code>{{ shortHash(detail.base_head) }}</code></dd></div>
                <div><dt>基线快照</dt><dd><code>{{ shortHash(detail.base_commit) }}</code></dd></div>
                <div><dt>更新时间</dt><dd>{{ shortTime(detail.updated_at) }}</dd></div>
                <div v-if="detail.target_file"><dt>目标源文件</dt><dd><code>{{ detail.target_file }}</code></dd></div>
                <div v-if="detail.runner_info?.touched_files?.length"><dt>执行器写入</dt><dd><code>{{ detail.runner_info.touched_files.join(" · ") }}</code></dd></div>
              </dl>
              <div v-if="detail.summary" class="ew-summary">
                <strong>补丁摘要</strong><p>{{ detail.summary }}</p>
              </div>
              <ul v-if="detail.notes?.length" class="ew-notes">
                <li v-for="(n, i) in detail.notes" :key="i">{{ n }}</li>
              </ul>
            </section>

            <section class="ew-block">
              <div class="ew-block-head">
                <h3>变更文件</h3>
                <span class="ew-pill">{{ detail.changed_files?.length || 0 }} 个</span>
              </div>
              <p v-if="!detail.changed_files?.length" class="ew-empty-inline">尚无补丁。运行提案后这里会列出白名单内的修改文件与新增定向测试。</p>
              <ul v-else class="ew-file-list">
                <li v-for="f in detail.changed_files" :key="f.path">
                  <span class="ew-file-status" :class="f.status === 'A' ? 'add' : 'mod'">{{ f.status === "A" ? "新增" : "修改" }}</span>
                  <code>{{ f.path }}</code>
                </li>
              </ul>
              <p v-if="detail.changed_files?.length" class="ew-hint">
                白名单限制：只改允许的源文件并新增定向测试；不能改已有测试、真实数据库、models.py / db.py、认证/密钥、CI 或依赖清单。
              </p>
            </section>

            <section class="ew-block">
              <div class="ew-block-head">
                <h3>门禁结果</h3>
                <span v-if="detail.gate" class="ew-gate-badge" :class="detail.gate.ok ? 'ok' : 'bad'" data-testid="ew-gate">
                  <component :is="detail.gate.ok ? CircleCheck : CircleAlert" :size="15" aria-hidden="true" />
                  {{ gateLabel(detail.gate.ok) }} · {{ detail.gate.duration_ms ?? "—" }} ms
                </span>
              </div>
              <p v-if="!detail.gate" class="ew-empty-inline">
                {{ detail.status === "draft" ? "尚未运行门禁。运行提案后由真实命令决定是否进入待审批。" : "没有可展示的门禁结果。" }}
              </p>
              <template v-else>
                <div v-for="c in detail.gate.checks" :key="c.name" class="ew-check" :class="c.ok ? 'ok' : 'bad'" data-testid="ew-check">
                  <span class="ew-check-mark" aria-hidden="true">
                    <component :is="c.ok ? CircleCheck : CircleAlert" :size="16" />
                  </span>
                  <div class="ew-check-body">
                    <div class="ew-check-title">
                      <strong>{{ c.name }}</strong>
                      <span class="ew-check-state">{{ c.ok ? "通过" : "失败" }}</span>
                      <span v-if="c.duration_ms != null" class="ew-check-ms">{{ c.duration_ms }} ms</span>
                    </div>
                    <p v-if="c.summary" class="ew-check-summary">{{ c.summary }}</p>
                    <code v-if="c.command" class="ew-command">{{ c.command }}</code>
                    <details v-if="c.tail" class="ew-tail">
                      <summary>查看命令输出（尾部）</summary>
                      <pre>{{ c.tail }}</pre>
                    </details>
                  </div>
                </div>
                <p class="ew-hint">
                  门禁由真实命令退出码决定，不采信执行器或模型自报结果；失败时提案不能批准。
                  <template v-if="detail.gate.executed_tests?.length">本次实际执行：<code>{{ detail.gate.executed_tests.join("、") }}</code>。</template>
                </p>
              </template>
            </section>

            <section class="ew-block">
              <div class="ew-block-head">
                <h3>补丁 diff（审阅重点）</h3>
                <span v-if="detail.diff" class="ew-pill">仅白名单文件 + 定向测试</span>
              </div>
              <p v-if="!detail.diff" class="ew-empty-inline">还没有 diff。运行提案后展示将要（或在批准后实际）应用的补丁。</p>
              <pre v-else class="ew-diff" data-testid="ew-diff">{{ detail.diff }}</pre>
            </section>

            <section v-if="detail.approved_at || detail.rejected_at || detail.abandoned_at" class="ew-block">
              <h3>审计记录</h3>
              <dl class="ew-facts">
                <div v-if="detail.approved_at"><dt>批准时间</dt><dd>{{ shortTime(detail.approved_at) }} · {{ detail.approved_at }}</dd></div>
                <div v-if="detail.approval_note"><dt>批准备注</dt><dd>{{ detail.approval_note }}</dd></div>
                <div v-if="detail.applied_files?.length"><dt>已应用文件</dt><dd><code>{{ detail.applied_files.join(" · ") }}</code></dd></div>
                <div v-if="detail.rejected_at"><dt>拒绝时间</dt><dd>{{ shortTime(detail.rejected_at) }} · {{ detail.rejected_at }}</dd></div>
                <div v-if="detail.reject_reason"><dt>拒绝理由</dt><dd>{{ detail.reject_reason }}</dd></div>
                <div v-if="detail.abandoned_at"><dt>放弃时间</dt><dd>{{ shortTime(detail.abandoned_at) }} · {{ detail.abandoned_at }}</dd></div>
              </dl>
            </section>
          </div>
        </section>

        <section v-else class="card ew-card ew-empty-detail">
          <span class="ew-mark" aria-hidden="true"><FlaskConical :size="20" /></span>
          <h2>还没有选中的提案</h2>
          <p>在左侧选一个示例，或写清要补的原语 / 要修的模式 UI / 要加的状态类型，然后「创建并运行提案」。</p>
          <p class="ew-hint">当前环境未配置真实助手模型时，可先用「补 sqrt 原语」示例走通：<strong>隔离 worktree → 真实 pytest 门禁 → 待审批 → 批准并应用</strong>。</p>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.ew-page {
  --ew-accent: #166953;
  --ew-amber: #9a5b13;
  --ew-red: #a13030;
  min-width: 0;
}
.ew-hero {
  display: flex; align-items: flex-end; justify-content: space-between; gap: 20px;
  margin-bottom: 12px;
}
.ew-hero-copy { min-width: 0; }
.ew-eyebrow {
  display: inline-flex; align-items: center; gap: 7px;
  color: var(--accent-ink); font-size: var(--fs-2xs); font-weight: 700;
  line-height: 1.4; letter-spacing: .13em; text-transform: uppercase;
}
.ew-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.ew-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 3px; }
.ew-mark {
  display: inline-grid; place-items: center; width: 34px; height: 34px; flex: none;
  border: 1px solid var(--accent-line); border-radius: 10px;
  background: var(--accent-soft); color: var(--accent-ink);
}
.ew-hero h1 {
  margin: 0; color: var(--fg); font-family: var(--font-display);
  font-size: var(--fs-5xl); font-weight: 600; line-height: 1.15; letter-spacing: -.02em;
}
.ew-schema {
  padding: 3px 9px; border: 1px solid var(--border); border-radius: var(--radius-full);
  background: var(--bg-elev); color: var(--fg-muted);
  font-family: var(--font-mono); font-size: 10px; line-height: 1.6;
}
.ew-lead { max-width: 90ch; margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.68; }
.ew-safety-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.ew-safety-chips span {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 3px 8px; border: 1px solid var(--border); border-radius: var(--radius-full);
  background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.6;
}
.ew-hero-side { display: flex; flex: none; flex-wrap: wrap; gap: 8px; padding-bottom: 2px; }
.ew-hero-side .btn { white-space: nowrap; }

.ew-basebar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 16px;
  margin-bottom: 10px; padding: 8px 12px;
  border: 1px solid var(--border); border-radius: var(--radius-md, 10px);
  background: var(--bg-elev); color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6;
}
.ew-basebar span:first-child { display: inline-flex; align-items: center; gap: 6px; color: var(--fg); }
.ew-rules { display: flex; align-items: flex-start; gap: 6px; margin: -2px 0 10px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.ew-rules svg { flex: none; margin-top: 2px; color: var(--accent-ink); }
.ew-basebar code, .ew-facts code, .ew-command, .ew-proposal-item code { font-family: var(--font-mono); font-size: 11px; }

.ew-layout { display: grid; grid-template-columns: minmax(300px, 360px) minmax(0, 1fr); gap: 14px; align-items: start; }
.ew-left { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.ew-card { padding: 16px; min-width: 0; border-radius: var(--radius-md, 12px); }
.ew-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.ew-card-head h2, .ew-detail-head h2 { margin: 2px 0 0; color: var(--fg); font-family: var(--font-display); font-weight: 600; line-height: 1.3; }
.ew-card-head h2 { font-size: var(--fs-xl); }
.ew-kicker { color: var(--accent-ink); font-size: var(--fs-2xs); font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }
.ew-pill {
  display: inline-flex; align-items: center; padding: 2px 8px; white-space: nowrap;
  border: 1px solid var(--border); border-radius: var(--radius-full);
  background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; line-height: 1.7;
}
.ew-pill.ok { border-color: color-mix(in srgb, var(--ew-accent) 35%, var(--border)); color: var(--ew-accent); background: color-mix(in srgb, var(--ew-accent) 8%, transparent); }
.ew-pill.bad { border-color: color-mix(in srgb, var(--ew-red) 35%, var(--border)); color: var(--ew-red); background: color-mix(in srgb, var(--ew-red) 8%, transparent); }
.ew-hint { margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ew-footnote { margin: 10px 0 0; color: var(--fg-faint); font-size: 11px; line-height: 1.6; }

.ew-field { display: flex; flex-direction: column; gap: 4px; margin-top: 11px; }
.ew-field label, .ew-label { color: var(--fg); font-size: var(--fs-xs); font-weight: 700; }
.ew-label-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ew-counter { color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; }
.ew-field input, .ew-field select, .ew-field textarea, .ew-confirm textarea {
  width: 100%; box-sizing: border-box; padding: 8px 10px;
  border: 1px solid var(--border); border-radius: 9px;
  background: var(--bg-elev); color: var(--fg); font: inherit; font-size: var(--fs-sm); line-height: 1.55;
}
.ew-field textarea { resize: vertical; min-height: 86px; }
.ew-field input:focus, .ew-field select:focus, .ew-field textarea:focus, .ew-confirm textarea:focus {
  outline: 2px solid color-mix(in srgb, var(--accent) 45%, transparent); outline-offset: 1px;
}
.ew-field input:disabled, .ew-field select:disabled, .ew-field textarea:disabled { opacity: .65; }
.ew-field-hint { margin: 1px 0 0; color: var(--fg-muted); font-size: 11px; line-height: 1.6; }
.ew-gate-tag { display: inline-block; margin-left: 4px; padding: 0 6px; border: 1px solid var(--border); border-radius: var(--radius-full); color: var(--fg-muted); font-size: 10px; }
.ew-runner-grid { display: grid; grid-template-columns: 1fr; gap: 6px; }
.ew-runner-opt {
  display: flex; flex-direction: column; align-items: flex-start; gap: 2px; width: 100%;
  padding: 8px 10px; text-align: left; cursor: pointer;
  border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); color: var(--fg);
}
.ew-runner-opt strong { font-size: var(--fs-xs); }
.ew-runner-opt small { color: var(--fg-muted); font-size: 11px; line-height: 1.55; }
.ew-runner-opt.active { border-color: var(--accent); background: var(--accent-soft); box-shadow: inset 0 0 0 1px var(--accent); }
.ew-runner-opt:disabled { cursor: not-allowed; opacity: .65; }
.ew-examples { margin-top: 12px; }
.ew-example-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 5px; }
.ew-example {
  display: inline-flex; flex-direction: column; align-items: flex-start; gap: 1px;
  padding: 5px 9px; text-align: left; cursor: pointer;
  border: 1px dashed var(--border); border-radius: 8px; background: transparent; color: var(--fg);
}
.ew-example strong { font-size: 11px; }
.ew-example small { color: var(--fg-faint); font-size: 10px; }
.ew-example:hover:not(:disabled) { border-color: var(--accent); background: var(--accent-soft); }
.ew-example:disabled { opacity: .55; cursor: not-allowed; }
.ew-submit { width: 100%; justify-content: center; margin-top: 13px; }
.ew-submit-hint { margin-top: 6px; }

.ew-alert {
  display: flex; align-items: flex-start; gap: 8px; margin-bottom: 10px; padding: 9px 12px;
  border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev);
  color: var(--fg); font-size: var(--fs-xs); line-height: 1.65;
}
.ew-alert > svg { flex: none; margin-top: 2px; }
.ew-alert > span { flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; }
.ew-alert.ok { border-color: color-mix(in srgb, var(--ew-accent) 35%, var(--border)); background: color-mix(in srgb, var(--ew-accent) 8%, var(--bg-elev)); color: var(--ew-accent); }
.ew-alert.bad { border-color: color-mix(in srgb, var(--ew-red) 38%, var(--border)); background: color-mix(in srgb, var(--ew-red) 7%, var(--bg-elev)); color: var(--ew-red); }
.ew-alert.warn { border-color: color-mix(in srgb, var(--ew-amber) 38%, var(--border)); background: color-mix(in srgb, var(--ew-amber) 7%, var(--bg-elev)); color: var(--ew-amber); }
.ew-alert.info { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.ew-alert.compact { margin: 6px 0 0; padding: 6px 9px; }
.ew-x { margin-left: auto; display: inline-grid; place-items: center; padding: 2px; border: 0; background: transparent; color: inherit; cursor: pointer; opacity: .75; }
.ew-progress { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; padding: 8px 12px; border: 1px dashed var(--accent-line); border-radius: 10px; background: var(--accent-soft); color: var(--accent-ink); font-size: var(--fs-xs); line-height: 1.6; }
.ew-loading { display: flex; align-items: center; gap: 8px; padding: 28px 8px; color: var(--fg-muted); font-size: var(--fs-sm); }
@keyframes ew-rot { to { transform: rotate(360deg); } }
.ew-spin { animation: ew-rot 1.1s linear infinite; }

.ew-list { min-height: 140px; }
.ew-refresh { padding: 4px 7px !important; }
.ew-filters { display: flex; flex-wrap: wrap; gap: 5px; margin: 4px 0 9px; }
.ew-filter {
  display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; cursor: pointer;
  border: 1px solid var(--border); border-radius: var(--radius-full); background: transparent;
  color: var(--fg-muted); font-size: 11px; line-height: 1.6;
}
.ew-filter span { font-family: var(--font-mono); font-size: 10px; opacity: .8; }
.ew-filter.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-ink); font-weight: 700; }
.ew-filter:disabled { cursor: not-allowed; opacity: .6; }
.ew-proposal-list { display: flex; flex-direction: column; gap: 7px; max-height: 540px; overflow-y: auto; padding-right: 2px; }
.ew-proposal-item {
  display: flex; flex-direction: column; align-items: stretch; gap: 4px; width: 100%;
  padding: 9px 10px; text-align: left; cursor: pointer;
  border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg);
}
.ew-proposal-item:hover:not(:disabled) { border-color: var(--accent-line); }
.ew-proposal-item.selected { border-color: var(--accent); background: var(--accent-soft); box-shadow: inset 3px 0 0 var(--accent); }
.ew-proposal-item:disabled { cursor: not-allowed; opacity: .7; }
.ew-proposal-top { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; font-size: 10px; color: var(--fg-muted); }
.ew-proposal-top code { color: var(--fg-faint); }
.ew-item-rev { margin-left: auto; font-family: var(--font-mono); }
.ew-proposal-title { color: var(--fg); font-size: var(--fs-sm); font-weight: 650; line-height: 1.45; overflow-wrap: anywhere; }
.ew-proposal-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; color: var(--fg-muted); font-size: 11px; line-height: 1.5; }

.ew-status {
  display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px;
  border: 1px solid var(--border); border-radius: var(--radius-full);
  background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; font-weight: 700; line-height: 1.7; white-space: nowrap;
}
.ew-status::before { content: ""; width: 5px; height: 5px; border-radius: 50%; background: currentColor; opacity: .8; }
.ew-status.big { padding: 2px 10px; font-size: 11px; }
.ew-status.pending { color: var(--ew-amber); border-color: color-mix(in srgb, var(--ew-amber) 42%, var(--border)); background: color-mix(in srgb, var(--ew-amber) 10%, var(--bg-elev)); }
.ew-status.ok { color: var(--ew-accent); border-color: color-mix(in srgb, var(--ew-accent) 42%, var(--border)); background: color-mix(in srgb, var(--ew-accent) 10%, var(--bg-elev)); }
.ew-status.bad { color: var(--ew-red); border-color: color-mix(in srgb, var(--ew-red) 42%, var(--border)); background: color-mix(in srgb, var(--ew-red) 9%, var(--bg-elev)); }
.ew-status.running { color: var(--accent-ink); border-color: var(--accent-line); background: var(--accent-soft); }
.ew-status.muted { opacity: .72; }

.ew-detail { display: flex; flex-direction: column; gap: 12px; min-height: 220px; }
.ew-detail-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.ew-detail-title { min-width: 0; flex: 1 1 260px; }
.ew-detail-head h2 { margin: 3px 0 6px; font-size: var(--fs-2xl); overflow-wrap: anywhere; }
.ew-badges { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.ew-detail-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: flex-end; }
.ew-detail-actions .btn { white-space: nowrap; }
.ew-danger-btn { color: var(--ew-red) !important; border-color: color-mix(in srgb, var(--ew-red) 35%, var(--border)) !important; }
.ew-callout { display: flex; align-items: flex-start; gap: 7px; padding: 8px 11px; border: 1px solid var(--border); border-radius: 10px; font-size: var(--fs-xs); line-height: 1.65; }
.ew-callout > svg { flex: none; margin-top: 2px; }
.ew-callout.pending { border-color: color-mix(in srgb, var(--ew-amber) 38%, var(--border)); background: color-mix(in srgb, var(--ew-amber) 8%, var(--bg-elev)); color: var(--fg); }
.ew-callout.ok { border-color: color-mix(in srgb, var(--ew-accent) 36%, var(--border)); background: color-mix(in srgb, var(--ew-accent) 8%, var(--bg-elev)); color: var(--fg); }
.ew-callout.bad { border-color: color-mix(in srgb, var(--ew-red) 36%, var(--border)); background: color-mix(in srgb, var(--ew-red) 7%, var(--bg-elev)); color: var(--fg); }
.ew-callout.muted { color: var(--fg-muted); background: var(--bg-elev); }
.ew-confirm { padding: 12px; border: 1px solid var(--accent-line); border-radius: 11px; background: var(--bg-elev); }
.ew-confirm.reject { border-color: color-mix(in srgb, var(--ew-red) 38%, var(--border)); }
.ew-confirm-copy strong { font-size: var(--fs-sm); color: var(--fg); }
.ew-confirm-copy p { margin: 4px 0 8px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ew-confirm-copy code { font-family: var(--font-mono); font-size: 11px; }
.ew-decision-label { display: block; margin: 4px 0; color: var(--fg); font-size: var(--fs-xs); font-weight: 700; }
.ew-confirm-actions { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 8px; }
.ew-detail-body { display: flex; flex-direction: column; gap: 12px; }
.ew-block { padding-top: 11px; border-top: 1px solid var(--border); min-width: 0; }
.ew-block h3 { margin: 0 0 6px; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-md); font-weight: 600; }
.ew-block-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
.ew-block-head h3 { margin: 0; }
.ew-request-text { margin: 0 0 8px; padding: 8px 10px; border-left: 3px solid var(--accent-line); border-radius: 0 8px 8px 0; background: var(--bg-elev); color: var(--fg); font-size: var(--fs-sm); line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.ew-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 6px 12px; margin: 6px 0; }
.ew-facts > div { min-width: 0; }
.ew-facts dt { color: var(--fg-faint); font-size: 10px; line-height: 1.6; letter-spacing: .04em; }
.ew-facts dd { margin: 0; color: var(--fg); font-size: var(--fs-xs); line-height: 1.6; overflow-wrap: anywhere; }
.ew-summary { margin-top: 8px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); }
.ew-summary strong { display: block; color: var(--fg-muted); font-size: 10px; letter-spacing: .05em; }
.ew-summary p { margin: 2px 0 0; color: var(--fg); font-size: var(--fs-xs); line-height: 1.65; }
.ew-notes { margin: 7px 0 0; padding-left: 17px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ew-file-list { list-style: none; margin: 4px 0 0; padding: 0; display: flex; flex-direction: column; gap: 5px; }
.ew-file-list li { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; min-width: 0; }
.ew-file-list code { font-family: var(--font-mono); font-size: 11px; line-height: 1.6; color: var(--fg); overflow-wrap: anywhere; }
.ew-file-status { display: inline-flex; padding: 1px 6px; border-radius: 5px; font-size: 10px; font-weight: 700; line-height: 1.6; }
.ew-file-status.mod { background: color-mix(in srgb, var(--ew-amber) 14%, transparent); color: var(--ew-amber); }
.ew-file-status.add { background: color-mix(in srgb, var(--ew-accent) 14%, transparent); color: var(--ew-accent); }
.ew-gate-badge { display: inline-flex; align-items: center; gap: 5px; padding: 2px 9px; border-radius: var(--radius-full); font-size: 11px; font-weight: 700; }
.ew-gate-badge.ok { color: var(--ew-accent); background: color-mix(in srgb, var(--ew-accent) 12%, transparent); }
.ew-gate-badge.bad { color: var(--ew-red); background: color-mix(in srgb, var(--ew-red) 11%, transparent); }
.ew-check { display: flex; align-items: flex-start; gap: 8px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); }
.ew-check + .ew-check { margin-top: 6px; }
.ew-check.ok { border-color: color-mix(in srgb, var(--ew-accent) 28%, var(--border)); }
.ew-check.bad { border-color: color-mix(in srgb, var(--ew-red) 34%, var(--border)); }
.ew-check-mark { flex: none; margin-top: 1px; color: var(--ew-red); }
.ew-check.ok .ew-check-mark { color: var(--ew-accent); }
.ew-check-body { min-width: 0; flex: 1 1 auto; }
.ew-check-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 7px; }
.ew-check-title strong { font-family: var(--font-mono); font-size: 11px; color: var(--fg); }
.ew-check-state { font-size: 11px; font-weight: 700; color: var(--ew-red); }
.ew-check.ok .ew-check-state { color: var(--ew-accent); }
.ew-check-ms { color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; }
.ew-check-summary { margin: 3px 0 0; color: var(--fg); font-size: var(--fs-xs); line-height: 1.6; overflow-wrap: anywhere; }
.ew-command { display: block; margin-top: 5px; color: var(--fg-muted); font-size: 10px !important; line-height: 1.6; overflow-wrap: anywhere; }
.ew-tail { margin-top: 6px; }
.ew-tail summary { cursor: pointer; color: var(--accent-ink); font-size: 11px; }
.ew-tail pre { max-height: 240px; overflow: auto; margin: 5px 0 0; padding: 8px; border-radius: 7px; background: var(--bg); color: var(--fg-muted); font-family: var(--font-mono); font-size: 10.5px; line-height: 1.55; white-space: pre-wrap; overflow-wrap: anywhere; }
.ew-diff { max-height: 460px; overflow: auto; margin: 0; padding: 11px 12px; border: 1px solid var(--border); border-radius: 10px; background: #10201d; color: #dcebe6; font-family: var(--font-mono); font-size: 11.5px; line-height: 1.6; white-space: pre; tab-size: 2; }
.ew-empty-inline { margin: 4px 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ew-empty-detail { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; padding: 28px 22px; min-height: 220px; }
.ew-empty-detail h2 { margin: 4px 0 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; }
.ew-empty-detail p { margin: 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.7; max-width: 68ch; }

@media (max-width: 1080px) {
  .ew-layout { grid-template-columns: minmax(280px, 320px) minmax(0, 1fr); }
}
@media (max-width: 900px) {
  .ew-hero { align-items: flex-start; flex-direction: column; gap: 9px; }
  .ew-hero h1 { font-size: var(--fs-4xl); }
  .ew-hero-side { width: 100%; }
  .ew-hero-side .btn { flex: 1 1 auto; justify-content: center; }
  .ew-layout { grid-template-columns: minmax(0, 1fr); }
  .ew-proposal-list { max-height: 300px; }
}
@media (max-width: 560px) {
  .ew-card { padding: 13px; }
  .ew-detail-head h2 { font-size: var(--fs-xl); }
  .ew-detail-actions { justify-content: flex-start; }
  .ew-diff { font-size: 10.5px; max-height: 360px; }
  .ew-safety-chips span { font-size: 10px; }
}
</style>
