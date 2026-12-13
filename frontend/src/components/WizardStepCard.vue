<script setup lang="ts">
// 一步一张卡片：单选 / 多选 / 数字 / 文本 / 确认。
// 卡片只负责收集一个值并 emit，流程推进全部由 AssistantWorkspace 调后端完成。
import { computed, ref, watch } from "vue";
import type { WizardOption, WizardQuestion, WizardValue } from "../api/types";

const props = defineProps<{
  question: WizardQuestion;
  disabled?: boolean;
  busy?: boolean;
  /** 已作答时显示的选项文案，卡片随之收起。 */
  answeredLabel?: string | null;
  /** 用户已退出引导：卡片收成只读说明，不再提供任何提交入口。 */
  cancelled?: boolean;
}>();

const emit = defineEmits<{
  (e: "answer", value: unknown, label: string): void;
  (e: "skip"): void;
  (e: "back"): void;
  (e: "goto", step: string): void;
  (e: "cancel"): void;
}>();

const card = computed(() => props.question.card);
const type = computed(() => card.value.type);

const picked = ref<WizardValue | null>(null);
const multi = ref<WizardValue[]>([]);
const numberValue = ref<number | string>("");
const textValue = ref("");
const customValue = ref("");

function reset() {
  const d = card.value.default;
  picked.value = d == null ? null : (d as WizardValue);
  multi.value = Array.isArray(d) ? [...(d as WizardValue[])] : [];
  numberValue.value = typeof d === "number" ? d : "";
  textValue.value = typeof d === "string" ? d : "";
  customValue.value = "";
}

watch(
  () => [props.question.step, props.question.card] as const,
  reset,
  { immediate: true },
);

const locked = computed(() => Boolean(props.disabled || props.busy));

const numberQuick = computed(() => card.value.quick || []);

function pick(opt: WizardOption) {
  if (locked.value) return;
  picked.value = opt.value;
  emit("answer", opt.value, opt.label);
}

function toggleMulti(opt: WizardOption) {
  if (locked.value) return;
  const exclusive = card.value.exclusive_value;
  const has = multi.value.some((v) => v === opt.value);
  if (!has && opt.value === exclusive) {
    multi.value = [opt.value];
    return;
  }
  if (!has && exclusive !== undefined && multi.value.includes(exclusive)) {
    multi.value = multi.value.filter((v) => v !== exclusive);
  }
  multi.value = has
    ? multi.value.filter((v) => v !== opt.value)
    : [...multi.value, opt.value];
}

function submitMulti() {
  if (locked.value) return;
  const labels = (card.value.options || [])
    .filter((o) => multi.value.some((v) => v === o.value))
    .map((o) => o.label);
  emit(
    "answer",
    multi.value,
    labels.length ? labels.join("、") : "不投喂语料（自由生成）",
  );
}

function submitNumber() {
  if (locked.value) return;
  const n = Number(numberValue.value);
  if (!Number.isFinite(n)) return;
  emit("answer", n, `${n}${card.value.unit || ""}`);
}

function submitText() {
  if (locked.value) return;
  const text = textValue.value.trim();
  if (!text) return;
  emit("answer", text, text);
}

function pickSuggestion(s: string) {
  if (locked.value) return;
  textValue.value = s;
}

/** 开放集合（题材）：把自定义输入当成一个选项提交。 */
function submitCustom() {
  if (locked.value) return;
  const text = customValue.value.trim();
  if (!text) return;
  emit("answer", text, text);
}

const answerLabel = computed(() => {
  if (!picked.value) return "";
  const opt = (card.value.options || []).find((o) => o.value === picked.value);
  return opt?.label || String(picked.value);
});

const confirmSummary = computed(() =>
  type.value === "confirm" && !card.value.options ? card.value.summary || [] : [],
);

/**
 * 已答文案：旧存档里可能存的是原始枚举（original / serial），
 * 这里按当前卡片的选项表反查中文标签；角色卡 / 确认这类没有选项表的题，
 * 退回按钮文案；仍查不到才说「已确认」，不把占位符摊给作者。
 */
const answeredText = computed(() => {
  const raw = props.answeredLabel;
  if (!raw) return "";
  const hit = (card.value.options || []).find((o) => String(o.value) === raw);
  if (hit?.label) return hit.label;
  if (raw === "（已选择）") {
    return String(card.value.action_label || "").trim() || "已确认";
  }
  return raw;
});
</script>

<template>
  <div class="wizard-card" :class="{ locked }">
    <div class="wz-head">
      <span class="wz-progress">
        第 {{ question.progress.index }}<template v-if="question.progress.total > 1">/{{ question.progress.total }}</template> 步
        <template v-if="question.progress.estimated">（预计步数会随作答调整）</template>
      </span>
      <h4 class="wz-title">{{ question.title }}</h4>
    </div>

    <!-- 已退出：收起所有可点项，避免对着已经放弃的会话继续作答 -->
    <div v-if="cancelled" class="wz-answered">已退出引导，本次选择不会写入项目。</div>

    <!-- 已答：把卡片收成一行，避免历史里堆满按钮 -->
    <div v-else-if="answeredLabel" class="wz-answered">
      已选：<strong>{{ answeredText }}</strong>
    </div>

    <template v-else>
      <!-- 单选 -->
      <div v-if="type === 'single'" class="wz-options">
        <button
          v-for="opt in card.options"
          :key="String(opt.value)"
          type="button"
          class="wz-opt"
          :class="{ on: picked === opt.value }"
          :disabled="locked"
          @click="pick(opt)"
        >
          <span class="wz-opt-label">{{ opt.label }}</span>
          <span v-if="opt.desc" class="wz-opt-desc">{{ opt.desc }}</span>
        </button>
        <!-- 开放集合（题材）：选项只是快捷入口，也可以直接输入别的 -->
        <div v-if="card.allow_custom" class="wz-custom">
          <input
            v-model="customValue"
            class="input"
            type="text"
            :placeholder="card.custom_placeholder || '也可以直接输入'"
            :disabled="locked"
            @keydown.enter.exact.prevent="submitCustom"
          />
          <button
            type="button"
            class="btn primary sm"
            :disabled="locked || !customValue.trim()"
            @click="submitCustom"
          >
            用这个
          </button>
        </div>
      </div>

      <!-- 多选 -->
      <div v-else-if="type === 'multi'" class="wz-options">
        <button
          v-for="opt in card.options"
          :key="String(opt.value)"
          type="button"
          class="wz-opt check"
          :class="{ on: multi.includes(opt.value) }"
          :disabled="locked"
          @click="toggleMulti(opt)"
        >
          <span class="wz-box" aria-hidden="true">{{ multi.includes(opt.value) ? "✓" : "" }}</span>
          <span class="wz-opt-body">
            <span class="wz-opt-label">{{ opt.label }}</span>
            <span v-if="opt.desc" class="wz-opt-desc">{{ opt.desc }}</span>
          </span>
        </button>
        <p v-if="card.empty_hint" class="wz-hint">{{ card.empty_hint }}</p>
      </div>

      <!-- 角色卡步骤：只列清单，逐张编辑在消息气泡里的角色卡面板完成 -->
      <div v-else-if="type === 'cards'" class="wz-people">
        <p v-if="!card.characters?.length" class="wz-hint">
          这次大纲里没有抽出角色，直接继续即可，之后也能在项目工作台补角色。
        </p>
        <div v-for="c in card.characters" :key="c.name" class="wz-person">
          <span class="wz-person-name">{{ c.name }}</span>
          <span class="wz-person-role">{{ c.role }}</span>
          <span class="tag" :class="{ mono: c.has_card }">
            {{ c.has_card ? "已生成" : "未生成" }}
          </span>
        </div>
      </div>

      <!-- 数字 -->
      <div v-else-if="type === 'number'" class="wz-number">
        <div class="wz-quick">
          <button
            v-for="q in numberQuick"
            :key="q"
            type="button"
            class="chip"
            :class="{ on: Number(numberValue) === q }"
            :disabled="locked"
            @click="numberValue = q"
          >
            {{ q }}{{ card.unit }}
          </button>
        </div>
        <div class="wz-number-row">
          <input
            v-model="numberValue"
            class="input"
            type="number"
            :min="card.min"
            :max="card.max"
            :step="card.step || 1"
            :disabled="locked"
            @keyup.enter="submitNumber"
          />
          <span class="wz-unit">{{ card.unit }}</span>
          <span class="wz-range">{{ card.min }}–{{ card.max }}</span>
        </div>
      </div>

      <!-- 文本 -->
      <div v-else-if="type === 'text'" class="wz-text">
        <div v-if="card.suggestions?.length" class="wz-quick">
          <button
            v-for="s in card.suggestions"
            :key="s"
            type="button"
            class="chip"
            :class="{ on: textValue === s }"
            :disabled="locked"
            @click="pickSuggestion(s)"
          >
            {{ s }}
          </button>
        </div>
        <textarea
          v-model="textValue"
          class="input"
          rows="2"
          :placeholder="card.placeholder"
          :disabled="locked"
          @keydown.enter.exact.prevent="submitText"
        />
      </div>

      <!-- 确认：带选项（是/否） -->
      <div v-else-if="type === 'confirm' && card.options?.length" class="wz-options">
        <button
          v-for="opt in card.options"
          :key="String(opt.value)"
          type="button"
          class="wz-opt"
          :disabled="locked"
          @click="pick(opt)"
        >
          <span class="wz-opt-label">{{ opt.label }}</span>
          <span v-if="opt.desc" class="wz-opt-desc">{{ opt.desc }}</span>
        </button>
      </div>

      <!-- 确认：汇总 -->
      <div v-else-if="type === 'confirm'" class="wz-summary">
        <button
          v-for="row in confirmSummary"
          :key="row.step"
          type="button"
          class="wz-row"
          :disabled="locked"
          :title="`回到「${row.label}」修改`"
          @click="emit('goto', row.step)"
        >
          <span class="wz-row-label">{{ row.label }}</span>
          <span class="wz-row-value">{{ row.value }}</span>
          <span class="wz-row-edit">修改</span>
        </button>
      </div>
    </template>

    <div v-if="!cancelled" class="wz-foot">
      <button
        v-if="question.can_back"
        type="button"
        class="btn ghost sm"
        :disabled="locked"
        @click="emit('back')"
      >
        上一步
      </button>
      <button
        type="button"
        class="btn ghost sm wz-exit"
        title="放弃本次引导，不会写入任何项目设置"
        :disabled="locked"
        @click="emit('cancel')"
      >
        退出引导
      </button>
      <span class="wz-spacer" />
      <button
        v-if="!answeredLabel && question.can_skip"
        type="button"
        class="btn ghost sm"
        :disabled="locked"
        @click="emit('skip')"
      >
        用默认值
      </button>
      <button
        v-if="!answeredLabel && type === 'multi'"
        type="button"
        class="btn primary sm"
        :disabled="locked"
        @click="submitMulti"
      >
        下一步
      </button>
      <button
        v-if="!answeredLabel && type === 'number'"
        type="button"
        class="btn primary sm"
        :disabled="locked"
        @click="submitNumber"
      >
        下一步
      </button>
      <button
        v-if="!answeredLabel && type === 'text'"
        type="button"
        class="btn primary sm"
        :disabled="locked || !textValue.trim()"
        @click="submitText"
      >
        下一步
      </button>
      <button
        v-if="!answeredLabel && type === 'cards'"
        type="button"
        class="btn primary sm"
        :disabled="locked"
        @click="emit('answer', true, card.action_label || '角色卡没问题，继续')"
      >
        {{ card.action_label || "角色卡没问题，继续" }}
      </button>
      <button
        v-if="!answeredLabel && confirmSummary.length"
        type="button"
        class="btn primary sm"
        :disabled="locked"
        @click="emit('answer', true, card.action_label || '确认开始')"
      >
        {{ card.action_label || "确认开始" }}
      </button>
      <span v-if="busy" class="wz-busy">处理中…</span>
    </div>

    <!-- 卡片只是快捷入口：不点也能直接在下面打字作答，或追问 -->
    <p v-if="!answeredLabel" class="wz-hint">
      也可以不点卡片，直接在下面打字——说「随便，你定」我按默认走，问「为什么」我就在这一步解释。
    </p>
  </div>
</template>

<style scoped>
.wizard-card {
  margin-top: var(--gap-sm);
  padding: var(--gap);
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-elev);
}

.wizard-card.locked {
  opacity: 0.72;
}

.wz-head {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: var(--gap-sm);
}

.wz-progress {
  font-size: var(--fs-xs);
  color: var(--fg-faint);
  letter-spacing: 0.02em;
}

.wz-title {
  margin: 0;
  font-size: var(--fs-md);
  font-family: var(--font-display);
  color: var(--fg);
}

.wz-hint {
  margin: var(--gap-sm) 0 0;
  font-size: var(--fs-xs);
  line-height: 1.65;
  color: var(--fg-faint);
}

.wz-options {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* 开放集合（题材）：选项下方的自定义输入行 */
.wz-custom {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
}

.wz-custom .input {
  flex: 1;
  min-width: 0;
}

.wz-opt {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  width: 100%;
  padding: 9px 11px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  color: var(--fg);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.12s ease, background 0.12s ease;
}

.wz-opt:hover:not(:disabled) {
  border-color: var(--accent-line);
  background: var(--accent-soft);
}

.wz-opt.on {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.wz-opt:disabled {
  cursor: default;
}

.wz-opt.check {
  flex-direction: row;
  align-items: flex-start;
  gap: 8px;
}

.wz-opt-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wz-box {
  flex: none;
  width: 16px;
  height: 16px;
  margin-top: 1px;
  border: var(--border-w) solid var(--border-strong);
  border-radius: var(--radius-sm);
  display: grid;
  place-items: center;
  font-size: var(--fs-2xs);
  line-height: 1;
  color: var(--accent-fg);
  background: var(--bg-elev);
}

.wz-opt.on .wz-box {
  background: var(--accent);
  border-color: var(--accent);
}

.wz-opt-label {
  font-size: var(--fs-sm);
  font-weight: 600;
}

.wz-opt-desc {
  font-size: var(--fs-xs);
  line-height: 1.55;
  color: var(--fg-muted);
}

.wz-hint {
  margin: 2px 0 0;
  font-size: var(--fs-xs);
  color: var(--fg-faint);
}

.wz-people {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wz-person {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 9px;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
}

.wz-person-name {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--fg);
}

.wz-person-role {
  flex: 1;
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}

.wz-number {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wz-quick {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.wz-number-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.wz-number-row .input {
  width: 120px;
}

.wz-unit,
.wz-range {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}

.wz-text {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wz-text .input {
  width: 100%;
  resize: vertical;
}

.wz-summary {
  display: flex;
  flex-direction: column;
  border: var(--border-w) solid var(--border);
  border-radius: var(--radius-sm);
  overflow: hidden;
}

.wz-row {
  display: grid;
  grid-template-columns: 78px 1fr auto;
  gap: 8px;
  align-items: center;
  padding: 7px 10px;
  border: 0;
  border-bottom: var(--border-w) solid var(--border);
  background: var(--paper);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.wz-row:last-child {
  border-bottom: 0;
}

.wz-row:hover:not(:disabled) {
  background: var(--accent-soft);
}

.wz-row-label {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}

.wz-row-value {
  font-size: var(--fs-sm);
  color: var(--fg);
}

.wz-row-edit {
  font-size: var(--fs-xs);
  color: var(--accent-ink);
}

.wz-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: var(--gap-sm);
}

.wz-spacer {
  flex: 1;
}

/* 退出是「离开」而不是「推进」：常态弱化，hover 才提示放弃的语义。 */
.wz-exit {
  border-color: transparent;
  background: transparent;
  color: var(--fg-faint);
  font-weight: 500;
}
.wz-exit:hover:not(:disabled) {
  border-color: var(--border);
  background: var(--danger-soft);
  color: var(--danger);
  box-shadow: none;
}

.wz-busy {
  font-size: var(--fs-xs);
  color: var(--fg-muted);
}

.wz-answered {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  font-size: var(--fs-sm);
  color: var(--fg-muted);
}
</style>
