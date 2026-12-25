<script setup lang="ts">
/** 三态（loading / empty / error）统一组件（upgrade2 / U-B / UB3 + UB4）。 */
import { computed } from "vue";
import { sceneBackdrop } from "@/utils/proceduralArt";

const props = withDefaults(
  defineProps<{
    state: "loading" | "empty" | "error";
    title?: string;
    detail?: string;
    seed?: string;
    retryable?: boolean;
  }>(),
  { title: "", detail: "", seed: "", retryable: false },
);

const emit = defineEmits<{ (e: "retry"): void }>();

const backdrop = computed(() => sceneBackdrop(props.seed || "state", props.state));
const heading = computed(() => {
  if (props.title) return props.title;
  if (props.state === "loading") return "正在加载";
  if (props.state === "error") return "加载失败";
  return "暂无内容";
});
const body = computed(() => {
  if (props.detail) return props.detail;
  if (props.state === "loading") return "正在同步真实状态";
  if (props.state === "error") return "可以重试，或稍后再来";
  return "这里还没有可展示的内容";
});
const isError = computed(() => props.state === "error");
</script>

<template>
  <div
    class="state-view"
    :class="[`state-${state}`, { 'is-error': isError }]"
    :role="isError ? 'alert' : 'status'"
    :aria-busy="state === 'loading' ? 'true' : undefined"
  >
    <div class="state-art" :style="{ backgroundImage: backdrop }" aria-hidden="true"></div>
    <div v-if="state === 'loading'" class="state-skeleton" aria-hidden="true">
      <i></i><i></i><i class="short"></i>
    </div>
    <div class="state-copy">
      <strong>{{ heading }}</strong>
      <span>{{ body }}</span>
    </div>
    <button
      v-if="isError && retryable"
      type="button"
      class="btn ghost sm state-retry"
      data-testid="state-retry"
      @click="emit('retry')"
    >
      重试
    </button>
    <span class="state-live" aria-live="polite">{{ heading }}：{{ body }}</span>
  </div>
</template>

<style scoped>
.state-view {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--gap-sm);
  padding: var(--gap-lg) var(--gap);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg, 12px);
  background: var(--bg-elev);
  text-align: center;
}
.state-art {
  width: 100%;
  max-width: 260px;
  height: 96px;
  border-radius: 10px;
  background-size: cover;
  background-position: center;
  opacity: 0.9;
}
.state-skeleton {
  display: flex;
  gap: 6px;
  width: 100%;
  max-width: 220px;
}
.state-skeleton i {
  flex: 1;
  height: 8px;
  border-radius: 4px;
  background: var(--border);
  animation: skeleton-pulse 1.2s ease-in-out infinite;
}
.state-skeleton i.short {
  flex: 0.6;
}
.state-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.state-copy strong {
  font-size: var(--fs-md);
}
.state-copy span {
  font-size: var(--fs-sm);
  color: var(--fg-muted, var(--fg));
  opacity: 0.78;
}
.state-live {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
.state-retry {
  transition: transform var(--dur-1) var(--ease-standard),
    opacity var(--dur-1) var(--ease-standard);
}
.state-retry:hover {
  transform: translateY(-1px);
}
.state-retry:active {
  transform: scale(0.985);
}
</style>
