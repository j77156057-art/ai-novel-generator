<script setup lang="ts">
/**
 * Round 9 P0 · 助手对话内的「作者性提议」轻量确认卡。
 *
 * 数据来自本轮工具结果 `propose_authorial_contract` 的 `added[]`（已经是
 * source=agent,status=proposed 的候选）；作者在这里点「确认并启用」，前端
 * 才调用作者确认接口（先取最新 revision 做 CAS）。页面不提供 Agent 自行确认
 * 的入口，确认后来源仍保留为 Agent 提议。
 */
import { computed, onMounted, ref } from "vue";
import { api } from "@/api/client";
import { errorText } from "@/utils/errors";
import type { AuthorialEntry } from "@/api/types";

interface ProposalItem {
  id: string;
  kind: string;
  text: string;
  pov_character?: string | null;
  misread_target?: string | null;
  misread_action?: string | null;
  scope: string;
  scope_ref: string | null;
  confidence: number;
  evidence: string[];
  source: string;
  status: string;
}

const props = defineProps<{
  projectId: number;
  toolResults: Record<string, unknown>;
}>();

const STATUS_LABELS: Record<string, string> = {
  proposed: "待作者确认",
  confirmed: "作者已确认",
  pinned: "作者已置顶",
  retired: "已停用",
};
const KIND_LABELS: Record<string, string> = {
  scene_priority: "非写不可的瞬间",
  obsession: "偏爱锚点（道具/动作/关系）",
  silence: "不解释的内容",
  underwrite: "允许省略的设定",
  pov_notice: "视角人物会注意",
  pov_ignore: "视角人物会忽略",
  pov_misread: "视角人物会误读",
};

const overrides = ref<Record<string, Partial<ProposalItem>>>({});
const busy = ref("");
const error = ref("");
const notice = ref("");

function asItem(raw: unknown): ProposalItem | null {
  if (!raw || typeof raw !== "object") return null;
  const data = raw as Record<string, unknown>;
  const id = typeof data.id === "string" ? data.id : "";
  const text = typeof data.text === "string" ? data.text : "";
  if (!id || !text) return null;
  return {
    id,
    kind: typeof data.kind === "string" ? data.kind : "",
    text,
    pov_character: typeof data.pov_character === "string" ? data.pov_character : null,
    misread_target: typeof data.misread_target === "string" ? data.misread_target : null,
    misread_action: typeof data.misread_action === "string" ? data.misread_action : null,
    scope: typeof data.scope === "string" ? data.scope : "book",
    scope_ref: typeof data.scope_ref === "string" ? data.scope_ref : null,
    confidence: typeof data.confidence === "number" ? data.confidence : 0,
    evidence: Array.isArray(data.evidence) ? data.evidence.map(String) : [],
    source: typeof data.source === "string" ? data.source : "agent",
    status: typeof data.status === "string" ? data.status : "proposed",
  };
}

const items = computed<ProposalItem[]>(() => {
  const out: ProposalItem[] = [];
  const seen = new Set<string>();
  for (const [key, value] of Object.entries(props.toolResults || {})) {
    if (String(key).split(":")[0] !== "propose_authorial_contract") continue;
    if (!value || typeof value !== "object") continue;
    const added = (value as { added?: unknown }).added;
    if (!Array.isArray(added)) continue;
    for (const raw of added) {
      const base = asItem(raw);
      if (!base || seen.has(base.id)) continue;
      seen.add(base.id);
      out.push({ ...base, ...(overrides.value[base.id] ?? {}) });
    }
  }
  return out;
});

const pendingCount = computed(() => items.value.filter(item => item.status === "proposed").length);

function statusLabel(status: string): string { return STATUS_LABELS[status] ?? status; }
function kindLabel(kind: string): string { return KIND_LABELS[kind] ?? kind; }
function scopeText(item: ProposalItem): string {
  if (item.scope === "chapter") return `单章 · 第 ${item.scope_ref ?? "?"} 章`;
  if (item.scope === "scene") return `单场 · ${item.scope_ref ?? "?"}`;
  if (item.scope === "volume") return `整卷 · ${item.scope_ref ?? "?"}`;
  return "全书";
}
function percent(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100)}%`;
}
function applyEntry(entry: AuthorialEntry): void {
  overrides.value = {
    ...overrides.value,
    [entry.id]: {
      kind: entry.kind,
      text: entry.text,
      pov_character: entry.pov_character ?? null,
      misread_target: entry.misread_target ?? null,
      misread_action: entry.misread_action ?? null,
      scope: entry.scope,
      scope_ref: entry.scope_ref,
      confidence: entry.confidence,
      evidence: entry.evidence,
      source: entry.source,
      status: entry.status,
    },
  };
}

async function syncStatuses(): Promise<void> {
  if (!items.value.length || typeof api.getAuthorialContract !== "function") return;
  try {
    const snapshot = await api.getAuthorialContract(props.projectId, 1);
    const byId = new Map(snapshot.entries.map(entry => [entry.id, entry]));
    const next: Record<string, Partial<ProposalItem>> = { ...overrides.value };
    for (const item of items.value) {
      const entry = byId.get(item.id);
      if (entry) {
        next[entry.id] = { ...(next[entry.id] ?? {}), status: entry.status, source: entry.source, evidence: entry.evidence };
      }
    }
    overrides.value = next;
  } catch {
    // 旧后端/瞬时失败：保留工具结果里的原始 proposed 状态；点确认时会再取最新。
  }
}

async function confirmItem(item: ProposalItem): Promise<void> {
  if (busy.value) return;
  busy.value = item.id;
  error.value = "";
  notice.value = "";
  try {
    const latest = await api.getAuthorialContract(props.projectId, 1);
    const current = latest.entries.find(entry => entry.id === item.id);
    if (!current) {
      error.value = "这条提议已不存在（可能已被清理）；请刷新或到项目设置查看。";
      return;
    }
    applyEntry(current);
    if (current.status === "confirmed" || current.status === "pinned") {
      notice.value = "这条提议已经由你确认过（来源仍为 Agent 提议）。";
      return;
    }
    if (current.status === "retired") {
      error.value = "这条提议已停用；请到项目设置的「作者性合约」中恢复，再决定是否启用。";
      return;
    }
    const result = await api.decideAuthorialEntry(props.projectId, item.id, {
      action: "confirm",
      expected_revision: latest.revision,
    });
    const saved = result.entry ?? result.entries.find(entry => entry.id === item.id);
    if (saved) applyEntry(saved);
    notice.value = "已由你确认并启用；来源仍保留为 Agent 提议，状态为作者已确认。可在项目设置里置顶、停用或补充依据。";
  } catch (err) {
    error.value = `确认失败：${errorText(err)}`;
  } finally {
    busy.value = "";
  }
}

onMounted(syncStatuses);
</script>

<template>
  <div v-if="items.length" class="authorial-chat-cards" data-testid="authorial-chat-cards">
    <div class="chat-cards-head">
      作者性提议
      <span class="tag" data-testid="authorial-chat-pending">{{ pendingCount }} 条待你确认</span>
      <span class="faint">Agent 只能提议；你点确认后才生效（作为软焦点层进入 Writer 提示词，硬事实优先）</span>
    </div>
    <p v-if="error" class="chat-alert err" role="alert" data-testid="authorial-chat-error">{{ error }}</p>
    <p v-if="notice" class="chat-alert ok" role="status" data-testid="authorial-chat-notice">{{ notice }}</p>
    <article
      v-for="item in items"
      :key="item.id"
      class="authorial-chat-card"
      :class="`st-${item.status}`"
      :data-testid="`authorial-chat-item-${item.id}`"
      :data-status="item.status"
    >
      <div class="chat-item-head">
        <span class="tag accent">{{ kindLabel(item.kind) }}</span>
        <span class="badge agent">Agent 提议</span>
        <span class="badge status" :data-testid="`authorial-chat-status-${item.id}`">{{ statusLabel(item.status) }}</span>
        <span class="faint">{{ scopeText(item) }}</span>
        <span class="faint">置信度 {{ percent(item.confidence) }}</span>
      </div>
      <p class="chat-item-text">{{ item.text }}</p>
      <p
        v-if="item.kind === 'pov_misread' && item.pov_character && item.misread_target && item.misread_action"
        class="chat-item-pov"
        data-testid="authorial-chat-pov-structured"
      >
        视角人物：{{ item.pov_character }} · 误读对象：{{ item.misread_target }} · 可见行动：{{ item.misread_action }}
      </p>
      <div v-if="item.evidence.length" class="chat-item-evidence" data-testid="authorial-chat-evidence">
        <span class="ev-label">证据</span>
        <ul>
          <li v-for="(quote, index) in item.evidence" :key="index">{{ quote }}</li>
        </ul>
      </div>
      <div class="chat-item-actions">
        <button
          v-if="item.status === 'proposed'"
          type="button"
          class="btn primary sm"
          :disabled="busy === item.id"
          :aria-label="`确认并启用作者性提议：${item.text}`"
          data-testid="authorial-chat-confirm"
          @click="confirmItem(item)"
        >{{ busy === item.id ? "确认中…" : "确认并启用" }}</button>
        <span v-else-if="item.status === 'confirmed' || item.status === 'pinned'" class="faint">
          已由作者确认；可在项目设置中置顶、停用或补充依据。
        </span>
        <span v-else class="faint">
          已停用；可在项目设置中恢复。
        </span>
      </div>
    </article>
  </div>
</template>

<style scoped>
.authorial-chat-cards {
  border: 1px solid var(--line, #dde);
  border-radius: 10px;
  padding: 8px 10px;
  margin-top: 8px;
  background: var(--bg-card, transparent);
}
.chat-cards-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-sm);
  font-weight: 600;
  margin-bottom: 6px;
}
.chat-cards-head .faint { font-weight: 400; font-size: 12px; }
.chat-alert { font-size: 12px; margin: 4px 0; padding: 5px 8px; border-radius: 6px; }
.chat-alert.err { background: #fdecec; color: #8c2020; }
.chat-alert.ok { background: #e6f5ec; color: #1b6542; }
.authorial-chat-card {
  border: 1px solid var(--line, #dde);
  border-left: 3px solid #c78a1a;
  border-radius: 8px;
  padding: 7px 9px;
  margin-top: 6px;
}
.authorial-chat-card.st-confirmed, .authorial-chat-card.st-pinned { border-left-color: #2f7d57; }
.authorial-chat-card.st-retired { border-left-color: #9aa3ad; opacity: .78; }
.chat-item-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
.badge { padding: 1px 6px; border-radius: 9px; font-size: 11px; }
.badge.agent { background: #fff2d6; color: #7a4b00; }
.badge.status { background: #eef1f5; color: #3a4655; }
.chat-item-text { margin: 5px 0; font-size: var(--fs-sm); line-height: 1.6; }
.chat-item-evidence { font-size: 12px; }
.chat-item-evidence ul { margin: 2px 0 0; padding-left: 18px; }
.chat-item-evidence li { white-space: pre-wrap; overflow-wrap: anywhere; }
.ev-label { color: var(--fg-muted, #667); font-weight: 600; }
.chat-item-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px; font-size: 12px; }
</style>
