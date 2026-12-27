<script setup lang="ts">
/**
 * 创作工坊（WritingPack v1）：把文游的「包 + 工坊」推广到写作工作流 / 章节视图 / 设定面板。
 *
 * 同一套作者流程：自然语言提需求 → 生成/修改只读声明式写作包 → 校验 + 中性样例预览自检 →
 * 按当前作品启用 → 在「运行视图」与助手右栏看到真实作品数据驱动的清单/视图。
 * 边界：写作包只读展示，不写数据库、不改提示词、不改既有生成/章纲管线；未启用任何包时旧界面不变。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import {
  ArrowLeft, BookOpen, CircleAlert, CircleCheck, Feather, LoaderCircle,
  RefreshCw, Sparkles,
} from "@lucide/vue";
import { api } from "@/api/client";
import type {
  WritingPackPreview, WritingPackRecord, WritingPackRuntime, WritingPackSurface,
} from "@/api/writingPacks";
import ProjectNav from "@/components/ProjectNav.vue";
import WritingPackRenderer from "@/components/WritingPackRenderer.vue";
import { errorText } from "@/utils/errors";

const route = useRoute();
const pid = Number(route.params.id);

const SURFACES: Record<WritingPackSurface, string> = {
  workflow: "写作工作流", chapter_view: "章节视图", setting_panel: "设定面板",
};
const SURFACE_HINTS: Record<WritingPackSurface, string> = {
  workflow: "给写作流程加一套可对照的检查清单；意见只读展示，不改系统工序链与生成管线。",
  chapter_view: "把章纲、章纲/正文进度与字数排成一张只读章节表；列只能引用受控数据源。",
  setting_panel: "从剧情圣经、关系、伏笔与设定卡生成只读设定面板；只展示已有数据，不回写设定。",
};
const RUNTIME_TABS: WritingPackSurface[] = ["workflow", "chapter_view", "setting_panel"];
const SOURCE_LABELS: Record<string, string> = {
  builtin: "内置写作包模板",
  local_template: "离线示范模板（未调用真实模型）",
  local_fallback: "离线兜底模板（未调用真实模型）",
  llm: "助手模型生成",
};

interface Example {
  label: string; hint: string; prompt: string; mode: "new" | "edit";
}
const EXAMPLES: Example[] = [
  {
    label: "章节视图 · 悬疑章板", hint: "离线模板",
    prompt: "给悬疑连载做一套章节视图，能看到章名、章纲、进度和字数", mode: "new",
  },
  {
    label: "设定面板 · 人物动机板", hint: "离线模板",
    prompt: "做一个设定面板，突出人物动机和待回收伏笔", mode: "new",
  },
  {
    label: "工作流 · 悬疑三幕清单", hint: "离线模板",
    prompt: "给写作工作流加一套悬疑三幕检查清单", mode: "new",
  },
  {
    label: "修改工作流 · 加检查项", hint: "离线编辑示例 · 先选中工作流",
    prompt: "给工作流加一条检查项「每个线索都要有回收」", mode: "edit",
  },
];

const packs = ref<WritingPackRecord[]>([]);
const runtime = ref<WritingPackRuntime | null>(null);
const selectedId = ref("");
const loading = ref(true);
const loadError = ref("");
const actionError = ref("");
const notice = ref<{ kind: "ok" | "bad" | "warn" | "info"; text: string } | null>(null);
const prompt = ref("");
const busyKind = ref<"" | "generating" | "editing" | "validating" | "enabling" | "disabling">("");
const tab = ref<"workshop" | "runtime">("workshop");
const runtimeTab = ref<WritingPackSurface>("workflow");

const selected = computed<WritingPackRecord | null>(() =>
  packs.value.find(p => p.id === selectedId.value) ?? null);
const selectedPreview = computed<WritingPackPreview | null>(() => selected.value?.preview ?? null);
const selectedEnabled = computed(() => !!selected.value && isEnabledForProject(selected.value));
const busy = computed(() => !!busyKind.value);
const busyText = computed(() => {
  switch (busyKind.value) {
    case "generating": return "正在生成写作包并运行校验/预览自检…";
    case "editing": return "正在修改写作包并重新校验…";
    case "validating": return "正在校验并刷新样例预览…";
    case "enabling": return "正在校验并启用当前写作包…";
    case "disabling": return "正在停用当前写作包…";
    default: return "";
  }
});
const workflowPacks = computed(() => runtime.value?.workflow ?? []);
const chapterPacks = computed(() => runtime.value?.chapter_views ?? []);
const settingPacks = computed(() => runtime.value?.setting_panels ?? []);
const runtimeCounts = computed<Record<WritingPackSurface, number>>(() => ({
  workflow: workflowPacks.value.length,
  chapter_view: chapterPacks.value.length,
  setting_panel: settingPacks.value.length,
}));
const runtimeCards = computed<WritingPackPreview[]>(() => {
  const rt = runtime.value;
  if (!rt) return [];
  if (runtimeTab.value === "workflow") return rt.workflow as WritingPackPreview[];
  if (runtimeTab.value === "chapter_view") return rt.chapter_views as WritingPackPreview[];
  return rt.setting_panels as WritingPackPreview[];
});
const summary = computed(() => runtime.value?.context_summary ?? null);
const projectTitle = computed(() => runtime.value?.project_title || "当前作品");
const selectedSourceLabel = computed(() => SOURCE_LABELS[selected.value?.generation?.source || ""] || selected.value?.generation?.source || "—");
const selectedEnabledAt = computed(() => selected.value?.enabled_at?.[String(pid)] || "");
const activeCount = computed(() => runtime.value?.active_count ?? 0);
const surfacePage = computed<{ to: string; label: string } | null>(() => {
  if (runtimeTab.value === "chapter_view") return { to: `/projects/${pid}/chapter-view`, label: "打开章节视图页" };
  if (runtimeTab.value === "setting_panel") return { to: `/projects/${pid}/setting-panel`, label: "打开设定面板页" };
  return null;
});

function isEnabledForProject(rec: WritingPackRecord): boolean {
  return (rec.enabled_projects ?? []).map(Number).includes(pid);
}
function surfaceLabel(surface: string): string {
  return SURFACES[surface as WritingPackSurface] ?? surface;
}
function shortTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}
function upsert(rec: WritingPackRecord): void {
  const idx = packs.value.findIndex(p => p.id === rec.id);
  if (idx >= 0) packs.value.splice(idx, 1, rec);
  else packs.value.push(rec);
}

async function loadAll(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    const [list, rt] = await Promise.all([api.writingPacks(), api.writingPackRuntime(pid)]);
    packs.value = list.packs ?? [];
    runtime.value = rt;
    if (!selectedId.value || !packs.value.some(p => p.id === selectedId.value)) {
      selectedId.value = packs.value[0]?.id ?? "";
    }
  } catch (err) {
    loadError.value = errorText(err);
  } finally {
    loading.value = false;
  }
}

async function refreshRuntime(silent = true): Promise<void> {
  try {
    runtime.value = await api.writingPackRuntime(pid);
  } catch (err) {
    if (!silent) actionError.value = errorText(err);
  }
}

async function refreshPacks(): Promise<void> {
  try {
    const list = await api.writingPacks();
    packs.value = list.packs ?? [];
  } catch { /* 保留当前列表 */ }
}

function selectPack(id: string): void {
  if (busy.value) return;
  selectedId.value = id;
  actionError.value = "";
}

function applyExample(ex: Example): void {
  if (busy.value) return;
  prompt.value = ex.prompt;
  actionError.value = "";
  notice.value = null;
  if (ex.mode === "edit") {
    const current = selected.value;
    if (!current || current.pack.surface !== "workflow") {
      const wf = packs.value.find(p => p.pack.surface === "workflow");
      if (wf) selectedId.value = wf.id;
    }
    tab.value = "workshop";
  }
}

async function generateNew(): Promise<void> {
  if (busy.value) return;
  actionError.value = "";
  notice.value = null;
  const text = prompt.value.trim();
  if (text.length < 2) { actionError.value = "请先写下想要的工作流、章节视图或设定面板（至少 2 个字）。"; return; }
  busyKind.value = "generating";
  try {
    const res = await api.generateWritingPack({ prompt: text });
    upsert(res.record);
    selectedId.value = res.record.id;
    prompt.value = "";
    tab.value = "workshop";
    notice.value = {
      kind: "ok",
      text: `已生成写作包「${res.record.pack.name}」（${surfaceLabel(res.record.pack.surface)} · r${res.record.revision}）；${SOURCE_LABELS[res.record.generation.source] || res.record.generation.source}；校验与样例预览已通过，尚未在本作品启用。`,
    };
    await refreshRuntime();
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    busyKind.value = "";
  }
}

async function editSelected(): Promise<void> {
  if (busy.value || !selected.value) return;
  actionError.value = "";
  notice.value = null;
  const text = prompt.value.trim();
  if (text.length < 2) { actionError.value = "请先写下想怎么修改当前写作包（至少 2 个字）。"; return; }
  const target = selected.value;
  busyKind.value = "editing";
  try {
    const res = await api.generateWritingPack({
      prompt: text, pack_id: target.id, base_revision: target.revision,
    });
    upsert(res.record);
    selectedId.value = res.record.id;
    prompt.value = "";
    if (res.forked) {
      notice.value = {
        kind: "ok",
        text: `已从内置模板 fork 出「${res.record.pack.name}」（r${res.record.revision}）；内置原包保持原样，新副本尚未在本作品启用。`,
      };
    } else {
      notice.value = {
        kind: "warn",
        text: `已更新「${res.record.pack.name}」到 r${res.record.revision}；为安全起见已重置启用状态，请重新校验并启用。`,
      };
    }
    await refreshRuntime();
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    busyKind.value = "";
  }
}

async function validateSelected(): Promise<void> {
  if (busy.value || !selected.value) return;
  actionError.value = "";
  notice.value = null;
  busyKind.value = "validating";
  try {
    const res = await api.validateWritingPack(selected.value.id);
    upsert(res.record);
    if (res.ok) {
      notice.value = { kind: "ok", text: `「${res.record.pack.name}」校验与样例预览自检通过（r${res.record.revision}）。` };
    } else {
      actionError.value = `校验/预览自检未通过：${(res.validation.errors || []).slice(0, 3).join("；") || "未知错误"}`;
    }
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    busyKind.value = "";
  }
}

async function enableSelected(): Promise<void> {
  if (busy.value || !selected.value) return;
  actionError.value = "";
  notice.value = null;
  const target = selected.value;
  busyKind.value = "enabling";
  try {
    const res = await api.enableWritingPack(target.id, pid, target.revision);
    upsert(res.record);
    runtimeTab.value = res.record.pack.surface;
    await refreshRuntime();
    notice.value = {
      kind: "ok",
      text: `已在本作品启用「${res.record.pack.name}」；切到「运行视图」即可看到真实作品数据驱动的${surfaceLabel(res.record.pack.surface)}。`,
    };
  } catch (err) {
    actionError.value = errorText(err);
    await refreshPacks();
    await refreshRuntime();
  } finally {
    busyKind.value = "";
  }
}

async function disableSelected(): Promise<void> {
  if (busy.value || !selected.value) return;
  actionError.value = "";
  notice.value = null;
  const target = selected.value;
  busyKind.value = "disabling";
  try {
    const res = await api.disableWritingPack(target.id, pid);
    upsert(res.record);
    await refreshRuntime();
    notice.value = { kind: "warn", text: `已在本作品停用「${res.record.pack.name}」；其他作品不受影响，运行视图已更新。` };
  } catch (err) {
    actionError.value = errorText(err);
    await refreshPacks();
    await refreshRuntime();
  } finally {
    busyKind.value = "";
  }
}

async function refreshAll(): Promise<void> {
  if (busy.value) return;
  actionError.value = "";
  await refreshPacks();
  await refreshRuntime(false);
  if (!packs.value.some(p => p.id === selectedId.value)) selectedId.value = packs.value[0]?.id ?? "";
}

function openRuntime(surface?: WritingPackSurface): void {
  if (surface) runtimeTab.value = surface;
  tab.value = "runtime";
}
function openWorkshop(): void {
  tab.value = "workshop";
}

onMounted(() => { void loadAll(); });
</script>

<template>
  <div class="ww-page">
    <ProjectNav :project-id="pid" />

    <header class="ww-hero">
      <div class="ww-hero-copy">
        <div class="ww-eyebrow"><span class="ww-dot"></span>写作分区 · 创作工坊</div>
        <div class="ww-title-row">
          <span class="ww-mark" aria-hidden="true"><Feather :size="18" /></span>
          <h1>创作工坊</h1>
          <span class="ww-schema">WritingPack v1 · 只读写作包</span>
        </div>
        <p class="ww-lead">
          把文游的「包 + 工坊」带到写作侧：用一句需求生成或修改只读的写作包，运行校验与样例预览自检，再按当前作品启用。
          写作包只声明<strong>工作流检查清单</strong>、<strong>章节视图列</strong>与<strong>设定面板分组</strong>，不写数据库、不改提示词与既有生成/章纲管线。
        </p>
        <div class="ww-flow" aria-label="创作工坊流程">
          <span><Sparkles :size="13" />自然语言提需求</span>
          <span><CircleCheck :size="13" />校验 + 样例预览自检</span>
          <span><BookOpen :size="13" />按作品启用</span>
          <span><Feather :size="13" />只读展示，不改作品数据</span>
        </div>
      </div>
      <div class="ww-hero-side">
        <router-link class="btn" :to="`/projects/${pid}`"><ArrowLeft :size="15" /> 返回写作台</router-link>
        <router-link class="btn" :to="`/projects/${pid}/assistant`">打开助手</router-link>
      </div>
    </header>

    <div v-if="loadError && !packs.length" class="ww-alert bad" role="alert">
      <CircleAlert :size="16" /><span>{{ loadError }}</span>
      <button class="btn ghost" type="button" @click="loadAll">重试</button>
    </div>

    <div v-if="loading" class="ww-loading" role="status">
      <LoaderCircle :size="18" class="ww-spin" /> 正在读取写作包与当前作品的运行视图…
    </div>

    <template v-else>
      <div class="ww-summarybar">
        <span class="ww-summary-main"><BookOpen :size="14" /> 当前作品 <strong>{{ projectTitle }}</strong></span>
        <span v-if="summary" class="ww-summary-facts">
          章纲 {{ summary.outline_chapters }} 章 · 已写正文 {{ summary.written_chapters }} 章 · 角色 {{ summary.characters }} · 伏笔 {{ summary.foreshadowing }} · 设定卡 {{ summary.story_cards }}
        </span>
        <span class="ww-summary-active">本作品已启用 <strong>{{ activeCount }}</strong> 个写作包</span>
      </div>

      <div class="ww-tabs" role="tablist" aria-label="创作工坊视图">
        <button
          type="button" role="tab" class="ww-tab" :class="{ active: tab === 'workshop' }"
          :aria-selected="tab === 'workshop'" :disabled="busy" data-testid="ww-tab-workshop"
          @click="tab = 'workshop'"
        >工坊<span>写作包与预览</span></button>
        <button
          type="button" role="tab" class="ww-tab" :class="{ active: tab === 'runtime' }"
          :aria-selected="tab === 'runtime'" data-testid="ww-tab-runtime"
          @click="tab = 'runtime'"
        >运行视图<span>已启用 {{ activeCount }} 个 · 真实作品数据</span></button>
      </div>

      <div v-if="notice" class="ww-alert" :class="notice.kind" role="status" data-testid="ww-notice">
        <CircleCheck v-if="notice.kind === 'ok'" :size="16" /><CircleAlert v-else :size="16" />
        <span>{{ notice.text }}</span>
        <button class="ww-x" type="button" aria-label="关闭提示" @click="notice = null">×</button>
      </div>
      <div v-if="actionError" class="ww-alert bad" role="alert" data-testid="ww-action-error">
        <CircleAlert :size="16" /><span>{{ actionError }}</span>
      </div>
      <div v-if="busyText" class="ww-progress" role="status" data-testid="ww-progress">
        <LoaderCircle :size="16" class="ww-spin" /><span>{{ busyText }}</span>
      </div>

      <!-- 工坊：写作包列表 / 生成编辑 / 校验与预览 / 启停 -->
      <div v-if="tab === 'workshop'" class="ww-layout">
        <aside class="ww-left">
          <section class="card ww-card ww-composer" data-testid="ww-composer">
            <div class="ww-card-head">
              <div><div class="ww-kicker">新建 / 修改</div><h2>用一句需求写包</h2></div>
              <span class="ww-pill">WritingPack v1</span>
            </div>
            <p class="ww-hint">
              描述想要的<strong>工作流清单</strong>、<strong>章节视图</strong>或<strong>设定面板</strong>；生成后先看校验与样例预览，再按当前作品启用。未配置真实模型时使用离线示范模板（会明确标注）。
            </p>
            <div class="ww-field">
              <div class="ww-label-row">
                <label for="ww-prompt">需求描述</label>
                <span class="ww-counter">{{ prompt.length }}/1200</span>
              </div>
              <textarea
                id="ww-prompt" v-model="prompt" rows="4" maxlength="1200" :disabled="busy"
                placeholder="例如：做一个设定面板，突出人物动机和待回收伏笔；或：给工作流加一条检查项「每个线索都要有回收」"
                data-testid="ww-prompt"
              ></textarea>
            </div>
            <div class="ww-examples">
              <span class="ww-label">示例需求</span>
              <div class="ww-example-list">
                <button
                  v-for="(ex, idx) in EXAMPLES" :key="ex.label" type="button" class="ww-example"
                  :disabled="busy" :data-testid="`ww-example-${idx}`" @click="applyExample(ex)"
                >
                  <strong>{{ ex.label }}</strong><small>{{ ex.hint }}</small>
                </button>
              </div>
            </div>
            <div class="ww-compose-actions">
              <button class="btn primary" type="button" :disabled="busy || !prompt.trim()" data-testid="ww-generate" @click="generateNew">
                <Sparkles :size="14" /> 生成新写作包
              </button>
              <button
                class="btn" type="button" :disabled="busy || !prompt.trim() || !selected"
                :title="selected ? `修改「${selected.pack.name}」${selected.builtin ? '（将 fork 副本）' : '（原地升级 revision）'}` : '先选中一个写作包'"
                data-testid="ww-edit" @click="editSelected"
              >
                修改当前写作包
              </button>
            </div>
            <p class="ww-hint ww-compose-hint">
              当前修改对象：<strong>{{ selected ? selected.pack.name : "未选中" }}</strong>
              <template v-if="selected?.builtin">（内置模板只读，修改会自动 fork 自定义副本）</template>
              <template v-else-if="selected">（r{{ selected.revision }}；修改后需重新校验并启用）</template>
            </p>
          </section>

          <section class="card ww-card ww-list" aria-label="写作包列表">
            <div class="ww-card-head">
              <div><div class="ww-kicker">写作包</div><h2>内置模板 + 自定义</h2></div>
              <button class="btn ghost ww-refresh" type="button" :disabled="busy" title="刷新写作包与运行视图" data-testid="ww-refresh" @click="refreshAll">
                <RefreshCw :size="14" />
              </button>
            </div>
            <div v-if="!packs.length" class="ww-empty-inline">还没有写作包。</div>
            <div v-else class="ww-pack-list">
              <button
                v-for="p in packs" :key="p.id" type="button" class="ww-pack-row"
                :class="{ selected: p.id === selectedId }" :disabled="busy"
                :aria-current="p.id === selectedId ? 'true' : undefined"
                :data-testid="'ww-pack-row'" :data-pack-id="p.id" @click="selectPack(p.id)"
              >
                <span class="ww-pack-glyph" :style="{ '--ww-pack-accent': p.pack.accent }" aria-hidden="true">{{ p.pack.glyph }}</span>
                <span class="ww-pack-main">
                  <span class="ww-pack-title">{{ p.pack.name }}</span>
                  <span class="ww-pack-meta">
                    <span class="ww-pill">{{ surfaceLabel(p.pack.surface) }}</span>
                    <span class="ww-pill">{{ p.builtin ? "内置模板" : "自定义" }}</span>
                    <span v-if="isEnabledForProject(p)" class="ww-pill on" data-testid="ww-row-enabled">本作品已启用</span>
                    <span class="ww-rev">r{{ p.revision }}</span>
                  </span>
                </span>
              </button>
            </div>
            <p class="ww-footnote">
              写作包只保存在本地文件（`writing_pack_dir`），不写入作品数据库；启用状态按作品记录。
            </p>
          </section>
        </aside>

        <section v-if="selected" class="card ww-card ww-detail" data-testid="ww-detail">
          <div class="ww-detail-head">
            <div class="ww-detail-title">
              <div class="ww-kicker">{{ surfaceLabel(selected.pack.surface) }} · {{ selected.builtin ? "内置模板" : "自定义写作包" }}</div>
              <div class="ww-detail-name">
                <span class="ww-pack-glyph big" :style="{ '--ww-pack-accent': selected.pack.accent }" aria-hidden="true">{{ selected.pack.glyph }}</span>
                <h2>{{ selected.pack.name }}</h2>
              </div>
              <div class="ww-badges">
                <span class="ww-pill">r{{ selected.revision }}</span>
                <span class="ww-pill" data-testid="ww-source">{{ selectedSourceLabel }}</span>
                <span v-if="selected.validation?.ok" class="ww-status ok" data-testid="ww-validation-status"><CircleCheck :size="13" /> 校验 / 预览通过</span>
                <span v-else class="ww-status bad" data-testid="ww-validation-status"><CircleAlert :size="13" /> 校验 / 预览未通过</span>
                <span v-if="selectedEnabled" class="ww-status on" data-testid="ww-enabled-badge"><CircleCheck :size="13" /> 已在本作品启用</span>
                <span v-else class="ww-status muted" data-testid="ww-enabled-badge">未在本作品启用</span>
              </div>
            </div>
            <div class="ww-detail-actions">
              <button class="btn" type="button" :disabled="busy" data-testid="ww-validate" @click="validateSelected">
                <RefreshCw :size="14" :class="{ 'ww-spin': busyKind === 'validating' }" /> 校验并刷新预览
              </button>
              <button v-if="!selectedEnabled" class="btn primary" type="button" :disabled="busy" data-testid="ww-enable" @click="enableSelected">
                <CircleCheck :size="15" /> 启用（本作品）
              </button>
              <button v-else class="btn" type="button" :disabled="busy" data-testid="ww-disable" @click="disableSelected">
                停用（本作品）
              </button>
              <button v-if="selectedEnabled" class="btn ghost" type="button" data-testid="ww-go-runtime" @click="openRuntime(selected.pack.surface)">
                查看运行视图
              </button>
            </div>
          </div>

          <p class="ww-desc">{{ selected.pack.description }}</p>
          <dl class="ww-facts">
            <div><dt>包 ID</dt><dd><code>{{ selected.id }}</code></dd></div>
            <div><dt>更新于</dt><dd>{{ shortTime(selected.updated_at) }}</dd></div>
            <div><dt>来源</dt><dd>{{ selectedSourceLabel }}</dd></div>
            <div v-if="selectedEnabled"><dt>本作品启用时间</dt><dd>{{ shortTime(selectedEnabledAt) }}</dd></div>
            <div v-if="selected.generation?.forked_from"><dt>fork 自</dt><dd><code>{{ selected.generation.forked_from }}</code></dd></div>
          </dl>

          <div v-if="selected.validation && !selected.validation.ok" class="ww-alert bad" role="alert" data-testid="ww-validation-errors">
            <CircleAlert :size="16" />
            <span>校验 / 预览自检未通过：{{ selected.validation.errors.join("；") }}</span>
          </div>
          <ul v-if="selected.validation?.warnings?.length" class="ww-warnings">
            <li v-for="(w, i) in selected.validation.warnings" :key="i">提醒（不阻断）：{{ w }}</li>
          </ul>

          <section class="ww-preview-block">
            <div class="ww-block-head">
              <h3>写作包声明与样例预览</h3>
              <span class="ww-pill">中性样例数据 · 用于校验/自检</span>
            </div>
            <p class="ww-hint">
              这里用中性样例展示写作包自身声明的清单/列/分组，不代表当前作品数据；启用后到「运行视图」看真实作品数据。
            </p>
            <div v-if="selectedPreview" class="ww-preview-surface">
              <WritingPackRenderer :preview="selectedPreview" />
            </div>
            <p v-else class="ww-empty-inline">这个写作包还没有可渲染的样例预览；点「校验并刷新预览」重试。</p>
          </section>

          <section class="ww-gen-block">
            <div class="ww-block-head">
              <h3>生成与修复记录</h3>
              <span class="ww-pill">{{ selected.generation?.attempts?.length || 0 }} 次尝试</span>
            </div>
            <p v-if="selected.generation?.prompt" class="ww-gen-prompt">需求：{{ selected.generation.prompt }}</p>
            <ul v-if="selected.generation?.notes?.length" class="ww-notes">
              <li v-for="(n, i) in selected.generation.notes" :key="i">{{ n }}</li>
            </ul>
            <ol v-if="selected.generation?.attempts?.length" class="ww-attempts">
              <li v-for="a in selected.generation.attempts" :key="a.attempt">
                <span class="ww-attempt-no">#{{ a.attempt }}</span>
                <span class="ww-status" :class="a.ok ? 'ok' : 'bad'">{{ a.ok ? "通过" : "未通过" }}</span>
                <span class="ww-attempt-phase">{{ a.phase }}</span>
                <span v-if="a.errors?.length" class="ww-attempt-errors">{{ a.errors.slice(0, 2).join("；") }}</span>
              </li>
            </ol>
          </section>
        </section>

        <section v-else class="card ww-card ww-empty-detail">
          <span class="ww-mark" aria-hidden="true"><Feather :size="20" /></span>
          <h2>还没有选中的写作包</h2>
          <p>在左侧选一个内置模板，或写一句需求生成新的工作流清单 / 章节视图 / 设定面板。</p>
          <p class="ww-hint">内置模板默认不启用任何作品；只有点「启用（本作品）」后才会出现在运行视图与助手右栏。</p>
        </section>
      </div>

      <!-- 运行视图：只读真实作品数据 -->
      <div v-else class="ww-runtime" data-testid="ww-runtime">
        <div class="ww-runtime-head">
          <div>
            <div class="ww-kicker">运行视图 · 只读</div>
            <h2>{{ projectTitle }} 的写作包视图</h2>
            <p class="ww-hint">
              只渲染本作品已启用的写作包：写作工作流清单、章节视图、设定面板。数据来自当前项目章纲 / 草稿 / 正文 / 剧情圣经 / 启用中的设定卡，不修改任何项目数据。
            </p>
          </div>
          <div class="ww-runtime-actions">
            <router-link v-if="surfacePage" class="btn ghost" :to="surfacePage.to" data-testid="ww-open-surface-page">{{ surfacePage.label }}</router-link>
            <button class="btn ghost" type="button" :disabled="busy" title="刷新运行视图" data-testid="ww-refresh-runtime" @click="refreshRuntime(false)"><RefreshCw :size="14" /> 刷新</button>
            <button class="btn primary" type="button" data-testid="ww-go-workshop" @click="openWorkshop"><Feather :size="14" /> 去工坊选包 / 启用</button>
          </div>
        </div>

        <div class="ww-runtime-tabs" role="tablist" aria-label="写作包运行视图分类">
          <button
            v-for="s in RUNTIME_TABS" :key="s"
            type="button" role="tab" class="ww-runtime-tab" :class="{ active: runtimeTab === s }"
            :aria-selected="runtimeTab === s" :data-testid="`ww-runtime-tab-${s}`" @click="runtimeTab = s"
          >
            {{ SURFACES[s] }} <span>{{ runtimeCounts[s] }}</span>
          </button>
        </div>

        <div v-if="!activeCount" class="card ww-empty-runtime" data-testid="ww-runtime-empty">
          <span class="ww-mark" aria-hidden="true"><BookOpen :size="19" /></span>
          <div>
            <h3>本作品还没有启用任何写作包</h3>
            <p>去「工坊」选一个内置模板（章节视图 / 设定面板 / 写作工作流）或生成自定义写作包，再点「启用（本作品）」。未启用时写作台、助手与旧流程保持原样。</p>
          </div>
        </div>
        <div v-else-if="!runtimeCards.length" class="card ww-empty-runtime" data-testid="ww-runtime-empty-surface">
          <span class="ww-mark" aria-hidden="true"><BookOpen :size="19" /></span>
          <div>
            <h3>本作品尚未启用「{{ SURFACES[runtimeTab] }}」类写作包</h3>
            <p>{{ SURFACE_HINTS[runtimeTab] }} 去工坊选一个 {{ SURFACES[runtimeTab] }} 写作包并启用。</p>
          </div>
        </div>
        <div v-else class="ww-runtime-list">
          <article
            v-for="card in runtimeCards" :key="`${card.pack_id}-${card.revision}`"
            class="card ww-runtime-card" :data-testid="`ww-runtime-card-${card.surface}`"
          >
            <WritingPackRenderer :preview="card" show-pack-meta />
          </article>
        </div>
        <p class="ww-runtime-note">
          <strong>只读边界：</strong>写作包不会写入正文、章纲、设定卡或数据库，也不修改提示词与既有生成管线；它只改变作者看到的清单与只读视图。停用后对应区块立即消失。
        </p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.ww-page { --ww-accent: #166953; --ww-plum: #5b4b8a; --ww-amber: #9a5b13; --ww-red: #a13030; min-width: 0; }
.ww-hero { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; margin-bottom: 12px; }
.ww-hero-copy { min-width: 0; }
.ww-eyebrow { display: inline-flex; align-items: center; gap: 7px; color: var(--accent-ink); font-size: var(--fs-2xs); font-weight: 700; line-height: 1.4; letter-spacing: .13em; text-transform: uppercase; }
.ww-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.ww-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 3px; }
.ww-mark { display: inline-grid; place-items: center; width: 34px; height: 34px; flex: none; border: 1px solid var(--accent-line); border-radius: 10px; background: var(--accent-soft); color: var(--accent-ink); }
.ww-hero h1 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-5xl); font-weight: 600; line-height: 1.15; letter-spacing: -.02em; }
.ww-schema { padding: 3px 9px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-family: var(--font-mono); font-size: 10px; line-height: 1.6; }
.ww-lead { max-width: 92ch; margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.68; }
.ww-lead strong { color: var(--fg); }
.ww-flow { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.ww-flow span { display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.6; }
.ww-hero-side { display: flex; flex: none; flex-wrap: wrap; gap: 8px; padding-bottom: 2px; }
.ww-hero-side .btn { white-space: nowrap; }

.ww-alert { display: flex; align-items: flex-start; gap: 8px; margin-bottom: 10px; padding: 9px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg); font-size: var(--fs-xs); line-height: 1.65; }
.ww-alert > svg { flex: none; margin-top: 2px; }
.ww-alert > span { flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; }
.ww-alert.ok { border-color: color-mix(in srgb, var(--ww-accent) 35%, var(--border)); background: color-mix(in srgb, var(--ww-accent) 8%, var(--bg-elev)); color: var(--ww-accent); }
.ww-alert.bad { border-color: color-mix(in srgb, var(--ww-red) 38%, var(--border)); background: color-mix(in srgb, var(--ww-red) 7%, var(--bg-elev)); color: var(--ww-red); }
.ww-alert.warn { border-color: color-mix(in srgb, var(--ww-amber) 38%, var(--border)); background: color-mix(in srgb, var(--ww-amber) 7%, var(--bg-elev)); color: var(--ww-amber); }
.ww-alert.info { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.ww-x { margin-left: auto; padding: 2px 4px; border: 0; background: transparent; color: inherit; cursor: pointer; font-size: 15px; line-height: 1; opacity: .75; }
.ww-progress { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; padding: 8px 12px; border: 1px dashed var(--accent-line); border-radius: 10px; background: var(--accent-soft); color: var(--accent-ink); font-size: var(--fs-xs); line-height: 1.6; }
.ww-loading { display: flex; align-items: center; gap: 8px; padding: 28px 8px; color: var(--fg-muted); font-size: var(--fs-sm); }
@keyframes ww-rot { to { transform: rotate(360deg); } }
.ww-spin { animation: ww-rot 1.1s linear infinite; }

.ww-summarybar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin-bottom: 10px; padding: 8px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.ww-summary-main { display: inline-flex; align-items: center; gap: 5px; color: var(--fg); }
.ww-summary-facts { color: var(--fg-muted); }
.ww-summary-active { margin-left: auto; color: var(--fg-muted); }
.ww-summary-active strong { color: var(--accent-ink); font-family: var(--font-mono); }
.ww-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; padding: 4px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-elev); width: fit-content; max-width: 100%; }
.ww-tab { display: inline-flex; align-items: baseline; gap: 6px; padding: 7px 13px; border: 1px solid transparent; border-radius: 9px; background: transparent; color: var(--fg-muted); font: inherit; font-size: var(--fs-sm); font-weight: 600; cursor: pointer; text-align: left; }
.ww-tab span { font-size: 10px; font-weight: 400; color: var(--fg-faint); }
.ww-tab.active { border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent-ink); }
.ww-tab.active span { color: var(--accent-ink); opacity: .8; }
.ww-tab:disabled { opacity: .6; cursor: not-allowed; }

.ww-layout { display: grid; grid-template-columns: minmax(300px, 370px) minmax(0, 1fr); gap: 14px; align-items: start; }
.ww-left { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.ww-card { padding: 16px; min-width: 0; border-radius: var(--radius-md, 12px); }
.ww-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.ww-card-head h2, .ww-runtime-head h2 { margin: 2px 0 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; line-height: 1.3; }
.ww-kicker { color: var(--accent-ink); font-size: var(--fs-2xs); font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }
.ww-pill { display: inline-flex; align-items: center; gap: 3px; padding: 2px 8px; white-space: nowrap; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; line-height: 1.7; }
.ww-pill.on { border-color: color-mix(in srgb, var(--ww-accent) 38%, var(--border)); background: color-mix(in srgb, var(--ww-accent) 9%, var(--bg-elev)); color: var(--ww-accent); font-weight: 700; }
.ww-hint { margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ww-hint strong { color: var(--fg); }
.ww-field { display: flex; flex-direction: column; gap: 4px; margin-top: 10px; }
.ww-field label, .ww-label { color: var(--fg); font-size: var(--fs-xs); font-weight: 700; }
.ww-label-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ww-counter { color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; }
.ww-field textarea { width: 100%; box-sizing: border-box; min-height: 92px; padding: 8px 10px; resize: vertical; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); color: var(--fg); font: inherit; font-size: var(--fs-sm); line-height: 1.55; }
.ww-field textarea:focus { outline: 2px solid color-mix(in srgb, var(--accent) 45%, transparent); outline-offset: 1px; }
.ww-field textarea:disabled { opacity: .65; }
.ww-examples { margin-top: 11px; }
.ww-example-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 5px; }
.ww-example { display: inline-flex; flex-direction: column; align-items: flex-start; gap: 1px; padding: 5px 9px; text-align: left; cursor: pointer; border: 1px dashed var(--border); border-radius: 8px; background: transparent; color: var(--fg); }
.ww-example strong { font-size: 11px; }
.ww-example small { color: var(--fg-faint); font-size: 10px; }
.ww-example:hover:not(:disabled) { border-color: var(--accent); background: var(--accent-soft); }
.ww-example:disabled { opacity: .55; cursor: not-allowed; }
.ww-compose-actions { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 12px; }
.ww-compose-actions .btn { flex: 1 1 130px; justify-content: center; white-space: nowrap; }
.ww-compose-hint { margin-top: 7px; }

.ww-refresh { padding: 4px 7px !important; }
.ww-pack-list { display: flex; flex-direction: column; gap: 6px; max-height: 540px; overflow-y: auto; padding-right: 2px; }
.ww-pack-row { display: flex; align-items: flex-start; gap: 8px; width: 100%; padding: 8px 9px; text-align: left; cursor: pointer; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); color: var(--fg); }
.ww-pack-row:hover:not(:disabled) { border-color: var(--accent-line); }
.ww-pack-row.selected { border-color: var(--accent); background: var(--accent-soft); box-shadow: inset 3px 0 0 var(--accent); }
.ww-pack-row:disabled { cursor: not-allowed; opacity: .7; }
.ww-pack-glyph { display: inline-grid; place-items: center; width: 28px; height: 28px; flex: none; border: 1px solid color-mix(in srgb, var(--ww-pack-accent, #166953) 34%, var(--border)); border-radius: 8px; background: color-mix(in srgb, var(--ww-pack-accent, #166953) 10%, var(--bg-elev)); color: var(--ww-pack-accent, #166953); font-family: var(--font-display); font-weight: 700; font-size: 13px; }
.ww-pack-glyph.big { width: 34px; height: 34px; border-radius: 10px; font-size: 16px; }
.ww-pack-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1 1 auto; }
.ww-pack-title { font-size: var(--fs-sm); font-weight: 700; line-height: 1.4; overflow-wrap: anywhere; }
.ww-pack-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.ww-rev { margin-left: auto; color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; }
.ww-footnote { margin: 10px 0 0; color: var(--fg-faint); font-size: 11px; line-height: 1.6; }

.ww-detail { display: flex; flex-direction: column; gap: 11px; min-height: 220px; }
.ww-detail-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.ww-detail-title { min-width: 0; flex: 1 1 280px; }
.ww-detail-name { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 3px 0 6px; }
.ww-detail-name h2 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; line-height: 1.25; overflow-wrap: anywhere; }
.ww-badges { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.ww-detail-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: flex-end; }
.ww-detail-actions .btn { white-space: nowrap; }
.ww-status { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; font-weight: 700; line-height: 1.7; white-space: nowrap; }
.ww-status.ok { border-color: color-mix(in srgb, var(--ww-accent) 40%, var(--border)); background: color-mix(in srgb, var(--ww-accent) 9%, var(--bg-elev)); color: var(--ww-accent); }
.ww-status.bad { border-color: color-mix(in srgb, var(--ww-red) 40%, var(--border)); background: color-mix(in srgb, var(--ww-red) 8%, var(--bg-elev)); color: var(--ww-red); }
.ww-status.on { border-color: color-mix(in srgb, var(--ww-plum) 42%, var(--border)); background: color-mix(in srgb, var(--ww-plum) 10%, var(--bg-elev)); color: var(--ww-plum); }
.ww-status.muted { opacity: .78; }
.ww-desc { margin: 0; color: var(--fg); font-size: var(--fs-sm); line-height: 1.7; overflow-wrap: anywhere; }
.ww-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 6px 12px; margin: 0; padding: 8px 10px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); }
.ww-facts dt { color: var(--fg-faint); font-size: 10px; line-height: 1.6; letter-spacing: .04em; }
.ww-facts dd { margin: 0; color: var(--fg); font-size: var(--fs-xs); line-height: 1.6; overflow-wrap: anywhere; }
.ww-facts code { font-family: var(--font-mono); font-size: 11px; }
.ww-warnings { margin: 0; padding-left: 18px; color: var(--ww-amber); font-size: 11px; line-height: 1.65; }
.ww-preview-block, .ww-gen-block { padding-top: 11px; border-top: 1px solid var(--border); min-width: 0; }
.ww-block-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; margin-bottom: 5px; }
.ww-block-head h3 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-md); font-weight: 600; }
.ww-preview-surface { margin-top: 9px; padding: 12px; border: 1px solid var(--border); border-radius: 11px; background: color-mix(in srgb, var(--bg-sunken) 35%, var(--bg-elev)); }
.ww-gen-prompt { margin: 6px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; overflow-wrap: anywhere; }
.ww-notes { margin: 6px 0 0; padding-left: 17px; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ww-attempts { list-style: none; margin: 7px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.ww-attempts li { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 5px 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-elev); font-size: 11px; line-height: 1.55; }
.ww-attempt-no { font-family: var(--font-mono); font-weight: 700; }
.ww-attempt-phase { color: var(--fg-muted); font-family: var(--font-mono); font-size: 10px; }
.ww-attempt-errors { color: var(--fg-muted); flex: 1 1 200px; overflow-wrap: anywhere; }
.ww-empty-detail { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; padding: 28px 22px; min-height: 220px; }
.ww-empty-detail h2 { margin: 4px 0 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; }
.ww-empty-detail p { margin: 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.7; max-width: 68ch; }
.ww-empty-inline { margin: 4px 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }

.ww-runtime-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 10px; margin-bottom: 10px; }
.ww-runtime-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.ww-runtime-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 11px; }
.ww-runtime-tab { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font: inherit; font-size: var(--fs-xs); font-weight: 600; cursor: pointer; }
.ww-runtime-tab span { padding: 0 5px; border-radius: var(--radius-full); background: color-mix(in srgb, var(--fg-faint) 14%, transparent); font-family: var(--font-mono); font-size: 10px; }
.ww-runtime-tab.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-ink); }
.ww-empty-runtime { display: flex; align-items: flex-start; gap: 10px; padding: 18px 16px; }
.ww-empty-runtime h3 { margin: 2px 0 4px; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-lg); font-weight: 600; }
.ww-empty-runtime p { margin: 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; max-width: 80ch; }
.ww-runtime-list { display: flex; flex-direction: column; gap: 12px; }
.ww-runtime-card { padding: 16px; border-radius: var(--radius-md, 12px); }
.ww-runtime-note { margin: 11px 0 0; padding: 8px 11px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.65; }
.ww-runtime-note strong { color: var(--fg); }

@media (max-width: 1080px) {
  .ww-layout { grid-template-columns: minmax(280px, 330px) minmax(0, 1fr); }
}
@media (max-width: 900px) {
  .ww-hero { align-items: flex-start; flex-direction: column; gap: 9px; }
  .ww-hero h1 { font-size: var(--fs-4xl); }
  .ww-hero-side { width: 100%; }
  .ww-hero-side .btn { flex: 1 1 auto; justify-content: center; }
  .ww-layout { grid-template-columns: minmax(0, 1fr); }
  .ww-pack-list { max-height: 300px; }
  .ww-summary-active { margin-left: 0; }
}
@media (max-width: 560px) {
  .ww-card { padding: 13px; }
  .ww-runtime-card { padding: 12px; }
  .ww-detail-name h2 { font-size: var(--fs-xl); }
  .ww-detail-actions { justify-content: flex-start; }
  .ww-tab { flex: 1 1 140px; justify-content: center; }
  .ww-tabs { width: 100%; }
  .ww-summarybar { font-size: 11px; }
  .ww-compose-actions .btn { flex: 1 1 100%; }
  .ww-preview-surface { padding: 9px; }
}
</style>
