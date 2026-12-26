<script setup lang="ts">
/**
 * 跑团检定声明：属性 + 技能两个 select（默认「按规则默认」= 空串）。
 *
 * 选项来自 `GET /theatre/{tid}/check-options?actor=...`；失败或旧后端时只保留默认项并
 * 说明原因，不阻塞提交。选择通过 v-model 回传，预览/提交由 TheatreView 决定是否带键。
 */
import {computed} from "vue";
import type {CheckOptions} from "@/api/theatre";
import {
  attributeOptionLabel,
  checkOptionsSummary,
  skillOptionLabel,
} from "@/utils/playTabletop";

const props = defineProps<{
  attribute: string;
  skill: string;
  options: CheckOptions | null;
  state: "idle" | "loading" | "ready" | "error" | "unavailable";
  error?: string;
  actor?: string;
}>();

const emit = defineEmits<{
  (event: "update:attribute", value: string): void;
  (event: "update:skill", value: string): void;
}>();

const attributeItems = computed(() => {
  const list = Array.isArray(props.options?.attributes) ? props.options!.attributes : [];
  const seen = new Set<string>();
  return list.flatMap(item => {
    const name = typeof item?.name === "string" ? item.name.trim() : "";
    if (!name || seen.has(name)) return [];
    seen.add(name);
    return [{value: name, label: attributeOptionLabel(item) || name}];
  });
});

const skillItems = computed(() => {
  const list = Array.isArray(props.options?.skills) ? props.options!.skills : [];
  const seen = new Set<string>();
  return list.flatMap(item => {
    const name = typeof item?.name === "string" ? item.name.trim() : "";
    if (!name || seen.has(name)) return [];
    seen.add(name);
    return [{value: name, label: skillOptionLabel(item) || name}];
  });
});

const summary = computed(() => checkOptionsSummary(props.options));
const knownActor = computed(() => props.options?.known_actor === false);
const missingCount = computed(() => {
  const list = Array.isArray(props.options?.attributes) ? props.options!.attributes : [];
  return list.filter(item => item?.missing === true).length;
});

function onAttribute(event: Event): void {
  emit("update:attribute", (event.target as HTMLSelectElement).value);
}
function onSkill(event: Event): void {
  emit("update:skill", (event.target as HTMLSelectElement).value);
}
</script>

<template>
  <section
    class="tt-options"
    data-testid="tabletop-check-options"
    aria-label="检定属性与技能"
    :aria-busy="state === 'loading' ? 'true' : 'false'"
  >
    <header class="tt-options-head">
      <div>
        <div class="section-kicker">跑团 · 检定声明</div>
        <h3>这一回，用什么来检定？</h3>
      </div>
      <small>不选就按规则默认；只影响下一回合的检定，不会直接掷骰。</small>
    </header>

    <div class="tt-options-grid">
      <label class="tt-field" for="tt-attribute">
        检定属性
        <select
          id="tt-attribute"
          class="input tt-select"
          aria-label="检定属性"
          data-testid="tabletop-option-attribute"
          :value="attribute"
          @change="onAttribute"
        >
          <option value="">按规则默认</option>
          <option v-for="item in attributeItems" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </label>
      <label class="tt-field" for="tt-skill">
        检定技能
        <select
          id="tt-skill"
          class="input tt-select"
          aria-label="检定技能"
          data-testid="tabletop-option-skill"
          :value="skill"
          @change="onSkill"
        >
          <option value="">按规则默认</option>
          <option v-for="item in skillItems" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </label>
    </div>

    <p
      v-if="state === 'loading'"
      class="tt-options-note"
      role="status"
      data-testid="tabletop-options-note"
    >
      正在读取规则库的可选属性与技能…
    </p>
    <p
      v-else-if="state === 'unavailable'"
      class="tt-options-note is-warn"
      role="status"
      data-testid="tabletop-options-note"
    >
      当前后端未提供检定选项，只能按「按规则默认」检定；不会阻止提交。
    </p>
    <p
      v-else-if="state === 'error'"
      class="tt-options-note is-warn"
      role="status"
      data-testid="tabletop-options-note"
    >
      读取检定选项失败：{{ error }}。仍可按规则默认检定，不会阻止提交。
    </p>
    <div v-else-if="state === 'ready' && options" class="tt-options-info">
      <p v-if="summary.length" class="tt-options-summary" data-testid="tabletop-options-summary">
        {{ summary.join(' · ') }}
      </p>
      <p v-if="knownActor" class="tt-options-note is-warn" data-testid="tabletop-options-unknown-actor">
        规则库没有这位角色的已记录数值，将按规则默认值检定。
      </p>
      <p v-if="missingCount" class="tt-options-note" data-testid="tabletop-options-missing">
        有 {{ missingCount }} 项属性未在角色卡里记录，规则会按默认值计算（见选项标注）。
      </p>
      <p v-if="!attributeItems.length && !skillItems.length" class="tt-options-note">
        规则库暂未给出可选的属性或技能，仍可按规则默认检定。
      </p>
    </div>
  </section>
</template>

<style scoped>
.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.tt-options{
  min-width:0;
  margin:16px 0 0;
  padding:14px 16px;
  border:1px solid color-mix(in srgb,var(--border-strong) 52%,#b98652);
  border-radius:14px;
  background:
    radial-gradient(circle at 100% 0%,color-mix(in srgb,#e2b77c 16%,transparent),transparent 46%),
    linear-gradient(135deg,color-mix(in srgb,var(--bg-elev) 88%,#e7c898),var(--bg-sunken));
  display:grid;
  gap:10px;
  overflow-wrap:anywhere;
}
.tt-options-head{
  display:flex;
  align-items:flex-end;
  justify-content:space-between;
  gap:6px 12px;
  flex-wrap:wrap;
}
.tt-options-head h3{margin:3px 0 0;font-size:17px;font-family:var(--font-serif)}
.tt-options-head small{font-size:11px;color:var(--fg-muted);line-height:1.6;max-width:46ch}
.tt-options-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;min-width:0}
.tt-field{display:block;min-width:0;font-size:12px;font-weight:600;color:var(--fg)}
.tt-select{display:block;width:100%;max-width:100%;min-width:0;box-sizing:border-box;min-height:40px;margin-top:5px;cursor:pointer;font-size:13px;background:var(--bg-elev)}
.tt-select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.tt-options-note{margin:0;font-size:11px;line-height:1.7;color:var(--fg-muted)}
.tt-options-note.is-warn{color:var(--warn)}
.tt-options-info{display:grid;gap:4px;min-width:0}
.tt-options-summary{
  margin:0;
  font-size:11px;
  line-height:1.7;
  color:var(--fg-muted);
  font-variant-numeric:tabular-nums;
}
@media(max-width:760px){
  .tt-options{min-width:0;padding:11px 12px;margin-top:12px}
  .tt-options-grid{grid-template-columns:minmax(0,1fr)}
  .tt-select{min-height:44px;font-size:16px}
  .tt-options-head h3{font-size:16px}
  .tt-options-head small{max-width:none}
}
@media(prefers-reduced-motion:reduce){
  .tt-options *{animation:none !important;transition:none !important}
}
</style>
