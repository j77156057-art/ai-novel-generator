<script setup lang="ts">
/**
 * 流派方法包（/projects/:id/genre-packs）。
 *
 * 内置方法包只覆盖少数流派。这里让作者输入一个没有的流派（如「种田流」），
 * 由 agent 联网研究后生成草稿，人工确认再启用；启用后该流派自动参与
 * 构思 / 排纲 / 写正文。
 *
 * 三条纪律：
 * 1. **研究只出草稿**：不点「启用」就不落库、不进提示词。
 * 2. **来源可见**：草稿里列出检索到的网页，方便复核。
 * 3. **内置包只读**：这里只管理自定义包，内置包不提供删除。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { api } from "@/api/client";
import { errorText as textOf } from "@/utils/errors";
import ProjectNav from "@/components/ProjectNav.vue";
import type { GenreMethodPack, GenrePackMergeExplain } from "@/api/types";

defineOptions({ name: "GenrePacksView" });

const route = useRoute();
const projectId = computed(() => Number(route.params.id));

const packs = ref<GenreMethodPack[]>([]);
const loading = ref(true);
const loadError = ref("");
const flash = ref("");

const genre = ref("");
const researching = ref(false);
const researchError = ref("");
const draft = ref<GenreMethodPack | null>(null);
const warnings = ref<string[]>([]);
const saving = ref(false);

const sectionNames = computed(() =>
  draft.value ? Object.keys(draft.value.sections || {}) : [],
);

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    const res = await api.listGenrePacks();
    packs.value = res.packs;
  } catch (err) {
    loadError.value = textOf(err);
  } finally {
    loading.value = false;
  }
}

async function research() {
  const name = genre.value.trim();
  if (!name || researching.value) return;
  researching.value = true;
  researchError.value = "";
  draft.value = null;
  warnings.value = [];
  try {
    const res = await api.researchGenrePack(name);
    if (!res.ok || !res.pack) {
      researchError.value = res.error || "研究失败";
      warnings.value = res.warnings || [];
      return;
    }
    draft.value = res.pack;
    warnings.value = res.warnings || [];
  } catch (err) {
    researchError.value = textOf(err);
  } finally {
    researching.value = false;
  }
}

async function enableDraft() {
  if (!draft.value || saving.value) return;
  saving.value = true;
  researchError.value = "";
  try {
    await api.saveGenrePack(draft.value, "active");
    flash.value = `已启用「${draft.value.title}」方法包`;
    draft.value = null;
    genre.value = "";
    await load();
  } catch (err) {
    researchError.value = textOf(err);
  } finally {
    saving.value = false;
  }
}

async function toggle(pack: GenreMethodPack) {
  if (!pack.status) return;
  const next = pack.status === "active" ? "disabled" : "active";
  try {
    await api.setGenrePackStatus(pack.id, next);
    await load();
  } catch (err) {
    flash.value = textOf(err);
  }
}

async function remove(pack: GenreMethodPack) {
  try {
    await api.deleteGenrePack(pack.id);
    flash.value = `已删除「${pack.title}」`;
    await load();
  } catch (err) {
    flash.value = textOf(err);
  }
}

// ------------------------------------------------------------------
// 合并诊断：这一刻到底用了哪些包、哪些小节被谁盖掉
// ------------------------------------------------------------------
//
// 合并规则是「同名小节只取得分更高那个包的版本」。规则本身没错，但被丢弃
// 的那份此前完全不可见——作者会以为自己的包没生效。这里只读复述一遍判定。

const explainGenre = ref("");
const explainMoment = ref("draft");
const explainBusy = ref(false);
const explainError = ref("");
const explain = ref<GenrePackMergeExplain | null>(null);

const MOMENTS: { value: string; label: string }[] = [
  { value: "concept", label: "构思" },
  { value: "outline", label: "排纲" },
  { value: "draft", label: "写正文" },
  { value: "review", label: "审稿" },
  { value: "revise", label: "大修" },
];

async function runExplain() {
  const name = explainGenre.value.trim();
  if (!name || explainBusy.value) return;
  explainBusy.value = true;
  explainError.value = "";
  explain.value = null;
  try {
    explain.value = await api.explainGenrePacks(name, explainMoment.value);
  } catch (err) {
    explainError.value = textOf(err);
  } finally {
    explainBusy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <ProjectNav :project-id="projectId" />

  <header class="page-head">
    <div class="eyebrow">02 · 项目</div>
    <h1>流派方法包</h1>
    <p>
      内置方法包只覆盖少数流派。输入一个没有的流派，让 AI 联网研究后生成草稿，
      确认启用后，该流派会自动参与构思、排纲与写正文。
    </p>
  </header>

  <p v-if="flash" class="flash">{{ flash }}</p>
  <p v-if="loadError" class="error">{{ loadError }}</p>

  <section class="card">
    <h2>研究一个新流派</h2>
    <div class="row">
      <input
        v-model="genre"
        class="input"
        placeholder="例如：种田流、赛博朋克、克苏鲁"
        :disabled="researching"
        @keyup.enter="research"
      />
      <button class="btn" :disabled="researching || !genre.trim()" @click="research">
        {{ researching ? "研究中…" : "让 AI 研究" }}
      </button>
    </div>
    <p class="muted">
      研究只生成草稿，不会自动启用。优先用「模型设置 → 联网搜索」里配置的渠道；
      没配置时自动回退到内置免费源（百度 / DuckDuckGo / Bing）。
    </p>
    <p v-if="researchError" class="error">{{ researchError }}</p>
    <ul v-if="warnings.length" class="warn-list">
      <li v-for="(w, i) in warnings" :key="i">{{ w }}</li>
    </ul>

    <div v-if="draft" class="draft">
      <h3>草稿：{{ draft.title }}</h3>
      <p class="muted">
        命中关键词：{{ draft.match.join("、") || "—" }}
        <span v-if="draft.families.length"> · 题材族：{{ draft.families.join("、") }}</span>
      </p>
      <p class="muted">小节：{{ sectionNames.join("、") }}</p>
      <details v-for="name in sectionNames" :key="name" class="section">
        <summary>{{ name }}</summary>
        <p>{{ draft.sections[name] }}</p>
      </details>
      <p v-if="draft.source_urls.length" class="muted">
        来源：
        <a
          v-for="(url, i) in draft.source_urls"
          :key="url"
          :href="url"
          target="_blank"
          rel="noopener noreferrer"
        >[{{ i + 1 }}]</a>
      </p>
      <p v-else class="muted">没有检索到可引用的网页来源，请人工复核内容。</p>
      <button class="btn" :disabled="saving" @click="enableDraft">
        {{ saving ? "保存中…" : "确认启用" }}
      </button>
    </div>
  </section>

  <section class="card">
    <h2>已启用的自定义方法包</h2>
    <p v-if="loading" class="muted">加载中…</p>
    <p v-else-if="!packs.length" class="muted">还没有自定义方法包。</p>
    <ul v-else class="pack-list">
      <li v-for="pack in packs" :key="pack.id" class="pack-item">
        <div>
          <strong>{{ pack.title }}</strong>
          <span class="badge" :class="pack.status">{{ pack.status }}</span>
          <p class="muted">
            关键词：{{ pack.match.join("、") || "—" }} ·
            小节 {{ Object.keys(pack.sections || {}).length }} 个
          </p>
        </div>
        <div class="actions">
          <button class="btn ghost" @click="toggle(pack)">
            {{ pack.status === "active" ? "停用" : "启用" }}
          </button>
          <button class="btn danger" @click="remove(pack)">删除</button>
        </div>
      </li>
    </ul>
  </section>

  <section class="card">
    <h2>合并诊断</h2>
    <p class="muted">
      多个包同时命中时，同名小节只取得分更高那个包的版本。这里告诉你
      某个流派在某一刻到底用了哪些包、哪些小节被谁盖掉了。
    </p>
    <div class="row">
      <input
        v-model="explainGenre"
        class="input"
        placeholder="流派名，例如：规则怪谈"
        :disabled="explainBusy"
        @keyup.enter="runExplain"
      />
      <select v-model="explainMoment" class="input select" :disabled="explainBusy">
        <option v-for="m in MOMENTS" :key="m.value" :value="m.value">{{ m.label }}</option>
      </select>
      <button class="btn" :disabled="explainBusy || !explainGenre.trim()" @click="runExplain">
        {{ explainBusy ? "查询中…" : "查看" }}
      </button>
    </div>
    <p v-if="explainError" class="error">{{ explainError }}</p>

    <div v-if="explain" class="explain">
      <p v-if="explain.fallback" class="muted">
        没有专属包命中，本次走的是通用兜底包。
      </p>
      <p v-else-if="!explain.packs.length" class="muted">
        这一刻没有任何包命中（题材为空时不兜底）。
      </p>
      <ul v-else class="pack-list">
        <li v-for="p in explain.packs" :key="p.id" class="pack-item">
          <div>
            <strong>{{ p.title }}</strong>
            <span v-if="p.custom" class="badge active">自定义</span>
            <p class="muted">
              生效小节：{{ p.used.join("、") || "—" }}
            </p>
            <p v-if="p.dropped.length" class="muted dropped">
              被前面同名小节盖掉：{{ p.dropped.join("、") }}
            </p>
          </div>
        </li>
      </ul>
      <p v-if="Object.keys(explain.conflicts).length" class="muted">
        冲突明细：
        <span v-for="(winners, name) in explain.conflicts" :key="name" class="conflict">
          「{{ name }}」被 {{ winners.join("、") }} 占用
        </span>
      </p>
      <p v-if="explain.truncated" class="muted">
        超出 {{ explain.budget }} 字预算，后面的小节已省略。
      </p>
    </div>
  </section>
</template>

<style scoped>
.row {
  display: flex;
  gap: 8px;
  align-items: center;
}
.input {
  flex: 1;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--border, #d8d8d8);
  border-radius: 6px;
}
.draft {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px dashed var(--border, #d8d8d8);
}
.section {
  margin: 6px 0;
}
.section p {
  white-space: pre-wrap;
  margin: 6px 0 0;
}
.warn-list {
  margin: 8px 0;
  padding-left: 18px;
  color: #a15c00;
}
.pack-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.pack-item {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--border, #eee);
}
.actions {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}
.select {
  flex: 0 0 auto;
  width: auto;
}
.explain {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--border, #d8d8d8);
}
.dropped {
  color: #a15c00;
}
.conflict {
  display: inline-block;
  margin-right: 8px;
}
.badge {
  margin-left: 8px;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
  background: #eee;
}
.badge.active {
  background: #e3f5e8;
  color: #1a7f37;
}
.badge.disabled {
  background: #f3f3f3;
  color: #888;
}
.badge.draft {
  background: #fff4e0;
  color: #a15c00;
}
.flash {
  color: #1a7f37;
}
.error {
  color: #c62828;
}
</style>
