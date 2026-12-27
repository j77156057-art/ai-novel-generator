<script setup lang="ts">
/**
 * Round 9 P0 · 作者性合约面板（项目设置第 1 步，轻量）。
 *
 * 三条边界：
 * 1. **作者所有权**：Agent 只能提议（待确认）；「确认 / 置顶 / 停用 / 恢复」
 *    只有作者点按钮才发请求；来源徽标区分作者与 Agent 提议，确认后仍保留来源。
 * 2. **不是每章配额**：章节角色各有不同建议（安静章可不收束），作者逐章改。
 * 3. **边界**：确认/置顶条目与逐章策略会作为软焦点层进入 Writer 初稿/重生成/预检
 *    提示词（Phase B；硬事实与安全约束优先）；不会自动改写已有正文，旧后端缺接口时退化提示。
 */
import { computed, onMounted, ref, watch } from "vue";
import { api } from "@/api/client";
import { errorText } from "@/utils/errors";
import type {
  AuthorialChapterPolicyRequest,
  AuthorialChapterRole,
  AuthorialClosureLevel,
  AuthorialContractResponse,
  AuthorialDecisionRequest,
  AuthorialEntry,
  AuthorialEntryKind,
  AuthorialEntryScope,
} from "@/api/types";

const props = defineProps<{ projectId: number; initialChapter?: number }>();

const FALLBACK_KINDS: Record<string, string> = {
  scene_priority: "非写不可的瞬间",
  obsession: "偏爱锚点（道具/动作/关系）",
  silence: "不解释的内容",
  underwrite: "允许省略的设定",
  pov_notice: "视角人物会注意",
  pov_ignore: "视角人物会忽略",
  pov_misread: "视角人物会误读",
};
const FALLBACK_SCOPES: Record<string, string> = {
  book: "全书", volume: "整卷", chapter: "单章", scene: "单场",
};
const FALLBACK_STATUSES: Record<string, string> = {
  proposed: "待作者确认", confirmed: "作者已确认", pinned: "作者已置顶", retired: "已停用",
};
const FALLBACK_SOURCES: Record<string, string> = { author: "作者", agent: "Agent 提议" };
const FALLBACK_ROLES: Record<string, string> = {
  normal: "常规推进", setup: "铺垫", transition: "过渡", aftermath: "余波",
  quiet: "安静 / 日常", build_up: "蓄势", climax: "高潮", finale: "终章",
};
const FALLBACK_CLOSURES: Record<string, string> = {
  none: "不强行收束（停在动作/画面/留白）", low: "弱收束", medium: "常规收束",
  high: "集中兑现 / 收束",
};
const FALLBACK_ROLE_DEFAULTS: Record<string, { closure_level: AuthorialClosureLevel; linger_budget: number; focus_count: number }> = {
  normal: { closure_level: "medium", linger_budget: 0.3, focus_count: 1 },
  setup: { closure_level: "low", linger_budget: 0.25, focus_count: 1 },
  transition: { closure_level: "low", linger_budget: 0.25, focus_count: 1 },
  aftermath: { closure_level: "low", linger_budget: 0.35, focus_count: 1 },
  quiet: { closure_level: "none", linger_budget: 0.2, focus_count: 1 },
  build_up: { closure_level: "medium", linger_budget: 0.4, focus_count: 1 },
  climax: { closure_level: "high", linger_budget: 0.7, focus_count: 2 },
  finale: { closure_level: "high", linger_budget: 0.8, focus_count: 2 },
};
const STATUS_RANK: Record<string, number> = { proposed: 0, pinned: 1, confirmed: 2, retired: 3 };
const MAX_POLICY_TEXT = 240;
const MAX_MUST_NOT = 8;

const contract = ref<AuthorialContractResponse | null>(null);
const loading = ref(true);
const unavailable = ref(false);
const error = ref("");
const notice = ref("");
const busy = ref("");

const chapter = ref(Math.max(1, Number(props.initialChapter) || 1));

// 新增作者条目表单
const draftKind = ref<AuthorialEntryKind>("obsession");
const draftText = ref("");
const draftScope = ref<AuthorialEntryScope>("book");
const draftScopeRef = ref("");
const draftExpires = ref("");
const draftEvidence = ref("");
// pov_misread 可选的结构化三元组（三项同时填写才生效；全部留空走旧文本模式）
const draftPovCharacter = ref("");
const draftMisreadTarget = ref("");
const draftMisreadAction = ref("");

// 逐章策略表单
const policyRole = ref<AuthorialChapterRole>("normal");
const policyClosure = ref<AuthorialClosureLevel>("medium");
const policyLinger = ref(0.3);
const policyFocus = ref<string>("1");
const policyRequiredChange = ref("");
const policyMustNot = ref("");
const policyEndingAction = ref("");
const policyExpires = ref("");

const kinds = computed(() => contract.value?.meta?.kinds ?? Object.entries(FALLBACK_KINDS).map(([key, label]) => ({ key, label })));
const scopes = computed(() => contract.value?.meta?.scopes ?? Object.entries(FALLBACK_SCOPES).map(([key, label]) => ({ key, label })));
const roles = computed(() => contract.value?.meta?.chapter_roles ?? Object.entries(FALLBACK_ROLES).map(([key, label]) => ({
  key, label, defaults: FALLBACK_ROLE_DEFAULTS[key] ?? FALLBACK_ROLE_DEFAULTS.normal,
})));
const closures = computed(() => contract.value?.meta?.closure_levels ?? Object.entries(FALLBACK_CLOSURES).map(([key, label]) => ({ key, label })));

const orderedEntries = computed<AuthorialEntry[]>(() => {
  const list = contract.value?.entries ?? [];
  return list
    .map((entry, index) => ({ entry, index }))
    .sort((a, b) => {
      const rank = (STATUS_RANK[a.entry.status] ?? 9) - (STATUS_RANK[b.entry.status] ?? 9);
      return rank !== 0 ? rank : a.index - b.index;
    })
    .map(item => item.entry);
});
const activeCount = computed(() => (contract.value?.counts.confirmed ?? 0) + (contract.value?.counts.pinned ?? 0));
const selectedPolicySaved = computed(() => Boolean(contract.value?.chapter_policies?.[String(chapter.value)]));

function kindLabel(key: string): string {
  return contract.value?.meta?.kinds.find(item => item.key === key)?.label
    ?? FALLBACK_KINDS[key] ?? key;
}
function scopeLabel(key: string): string {
  return contract.value?.meta?.scopes.find(item => item.key === key)?.label
    ?? FALLBACK_SCOPES[key] ?? key;
}
function statusLabel(key: string): string {
  return contract.value?.meta?.statuses.find(item => item.key === key)?.label
    ?? FALLBACK_STATUSES[key] ?? key;
}
function sourceLabel(key: string): string {
  return contract.value?.meta?.sources.find(item => item.key === key)?.label
    ?? FALLBACK_SOURCES[key] ?? key;
}
function closureLabel(key: string): string {
  return contract.value?.meta?.closure_levels.find(item => item.key === key)?.label
    ?? FALLBACK_CLOSURES[key] ?? key;
}
function scopeText(entry: AuthorialEntry): string {
  const scope = scopeLabel(entry.scope);
  if (!entry.scope_ref) return scope;
  if (entry.scope === "chapter") return `${scope} · 第 ${entry.scope_ref} 章`;
  return `${scope} · ${entry.scope_ref}`;
}
function confidenceText(entry: AuthorialEntry): string {
  const pct = Math.round(Math.max(0, Math.min(1, Number(entry.confidence) || 0)) * 100);
  return `置信度 ${pct}%`;
}
function riskOf(err: unknown): number | null {
  const status = (err as { status?: number } | null)?.status;
  return typeof status === "number" ? status : null;
}

function syncPolicyFromContract(): void {
  const current = contract.value;
  if (!current) return;
  const saved = current.chapter_policies?.[String(chapter.value)];
  if (saved) {
    policyRole.value = saved.chapter_role;
    policyClosure.value = saved.closure_level;
    policyLinger.value = saved.linger_budget;
    policyFocus.value = String(saved.focus_count);
    policyRequiredChange.value = saved.required_change ?? "";
    policyMustNot.value = (saved.must_not ?? []).join("\n");
    policyEndingAction.value = saved.ending_action ?? "";
    policyExpires.value = saved.expires_when ?? "";
    return;
  }
  policyRole.value = "normal";
  policyClosure.value = FALLBACK_ROLE_DEFAULTS.normal.closure_level;
  policyLinger.value = FALLBACK_ROLE_DEFAULTS.normal.linger_budget;
  policyFocus.value = String(FALLBACK_ROLE_DEFAULTS.normal.focus_count);
  policyRequiredChange.value = "";
  policyMustNot.value = "";
  policyEndingAction.value = "";
  policyExpires.value = "";
}

/**
 * 负向约束按行拆分：去空、校验条数与单条字数后再去重。
 * 与后端一致：原始非空行最多 8 条，每条不超过 240 字；重复行只在提交时合并。
 */
function parseMustNot(text: string): { items: string[]; error: string } {
  const lines = text.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (lines.length > MAX_MUST_NOT) {
    return {
      items: [],
      error: `负向约束（must_not）最多 ${MAX_MUST_NOT} 条，当前有 ${lines.length} 条；请合并或删减后再保存。`,
    };
  }
  for (let index = 0; index < lines.length; index += 1) {
    const length = Array.from(lines[index]).length;
    if (length > MAX_POLICY_TEXT) {
      return {
        items: [],
        error: `负向约束第 ${index + 1} 条超过 ${MAX_POLICY_TEXT} 字（当前 ${length} 字），请精简后再保存。`,
      };
    }
  }
  const items: string[] = [];
  for (const line of lines) {
    if (!items.includes(line)) items.push(line);
  }
  return { items, error: "" };
}

function applyContract(snapshot: AuthorialContractResponse): void {
  contract.value = snapshot;
  unavailable.value = false;
  syncPolicyFromContract();
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  notice.value = "";
  if (typeof api.getAuthorialContract !== "function") {
    unavailable.value = true;
    loading.value = false;
    return;
  }
  try {
    const snapshot = await api.getAuthorialContract(props.projectId, chapter.value);
    applyContract(snapshot);
  } catch (err) {
    if (riskOf(err) === 404) {
      unavailable.value = true;
      contract.value = null;
    } else {
      error.value = `读取作者性合约失败：${errorText(err)}`;
    }
  } finally {
    loading.value = false;
  }
}

function applyRoleDefaults(): void {
  const meta = contract.value?.meta?.chapter_roles.find(item => item.key === policyRole.value);
  const defaults = meta?.defaults ?? FALLBACK_ROLE_DEFAULTS[policyRole.value] ?? FALLBACK_ROLE_DEFAULTS.normal;
  policyClosure.value = defaults.closure_level;
  policyLinger.value = defaults.linger_budget;
  policyFocus.value = String(defaults.focus_count);
}

async function addEntry(): Promise<void> {
  if (busy.value) return;
  error.value = "";
  notice.value = "";
  const message = draftText.value.trim();
  if (!message) {
    error.value = "请先填写条目内容（例如：雨夜里修坏掉的收音机）。";
    return;
  }
  const refText = draftScope.value === "book" ? null : (draftScopeRef.value.trim() || null);
  if (draftScope.value !== "book" && !refText) {
    error.value = "非全书作用域需要填写作用域引用：单章填章号（如 3），单场填 3-1，整卷填卷名。";
    return;
  }
  const povCharacter = draftPovCharacter.value.trim();
  const misreadTarget = draftMisreadTarget.value.trim();
  const misreadAction = draftMisreadAction.value.trim();
  if (draftKind.value === "pov_misread" && (!povCharacter || !misreadTarget || !misreadAction)) {
    error.value = "pov_misread 需要同时填写「视角人物」「误读对象」和「可见行动」，把误读写成可演的细节。";
    return;
  }
  const evidence = draftEvidence.value.trim() ? [draftEvidence.value.trim()] : [];
  busy.value = "add";
  try {
    const body = {
      kind: draftKind.value,
      text: message,
      scope: draftScope.value,
      scope_ref: refText,
      expires_when: draftExpires.value.trim() || null,
      evidence,
      pinned: false,
      expected_revision: contract.value?.revision ?? 0,
      ...(draftKind.value === "pov_misread"
        ? {
            pov_character: povCharacter,
            misread_target: misreadTarget,
            misread_action: misreadAction,
          }
        : {}),
    };
    const snapshot = await api.createAuthorialEntry(props.projectId, body);
    applyContract(snapshot);
    draftText.value = "";
    draftEvidence.value = "";
    draftExpires.value = "";
    draftPovCharacter.value = "";
    draftMisreadTarget.value = "";
    draftMisreadAction.value = "";
    if (draftScope.value !== "book") draftScopeRef.value = "";
    notice.value = "已新增为作者确认条目（source=author, status=confirmed）。";
  } catch (err) {
    error.value = `新增条目失败：${errorText(err)}`;
  } finally {
    busy.value = "";
  }
}

async function decide(entry: AuthorialEntry, action: "confirm" | "pin" | "retire"): Promise<void> {
  if (busy.value || !contract.value) return;
  const previousStatus = entry.status;
  error.value = "";
  notice.value = "";
  busy.value = `${action}:${entry.id}`;
  try {
    const body: AuthorialDecisionRequest = {
      action,
      expected_revision: contract.value.revision,
    };
    const snapshot = await api.decideAuthorialEntry(props.projectId, entry.id, body);
    applyContract(snapshot);
    if (action === "confirm") {
      notice.value = previousStatus === "retired"
        ? "已恢复为「作者已确认」。"
        : previousStatus === "pinned"
          ? "已取消置顶，条目仍为「作者已确认」。"
          : "已由作者确认（Agent 提议的来源仍保留为 Agent）。";
    } else if (action === "pin") {
      notice.value = "已置顶：同等条件下优先进入有效合约。";
    } else {
      notice.value = "已停用：保留记录，不再进入有效合约。";
    }
  } catch (err) {
    error.value = `操作失败：${errorText(err)}`;
  } finally {
    busy.value = "";
  }
}

async function savePolicy(): Promise<void> {
  if (busy.value || !contract.value) return;
  error.value = "";
  notice.value = "";
  const linger = Number(policyLinger.value);
  if (!Number.isFinite(linger) || linger < 0 || linger > 1) {
    error.value = "停留预算 linger_budget 必须在 0 到 1 之间。";
    return;
  }
  const mustNot = parseMustNot(policyMustNot.value);
  if (mustNot.error) {
    error.value = mustNot.error;
    return;
  }
  const endingAction = policyEndingAction.value.trim();
  const endingLength = Array.from(endingAction).length;
  if (endingLength > MAX_POLICY_TEXT) {
    error.value = `结尾最后动作 ending_action 不能超过 ${MAX_POLICY_TEXT} 字（当前 ${endingLength} 字），请精简后再保存。`;
    return;
  }
  busy.value = "policy";
  try {
    const body: AuthorialChapterPolicyRequest = {
      chapter_role: policyRole.value,
      closure_level: policyClosure.value,
      linger_budget: linger,
      focus_count: Math.round(Number(policyFocus.value)) || 1,
      required_change: policyRequiredChange.value.trim() || null,
      must_not: mustNot.items,
      ending_action: endingAction || null,
      expires_when: policyExpires.value.trim() || null,
      expected_revision: contract.value.revision,
    };
    const snapshot = await api.saveAuthorialChapterPolicy(props.projectId, chapter.value, body);
    applyContract(snapshot);
    notice.value = `第 ${chapter.value} 章策略已保存（仅作者可设；只对该章生效）。`;
  } catch (err) {
    error.value = `保存章节策略失败：${errorText(err)}`;
  } finally {
    busy.value = "";
  }
}

watch(chapter, () => {
  if (contract.value) syncPolicyFromContract();
});
onMounted(load);
</script>

<template>
  <section class="authorial-contract tier-block" data-testid="authorial-contract">
    <div class="contract-head">
      <div>
        <div class="card-title" style="font-size: var(--fs-md)">
          作者性合约<span class="hint">作者确认的偏爱、留白与视角；Agent 只能提议</span>
        </div>
        <p class="muted contract-scope">
          这里的「偏爱」与「哪些不解释」是作者判断，不是模型替你决定。已确认/置顶的条目与章节策略
          会作为<strong>软焦点层</strong>注入 Writer 初稿/重生成/预检提示词；<strong>硬事实与安全约束优先</strong>，
          且不会自动改写已有正文。
        </p>
      </div>
      <span v-if="contract" class="tag" data-testid="authorial-revision">revision {{ contract.revision }}</span>
    </div>

    <p v-if="unavailable" class="faint" data-testid="authorial-unavailable">
      当前后端未提供作者性合约（旧版本）。升级后可在此查看 Agent 提议并由作者确认。
    </p>
    <p v-else-if="loading && !contract" class="faint">读取作者性合约…</p>
    <div v-else-if="error && !contract" class="notice err" role="alert">
      {{ error }} <button type="button" class="link-btn" @click="load">重试</button>
    </div>

    <template v-else-if="contract">
      <div v-if="error" class="notice err" role="alert" data-testid="authorial-error">
        {{ error }} <button type="button" class="link-btn" @click="load">刷新合约</button>
      </div>
      <div v-if="notice" class="notice info" role="status" data-testid="authorial-notice">{{ notice }}</div>

      <p class="contract-summary" data-testid="authorial-summary">
        {{ contract.counts.proposed }} 条待确认 · {{ activeCount }} 条已确认/置顶 · {{ contract.counts.retired }} 条已停用
        · 当前有效投影仅含 <strong>已确认/置顶</strong>（来源与证据逐条可见）。
      </p>

      <div v-if="orderedEntries.length" class="contract-list" data-testid="authorial-entries">
        <article
          v-for="entry in orderedEntries"
          :key="entry.id"
          class="authorial-entry"
          :class="[`st-${entry.status}`, `src-${entry.source}`]"
          :data-testid="`authorial-entry-${entry.id}`"
          :data-status="entry.status"
          :data-source="entry.source"
        >
          <div class="entry-top">
            <span class="entry-kind">{{ kindLabel(entry.kind) }}</span>
            <span class="badge source" :class="`src-${entry.source}`" data-testid="entry-source">
              {{ sourceLabel(entry.source) }}
            </span>
            <span class="badge status" :class="`st-${entry.status}`" data-testid="entry-status">
              {{ statusLabel(entry.status) }}
            </span>
            <span class="entry-meta">{{ scopeText(entry) }}</span>
            <span class="entry-meta" data-testid="entry-confidence">{{ confidenceText(entry) }}</span>
            <span v-if="entry.expires_when" class="entry-meta">失效条件：{{ entry.expires_when }}</span>
          </div>
          <p class="entry-text">{{ entry.text }}</p>
          <p
            v-if="entry.kind === 'pov_misread' && entry.pov_character && entry.misread_target && entry.misread_action"
            class="entry-pov"
            data-testid="entry-pov-structured"
          >
            <span class="evidence-label">误读结构</span>
            视角人物：{{ entry.pov_character }} · 误读对象：{{ entry.misread_target }} · 可见行动：{{ entry.misread_action }}
          </p>
          <div v-if="entry.evidence.length" class="entry-evidence" data-testid="entry-evidence">
            <span class="evidence-label">证据</span>
            <ul>
              <li v-for="(quote, i) in entry.evidence" :key="i">{{ quote }}</li>
            </ul>
          </div>
          <p v-else class="faint entry-no-evidence">作者条目未附依据（可选）。</p>
          <div class="entry-actions">
            <button
              v-if="entry.status === 'proposed'"
              type="button"
              class="btn sm primary"
              :disabled="busy === `confirm:${entry.id}`"
              :aria-label="`确认条目：${entry.text}`"
              data-testid="entry-confirm"
              @click="decide(entry, 'confirm')"
            >确认</button>
            <button
              v-if="entry.status === 'proposed' || entry.status === 'confirmed' || entry.status === 'pinned'"
              type="button"
              class="btn sm ghost"
              :disabled="busy === `pin:${entry.id}`"
              :aria-label="entry.status === 'pinned' ? `取消置顶：${entry.text}` : `置顶条目：${entry.text}`"
              data-testid="entry-pin"
              @click="decide(entry, entry.status === 'pinned' ? 'confirm' : 'pin')"
            >{{ entry.status === 'pinned' ? '取消置顶' : '置顶' }}</button>
            <button
              v-if="entry.status !== 'retired'"
              type="button"
              class="btn sm ghost"
              :disabled="busy === `retire:${entry.id}`"
              :aria-label="`停用条目：${entry.text}`"
              data-testid="entry-retire"
              @click="decide(entry, 'retire')"
            >停用</button>
            <button
              v-if="entry.status === 'retired'"
              type="button"
              class="btn sm ghost"
              :disabled="busy === `confirm:${entry.id}`"
              :aria-label="`恢复条目：${entry.text}`"
              data-testid="entry-restore"
              @click="decide(entry, 'confirm')"
            >恢复为已确认</button>
            <span v-if="busy" class="faint entry-busy">处理中…</span>
          </div>
        </article>
      </div>
      <p v-else class="empty contract-empty" data-testid="authorial-empty">
        还没有作者性条目。可以从下方新增，或让助手提炼并提议；助手提议会以待确认状态出现在这里，由你决定。
      </p>

      <details class="contract-add" data-testid="authorial-add-entry">
        <summary>＋ 新增作者条目（作者确认）</summary>
        <div class="contract-form">
          <div class="field">
            <label for="authorial-kind">类型</label>
            <select id="authorial-kind" v-model="draftKind" class="input" data-testid="authorial-draft-kind">
              <option v-for="item in kinds" :key="item.key" :value="item.key">{{ item.label }}</option>
            </select>
          </div>
          <div class="field grow">
            <label for="authorial-text">内容（≤240 字）</label>
            <input id="authorial-text" v-model="draftText" class="input" maxlength="240"
              placeholder="例：雨夜里两个人修坏掉的收音机，比解释关系更重要" data-testid="authorial-draft-text" />
          </div>
          <template v-if="draftKind === 'pov_misread'">
            <div class="field">
              <label for="authorial-pov-character">视角人物（谁在误读）</label>
              <input id="authorial-pov-character" v-model="draftPovCharacter" class="input" maxlength="64"
                placeholder="例：老周" data-testid="authorial-draft-pov-character" />
            </div>
            <div class="field grow">
              <label for="authorial-misread-target">误读对象（他把什么当成什么）</label>
              <input id="authorial-misread-target" v-model="draftMisreadTarget" class="input" maxlength="240"
                placeholder="例：把阿宁的沉默误认为责怪" data-testid="authorial-draft-misread-target" />
            </div>
            <div class="field grow">
              <label for="authorial-misread-action">可见行动（他因此做了什么）</label>
              <input id="authorial-misread-action" v-model="draftMisreadAction" class="input" maxlength="240"
                placeholder="例：他故意背过身去收网，不再看她" data-testid="authorial-draft-misread-action" />
            </div>
          </template>
          <div class="field">
            <label for="authorial-scope">作用域</label>
            <select id="authorial-scope" v-model="draftScope" class="input" data-testid="authorial-draft-scope">
              <option v-for="item in scopes" :key="item.key" :value="item.key">{{ item.label }}</option>
            </select>
          </div>
          <div v-if="draftScope !== 'book'" class="field">
            <label for="authorial-scope-ref">作用域引用</label>
            <input id="authorial-scope-ref" v-model="draftScopeRef" class="input" maxlength="64"
              :placeholder="draftScope === 'chapter' ? '章号，如 3' : draftScope === 'scene' ? '如 3-1' : '卷名'"
              data-testid="authorial-draft-scope-ref" />
          </div>
          <div class="field">
            <label for="authorial-expires">失效条件（可选）</label>
            <input id="authorial-expires" v-model="draftExpires" class="input" maxlength="64"
              placeholder="如 after_chapter:12（P0 只记录）" data-testid="authorial-draft-expires" />
          </div>
          <div class="field grow">
            <label for="authorial-evidence">依据（可选；原文引文或作者原话）</label>
            <input id="authorial-evidence" v-model="draftEvidence" class="input" maxlength="300"
              placeholder="例：作者原话：这碟醋是雨夜修收音机" data-testid="authorial-draft-evidence" />
          </div>
          <button type="button" class="btn primary" :disabled="busy === 'add'" data-testid="authorial-add-submit" @click="addEntry">
            {{ busy === 'add' ? '保存中…' : '保存为作者确认条目' }}
          </button>
        </div>
      </details>

      <div class="contract-policy" data-testid="authorial-policy">
        <div class="policy-head">
          <strong>章节策略</strong>
          <span class="faint">按章设置；不同角色有不同建议，不是每章都必须完整收口/升华。</span>
        </div>
        <div class="contract-form">
          <div class="field narrow">
            <label for="authorial-chapter">章号</label>
            <input id="authorial-chapter" v-model.number="chapter" class="input" type="number" min="1" max="9999"
              data-testid="authorial-policy-chapter" />
          </div>
          <div class="field">
            <label for="authorial-role">章节角色</label>
            <select id="authorial-role" v-model="policyRole" class="input" data-testid="authorial-policy-role" @change="applyRoleDefaults">
              <option v-for="item in roles" :key="item.key" :value="item.key">{{ item.label }}</option>
            </select>
          </div>
          <div class="field">
            <label for="authorial-closure">收束程度</label>
            <select id="authorial-closure" v-model="policyClosure" class="input" data-testid="authorial-policy-closure">
              <option v-for="item in closures" :key="item.key" :value="item.key">{{ item.label }}</option>
            </select>
          </div>
          <div class="field narrow">
            <label for="authorial-linger">停留预算</label>
            <input id="authorial-linger" v-model.number="policyLinger" class="input" type="number" min="0" max="1" step="0.05"
              data-testid="authorial-policy-linger" />
          </div>
          <div class="field narrow">
            <label for="authorial-focus">焦点数</label>
            <select id="authorial-focus" v-model="policyFocus" class="input" data-testid="authorial-policy-focus">
              <option value="1">1</option>
              <option value="2">2</option>
              <option value="3">3</option>
            </select>
          </div>
          <div class="field grow">
            <label for="authorial-required-change">本章必须发生的变化 / 兑现（≤240 字；高收束章建议填写）</label>
            <input id="authorial-required-change" v-model="policyRequiredChange" class="input" maxlength="240"
              placeholder="例：老周拆开信并承认那晚没拦姐姐；阿宁承认信是她寄的"
              data-testid="authorial-policy-required-change" />
          </div>
          <div class="field wide">
            <label for="authorial-must-not">负向约束 must_not（每行一条；最多 8 条、每条 ≤240 字；写了就必须遵守）</label>
            <textarea id="authorial-must-not" v-model="policyMustNot" class="input" rows="3"
              placeholder="每行一条，例如：&#10;不得让老周说出“我原谅你”&#10;不得新增第二个知情者"
              data-testid="authorial-policy-must-not"></textarea>
          </div>
          <div class="field grow">
            <label for="authorial-ending-action">结尾最后动作 ending_action（≤240 字；可选，终章建议填写）</label>
            <input id="authorial-ending-action" v-model="policyEndingAction" class="input" maxlength="240"
              placeholder="例：老周把修好的收音机放在渡口石阶上，转身离开"
              data-testid="authorial-policy-ending-action" />
          </div>
          <div class="field">
            <label for="authorial-policy-expires">失效条件（可选）</label>
            <input id="authorial-policy-expires" v-model="policyExpires" class="input" maxlength="64"
              placeholder="如 after_chapter:8" data-testid="authorial-policy-expires" />
          </div>
          <button type="button" class="btn" :disabled="busy === 'policy'" data-testid="authorial-policy-save" @click="savePolicy">
            {{ busy === 'policy' ? '保存中…' : '保存本章策略' }}
          </button>
        </div>
        <p class="policy-facts">
          第 {{ chapter }} 章：
          <span v-if="selectedPolicySaved" class="tag">已由作者设置</span>
          <span v-else class="tag ghost">尚未设置 · 当前按默认常规推进</span>
          <span class="faint">焦点数 1–3 是“允许重点展开的焦点上限”，不是每章必须凑满；安静章可选“不强行收束”。</span>
          <span class="faint">高收束 / 高潮 / 终章会自动要求一次不可逆的选择与兑现；书级“只留悬念”的省略项在这些章不再压制变化。</span>
          <span class="faint">must_not 会逐条做写后负向验收；终章 / 收束章还会核对 ending_action 是否停在最后动作上。</span>
        </p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.authorial-contract { margin-top: var(--gap); }
.contract-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.contract-scope { font-size: var(--fs-sm); margin: 4px 0 8px; }
.contract-summary { font-size: var(--fs-sm); margin: 6px 0 8px; }
.contract-list { display: grid; gap: 8px; margin: 8px 0 10px; }
.authorial-entry { border: 1px solid var(--line, #dde); border-radius: 10px; padding: 8px 10px; background: var(--bg-card, transparent); }
.authorial-entry.st-proposed { border-left: 3px solid #c78a1a; }
.authorial-entry.st-confirmed { border-left: 3px solid #2f7d57; }
.authorial-entry.st-pinned { border-left: 3px solid #2563eb; }
.authorial-entry.st-retired { opacity: .72; }
.entry-top { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.entry-kind { font-weight: 600; }
.badge { display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 10px; font-size: 11px; background: var(--bg-sunken, #f1f2f4); }
.badge.src-agent { background: #fff2d6; color: #7a4b00; }
.badge.src-author { background: #e4efff; color: #1f4c8f; }
.badge.st-proposed { background: #fff2d6; color: #7a4b00; }
.badge.st-confirmed { background: #e2f4e9; color: #1b6542; }
.badge.st-pinned { background: #e2ecff; color: #1d4192; }
.badge.st-retired { background: #eceef1; color: #5a6472; }
.entry-meta { color: var(--fg-muted, #667); }
.entry-text { margin: 5px 0; font-size: var(--fs-sm); line-height: 1.6; }
.entry-pov { margin: 3px 0; font-size: 12px; line-height: 1.5; color: var(--fg-muted, #667); }
.entry-evidence { font-size: 12px; margin: 4px 0; }
.entry-evidence ul { margin: 2px 0 0; padding-left: 18px; }
.entry-evidence li { white-space: pre-wrap; overflow-wrap: anywhere; }
.evidence-label { color: var(--fg-muted, #667); font-weight: 600; }
.entry-no-evidence { font-size: 12px; margin: 2px 0; }
.entry-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; align-items: center; }
.entry-busy { font-size: 12px; }
.contract-add { margin: 8px 0; }
.contract-add summary { cursor: pointer; font-weight: 600; font-size: var(--fs-sm); }
.contract-form { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-end; margin-top: 8px; }
.contract-form .field { display: flex; flex-direction: column; gap: 3px; min-width: 130px; }
.contract-form .field.grow { flex: 1; min-width: 200px; }
.contract-form .field.wide { flex: 1 1 100%; }
.contract-form .field.narrow { min-width: 78px; width: 86px; }
.contract-form label { font-size: 12px; color: var(--fg-muted, #667); }
.contract-form textarea.input { resize: vertical; min-height: 72px; line-height: 1.55; }
.contract-policy { border-top: 1px dashed var(--line, #dde); margin-top: 10px; padding-top: 8px; }
.policy-head { display: flex; gap: 8px; flex-wrap: wrap; align-items: baseline; font-size: var(--fs-sm); }
.policy-facts { font-size: 12px; color: var(--fg-muted, #667); margin: 8px 0 0; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.tag.ghost { background: transparent; border: 1px solid var(--line, #dde); }
@media (max-width: 720px) { .contract-form .field { flex: 1 1 100%; } .contract-form .field.narrow { width: auto; } }
</style>
