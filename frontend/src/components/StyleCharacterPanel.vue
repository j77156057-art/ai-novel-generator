<!--
  参考书分析附属面板：人物映射 + 人物档案可信度 + 深度画像（2026-12-31，Round62）。

  为什么单独一个组件：
  - 参考书分析卡里的状态行已经很长，映射/深画像各自有独立加载与错误状态；
  - 深度画像是后台 job（15–60 分钟），需要自己的轮询，不能绑死在工作台主轮询里。
-->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { api } from "@/api/client";
import type {
  CharacterDeepStatus,
  CharacterMapResponse,
  StyleEngineBook,
} from "@/api/types";
import { errorText } from "@/utils/errors";

const props = defineProps<{ projectId: number; books: StyleEngineBook[] }>();
/** 深度画像任务完成后，父组件用它刷新书级计数（style-engine/status）。 */
const emit = defineEmits<{ (e: "books-changed"): void }>();

// ---------------- 人物映射 ----------------
const map = ref<CharacterMapResponse | null>(null);
const mapLoading = ref(false);
const mapSaving = ref(false);
const mapErr = ref<string | null>(null);
const mapMsg = ref<string | null>(null);
/** 本地编辑态（项目角色 → 参考角色名；空串 = 不映射）。 */
const draft = ref<Record<string, string>>({});

const referenceNames = computed(() => {
  const names: string[] = [];
  for (const item of map.value?.reference_characters || []) {
    if (!names.includes(item.name)) names.push(item.name);
  }
  return names;
});

function bookTitle(novelId: number): string {
  const book = props.books.find((b) => b.novel_id === novelId);
  return book?.title || "参考书";
}

function referenceLabel(name: string): string {
  const hits = (map.value?.reference_characters || []).filter(
    (item) => item.name === name,
  );
  const ids = hits.map((hit) => bookTitle(hit.novel_id));
  return ids.length ? `${name}（${ids.join(" / ")}）` : name;
}

function setDraft(projectName: string, refName: string): void {
  const next = { ...draft.value };
  if (refName) next[projectName] = refName;
  else delete next[projectName];
  draft.value = next;
}

async function loadMap(): Promise<void> {
  mapLoading.value = true;
  try {
    map.value = await api.characterMap(props.projectId);
    draft.value = { ...map.value.mapping };
    mapErr.value = null;
  } catch (err) {
    map.value = null;
    mapErr.value = errorText(err);
  } finally {
    mapLoading.value = false;
  }
}

async function saveMap(): Promise<void> {
  if (mapSaving.value) return;
  mapSaving.value = true;
  mapErr.value = null;
  mapMsg.value = null;
  try {
    const saved = await api.saveCharacterMap(props.projectId, draft.value);
    if (map.value) map.value = { ...map.value, mapping: saved.mapping };
    draft.value = { ...saved.mapping };
    mapMsg.value = saved.mapping && Object.keys(saved.mapping).length
      ? `已保存 ${Object.keys(saved.mapping).length} 组人物映射；下次生成生效。`
      : "已清空人物映射（不同名角色不再注入声纹/人物档案）。";
  } catch (err) {
    mapErr.value = errorText(err);
  } finally {
    mapSaving.value = false;
  }
}

// ---------------- 深度画像 ----------------
const deep = ref<CharacterDeepStatus | null>(null);
const deepErr = ref<string | null>(null);
const deepMsg = ref<string | null>(null);
const deepStarting = ref(false);
const selected = ref<string[]>([]);
const maxGroups = ref(4);
const pollTimer = ref<number | null>(null);
/** 上一次看到的 job 状态；用于只在「运行中 → 终态」时触发一次刷新。 */
let lastJobStatus: string | null = null;

/** 深度画像只接受「该书声纹卡」角色，候选就取声纹卡名单。 */
const deepCandidates = computed(() => {
  const names: string[] = [];
  for (const book of props.books) {
    for (const name of book.voice_card_names || []) {
      if (!names.includes(name)) names.push(name);
    }
  }
  return names;
});

const estimate = computed(() => {
  const calls = selected.value.length * (Math.max(1, Number(maxGroups.value)) + 1);
  return {
    calls,
    tokens: calls * 15000,
    minutes: Math.round(calls * 1.2),
  };
});

function toggleCharacter(name: string): void {
  const next = selected.value.filter((item) => item !== name);
  if (!selected.value.includes(name) && next.length < 6) next.push(name);
  selected.value = next;
}

async function loadDeep(): Promise<void> {
  try {
    deep.value = await api.characterDeepStatus(props.projectId);
    deepErr.value = null;
    const jobStatus = deep.value.job ? String(deep.value.job.status || "") : null;
    // 只有「从运行中变为终态」才刷新书级计数；完成前不刷，避免每轮询都重新拉状态。
    if (lastJobStatus && isRunning(lastJobStatus) && !isRunning(jobStatus)) {
      emit("books-changed");
    }
    lastJobStatus = jobStatus;
    if (jobStatus && isRunning(jobStatus)) schedulePoll();
  } catch (err) {
    deepErr.value = errorText(err);
  }
}

function isRunning(status: string | undefined | null): boolean {
  return status === "pending" || status === "running";
}

function schedulePoll(): void {
  if (pollTimer.value !== null) return;
  pollTimer.value = window.setTimeout(async () => {
    pollTimer.value = null;
    await loadDeep();
  }, 4000);
}

async function startDeep(): Promise<void> {
  if (deepStarting.value || !selected.value.length) return;
  deepStarting.value = true;
  deepErr.value = null;
  deepMsg.value = null;
  try {
    const started = await api.startCharacterDeep(props.projectId, {
      characters: selected.value,
      max_groups: Number(maxGroups.value) || 4,
    });
    deepMsg.value = started.reused
      ? "已有深度画像任务在跑，已复用该任务（可在下方看进度）。"
      : `已启动深度画像：${started.characters.join("、")}，预计 ${estimate.value.calls} 次调用 / 约 ${estimate.value.minutes} 分钟。`;
    await loadDeep();
    schedulePoll();
  } catch (err) {
    deepErr.value = errorText(err);
  } finally {
    deepStarting.value = false;
  }
}

function stopPoll(): void {
  if (pollTimer.value !== null) {
    window.clearTimeout(pollTimer.value);
    pollTimer.value = null;
  }
}

onMounted(() => {
  void loadMap();
  void loadDeep();
});

watch(
  () => props.books,
  () => {
    if (!deepCandidates.value.length || selected.value.length) return;
    selected.value = deepCandidates.value.slice(0, 2);
  },
  { immediate: true },
);

watch(
  () => props.projectId,
  () => {
    stopPoll();
    void loadMap();
    void loadDeep();
  },
);

onUnmounted(stopPoll);
</script>

<template>
  <div class="char-panel">
    <!-- ============ 人物映射 ============ -->
    <div class="panel-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        人物映射<span class="hint">项目角色 ↔ 参考书角色</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm)">
        人物档案只在<strong>同名</strong>时注入；不同名时，映射后按参考角色的
        <strong>行为逻辑</strong>借写法（说话方式、会怎么做），
        但参考书人名不会进正文。声纹卡按打分自动配对，映射可强制指定。
      </p>

      <div v-if="mapLoading" class="faint">正在读取人物映射…</div>
      <div v-else-if="mapErr && !map" class="notice err">{{ mapErr }}</div>
      <template v-else-if="map">
        <div v-if="!map.project_characters.length" class="empty">
          剧情圣经里还没有人物；先建人物再来映射。
        </div>
        <div v-else-if="!referenceNames.length" class="empty">
          参考书还没有声纹卡/人物档案；等参考书分析完成后再来映射。
        </div>
        <template v-else>
          <div
            v-for="projectName in map.project_characters"
            :key="projectName"
            class="map-row"
          >
            <span class="map-name">{{ projectName }}</span>
            <span class="map-arrow">→</span>
            <select
              class="input"
              :value="draft[projectName] || ''"
              @change="setDraft(projectName, ($event.target as HTMLSelectElement).value)"
            >
              <option value="">不映射</option>
              <option v-for="name in referenceNames" :key="name" :value="name">
                {{ referenceLabel(name) }}
              </option>
            </select>
          </div>
          <div class="row" style="gap: 10px; align-items: center; margin-top: var(--gap-sm)">
            <button class="btn" :disabled="mapSaving" @click="saveMap">
              {{ mapSaving ? "保存中…" : "保存人物映射" }}
            </button>
            <span v-if="mapMsg" class="faint">{{ mapMsg }}</span>
          </div>
          <div v-if="mapErr" class="notice err">{{ mapErr }}</div>
        </template>
      </template>
    </div>

    <!-- ============ 人物档案可信度 ============ -->
    <div class="panel-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        人物档案可信度<span class="hint">lite / deep 与证据标注</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm)">
        档案按证据量分级：<strong>lite</strong> 是随分析自动建的快速档案；
        <strong>deep</strong> 是全量出场 map-reduce 的深度画像。
        提示词里，能定位到原文的字段不加标记，其余标「〔推断〕」或
        「〔推断·深度证据〕」——生成时会按这些标记约束，不会当成事实。
      </p>
      <p v-if="deep" class="faint" style="font-size: var(--fs-sm)">
        当前人物档案：lite {{ deep.profiles.lite }} 份 · deep {{ deep.profiles.deep }} 份
        <template v-if="books.length">
          ；参考书
          <template v-for="book in books" :key="book.novel_id">
            「{{ book.title }}」{{ book.character_profiles }} 份
            <template v-if="book.character_profiles_deep">
              （其中深度 {{ book.character_profiles_deep }} 份）
            </template>
          </template>
        </template>
      </p>
      <div v-if="deepErr && !deep" class="notice err">{{ deepErr }}</div>
    </div>

    <!-- ============ 深度画像 ============ -->
    <div class="panel-block">
      <div class="card-title" style="font-size: var(--fs-md)">
        人物深度画像<span class="hint">按需生成 · 会覆盖 lite 档案</span>
      </div>
      <p class="muted" style="font-size: var(--fs-sm)">
        深度画像把角色在全书的出场窗口分批送模型，抽「逐字引文 + 章号」后回原文核验，
        再归纳六字段（身份/说话/行为/底线/关系/经历）。成本按角色数 × (组数+1) 估，
        常用 2 角色 4 组约 10 次调用；组数越多覆盖越全、越慢。
      </p>

      <div v-if="!deepCandidates.length" class="empty">
        还没有可做深度画像的角色（要等参考书分析产出声纹卡）。
      </div>
      <template v-else>
        <div class="field">
          <label>选择角色（最多 6 人，可多选）</label>
          <div class="char-checks">
            <label v-for="name in deepCandidates" :key="name" class="char-check">
              <input
                type="checkbox"
                :checked="selected.includes(name)"
                @change="toggleCharacter(name)"
              />
              {{ name }}
            </label>
          </div>
        </div>
        <div class="row" style="gap: 12px; align-items: flex-end; flex-wrap: wrap">
          <div class="field" style="max-width: 160px">
            <label for="deep-groups">每组覆盖的章数</label>
            <input
              id="deep-groups"
              class="input"
              type="number"
              min="1"
              max="16"
              v-model.number="maxGroups"
            />
          </div>
          <span class="faint" style="font-size: var(--fs-sm)">
            预计 {{ estimate.calls }} 次调用 · 约 {{ estimate.minutes }} 分钟
            · 约 {{ Math.round(estimate.tokens / 1000) }}K tokens（粗估）
          </span>
          <button
            class="btn primary"
            :disabled="deepStarting || !selected.length"
            @click="startDeep"
          >
            {{ deepStarting ? "提交中…" : "生成深度画像" }}
          </button>
        </div>
        <div v-if="deepMsg" class="notice info">{{ deepMsg }}</div>
        <div v-if="deepErr" class="notice err">{{ deepErr }}</div>

        <div v-if="deep && deep.job" class="job-row">
          <span class="tag" :class="isRunning(deep.job.status) ? 'warn' : (deep.job.status === 'failed' ? 'err' : 'ok')">
            {{ deep.job.status }}
          </span>
          <span v-if="deep.job.stage" class="faint">{{ deep.job.stage }}</span>
          <span v-if="deep.job.progress_total" class="faint">
            {{ deep.job.progress_current }} / {{ deep.job.progress_total }}
          </span>
          <span v-if="deep.job.error" class="faint">{{ deep.job.error }}</span>
          <span v-if="isRunning(deep.job.status)" class="faint">（轮询中）</span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.char-panel {
  display: flex;
  flex-direction: column;
  gap: var(--gap);
  margin-top: var(--gap);
}
.panel-block {
  padding: var(--gap);
  border: 1px solid var(--border, #e5e7eb);
  border-radius: var(--radius, 10px);
}
.map-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.map-name {
  min-width: 90px;
  font-weight: 600;
}
.map-arrow {
  color: var(--muted, #6b7280);
}
.char-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 6px;
}
.char-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.job-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: var(--gap-sm);
}
</style>
