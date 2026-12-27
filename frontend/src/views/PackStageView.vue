<script setup lang="ts">
/**
 * 模式包局舞台：通用数值模拟运行时（mode = numeric_sim）的玩家界面。
 *
 * 与旧 TheatreView 完全独立：不读写旧 play_session / theatre_turn；
 * 读取 GET /pack-play/sessions/{sid} 的引擎快照，POST actions 后只渲染后端事实：
 * - 属性/派生值/动作可用性/事件/结局全部来自 snapshot，前端不自行计算或改数；
 * - 「写作投影」展示运行时生成给写作模型的事实块（可复制），不在本页调用写作模型；
 * - 行动请求带 request_id，后端重复请求幂等，不重复扣数值。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Check, Copy, RefreshCw, RotateCcw, Sparkles } from "@lucide/vue";
import { api } from "@/api/client";
import type {
  ModePackEnding, ModePackLogEvent, PackSessionView, PackSnapshot,
  PackSnapshotAction, PackSnapshotPanel,
} from "@/api/modePacks";
import ProjectNav from "@/components/ProjectNav.vue";
import { errorText } from "@/utils/errors";

const route = useRoute();
const router = useRouter();
const pid = Number(route.params.id);
const sid = Number(route.params.sid);

const view = ref<PackSessionView | null>(null);
const loading = ref(true);
const loadError = ref("");
const actionError = ref("");
const busyAction = ref("");
const busyNew = ref(false);
const copying = ref(false);
const copied = ref(false);

const snapshot = computed<PackSnapshot | null>(() => view.value?.snapshot ?? null);
const session = computed(() => view.value?.session ?? null);
const latestLog = computed<ModePackLogEvent[]>(() =>
  [...(snapshot.value?.log ?? [])].reverse());
const availableCount = computed(() =>
  (snapshot.value?.actions ?? []).filter(a => a.available).length);
const totalActions = computed(() => snapshot.value?.actions.length ?? 0);
const progressPercent = computed(() => {
  const s = snapshot.value;
  if (!s || !s.max_turns) return 0;
  if (s.status === "ended") return 100;
  return Math.min(100, Math.max(0, Math.round((s.turn / s.max_turns) * 100)));
});
const packStyle = computed<Record<string, string>>(() => ({
  "--pack-accent": snapshot.value?.pack_accent || "#166953",
}));
const endings = computed<ModePackEnding[]>(() => snapshot.value?.pack.endings ?? []);
const panels = computed<PackSnapshotPanel[]>(() => snapshot.value?.panels ?? []);
const isEnded = computed(() => snapshot.value?.status === "ended");
const reachedEndingCount = computed(() =>
  endings.value.filter(e => e.id === snapshot.value?.ending?.id).length);

function fmtNumber(value: number): string {
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  return Number.isInteger(num) ? String(num) : String(Math.round(num * 100) / 100);
}

function signedDelta(value: number): string {
  const num = Number(value);
  const text = fmtNumber(num);
  return num > 0 ? `+${text}` : text;
}

function requestId(prefix: string): string {
  return `${prefix}-${sid}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

async function load(silent = false): Promise<void> {
  if (!silent) loading.value = true;
  loadError.value = "";
  try {
    view.value = await api.packPlaySession(pid, sid);
  } catch (err) {
    loadError.value = errorText(err);
  } finally {
    loading.value = false;
  }
}

async function act(action: PackSnapshotAction): Promise<void> {
  const snap = snapshot.value;
  if (!snap || busyAction.value || snap.status === "ended") return;
  actionError.value = "";
  if (!action.available) {
    actionError.value = action.reasons.join("；") || "这个行动现在还不能执行。";
    return;
  }
  busyAction.value = action.id;
  try {
    const next = await api.packPlayAction(pid, sid, {
      action_id: action.id, request_id: requestId("pack-act"),
    });
    view.value = next;
  } catch (err) {
    actionError.value = errorText(err);
    // 409（已结束/请求冲突）或 404 时同步一次真实状态，避免界面停留在旧回合。
    try {
      view.value = await api.packPlaySession(pid, sid);
    } catch {
      /* 保留原界面与错误提示 */
    }
  } finally {
    busyAction.value = "";
  }
}

async function newRound(): Promise<void> {
  const snap = snapshot.value;
  if (!snap || busyNew.value) return;
  actionError.value = "";
  busyNew.value = true;
  try {
    const created = await api.createPackPlaySession(pid, {
      pack_id: snap.pack_id,
      request_id: requestId("pack-new"),
      title: session.value?.title || snap.pack_name,
    });
    await router.push(`/projects/${pid}/pack-play/${created.session.id}`);
  } catch (err) {
    actionError.value = errorText(err);
  } finally {
    busyNew.value = false;
  }
}

async function copyProjection(): Promise<void> {
  const text = snapshot.value?.writer_projection?.text ?? "";
  if (!text) return;
  copying.value = true;
  try {
    await navigator.clipboard.writeText(text);
    copied.value = true;
    window.setTimeout(() => { copied.value = false; }, 1600);
  } catch {
    actionError.value = "复制失败，请手动选中投影文本复制。";
  } finally {
    copying.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <div class="pack-stage" :style="packStyle">
    <ProjectNav :project-id="pid" />

    <div v-if="loading && !snapshot" class="card stage-state" role="status" aria-live="polite">
      <span class="spinner" aria-hidden="true"></span>
      <p>正在读取这一局的状态账本…</p>
    </div>

    <div v-else-if="loadError && !snapshot" class="card stage-state is-error" role="alert">
      <h2>这一局读不出来</h2>
      <p>{{ loadError }}</p>
      <div class="stage-state-actions">
        <button type="button" class="btn primary" @click="load()">
          <RefreshCw :size="15" /> 重新读取
        </button>
        <router-link class="btn" :to="`/projects/${pid}/play`">返回文游</router-link>
      </div>
    </div>

    <template v-else-if="snapshot">
      <div class="stage-topline">
        <router-link class="stage-back" :to="`/projects/${pid}/play`">
          <ArrowLeft :size="15" /> 返回文游
        </router-link>
        <span class="topline-sep" aria-hidden="true">/</span>
        <span class="topline-fact">模式包 r{{ snapshot.pack_revision ?? 1 }}</span>
        <span class="topline-sep" aria-hidden="true">·</span>
        <span class="topline-fact">规则固定于开局快照</span>
        <router-link class="topline-link" :to="`/projects/${pid}/workshop`">打开模式工坊</router-link>
      </div>

      <header class="stage-hero">
        <div class="hero-main">
          <div class="hero-glyph" aria-hidden="true">{{ snapshot.pack_glyph || "✦" }}</div>
          <div class="hero-copy">
            <div class="hero-eyebrow">
              <span class="hero-dot" aria-hidden="true"></span>
              模式包局 · 通用数值模拟
            </div>
            <h1>{{ snapshot.pack_name }}</h1>
            <p class="hero-sub">
              {{ snapshot.pack.description }}
            </p>
            <div class="hero-chips">
              <span class="hero-chip" :class="isEnded ? 'is-ended' : 'is-live'">
                <i aria-hidden="true"></i>{{ isEnded ? "已结束" : "进行中" }}
              </span>
              <span class="hero-chip">
                第 {{ snapshot.turn }} {{ snapshot.turn_label }} / 共 {{ snapshot.max_turns }} {{ snapshot.turn_label }}
              </span>
              <span v-if="snapshot.session_title && snapshot.session_title !== snapshot.pack_name" class="hero-chip">
                本局：{{ snapshot.session_title }}
              </span>
            </div>
          </div>
        </div>
        <div class="hero-progress" aria-hidden="true">
          <div class="progress-head">
            <span>进度</span>
            <strong>{{ progressPercent }}%</strong>
          </div>
          <div class="progress-track"><i :style="{ width: progressPercent + '%' }"></i></div>
          <div class="progress-foot">
            <span>{{ snapshot.turn_label }} {{ snapshot.turn }}</span>
            <span>余 {{ snapshot.turns_left }} {{ snapshot.turn_label }}</span>
          </div>
        </div>
      </header>

      <section v-if="isEnded && snapshot.ending" class="stage-ending" :class="`tone-${snapshot.ending.tone}`" aria-live="polite">
        <div class="ending-mark" aria-hidden="true">终</div>
        <div class="ending-copy">
          <div class="ending-kicker">本局结局 · {{ snapshot.ending.title }}</div>
          <p>{{ snapshot.ending.summary }}</p>
        </div>
        <div class="ending-actions">
          <button type="button" class="btn primary" :disabled="busyNew" @click="newRound">
            <RotateCcw :size="15" /> {{ busyNew ? "开局中…" : "另开一局" }}
          </button>
          <router-link class="btn" :to="`/projects/${pid}/workshop`">回到模式工坊</router-link>
        </div>
      </section>

      <section v-if="panels.length" class="cp-section" aria-label="自定义面板">
        <div class="cp-grid" :class="{ 'is-single': panels.length === 1 }">
          <article
            v-for="panel in panels"
            :key="panel.id"
            class="cp-card"
            :class="`style-${panel.style}`"
          >
            <header class="cp-head">
              <div>
                <div class="cp-kicker">模式自定义面板</div>
                <h2>{{ panel.title }}</h2>
              </div>
              <span v-if="panel.subtitle" class="cp-sub">{{ panel.subtitle }}</span>
            </header>
            <div class="cp-metrics">
              <div
                v-for="metric in panel.metrics"
                :key="metric.id"
                class="cp-metric"
                :class="{ 'is-derived': metric.kind === 'derived', 'is-badge': metric.display === 'badge' }"
                :title="metric.description || metric.label"
              >
                <div class="cp-metric-line">
                  <span class="cp-label">
                    {{ metric.label }}
                    <em v-if="metric.kind === 'derived'">派生</em>
                  </span>
                  <strong class="cp-value" :class="{ 'is-badge-value': metric.display === 'badge' }">
                    {{ metric.value_text }}
                  </strong>
                </div>
                <div v-if="panel.style === 'bars' && metric.ratio != null" class="cp-bar" role="presentation">
                  <i :style="{ width: Math.round(metric.ratio * 100) + '%' }"></i>
                </div>
              </div>
            </div>
            <p v-if="panel.footnote" class="cp-foot">{{ panel.footnote }}</p>
          </article>
        </div>
      </section>

      <div class="stage-layout">
        <aside class="stage-rail">
          <section class="card stage-panel action-panel" aria-label="本回合行动">
            <header class="panel-head">
              <div>
                <div class="panel-kicker">本回合 · 第 {{ snapshot.turn }} {{ snapshot.turn_label }}</div>
                <h2>{{ isEnded ? "这一局已结束" : "选择行动" }}</h2>
              </div>
              <span v-if="!isEnded" class="panel-badge">{{ availableCount }} / {{ totalActions }} 可执行</span>
              <span v-else class="panel-badge">只读回看</span>
            </header>

            <p v-if="isEnded" class="action-ended-note">
              结局「{{ snapshot.ending?.title || "历劫期满" }}」已经落定；这一局存档不再接受行动，可以回看日志、属性与写作投影，或另开一局。
            </p>

            <div v-if="actionError" class="stage-alert is-error" role="alert">{{ actionError }}</div>

            <template v-if="!isEnded">
              <div class="action-list">
                <button
                  v-for="action in snapshot.actions"
                  :key="action.id"
                  type="button"
                  class="action-card"
                  :class="{ 'is-unavailable': !action.available, 'is-busy': busyAction === action.id }"
                  :disabled="!!busyAction || !action.available"
                  :aria-label="`${action.label}${action.available ? '' : '（不可用：' + action.reasons.join('；') + '）'}`"
                  @click="act(action)"
                >
                  <span class="action-icon" aria-hidden="true">{{ action.icon || "✦" }}</span>
                  <span class="action-copy">
                    <span class="action-title-row">
                      <strong>{{ action.label }}</strong>
                      <span class="action-cat">{{ action.category || "行动" }}</span>
                      <span v-if="busyAction === action.id" class="spinner action-spinner" aria-hidden="true"></span>
                    </span>
                    <span v-if="action.description" class="action-desc">{{ action.description }}</span>
                    <span v-if="!action.available" class="action-reason">
                      {{ action.reasons.join("；") }}
                    </span>
                  </span>
                </button>
              </div>
              <p class="panel-foot">
                行动由规则引擎确定性裁决；随机分支使用本局种子，刷新/重试不会重复结算。
              </p>
            </template>

            <div v-else class="ended-actions">
              <button type="button" class="btn primary" :disabled="busyNew" @click="newRound">
                <RotateCcw :size="15" /> {{ busyNew ? "开局中…" : "另开一局" }}
              </button>
              <router-link class="btn" :to="`/projects/${pid}/play`">返回文游</router-link>
            </div>
          </section>

          <section class="card stage-panel projection-panel" aria-label="给写作模型的投影">
            <header class="panel-head">
              <div>
                <div class="panel-kicker">写作接口 · 只读事实块</div>
                <h2>给写作模型的投影</h2>
              </div>
              <button type="button" class="btn ghost tiny" :disabled="copying" @click="copyProjection">
                <component :is="copied ? Check : Copy" :size="14" />
                {{ copied ? "已复制" : "复制" }}
              </button>
            </header>
            <p class="projection-lead">
              仅投影重点状态、最近 {{ snapshot.writer_projection.recent_events.length }} 条事件与写作指令；写作模型不参与算账。
            </p>
            <div class="projection-focus">
              <span v-for="f in snapshot.writer_projection.focus" :key="f.id" class="focus-chip">
                {{ f.label }} <b>{{ f.value_text }}</b>
              </span>
            </div>
            <pre class="projection-text" tabindex="0">{{ snapshot.writer_projection.text }}</pre>
          </section>
        </aside>

        <div class="stage-main">
          <section class="card stage-panel attrs-panel" aria-label="状态面板">
            <header class="panel-head">
              <div>
                <div class="panel-kicker">确定性账本 · 按组显示</div>
                <h2>状态面板</h2>
              </div>
              <span class="panel-badge">
                {{ snapshot.groups.reduce((n, g) => n + g.base_count, 0) }} 基础
                · {{ snapshot.groups.reduce((n, g) => n + g.derived_count, 0) }} 派生
              </span>
            </header>
            <div class="attr-groups">
              <section v-for="group in snapshot.groups" :key="group.id" class="attr-group">
                <header class="attr-group-head">
                  <h3>{{ group.label }}</h3>
                  <span>{{ group.base_count + group.derived_count }} 项</span>
                </header>
                <div class="attr-list">
                  <div
                    v-for="item in group.items"
                    :key="item.id"
                    class="attr-item"
                    :class="{ 'is-derived': item.kind === 'derived', 'is-badge': item.display === 'badge' }"
                    :title="item.description || item.label"
                  >
                    <div class="attr-row">
                      <span class="attr-name">
                        {{ item.label }}
                        <em v-if="item.kind === 'derived'" title="由其他属性实时计算，不可直接加点">派生</em>
                      </span>
                      <strong class="attr-value" :class="{ 'is-badge-value': item.display === 'badge' }">
                        {{ item.value_text }}
                      </strong>
                    </div>
                    <div v-if="item.display === 'bar' && item.ratio != null" class="attr-bar" role="presentation">
                      <i :style="{ width: Math.round(item.ratio * 100) + '%' }"></i>
                    </div>
                  </div>
                </div>
              </section>
            </div>
          </section>

          <section class="card stage-panel log-panel" aria-label="事件日志">
            <header class="panel-head">
              <div>
                <div class="panel-kicker">已发生的事实</div>
                <h2>事件日志</h2>
              </div>
              <span class="panel-badge">{{ latestLog.length }} 条</span>
            </header>
            <div v-if="!latestLog.length" class="log-empty">
              <Sparkles :size="20" aria-hidden="true" />
              <p>还没有行动。从左侧选择一项行动，写下第一{{ snapshot.turn_label }}。</p>
            </div>
            <ol v-else class="log-list">
              <li v-for="ev in latestLog" :key="ev.seq" class="log-entry" :class="{ 'is-ended': ev.ended }">
                <div class="log-turn">
                  <span>第 {{ ev.turn }} {{ snapshot.turn_label }}</span>
                  <small>#{{ ev.seq }}</small>
                </div>
                <div class="log-body">
                  <div class="log-head">
                    <strong>{{ ev.action_label }}</strong>
                    <span v-if="ev.outcome_label" class="log-outcome">{{ ev.outcome_label }}</span>
                    <span v-if="ev.ended" class="log-ended-tag">触发结局</span>
                  </div>
                  <p v-if="ev.flavor" class="log-prose">{{ ev.flavor }}</p>
                  <div v-if="ev.changes.length" class="log-changes">
                    <span
                      v-for="ch in ev.changes"
                      :key="ch.id"
                      class="log-change"
                      :class="ch.delta >= 0 ? 'is-up' : 'is-down'"
                    >{{ ch.label }} {{ signedDelta(ch.delta) }}{{ ch.unit || "" }}</span>
                  </div>
                  <span v-else class="log-nochange">数值未变化</span>
                  <div v-if="ev.triggers?.length" class="log-triggers">
                    <span v-for="trigger in ev.triggers" :key="trigger.id" class="log-trigger">
                      <b>触发 · {{ trigger.label }}</b>
                      <template v-if="trigger.message"> {{ trigger.message }}</template>
                    </span>
                  </div>
                </div>
              </li>
            </ol>
          </section>

          <details class="card stage-panel endings-panel">
            <summary class="endings-summary">
              <span>
                <span class="panel-kicker">规则包定义</span>
                <strong>结局图鉴 · {{ endings.length }} 种</strong>
              </span>
              <span class="endings-count">{{ reachedEndingCount }} 个已触达</span>
            </summary>
            <ul class="endings-list">
              <li v-for="ending in endings" :key="ending.id" :class="[`tone-${ending.tone}`, { 'is-reached': ending.id === snapshot.ending?.id }]">
                <div class="ending-item-head">
                  <strong>{{ ending.title }}</strong>
                  <span class="ending-tone">{{ ending.tone === "good" ? "好结局" : ending.tone === "bad" ? "坏结局" : "中性结局" }}</span>
                </div>
                <p>{{ ending.summary }}</p>
              </li>
            </ul>
          </details>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.pack-stage {
  --pack-accent: #166953;
  --ps-panel: 13px;
  min-width: 0;
}
.stage-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 260px;
  padding: 36px 20px;
  text-align: center;
}
.stage-state p { margin: 0; color: var(--fg-muted); font-size: var(--fs-sm); line-height: 1.7; }
.stage-state h2 { margin: 0; font-family: var(--font-display); font-size: var(--fs-2xl); font-weight: 600; }
.stage-state.is-error { border-color: color-mix(in srgb, var(--danger) 30%, var(--border)); }
.stage-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 4px; }

.stage-topline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
}
.stage-back {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--fg);
  font-weight: 600;
  text-decoration: none;
}
.stage-back:hover { color: var(--accent-ink); }
.topline-sep { color: var(--fg-faint); }
.topline-fact { color: var(--fg-muted); }
.topline-link {
  margin-left: auto;
  color: var(--accent-ink);
  font-weight: 600;
  text-decoration: none;
}
.topline-link:hover { text-decoration: underline; }

/* ── Hero：本局进度与模式身份 ─────────────────────────────────────────── */
.stage-hero {
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 22px;
  margin-bottom: 14px;
  padding: 22px 24px 18px;
  overflow: hidden;
  border-radius: 16px;
  color: #f5fbf8;
  background:
    radial-gradient(circle at 88% -30%, color-mix(in srgb, var(--pack-accent) 72%, transparent), transparent 56%),
    linear-gradient(135deg, color-mix(in srgb, var(--pack-accent) 52%, #0c2622) 0%, #0d2421 58%, #102e29 100%);
  box-shadow: 0 20px 46px -30px rgba(8, 32, 28, .7), var(--shadow-sm);
}
.stage-hero::after {
  content: "";
  position: absolute;
  inset: 0;
  pointer-events: none;
  background: radial-gradient(circle at 14% 120%, rgba(255, 255, 255, .09), transparent 42%);
}
.hero-main {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: flex-start;
  gap: 14px;
  min-width: 0;
}
.hero-glyph {
  display: grid;
  place-items: center;
  width: 54px;
  height: 54px;
  flex: none;
  border: 1px solid rgba(255, 255, 255, .2);
  border-radius: 15px;
  background: rgba(255, 255, 255, .11);
  color: #fffdf6;
  font-family: var(--font-display);
  font-size: 27px;
  line-height: 1;
  backdrop-filter: blur(8px);
}
.hero-copy { min-width: 0; }
.hero-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: rgba(231, 248, 239, .7);
  font-size: var(--fs-2xs);
  font-weight: 700;
  line-height: 1.4;
  letter-spacing: .13em;
  text-transform: uppercase;
}
.hero-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #9de2c1;
  box-shadow: 0 0 0 3px rgba(157, 226, 193, .16);
}
.stage-hero h1 {
  margin: 3px 0 4px;
  color: #fffdf8;
  font-family: var(--font-display);
  font-size: clamp(26px, 3vw, 38px);
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: -.01em;
}
.hero-sub {
  max-width: 72ch;
  margin: 0;
  color: rgba(232, 247, 240, .76);
  font-size: var(--fs-xs);
  line-height: 1.7;
}
.hero-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.hero-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid rgba(255, 255, 255, .16);
  border-radius: var(--radius-full);
  background: rgba(5, 22, 19, .26);
  color: rgba(242, 252, 247, .88);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.55;
  white-space: nowrap;
}
.hero-chip i { width: 6px; height: 6px; border-radius: 50%; background: #9de2c1; }
.hero-chip.is-ended { border-color: rgba(255, 222, 177, .35); color: #ffe6c2; }
.hero-chip.is-ended i { background: #ffd292; }
.hero-progress {
  position: relative;
  z-index: 1;
  width: 190px;
  flex: none;
  padding-bottom: 2px;
}
.progress-head, .progress-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: rgba(232, 247, 240, .66);
  font-size: 10px;
  line-height: 1.5;
}
.progress-head strong {
  color: #fffdf6;
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  font-weight: 600;
}
.progress-track {
  height: 6px;
  margin: 5px 0;
  overflow: hidden;
  border-radius: var(--radius-full);
  background: rgba(255, 255, 255, .15);
}
.progress-track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #b9f0d5, #fff1c4);
  transition: width .24s var(--ease-standard, ease);
}

/* ── 结局横幅 ─────────────────────────────────────────────────────────── */
.stage-ending {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 13px 16px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: var(--ps-panel);
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.stage-ending.tone-bad { border-left-color: var(--danger); background: color-mix(in srgb, var(--danger-soft) 46%, var(--bg-elev)); }
.stage-ending.tone-good { border-left-color: var(--ok); background: color-mix(in srgb, var(--ok-soft) 46%, var(--bg-elev)); }
.ending-mark {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  flex: none;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-elev);
  color: var(--accent-ink);
  font-family: var(--font-display);
  font-size: var(--fs-md);
}
.ending-copy { flex: 1 1 260px; min-width: 0; }
.ending-kicker {
  color: var(--fg);
  font-family: var(--font-display);
  font-size: var(--fs-lg);
  font-weight: 600;
  line-height: 1.4;
}
.ending-copy p { margin: 2px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.ending-actions { display: flex; flex-wrap: wrap; gap: 7px; }

/* ── 自定义面板（声明式：cards / bars；只展示引擎算好的指标） ───────────── */
.cp-section { margin-bottom: 14px; }
.cp-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: stretch;
}
.cp-grid.is-single { grid-template-columns: minmax(0, 1fr); }
.cp-card {
  min-width: 0;
  padding: 13px 15px 12px;
  border: 1px solid var(--border);
  border-top: 2px solid color-mix(in srgb, var(--pack-accent) 64%, var(--border));
  border-radius: var(--ps-panel);
  background:
    radial-gradient(circle at 100% 0%, color-mix(in srgb, var(--pack-accent) 9%, transparent), transparent 58%),
    var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.cp-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 9px;
}
.cp-kicker {
  margin-bottom: 1px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  font-weight: 700;
  letter-spacing: .09em;
  line-height: 1.4;
  text-transform: uppercase;
}
.cp-head h2 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-display);
  font-size: var(--fs-xl);
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -.01em;
}
.cp-sub { color: var(--fg-faint); font-size: var(--fs-2xs); line-height: 1.5; }
.cp-metrics { display: grid; gap: 7px 12px; }
.cp-card.style-cards .cp-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.cp-card.style-bars .cp-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.cp-metric {
  min-width: 0;
  padding: 7px 8px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg) 54%, var(--bg-elev));
}
.cp-metric.is-derived { border-style: dashed; background: color-mix(in srgb, var(--accent-soft) 26%, var(--bg-elev)); }
.cp-metric-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}
.cp-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 500;
  line-height: 1.5;
}
.cp-label em {
  flex: none;
  padding: 0 4px;
  border: 1px solid var(--accent-line);
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: 8px;
  font-style: normal;
  font-weight: 600;
  line-height: 1.55;
}
.cp-value {
  flex: none;
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  font-weight: 650;
  line-height: 1.35;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.cp-value.is-badge-value {
  padding: 0 8px;
  border: 1px solid var(--accent-line);
  border-radius: var(--radius-full);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-family: var(--font-sans);
  font-size: var(--fs-2xs);
}
.cp-bar {
  height: 4px;
  margin-top: 5px;
  overflow: hidden;
  border-radius: var(--radius-full);
  background: color-mix(in srgb, var(--border) 62%, var(--bg-sunken));
}
.cp-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, color-mix(in srgb, var(--pack-accent) 62%, #82c9ae), var(--pack-accent));
  transition: width .22s var(--ease-standard, ease);
}
.cp-foot { margin: 8px 0 0; color: var(--fg-faint); font-size: 10px; line-height: 1.55; }

/* ── 布局：右侧操作 + 投影，左侧属性与日志；窄屏先操作后明细 ─────────── */
.stage-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 342px;
  grid-template-areas: "main rail";
  gap: 14px;
  align-items: start;
}
.stage-main { grid-area: main; display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.stage-rail { grid-area: rail; display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.stage-panel {
  min-width: 0;
  padding: 15px 16px;
  border: 1px solid var(--border);
  border-radius: var(--ps-panel);
  background: var(--bg-elev);
  box-shadow: var(--shadow-sm);
}
.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.panel-kicker {
  margin-bottom: 2px;
  color: var(--fg-faint);
  font-size: var(--fs-3xs);
  font-weight: 700;
  line-height: 1.35;
  letter-spacing: .1em;
  text-transform: uppercase;
}
.panel-head h2 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-lg);
  font-weight: 650;
  line-height: 1.35;
  letter-spacing: -.01em;
}
.panel-badge {
  display: inline-flex;
  align-items: center;
  flex: none;
  padding: 2px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  font-weight: 600;
  line-height: 1.6;
  white-space: nowrap;
}
.panel-foot {
  margin: 10px 0 0;
  color: var(--fg-faint);
  font-size: var(--fs-2xs);
  line-height: 1.6;
}
.stage-alert {
  margin-bottom: 9px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 9px;
  font-size: var(--fs-xs);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.stage-alert.is-error { background: var(--danger-soft); border-color: color-mix(in srgb, var(--danger) 25%, transparent); color: var(--danger); }

/* ── 行动台 ───────────────────────────────────────────────────────────── */
.action-list { display: flex; flex-direction: column; gap: 7px; }
.action-card {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  width: 100%;
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 11px;
  background: var(--bg-elev);
  color: var(--fg);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background .15s ease, box-shadow .15s ease;
}
.action-card:hover:not(:disabled) {
  border-color: var(--accent-line);
  background: color-mix(in srgb, var(--accent-soft) 28%, var(--bg-elev));
  box-shadow: 0 6px 16px -14px rgba(18, 58, 48, .55);
}
.action-card:active:not(:disabled) { transform: translateY(1px); }
.action-card.is-unavailable {
  cursor: not-allowed;
  border-style: dashed;
  background: color-mix(in srgb, var(--bg-sunken) 45%, var(--bg-elev));
  opacity: .82;
}
.action-card.is-unavailable .action-icon { filter: saturate(.35); opacity: .7; }
.action-card.is-unavailable .action-title-row strong { color: var(--fg-muted); }
.action-card.is-busy { border-color: var(--accent-line); }
.action-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: none;
  border: 1px solid var(--accent-line);
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: var(--fs-xs);
  line-height: 1;
}
.action-copy { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.action-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 7px; }
.action-title-row strong { color: var(--fg); font-size: var(--fs-sm); font-weight: 650; line-height: 1.45; }
.action-cat {
  padding: 1px 6px;
  border-radius: var(--radius-full);
  background: var(--bg-sunken);
  color: var(--fg-faint);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.55;
}
.action-desc { color: var(--fg-muted); font-size: var(--fs-2xs); line-height: 1.6; }
.action-reason {
  margin-top: 1px;
  color: var(--warn);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
}
.action-spinner { width: 12px; height: 12px; border-width: 1.6px; margin-left: auto; }
.action-ended-note {
  margin: 0 0 9px;
  padding: 9px 10px;
  border: 1px dashed var(--border);
  border-radius: 9px;
  background: var(--bg-sunken);
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  line-height: 1.65;
}
.ended-actions { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 4px; }

/* ── 写作投影 ─────────────────────────────────────────────────────────── */
.tiny.btn { min-height: 28px; padding: 3px 8px; font-size: var(--fs-2xs); border-radius: 7px; }
.projection-lead {
  margin: 0 0 8px;
  color: var(--fg-muted);
  font-size: var(--fs-2xs);
  line-height: 1.6;
}
.projection-focus { display: flex; flex-wrap: wrap; gap: 4px 5px; margin-bottom: 8px; }
.focus-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg);
  color: var(--fg-muted);
  font-size: 10px;
  line-height: 1.55;
}
.focus-chip b { color: var(--fg); font-weight: 650; }
.projection-text {
  max-height: 300px;
  margin: 0;
  padding: 10px 11px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg-sunken) 62%, var(--bg-elev));
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-2xs);
  line-height: 1.75;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* ── 状态面板 ─────────────────────────────────────────────────────────── */
.attrs-panel { padding-bottom: 14px; }
.attr-groups {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-items: start;
}
.attr-group {
  min-width: 0;
  padding: 10px 11px 8px;
  border: 1px solid var(--border);
  border-radius: 11px;
  background: color-mix(in srgb, var(--bg) 52%, var(--bg-elev));
}
.attr-group-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 5px;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--border);
}
.attr-group-head h3 {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: var(--fs-sm);
  font-weight: 650;
  line-height: 1.4;
}
.attr-group-head span { flex: none; color: var(--fg-faint); font-family: var(--font-mono); font-size: 10px; }
.attr-list { display: flex; flex-direction: column; gap: 6px; }
.attr-item { min-width: 0; padding: 1px 0; }
.attr-row { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.attr-name {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  color: var(--fg-muted);
  font-size: var(--fs-xs);
  font-weight: 500;
  line-height: 1.5;
}
.attr-item.is-derived .attr-name { color: var(--fg); font-weight: 600; }
.attr-name em {
  padding: 0 4px;
  border: 1px solid var(--accent-line);
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: 9px;
  font-style: normal;
  font-weight: 600;
  line-height: 1.55;
}
.attr-value {
  flex: none;
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  font-weight: 600;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.attr-value.is-badge-value {
  padding: 0 8px;
  border: 1px solid var(--accent-line);
  border-radius: var(--radius-full);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-family: var(--font-sans);
}
.attr-bar {
  height: 4px;
  margin-top: 4px;
  overflow: hidden;
  border-radius: var(--radius-full);
  background: color-mix(in srgb, var(--border) 62%, var(--bg-sunken));
}
.attr-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, color-mix(in srgb, var(--pack-accent) 68%, #7cc6ab), var(--pack-accent));
  transition: width .22s var(--ease-standard, ease);
}
.attr-item.is-derived .attr-bar i { background: linear-gradient(90deg, color-mix(in srgb, var(--pack-accent) 44%, var(--accent-line)), color-mix(in srgb, var(--pack-accent) 82%, var(--accent-ink))); }

/* ── 日志 ─────────────────────────────────────────────────────────────── */
.log-panel { padding-bottom: 8px; }
.log-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 22px 12px;
  border: 1px dashed var(--border);
  border-radius: 11px;
  background: color-mix(in srgb, var(--bg-sunken) 42%, transparent);
  color: var(--fg-muted);
  text-align: center;
}
.log-empty svg { color: var(--accent-ink); opacity: .7; }
.log-empty p { margin: 0; font-size: var(--fs-xs); line-height: 1.6; }
.log-list { list-style: none; margin: 0; padding: 0; }
.log-entry {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 10px;
  padding: 10px 2px;
  border-top: 1px dashed var(--border);
}
.log-entry:first-child { border-top: 0; }
.log-turn {
  display: flex;
  flex-direction: column;
  gap: 1px;
  color: var(--fg-muted);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.5;
  white-space: nowrap;
}
.log-turn small { color: var(--fg-faint); font-size: 9px; }
.log-body { min-width: 0; }
.log-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.log-head strong { color: var(--fg); font-size: var(--fs-sm); font-weight: 650; }
.log-outcome {
  padding: 1px 7px;
  border-radius: var(--radius-full);
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.55;
}
.log-ended-tag {
  padding: 1px 7px;
  border-radius: var(--radius-full);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: 10px;
  font-weight: 650;
  line-height: 1.55;
}
.log-prose {
  margin: 4px 0 0;
  color: var(--fg-muted);
  font-family: var(--font-serif);
  font-size: var(--fs-sm);
  line-height: 1.75;
  overflow-wrap: anywhere;
}
.log-changes { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.log-change {
  padding: 1px 6px;
  border-radius: 5px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.6;
  white-space: nowrap;
}
.log-change.is-up { background: var(--ok-soft); color: var(--ok); }
.log-change.is-down { background: var(--danger-soft); color: var(--danger); }
.log-nochange { display: inline-block; margin-top: 5px; color: var(--fg-faint); font-size: 10px; }
.log-triggers { display: flex; flex-direction: column; gap: 3px; margin-top: 6px; }
.log-trigger {
  padding: 4px 7px;
  border: 1px solid color-mix(in srgb, var(--warn) 26%, var(--border));
  border-left: 2px solid var(--warn);
  border-radius: 6px;
  background: color-mix(in srgb, var(--warn-soft) 38%, var(--bg-elev));
  color: var(--fg-muted);
  font-size: 10px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.log-trigger b { color: var(--warn); font-weight: 650; }

/* ── 结局图鉴 ─────────────────────────────────────────────────────────── */
.endings-panel { padding: 0; overflow: hidden; }
.endings-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 15px;
  cursor: pointer;
  list-style: none;
  user-select: none;
}
.endings-summary::-webkit-details-marker { display: none; }
.endings-summary strong { display: block; color: var(--fg); font-size: var(--fs-sm); font-weight: 650; line-height: 1.45; }
.endings-summary .panel-kicker { display: block; margin-bottom: 1px; }
.endings-count { flex: none; color: var(--fg-faint); font-size: var(--fs-2xs); }
.endings-list {
  list-style: none;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0 15px 15px;
}
.endings-list li {
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--border-strong);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg) 55%, var(--bg-elev));
}
.endings-list li.tone-good { border-left-color: var(--ok); }
.endings-list li.tone-bad { border-left-color: var(--danger); }
.endings-list li.is-reached { border-color: var(--accent-line); background: var(--accent-soft); }
.ending-item-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ending-item-head strong { color: var(--fg); font-size: var(--fs-xs); font-weight: 650; }
.ending-tone { color: var(--fg-faint); font-size: 10px; white-space: nowrap; }
.endings-list p { margin: 3px 0 0; color: var(--fg-muted); font-size: var(--fs-2xs); line-height: 1.65; }

@media (max-width: 1080px) {
  .stage-layout {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas: "rail" "main";
  }
}
@media (max-width: 760px) {
  .stage-hero { flex-direction: column; align-items: stretch; gap: 14px; padding: 18px 16px 15px; }
  .hero-progress { width: 100%; }
  .stage-hero h1 { font-size: var(--fs-4xl); }
  .cp-grid { grid-template-columns: minmax(0, 1fr); }
  .topline-link { margin-left: 0; }
}
@media (max-width: 600px) {
  .hero-main { gap: 10px; }
  .hero-glyph { width: 44px; height: 44px; border-radius: 12px; font-size: 22px; }
  .stage-hero h1 { font-size: var(--fs-3xl); }
  .stage-panel { padding: 12px 11px; }
  .cp-card { padding: 11px 11px 10px; }
  .cp-card.style-cards .cp-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .cp-card.style-bars .cp-metrics { grid-template-columns: minmax(0, 1fr); }
  .attr-groups { grid-template-columns: minmax(0, 1fr); }
  .endings-list { grid-template-columns: minmax(0, 1fr); }
  .log-entry { grid-template-columns: 52px minmax(0, 1fr); gap: 7px; }
  .ending-actions { width: 100%; }
  .ending-actions .btn { flex: 1 1 auto; }
  .projection-text { max-height: 260px; }
}
</style>
