<script setup lang="ts">
/**
 * 地图节点图（upgrade2 / U-C / UC3）：节点 + 邻接线 + 不可达灰显。
 *
 * 坐标是**确定性**的：`hash32(name)` 取角度 + 固定半径的圆环布局 →
 * 同数据同图、可单测、不引外部布局库。
 */
import { computed } from "vue";
import { hash32 } from "@/utils/proceduralArt";
import type { WorldPlaces } from "@/api/theatre";

const props = withDefaults(
  defineProps<{
    places: WorldPlaces;
    reachable: string[];
    busy?: boolean;
  }>(),
  { busy: false },
);

const emit = defineEmits<{ (e: "go", to: string): void }>();

const SIZE = 280;
const CENTER = SIZE / 2;
const RADIUS = 96;

interface NodeView {
  name: string;
  x: number;
  y: number;
  unlocked: boolean;
  current: boolean;
}

const nodes = computed<NodeView[]>(() => {
  const names = Object.keys(props.places?.nodes ?? {}).sort();
  const reach = new Set(props.reachable ?? []);
  return names.map((name, index) => {
    const hash = hash32(name);
    // 圆环布局：角度由哈希决定，半径固定（单节点时落在正上方）。
    const angle = names.length === 1
      ? -Math.PI / 2
      : (hash % 360) * (Math.PI / 180) + index * (Math.PI * 2 / Math.max(1, names.length));
    const radius = names.length === 1 ? 0 : RADIUS;
    return {
      name,
      x: Number((CENTER + radius * Math.cos(angle)).toFixed(2)),
      y: Number((CENTER + radius * Math.sin(angle)).toFixed(2)),
      unlocked: reach.has(name) || props.places?.current === name,
      current: props.places?.current === name,
    };
  });
});

const nodeByName = computed(() => {
  const map: Record<string, NodeView> = {};
  for (const node of nodes.value) map[node.name] = node;
  return map;
});

const edges = computed(() => {
  const out: { a: string; b: string; x1: number; y1: number; x2: number; y2: number }[] = [];
  for (const node of nodes.value) {
    const neighbors = props.places?.nodes?.[node.name]?.neighbors ?? [];
    for (const neighbor of neighbors) {
      if (neighbor <= node.name) continue;              // 每条边只画一次
      const other = nodeByName.value[neighbor];
      if (!other) continue;
      out.push({ a: node.name, b: neighbor, x1: node.x, y1: node.y, x2: other.x, y2: other.y });
    }
  }
  return out;
});

function go(node: NodeView): void {
  if (!node.unlocked || props.busy) return;
  emit("go", node.name);
}
</script>

<template>
  <section class="place-map" data-testid="place-map">
    <header class="place-map-head">地图</header>
    <svg :viewBox="`0 0 ${SIZE} ${SIZE}`" class="place-map-svg" aria-hidden="true">
      <line
        v-for="edge in edges"
        :key="`${edge.a}-${edge.b}`"
        :x1="edge.x1" :y1="edge.y1" :x2="edge.x2" :y2="edge.y2"
        class="place-edge"
      />
    </svg>
    <ul class="place-nodes">
      <li v-for="node in nodes" :key="node.name">
        <button
          type="button"
          class="node"
          :class="{ 'is-locked': !node.unlocked, 'is-current': node.current }"
          :disabled="!node.unlocked || busy"
          :aria-disabled="node.unlocked ? undefined : 'true'"
          :data-name="node.name"
          @click="go(node)"
        >
          {{ node.name }}
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.place-map {
  position: relative;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: var(--gap-sm);
  background: var(--bg-elev);
}
.place-map-svg {
  width: 100%;
  height: 120px;
  display: block;
}
.place-edge {
  stroke: var(--border-strong, var(--border));
  stroke-width: 1.2;
  opacity: 0.6;
}
.place-nodes {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.node {
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 2px 10px;
  font-size: var(--fs-sm);
  background: transparent;
  transition: transform var(--dur-1) var(--ease-standard);
}
.node:hover:not(:disabled) {
  transform: translateY(-1px);
}
.node.is-current {
  border-color: var(--accent);
}
.node.is-locked {
  opacity: 0.45;
  cursor: not-allowed;
}
</style>
