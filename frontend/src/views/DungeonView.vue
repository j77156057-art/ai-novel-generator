<script setup lang="ts">
defineOptions({ name: "DungeonView" });
/**
 * 副本编辑页（/projects/:id/dungeons）。
 *
 * 副本是无限流 / 规则怪谈这类结构题材的骨架，存在 `plot_bible["dungeons"]`
 * （数组，零迁移）。此前只能手写剧情圣经 JSON，这里给一个结构化编辑器。
 *
 * 三条纪律：
 * 1. **章节区间是硬约束**：排纲与写正文都按 `chapter_from`–`chapter_to` 筛副本，
 *    区间重叠会同时注入两个副本，所以保存前就地提示重叠。
 * 2. **规则按行编辑**：后端归一成「；」连接的字符串，这里按行拆/拼，作者不用
 *    记分隔符。
 * 3. **保存是显式动作**：编辑只改本地草稿，点「保存副本表」才落库。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { api } from "@/api/client";
import { errorText as textOf } from "@/utils/errors";
import ProjectNav from "@/components/ProjectNav.vue";
import type { DungeonUnit, ProjectOut } from "@/api/types";

const route = useRoute();
const projectId = computed(() => Number(route.params.id));

const project = ref<ProjectOut | null>(null);
const loading = ref(true);
const loadError = ref("");
const flash = ref("");

/** 编辑中的副本草稿：`rules` 用字符串（按行编辑），保存时再拼。 */
interface Draft {
  seq: number;
  title: string;
  background: string;
  entry: string;
  rules: string;
  routes: string;
  settle: string;
  cost: string;
  chapter_from: string;
  chapter_to: string;
}

const drafts = ref<Draft[]>([]);
const saving = ref(false);
const saveError = ref("");
const saveNote = ref("");

/** 后端归一后的 `rules` 是「；」连接的字符串，拆回多行给作者编辑。 */
function rulesToLines(value: string | undefined): string {
  return String(value || "")
    .split(/[；;]/)
    .map((s) => s.trim())
    .filter(Boolean)
    .join("\n");
}

function toDraft(item: DungeonUnit, index: number): Draft {
  return {
    seq: typeof item.seq === "number" && item.seq > 0 ? item.seq : index + 1,
    title: item.title ?? "",
    background: item.background ?? "",
    entry: item.entry ?? "",
    rules: rulesToLines(item.rules),
    routes: item.routes ?? "",
    settle: item.settle ?? "",
    cost: item.cost ?? "",
    chapter_from:
      typeof item.chapter_from === "number" ? String(item.chapter_from) : "",
    chapter_to: typeof item.chapter_to === "number" ? String(item.chapter_to) : "",
  };
}

function toPayload(draft: Draft): DungeonUnit {
  const from = Number.parseInt(draft.chapter_from, 10);
  const to = Number.parseInt(draft.chapter_to, 10);
  const payload: DungeonUnit = {
    seq: draft.seq,
    title: draft.title.trim(),
    background: draft.background.trim(),
    entry: draft.entry.trim(),
    rules: draft.rules
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean)
      .join("；"),
    routes: draft.routes.trim(),
    settle: draft.settle.trim(),
    cost: draft.cost.trim(),
  };
  if (Number.isFinite(from) && from > 0) payload.chapter_from = from;
  if (Number.isFinite(to) && to > 0) payload.chapter_to = to;
  return payload;
}

/** 章节区间重叠：两个副本同时覆盖同一章时，排纲会同时注入两份规则。 */
const overlaps = computed(() => {
  const spans = drafts.value
    .map((d) => ({
      title: d.title.trim() || `副本 ${d.seq}`,
      from: Number.parseInt(d.chapter_from, 10),
      to: Number.parseInt(d.chapter_to, 10),
    }))
    .filter((s) => Number.isFinite(s.from) && Number.isFinite(s.to) && s.from <= s.to);
  const out: string[] = [];
  for (let i = 0; i < spans.length; i += 1) {
    for (let j = i + 1; j < spans.length; j += 1) {
      const a = spans[i];
      const b = spans[j];
      if (a.from <= b.to && b.from <= a.to) {
        out.push(`「${a.title}」与「${b.title}」的章节区间重叠`);
      }
    }
  }
  return out;
});

/** 区间不完整（只填了一头）的副本：排纲时无法判断覆盖范围。 */
const incompleteSpans = computed(() =>
  drafts.value
    .filter((d) => {
      const hasFrom = d.chapter_from.trim() !== "";
      const hasTo = d.chapter_to.trim() !== "";
      return hasFrom !== hasTo;
    })
    .map((d) => d.title.trim() || `副本 ${d.seq}`),
);

async function load(): Promise<void> {
  loading.value = true;
  loadError.value = "";
  try {
    const [proj, state] = await Promise.all([
      api.getProject(projectId.value),
      api.getDungeons(projectId.value),
    ]);
    project.value = proj;
    drafts.value = (state.dungeons ?? []).map(toDraft);
  } catch (err) {
    loadError.value = `加载失败：${textOf(err)}`;
  } finally {
    loading.value = false;
  }
}

function addDraft(): void {
  const nextSeq = drafts.value.reduce((m, d) => Math.max(m, d.seq), 0) + 1;
  drafts.value.push({
    seq: nextSeq,
    title: "",
    background: "",
    entry: "",
    rules: "",
    routes: "",
    settle: "",
    cost: "",
    chapter_from: "",
    chapter_to: "",
  });
}

function removeDraft(index: number): void {
  drafts.value.splice(index, 1);
}

function moveDraft(index: number, delta: number): void {
  const target = index + delta;
  if (target < 0 || target >= drafts.value.length) return;
  const list = drafts.value;
  [list[index], list[target]] = [list[target], list[index]];
  // seq 跟着顺序重排：副本顺序就是阅读顺序。
  list.forEach((d, i) => {
    d.seq = i + 1;
  });
}

async function save(): Promise<void> {
  saving.value = true;
  saveError.value = "";
  saveNote.value = "";
  try {
    const payload = drafts.value.map(toPayload);
    const res = await api.saveDungeons(projectId.value, payload);
    drafts.value = (res.dungeons ?? []).map(toDraft);
    saveNote.value = `已保存 ${drafts.value.length} 个副本。排纲与写正文会按章节区间注入。`;
    flash.value = saveNote.value;
  } catch (err) {
    saveError.value = `保存失败：${textOf(err)}`;
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <section class="dungeon-page">
    <ProjectNav :project-id="projectId" />
    <header class="page-head">
      <div>
        <p class="faint kicker">写作素材</p>
        <h1>副本结构</h1>
        <p class="faint">
          无限流 / 规则怪谈这类题材的骨架：每个副本是一个独立闭环，按章节区间
          注入排纲与正文。没有副本的题材可以不用这一页。
        </p>
      </div>
      <router-link class="btn" :to="`/projects/${projectId}`">返回工作台</router-link>
    </header>

    <div v-if="flash" class="notice ok">
      {{ flash }}
      <button class="link-btn" type="button" @click="flash = ''">关闭</button>
    </div>

    <div v-if="loading" class="card faint">加载副本表…</div>
    <div v-else-if="loadError" class="notice err" role="alert">
      {{ loadError }}
      <button class="link-btn" type="button" @click="load">重试</button>
    </div>

    <template v-else>
      <div class="card">
        <div class="list-head">
          <h2>副本表</h2>
          <span class="faint">{{ drafts.length }} 个</span>
        </div>
        <p class="faint hint">
          章节区间决定这个副本覆盖哪几章：排纲与写正文只注入覆盖本章的副本。
          区间重叠会让两个副本同时生效，保存前请先消除。
        </p>

        <div v-if="overlaps.length" class="notice warn">
          <b>章节区间重叠：</b>
          <ul class="warn-list">
            <li v-for="o in overlaps" :key="o">{{ o }}</li>
          </ul>
        </div>
        <div v-if="incompleteSpans.length" class="notice warn">
          这些副本只填了区间的一头，排纲无法判断覆盖范围：
          {{ incompleteSpans.join("、") }}
        </div>

        <div v-if="!drafts.length" class="empty">
          还没有副本。点下方「新增副本」开始，或先在剧情圣经里让 AI 生成。
        </div>

        <div v-for="(d, i) in drafts" :key="`d-${i}`" class="dungeon">
          <div class="dungeon-head">
            <b class="seq">副本 {{ d.seq }}</b>
            <input
              v-model="d.title"
              class="input title-input"
              placeholder="副本名（如：一楼·红伞案）"
            />
            <div class="span">
              <label class="field">
                <span>起始章</span>
                <input v-model="d.chapter_from" class="input num" inputmode="numeric" placeholder="1" />
              </label>
              <label class="field">
                <span>结束章</span>
                <input v-model="d.chapter_to" class="input num" inputmode="numeric" placeholder="6" />
              </label>
            </div>
            <div class="row-btns">
              <button class="link-btn" type="button" :disabled="i === 0" @click="moveDraft(i, -1)">上移</button>
              <button
                class="link-btn"
                type="button"
                :disabled="i === drafts.length - 1"
                @click="moveDraft(i, 1)"
              >下移</button>
              <button class="link-btn danger" type="button" @click="removeDraft(i)">删除</button>
            </div>
          </div>

          <div class="grid2">
            <label class="field">
              <span>背景故事</span>
              <textarea
                v-model="d.background"
                class="input"
                rows="2"
                placeholder="这个地方原来做什么、为什么变成现在这样"
              />
            </label>
            <label class="field">
              <span>准入条件</span>
              <textarea
                v-model="d.entry"
                class="input"
                rows="2"
                placeholder="玩家怎么进来、进来时知道多少"
              />
            </label>
            <label class="field">
              <span>现场规则（每行一条）</span>
              <textarea
                v-model="d.rules"
                class="input"
                rows="3"
                placeholder="零点后只留在有光区域&#10;无牌车到杆前不抬杆"
              />
            </label>
            <label class="field">
              <span>通路与死路</span>
              <textarea
                v-model="d.routes"
                class="input"
                rows="3"
                placeholder="哪条路能走通、哪条是陷阱"
              />
            </label>
            <label class="field">
              <span>结算条件</span>
              <textarea
                v-model="d.settle"
                class="input"
                rows="2"
                placeholder="什么算通关、什么算失败"
              />
            </label>
            <label class="field">
              <span>代价继承</span>
              <textarea
                v-model="d.cost"
                class="input"
                rows="2"
                placeholder="通关后哪些东西会带到下一个副本"
              />
            </label>
          </div>
        </div>

        <div class="actions">
          <button class="btn" type="button" @click="addDraft">新增副本</button>
          <button class="btn primary" type="button" :disabled="saving" @click="save">
            {{ saving ? "保存中…" : "保存副本表" }}
          </button>
        </div>
        <div v-if="saveError" class="notice err">{{ saveError }}</div>
        <div v-if="saveNote" class="notice info">{{ saveNote }}</div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.dungeon-page { display: flex; flex-direction: column; gap: var(--gap); }
.page-head {
  display: flex; align-items: flex-start; justify-content: space-between;
  gap: var(--gap); flex-wrap: wrap;
}
.page-head h1 { margin: 2px 0 4px; font-family: var(--font-display); font-size: var(--fs-xl); }
.kicker { margin: 0; font-size: var(--fs-2xs); letter-spacing: 0.08em; }
.list-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.list-head h2 { margin: 0; }
.hint { margin: 0 0 10px; font-size: var(--fs-2xs); }
.empty { padding: 12px 0; color: var(--fg-faint); font-size: var(--fs-sm); }
.warn-list { margin: 4px 0 0; padding-left: 20px; font-size: var(--fs-xs); }
.dungeon { padding: 12px 0; border-top: 1px solid var(--border); }
.dungeon:first-of-type { border-top: 0; }
.dungeon-head { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.seq { flex: none; font-size: var(--fs-sm); color: var(--fg-muted); }
.title-input { flex: 1; min-width: 180px; }
.span { display: flex; gap: 8px; }
.field { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); }
.num { width: 72px; }
.row-btns { display: flex; gap: 8px; }
.link-btn.danger { color: var(--danger); }
.grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--gap); }
.actions { display: flex; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
@media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } }
</style>
