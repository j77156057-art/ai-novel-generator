<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api } from "@/api/client";
import { errorText as textOf } from "@/utils/errors";
import type {
  DraftContext,
  DraftIssue,
  DraftLiveCheck,
  DraftReview,
} from "@/api/types";

/**
 * 作者草稿编辑器。
 *
 * 数据流：
 * - 输入 → debounce 自动保存（1.5s）+ 实时检查（800ms，零 LLM）；
 * - 「AI 补全」→ 独立 SSE，在光标处显示幽灵文本；Tab 采纳、Esc 关闭；
 * - 提交 → 写正文 + 摘要 + 段契约，后台跑联合校验，前端轮询报告。
 *
 * 幽灵文本用「透明 textarea + 同字体镜像层」实现：textarea 不能给子串加样式，
 * 镜像层负责占位与 ghost 后缀；两层的字体/行高/内边距必须逐字一致。
 */
const props = defineProps<{
  projectId: number;
  segmentNo: number;
}>();

const emit = defineEmits<{
  (e: "updated", payload: { segment_no: number }): void;
}>();

const context = ref<DraftContext | null>(null);
/** 写第几段：默认跟随写作面板当前段；可在头部直接改成「下一段」。 */
const segmentNo = ref<number>(props.segmentNo);
const text = ref("");
const revision = ref(0);
const saveState = ref<"idle" | "saving" | "saved" | "conflict" | "error">("idle");
const saveError = ref("");
const issues = ref<DraftIssue[]>([]);
const beat = ref("");
const missing = ref<string[]>([]);
const liveNote = ref("");
const mode = ref<"distill" | "user" | "ai">("distill");
/** 单次补全的字数上限：默认 60 字（约 1–2 行），可调小，防止一次烧太多 token。 */
const ghostLimit = ref(60);
const GHOST_LIMIT_OPTIONS = [30, 60, 120];
const profileUsed = ref<Record<string, unknown> | null>(null);
const ghost = ref("");
const ghostLoading = ref(false);
/**
 * 自动补全：停笔一会儿就在光标处自动给行内补全。
 *
 * 默认开——用户手写时最需要的是「这句话怎么接下去」，每次都要手动点按钮等于没有。
 * 但它是**按次计费**的模型调用，所以有三道闸：停笔 1.2s 才触发、已有建议时
 * 不重复请求、采纳后必须再敲一次键才会再要（避免连续自动生成烧 token）。
 */
const autoGhost = ref(true);
const AUTO_GHOST_IDLE_MS = 1200;
const submitting = ref(false);
const review = ref<DraftReview | null>(null);
const loading = ref(true);
const error = ref("");

const mirrorRef = ref<HTMLElement | null>(null);
const inputRef = ref<HTMLTextAreaElement | null>(null);
const ghostRef = ref<HTMLElement | null>(null);
/**
 * 幽灵文本占的高度（px）。
 *
 * 幽灵只存在于镜像层，textarea 里没有这段文字 —— 所以 textarea 的
 * scrollHeight 比镜像层少一截，滚到底也看不到幽灵的末尾（被 overflow 裁掉）。
 * 把幽灵高度补成 textarea 的 padding-bottom，两层就能一起滚到底。
 */
const ghostPad = ref(0);

let saveTimer: ReturnType<typeof setTimeout> | null = null;
let checkTimer: ReturnType<typeof setTimeout> | null = null;
let reviewTimer: ReturnType<typeof setTimeout> | null = null;
let ghostTimer: ReturnType<typeof setTimeout> | null = null;
/** 在途的续写请求：用户继续打字时立刻取消，别让旧建议盖在新正文上。 */
let ghostAbort: AbortController | null = null;

const wordCount = computed(() => text.value.length);
/**
 * 幽灵文本的插入位置：**最后一个非空白字符之后**。
 *
 * 作者常会先敲一个回车再等补全（「然后⏎」），如果直接接在文本末尾，
 * 幽灵就渲染在新的一行上——看起来像「另起一段」，而不是接着这句话写。
 * 锚到最后一个非空白字符之后，补全永远紧贴作者写到的位置。
 */
const ghostAnchor = computed(() => text.value.trimEnd().length);
const mirrorBefore = computed(() => text.value.slice(0, ghostAnchor.value));
const mirrorAfter = computed(() => text.value.slice(ghostAnchor.value));
const targetChars = computed(() => context.value?.target_chars ?? 3000);
const hasGeneration = computed(() => !!context.value?.has_generation);
const userProfileMissing = computed(
  () => mode.value === "user" && context.value !== null && !context.value.has_user_profile,
);
/**
 * 「这次补写用的是哪份文风」的人话说明。
 *
 * 后端回的是 `{kind, key, version, fallback}` 这种内部结构（`key` 形如
 * `user:32`，是档案表主键），直接 `JSON.stringify` 怼到界面上等于让作者读
 * 数据库字段。这里只翻译成「用了什么 / 为什么没用上」。
 */
const profileUsedLabel = computed(() => {
  const used = profileUsed.value;
  if (!used) return "";
  const kind = String(used.kind ?? "");
  if (kind === "distill") return "参考书文风档案";
  if (kind === "user") {
    const version = used.version;
    return version ? `你自己的写作习惯（第 ${version} 版）` : "你自己的写作习惯";
  }
  if (kind === "ai") {
    return used.fallback === "no_user_profile"
      ? "还没有你的写作习惯档案，这次按大纲自然写"
      : "不模仿任何既有文风，按大纲自然推进";
  }
  return "按大纲自然推进";
});

/** 提交校验结论的中文名：内部枚举不直接展示。 */
function reviewVerdictLabel(review: { verdict: string | null; status: string }): string {
  const map: Record<string, string> = {
    ok: "通过",
    pass: "通过",
    warn: "有提醒",
    conflict: "有冲突",
    not_run: "未运行",
    running: "校验中",
    failed: "校验失败",
  };
  const key = review.verdict || review.status;
  return map[key] ?? "已校验";
}

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  // 换段必须清掉上一段的临时状态：幽灵文本是「接在上一段末尾」的续写，
  // 留着会显示在新段正文后面（看起来像新段自己生成的）；体检结果与校验报告
  // 同理，都是按段算的。
  ghost.value = "";
  ghostPad.value = 0;
  profileUsed.value = null;
  issues.value = [];
  beat.value = "";
  missing.value = [];
  liveNote.value = "";
  review.value = null;
  try {
    const ctx = await api.getDraftContext(props.projectId, segmentNo.value);
    context.value = ctx;
    text.value = ctx.draft.text || "";
    revision.value = ctx.draft.revision || 0;
    saveState.value = ctx.draft.text ? "saved" : "idle";
    if (!ctx.has_user_profile && mode.value === "user") mode.value = "distill";
    await nextTick();
    runLiveCheck();
  } catch (err) {
    error.value = `读取草稿失败：${textOf(err)}`;
  } finally {
    loading.value = false;
  }
}

function scheduleSave(): void {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => void saveNow(), 1500);
}

async function saveNow(): Promise<boolean> {
  if (saveState.value === "conflict") return false;
  saveState.value = "saving";
  saveError.value = "";
  try {
    const res = await api.saveDraft(props.projectId, segmentNo.value, {
      text: text.value,
      revision: revision.value,
    });
    revision.value = res.revision;
    saveState.value = "saved";
    return true;
  } catch (err) {
    const msg = textOf(err);
    saveError.value = msg;
    saveState.value = msg.includes("已在别处更新") ? "conflict" : "error";
    return false;
  }
}

function scheduleLiveCheck(): void {
  if (checkTimer) clearTimeout(checkTimer);
  checkTimer = setTimeout(() => runLiveCheck(), 800);
}

async function runLiveCheck(): Promise<void> {
  try {
    const res: DraftLiveCheck = await api.liveCheckDraft(
      props.projectId,
      segmentNo.value,
      { text: text.value, cursor: text.value.length },
    );
    issues.value = res.issues;
    beat.value = res.beat;
    missing.value = res.missing;
    liveNote.value = res.note;
  } catch {
    /* 实时检查是辅助：失败不打断写作 */
  }
}

function onInput(): void {
  ghost.value = "";
  // 继续打字就取消在途请求：旧建议是针对旧正文的，回来只会误导。
  cancelGhost();
  saveState.value = "idle";
  scheduleSave();
  scheduleLiveCheck();
  scheduleAutoGhost();
}

/** 取消在途的续写请求（不报错、不提示——用户正在打字，这是预期行为）。 */
function cancelGhost(): void {
  if (ghostAbort) {
    ghostAbort.abort();
    ghostAbort = null;
  }
  ghostLoading.value = false;
}

/**
 * 停笔后自动要一次行内补全。
 *
 * 只在「光标在文末」时触发：用户回头改中间段落时不该被补全打断。
 * 光标判据只在输入框**真正聚焦**时才看——未聚焦时 `selectionStart` 不可信
 * （程序化赋值、切段回填都会停在 0），拿它当判据会把自动补全整个关掉。
 * 已有建议 / 正在生成 / 正文太短（< 20 字）都不触发——太短时模型只能瞎编。
 */
function scheduleAutoGhost(): void {
  if (ghostTimer) clearTimeout(ghostTimer);
  if (!autoGhost.value) return;
  const input = inputRef.value;
  if (input && document.activeElement === input
      && input.selectionStart !== input.value.length) {
    return;
  }
  if (text.value.trim().length < 20) return;
  ghostTimer = setTimeout(() => {
    if (!autoGhost.value || ghost.value || ghostLoading.value) return;
    void requestGhost();
  }, AUTO_GHOST_IDLE_MS);
}

function syncScroll(): void {
  const input = inputRef.value;
  const mirror = mirrorRef.value;
  if (!input || !mirror) return;
  // 宽度必须跟 textarea 的**内容宽度**一致：textarea 有滚动条（约 9px），
  // 镜像层没有，宽度差会让两层的换行位置不同 —— 越往下错得越多，
  // 幽灵文本就会叠在正文上。用 clientWidth 直接对齐，不依赖滚动条宽度常量。
  const width = input.clientWidth;
  if (width > 0 && mirror.style.width !== `${width}px`) {
    mirror.style.width = `${width}px`;
  }
  mirror.scrollTop = input.scrollTop;
  mirror.scrollLeft = input.scrollLeft;
}

/**
 * 文本/幽灵变化后必须**等 DOM 更新完**再对齐滚动。
 *
 * 输入时浏览器会先把 textarea 滚到光标处并触发 scroll，此时镜像层还是旧内容，
 * `scrollTop` 会被旧高度夹住；等 Vue 把新文本渲染进镜像层后高度变高，
 * 但 scrollTop 已经停在旧值上 —— 两层就此错位（幽灵文本叠在正文上）。
 */
function syncScrollAfterRender(): void {
  void nextTick(syncScroll);
}

watch([text, ghost], syncScrollAfterRender);

/** 幽灵文本只出现在文末：滚到底才能看见，否则会被 textarea 的滚动位置挡住。 */
function scrollToEnd(): void {
  const input = inputRef.value;
  if (!input) return;
  input.scrollTop = input.scrollHeight;
  syncScroll();
}

/** 量一次幽灵文本的实际高度，补成 textarea 的底部留白。 */
function measureGhost(): void {
  const el = ghostRef.value;
  ghostPad.value = el ? Math.ceil(el.getBoundingClientRect().height) : 0;
}

/** 光标/视口是否已经贴在文末（用户自己往上翻时不要抢滚动）。 */
function atBottom(): boolean {
  const input = inputRef.value;
  if (!input) return true;
  return input.scrollHeight - input.scrollTop - input.clientHeight < 48;
}

// 幽灵文本出现/增长时：先量高度补留白，**等留白落到 DOM 之后**再滚到底。
// 顺序不能反：padding-bottom 是下一次渲染才生效的，提前滚会被旧 scrollHeight 夹住。
watch(ghost, (value, prev) => {
  if (!value) {
    ghostPad.value = 0;
    return;
  }
  const pinned = !prev || atBottom();
  void nextTick(() => {
    measureGhost();
    if (pinned) void nextTick(scrollToEnd);
  });
});

/** 面板宽度变化 / 滚动条出现消失都会改变换行位置，必须重新对齐。 */
let resizeObserver: ResizeObserver | null = null;

function observeSize(): void {
  const input = inputRef.value;
  if (!input || typeof ResizeObserver === "undefined") return;
  resizeObserver?.disconnect();
  resizeObserver = new ResizeObserver(() => {
    // 宽度变了幽灵文本会重新折行，高度跟着变，底部留白要重量。
    if (ghost.value) measureGhost();
    syncScroll();
  });
  resizeObserver.observe(input);
}

async function requestGhost(): Promise<void> {
  if (ghostLoading.value || !text.value.trim()) return;
  cancelGhost();
  const controller = new AbortController();
  ghostAbort = controller;
  ghostLoading.value = true;
  ghost.value = "";
  profileUsed.value = null;
  try {
    await api.ghostStream(
      props.projectId,
      segmentNo.value,
      {
        text: text.value,
        cursor: text.value.length,
        mode: mode.value,
        max_chars: ghostLimit.value,
      },
      (delta) => {
        ghost.value += delta;
      },
      (meta) => {
        ghost.value = meta.ghost || ghost.value;
        profileUsed.value = meta.profile_used ?? null;
      },
      controller.signal,
    );
    // 模型偶尔返回空正文（思考吃光预算）：明确提示，别让人以为按钮没反应。
    if (!ghost.value) saveError.value = "这次没补出内容，可以再试一次。";
  } catch (err) {
    // 主动取消（用户继续打字）不是错误，不提示。
    if (controller.signal.aborted) return;
    saveError.value = `补全失败：${textOf(err)}`;
  } finally {
    if (ghostAbort === controller) {
      ghostAbort = null;
      ghostLoading.value = false;
    }
  }
}

function acceptGhost(): void {
  if (!ghost.value) return;
  // 插到锚点（最后一个非空白字符之后），与幽灵文本的显示位置一致：
  // 作者敲了回车再等补全时，补全要接在那句话后面，而不是跑到新行去。
  const at = ghostAnchor.value;
  text.value = text.value.slice(0, at) + ghost.value + text.value.slice(at);
  const caret = at + ghost.value.length;
  ghost.value = "";
  onInput();
  // 采纳后不再自动续写：否则会一路自动往下写，token 花得没边。
  // 用户再敲一次键（onInput）才会重新排一次自动补句。
  if (ghostTimer) clearTimeout(ghostTimer);
  void nextTick(() => {
    const input = inputRef.value;
    if (input) {
      input.selectionStart = caret;
      input.selectionEnd = caret;
      input.focus();
    }
  });
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === "Tab" && ghost.value) {
    event.preventDefault();
    // 必须阻止冒泡：写作面板在 window 上监听 Esc 关闭自己，
    // 不拦住的话「关掉续写建议」会顺手把整个面板也收起来。
    event.stopPropagation();
    acceptGhost();
  } else if (event.key === "Escape" && ghost.value) {
    event.preventDefault();
    event.stopPropagation();
    ghost.value = "";
  }
}

function insertSuggestion(item: DraftIssue): void {
  const snippet = (item.insert_text || "").trim();
  if (!snippet) return;
  text.value += snippet;
  onInput();
}

async function submit(): Promise<void> {
  if (submitting.value || !text.value.trim()) return;
  if (hasGeneration.value) {
    const ok = window.confirm(
      "本章已有正文。提交会用你写的内容覆盖它，旧正文会留一份可回滚快照。继续？",
    );
    if (!ok) return;
  }
  submitting.value = true;
  error.value = "";
  review.value = null;
  try {
    // 先存盘再提交：保存失败（版本冲突/网络）时继续提交会拿旧 revision 撞 409，
    // 报错信息还看不出是保存先失败。
    if (saveState.value !== "saved" && !(await saveNow())) {
      error.value = `提交前保存失败：${saveError.value || "请重试"}`;
      return;
    }
    const res = await api.submitDraft(props.projectId, segmentNo.value, {
      text: text.value,
      revision: revision.value,
    });
    emit("updated", { segment_no: res.segment_no });
    pollReview(res.review_id, 0);
  } catch (err) {
    error.value = `提交失败：${textOf(err)}`;
  } finally {
    submitting.value = false;
  }
}

async function pollReview(reviewId: number, attempt: number): Promise<void> {
  if (reviewTimer) clearTimeout(reviewTimer);
  try {
    const r = await api.getDraftReview(props.projectId, reviewId);
    review.value = r;
    if (r.status !== "done" && r.status !== "failed" && attempt < 20) {
      reviewTimer = setTimeout(() => void pollReview(reviewId, attempt + 1), 2000);
    }
  } catch {
    /* 报告轮询失败不打断主流程 */
  }
}

function reload(): void {
  saveState.value = "idle";
  void load();
}

// 外部选中段变化 → 同步；本地改段号 → 先把旧段存盘，再载入新段。
watch(() => props.segmentNo, (value) => {
  if (value !== segmentNo.value) segmentNo.value = value;
});
watch(segmentNo, async (next, prev) => {
  if (next === prev) return;
  if (saveTimer) clearTimeout(saveTimer);
  // 先把**旧段**的内容存盘，再载入新段。注意 `text` 此刻仍是旧段正文，
  // 但 `segmentNo` 已经变成新段号 —— 必须显式传 `prev`，否则会把旧段正文
  // 写进新段的草稿里（覆盖掉新段已有的内容）。
  try {
    await api.saveDraft(props.projectId, prev, {
      text: text.value,
      revision: revision.value,
    });
  } catch {
    /* 切段时保存失败不阻断切换 */
  }
  await load();
});

onMounted(async () => {
  await load();
  observeSize();
  syncScroll();
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  cancelGhost();
  if (saveTimer) clearTimeout(saveTimer);
  if (checkTimer) clearTimeout(checkTimer);
  if (reviewTimer) clearTimeout(reviewTimer);
  if (ghostTimer) clearTimeout(ghostTimer);
  if (saveState.value === "idle" || saveState.value === "saving") {
    void saveNow();
  }
});
</script>

<template>
  <section class="de">
    <div v-if="loading" class="muted de-loading">读取草稿与本章大纲…</div>
    <div v-else-if="error" class="notice err">{{ error }}</div>

    <template v-else>
      <header class="de-head">
        <div class="de-title">
          <b>我来写</b>
          <span class="faint">{{ context?.chapter_label }}</span>
        </div>
        <label class="de-mode">
          写第
          <input
            v-model.number="segmentNo"
            class="de-seg"
            type="number"
            min="1"
            aria-label="写第几段"
          />
          段
        </label>
        <label class="de-mode">
          补写方式
          <select v-model="mode" aria-label="补写方式">
            <option value="distill">参考语料风格</option>
            <option value="user">我的写作习惯</option>
            <option value="ai">纯 AI 补充</option>
          </select>
        </label>
        <label class="de-mode">
          单次
          <select v-model.number="ghostLimit" aria-label="单次补全字数">
            <option v-for="n in GHOST_LIMIT_OPTIONS" :key="n" :value="n">
              {{ n }} 字
            </option>
          </select>
        </label>
        <label class="de-mode de-auto">
          <input
            v-model="autoGhost"
            type="checkbox"
            aria-label="停笔后自动补全"
          />
          自动补全
        </label>
        <span v-if="ghostLoading" class="de-thinking" role="status">
          <span class="spinner" /> 正在补全…
        </span>
        <button
          v-else
          class="link-btn"
          type="button"
          :disabled="!text.trim()"
          @click="requestGhost"
        >AI 补全（Tab 采纳）</button>
      </header>

      <p v-if="userProfileMissing" class="notice info">
        还没有你的写作习惯档案：先手写并提交一章，之后「我的写作习惯」才可用。
      </p>

      <div class="de-body">
        <div class="de-editor">
          <div
            ref="mirrorRef"
            class="de-mirror"
            aria-hidden="true"
            :style="{ paddingBottom: `${12 + ghostPad}px` }"
          >
            <span class="de-mirror-text">{{ mirrorBefore }}</span><span v-if="ghost" ref="ghostRef" class="de-ghost">{{ ghost }}</span><span class="de-mirror-text">{{ mirrorAfter }}</span>
          </div>
          <textarea
            ref="inputRef"
            v-model="text"
            class="de-input"
            spellcheck="false"
            aria-label="作者手写正文"
            placeholder="按右边的大纲提示开始写；写到这里，AI 会在行尾给续写建议。"
            :style="{ paddingBottom: `${12 + ghostPad}px` }"
            @input="onInput"
            @scroll="syncScroll"
            @keydown="onKeydown"
          />
        </div>

        <aside class="de-aside" aria-label="写作提示">
          <div class="de-card">
            <h4>本章该写什么</h4>
            <p>{{ context?.outline_entry || beat || "本章还没有大纲条目" }}</p>
          </div>
          <div class="de-card">
            <h4>未填坑 <span v-if="context?.plotholes.length" class="mini">{{ context.plotholes.length }}</span></h4>
            <ul v-if="context?.plotholes.length">
              <li v-for="(hole, i) in context.plotholes.slice(0, 6)" :key="i">
                {{ hole.question }}
              </li>
            </ul>
            <p v-else class="faint">没有未填坑。</p>
          </div>
          <div class="de-card">
            <h4>角色 / 物品</h4>
            <p v-if="missing.length" class="de-missing">
              本章还没出现：{{ missing.join("、") }}
            </p>
            <p v-if="context?.items.length" class="faint">
              设定卡道具：{{ context.items.map((x) => x.name).join("、") }}
            </p>
            <p v-else class="faint">还没有道具设定卡。</p>
          </div>
          <div class="de-card">
            <h4>实时体检 <span class="mini">{{ issues.length }}</span></h4>
            <p v-if="liveNote" class="faint">{{ liveNote }}</p>
            <ul v-if="issues.length">
              <li v-for="(issue, i) in issues" :key="i" :class="issue.severity">
                {{ issue.message }}
                <button
                  v-if="issue.insert_text"
                  class="link-btn"
                  type="button"
                  @click="insertSuggestion(issue)"
                >插入</button>
              </li>
            </ul>
            <p v-else class="faint">没有问题。</p>
          </div>
          <div v-if="profileUsed" class="de-card">
            <h4>这次补写用的是</h4>
            <p class="faint">{{ profileUsedLabel }}</p>
          </div>
          <div v-if="review" class="de-card">
            <h4>提交校验 <span class="mini">{{ reviewVerdictLabel(review) }}</span></h4>
            <p v-if="review.report?.note" class="faint">{{ review.report.note }}</p>
            <p class="faint">
              摘要与段落基准已写入；图谱 / 摘要树等派生数据不会自动重建，需要时在项目工作台运行「派生重建」。
            </p>
            <ul v-if="review.report?.issues?.length">
              <li v-for="(item, i) in review.report.issues" :key="i" :class="item.severity">
                {{ item.message }}
              </li>
            </ul>
            <p v-else class="faint">模型与规则都没发现问题。</p>
          </div>
        </aside>
      </div>

      <footer class="de-foot">
        <span class="de-count">
          {{ wordCount }} 字
          <span class="faint">/ 目标约 {{ targetChars }}</span>
        </span>
        <span class="de-save" :class="saveState">
          <template v-if="saveState === 'saving'">保存中…</template>
          <template v-else-if="saveState === 'saved'">已保存</template>
          <template v-else-if="saveState === 'conflict'">草稿已在别处更新，请重新载入</template>
          <template v-else-if="saveState === 'error'">保存失败</template>
          <template v-else>未保存</template>
        </span>
        <button
          v-if="saveState === 'conflict'"
          class="link-btn"
          type="button"
          @click="reload"
        >重新载入</button>
        <span v-if="saveError" class="faint">{{ saveError }}</span>
        <button
          class="btn primary"
          type="button"
          :disabled="submitting || !text.trim()"
          @click="submit"
        >{{ submitting ? "提交中…" : "提交本章" }}</button>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.de { display: flex; flex-direction: column; gap: 10px; }
.de-loading { padding: 20px 0; }
.de-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.de-title { display: flex; align-items: baseline; gap: 8px; margin-right: auto; }
.de-mode { display: inline-flex; align-items: center; gap: 5px; font-size: var(--fs-3xs); color: var(--fg-faint); }
.de-auto { cursor: pointer; user-select: none; }
.de-auto input { margin: 0; accent-color: var(--accent); }
.de-thinking {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--fs-3xs);
  color: var(--fg-faint);
}
.de-mode select {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 3px 6px;
  background: var(--bg-elev);
  color: var(--fg);
  font-size: var(--fs-3xs);
}
.de-seg {
  width: 52px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 3px 5px;
  background: var(--bg-elev);
  color: var(--fg);
  font-size: var(--fs-3xs);
}
.de-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 220px;
  gap: 12px;
  min-height: 0;
}
.de-editor {
  position: relative;
  min-height: 420px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
  overflow: hidden;
}
/* 两层必须逐字一致：字体、行高、内边距、换行规则。 */
.de-mirror,
.de-input {
  box-sizing: border-box;
  width: 100%;
  min-height: 420px;
  margin: 0;
  padding: 12px 14px;
  border: 0;
  font-family: var(--font-serif);
  font-size: var(--fs-lg);
  line-height: 1.9;
  letter-spacing: 0.01em;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.de-mirror {
  position: absolute;
  top: 0;
  left: 0;
  height: 100%;
  z-index: 1;
  overflow: hidden;
  color: transparent;
  pointer-events: none;
}
.de-ghost { color: var(--fg-faint); opacity: 0.72; font-style: italic; }
.de-input {
  position: relative;
  z-index: 2;
  height: 100%;
  min-height: 420px;
  resize: none;
  outline: none;
  background: transparent;
  color: var(--fg);
  caret-color: var(--accent);
}
.de-aside { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.de-card {
  padding: 8px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-elev);
}
.de-card h4 {
  margin: 0 0 4px;
  display: flex;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--fs-3xs);
  font-weight: 600;
}
.de-card h4 .mini { color: var(--fg-faint); font-weight: 400; }
.de-card p { margin: 0; color: var(--fg-muted); font-size: var(--fs-3xs); line-height: 1.55; }
.de-card ul { margin: 0; padding-left: 15px; color: var(--fg-muted); font-size: var(--fs-3xs); line-height: 1.6; }
.de-card li.warn { color: var(--warn, var(--fg-muted)); }
.de-card li.error { color: var(--err, var(--fg-muted)); }
.de-missing { color: var(--warn, var(--fg-muted)); }
.de-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 6px;
  border-top: 1px solid var(--border);
}
.de-count { font-family: var(--font-mono); font-size: var(--fs-2xs); }
.de-save { font-size: var(--fs-3xs); color: var(--fg-faint); }
.de-save.saved { color: var(--ok); }
.de-save.conflict, .de-save.error { color: var(--err); }
.de-foot .btn { margin-left: auto; }
@media (max-width: 1100px) {
  .de-body { grid-template-columns: minmax(0, 1fr); }
  .de-aside { flex-direction: row; flex-wrap: wrap; }
  .de-card { flex: 1 1 180px; }
}
</style>
