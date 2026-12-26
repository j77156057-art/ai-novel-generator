<script setup lang="ts">
/**
 * 物品栏网格（upgrade2 / U-C / UC2）。数据来自 `world_state.objects.item/.resource`。
 *
 * `qty === null` → 「数量未跟踪」（mixed）；`depleted` → 「已用尽」。
 */
import { computed } from "vue";
import { itemGlyph } from "@/utils/proceduralArt";

export interface InventoryItem {
  name: string;
  /** world_state 的对象类（item / resource）；同名物品用 kind + owner 区分 key。 */
  kind?: string;
  qty: number | null;
  unit: string;
  owner?: string;
  depleted?: boolean;
  mixed?: boolean;
}

const props = withDefaults(
  defineProps<{
    items: InventoryItem[];
    highlightKey?: string | null;
  }>(),
  { highlightKey: null },
);

const rows = computed(() => (props.items ?? []).map((item, index) => ({
  ...item,
  rowKey: `${item.kind || "item"}:${item.owner || ""}:${item.name}:${index}`,
  glyph: itemGlyph(item.unit || "物品", item.name),
})));
</script>

<template>
  <section class="item-grid-section" data-testid="item-grid">
    <header class="item-grid-head">物品</header>
    <ul v-if="rows.length" class="item-grid">
      <li
        v-for="item in rows"
        :key="item.rowKey"
        class="item-card"
        :class="{ 'is-highlight': highlightKey === item.name,
                   'is-depleted': item.depleted }"
        :data-name="item.name"
        :data-kind="item.kind || 'item'"
      >
        <span class="item-glyph" aria-hidden="true" v-html="item.glyph"></span>
        <span class="item-name">{{ item.name }}</span>
        <span class="item-qty" data-testid="item-qty">
          <template v-if="item.mixed || item.qty === null">数量未跟踪</template>
          <template v-else-if="item.depleted">已用尽</template>
          <template v-else>{{ item.qty }} {{ item.unit }}</template>
        </span>
        <span v-if="item.owner" class="item-owner">{{ item.owner }}</span>
      </li>
    </ul>
    <p v-else class="item-grid-empty">还没有物品</p>
  </section>
</template>

<style scoped>
.item-grid {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 8px;
}
.item-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-elev);
  font-size: var(--fs-sm);
}
.item-card.is-depleted {
  opacity: 0.55;
}
.item-card.is-highlight {
  animation: item-highlight var(--dur-4) var(--ease-out) 1;
}
@keyframes item-highlight {
  0% { box-shadow: 0 0 0 0 var(--accent); }
  100% { box-shadow: 0 0 0 6px transparent; }
}
.item-glyph :deep(svg),
.item-glyph {
  width: 28px;
  height: 28px;
  display: inline-block;
}
.item-qty {
  font-variant-numeric: tabular-nums;
  opacity: 0.85;
}
</style>
