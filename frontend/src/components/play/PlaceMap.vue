<script setup lang="ts">
/**
 * 地图节点图（upgrade2 / U-C / UC3，upgrade3 重做为真正的节点图）。
 *
 * - 连线与节点共用同一套 `0..280` 坐标系：SVG 画无向邻接边，节点按钮按
 *   `mapNodeViews()` 的确定性坐标百分比绝对定位在同一画布上；
 * - 坐标只由 `hash32(name)` + 固定半径决定（同数据同图，可单测，无随机源）；
 * - 悬停 / 聚焦节点显示 `places.nodes[name]` 里的 location / time / atmosphere / senses；
 * - 显示移动预算（budget 非空时带 spent / budget）与移动留痕（含 reason / 被拒原因）。
 */
import { computed, ref } from "vue";
import type { WorldPlaces } from "@/api/theatre";
import {
  MAP_SIZE, budgetPercent, budgetText, mapEdgeViews, mapNodeViews,
} from "@/utils/playMap";

const props = withDefaults(
  defineProps<{
    places: WorldPlaces;
    reachable: string[];
    busy?: boolean;
  }>(),
  { busy: false },
);

const emit = defineEmits<{ (e: "go", to: string): void }>();

const nodes = computed(() => mapNodeViews(props.places, props.reachable));
const edges = computed(() => mapEdgeViews(nodes.value));
const nodeByName = computed(() => {
  const map: Record<string, ReturnType<typeof mapNodeViews>[number]> = {};
  for (const node of nodes.value) map[node.name] = node;
  return map;
});

const hoverName = ref("");
const focusName = ref("");
const shownName = computed(() =>
  hoverName.value || focusName.value || props.places?.current || nodes.value[0]?.name || "");
const shownNode = computed(() => nodeByName.value[shownName.value] || null);

const detailRows = computed(() => {
  const data = shownNode.value?.detail;
  if (!data) return [];
  return [
    { key: "location", label: "位置", value: data.location },
    { key: "time", label: "时间", value: data.time },
    { key: "atmosphere", label: "氛围", value: data.atmosphere },
    { key: "senses", label: "感官", value: data.senses },
  ].filter((row) => String(row.value || "").trim());
});

const budget = computed(() => budgetText(props.places));
const budgetPct = computed(() => budgetPercent(props.places));
const recentMoves = computed(() => [...(props.places?.moves || [])].slice(-4).reverse());

function edgeOpen(edge: { a: string; b: string }): boolean {
  return !!nodeByName.value[edge.a]?.unlocked && !!nodeByName.value[edge.b]?.unlocked;
}

function nodeTitle(node: ReturnType<typeof mapNodeViews>[number]): string {
  const data = node.detail;
  const rows = [
    data?.location ? `位置 ${data.location}` : "",
    data?.time ? `时间 ${data.time}` : "",
    data?.atmosphere ? `氛围 ${data.atmosphere}` : "",
    data?.senses ? `感官 ${data.senses}` : "",
  ].filter(Boolean);
  return rows.length ? `${node.name} · ${rows.join(" · ")}` : node.name;
}

function nodeAriaLabel(node: ReturnType<typeof mapNodeViews>[number]): string {
  if (node.current) return `当前所在：${node.name}`;
  return node.unlocked ? `前往${node.name}` : `${node.name}（未解锁）`;
}

function go(node: ReturnType<typeof mapNodeViews>[number]): void {
  if (!node.unlocked || props.busy) return;
  emit("go", node.name);
}
</script>

<template>
  <section class="place-map" data-testid="place-map">
    <header class="place-map-head">
      <span class="place-map-title">地图</span>
      <small v-if="places.current" class="place-map-now">当前在「{{ places.current }}」</small>
      <small v-if="places.adjacency === 'fallback_fully_connected'" class="place-map-mode">未声明相邻关系（全联通）</small>
      <small v-else class="place-map-mode">相邻地点才可直达</small>
    </header>

    <div class="place-map-graph" :style="{ aspectRatio: '1 / 1' }">
      <svg
        class="place-map-svg"
        :viewBox="`0 0 ${MAP_SIZE} ${MAP_SIZE}`"
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
      >
        <line
          v-for="edge in edges"
          :key="`${edge.a}-${edge.b}`"
          :x1="edge.x1" :y1="edge.y1" :x2="edge.x2" :y2="edge.y2"
          class="place-edge"
          :class="{ 'is-open': edgeOpen(edge) }"
        />
      </svg>
      <ul class="place-nodes">
        <li
          v-for="node in nodes"
          :key="node.name"
          class="place-node"
        >
          <button
            type="button"
            class="node"
            :style="{ left: `${(node.x / MAP_SIZE) * 100}%`, top: `${(node.y / MAP_SIZE) * 100}%` }"
            :class="{ 'is-locked': !node.unlocked, 'is-current': node.current, 'is-open': node.unlocked }"
            :disabled="!node.unlocked || busy"
            :aria-disabled="(!node.unlocked || busy) ? 'true' : undefined"
            :aria-current="node.current ? 'location' : undefined"
            :aria-label="nodeAriaLabel(node)"
            :data-name="node.name"
            :data-x="node.x"
            :data-y="node.y"
            :title="nodeTitle(node)"
            @mouseenter="hoverName = node.name"
            @mouseover="hoverName = node.name"
            @mouseleave="hoverName = ''"
            @focus="focusName = node.name"
            @focusin="focusName = node.name"
            @blur="focusName = ''"
            @focusout="focusName = ''"
            @click="go(node)"
          >
            <span class="node-dot" aria-hidden="true"></span>
            <span class="node-name">{{ node.name }}</span>
            <span v-if="node.current" class="node-here" aria-hidden="true">此刻</span>
          </button>
        </li>
      </ul>
    </div>

    <p class="place-map-hint">悬停或聚焦节点查看地点详情；点击可达地点会把「去某地」预填进行动。</p>

    <div class="place-detail" data-testid="place-detail" aria-live="polite">
      <template v-if="shownNode">
        <div class="place-detail-head">
          <b>{{ shownNode.name }}</b>
          <span v-if="shownNode.current" class="detail-flag current">当前所在</span>
          <span v-else-if="shownNode.unlocked" class="detail-flag open">可前往</span>
          <span v-else class="detail-flag locked">未解锁</span>
        </div>
        <template v-if="detailRows.length">
          <dl class="place-detail-list">
            <div v-for="row in detailRows" :key="row.key" class="place-detail-row" :data-field="row.key">
              <dt>{{ row.label }}</dt>
              <dd>{{ row.value }}</dd>
            </div>
          </dl>
          <dl class="place-detail-list">
            <div class="place-detail-row" data-field="neighbors">
              <dt>相邻</dt>
              <dd>{{ shownNode.neighbors.length ? shownNode.neighbors.join("、") : "暂无相邻地点" }}</dd>
            </div>
          </dl>
        </template>
        <p v-else class="place-detail-empty">这个地点还没有更多描述。</p>
      </template>
      <p v-else class="place-detail-empty">这张地图还没有地点。</p>
    </div>

    <div class="place-meta">
      <div class="place-budget" data-testid="place-budget">
        <small>移动预算</small>
        <b>{{ budget }}</b>
        <div
          v-if="budgetPct !== null"
          class="budget-meter"
          role="progressbar"
          :aria-valuenow="places.spent"
          aria-valuemin="0"
          :aria-valuemax="places.budget ?? 0"
          aria-label="移动预算使用"
        >
          <i :style="{ width: `${budgetPct}%` }"></i>
        </div>
      </div>
      <small class="place-origin">{{ places.origin === "inherited" ? "引自上一场" : places.origin === "opening" ? "开场生成" : "来自场景卡" }}</small>
    </div>

    <ul v-if="recentMoves.length" class="place-map-moves" data-testid="place-map-moves" aria-label="最近移动记录">
      <li v-for="move in recentMoves" :key="`${move.turn_id}-${move.seq}`" :class="{ rejected: !move.accepted }">
        <span class="move-route">{{ move.origin_from || "?" }} → {{ move.to || "?" }}</span>
        <span class="move-cost">代价 {{ move.cost }}</span>
        <span v-if="!move.accepted" class="move-rejected">未成行：{{ move.reject_reason || "引擎未采纳" }}</span>
        <span v-if="move.reason" class="move-reason">理由：{{ move.reason }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.place-map {
  position: relative;
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: var(--gap-sm, 12px);
  background:
    radial-gradient(circle at 24% 18%, color-mix(in srgb, var(--accent-soft) 70%, transparent), transparent 58%),
    var(--bg-elev);
  min-width: 0;
}
.place-map-head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}
.place-map-title {
  font-family: var(--font-serif);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.04em;
}
.place-map-now {
  color: var(--accent-ink);
  font-size: 12px;
}
.place-map-mode {
  margin-left: auto;
  color: var(--fg-faint, var(--fg-muted));
  font-size: 11px;
}
.place-map-graph {
  position: relative;
  width: 100%;
  max-width: 380px;
  margin: 0 auto;
  min-height: 230px;
}
.place-map-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  overflow: visible;
}
.place-edge {
  stroke: var(--border-strong, var(--border));
  stroke-width: 1.1;
  stroke-dasharray: 3 4;
  opacity: 0.55;
  vector-effect: non-scaling-stroke;
}
.place-edge.is-open {
  stroke: var(--accent-line, var(--accent));
  stroke-dasharray: none;
  opacity: 0.7;
}
.place-nodes {
  list-style: none;
  margin: 0;
  padding: 0;
}
.place-node {
  position: static;
  margin: 0;
  padding: 0;
}
.node {
  position: absolute;
  z-index: 1;
  transform: translate(-50%, -50%);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 104px;
  min-height: 34px;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-elev);
  color: var(--fg);
  font: inherit;
  font-size: 12px;
  line-height: 1.25;
  cursor: pointer;
  box-shadow: var(--shadow-sm, 0 1px 3px #0001);
  transition: transform var(--dur-1, 160ms) var(--ease-standard, ease),
    border-color var(--dur-1, 160ms) var(--ease-standard, ease),
    background var(--dur-1, 160ms) var(--ease-standard, ease),
    box-shadow var(--dur-1, 160ms) var(--ease-standard, ease);
}
.node-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  flex: none;
}
.node-name {
  overflow-wrap: anywhere;
}
.node-here {
  font-size: 9px;
  letter-spacing: 0.08em;
  color: var(--accent-ink);
  border-left: 1px solid var(--accent-line, var(--border));
  padding-left: 4px;
}
.node:hover:not(:disabled),
.node:focus-visible {
  transform: translate(-50%, calc(-50% - 2px));
  border-color: var(--accent);
  box-shadow: var(--shadow-md, 0 4px 12px #0002);
  outline: none;
}
.node:focus-visible {
  box-shadow: 0 0 0 2px var(--accent-soft, #0001), 0 0 0 3px var(--accent);
}
.node.is-current {
  border-color: var(--accent);
  color: var(--accent-ink);
  background: var(--accent-soft);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 16%, transparent);
}
.node.is-current .node-dot {
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent);
}
.node.is-locked {
  opacity: 0.42;
  cursor: not-allowed;
  border-style: dashed;
  box-shadow: none;
}
.node.is-locked .node-dot {
  background: var(--fg-faint, var(--fg-muted));
}
.place-map-hint {
  margin: 4px 0 8px;
  text-align: center;
  font-size: 11px;
  color: var(--fg-faint, var(--fg-muted));
}
.place-detail {
  border: 1px dashed var(--border);
  border-radius: 10px;
  padding: 9px 11px;
  background: color-mix(in srgb, var(--bg-sunken) 70%, transparent);
  min-height: 62px;
}
.place-detail-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 4px;
}
.place-detail-head b {
  font-family: var(--font-serif);
  font-size: 14px;
}
.detail-flag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 999px;
  border: 1px solid var(--border);
  color: var(--fg-muted);
}
.detail-flag.current {
  color: var(--accent-ink);
  border-color: var(--accent-line, var(--accent));
  background: var(--accent-soft);
}
.detail-flag.locked {
  opacity: 0.65;
}
.place-detail-list {
  margin: 0;
  display: grid;
  gap: 3px;
}
.place-detail-row {
  display: grid;
  grid-template-columns: 2.6em minmax(0, 1fr);
  gap: 6px;
  font-size: 12px;
  line-height: 1.65;
}
.place-detail-row dt {
  color: var(--fg-faint, var(--fg-muted));
}
.place-detail-row dd {
  margin: 0;
  color: var(--fg);
  overflow-wrap: anywhere;
}
.place-detail-empty {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--fg-faint, var(--fg-muted));
}
.place-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-top: 8px;
  font-size: 11px;
  color: var(--fg-muted);
}
.place-budget {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.place-budget small {
  letter-spacing: 0.08em;
  text-transform: uppercase;
  font-size: 10px;
  color: var(--fg-faint, var(--fg-muted));
}
.place-budget b {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--fg);
}
.budget-meter {
  width: 86px;
  height: 5px;
  border-radius: 3px;
  background: var(--border);
  overflow: hidden;
}
.budget-meter i {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--accent);
  transition: width var(--dur-3, 240ms) var(--ease-out, ease);
}
.place-origin {
  font-size: 10px;
  color: var(--fg-faint, var(--fg-muted));
}
.place-map-moves {
  list-style: none;
  margin: 8px 0 0;
  padding: 8px 0 0;
  border-top: 1px dashed var(--border);
  display: grid;
  gap: 4px;
  font-size: 11px;
  color: var(--fg-muted);
}
.place-map-moves li {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  align-items: baseline;
  line-height: 1.6;
}
.place-map-moves li.rejected .move-route {
  text-decoration: line-through;
  opacity: 0.75;
}
.move-route {
  color: var(--fg);
  font-weight: 600;
}
.move-cost {
  font-variant-numeric: tabular-nums;
}
.move-rejected {
  color: var(--warn, #b45309);
}
.move-reason {
  flex-basis: 100%;
  color: var(--fg-faint, var(--fg-muted));
}
@media (max-width: 520px) {
  .place-map-graph {
    max-width: 340px;
  }
  .node {
    min-height: 40px;
    padding: 6px 10px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .node,
  .budget-meter i {
    transition: none;
  }
  .node:hover:not(:disabled),
  .node:focus-visible {
    transform: translate(-50%, -50%);
  }
}
</style>
