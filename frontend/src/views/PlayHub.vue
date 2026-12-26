<script setup lang="ts">
/**
 * 文游分区首页（B6 + upgrade3）。
 *
 * 三件事：**列出四款游戏**、**列出这个项目开过的每一局**、**给出继续 / 另开 / 封存**。
 * 真正的排演在 `TheatreView`（`/play/:sid` 读这一局的真实 performance）。
 *
 * 口径：
 * - 数据只来自 `GET /api/projects/{pid}/play/sessions`，前端不拼、不猜状态；
 * - `turn_count` 是后端按 `root_id` 聚合出的节点数 → 文案写「本局共 N 节点」；
 * - 从邀请链接带进来的 `actor / source / card` 原样带到 `/play/:sid`，别在跳转时丢；
 * - 封存局只读回看；继续按钮带明确的无障碍名称。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "@/api/client";
import type { PlayGenre, PlayGenreSpec, PlaySession } from "@/api/theatre";
import { errorText as textOf } from "@/utils/errors";
import { modeLabel, sessionModeTag, shortModeLabel } from "@/utils/playStage";
import ProjectNav from "@/components/ProjectNav.vue";

const route = useRoute();
const router = useRouter();
const pid = Number(route.params.id);

const sessions = ref<PlaySession[]>([]);
const genres = ref<PlayGenreSpec[]>([]);
const loading = ref(true);
const busy = ref("");
const loadError = ref("");
const actionNotice = ref("");

const INVITE_KEYS = ["actor", "source", "card"] as const;

const genreGlyph: Record<string, string> = {
  adventure: "✦",
  tabletop: "◈",
  simulation: "◒",
  theatre: "❖",
};

const activeSessions = computed(() => sessions.value.filter(s => s.status !== "sealed"));
const sealedSessions = computed(() => sessions.value.filter(s => s.status === "sealed"));
const inviteQuery = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {};
  for (const key of INVITE_KEYS) {
    const raw = route.query?.[key];
    const value = Array.isArray(raw) ? raw[0] : raw;
    if (typeof value === "string" && value) out[key] = value;
  }
  return out;
});

function labelOf(genre: string): string {
  return genres.value.find(g => g.genre === genre)?.label ?? genre;
}

function modeTagOf(session: PlaySession): string {
  return sessionModeTag(labelOf(session.genre), session.mode);
}

/** 携带邀入参数时用 `{path, query}` 跳转；没有参数时保持纯字符串（兼容既有调用与测试）。 */
function sessionTarget(sid: number): string | { path: string; query: Record<string, string> } {
  const path = `/projects/${pid}/play/${sid}`;
  const invite = inviteQuery.value;
  return Object.keys(invite).length ? { path, query: invite } : path;
}

function requestId(): string {
  return `play-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

async function load(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    const data = await api.playSessions(pid);
    sessions.value = data.sessions ?? [];
    genres.value = data.genres ?? [];
  } catch (err) {
    loadError.value = `读取失败：${textOf(err)}`;
  } finally {
    loading.value = false;
  }
}

async function openRound(genre: PlayGenre | string, mode?: string): Promise<void> {
  if (busy.value) return;
  busy.value = `open:${genre}:${mode || ""}`;
  actionNotice.value = "";
  try {
    const created = await api.createPlaySession(pid, {
      request_id: requestId(), genre, ...(mode ? { mode } : {}),
    });
    await router.push(sessionTarget(created.session.id));
  } catch (err) {
    actionNotice.value = `开局失败：${textOf(err)}`;
    await load();
  } finally {
    busy.value = "";
  }
}

async function resume(session: PlaySession): Promise<void> {
  actionNotice.value = "";
  await router.push(sessionTarget(session.id));
}

async function seal(session: PlaySession): Promise<void> {
  if (busy.value) return;
  busy.value = `seal:${session.id}`;
  actionNotice.value = "";
  try {
    const result = await api.sealPlaySession(pid, session.id);
    sessions.value = sessions.value.map(item =>
      item.id === result.session.id ? result.session : item);
  } catch (err) {
    actionNotice.value = `封存失败：${textOf(err)}`;
    await load();
  } finally {
    busy.value = "";
  }
}

onMounted(load);
</script>

<template>
  <div class="play-hub">
    <ProjectNav :project-id="pid" />
    <header class="ph-head">
      <div class="ph-title">
        <div class="ph-kicker"><span class="ph-kicker-line" aria-hidden="true"></span>文游分区 · 四款游戏</div>
        <h1>文游</h1>
        <p class="ph-lead">挑一款游戏开一局。每一局独立存档，节点随排演推进；封存之后仍可只读回看。</p>
      </div>
      <router-link class="link-btn ph-back" :to="`/projects/${pid}`">回到写作台</router-link>
    </header>

    <div v-if="loadError" class="notice err ph-notice" role="alert" data-testid="playhub-error">
      {{ loadError }}
      <button class="btn ghost ph-retry" type="button" @click="load">重试</button>
    </div>
    <p v-else-if="loading" class="ph-hint ph-loading" role="status">正在读取分区…</p>

    <template v-else>
      <div v-if="actionNotice" class="notice err ph-notice" role="alert" data-testid="playhub-action-error">
        {{ actionNotice }}
      </div>

      <!-- V1：分区首页可见 4 款游戏；每款都有开一局入口 -->
      <section class="ph-games" data-testid="play-games" aria-label="四款游戏">
        <article v-for="spec in genres" :key="spec.genre" class="ph-game" :data-genre="spec.genre">
          <div class="ph-game-top">
            <span class="ph-game-glyph" aria-hidden="true">{{ genreGlyph[spec.genre] || "✦" }}</span>
            <h2>{{ spec.label }}</h2>
          </div>
          <p class="ph-desc">{{ spec.description }}</p>
          <div class="ph-modes">
            <button
              v-for="mode in spec.modes"
              :key="mode"
              class="btn ghost ph-open"
              type="button"
              :disabled="!!busy"
              :aria-label="`开一局：${spec.label}${spec.modes.length > 1 ? ' · ' + modeLabel(mode) : ''}`"
              @click="openRound(spec.genre, mode)"
            >{{ spec.modes.length > 1 ? `开一局（${mode}）` : "开一局" }}</button>
          </div>
          <p v-if="spec.modes.length > 1" class="ph-mode-note">
            模式：{{ spec.modes.map(m => shortModeLabel(m)).join(" / ") }}
          </p>
        </article>
      </section>

      <section class="ph-sessions" data-testid="play-sessions" aria-label="本项目的局">
        <div class="ph-section-head">
          <h2>进行中的局 <span class="ph-count">{{ activeSessions.length }}</span></h2>
          <small>每局是一条独立排演分支</small>
        </div>
        <p v-if="!activeSessions.length" class="ph-hint ph-empty" role="status">
          还没有开局。挑一款游戏，点「开一局」建立本项目的第一个节点。
        </p>
        <ul v-else class="ph-list">
          <li v-for="session in activeSessions" :key="session.id" class="ph-session" :data-session-id="session.id">
            <div class="ph-session-main">
              <div class="ph-session-title">
                <strong>{{ session.title || labelOf(session.genre) }}</strong>
                <span class="tag">{{ modeTagOf(session) }}</span>
              </div>
              <span class="ph-meta">
                <span class="ph-node-count">本局共 {{ session.turn_count }} 节点</span>
                <span>{{ session.root_id ? "已开演" : "等待开场" }}</span>
                <span>{{ session.checkpoints.length }} 个存档点</span>
              </span>
            </div>
            <div class="ph-session-actions">
              <button
                class="btn ph-continue"
                type="button"
                :disabled="!!busy"
                :aria-label="`继续「${session.title || labelOf(session.genre)}」`"
                :title="`继续这一局：${session.title || labelOf(session.genre)}（本局共 ${session.turn_count} 节点）`"
                @click="resume(session)"
              >继续</button>
              <button class="btn ghost" type="button" :disabled="!!busy"
                      @click="openRound(session.genre, session.mode)">另开</button>
              <button class="btn ghost" type="button" :disabled="!!busy"
                      @click="seal(session)">封存</button>
            </div>
          </li>
        </ul>

        <template v-if="sealedSessions.length">
          <div class="ph-section-head ph-sealed-head">
            <h2 class="ph-sealed-title">已封存 <span class="ph-count">{{ sealedSessions.length }}</span></h2>
            <small>只读回看，仍可另开一局</small>
          </div>
          <ul class="ph-list">
            <li v-for="session in sealedSessions" :key="session.id" class="ph-session sealed" :data-session-id="session.id">
              <div class="ph-session-main">
                <div class="ph-session-title">
                  <strong>{{ session.title || labelOf(session.genre) }}</strong>
                  <span class="tag">{{ modeTagOf(session) }}</span>
                </div>
                <span class="ph-meta">
                  <span class="ph-node-count">本局共 {{ session.turn_count }} 节点</span>
                  <span>已封存 · 只读回看</span>
                  <span>{{ session.checkpoints.length }} 个存档点</span>
                </span>
              </div>
              <div class="ph-session-actions">
                <button class="btn ghost" type="button" :disabled="!!busy"
                        :aria-label="`回看已封存的「${session.title || labelOf(session.genre)}」`"
                        @click="resume(session)">回看</button>
                <button class="btn ghost" type="button" :disabled="!!busy"
                        @click="openRound(session.genre, session.mode)">另开一局</button>
              </div>
            </li>
          </ul>
        </template>
      </section>
    </template>
  </div>
</template>

<style scoped>
.play-hub {
  max-width: 1080px;
  margin: 0 auto;
  padding: 20px 24px 64px;
  overflow-wrap: anywhere;
}
.ph-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 22px;
}
.ph-kicker {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--accent-ink, var(--accent));
}
.ph-kicker-line {
  width: 22px;
  height: 1px;
  background: var(--accent);
}
.ph-title h1 {
  margin: 6px 0 4px;
  font-family: var(--font-serif, Georgia, "Songti SC", serif);
  font-size: clamp(26px, 4vw, 36px);
  letter-spacing: 0.04em;
}
.ph-lead {
  margin: 0;
  max-width: 52ch;
  color: var(--fg-muted, #667);
  font-size: 13px;
  line-height: 1.75;
}
.ph-title small {
  color: var(--fg-muted, #667);
}
.ph-back {
  flex: none;
  white-space: nowrap;
  min-height: 36px;
}
.ph-notice {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.ph-retry {
  margin-left: auto;
}
.ph-hint {
  color: var(--fg-muted, #667);
  font-size: 13px;
  line-height: 1.75;
}
.ph-loading {
  padding: 20px 0;
}
.ph-games {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 12px;
  margin: 18px 0 34px;
}
.ph-game {
  position: relative;
  border: 1px solid var(--border, #dde);
  border-radius: 14px;
  padding: 16px 16px 14px;
  background:
    radial-gradient(circle at 100% 0%, color-mix(in srgb, var(--accent-soft, #eef6f2) 80%, transparent), transparent 62%),
    var(--bg-elev, #fff);
  box-shadow: var(--shadow-sm, 0 1px 3px #0001);
  transition: transform var(--dur-2, 220ms) var(--ease-standard, ease),
    border-color var(--dur-2, 220ms) var(--ease-standard, ease),
    box-shadow var(--dur-2, 220ms) var(--ease-standard, ease);
  min-width: 0;
}
.ph-game:hover {
  transform: translateY(-2px);
  border-color: var(--accent-line, var(--accent));
  box-shadow: var(--shadow-md, 0 8px 22px #0002);
}
.ph-game-top {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ph-game-glyph {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  flex: none;
  border-radius: 9px;
  color: var(--accent-ink, var(--accent));
  background: var(--accent-soft, #eef6f2);
  font-family: var(--font-serif, Georgia, serif);
  font-size: 16px;
}
.ph-game h2 {
  margin: 0;
  font-family: var(--font-serif, Georgia, "Songti SC", serif);
  font-size: 18px;
  letter-spacing: 0.02em;
}
.ph-desc {
  color: var(--fg-muted, #667);
  font-size: 12.5px;
  line-height: 1.75;
  min-height: 3.4em;
  margin: 8px 0 12px;
}
.ph-modes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ph-open {
  min-height: 36px;
  font-size: 12px;
}
.ph-mode-note {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--fg-faint, var(--fg-muted));
}
.ph-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin: 22px 0 10px;
}
.ph-section-head h2 {
  margin: 0;
  font-family: var(--font-serif, Georgia, "Songti SC", serif);
  font-size: 17px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.ph-section-head small {
  color: var(--fg-faint, var(--fg-muted));
  font-size: 11px;
}
.ph-count {
  display: inline-grid;
  place-items: center;
  min-width: 22px;
  height: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--accent-soft, #eef6f2);
  color: var(--accent-ink, var(--accent));
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.ph-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}
.ph-session {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  border: 1px solid var(--border, #dde);
  border-radius: 12px;
  padding: 12px 14px;
  background: var(--bg-elev, #fff);
  min-width: 0;
}
.ph-session.sealed {
  opacity: 0.78;
  background: var(--bg-sunken, #f7f7f5);
}
.ph-session-main {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.ph-session-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  min-width: 0;
}
.ph-session-title strong {
  font-family: var(--font-serif, Georgia, "Songti SC", serif);
  font-size: 16px;
  overflow-wrap: anywhere;
}
.ph-session-title .tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--border, #dde);
  color: var(--fg-muted, #667);
  background: var(--bg-sunken, #f7f7f5);
  white-space: nowrap;
}
.ph-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  color: var(--fg-muted, #667);
  font-size: 12px;
  line-height: 1.6;
}
.ph-meta > span + span::before {
  content: "·";
  margin-right: 10px;
  color: var(--fg-faint, #99a);
}
.ph-node-count {
  color: var(--fg, #222);
  font-variant-numeric: tabular-nums;
}
.ph-session-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.ph-session-actions .btn {
  min-height: 36px;
  white-space: nowrap;
}
.ph-sealed-head {
  margin-top: 30px;
}
.ph-sealed-title {
  color: var(--fg-muted, #667);
}
.ph-open:focus-visible,
.ph-session-actions .btn:focus-visible,
.ph-back:focus-visible,
.ph-retry:focus-visible {
  outline: 2px solid var(--accent, #2d6962);
  outline-offset: 2px;
}

@media (max-width: 640px) {
  .play-hub {
    padding: 14px 14px 48px;
  }
  .ph-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
    margin-bottom: 16px;
  }
  .ph-games {
    grid-template-columns: 1fr;
    margin: 14px 0 26px;
  }
  .ph-desc {
    min-height: 0;
  }
  .ph-session {
    flex-direction: column;
    align-items: stretch;
  }
  .ph-session-actions {
    justify-content: flex-start;
  }
  .ph-session-actions .btn,
  .ph-open,
  .ph-back {
    min-height: 40px;
  }
  .ph-meta > span + span::before {
    display: none;
  }
  .ph-meta {
    gap: 2px 12px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .ph-game {
    transition: none;
  }
  .ph-game:hover {
    transform: none;
  }
}
</style>
