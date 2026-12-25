<script setup lang="ts">
/**
 * 文游分区首页（B6）。
 *
 * ## 为什么要有它
 *
 * 文游此前只有一条入口：点「进入文游」直接掉进一场已经开演的戏。作者既看不到
 * 「这里其实有四款游戏」，也没法把同一款游戏的第二局另开一档——所有回合混在
 * 一条历史里。
 *
 * 这里只做三件事：**列出四款游戏**、**列出这个项目开过的每一局**、**给出继续 /
 * 另开 / 封存**。真正的排演仍在 `TheatreView`（它的路由与 5 模式下拉一行未改）。
 *
 * ## 口径
 *
 * - 数据只来自 `GET /api/projects/{pid}/play/sessions`，前端不拼、不猜状态；
 * - 每局的状态是**后端**按 `root_id` 聚合出来的 `turn_count` / `last_turn_id`，
 *   前端不自己数回合；
 * - 「开一局」先建 session，再跳到 `/play/:sid` 让作者在既有开场流程里选角
 *   （`POST /theatre` 绝不自动建 session，见 ARCH U1）。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "@/api/client";
import type { PlayGenre, PlayGenreSpec, PlaySession } from "@/api/theatre";
import { errorText as textOf } from "@/utils/errors";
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

const activeSessions = computed(() => sessions.value.filter(s => s.status !== "sealed"));
const sealedSessions = computed(() => sessions.value.filter(s => s.status === "sealed"));

function labelOf(genre: string): string {
  return genres.value.find(g => g.genre === genre)?.label ?? genre;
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
  busy.value = genre;
  actionNotice.value = "";
  try {
    const created = await api.createPlaySession(pid, {
      request_id: requestId(), genre, ...(mode ? { mode } : {}),
    });
    await router.push(`/projects/${pid}/play/${created.session.id}`);
  } catch (err) {
    actionNotice.value = `开局失败：${textOf(err)}`;
    await load();
  } finally {
    busy.value = "";
  }
}

async function resume(session: PlaySession): Promise<void> {
  await router.push(`/projects/${pid}/play/${session.id}`);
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
        <h1>文游</h1>
        <small>四款游戏 · 每一局独立存档</small>
      </div>
      <router-link class="link-btn" :to="`/projects/${pid}`">回到写作台</router-link>
    </header>

    <div v-if="loadError" class="notice err">{{ loadError }}</div>
    <p v-else-if="loading" class="ph-hint">正在读取分区…</p>

    <template v-else>
      <div v-if="actionNotice" class="notice err">{{ actionNotice }}</div>

      <!-- V1：分区首页可见 4 款游戏 -->
      <section class="ph-games" data-testid="play-games">
        <article v-for="spec in genres" :key="spec.genre" class="ph-game">
          <h2>{{ spec.label }}</h2>
          <p class="ph-desc">{{ spec.description }}</p>
          <div class="ph-modes">
            <button
              v-for="mode in spec.modes"
              :key="mode"
              class="btn ghost"
              type="button"
              :disabled="!!busy"
              @click="openRound(spec.genre, mode)"
            >{{ spec.modes.length > 1 ? `开一局（${mode}）` : "开一局" }}</button>
          </div>
        </article>
      </section>

      <section class="ph-sessions" data-testid="play-sessions">
        <h2>进行中的局（{{ activeSessions.length }}）</h2>
        <p v-if="!activeSessions.length" class="ph-hint">还没有开局。挑一款游戏点「开一局」。</p>
        <ul>
          <li v-for="session in activeSessions" :key="session.id" class="ph-session">
            <div class="ph-session-main">
              <strong>{{ session.title || labelOf(session.genre) }}</strong>
              <span class="tag">{{ labelOf(session.genre) }} · {{ session.mode }}</span>
              <span class="ph-meta">
                {{ session.turn_count }} 回合 ·
                {{ session.root_id ? "已开演" : "等待开场" }} ·
                {{ session.checkpoints.length }} 个存档点
              </span>
            </div>
            <div class="ph-session-actions">
              <button class="btn" type="button" :disabled="!!busy"
                      @click="resume(session)">继续</button>
              <button class="btn ghost" type="button" :disabled="!!busy"
                      @click="openRound(session.genre, session.mode)">另开</button>
              <button class="btn ghost" type="button" :disabled="!!busy"
                      @click="seal(session)">封存</button>
            </div>
          </li>
        </ul>

        <template v-if="sealedSessions.length">
          <h2 class="ph-sealed-title">已封存（{{ sealedSessions.length }}）</h2>
          <ul>
            <li v-for="session in sealedSessions" :key="session.id" class="ph-session sealed">
              <div class="ph-session-main">
                <strong>{{ session.title || labelOf(session.genre) }}</strong>
                <span class="tag">{{ labelOf(session.genre) }} · {{ session.mode }}</span>
                <span class="ph-meta">{{ session.turn_count }} 回合 · 已封存</span>
              </div>
              <div class="ph-session-actions">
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
.play-hub { max-width: 1080px; margin: 0 auto; padding: 20px 24px 64px; }
.ph-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; }
.ph-title h1 { margin: 0; font-size: 24px; }
.ph-title small { color: var(--muted, #667); }
.ph-hint { color: var(--muted, #667); }
.ph-games { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 18px 0 28px; }
.ph-game { border: 1px solid var(--line, #dde); border-radius: 10px; padding: 14px 16px; }
.ph-game h2 { margin: 0 0 6px; font-size: 16px; }
.ph-desc { color: var(--muted, #667); font-size: 13px; min-height: 3em; margin: 0 0 10px; }
.ph-modes { display: flex; flex-wrap: wrap; gap: 8px; }
.ph-sessions h2 { font-size: 15px; margin: 18px 0 8px; }
.ph-sessions ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.ph-session { display: flex; justify-content: space-between; align-items: center; gap: 12px;
  border: 1px solid var(--line, #dde); border-radius: 10px; padding: 10px 14px; }
.ph-session.sealed { opacity: 0.7; }
.ph-session-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
.ph-meta { color: var(--muted, #667); font-size: 12px; }
.ph-session-actions { display: flex; gap: 6px; flex-shrink: 0; }
.ph-sealed-title { color: var(--muted, #667); }
</style>
