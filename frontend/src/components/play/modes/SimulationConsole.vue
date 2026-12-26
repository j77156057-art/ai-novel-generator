<script setup lang="ts">
/**
 * 模拟经营「六时段仪表盘」：当前回合的专属第一视觉。
 *
 * - 时钟/时间轴：新回合用 `simulation.period/total_periods`（权威时段）；
 *   旧回合由 rounds 索引推导，界面明确写「旧记录按回合顺序」；
 * - 资源仪表与趋势只读 world_state.objects + accepted ledger 的结构化 qty；
 *   没有就明确空态，不估百分比、不画 rejected、不补零；
 * - 各时段记录展示 event、各角色行动、consequence；
 * - 顶层 state 由 TheatreView 通过 #state 插槽传入同一块 `.sim-state`（旧状态兜底保留）。
 */
import {computed} from "vue";
import type {SimulationPeriodView, SimulationTrendPoint, SimulationTrendSeries, SimulationView} from "@/utils/playSimulation";

const props = defineProps<{
  view: SimulationView;
}>();

const previousEmptyText = computed(() => {
  if (!props.view.hasRounds || props.view.hasPreviousState) return "";
  if (!props.view.authoritative) return "旧记录没有保存上一时段状态。";
  return props.view.period <= 1 ? "第一时段，没有上一时段状态。" : "上一时段没有留下状态记录。";
});

const endedText = computed(() => {
  if (!props.view.ended) return "";
  return props.view.authoritative ? "六个时段已走完" : "旧记录按回合顺序已到末段";
});

function periodStateLabel(period: SimulationPeriodView): string {
  if (period.state === "current") return "当前时段";
  if (period.state === "past") return period.hasRound ? "已推进" : "没有回合记录";
  return "尚未推进";
}

function periodAria(period: SimulationPeriodView): string {
  return `${period.label}，${periodStateLabel(period)}`;
}

function barHeight(series: SimulationTrendSeries, point: SimulationTrendPoint): string {
  if (!(series.maxQty > 0) || !(point.qty > 0)) return "0%";
  const ratio = Math.max(0, Math.min(1, point.qty / series.maxQty));
  return Math.max(6, Math.round(ratio * 100)) + "%";
}
</script>

<template>
  <section class="sim-console" data-testid="simulation-console" aria-label="模拟六时段仪表盘">
    <header class="sim-console-head">
      <div class="sim-head-copy">
        <div class="section-kicker">模拟 · 六时段沙盘</div>
        <h4 class="sim-title">时段仪表盘</h4>
        <p class="sim-lede">不扮演任何角色；只施加外部条件，然后把时间往前推一格。</p>
      </div>
      <div class="sim-clock" data-testid="simulation-clock" aria-live="polite">
        <small class="sim-clock-source">{{ view.sourceLabel || '尚未推进' }}</small>
        <b class="sim-clock-value">{{ view.label || '第 0 / 6 时段' }}</b>
        <span v-if="view.ended" class="sim-ended-badge" data-testid="simulation-ended">{{ endedText }}</span>
      </div>
    </header>

    <ol class="sim-timeline" data-testid="simulation-timeline" aria-label="六时段轴">
      <li
        v-for="period in view.periods"
        :key="period.period"
        class="sim-period"
        :class="['is-' + period.state, {legacy: period.legacy}]"
        :data-testid="'sim-period-' + period.period"
        :data-period="period.period"
        :data-state="period.state"
        :aria-current="period.state === 'current' ? 'step' : undefined"
        :aria-label="periodAria(period)"
      >
        <b>{{ period.period }}</b>
        <small>{{ period.authoritative ? '时段' : '段' }}</small>
      </li>
    </ol>
    <p v-if="view.legacy" class="sim-legacy-note" data-testid="simulation-legacy-note">
      旧记录按回合顺序：第 {{ view.period }} / {{ view.totalPeriods }} 段，由回合先后推导，非引擎时段记录。
    </p>

    <section class="sim-states" data-testid="simulation-state" aria-label="时段状态变化">
      <div class="sim-state-col sim-prev" data-testid="simulation-previous-state">
        <small class="sim-col-label">上一时段状态</small>
        <p v-if="view.hasPreviousState" class="sim-prev-text">{{ view.previousState }}</p>
        <p v-else class="sim-state-empty">{{ previousEmptyText }}</p>
      </div>
      <div class="sim-state-col sim-now" data-testid="simulation-current-state" aria-label="本时段状态">
        <slot name="state" />
      </div>
    </section>

    <section class="sim-resources" data-testid="simulation-resources" aria-label="资源仪表">
      <header class="sim-sec-head">
        <div>
          <div class="section-kicker">资源仪表</div>
          <h5>手里的东西，还剩多少</h5>
        </div>
        <small>只读世界状态 · 不估算容量、不填假百分比</small>
      </header>
      <div v-if="view.resources.length" class="sim-resource-grid">
        <article
          v-for="item in view.resources"
          :key="item.key"
          class="sim-resource"
          :class="{depleted: item.depleted, untracked: item.untracked}"
          data-testid="sim-resource"
          :data-kind="item.kind"
          :data-name="item.name"
          :data-state="item.stateLabel"
          :aria-label="`${item.kindLabel} ${item.name}：${item.qtyText}${item.depleted ? '，已耗尽' : ''}${item.untracked ? '，数量未跟踪' : ''}`"
        >
          <header class="sim-resource-head">
            <span class="sim-kind">{{ item.kindLabel }}</span>
            <b>{{ item.name }}</b>
            <small v-if="item.owner">{{ item.owner }}</small>
          </header>
          <div class="sim-resource-qty">
            <b data-testid="sim-resource-qty">{{ item.qtyText }}</b>
            <span v-if="item.depleted && !item.untracked" class="sim-badge is-danger" data-testid="sim-resource-depleted">已耗尽</span>
            <span v-if="item.untracked" class="sim-badge is-warn" data-testid="sim-resource-untracked">数量未跟踪</span>
            <span v-if="!item.untracked && !item.depleted" class="sim-badge">在册</span>
          </div>
          <p v-if="item.detailText" class="sim-resource-detail">{{ item.detailText }}</p>
        </article>
      </div>
      <p v-else class="sim-empty" data-testid="simulation-resources-empty">
        世界状态里还没有可追踪的资源或道具。
      </p>
    </section>

    <section class="sim-trend" data-testid="simulation-trend" aria-label="资源趋势">
      <header class="sim-sec-head">
        <div>
          <div class="section-kicker">资源趋势</div>
          <h5>账本里的数量变化</h5>
        </div>
        <small>只统计已生效（accepted）的结构化数量 · 被拒变化不计入</small>
      </header>

      <template v-if="view.trend.hasSeries">
        <div class="sim-trend-series" data-testid="trend-series-list">
          <article
            v-for="series in view.trend.series"
            :key="series.key"
            class="sim-series"
            data-testid="trend-series"
            :data-series="series.key"
          >
            <header class="sim-series-head">
              <b>{{ series.name }}</b>
              <small>{{ series.kindLabel }}<template v-if="series.unit"> · 单位 {{ series.unit }}</template> · 峰值 {{ series.maxQty }}</small>
            </header>
            <div class="sim-points" role="list" :aria-label="`${series.name} 的数量变化`">
              <div
                v-for="point in series.points"
                :key="point.key"
                class="sim-point"
                role="listitem"
                data-testid="trend-point"
                :data-period="point.period ?? ''"
                :data-qty="point.qty"
                :aria-label="`${point.periodLabel}：${point.qtyText}${point.beforeText ? '，由 ' + point.beforeText + ' 变为 ' + point.afterText : ''}`"
              >
                <div class="sim-point-bar" aria-hidden="true">
                  <i :style="{ height: barHeight(series, point) }"></i>
                </div>
                <b class="sim-point-qty">{{ point.qtyText }}</b>
                <small class="sim-point-period">{{ point.periodLabel }}</small>
                <small v-if="point.delta !== null" class="sim-point-delta" :class="{down: point.delta < 0}">
                  {{ point.deltaText }}
                </small>
                <small v-if="point.beforeText" class="sim-point-change">{{ point.beforeText }} → {{ point.afterText }}</small>
                <small v-if="point.reason" class="sim-point-reason">{{ point.reason }}</small>
              </div>
            </div>
          </article>
        </div>
        <p class="sim-note">每个点都是账本里真实出现的条目；没有记录的时段不补点，也不按 0 计。</p>
      </template>
      <p v-else class="sim-empty" data-testid="simulation-trend-empty">{{ view.trend.emptyText }}</p>

      <p class="sim-note">
        来源：world_state.ledger（accepted 且 after.qty 为数字的 item / resource 条目）。被拒的变化不画进趋势。
      </p>
    </section>

    <section class="sim-records-wrap" data-testid="simulation-records-wrap" aria-label="各时段记录">
      <header class="sim-sec-head">
        <div>
          <div class="section-kicker">各时段记录</div>
          <h5>事件、行动与后果</h5>
        </div>
        <small>每个有回合的时段；尚未推进的时段只留空位</small>
      </header>
      <ol class="sim-records" data-testid="simulation-records">
        <li
          v-for="period in view.periods"
          :key="'record-' + period.period"
          class="sim-record"
          :class="['is-' + period.state, {legacy: period.legacy}]"
          :data-testid="period.hasRound ? 'simulation-record' : 'simulation-record-empty'"
          :data-period="period.period"
        >
          <template v-if="period.hasRound">
            <header class="sim-record-head">
              <b>{{ period.label }}</b>
              <small v-if="period.legacy">{{ period.note }}</small>
              <span v-if="period.state === 'current'" class="sim-now">当前</span>
            </header>
            <p v-if="period.event" class="sim-record-event"><span>场记</span>{{ period.event }}</p>
            <ul v-if="period.moves.length" class="sim-moves">
              <li v-for="(move, i) in period.moves" :key="move.name + '-' + i">
                <b>{{ move.name }}<small v-if="move.isPlayer"> · 你</small></b>
                <span>{{ move.action }}</span>
                <span v-if="move.speech" class="sim-move-speech">「{{ move.speech }}」</span>
                <small v-if="move.leave" class="sim-move-left">已离场</small>
              </li>
            </ul>
            <p v-if="period.consequence" class="sim-record-consequence"><small>世界回应</small>{{ period.consequence }}</p>
          </template>
          <template v-else>
            <small>{{ period.label }} · {{ period.state === 'past' ? '没有留下回合记录' : '尚未推进' }}</small>
          </template>
        </li>
      </ol>
    </section>
  </section>
</template>

<style scoped>
.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.sim-console{
  position:relative;
  min-width:0;
  padding:18px;
  border:1px solid color-mix(in srgb,var(--border-strong) 50%,#3a6f88);
  border-radius:16px;
  background:
    linear-gradient(180deg,color-mix(in srgb,#3a6f88 11%,var(--bg-elev)),var(--bg-elev) 36%),
    repeating-linear-gradient(90deg,transparent 0 23px,color-mix(in srgb,#3a6f88 5%,transparent) 23px 24px);
  box-shadow:var(--shadow-sm);
  display:grid;
  gap:14px;
  overflow-wrap:anywhere;
}
.sim-console-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px 18px;flex-wrap:wrap;min-width:0}
.sim-head-copy{min-width:0;flex:1 1 250px}
.sim-title{margin:4px 0 0;font-family:var(--font-serif);font-size:23px;letter-spacing:.02em;color:var(--fg)}
.sim-lede{margin:5px 0 0;font-size:12px;line-height:1.75;color:var(--fg-muted);max-width:56ch}
.sim-clock{
  min-width:0;
  padding:8px 13px;
  border:1px solid var(--accent-line);
  border-radius:12px;
  background:color-mix(in srgb,var(--bg-elev) 80%,var(--accent-soft));
  display:grid;
  gap:1px;
  text-align:right;
  font-variant-numeric:tabular-nums;
}
.sim-clock-source{font-size:9px;letter-spacing:.14em;text-transform:uppercase;color:var(--accent-ink);font-weight:700}
.sim-clock-value{font-family:var(--font-serif);font-size:20px;letter-spacing:.02em;color:var(--fg)}
.sim-ended-badge{
  justify-self:end;
  margin-top:3px;
  padding:1px 8px;
  border-radius:999px;
  border:1px solid var(--warn);
  background:var(--warn-soft,#f8eedc);
  color:var(--warn);
  font-size:10px;
  font-weight:700;
}
.sim-timeline{
  list-style:none;
  display:grid;
  grid-template-columns:repeat(6,minmax(0,1fr));
  gap:5px;
  margin:0;
  padding:0;
  min-width:0;
}
.sim-period{
  min-width:0;
  display:grid;
  place-items:center;
  gap:0;
  padding:7px 3px;
  border:1px solid var(--border);
  border-radius:9px;
  background:var(--bg-sunken);
  color:var(--fg-muted);
  font-variant-numeric:tabular-nums;
  position:relative;
  overflow:hidden;
}
.sim-period b{font-family:var(--font-serif);font-size:17px;line-height:1.1}
.sim-period small{font-size:9px;letter-spacing:.06em;color:var(--fg-faint)}
.sim-period.is-past{border-color:color-mix(in srgb,var(--accent-line) 70%,var(--border));background:color-mix(in srgb,var(--accent-soft) 56%,var(--bg-sunken));color:var(--accent-ink)}
.sim-period.is-current{
  border-color:var(--accent);
  background:var(--accent-soft);
  color:var(--accent-ink);
  box-shadow:inset 0 0 0 1px var(--accent),0 5px 14px -10px var(--accent);
}
.sim-period.is-current b{color:var(--accent-ink)}
.sim-period.is-current small{color:var(--accent-ink);font-weight:700}
.sim-period.is-future{border-style:dashed;opacity:.78}
.sim-period.is-future b{color:var(--fg-faint)}
.sim-legacy-note{
  margin:-5px 0 0;
  padding:6px 9px;
  border:1px dashed var(--accent-line);
  border-radius:8px;
  font-size:11px;
  line-height:1.7;
  color:var(--accent-ink);
  background:color-mix(in srgb,var(--accent-soft) 55%,transparent);
}
.sim-states{
  display:grid;
  grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);
  gap:8px;
  min-width:0;
}
.sim-state-col{
  min-width:0;
  padding:10px 11px;
  border:1px solid var(--border);
  border-radius:11px;
  background:var(--bg-sunken);
}
.sim-state-col.sim-now{background:color-mix(in srgb,var(--accent-soft) 54%,var(--bg-elev));border-color:var(--accent-line)}
.sim-col-label,.sim-state-col :slotted(.sim-state > small){
  display:block;
  font-size:9px;
  letter-spacing:.12em;
  text-transform:uppercase;
  color:var(--fg-faint);
}
.sim-prev-text,.sim-state-empty{margin:5px 0 0;font-size:13px;line-height:1.85;color:var(--fg);white-space:pre-line}
.sim-state-empty{margin:5px 0 0;color:var(--fg-faint);font-size:11.5px}
.sim-sec-head{display:flex;align-items:flex-end;justify-content:space-between;gap:5px 12px;flex-wrap:wrap;margin-bottom:7px}
.sim-sec-head h5{margin:3px 0 0;font-family:var(--font-serif);font-size:16px;color:var(--fg)}
.sim-sec-head>small{font-size:10px;color:var(--fg-faint);line-height:1.6}
.sim-resources,.sim-trend,.sim-records-wrap{min-width:0;padding-top:1px}
.sim-resource-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:8px;min-width:0}
.sim-resource{
  min-width:0;
  padding:9px 10px;
  border:1px solid var(--border);
  border-radius:10px;
  background:var(--bg-elev);
  display:grid;
  gap:4px;
  box-shadow:var(--shadow-sm);
}
.sim-resource.depleted{border-color:color-mix(in srgb,var(--warn) 48%,var(--border));background:color-mix(in srgb,var(--warn-soft,#f8eedc) 44%,var(--bg-elev))}
.sim-resource.untracked{border-style:dashed}
.sim-resource-head{display:flex;align-items:center;flex-wrap:wrap;gap:5px;min-width:0}
.sim-resource-head b{font-family:var(--font-serif);font-size:14px;min-width:0}
.sim-resource-head small{font-size:10px;color:var(--fg-muted);margin-left:auto}
.sim-kind{font-size:9px;padding:1px 5px;border-radius:4px;background:var(--accent-soft);color:var(--accent-ink);flex:none}
.sim-resource-qty{display:flex;align-items:center;flex-wrap:wrap;gap:5px;min-width:0}
.sim-resource-qty b{font-family:var(--font-serif);font-size:22px;line-height:1.25;font-variant-numeric:tabular-nums;color:var(--fg)}
.sim-badge{
  display:inline-flex;
  align-items:center;
  min-height:20px;
  padding:0 6px;
  border-radius:999px;
  border:1px solid var(--border);
  background:var(--bg-sunken);
  color:var(--fg-muted);
  font-size:9px;
  font-weight:600;
}
.sim-badge.is-danger{color:var(--warn);border-color:color-mix(in srgb,var(--warn) 50%,var(--border));background:var(--warn-soft,#f8eedc)}
.sim-badge.is-warn{color:var(--warn);border-color:var(--warn);border-style:dashed}
.sim-resource-detail{margin:0;font-size:10.5px;line-height:1.6;color:var(--fg-muted)}
.sim-empty{
  margin:0;
  padding:12px;
  border:1px dashed var(--border-strong);
  border-radius:10px;
  background:var(--bg-sunken);
  color:var(--fg-muted);
  font-size:12px;
  line-height:1.75;
}
.sim-note{margin:6px 0 0;font-size:10px;line-height:1.65;color:var(--fg-faint)}
.sim-trend-series{display:grid;gap:8px;min-width:0}
.sim-series{
  min-width:0;
  padding:9px 11px;
  border:1px solid var(--border);
  border-radius:11px;
  background:var(--bg-sunken);
}
.sim-series-head{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 8px;margin-bottom:6px}
.sim-series-head b{font-family:var(--font-serif);font-size:14px}
.sim-series-head small{font-size:10px;color:var(--fg-faint);font-variant-numeric:tabular-nums}
.sim-points{display:flex;align-items:flex-end;flex-wrap:wrap;gap:8px;min-width:0}
.sim-point{
  flex:1 1 92px;
  min-width:72px;
  max-width:210px;
  padding:6px 7px;
  border:1px solid var(--border);
  border-radius:8px;
  background:var(--bg-elev);
  display:grid;
  gap:1px;
  min-inline-size:0;
}
.sim-point-bar{
  height:34px;
  display:flex;
  align-items:flex-end;
  justify-content:center;
  border-bottom:1px solid var(--border);
  margin-bottom:3px;
}
.sim-point-bar i{
  display:block;
  width:min(26px,52%);
  min-height:2px;
  border-radius:4px 4px 2px 2px;
  background:linear-gradient(180deg,color-mix(in srgb,var(--accent) 70%,#8fc8de),var(--accent));
  transition:height var(--dur-3,320ms) var(--ease-out,cubic-bezier(.25,1,.5,1));
}
.sim-point-qty{font-family:var(--font-serif);font-size:13px;font-variant-numeric:tabular-nums;color:var(--fg);white-space:nowrap}
.sim-point-period{font-size:10px;color:var(--fg-muted);line-height:1.5}
.sim-point-delta{font-size:10px;font-weight:700;color:var(--ok,var(--accent-ink));font-variant-numeric:tabular-nums}
.sim-point-delta.down{color:var(--warn)}
.sim-point-change{font-size:9.5px;color:var(--fg-faint);line-height:1.5}
.sim-point-reason{font-size:9.5px;color:var(--fg-faint);line-height:1.5}
.sim-records{list-style:none;margin:0;padding:0;display:grid;gap:7px;min-width:0}
.sim-record{
  min-width:0;
  padding:9px 11px;
  border:1px solid var(--border);
  border-radius:10px;
  background:var(--bg-elev);
  font-size:12px;
  line-height:1.7;
}
.sim-record.is-current{border-color:var(--accent-line);background:color-mix(in srgb,var(--accent-soft) 30%,var(--bg-elev))}
.sim-record.is-past{background:var(--bg-sunken)}
.sim-record.is-future{border-style:dashed;background:transparent;color:var(--fg-faint)}
.sim-record-head{display:flex;align-items:center;flex-wrap:wrap;gap:5px 8px}
.sim-record-head b{font-family:var(--font-serif);font-size:14px}
.sim-record-head small{font-size:9.5px;color:var(--fg-faint);letter-spacing:.04em}
.sim-now{
  padding:1px 7px;
  border-radius:999px;
  border:1px solid var(--accent-line);
  background:var(--accent-soft);
  color:var(--accent-ink);
  font-size:9px;
  font-weight:700;
}
.sim-record-event{margin:3px 0 0;font-size:12px;line-height:1.8;color:var(--fg);font-style:italic;font-family:var(--font-serif);white-space:pre-line}
.sim-record-event span,.sim-record-consequence small{display:inline-block;margin-right:6px;padding:0 5px;border-radius:4px;background:var(--bg-sunken);color:var(--fg-faint);font-family:var(--font-sans);font-size:9px;font-style:normal;letter-spacing:.1em}
.sim-moves{list-style:none;margin:4px 0 0;padding:0;display:grid;gap:3px}
.sim-moves li{display:flex;flex-wrap:wrap;align-items:baseline;gap:3px 6px;min-width:0;font-size:11.5px;color:var(--fg)}
.sim-moves b{font-family:var(--font-serif);font-size:12px;flex:none}
.sim-moves b small{font-family:var(--font-sans);font-size:9px;color:var(--accent-ink);font-weight:400}
.sim-moves span{min-width:0}
.sim-move-speech{font-family:var(--font-serif);color:var(--fg-muted)}
.sim-move-left{font-size:9px;color:var(--fg-faint);border:1px solid var(--border);border-radius:999px;padding:0 5px}
.sim-record-consequence{margin:5px 0 0;padding-top:5px;border-top:1px dashed var(--border);font-size:12px;line-height:1.8;color:var(--fg);white-space:pre-line}
.sim-record-consequence small{display:block;background:none;padding:0;margin:0 0 1px;font-size:9px;letter-spacing:.12em;text-transform:uppercase}
@media(max-width:760px){
  .sim-console{min-width:0;padding:12px;border-radius:14px;gap:11px}
  .sim-console-head{gap:8px}
  .sim-clock{width:100%;text-align:left}
  .sim-ended-badge{justify-self:start}
  .sim-clock-value{font-size:18px}
  .sim-timeline{gap:3px}
  .sim-period{padding:6px 1px}
  .sim-period b{font-size:15px}
  .sim-period small{font-size:8px}
  .sim-states{grid-template-columns:minmax(0,1fr)}
  .sim-resource-grid{grid-template-columns:minmax(0,1fr)}
  .sim-point{flex:1 1 100%;max-width:none;min-width:0}
  .sim-points{gap:5px}
  .sim-sec-head>small{max-width:none}
  .sim-record{padding:8px 9px}
}
@media(prefers-reduced-motion:reduce){
  .sim-console *{animation:none !important;transition:none !important}
  .sim-point-bar i{transition:none !important}
}
</style>
