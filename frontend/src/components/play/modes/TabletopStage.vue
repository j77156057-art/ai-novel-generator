<script setup lang="ts">
/**
 * 跑团「检定台」：当前回公开检定的专属第一视觉。
 *
 * - 大骰面 + 结果徽章 + 公式：d20 + 属性修正 + 技能修正 = 总值 vs 难度；
 * - 只有 `check_detail` 存在时才展示公式/明细/成长；旧回合仅显示真实三字段并明说没有明细；
 * - 角色属性/技能读数来自 world_state（characterSheet），没有就不显示，不补默认值。
 */
import {computed} from "vue";
import type {TabletopCheckView} from "@/utils/playTabletop";
import {formatSigned} from "@/utils/playVisual";

const props = defineProps<{
  view: TabletopCheckView;
  readouts?: {name: string; attributes: Record<string, number>; skills: Record<string, number>}[];
}>();

const verdict = computed(() => {
  if (props.view.success === true) return "检定通过";
  if (props.view.success === false) return "检定未通过";
  return "结果未记录";
});
const outcomeClass = computed(() => ({
  success: props.view.success === true,
  failed: props.view.success === false,
}));
const dieLabel = computed(() =>
  "d20 骰面：" + (props.view.roll === null ? "未记录" : String(props.view.roll)));
const growthLine = computed(() => {
  const growth = props.view.growth;
  return growth ? `${growth.skill} ${growth.from} → ${growth.to}` : "";
});

function num(value: number | null): string {
  return value === null ? "—" : String(value);
}
function signed(value: number | null): string {
  return value === null ? "—" : formatSigned(value);
}
</script>

<template>
  <section class="tabletop-stage" data-testid="tabletop-stage" aria-label="跑团检定台">
    <header class="tt-head">
      <div>
        <div class="section-kicker">跑团 · 公开检定</div>
        <h4 class="tt-title">检定台</h4>
      </div>
      <small class="tt-recorded" data-testid="tabletop-recorded">
        {{ view.hasDetail ? '本回合检定明细' : view.legacy ? '旧回合 · 仅公开三字段' : '等待检定' }}
      </small>
    </header>

    <p v-if="!view.hasAny" class="tt-empty" data-testid="tabletop-empty" role="status">
      这一回合没有留下公开检定；不补掷骰，也不补算修正。
    </p>

    <template v-else>
      <div
        class="check-result tt-result-card"
        data-testid="check-result"
        :class="[outcomeClass, { reveal: true }]"
      >
        <div class="tt-die" role="img" data-testid="tabletop-dice" :aria-label="dieLabel">
          <span class="tt-die-number" aria-hidden="true">{{ num(view.roll) }}</span>
          <small aria-hidden="true">d20</small>
        </div>
        <div class="check-body tt-result-body">
          <div class="tt-verdict-row">
            <span class="tt-verdict" data-testid="tabletop-verdict">{{ verdict }}</span>
            <small v-if="view.difficulty !== null" class="tt-dc">对难度 {{ view.difficulty }}</small>
          </div>
          <div class="check-main">
            检定 {{ view.roll === null ? '—' : view.roll }} / {{ view.difficulty === null ? '—' : view.difficulty }} · {{ view.success === true ? '通过' : view.success === false ? '未通过' : '结果未记录' }}
          </div>
          <p v-if="view.legacy" class="tt-legacy-note" data-testid="tabletop-legacy-note">
            旧回合没有检定明细：没有明细数据可展示，只保留骰值、难度与成败，不补算属性或技能加成。
          </p>
        </div>
      </div>

      <template v-if="view.hasDetail">
        <div class="tt-formula" data-testid="tabletop-formula" role="group" aria-label="检定公式：d20 加属性修正加技能修正等于总值，对比难度">
          <span class="tt-term">
            <b>d20</b><em>{{ num(view.roll) }}</em>
          </span>
          <span class="tt-op" aria-hidden="true">+</span>
          <span class="tt-term">
            <b>属性修正</b><em>{{ signed(view.attrMod) }}</em>
          </span>
          <span class="tt-op" aria-hidden="true">+</span>
          <span class="tt-term">
            <b>技能修正</b><em>{{ signed(view.skillMod) }}</em>
          </span>
          <span class="tt-op" aria-hidden="true">=</span>
          <span class="tt-term tt-total">
            <b>总值</b><em>{{ num(view.total) }}</em>
          </span>
          <span class="tt-op tt-vs" aria-hidden="true">vs</span>
          <span class="tt-term">
            <b>难度</b><em>{{ num(view.difficulty) }}</em>
          </span>
        </div>

        <dl v-if="view.detailRows.length" class="check-detail tt-detail" data-testid="check-detail">
          <div v-for="row in view.detailRows" :key="row.key" :data-field="row.key">
            <dt>{{ row.label }}</dt>
            <dd>{{ row.value }}</dd>
          </div>
        </dl>

        <div v-if="view.growth" class="tt-growth" data-testid="tabletop-growth" role="status">
          <span class="tt-growth-mark" aria-hidden="true">✦</span>
          <div class="tt-growth-copy">
            <small>检定成长 · 已写回世界状态</small>
            <b>{{ growthLine }}</b>
          </div>
        </div>
      </template>
    </template>

    <div v-if="readouts && readouts.length" class="tt-readouts" data-testid="tabletop-readouts" aria-label="角色属性与技能读数">
      <small class="tt-readouts-title">角色读数 · 来自世界状态</small>
      <div v-for="item in readouts" :key="item.name" class="tt-readout">
        <b>{{ item.name }}</b>
        <span v-for="(value, key) in item.attributes" :key="'attr-' + key" class="tt-stat tt-stat-attr">
          属性 {{ key }} {{ value }}
        </span>
        <span v-for="(value, key) in item.skills" :key="'skill-' + key" class="tt-stat tt-stat-skill">
          技能 {{ key }} {{ value }}
        </span>
      </div>
    </div>
    <p v-else-if="view.hasDetail" class="tt-readout-empty" data-testid="tabletop-readouts-empty">
      世界状态里还没有结构化角色读数；以上只展示本回合记录，不补默认属性。
    </p>
  </section>
</template>

<style scoped>
.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.tabletop-stage{
  --tt-ink:#5b3718;
  --tt-paper:color-mix(in srgb,var(--bg-elev) 88%,#e7c898);
  --tt-edge:color-mix(in srgb,var(--border-strong) 52%,#b98652);
  --tt-brass:color-mix(in srgb,#a3662f 72%,var(--fg));
  position:relative;
  min-width:0;
  margin-top:14px;
  padding:16px 18px;
  border:1px solid var(--tt-edge);
  border-radius:16px;
  background:
    radial-gradient(circle at 10% 0%,color-mix(in srgb,#e2b77c 20%,transparent),transparent 44%),
    linear-gradient(145deg,var(--tt-paper),var(--bg-sunken));
  box-shadow:inset 0 0 0 3px color-mix(in srgb,var(--tt-paper) 70%,transparent),0 10px 26px -20px #3b2412;
  overflow-wrap:anywhere;
}
.tt-head{
  display:flex;
  align-items:flex-end;
  justify-content:space-between;
  gap:8px 12px;
  flex-wrap:wrap;
  margin-bottom:10px;
}
.tt-title{margin:3px 0 0;font-family:var(--font-serif);font-size:20px;color:var(--fg)}
.tt-recorded{
  font-size:10px;
  letter-spacing:.08em;
  color:color-mix(in srgb,var(--fg-muted) 78%,var(--tt-ink));
  border:1px solid color-mix(in srgb,var(--tt-edge) 70%,transparent);
  border-radius:999px;
  padding:2px 9px;
  background:color-mix(in srgb,var(--bg-elev) 78%,transparent);
}
.tt-empty{
  margin:4px 0 0;
  padding:12px;
  border:1px dashed var(--tt-edge);
  border-radius:10px;
  font-size:12px;
  color:var(--fg-muted);
  background:color-mix(in srgb,var(--bg-elev) 66%,transparent);
}
.tt-result-card{
  display:flex;
  align-items:center;
  gap:16px;
  margin-top:0;
  padding:14px 16px;
  border:1px solid var(--tt-edge);
  border-radius:14px;
  background:linear-gradient(120deg,color-mix(in srgb,var(--bg-elev) 88%,#e9c897),var(--bg-elev));
  color:var(--fg);
  box-shadow:0 8px 20px -18px #3b2412;
}
.tt-result-card.success{color:var(--ok,var(--accent-ink));border-color:color-mix(in srgb,var(--ok,#36785f) 42%,var(--tt-edge))}
.tt-result-card.failed{color:var(--warn);border-color:color-mix(in srgb,var(--warn,#9b6b2d) 42%,var(--tt-edge))}
.tt-die{
  position:relative;
  display:grid;
  place-items:center;
  align-content:center;
  width:78px;
  height:78px;
  flex:none;
  color:var(--tt-brass);
  background:linear-gradient(150deg,color-mix(in srgb,var(--bg-elev) 80%,#f1d4a4),var(--bg-sunken));
  border:2px solid currentColor;
  border-radius:18px;
  clip-path:polygon(50% 0,93% 18%,100% 62%,72% 100%,25% 100%,0 60%,7% 18%);
  transform:rotate(-4deg);
  box-shadow:inset 0 0 0 4px color-mix(in srgb,var(--bg-elev) 55%,transparent);
}
.tt-result-card.success .tt-die{color:var(--ok,var(--accent-ink))}
.tt-result-card.failed .tt-die{color:var(--warn)}
.tt-die-number{
  font-family:var(--font-serif);
  font-size:34px;
  font-weight:700;
  line-height:1;
  font-variant-numeric:tabular-nums;
}
.tt-die small{
  margin-top:2px;
  font-size:9px;
  letter-spacing:.16em;
  text-transform:uppercase;
  color:currentColor;
  opacity:.78;
}
.tt-result-body{min-width:0;flex:1}
.tt-verdict-row{display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px}
.tt-verdict{
  display:inline-flex;
  align-items:center;
  min-height:26px;
  padding:2px 10px;
  border-radius:999px;
  border:1px solid currentColor;
  background:color-mix(in srgb,var(--bg-elev) 80%,transparent);
  font-size:12px;
  font-weight:700;
  letter-spacing:.04em;
}
.tt-dc{font-size:11px;color:var(--fg-muted)}
.tt-result-card .check-main{margin-top:5px;font-size:12px;font-weight:600;color:var(--fg-muted)}
.tt-legacy-note{
  margin:7px 0 0;
  padding:7px 9px;
  border-left:2px dashed var(--tt-edge);
  border-radius:0 8px 8px 0;
  background:color-mix(in srgb,var(--bg-elev) 65%,transparent);
  font-size:11px;
  line-height:1.7;
  color:var(--fg-muted);
}
.tt-formula{
  display:flex;
  align-items:stretch;
  flex-wrap:wrap;
  gap:6px;
  margin-top:11px;
  padding:10px 11px;
  border:1px solid var(--tt-edge);
  border-radius:12px;
  background:color-mix(in srgb,var(--bg-elev) 74%,transparent);
}
.tt-term{
  display:grid;
  gap:2px;
  min-width:64px;
  padding:6px 9px;
  border:1px solid color-mix(in srgb,var(--tt-edge) 70%,transparent);
  border-radius:9px;
  background:var(--bg-elev);
  text-align:center;
}
.tt-term b{font-size:10px;letter-spacing:.06em;color:var(--fg-faint);font-weight:600}
.tt-term em{
  font-style:normal;
  font-family:var(--font-serif);
  font-size:19px;
  font-weight:700;
  color:var(--fg);
  font-variant-numeric:tabular-nums;
}
.tt-term.tt-total{background:color-mix(in srgb,var(--tt-paper) 80%,var(--bg-elev));border-color:var(--tt-brass)}
.tt-term.tt-total em{color:color-mix(in srgb,var(--tt-brass) 82%,var(--fg))}
.tt-op{align-self:center;color:var(--fg-faint);font-size:14px;font-weight:700;padding:0 1px}
.tt-op.tt-vs{font-size:11px;letter-spacing:.08em;text-transform:uppercase}
.tt-detail{display:flex;flex-wrap:wrap;gap:3px 12px;margin:9px 0 0;padding:0 2px;font-size:11px;font-weight:400}
.tt-detail>div{display:flex;align-items:baseline;gap:4px;min-width:0}
.tt-detail dt{color:var(--fg-faint)}
.tt-detail dd{margin:0;color:var(--fg);font-variant-numeric:tabular-nums}
.tt-growth{
  display:flex;
  align-items:center;
  gap:10px;
  margin-top:10px;
  padding:9px 11px;
  border:1px solid color-mix(in srgb,var(--ok,#36785f) 36%,var(--tt-edge));
  border-radius:11px;
  background:color-mix(in srgb,var(--ok-soft,#e2f2eb) 55%,var(--bg-elev));
  color:var(--fg);
}
.tt-growth-mark{font-size:18px;color:var(--ok,var(--accent-ink))}
.tt-growth-copy{display:grid;gap:1px;min-width:0}
.tt-growth-copy small{font-size:10px;letter-spacing:.06em;color:var(--ok,var(--accent-ink))}
.tt-growth-copy b{font-family:var(--font-serif);font-size:17px;font-variant-numeric:tabular-nums}
.tt-readouts{
  margin-top:11px;
  padding-top:10px;
  border-top:1px dashed var(--tt-edge);
  display:grid;
  gap:6px;
  min-width:0;
}
.tt-readouts-title{font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--fg-faint)}
.tt-readout{display:flex;align-items:center;flex-wrap:wrap;gap:5px;min-width:0}
.tt-readout b{font-family:var(--font-serif);font-size:13px;margin-right:2px}
.tt-stat{
  display:inline-flex;
  align-items:center;
  min-height:22px;
  padding:1px 7px;
  border:1px solid color-mix(in srgb,var(--tt-edge) 75%,transparent);
  border-radius:999px;
  background:var(--bg-elev);
  font-size:11px;
  color:var(--fg-muted);
  font-variant-numeric:tabular-nums;
}
.tt-stat-attr{color:color-mix(in srgb,var(--tt-brass) 78%,var(--fg))}
.tt-readout-empty{margin:9px 0 0;font-size:11px;color:var(--fg-faint);line-height:1.7}

@media(max-width:760px){
  .tabletop-stage{min-width:0;padding:12px;border-radius:14px}
  .tt-result-card{gap:11px;padding:11px;flex-wrap:wrap}
  .tt-die{width:62px;height:62px;border-radius:14px}
  .tt-die-number{font-size:27px}
  .tt-formula{gap:4px;padding:8px}
  .tt-term{flex:1 1 72px;min-width:0;padding:5px 7px}
  .tt-term em{font-size:17px}
  .tt-op{padding:0}
  .tt-readout{flex-wrap:wrap}
}
@media(prefers-reduced-motion:reduce){
  .tabletop-stage *{animation:none !important;transition:none !important}
  .tt-die{transform:none}
}
</style>
