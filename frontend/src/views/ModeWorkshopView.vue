<script setup lang="ts">
/**
 * 模式工坊：自然语言 → Agent 生成/修改 ModePack → 校验 + 自动模拟 → 预览 → 启用。
 *
 * 诚实标注生成来源（真实模型 / 离线示范模板 / 内置示范）；
 * 不伪造校验或模拟结果：页面上的 OK/失败、异常、尝试次数全部来自后端。
 * 启用的模式包出现在文游入口「自定义模式」，与旧 5 个写死的模式完全隔离。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import {
  ArrowLeft, Check, CircleAlert, CircleCheck, Copy,
  FlaskConical, History, Play, RefreshCw, Sparkles,
} from "@lucide/vue";
import { api, ApiError } from "@/api/client";
import type {
  GenerateModePackBody, ModePackAuthoringResponse, ModePackAuthorAttempt,
  ModePackDerived, ModePackExportEnvelope, ModePackGenerateResponse,
  ModePackGroup, ModePackImportResponse, ModePackPermissions, ModePackRecord,
  ModePackSimulation, ModePackValidation,
} from "@/api/modePacks";
import ProjectNav from "@/components/ProjectNav.vue";
import { errorText } from "@/utils/errors";

const route = useRoute();
const pid = Number(route.params.id);

type DetailTab = "preview" | "simulation" | "build";

interface FailureView {
  message: string;
  authoring: ModePackAuthoringResponse | null;
  validation: ModePackValidation | null;
  simulation: ModePackSimulation | null;
}

interface ExamplePrompt {
  label: string;
  text: string;
}

const EXAMPLES: ExamplePrompt[] = [
  {
    label: "修仙宗门模拟器",
    text: "做一个修仙宗门模拟器：要有灵根、根骨、悟性、寿元、丹毒、心魔、宗门贡献和天劫飞升。每一年选一个行动，有突破、炼丹、历练、宗门任务和休整，六十年内争取飞升或开宗立派。",
  },
  {
    label: "加入魔道值",
    text: "在现有修仙模式上增加魔道值，魔道值过高会堕入魔道；历练和冲关失败会积累魔道值。",
  },
  {
    label: "天劫与休整取舍",
    text: "做一个以渡劫为终点的修仙养成：多属性按组显示，闭关会累积疲惫和心魔，休整能恢复但拖慢进度，让玩家在突破和保命之间取舍。",
  },
];

const SOURCE_LABELS: Record<string, string> = {
  llm: "真实模型生成",
  local_template: "离线示范模板（未调用真实模型）",
  local_fallback: "模型不可用 · 已回退离线模板",
  builtin: "内置示范模式包",
  import: "导入的规则包",
  none: "—",
};

const PHASE_LABELS: Record<string, string> = {
  parse: "解析 JSON",
  validate: "规则校验",
  simulate: "自动模拟",
  complete: "完成",
  local_template: "离线模板",
  import: "导入校验",
};

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿 · 待启用",
  enabled: "已启用",
  disabled: "已停用",
};

const TABS: { key: DetailTab; label: string }[] = [
  { key: "preview", label: "规则预览" },
  { key: "simulation", label: "自动模拟" },
  { key: "build", label: "生成与校验记录" },
];

const packs = ref<ModePackRecord[]>([]);
const demoId = ref("");
const selectedId = ref("");
const loading = ref(true);
const loadError = ref("");
const detailTab = ref<DetailTab>("preview");

const prompt = ref("");
const generating = ref(false);
const generateMode = ref<"new" | "edit" | "">("");
const enabling = ref(false);
const disabling = ref(false);
const simulating = ref(false);
const refreshing = ref(false);
const importing = ref(false);
const exporting = ref(false);
const importInput = ref<HTMLInputElement | null>(null);
const IMPORT_LIMIT_BYTES = 96 * 1024;

const notice = ref<{ kind: "ok" | "warn" | "err"; text: string } | null>(null);
const actionError = ref("");
const failure = ref<FailureView | null>(null);

const selected = computed<ModePackRecord | null>(() => {
  if (selectedId.value) {
    const found = packs.value.find(p => p.id === selectedId.value);
    if (found) return found;
  }
  return packs.value.find(p => p.id === demoId.value) ?? packs.value[0] ?? null;
});

const selectedPack = computed(() => selected.value?.pack ?? null);
const activeSimulation = computed<ModePackSimulation | null>(() => selected.value?.simulation ?? null);
const activeValidation = computed<ModePackValidation | null>(() => selected.value?.validation ?? null);
const attempts = computed<ModePackAuthorAttempt[]>(() => selected.value?.generation?.attempts ?? []);
const packStyle = computed<Record<string, string>>(() => ({
  "--mw-accent": selectedPack.value?.accent || "#166953",
}));
const permissions = computed<ModePackPermissions>(() => selectedPack.value?.permissions ?? {
  custom_panels: false, rule_hooks: false, scripts: false, network: false, filesystem: false,
});
const hookDefs = computed(() => selectedPack.value?.hooks ?? []);
const previewPanels = computed(() => {
  const pack = selectedPack.value;
  if (!pack) return [];
  return (pack.panels ?? []).map(panel => ({
    ...panel,
    items: panel.metrics.map(mid => {
      const attr = pack.attributes.find(a => a.id === mid);
      if (attr) {
        return {
          id: attr.id, label: attr.label, kind: "attribute" as const,
          text: initialValueText(attr.initial, attr.display, attr.unit, attr.labels),
          bar: initialRatio(attr.initial, attr.min, attr.max, attr.display),
          formula: "",
        };
      }
      const derived = pack.derived.find(d => d.id === mid);
      return {
        id: mid, label: derived?.label ?? mid, kind: "derived" as const,
        text: "派生公式", bar: null, formula: derived?.formula ?? "（未找到派生定义）",
      };
    }),
  }));
});

const previewGroups = computed(() => {
  const pack = selectedPack.value;
  if (!pack) return [] as {
    group: ModePackGroup;
    base: { id: string; label: string; text: string; bar: number | null; description: string }[];
    derived: ModePackDerived[];
  }[];
  return pack.groups.map(group => ({
    group,
    base: pack.attributes
      .filter(a => a.group === group.id)
      .map(a => ({
        id: a.id,
        label: a.label,
        text: initialValueText(a.initial, a.display, a.unit, a.labels),
        bar: initialRatio(a.initial, a.min, a.max, a.display),
        description: a.description || "",
      })),
    derived: pack.derived.filter(d => d.group === group.id),
  }));
});
const previewStats = computed(() => {
  const pack = selectedPack.value;
  if (!pack) return null;
  return {
    baseCount: pack.attributes.length,
    derivedCount: pack.derived.length,
    totalCount: pack.attributes.length + pack.derived.length,
    groupCount: pack.groups.length,
    actionCount: pack.actions.length,
    endingCount: pack.endings.length,
    maxTurns: pack.turn.max_turns,
    turnLabel: pack.turn.label,
  };
});
const simulationEndingsMax = computed(() => {
  const endings = activeSimulation.value?.endings ?? [];
  return Math.max(1, ...endings.map(e => e.count));
});
const copiedId = ref("");
const copiedProjection = computed(() => copiedId.value === `pack:${selectedId.value}`);

function fmtNumber(value: number): string {
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  return Number.isInteger(num) ? String(num) : String(Math.round(num * 100) / 100);
}

function initialValueText(
  initial: number, display?: string, unit?: string,
  labels?: Record<string, string>,
): string {
  if (display === "badge") {
    const key = String(Math.round(Number(initial)));
    const label = labels?.[key] ?? labels?.[String(initial)];
    if (label) return label;
  }
  return `${fmtNumber(initial)}${unit ? ` ${unit}` : ""}`;
}

function initialRatio(
  initial: number, min?: number, max?: number | null, display?: string,
): number | null {
  if (display !== "bar" || max == null) return null;
  const low = min ?? 0;
  const span = Number(max) - low;
  if (!(span > 0)) return null;
  return Math.max(0, Math.min(1, (Number(initial) - low) / span));
}

function sourceLabel(source?: string | null): string {
  return SOURCE_LABELS[String(source ?? "none")] ?? String(source ?? "—");
}

function statusLabel(record: ModePackRecord): string {
  return STATUS_LABELS[record.status] ?? record.status;
}

function phaseLabel(phase?: string | null): string {
  return PHASE_LABELS[String(phase ?? "")] ?? String(phase ?? "—");
}

function setPrompt(example: ExamplePrompt): void {
  prompt.value = example.text;
  notice.value = null;
  actionError.value = "";
}

function selectPack(record: ModePackRecord): void {
  selectedId.value = record.id;
  detailTab.value = "preview";
  notice.value = null;
  actionError.value = "";
  failure.value = null;
}

function sortPacks(list: ModePackRecord[]): ModePackRecord[] {
  return [...list].sort((a, b) => {
    if (a.builtin !== b.builtin) return a.builtin ? -1 : 1;
    return String(b.updated_at ?? "").localeCompare(String(a.updated_at ?? ""));
  });
}

function upsert(record: ModePackRecord): void {
  const rest = packs.value.filter(p => p.id !== record.id);
  packs.value = sortPacks([...rest, record]);
  selectedId.value = record.id;
}

function extractDetail(err: unknown): Record<string, unknown> | null {
  if (err instanceof ApiError && err.detail && typeof err.detail === "object" && !Array.isArray(err.detail)) {
    return err.detail as Record<string, unknown>;
  }
  return null;
}

function recordFailure(err: unknown): void {
  const message = errorText(err);
  const detail = extractDetail(err);
  if (detail) {
    const authoringCandidate = (detail.authoring && typeof detail.authoring === "object")
      ? detail.authoring as ModePackAuthoringResponse
      : (detail.attempts || detail.error || detail.source ? detail as unknown as ModePackAuthoringResponse : null);
    const validation = (detail.validation && typeof detail.validation === "object")
      ? detail.validation as ModePackValidation : null;
    const simulation = (detail.simulation && typeof detail.simulation === "object")
      ? detail.simulation as ModePackSimulation : null;
    if (authoringCandidate || validation || simulation) {
      failure.value = { message, authoring: authoringCandidate, validation, simulation };
      actionError.value = "";
      return;
    }
  }
  failure.value = null;
  actionError.value = message;
}

async function loadPacks(keepSelection = true, manual = false): Promise<void> {
  if (manual) refreshing.value = true; else loading.value = true;
  loadError.value = "";
  try {
    const data = await api.modePacks();
    packs.value = sortPacks(data.packs ?? []);
    demoId.value = data.demo_pack_id || "";
    if (!keepSelection || !packs.value.some(p => p.id === selectedId.value)) {
      selectedId.value = packs.value.find(p => p.id === demoId.value)?.id ?? packs.value[0]?.id ?? "";
    }
  } catch (err) {
    loadError.value = errorText(err);
  } finally {
    loading.value = false;
    refreshing.value = false;
  }
}

async function generate(mode: "new" | "edit"): Promise<void> {
  if (generating.value) return;
  const text = prompt.value.trim();
  failure.value = null;
  actionError.value = "";
  notice.value = null;
  if (text.length < 2) {
    actionError.value = "请先用一句话描述你想要的玩法（至少 2 个字）。";
    return;
  }
  if (mode === "edit" && !selected.value) {
    actionError.value = "先在左侧选中要修改的模式包。";
    return;
  }
  generating.value = true;
  generateMode.value = mode;
  try {
    const body: GenerateModePackBody = { prompt: text, simulate_runs: 12, max_attempts: 3 };
    if (mode === "edit" && selected.value) {
      body.pack_id = selected.value.id;
      body.base_revision = selected.value.revision;
    }
    const res: ModePackGenerateResponse = await api.generateModePack(body);
    upsert(res.record);
    detailTab.value = "preview";
    const src = sourceLabel(res.record.generation?.source);
    const attemptsCount = res.authoring?.attempts?.length ?? res.record.generation?.attempts?.length ?? 0;
    const repaired = attemptsCount > 1;
    let msg = "";
    if (res.forked) {
      msg = `已在内置示范的副本「${res.record.pack.name}」上完成修改（r${res.record.revision} 草稿）；内置原包保持不变。`;
    } else if (res.edited) {
      msg = `已生成 r${res.record.revision} 草稿；启用前旧版本规则不变。`;
    } else {
      msg = `已生成新草稿「${res.record.pack.name}」（r${res.record.revision}）。`;
    }
    msg += ` 来源：${src}${repaired ? ` · 共 ${attemptsCount} 次尝试，已自动修复` : ""}。`;
    notice.value = { kind: "ok", text: msg };
  } catch (err) {
    recordFailure(err);
    if (err instanceof ApiError && err.status === 409) {
      void loadPacks(true);
    }
  } finally {
    generating.value = false;
    generateMode.value = "";
  }
}

async function enableSelected(): Promise<void> {
  const record = selected.value;
  if (!record || enabling.value) return;
  enabling.value = true;
  actionError.value = "";
  failure.value = null;
  notice.value = null;
  try {
    const res = await api.enableModePack(record.id, record.revision, 24);
    upsert(res.record);
    notice.value = {
      kind: "ok",
      text: `校验与自动模拟通过，已启用「${res.record.pack.name}」r${res.record.revision}；现在可到文游入口开局。`,
    };
  } catch (err) {
    recordFailure(err);
  } finally {
    enabling.value = false;
  }
}

async function disableSelected(): Promise<void> {
  const record = selected.value;
  if (!record || disabling.value) return;
  disabling.value = true;
  actionError.value = "";
  failure.value = null;
  notice.value = null;
  try {
    const res = await api.disableModePack(record.id);
    upsert(res.record);
    notice.value = { kind: "warn", text: `已停用「${res.record.pack.name}」；已开局的存档仍可继续，新的开局入口暂时关闭。` };
  } catch (err) {
    recordFailure(err);
  } finally {
    disabling.value = false;
  }
}

async function runSimulation(): Promise<void> {
  const record = selected.value;
  if (!record || simulating.value) return;
  simulating.value = true;
  actionError.value = "";
  failure.value = null;
  notice.value = null;
  try {
    const res = await api.simulateModePack(record.id, 24, "mixed");
    upsert(res.record);
    detailTab.value = "simulation";
    notice.value = {
      kind: res.ok ? "ok" : "err",
      text: res.ok
        ? `自动模拟通过：${res.simulation.runs} 局，平均 ${res.simulation.avg_turns} ${res.record.pack.turn.label}，全部正常收束。`
        : "自动模拟发现异常（如死路/运行时错误），请查看下方报告；草稿不会被启用。",
    };
  } catch (err) {
    recordFailure(err);
  } finally {
    simulating.value = false;
  }
}

async function copyProjectionText(id: string, text: string): Promise<void> {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    copiedId.value = `pack:${id}`;
    window.setTimeout(() => {
      if (copiedId.value === `pack:${id}`) copiedId.value = "";
    }, 1600);
  } catch {
    actionError.value = "复制失败，请手动选中文本复制。";
  }
}

function pickImport(): void {
  if (importing.value || generating.value) return;
  importInput.value?.click();
}

async function onImportFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null;
  const file = input?.files?.[0];
  if (input) input.value = "";
  if (!file || importing.value) return;
  failure.value = null;
  actionError.value = "";
  notice.value = null;
  if (file.size > IMPORT_LIMIT_BYTES) {
    actionError.value = `导入文件过大（${Math.ceil(file.size / 1024)} KB；上限 96 KB）。`;
    return;
  }
  importing.value = true;
  try {
    let text = "";
    try {
      text = await file.text();
    } catch {
      throw new Error("读取文件失败，请重试或换一个 JSON 文件。");
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error("文件不是合法的 JSON，请选择模式工坊导出的 .json 文件。");
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("导入内容必须是一个 JSON 对象（导出信封或 ModePack）。");
    }
    const res: ModePackImportResponse = await api.importModePack(
      parsed as Record<string, unknown>, 12,
    );
    upsert(res.record);
    detailTab.value = "preview";
    let msg = `已导入为草稿「${res.record.pack.name}」r${res.record.revision}；重新校验并自动模拟通过，未自动启用。`;
    if (res.migrated_from) msg += ` 已从 ${res.migrated_from} 迁移到当前协议。`;
    if (res.renamed) msg += " 原 id 已存在，已另存副本，不会覆盖已有模式包。";
    notice.value = { kind: "ok", text: msg };
  } catch (err) {
    recordFailure(err);
  } finally {
    importing.value = false;
  }
}

async function exportSelected(): Promise<void> {
  const record = selected.value;
  if (!record || exporting.value) return;
  exporting.value = true;
  failure.value = null;
  actionError.value = "";
  notice.value = null;
  try {
    const envelope: ModePackExportEnvelope = await api.exportModePack(record.id);
    const text = JSON.stringify(envelope, null, 2);
    const blob = new Blob([text], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${record.id}-r${record.revision}.mode-pack.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    notice.value = {
      kind: "ok",
      text: `已导出「${record.pack.name}」r${record.revision} 的规则包 JSON（仅规则与来源信息；不含存档、路径或内部记录）。`,
    };
  } catch (err) {
    recordFailure(err);
  } finally {
    exporting.value = false;
  }
}

function primaryCount(rec: ModePackRecord): string {
  return `${rec.pack.attributes.length + rec.pack.derived.length} 项属性`;
}

onMounted(() => { void loadPacks(); });
</script>

<template>
  <div class="workshop-page" :style="packStyle">
    <ProjectNav :project-id="pid" />

    <header class="mw-hero">
      <div class="mw-hero-copy">
        <div class="mw-eyebrow"><span class="mw-dot" aria-hidden="true"></span>文游分区 · 模式工坊</div>
        <div class="mw-title-row">
          <span class="mw-mark" aria-hidden="true"><Sparkles :size="19" /></span>
          <h1>模式工坊</h1>
          <span class="mw-schema">ModePack v2 · 数值模拟 + 扩展钩子</span>
        </div>
        <p class="mw-lead">
          用一句话描述一个玩法，Agent 会生成完整的数值规则包（属性、公式、动作、结局、写作投影）。
          每次输出都要过 schema 校验与自动模拟；失败时把错误回灌给 Agent 修复，通过后先预览、再启用。
        </p>
        <div class="mw-flow" aria-label="工作流程">
          <span><b>1</b>描述玩法</span><i aria-hidden="true">→</i>
          <span><b>2</b>生成 / 修复包</span><i aria-hidden="true">→</i>
          <span><b>3</b>校验 + 模拟</span><i aria-hidden="true">→</i>
          <span><b>4</b>预览</span><i aria-hidden="true">→</i>
          <span><b>5</b>启用进文游</span>
        </div>
      </div>
      <div class="mw-hero-side">
        <router-link class="btn" :to="`/projects/${pid}/engine-workshop`" title="引擎工坊：受限任务提案、隔离 worktree 与人工审批">
          引擎工坊
        </router-link>
        <router-link class="btn" :to="`/projects/${pid}/play`">
          <ArrowLeft :size="15" /> 返回文游
        </router-link>
      </div>
    </header>

    <div v-if="actionError && !failure" class="notice err mw-top-notice" role="alert">
      {{ actionError }}
    </div>
    <div v-if="notice" class="notice mw-top-notice" :class="notice.kind === 'ok' ? 'ok' : notice.kind === 'warn' ? 'warn' : 'err'" role="status" aria-live="polite">
      {{ notice.text }}
    </div>

    <!-- ── 自然语言生成台 ─────────────────────────────────────────────── -->
    <section class="card mw-composer" aria-label="用自然语言定制模式包">
      <div class="mw-composer-head">
        <div>
          <div class="mw-kicker">描述一个玩法</div>
          <h2>让 Agent 把它做成可玩的规则包</h2>
          <p>不用写代码，也不用改旧模式。Agent 负责起草与修复；数值裁决始终在确定性引擎里。</p>
        </div>
        <span class="mw-source-note">
          {{ generating ? "Agent 运行中…" : "离线时仅支持修仙示范与「魔道值」扩展示例；配置助手模型后可生成任意题材" }}
        </span>
      </div>

      <label class="mw-prompt-label" for="mw-prompt">玩法需求</label>
      <textarea
        id="mw-prompt"
        v-model="prompt"
        class="input mw-prompt"
        rows="3"
        maxlength="1600"
        :disabled="generating"
        placeholder="例如：做一个修仙宗门模拟器，要有灵根、寿元、丹毒、心魔、宗门贡献和天劫飞升；每年选一个行动，六十年内争取飞升……"
        @keydown.ctrl.enter.prevent="generate('new')"
        @keydown.meta.enter.prevent="generate('new')"
      ></textarea>

      <div class="mw-examples">
        <span class="mw-examples-label">试试：</span>
        <button
          v-for="ex in EXAMPLES"
          :key="ex.label"
          type="button"
          class="mw-example"
          :disabled="generating"
          @click="setPrompt(ex)"
        >{{ ex.label }}</button>
      </div>

      <div class="mw-composer-actions">
        <span class="mw-counter">{{ prompt.trim().length }} / 1600 · Ctrl+Enter 生成新包</span>
        <div class="mw-buttons">
          <button
            type="button"
            class="btn"
            :disabled="generating || !selected"
            :title="selected ? `在「${selected.pack.name}」r${selected.revision} 基础上修改；内置示范会自动创建副本` : '先选中一个模式包'"
            @click="generate('edit')"
          >
            <History :size="15" />
            {{ generateMode === "edit" ? "修改中…" : "修改当前模式包" }}
          </button>
          <button
            type="button"
            class="btn primary"
            :disabled="generating"
            @click="generate('new')"
          >
            <Sparkles :size="15" />
            {{ generateMode === "new" ? "生成中…" : "生成新模式包" }}
          </button>
        </div>
      </div>

      <div v-if="generating" class="mw-agent-progress" role="status" aria-live="polite">
        <span class="spinner" aria-hidden="true"></span>
        <div>
          <strong>Agent 正在生成可执行的 ModePack</strong>
          <span>{{ generateMode === "edit" ? "读取当前规则 → 按要求改写完整规则包" : "读取玩法需求 → 起草规则与公式" }} → schema/公式校验 → 自动模拟；校验或模拟失败会把具体错误回灌给 Agent 修复。</span>
        </div>
      </div>

      <div v-if="failure" class="mw-failure" role="alert">
        <div class="mw-failure-head">
          <div>
            <div class="mw-kicker">本次未通过</div>
            <strong>{{ failure.message }}</strong>
          </div>
          <button type="button" class="btn ghost tiny" @click="failure = null">收起</button>
        </div>
        <div v-if="failure.authoring?.notes?.length" class="mw-failure-block">
          <div class="mw-mini-title">Agent 记录</div>
          <ul>
            <li v-for="(note, i) in failure.authoring.notes" :key="i">{{ note }}</li>
          </ul>
        </div>
        <div v-if="failure.authoring?.attempts?.length" class="mw-failure-block">
          <div class="mw-mini-title">尝试过程</div>
          <div class="mw-attempt-list">
            <div v-for="attempt in failure.authoring.attempts" :key="attempt.attempt" class="mw-attempt">
              <span class="mw-attempt-no">#{{ attempt.attempt }}</span>
              <span class="mw-phase">{{ phaseLabel(attempt.phase) }}</span>
              <span class="mw-attempt-status" :class="attempt.ok ? 'ok' : 'bad'">
                {{ attempt.ok ? "通过" : "未通过" }}
              </span>
              <ul v-if="attempt.errors?.length">
                <li v-for="(err, i) in attempt.errors.slice(0, 6)" :key="i">{{ err }}</li>
              </ul>
            </div>
          </div>
        </div>
        <div v-if="failure.validation?.errors?.length" class="mw-failure-block">
          <div class="mw-mini-title">校验错误（{{ failure.validation.errors.length }}）</div>
          <ul>
            <li v-for="(err, i) in failure.validation.errors.slice(0, 10)" :key="i">{{ err }}</li>
          </ul>
        </div>
        <div v-if="failure.simulation && !failure.simulation.ok" class="mw-failure-block">
          <div class="mw-mini-title">自动模拟异常（{{ failure.simulation.anomalies?.length ?? 0 }}）</div>
          <ul>
            <li v-for="(item, i) in (failure.simulation.anomalies ?? []).slice(0, 6)" :key="i">{{ item.message }}</li>
          </ul>
        </div>
        <p class="mw-failure-foot">草稿没有被覆盖；可以调整需求后重试，或直接选择左侧已有模式包。</p>
      </div>
    </section>

    <div v-if="loading" class="card mw-state" role="status"><span class="spinner" aria-hidden="true"></span> 正在读取模式包库…</div>
    <div v-else-if="loadError" class="card mw-state is-error" role="alert">
      <CircleAlert :size="18" />
      <p>{{ loadError }}</p>
      <button type="button" class="btn primary" @click="loadPacks(true)">重新读取</button>
    </div>

    <div v-else class="mw-layout">
      <!-- ── 模式库 ─────────────────────────────────────────────────────── -->
      <aside class="card mw-library" aria-label="模式包库">
        <header class="mw-library-head">
          <div>
            <div class="mw-kicker">模式包库</div>
            <h2>{{ packs.length }} 个可玩规则包</h2>
          </div>
          <div class="mw-library-tools">
            <button
              type="button"
              class="btn ghost tiny mw-import-btn"
              :disabled="importing || generating"
              title="导入模式包导出 JSON（≤ 96 KB，不会覆盖已有包）"
              @click="pickImport"
            >{{ importing ? "导入中…" : "导入 JSON" }}</button>
            <button type="button" class="btn ghost tiny" :disabled="refreshing" title="刷新模式包列表" @click="loadPacks(true, true)">
              <RefreshCw :size="14" :class="{ 'is-spin': refreshing }" />
            </button>
          </div>
        </header>
        <input
          ref="importInput"
          type="file"
          accept=".json,application/json"
          class="mw-file-input"
          aria-label="选择要导入的模式包 JSON 文件"
          @change="onImportFile"
        />
        <div v-if="!packs.length" class="mw-empty">
          <p>还没有模式包。写一句想法，让 Agent 生成第一个。</p>
        </div>
        <div v-else class="mw-pack-list">
          <button
            v-for="record in packs"
            :key="record.id"
            type="button"
            class="mw-pack-row"
            :class="{ 'is-selected': selected?.id === record.id }"
            :aria-current="selected?.id === record.id ? 'true' : undefined"
            @click="selectPack(record)"
          >
            <span class="mw-pack-glyph" :style="{ '--row-accent': record.pack.accent || '#166953' }" aria-hidden="true">
              {{ record.pack.glyph || "✦" }}
            </span>
            <span class="mw-pack-main">
              <span class="mw-pack-title">
                <strong>{{ record.pack.name }}</strong>
                <span v-if="record.builtin" class="mw-chip is-builtin">内置</span>
              </span>
              <span class="mw-pack-desc">{{ record.pack.description }}</span>
              <span class="mw-pack-meta">
                <span class="mw-status" :class="`is-${record.status}`"><i aria-hidden="true"></i>{{ statusLabel(record) }}</span>
                <span>r{{ record.revision }}</span>
                <span>{{ primaryCount(record) }}</span>
                <span>{{ record.pack.actions.length }} 动作</span>
              </span>
            </span>
          </button>
        </div>
        <p class="mw-library-foot">
          新生成的都是草稿；启用前还要过完整校验 + 自动模拟。修改已启用的包会回到草稿，不会影响已开的存档。
        </p>
      </aside>

      <!-- ── 选中模式包详情 ─────────────────────────────────────────────── -->
      <section v-if="selected && selectedPack" class="card mw-detail" aria-label="模式包详情与预览">
        <header class="mw-detail-head">
          <div class="mw-detail-title">
            <span class="mw-detail-glyph" aria-hidden="true">{{ selectedPack.glyph || "✦" }}</span>
            <div class="mw-detail-copy">
              <div class="mw-detail-badges">
                <span class="mw-status" :class="`is-${selected.status}`"><i aria-hidden="true"></i>{{ statusLabel(selected) }}</span>
                <span class="mw-chip">r{{ selected.revision }}</span>
                <span v-if="selected.builtin" class="mw-chip is-builtin">内置示范</span>
                <span v-if="selected.generation?.forked_from" class="mw-chip">改编自 {{ selected.generation.forked_from }}</span>
                <span class="mw-chip is-source">{{ sourceLabel(selected.generation?.source) }}</span>
              </div>
              <h2>{{ selectedPack.name }}</h2>
              <p>{{ selectedPack.description }}</p>
            </div>
          </div>
          <div class="mw-detail-actions">
            <router-link v-if="selected.status === 'enabled'" class="btn primary" :to="`/projects/${pid}/play`">
              <Play :size="15" /> 去文游开局
            </router-link>
            <button
              v-if="selected.status !== 'enabled'"
              type="button"
              class="btn primary"
              :disabled="enabling || generating"
              @click="enableSelected"
            >
              <CircleCheck :size="15" />
              {{ enabling ? "校验与模拟中…" : "校验并启用" }}
            </button>
            <button
              v-if="selected.status === 'enabled'"
              type="button"
              class="btn"
              :disabled="disabling || generating"
              @click="disableSelected"
            >
              {{ disabling ? "停用中…" : "停用" }}
            </button>
            <button
              type="button"
              class="btn"
              :disabled="exporting || generating"
              title="导出规则包 JSON（不含存档、路径或内部记录）"
              @click="exportSelected"
            >
              {{ exporting ? "导出中…" : "导出 JSON" }}
            </button>
            <button
              type="button"
              class="btn"
              :disabled="simulating || generating"
              @click="runSimulation"
            >
              <FlaskConical :size="15" />
              {{ simulating ? "模拟中…" : "运行自动模拟" }}
            </button>
          </div>
        </header>

        <div v-if="selected.status === 'draft'" class="mw-detail-note">
          <Sparkles :size="15" aria-hidden="true" />
          <span>这是草稿：下面可以直接预览规则与最近一次自动模拟；点「校验并启用」会重新跑完整校验 + 24 局自动模拟，全过才会出现在文游入口「自定义模式」。</span>
        </div>
        <div v-else-if="selected.status === 'disabled'" class="mw-detail-note is-muted">
          <span>已停用：不会出现在文游的新开局入口；重新点「校验并启用」即可恢复。</span>
        </div>
        <div v-else class="mw-detail-note is-ok">
          <CircleCheck :size="15" aria-hidden="true" />
          <span>已启用：可在文游入口「自定义模式」开新局；已开局的存档固定使用当时快照的规则版本（r{{ selected.validated_revision ?? selected.revision }}）。</span>
        </div>

        <div class="mw-tabs" role="tablist" aria-label="模式包详情">
          <button
            v-for="tab in TABS"
            :key="tab.key"
            type="button"
            role="tab"
            class="mw-tab"
            :class="{ active: detailTab === tab.key }"
            :aria-selected="detailTab === tab.key"
            @click="detailTab = tab.key"
          >
            {{ tab.label }}
            <span v-if="tab.key === 'simulation' && activeSimulation" class="mw-tab-mark" :class="activeSimulation.ok ? 'ok' : 'bad'">
              {{ activeSimulation.ok ? "通过" : "有问题" }}
            </span>
            <span v-if="tab.key === 'build' && attempts.length" class="mw-tab-mark">{{ attempts.length }} 次</span>
          </button>
        </div>

        <!-- 预览 -->
        <div v-if="detailTab === 'preview'" class="mw-tab-body" role="tabpanel">
          <div v-if="previewStats" class="mw-stat-row">
            <div class="mw-stat"><span>属性 / 派生</span><strong>{{ previewStats.baseCount }} <small>+ {{ previewStats.derivedCount }}</small></strong></div>
            <div class="mw-stat"><span>属性分组</span><strong>{{ previewStats.groupCount }}</strong></div>
            <div class="mw-stat"><span>可执行行动</span><strong>{{ previewStats.actionCount }}</strong></div>
            <div class="mw-stat"><span>结局</span><strong>{{ previewStats.endingCount }}</strong></div>
            <div class="mw-stat"><span>一局时限</span><strong>{{ previewStats.maxTurns }} <small>{{ previewStats.turnLabel }}</small></strong></div>
          </div>

          <div class="mw-perm-bar" aria-label="包权限声明">
            <span class="mw-perm-title">权限声明</span>
            <span class="mw-perm-chip" :class="{ 'is-granted': permissions.custom_panels }">
              自定义面板：{{ permissions.custom_panels ? "已授权" : "未启用" }}
            </span>
            <span class="mw-perm-chip" :class="{ 'is-granted': permissions.rule_hooks }">
              规则钩子：{{ permissions.rule_hooks ? "已授权" : "未启用" }}
            </span>
            <span class="mw-perm-secure">安全边界：不执行脚本 · 无网络访问 · 无文件访问</span>
          </div>

          <section v-if="previewPanels.length" class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">声明式自定义面板 · 受 permissions.custom_panels 控制</div>
                <h3>自定义面板（{{ previewPanels.length }}）</h3>
              </div>
              <span class="mw-section-hint">只选属性/派生指标 + 版式（cards / bars），不执行 HTML、模板或脚本；基础属性展示初值，派生只展示公式，实际运行值由引擎实时计算</span>
            </div>
            <div class="mw-panel-grid">
              <article
                v-for="panel in previewPanels"
                :key="panel.id"
                class="mw-custom-panel"
                :class="`is-${panel.style}`"
              >
                <header class="mw-custom-panel-head">
                  <div>
                    <h4>{{ panel.title }}</h4>
                    <p v-if="panel.subtitle">{{ panel.subtitle }}</p>
                  </div>
                  <code>{{ panel.style }}</code>
                </header>
                <div class="mw-panel-metrics">
                  <div
                    v-for="item in panel.items"
                    :key="item.id"
                    class="mw-panel-metric"
                    :class="{ 'is-derived': item.kind === 'derived' }"
                    :title="item.kind === 'derived' ? item.formula : undefined"
                  >
                    <div class="mw-panel-metric-line">
                      <span>{{ item.label }}<em v-if="item.kind === 'derived'">派生</em></span>
                      <strong v-if="item.kind === 'attribute'">{{ item.text }}</strong>
                      <code v-else>{{ item.formula }}</code>
                    </div>
                    <div v-if="panel.style === 'bars' && item.bar != null" class="mw-attr-bar" aria-hidden="true">
                      <i :style="{ width: Math.round(item.bar * 100) + '%' }"></i>
                    </div>
                  </div>
                </div>
                <p v-if="panel.footnote" class="mw-custom-panel-foot">{{ panel.footnote }}</p>
              </article>
            </div>
          </section>

          <section class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">状态账本 · 按组显示</div>
                <h3>属性与派生属性（初始值）</h3>
              </div>
              <span class="mw-section-hint">基础属性的初始值与显示条来自规则包；派生属性只展示公式，实际值由引擎实时计算</span>
            </div>
            <div class="mw-attr-groups">
              <article v-for="g in previewGroups" :key="g.group.id" class="mw-attr-group">
                <header>
                  <h4>{{ g.group.label }}</h4>
                  <span>{{ g.base.length }} 基础<template v-if="g.derived.length"> · {{ g.derived.length }} 派生</template></span>
                </header>
                <p v-if="g.group.description" class="mw-attr-group-desc">{{ g.group.description }}</p>
                <div class="mw-attr-list">
                  <div
                    v-for="item in g.base"
                    :key="item.id"
                    class="mw-attr-row"
                    :title="item.description || item.label"
                  >
                    <div class="mw-attr-line">
                      <span class="mw-attr-name">{{ item.label }} <small>{{ item.id }}</small></span>
                      <strong>{{ item.text }}</strong>
                    </div>
                    <div v-if="item.bar != null" class="mw-attr-bar" aria-hidden="true">
                      <i :style="{ width: Math.round(item.bar * 100) + '%' }"></i>
                    </div>
                  </div>
                </div>
                <div v-if="g.derived.length" class="mw-derived-list">
                  <div v-for="d in g.derived" :key="d.id" class="mw-derived-row">
                    <div class="mw-derived-head">
                      <span>{{ d.label }} <em>派生</em></span>
                      <code>{{ d.formula }}</code>
                    </div>
                    <p v-if="d.description">{{ d.description }}</p>
                  </div>
                </div>
              </article>
            </div>
          </section>

          <section v-if="hookDefs.length" class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">局部规则钩子 · 受 permissions.rule_hooks 控制 · 不是任意脚本</div>
                <h3>规则钩子（{{ hookDefs.length }}）</h3>
              </div>
              <span class="mw-section-hint">每次行动的动作效果与结果分支结算后、结局判定前，按声明顺序各求值一次；只执行 DSL 条件 + 受限效果（可改基础属性并 clamp），不递归、不循环</span>
            </div>
            <div class="mw-hook-grid">
              <article v-for="hook in hookDefs" :key="hook.id" class="mw-hook-card">
                <header class="mw-hook-head">
                  <strong>{{ hook.label }}</strong>
                  <span class="mw-chip">{{ hook.on === "after_action" ? "每次行动后" : hook.on }}</span>
                  <code>{{ hook.id }}</code>
                </header>
                <p v-if="hook.message" class="mw-hook-message">{{ hook.message }}</p>
                <div class="mw-hook-rule">
                  <span>当</span><code>{{ hook.when }}</code><span>时：</span>
                </div>
                <div class="mw-hook-effects">
                  <span v-for="(eff, i) in hook.effects" :key="i">
                    <code>{{ eff.target }} {{ eff.add !== undefined ? `+ (${eff.add})` : `= (${eff.set})` }}</code>
                  </span>
                </div>
              </article>
            </div>
          </section>

          <section class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">行动与随机分支</div>
                <h3>可执行动作（{{ selectedPack.actions.length }}）</h3>
              </div>
              <span class="mw-section-hint">全部由规则包数据生成；效果公式、权重、条件都可展开核对</span>
            </div>
            <div class="mw-action-grid">
              <details v-for="action in selectedPack.actions" :key="action.id" class="mw-action-card">
                <summary>
                  <span class="mw-action-icon" aria-hidden="true">{{ action.icon || "✦" }}</span>
                  <span class="mw-action-main">
                    <span class="mw-action-title">
                      <strong>{{ action.label }}</strong>
                      <span class="mw-chip">{{ action.category || "行动" }}</span>
                    </span>
                    <span class="mw-action-desc">{{ action.description }}</span>
                    <span v-if="action.requirements.length" class="mw-req-line">
                      <code v-for="(req, i) in action.requirements.slice(0, 2)" :key="i">{{ req.when }}</code>
                      <span v-if="action.requirements.length > 2">+{{ action.requirements.length - 2 }}</span>
                    </span>
                  </span>
                  <span class="mw-action-more">规则</span>
                </summary>
                <div class="mw-action-body">
                  <div v-if="action.requirements.length" class="mw-rule-block">
                    <h5>执行条件</h5>
                    <ul>
                      <li v-for="(req, i) in action.requirements" :key="i">
                        <code>{{ req.when }}</code> → {{ req.message }}
                      </li>
                    </ul>
                  </div>
                  <div v-if="action.effects.length" class="mw-rule-block">
                    <h5>固定效果</h5>
                    <ul>
                      <li v-for="(eff, i) in action.effects" :key="i">
                        <code>{{ eff.target }}</code>
                        <span>{{ eff.add !== undefined ? `+ (${eff.add})` : `= (${eff.set})` }}</span>
                      </li>
                    </ul>
                  </div>
                  <div v-if="action.outcomes.length" class="mw-rule-block">
                    <h5>结果分支（按权重随机）</h5>
                    <ul>
                      <li v-for="outcome in action.outcomes" :key="outcome.id">
                        <strong>{{ outcome.label }}</strong>
                        <code>权重 {{ outcome.weight }}</code>
                        <span v-if="outcome.effects.length" class="mw-outcome-effects">
                          {{ outcome.effects.map(e => `${e.target} ${e.add !== undefined ? '+' : '='} ${e.add ?? e.set}`).join("；") }}
                        </span>
                      </li>
                    </ul>
                  </div>
                  <p v-if="!action.requirements.length && !action.outcomes.length" class="mw-rule-empty">没有额外条件或随机分支，执行固定效果。</p>
                </div>
              </details>
            </div>
          </section>

          <section class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">结局条件（按顺序判定）</div>
                <h3>结局（{{ selectedPack.endings.length }}）</h3>
              </div>
              <span class="mw-section-hint">都没命中且到最大回合数时，引擎会落到通用兜底「历劫期满」</span>
            </div>
            <div class="mw-ending-grid">
              <div
                v-for="ending in selectedPack.endings"
                :key="ending.id"
                class="mw-ending"
                :class="`tone-${ending.tone}`"
              >
                <div class="mw-ending-head">
                  <strong>{{ ending.title }}</strong>
                  <span>{{ ending.tone === "good" ? "好结局" : ending.tone === "bad" ? "坏结局" : "中性结局" }}</span>
                </div>
                <p>{{ ending.summary }}</p>
                <code>when {{ ending.when }}</code>
              </div>
            </div>
          </section>

          <section class="mw-section">
            <div class="mw-section-head">
              <div>
                <div class="mw-kicker">运行时生成的只读事实块</div>
                <h3>给写作模型的投影</h3>
              </div>
              <button
                v-if="activeSimulation?.sample_projection"
                type="button"
                class="btn ghost tiny"
                @click="copyProjectionText(selected.id, activeSimulation.sample_projection || '')"
              >
                <component :is="copiedProjection ? Check : Copy" :size="14" />
                {{ copiedProjection ? "已复制" : "复制投影" }}
              </button>
            </div>
            <div class="mw-projection-grid">
              <div class="mw-projection-meta">
                <div class="mw-meta-line">
                  <span>重点状态</span>
                  <div class="mw-focus-chips">
                    <span v-for="fid in selectedPack.writer_projection.focus" :key="fid" class="mw-chip">{{ fid }}</span>
                  </div>
                </div>
                <div class="mw-meta-line">
                  <span>最近事件上限</span><strong>{{ selectedPack.writer_projection.max_events }} 条</strong>
                </div>
                <div v-if="selectedPack.writer_projection.summary" class="mw-meta-line">
                  <span>摘要口径</span><strong>{{ selectedPack.writer_projection.summary }}</strong>
                </div>
                <div class="mw-meta-line is-column">
                  <span>写作指令</span>
                  <p>{{ selectedPack.writer_projection.instruction || "（未填写）" }}</p>
                </div>
              </div>
              <div class="mw-projection-text-wrap">
                <div class="mw-projection-caption">自动模拟产出的投影样例</div>
                <pre v-if="activeSimulation?.sample_projection" class="mw-pre">{{ activeSimulation.sample_projection }}</pre>
                <p v-else class="mw-empty-inline">还没有模拟样例；运行一次「自动模拟」即可查看引擎真实生成的投影。</p>
              </div>
            </div>
          </section>
        </div>

        <!-- 自动模拟 -->
        <div v-else-if="detailTab === 'simulation'" class="mw-tab-body" role="tabpanel">
          <div v-if="!activeSimulation" class="mw-empty-panel">
            <FlaskConical :size="22" aria-hidden="true" />
            <h3>还没有自动模拟记录</h3>
            <p>用真实运行时 + 种子随机玩家跑完整局，检查死路、越界、非有限数与结局收敛；它不证明玩法好玩，也不调用模型。</p>
            <button type="button" class="btn primary" :disabled="simulating" @click="runSimulation">
              {{ simulating ? "模拟中…" : "运行 24 局自动模拟" }}
            </button>
          </div>
          <template v-else>
            <div class="mw-sim-summary">
              <div class="mw-sim-verdict" :class="activeSimulation.ok ? 'ok' : 'bad'">
                <CircleCheck v-if="activeSimulation.ok" :size="19" aria-hidden="true" />
                <CircleAlert v-else :size="19" aria-hidden="true" />
                <div>
                  <strong>{{ activeSimulation.ok ? "自动模拟通过" : "自动模拟未通过" }}</strong>
                  <span>{{ activeSimulation.runs }} 局 · 完成 {{ activeSimulation.completed_runs }} 局 · 平均 {{ activeSimulation.avg_turns }} {{ selectedPack.turn.label }} · 策略 {{ activeSimulation.strategy || "mixed" }}</span>
                </div>
              </div>
              <button type="button" class="btn" :disabled="simulating" @click="runSimulation">
                <RefreshCw :size="14" :class="{ 'is-spin': simulating }" /> {{ simulating ? "模拟中…" : "再跑 24 局" }}
              </button>
            </div>

            <div class="mw-check-grid">
              <div v-for="check in activeSimulation.checks" :key="check.id" class="mw-check" :class="check.ok ? 'ok' : 'bad'">
                <component :is="check.ok ? CircleCheck : CircleAlert" :size="16" aria-hidden="true" />
                <div><strong>{{ check.label }}</strong><span>{{ check.detail }}</span></div>
              </div>
            </div>

            <div v-if="activeSimulation.anomalies.length" class="mw-anomalies" role="alert">
              <div class="mw-mini-title">模拟异常（{{ activeSimulation.anomalies.length }}）</div>
              <ul>
                <li v-for="(item, i) in activeSimulation.anomalies" :key="i">
                  <span class="mw-chip">{{ item.kind }}</span> {{ item.message }}
                </li>
              </ul>
            </div>

            <div class="mw-sim-columns">
              <section class="mw-sim-block">
                <h4>结局分布</h4>
                <div v-if="activeSimulation.endings.length" class="mw-dist-list">
                  <div v-for="ending in activeSimulation.endings" :key="ending.id" class="mw-dist-row">
                    <span class="mw-dist-label">{{ ending.title }}</span>
                    <div class="mw-dist-track"><i :style="{ width: Math.max(4, Math.round(ending.count / simulationEndingsMax * 100)) + '%' }"></i></div>
                    <strong>{{ ending.count }} 局</strong>
                  </div>
                </div>
                <p v-else class="mw-empty-inline">这次模拟没有产生结局分布。</p>
              </section>
              <section class="mw-sim-block">
                <h4>动作覆盖（{{ activeSimulation.actions.length }}）</h4>
                <div class="mw-action-counts">
                  <span v-for="action in activeSimulation.actions" :key="action.id" :class="{ 'is-zero': action.count === 0 }">
                    {{ action.label }} <b>{{ action.count }}</b>
                  </span>
                </div>
              </section>
            </div>

            <div v-if="activeSimulation.warnings.length" class="mw-sim-warnings">
              <div class="mw-mini-title">提醒（不阻断）</div>
              <ul>
                <li v-for="(warn, i) in activeSimulation.warnings" :key="i">{{ warn }}</li>
              </ul>
            </div>

            <div class="mw-sim-samples">
              <section>
                <h4>样例局：{{ activeSimulation.sample_text }}</h4>
                <div v-if="activeSimulation.sample_events.length" class="mw-sample-log">
                  <div v-for="ev in [...activeSimulation.sample_events].reverse()" :key="ev.seq" class="mw-sample-event">
                    <span class="mw-chip">第 {{ ev.turn }} {{ selectedPack.turn.label }}</span>
                    <div>
                      <strong>{{ ev.action_label }}<template v-if="ev.outcome_label"> · {{ ev.outcome_label }}</template></strong>
                      <p>{{ ev.flavor || ev.text }}</p>
                    </div>
                  </div>
                </div>
                <p v-else class="mw-empty-inline">没有样例事件。</p>
              </section>
              <section>
                <h4>投影样例</h4>
                <pre class="mw-pre">{{ activeSimulation.sample_projection }}</pre>
              </section>
            </div>
          </template>
        </div>

        <!-- 生成与校验记录 -->
        <div v-else class="mw-tab-body" role="tabpanel">
          <div class="mw-build-grid">
            <section class="mw-build-block">
              <div class="mw-kicker">来源</div>
              <h3>{{ sourceLabel(selected.generation?.source) }}</h3>
              <p class="mw-build-prompt" v-if="selected.generation?.prompt">“{{ selected.generation.prompt }}”</p>
              <dl class="mw-facts">
                <div><dt>模式包 revision</dt><dd>r{{ selected.revision }}</dd></div>
                <div><dt>状态</dt><dd>{{ statusLabel(selected) }}</dd></div>
                <div><dt>内置 / 改编来源</dt><dd>{{ selected.builtin ? "内置示范" : selected.generation?.source === "import" ? "导入（另存为新草稿）" : (selected.generation?.forked_from ? `副本（来自 ${selected.generation.forked_from}）` : "用户生成") }}</dd></div>
                <div v-if="selected.generation?.imported_from"><dt>导入来源 / 原版本</dt><dd>{{ selected.generation.imported_from.source_id || selected.generation.imported_from.original_id || "—" }}{{ selected.generation.imported_from.source_revision ? ` r${selected.generation.imported_from.source_revision}` : "" }} · {{ selected.generation.imported_from.schema_version || "未知版本" }}</dd></div>
                <div v-if="selected.generation?.forked_from"><dt>副本原始要求</dt><dd>{{ selected.generation.prompt || "—" }}</dd></div>
                <div><dt>权限声明</dt><dd>自定义面板：{{ permissions.custom_panels ? "已授权" : "未启用" }}；规则钩子：{{ permissions.rule_hooks ? "已授权" : "未启用" }}；脚本 / 网络 / 文件：一律禁止</dd></div>
                <div><dt>扩展使用</dt><dd>{{ (selectedPack.panels ?? []).length }} 个自定义面板 · {{ hookDefs.length }} 条规则钩子</dd></div>
                <div><dt>创建 / 更新</dt><dd>{{ selected.created_at || "—" }}<br />{{ selected.updated_at || "—" }}</dd></div>
                <div v-if="selected.generation?.usage?.calls"><dt>模型调用</dt><dd>{{ selected.generation.usage.calls }} 次 · {{ selected.generation.usage.total_tokens ?? "?" }} tokens</dd></div>
              </dl>
              <div v-if="attempts.length" class="mw-build-block-inner">
                <h4>Agent 尝试过程（{{ attempts.length }}）</h4>
                <div class="mw-attempt-list">
                  <div v-for="attempt in attempts" :key="attempt.attempt" class="mw-attempt" :class="{ 'is-ok': attempt.ok }">
                    <span class="mw-attempt-no">#{{ attempt.attempt }}</span>
                    <span class="mw-phase">{{ phaseLabel(attempt.phase) }}</span>
                    <span class="mw-attempt-status" :class="attempt.ok ? 'ok' : 'bad'">{{ attempt.ok ? "通过" : "未通过" }}</span>
                    <ul v-if="attempt.errors?.length">
                      <li v-for="(err, i) in attempt.errors.slice(0, 6)" :key="i">{{ err }}</li>
                    </ul>
                  </div>
                </div>
              </div>
              <div v-if="selected.generation?.notes?.length" class="mw-build-block-inner">
                <h4>Agent / 模板说明</h4>
                <ul class="mw-note-list">
                  <li v-for="(note, i) in selected.generation.notes" :key="i">{{ note }}</li>
                </ul>
              </div>
            </section>
            <section class="mw-build-block">
              <div class="mw-kicker">校验与门禁</div>
              <h3>{{ activeValidation?.ok ? "规则校验通过" : "规则校验未通过" }}</h3>
              <div class="mw-gate" :class="activeValidation?.ok ? 'ok' : 'bad'">
                <component :is="activeValidation?.ok ? CircleCheck : CircleAlert" :size="16" aria-hidden="true" />
                <span>{{ activeValidation?.ok ? `校验时间：${activeValidation?.validated_at || "—"}` : "存在结构性或语义错误" }}</span>
              </div>
              <div v-if="activeValidation?.errors?.length" class="mw-build-block-inner">
                <h4>错误</h4>
                <ul class="mw-error-list">
                  <li v-for="(err, i) in activeValidation.errors" :key="i">{{ err }}</li>
                </ul>
              </div>
              <div v-if="activeValidation?.warnings?.length" class="mw-build-block-inner">
                <h4>提醒（不阻断）</h4>
                <ul class="mw-note-list">
                  <li v-for="(warn, i) in activeValidation.warnings" :key="i">{{ warn }}</li>
                </ul>
              </div>
              <div class="mw-build-block-inner">
                <h4>启用门禁</h4>
                <ul class="mw-note-list">
                  <li>校验通过且最近一次自动模拟 <code>ok=true</code> 才允许启用。</li>
                  <li>启用时会针对当前 revision 重新校验并跑自动模拟，不复用旧结论。</li>
                  <li>编辑内置示范会 fork 副本；编辑自定义包会 revision+1 并回到草稿。</li>
                  <li>已开局存档内嵌当时的规则快照，不会被后续改包影响。</li>
                </ul>
              </div>
            </section>
          </div>
        </div>
      </section>

      <section v-else class="card mw-state">
        <Sparkles :size="20" aria-hidden="true" />
        <p>左侧还没有选中的模式包。写一句需求生成一个新的，或刷新列表。</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.workshop-page {
  --mw-accent: #166953;
  --mw-radius: 13px;
  min-width: 0;
}
.mw-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 14px;
}
.mw-hero-copy { min-width: 0; }
.mw-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--accent-ink);
  font-size: var(--fs-2xs);
  font-weight: 700;
  line-height: 1.4;
  letter-spacing: .13em;
  text-transform: uppercase;
}
.mw-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.mw-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 3px; }
.mw-mark {
  display: inline-grid;
  place-items: center;
  width: 34px;
  height: 34px;
  flex: none;
  border: 1px solid var(--accent-line);
  border-radius: 10px;
  background: var(--accent-soft);
  color: var(--accent-ink);
}
.mw-hero h1 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-display);
  font-size: var(--fs-5xl);
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -.02em;
}
.mw-schema {
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.6;
}
.mw-lead { max-width: 86ch; margin: 5px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.68; }
.mw-flow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 7px;
  margin-top: 9px;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
}
.mw-flow span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px 2px 3px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  white-space: nowrap;
}
.mw-flow b {
  display: inline-grid;
  place-items: center;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
}
.mw-flow i { color: var(--fg-faint); font-style: normal; }
.mw-hero-side { display: flex; flex: none; gap: 8px; padding-bottom: 2px; }
.mw-hero-side .btn { white-space: nowrap; }
.mw-top-notice { margin-bottom: 12px; font-size: var(--fs-sm); line-height: 1.65; overflow-wrap: anywhere; }
.mw-kicker {
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  font-weight: 700;
  line-height: 1.35;
  letter-spacing: .11em;
  text-transform: uppercase;
  margin-bottom: 2px;
}

/* ── 生成台 ───────────────────────────────────────────────────────────── */
.mw-composer { margin-bottom: 14px; padding: 16px 18px; border-radius: var(--mw-radius); }
.mw-composer-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 8px; }
.mw-composer-head h2 { margin: 0; color: var(--fg); font-family: var(--font-sans); font-size: var(--fs-xl); font-weight: 650; letter-spacing: -.01em; }
.mw-composer-head p { margin: 3px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.mw-source-note { max-width: 36ch; color: var(--fg-faint); font-size: 10px; line-height: 1.55; text-align: right; }
.mw-prompt-label { display: block; margin-bottom: 4px; color: var(--fg-muted); font-size: var(--fs-2xs); font-weight: 600; }
.mw-prompt {
  width: 100%;
  min-height: 82px;
  resize: vertical;
  padding: 10px 12px;
  border-radius: 11px;
  border: 1px solid var(--border-strong);
  background: color-mix(in srgb, var(--bg) 55%, var(--bg-elev));
  font-size: var(--fs-sm);
  line-height: 1.7;
}
.mw-prompt:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); outline: none; }
.mw-examples { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 8px; }
.mw-examples-label { color: var(--fg-faint); font-size: 10px; }
.mw-example {
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font: inherit;
  font-size: var(--fs-2xs);
  font-weight: 600;
  cursor: pointer;
  transition: border-color .14s ease, background .14s ease, color .14s ease;
}
.mw-example:hover:not(:disabled) { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.mw-example:disabled { opacity: .55; cursor: default; }
.mw-composer-actions { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 9px; margin-top: 10px; }
.mw-counter { color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; line-height: 1.5; }
.mw-buttons { display: flex; flex-wrap: wrap; gap: 7px; }
.mw-buttons .btn { min-height: 35px; font-size: var(--fs-xs); padding: 7px 12px; border-radius: 9px; }
.mw-agent-progress {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: 10px;
  padding: 9px 11px;
  border: 1px solid var(--accent-line);
  border-radius: 10px;
  background: color-mix(in srgb, var(--accent-soft) 44%, var(--bg-elev));
}
.mw-agent-progress > div { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.mw-agent-progress strong { color: var(--accent-ink); font-size: var(--fs-xs); font-weight: 650; }
.mw-agent-progress span { color: var(--fg-muted); font-size: var(--fs-2xs); line-height: 1.55; }

/* 生成失败的证据卡 */
.mw-failure {
  margin-top: 10px;
  padding: 12px 13px;
  border: 1px solid color-mix(in srgb, var(--danger) 32%, var(--border));
  border-radius: 11px;
  background: color-mix(in srgb, var(--danger-soft) 32%, var(--bg-elev));
}
.mw-failure-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.mw-failure-head strong { display: block; color: var(--fg); font-size: var(--fs-sm); line-height: 1.55; overflow-wrap: anywhere; }
.mw-failure-block { margin-top: 9px; }
.mw-mini-title { margin-bottom: 4px; color: var(--fg-muted); font-size: var(--fs-2xs); font-weight: 700; letter-spacing: .04em; }
.mw-failure ul, .mw-anomalies ul, .mw-sim-warnings ul, .mw-note-list, .mw-error-list { margin: 0; padding-left: 17px; }
.mw-failure li, .mw-anomalies li, .mw-sim-warnings li { margin: 2px 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; overflow-wrap: anywhere; }
.mw-failure-foot { margin: 9px 0 0; color: var(--fg-faint); font-size: var(--fs-2xs); line-height: 1.6; }
.mw-attempt-list { display: flex; flex-direction: column; gap: 5px; }
.mw-attempt {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 7px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-elev);
  font-size: var(--fs-2xs);
}
.mw-attempt ul { flex-basis: 100%; margin-top: 2px; }
.mw-attempt-no { color: var(--fg);
  font-family: var(--font-mono); font-weight: 600; }
.mw-phase { color: var(--fg-muted); }
.mw-attempt-status { padding: 1px 6px; border-radius: var(--radius-full); font-size: 10px; font-weight: 650; }
.mw-attempt-status.ok { background: var(--ok-soft); color: var(--ok); }
.mw-attempt-status.bad { background: var(--danger-soft); color: var(--danger); }

/* ── 状态 / 布局 ──────────────────────────────────────────────────────── */
.mw-state { display: flex; align-items: center; justify-content: center; gap: 9px; min-height: 180px; padding: 26px; color: var(--fg-muted); font-size: var(--fs-sm); text-align: center; flex-wrap: wrap; }
.mw-state p { margin: 0; }
.mw-state.is-error { border-color: color-mix(in srgb, var(--danger) 30%, var(--border)); color: var(--danger); }
.mw-layout { display: grid; grid-template-columns: 264px minmax(0, 1fr); gap: 14px; align-items: start; }
.mw-library {
  position: sticky;
  top: 74px;
  padding: 13px 11px 11px;
  border-radius: var(--mw-radius);
  max-height: calc(100vh - 92px);
  overflow-y: auto;
  scrollbar-width: thin;
}
.mw-library-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; padding: 1px 3px 8px; }
.mw-library-head h2 { margin: 0; color: var(--fg); font-size: var(--fs-sm); font-weight: 650; line-height: 1.45; }
.mw-pack-list { display: flex; flex-direction: column; gap: 5px; }
.mw-pack-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  padding: 9px 8px;
  border: 1px solid transparent;
  border-radius: 11px;
  background: transparent;
  color: var(--fg);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background .14s ease, border-color .14s ease;
}
.mw-pack-row:hover { background: color-mix(in srgb, var(--bg-sunken) 58%, transparent); }
.mw-pack-row.is-selected { border-color: var(--accent-line); background: color-mix(in srgb, var(--accent-soft) 52%, var(--bg-elev)); }
.mw-pack-glyph {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  flex: none;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: color-mix(in srgb, var(--row-accent) 14%, var(--bg-elev));
  color: var(--row-accent);
  font-family: var(--font-display);
  font-size: var(--fs-lg);
  line-height: 1;
}
.mw-pack-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.mw-pack-title { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 5px; }
.mw-pack-title strong { color: var(--fg); font-size: var(--fs-xs); font-weight: 650; line-height: 1.45; }
.mw-pack-desc {
  display: -webkit-box;
  overflow: hidden;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.mw-pack-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 6px; margin-top: 2px; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; line-height: 1.55; }
.mw-status { display: inline-flex; align-items: center; gap: 4px; font-family: var(--font-mono); font-size: 9px; font-weight: 600; white-space: nowrap; }
.mw-status i { width: 5px; height: 5px; border-radius: 50%; background: var(--fg-faint); }
.mw-status.is-enabled { color: var(--ok); }
.mw-status.is-enabled i { background: var(--ok); box-shadow: 0 0 0 2px var(--ok-soft); }
.mw-status.is-draft { color: var(--warn); }
.mw-status.is-draft i { background: var(--warn); box-shadow: 0 0 0 2px var(--warn-soft); }
.mw-status.is-disabled { color: var(--fg-faint); }
.mw-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-muted);
  font-family: var(--font-sans);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.55;
  white-space: nowrap;
}
.mw-chip.is-builtin { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.mw-chip.is-source { background: var(--bg-sunken); color: var(--fg-muted); }
.mw-library-foot { margin: 9px 3px 1px; padding-top: 8px; border-top: 1px dashed var(--border); color: var(--fg-faint); font-size: 10px; line-height: 1.65; }
.mw-empty { padding: 18px 8px; color: var(--fg-muted); font-size: var(--fs-xs); text-align: center; line-height: 1.65; }
.mw-empty p { margin: 0; }

/* ── 详情 ─────────────────────────────────────────────────────────────── */
.mw-detail { min-width: 0; padding: 16px 18px 18px; border-radius: var(--mw-radius); }
.mw-detail-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.mw-detail-title { display: flex; align-items: flex-start; gap: 11px; min-width: 0; flex: 1 1 360px; }
.mw-detail-glyph {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  flex: none;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: color-mix(in srgb, var(--mw-accent) 14%, var(--bg-elev));
  color: var(--mw-accent);
  font-family: var(--font-display);
  font-size: 25px;
  line-height: 1;
}
.mw-detail-copy { min-width: 0; }
.mw-detail-badges { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; }
.mw-detail-copy h2 { margin: 4px 0 2px; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-3xl); font-weight: 600; line-height: 1.25; letter-spacing: -.01em; overflow-wrap: anywhere; }
.mw-detail-copy p { max-width: 86ch; margin: 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.mw-detail-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.mw-detail-actions .btn { min-height: 35px; padding: 7px 12px; border-radius: 9px; font-size: var(--fs-xs); white-space: nowrap; }
.mw-detail-note {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin-top: 11px;
  padding: 8px 10px;
  border: 1px solid var(--accent-line);
  border-radius: 9px;
  background: color-mix(in srgb, var(--accent-soft) 40%, var(--bg-elev));
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.6;
}
.mw-detail-note svg { flex: none; margin-top: 2px; color: var(--accent-ink); }
.mw-detail-note.is-ok { border-color: color-mix(in srgb, var(--ok) 28%, var(--border)); background: color-mix(in srgb, var(--ok-soft) 46%, var(--bg-elev)); }
.mw-detail-note.is-ok svg { color: var(--ok); }
.mw-detail-note.is-muted { border-color: var(--border); background: var(--bg-sunken); }
.mw-tabs { display: flex; gap: 2px; margin-top: 13px; border-bottom: 1px solid var(--border); overflow-x: auto; scrollbar-width: thin; }
.mw-tab {
  display: inline-flex;
  align-items: center;
  flex: none;
  gap: 5px;
  padding: 8px 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  background: transparent;
  color: var(--fg-muted);
  font: inherit;
  font-size: var(--fs-xs);
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: color .14s ease, border-color .14s ease;
}
.mw-tab:hover { color: var(--fg); }
.mw-tab.active { color: var(--accent-ink); border-bottom-color: var(--accent); }
.mw-tab-mark { padding: 0 5px; border-radius: var(--radius-full); background: var(--bg-sunken); color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; font-weight: 600; line-height: 1.6; }
.mw-tab-mark.ok { background: var(--ok-soft); color: var(--ok); }
.mw-tab-mark.bad { background: var(--danger-soft); color: var(--danger); }
.mw-tab-body { padding-top: 13px; }

/* 统计 */
.mw-stat-row { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 7px; margin-bottom: 14px; }
.mw-stat { padding: 8px 10px; border: 1px solid var(--border); border-radius: 10px; background: color-mix(in srgb, var(--bg) 56%, var(--bg-elev)); min-width: 0; }
.mw-stat span { display: block; color: var(--fg-faint); font-size: 10px; font-weight: 600; line-height: 1.4; }
.mw-stat strong { display: block; margin-top: 2px; color: var(--fg); font-family: var(--font-mono); font-size: var(--fs-xl); font-weight: 650; line-height: 1.25; }
.mw-stat strong small { color: var(--fg-muted); font-family: var(--font-sans); font-size: 10px; font-weight: 500; }

/* 通用小节 */
.mw-section { margin-top: 15px; }
.mw-section:first-of-type { margin-top: 0; }
.mw-section-head { display: flex; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; gap: 6px 14px; margin-bottom: 8px; }
.mw-section-head h3 { margin: 0; color: var(--fg); font-family: var(--font-sans); font-size: var(--fs-md); font-weight: 650; line-height: 1.4; }
.mw-section-hint { max-width: 54ch; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }

/* 属性预览 */
.mw-attr-groups { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px; align-items: start; }
.mw-attr-group { min-width: 0; padding: 10px 11px; border: 1px solid var(--border); border-radius: 11px; background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev)); }
.mw-attr-group > header { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding-bottom: 6px; border-bottom: 1px dashed var(--border); }
.mw-attr-group h4 { margin: 0; color: var(--fg); font-size: var(--fs-sm); font-weight: 650; }
.mw-attr-group > header span { flex: none; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; }
.mw-attr-group-desc { margin: 5px 0 0; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }
.mw-attr-list { display: flex; flex-direction: column; gap: 5px; margin-top: 6px; }
.mw-attr-row { min-width: 0; }
.mw-attr-line { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.mw-attr-name { color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.5; min-width: 0; }
.mw-attr-name small { margin-left: 3px; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; }
.mw-attr-line strong { flex: none; color: var(--fg); font-family: var(--font-mono); font-size: var(--fs-xs); font-weight: 600; white-space: nowrap; }
.mw-attr-bar { height: 3px; margin-top: 3px; overflow: hidden; border-radius: var(--radius-full); background: color-mix(in srgb, var(--border) 62%, var(--bg-sunken)); }
.mw-attr-bar i { display: block; height: 100%; border-radius: inherit; background: var(--mw-accent); opacity: .8; }
.mw-derived-list { display: flex; flex-direction: column; gap: 6px; margin-top: 7px; padding-top: 7px; border-top: 1px dashed var(--border); }
.mw-derived-row { min-width: 0; }
.mw-derived-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 7px; }
.mw-derived-head > span { display: inline-flex; align-items: center; gap: 4px; color: var(--fg); font-size: var(--fs-xs); font-weight: 650; }
.mw-derived-head em { padding: 0 4px; border: 1px solid var(--accent-line); border-radius: 4px; background: var(--accent-soft); color: var(--accent-ink); font-size: 9px; font-style: normal; font-weight: 600; }
.mw-derived-head code { color: var(--fg-muted); font-family: var(--font-mono); font-size: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.mw-derived-row p { margin: 2px 0 0; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }

/* 动作预览 */
.mw-action-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; align-items: start; }
.mw-action-card { min-width: 0; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); overflow: hidden; }
.mw-action-card summary { display: flex; align-items: flex-start; gap: 8px; padding: 8px 9px; cursor: pointer; list-style: none; user-select: none; }
.mw-action-card summary::-webkit-details-marker { display: none; }
.mw-action-card summary:hover { background: color-mix(in srgb, var(--bg-sunken) 46%, transparent); }
.mw-action-card[open] { border-color: var(--accent-line); }
.mw-action-icon { display: grid; place-items: center; width: 25px; height: 25px; flex: none; border: 1px solid var(--accent-line); border-radius: 7px; background: var(--accent-soft); color: var(--accent-ink); font-size: 11px; line-height: 1; }
.mw-action-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.mw-action-title { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 5px; }
.mw-action-title strong { color: var(--fg); font-size: var(--fs-xs); font-weight: 650; }
.mw-action-desc { color: var(--fg-muted); font-size: 10px; line-height: 1.55; }
.mw-req-line { display: flex; flex-wrap: wrap; gap: 3px; margin-top: 1px; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; }
.mw-req-line code { padding: 0 4px; border-radius: 3px; background: var(--bg-sunken); color: var(--fg-muted); }
.mw-action-more { flex: none; padding: 1px 6px; border: 1px solid var(--border); border-radius: var(--radius-full); color: var(--fg-faint); font-size: 9px; line-height: 1.6; }
.mw-action-card[open] .mw-action-more { display: none; }
.mw-action-body { padding: 8px 10px 10px; border-top: 1px dashed var(--border); background: color-mix(in srgb, var(--bg) 54%, var(--bg-elev)); }
.mw-rule-block { margin-top: 7px; }
.mw-rule-block:first-child { margin-top: 0; }
.mw-rule-block h5, .mw-build-block h4, .mw-sim-block h4, .mw-sim-samples h4 {
  margin: 0 0 4px;
  color: var(--fg-faint);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: .05em;
  line-height: 1.5;
}
.mw-rule-block ul { margin: 0; padding-left: 15px; }
.mw-rule-block li { margin: 3px 0; color: var(--fg-muted); font-size: 10px; line-height: 1.65; overflow-wrap: anywhere; }
.mw-rule-block code { padding: 0 4px; border-radius: 3px; background: var(--bg-sunken); color: var(--fg); font-family: var(--font-mono); font-size: 9px; }
.mw-outcome-effects { display: block; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; }
.mw-rule-empty { margin: 0; color: var(--fg-faint); font-size: 10px; }

/* 结局预览 */
.mw-ending-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 7px; }
.mw-ending { min-width: 0; padding: 9px 10px; border: 1px solid var(--border); border-left: 3px solid var(--border-strong); border-radius: 9px; background: color-mix(in srgb, var(--bg) 55%, var(--bg-elev)); }
.mw-ending.tone-good { border-left-color: var(--ok); }
.mw-ending.tone-bad { border-left-color: var(--danger); }
.mw-ending-head { display: flex; align-items: center; justify-content: space-between; gap: 7px; }
.mw-ending-head strong { color: var(--fg); font-size: var(--fs-xs); font-weight: 650; }
.mw-ending-head span { flex: none; color: var(--fg-faint); font-size: 9px; }
.mw-ending p { margin: 4px 0 5px; color: var(--fg-muted); font-size: 10px; line-height: 1.6; }
.mw-ending code { display: block; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; line-height: 1.6; overflow-wrap: anywhere; }

/* 投影预览 */
.mw-projection-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); gap: 10px; align-items: start; }
.mw-projection-meta { padding: 10px 11px; border: 1px solid var(--border); border-radius: 10px; background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev)); }
.mw-meta-line { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 4px 0; border-top: 1px dashed var(--border); font-size: 10px; line-height: 1.6; }
.mw-meta-line:first-child { border-top: 0; padding-top: 0; }
.mw-meta-line > span:first-child { flex: none; color: var(--fg-faint); }
.mw-meta-line strong { color: var(--fg-muted); font-weight: 500; text-align: right; overflow-wrap: anywhere; }
.mw-meta-line.is-column { flex-direction: column; align-items: flex-start; gap: 2px; }
.mw-meta-line p { margin: 0; color: var(--fg-muted); }
.mw-focus-chips { display: flex; flex-wrap: wrap; gap: 3px; justify-content: flex-end; }
.mw-projection-caption { margin-bottom: 4px; color: var(--fg-faint); font-size: 9px; line-height: 1.5; }
.mw-pre {
  max-height: 260px;
  margin: 0;
  padding: 9px 10px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg-sunken) 60%, var(--bg-elev));
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: 10px;
  line-height: 1.72;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* ── 自动模拟 tab ─────────────────────────────────────────────────────── */
.mw-empty-panel { display: flex; flex-direction: column; align-items: center; gap: 7px; padding: 26px 16px; border: 1px dashed var(--border); border-radius: 11px; background: color-mix(in srgb, var(--bg-sunken) 38%, transparent); text-align: center; color: var(--fg-muted); }
.mw-empty-panel h3 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; }
.mw-empty-panel p { max-width: 58ch; margin: 0; font-size: var(--fs-xs); line-height: 1.65; }
.mw-sim-summary { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 9px; margin-bottom: 9px; }
.mw-sim-verdict { display: flex; align-items: flex-start; gap: 8px; }
.mw-sim-verdict.ok > svg { color: var(--ok); flex: none; margin-top: 2px; }
.mw-sim-verdict.bad > svg { color: var(--danger); flex: none; margin-top: 2px; }
.mw-sim-verdict div { display: flex; flex-direction: column; gap: 1px; }
.mw-sim-verdict strong { color: var(--fg); font-size: var(--fs-sm); font-weight: 650; }
.mw-sim-verdict span { color: var(--fg-muted); font-size: var(--fs-2xs); line-height: 1.55; }
.mw-check-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; margin-bottom: 10px; }
.mw-check { display: flex; align-items: flex-start; gap: 7px; padding: 8px 9px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); }
.mw-check.ok > svg { color: var(--ok); flex: none; margin-top: 1px; }
.mw-check.bad { border-color: color-mix(in srgb, var(--danger) 32%, var(--border)); background: color-mix(in srgb, var(--danger-soft) 32%, var(--bg-elev)); }
.mw-check.bad > svg { color: var(--danger); flex: none; margin-top: 1px; }
.mw-check div { min-width: 0; }
.mw-check strong { display: block; color: var(--fg); font-size: var(--fs-xs); font-weight: 650; line-height: 1.45; }
.mw-check span { display: block; margin-top: 1px; color: var(--fg-faint); font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.mw-anomalies { margin-bottom: 9px; padding: 9px 10px; border: 1px solid color-mix(in srgb, var(--danger) 32%, var(--border)); border-radius: 9px; background: color-mix(in srgb, var(--danger-soft) 32%, var(--bg-elev)); }
.mw-sim-columns { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; margin-top: 10px; }
.mw-sim-block { min-width: 0; padding: 10px 11px; border: 1px solid var(--border); border-radius: 10px; background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev)); }
.mw-dist-list { display: flex; flex-direction: column; gap: 5px; }
.mw-dist-row { display: grid; grid-template-columns: 82px minmax(0, 1fr) 44px; align-items: center; gap: 7px; color: var(--fg-muted); font-size: var(--fs-2xs); }
.mw-dist-label { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.mw-dist-track { height: 6px; overflow: hidden; border-radius: var(--radius-full); background: var(--bg-sunken); }
.mw-dist-track i { display: block; height: 100%; border-radius: inherit; background: var(--mw-accent); opacity: .82; }
.mw-dist-row strong { color: var(--fg); font-family: var(--font-mono); font-size: 10px; font-weight: 600; text-align: right; }
.mw-action-counts { display: flex; flex-wrap: wrap; gap: 4px; }
.mw-action-counts span { display: inline-flex; align-items: center; gap: 4px; padding: 2px 6px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; line-height: 1.55; }
.mw-action-counts b { color: var(--fg); font-family: var(--font-mono); font-weight: 600; }
.mw-action-counts span.is-zero { opacity: .55; }
.mw-sim-warnings { margin-top: 10px; padding: 9px 11px; border: 1px solid var(--border); border-radius: 10px; background: color-mix(in srgb, var(--warn-soft) 30%, var(--bg-elev)); }
.mw-sim-samples { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; margin-top: 10px; }
.mw-sample-log { display: flex; flex-direction: column; gap: 5px; }
.mw-sample-event { display: flex; align-items: flex-start; gap: 6px; padding: 6px 7px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-elev); }
.mw-sample-event > .mw-chip { flex: none; }
.mw-sample-event strong { color: var(--fg); font-size: 10px; font-weight: 650; }
.mw-sample-event p { margin: 1px 0 0; color: var(--fg-muted); font-size: 10px; line-height: 1.55; }
.mw-empty-inline { margin: 0; color: var(--fg-faint); font-size: var(--fs-2xs); line-height: 1.65; }

/* ── 生成与校验记录 tab ───────────────────────────────────────────────── */
.mw-build-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 11px; align-items: start; }
.mw-build-block { min-width: 0; padding: 11px 12px; border: 1px solid var(--border); border-radius: 11px; background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev)); }
.mw-build-block > h3 { margin: 0 0 5px; color: var(--fg); font-size: var(--fs-md); font-weight: 650; }
.mw-build-prompt { margin: 0 0 7px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; overflow-wrap: anywhere; }
.mw-facts { display: grid; gap: 4px; margin: 0; }
.mw-facts > div { display: flex; align-items: baseline; justify-content: space-between; gap: 9px; padding: 4px 0; border-top: 1px dashed var(--border); font-size: 10px; line-height: 1.6; }
.mw-facts > div:first-child { border-top: 0; }
.mw-facts dt { flex: none; color: var(--fg-faint); }
.mw-facts dd { margin: 0; color: var(--fg-muted); text-align: right; overflow-wrap: anywhere; }
.mw-build-block-inner { margin-top: 10px; padding-top: 9px; border-top: 1px dashed var(--border); }
.mw-note-list li, .mw-error-list li { margin: 3px 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; overflow-wrap: anywhere; }
.mw-error-list li { color: var(--danger); }
.mw-note-list code { padding: 0 4px; border-radius: 3px; background: var(--bg-elev); color: var(--fg); font-family: var(--font-mono); font-size: 10px; }
.mw-gate { display: flex; align-items: center; gap: 6px; margin: 5px 0 7px; padding: 7px 9px; border: 1px solid var(--border); border-radius: 8px; color: var(--fg-muted); font-size: var(--fs-xs); }
.mw-gate.ok { border-color: color-mix(in srgb, var(--ok) 28%, var(--border)); background: color-mix(in srgb, var(--ok-soft) 44%, var(--bg-elev)); color: var(--ok); }
.mw-gate.bad { border-color: color-mix(in srgb, var(--danger) 28%, var(--border)); background: var(--danger-soft); color: var(--danger); }
/* ── v2：权限声明 / 自定义面板 / 规则钩子 / 导入导出 ─────────────────── */
.mw-library-tools { display: flex; align-items: center; gap: 3px; flex: none; }
.mw-import-btn.btn { min-height: 27px; padding: 3px 7px; font-size: 10px; white-space: nowrap; }
.mw-file-input { display: none; }
.mw-perm-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 6px;
  margin: 0 0 12px;
  padding: 7px 9px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg) 54%, var(--bg-elev));
}
.mw-perm-title { flex: none; color: var(--fg-faint); font-size: 10px; font-weight: 700; letter-spacing: .06em; }
.mw-perm-chip {
  padding: 1px 7px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-elev);
  color: var(--fg-faint);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.65;
  white-space: nowrap;
}
.mw-perm-chip.is-granted { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.mw-perm-secure { margin-left: auto; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }
.mw-panel-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px; align-items: stretch; }
.mw-custom-panel {
  min-width: 0;
  padding: 11px 12px;
  border: 1px solid var(--border);
  border-top: 2px solid color-mix(in srgb, var(--mw-accent) 62%, var(--border));
  border-radius: 11px;
  background:
    radial-gradient(circle at 100% 0%, color-mix(in srgb, var(--mw-accent) 8%, transparent), transparent 56%),
    color-mix(in srgb, var(--bg) 48%, var(--bg-elev));
}
.mw-custom-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.mw-custom-panel-head h4 { margin: 0; color: var(--fg); font-family: var(--font-sans); font-size: var(--fs-sm); font-weight: 650; line-height: 1.4; }
.mw-custom-panel-head p { margin: 1px 0 0; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }
.mw-custom-panel-head > code { flex: none; padding: 1px 5px; border: 1px solid var(--border); border-radius: 4px; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; line-height: 1.6; }
.mw-panel-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 5px 9px; }
.mw-custom-panel.is-cards .mw-panel-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.mw-panel-metric { min-width: 0; padding: 5px 7px; border: 1px solid var(--border); border-radius: 8px; background: color-mix(in srgb, var(--bg-elev) 78%, var(--bg)); }
.mw-panel-metric.is-derived { border-style: dashed; background: color-mix(in srgb, var(--accent-soft) 22%, var(--bg-elev)); }
.mw-panel-metric-line { display: flex; align-items: baseline; justify-content: space-between; gap: 5px; }
.mw-panel-metric-line > span { display: inline-flex; align-items: center; gap: 3px; min-width: 0; color: var(--fg-muted); font-size: 10px; line-height: 1.5; }
.mw-panel-metric-line em { padding: 0 3px; border: 1px solid var(--accent-line); border-radius: 3px; background: var(--accent-soft); color: var(--accent-ink); font-size: 8px; font-style: normal; font-weight: 600; }
.mw-panel-metric-line strong { flex: none; color: var(--fg); font-family: var(--font-mono); font-size: var(--fs-xs); font-weight: 650; line-height: 1.4; white-space: nowrap; }
.mw-panel-metric-line code { display: block; min-width: 0; max-width: 64%; overflow: hidden; color: var(--fg-muted); font-family: var(--font-mono); font-size: 9px; line-height: 1.4; text-align: right; text-overflow: ellipsis; white-space: nowrap; }
.mw-custom-panel-foot { margin: 8px 0 0; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }
.mw-hook-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; align-items: start; }
.mw-hook-card {
  min-width: 0;
  padding: 10px 11px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--warn);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev));
}
.mw-hook-head { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; }
.mw-hook-head strong { color: var(--fg); font-size: var(--fs-xs); font-weight: 650; }
.mw-hook-head > code { margin-left: auto; color: var(--fg-faint); font-family: var(--font-mono); font-size: 9px; }
.mw-hook-message { margin: 5px 0 0; color: var(--fg-muted); font-family: var(--font-serif); font-size: 11px; line-height: 1.65; }
.mw-hook-rule { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px; margin-top: 6px; color: var(--fg-muted); font-size: 10px; line-height: 1.6; }
.mw-hook-rule code, .mw-hook-effects code { padding: 0 4px; border-radius: 3px; background: var(--bg-sunken); color: var(--fg); font-family: var(--font-mono); font-size: 9px; }
.mw-hook-effects { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.mw-hook-effects span { display: inline-flex; }
.is-spin { animation: mw-spin 0.9s linear infinite; }
.btn.ghost.tiny { min-height: 28px; padding: 3px 8px; border-radius: 7px; font-size: var(--fs-2xs); }
@keyframes mw-spin { to { transform: rotate(360deg); } }

@media (prefers-reduced-motion: reduce) {
  .is-spin { animation: none; }
}
@media (max-width: 1100px) {
  .mw-layout { grid-template-columns: 236px minmax(0, 1fr); }
  .mw-ending-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .mw-stat-row { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .mw-projection-grid, .mw-build-grid, .mw-sim-samples { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 860px) {
  .mw-hero { align-items: flex-start; flex-direction: column; gap: 9px; }
  .mw-hero h1 { font-size: var(--fs-4xl); }
  .mw-layout { grid-template-columns: minmax(0, 1fr); }
  .mw-library { position: static; max-height: none; overflow: visible; }
  .mw-pack-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .mw-library-foot { display: none; }
  .mw-action-grid, .mw-attr-groups { grid-template-columns: minmax(0, 1fr); }
  .mw-panel-grid, .mw-hook-grid { grid-template-columns: minmax(0, 1fr); }
  .mw-check-grid, .mw-sim-columns { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 600px) {
  .mw-hero h1 { font-size: var(--fs-3xl); }
  .mw-hero-side { width: 100%; }
  .mw-hero-side .btn { flex: 1 1 auto; }
  .mw-composer { padding: 12px; }
  .mw-composer-head { flex-direction: column; gap: 4px; }
  .mw-source-note { max-width: none; text-align: left; }
  .mw-composer-actions { align-items: stretch; flex-direction: column; }
  .mw-buttons { width: 100%; }
  .mw-buttons .btn { flex: 1 1 auto; }
  .mw-detail { padding: 12px; }
  .mw-detail-copy h2 { font-size: var(--fs-2xl); }
  .mw-detail-glyph { width: 38px; height: 38px; border-radius: 10px; font-size: 21px; }
  .mw-detail-actions { width: 100%; }
  .mw-detail-actions .btn, .mw-detail-actions a { flex: 1 1 auto; }
  .mw-stat-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .mw-ending-grid { grid-template-columns: minmax(0, 1fr); }
  .mw-pack-list { grid-template-columns: minmax(0, 1fr); }
  .mw-section-hint { max-width: none; }
  .mw-perm-secure { margin-left: 0; flex-basis: 100%; }
  .mw-custom-panel.is-cards .mw-panel-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .mw-projection-meta { padding: 8px 9px; }
  .mw-attempt { align-items: flex-start; }
}
</style>
