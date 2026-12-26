<script setup lang="ts">
/**
 * 酒馆「关系与桌风」面板：
 * - 公开关系卡：来自 world_state.objects.relationship + accepted ledger；
 * - rejected 不会出现在这里（由 playTavern.ts 过滤，组件只渲染推导结果）；
 * - 私下风向放独立的 <details>，标明「仅作者可见」，只展示有证据（quote/reason）的项。
 */
import type {TavernRelationsView} from "@/utils/playTavern";

const props = defineProps<{
  relations: TavernRelationsView;
}>();
</script>

<template>
  <section class="tavern-relations" data-testid="tavern-relations" aria-labelledby="tavern-relations-title">
    <header class="tr-head">
      <div>
        <div class="section-kicker">酒馆 · 桌风</div>
        <h4 id="tavern-relations-title" class="tr-title">关系与桌风</h4>
      </div>
      <p class="tr-lede">只记公开可观察的关系；未说出口的，只留在作者幕后。</p>
    </header>

    <div class="tr-public" data-testid="tavern-public-relations" aria-label="公开关系">
      <div class="tr-subhead">
        <small>公开关系</small>
        <span>{{ props.relations.publicRelations.length }} 项</span>
      </div>
      <div v-if="props.relations.publicRelations.length" class="tr-cards">
        <article
          v-for="rel in props.relations.publicRelations"
          :key="rel.target"
          class="tr-card"
          data-testid="tavern-relation"
          :data-target="rel.target"
          :data-changed="rel.changedThisRound ? 'true' : 'false'"
        >
          <header class="tr-card-head">
            <b>{{ rel.target }}</b>
            <span v-if="rel.changedThisRound" class="tr-now">本回合变化</span>
            <small v-if="rel.turnId" class="tr-turn">记录 #{{ rel.turnId }}</small>
          </header>
          <p class="tr-state">{{ rel.current }}</p>
          <p v-if="rel.reason" class="tr-reason">理由：{{ rel.reason }}</p>
          <details v-if="rel.acceptedChanges.length" class="tr-history" data-testid="tavern-relation-history">
            <summary>已生效的变化（{{ rel.acceptedChanges.length }}）</summary>
            <ul>
              <li
                v-for="change in rel.acceptedChanges"
                :key="change.turnId + '-' + change.seq + '-' + change.after"
              >
                <span v-if="change.before" class="tr-before">{{ change.before }}</span>
                <span v-if="change.before" aria-hidden="true"> → </span>
                <span class="tr-after">{{ change.after }}</span>
                <small v-if="change.reason"> · {{ change.reason }}</small>
                <small class="tr-turn">记录 #{{ change.turnId }}</small>
              </li>
            </ul>
          </details>
        </article>
      </div>
      <p v-else class="tr-empty" data-testid="tavern-relations-empty">尚无公开可观察的关系变化。</p>
      <p class="tr-note">公开关系只来自世界状态与已生效的引擎账本；未生效/被拒的变化不会出现在这里。</p>
    </div>

    <details class="tavern-private" data-testid="tavern-private-shifts">
      <summary>
        私下风向 <small>仅作者可见</small><span v-if="props.relations.privateShifts.length" class="tr-private-count"> · {{ props.relations.privateShifts.length }} 条</span>
      </summary>
      <p class="tr-private-note">以下来自本回合角色私下记忆，不是公开事实，也不会展示给其他角色。</p>
      <ul v-if="props.relations.privateShifts.length" class="tr-private-list">
        <li
          v-for="(shift, index) in props.relations.privateShifts"
          :key="index + '-' + shift.owner + '-' + shift.target"
          data-testid="tavern-private-shift"
        >
          <b>{{ shift.owner }}</b>
          <span>对 {{ shift.target || '某人' }} · {{ shift.direction || '未记方向' }}</span>
          <p v-if="shift.reason" class="tr-private-reason">缘由：{{ shift.reason }}</p>
          <blockquote v-if="shift.quote" class="tr-private-quote">「{{ shift.quote }}」</blockquote>
        </li>
      </ul>
      <p v-else class="tr-private-empty">本回没有带证据的私下风向。</p>
    </details>
  </section>
</template>

<style scoped>
.section-kicker{color:var(--accent-ink);font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.tavern-relations{
  min-width:0;
  padding:15px 16px;
  border:1px solid color-mix(in srgb,var(--border-strong) 50%,#c07845);
  border-radius:15px;
  background:
    radial-gradient(circle at 100% 0%,color-mix(in srgb,#d18a54 14%,transparent),transparent 48%),
    linear-gradient(140deg,var(--bg-elev),var(--bg-sunken));
  display:grid;
  gap:11px;
  overflow-wrap:anywhere;
}
.tr-head{display:flex;align-items:flex-end;justify-content:space-between;gap:6px 14px;flex-wrap:wrap}
.tr-title{margin:4px 0 0;font-family:var(--font-serif);font-size:19px;color:var(--fg)}
.tr-lede{margin:0;font-size:11.5px;line-height:1.7;color:var(--fg-muted);max-width:46ch}
.tr-public{display:grid;gap:8px;min-width:0}
.tr-subhead{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.tr-subhead small{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--fg-faint)}
.tr-subhead span{font-size:10px;color:var(--fg-faint)}
.tr-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:8px;min-width:0}
.tr-card{
  min-width:0;
  padding:10px 11px;
  border:1px solid var(--border);
  border-left:3px solid color-mix(in srgb,#c07845 62%,var(--border-strong));
  border-radius:10px;
  background:color-mix(in srgb,var(--bg-elev) 86%,#e2c09e);
  display:grid;
  gap:4px;
}
.tr-card[data-changed="true"]{border-left-color:var(--accent);box-shadow:0 6px 16px -14px #3b2412}
.tr-card-head{display:flex;align-items:center;flex-wrap:wrap;gap:5px 8px;min-width:0}
.tr-card-head b{font-family:var(--font-serif);font-size:15px}
.tr-now{
  display:inline-flex;
  align-items:center;
  min-height:20px;
  padding:0 7px;
  border-radius:999px;
  border:1px solid var(--accent-line);
  background:var(--accent-soft);
  color:var(--accent-ink);
  font-size:9px;
  font-weight:700;
  letter-spacing:.06em;
}
.tr-turn{font-size:9px;color:var(--fg-faint);margin-left:auto;white-space:nowrap}
.tr-state{margin:1px 0 0;font-size:14px;line-height:1.75;color:var(--fg);white-space:pre-line}
.tr-reason{margin:0;font-size:11px;line-height:1.7;color:var(--fg-muted)}
.tr-history{border:0;border-top:1px dashed var(--border);margin-top:2px;padding-top:2px}
.tr-history summary{padding:5px 0;font-size:10.5px;color:var(--fg-muted);font-weight:500}
.tr-history ul{list-style:none;margin:0;padding:0 0 2px;display:grid;gap:4px}
.tr-history li{font-size:11px;line-height:1.7;color:var(--fg-muted);min-width:0;overflow-wrap:anywhere}
.tr-before{text-decoration:line-through;color:var(--fg-faint)}
.tr-after{color:var(--fg);font-weight:600}
.tr-history .tr-turn{margin-left:4px}
.tr-empty{
  margin:0;
  padding:12px;
  border:1px dashed var(--border-strong);
  border-radius:10px;
  background:var(--bg-sunken);
  color:var(--fg-muted);
  font-size:12px;
  line-height:1.7;
}
.tr-note{margin:0;font-size:10.5px;line-height:1.7;color:var(--fg-faint)}
.tavern-private{
  border:1px solid color-mix(in srgb,var(--border-strong) 60%,#c07845);
  border-radius:11px;
  padding:0 12px;
  background:color-mix(in srgb,var(--bg-sunken) 84%,#e2b78c);
}
.tavern-private summary{padding:9px 0;font-size:12px;color:var(--fg);font-weight:600}
.tavern-private summary small{
  margin-left:6px;
  padding:1px 6px;
  border-radius:999px;
  border:1px solid var(--accent-line);
  background:var(--accent-soft);
  color:var(--accent-ink);
  font-size:9px;
  font-weight:600;
  white-space:nowrap;
}
.tr-private-count{font-size:10px;color:var(--fg-muted);font-weight:400}
.tavern-private[open]{padding-bottom:11px}
.tr-private-note{margin:0 0 7px;font-size:10.5px;line-height:1.7;color:var(--fg-muted)}
.tr-private-list{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.tr-private-list li{
  min-width:0;
  padding:8px 10px;
  border-left:2px solid var(--accent-line);
  border-radius:0 8px 8px 0;
  background:color-mix(in srgb,var(--bg-elev) 74%,transparent);
  font-size:12px;
  line-height:1.75;
  color:var(--fg);
}
.tr-private-list b{font-family:var(--font-serif);font-size:13px;margin-right:4px}
.tr-private-reason{margin:2px 0 0;font-size:11.5px;color:var(--fg-muted);white-space:pre-line}
.tr-private-quote{
  margin:5px 0 0;
  font-family:var(--font-serif);
  font-size:14px;
  line-height:1.8;
  color:var(--fg);
  white-space:pre-line;
}
.tr-private-empty{margin:0;font-size:11px;color:var(--fg-faint)}
@media(max-width:760px){
  .tavern-relations{min-width:0;padding:12px;border-radius:13px}
  .tr-head{gap:6px}
  .tr-lede{max-width:none}
  .tr-cards{grid-template-columns:minmax(0,1fr)}
  .tr-turn{margin-left:0}
  .tavern-private{padding:0 10px}
}
@media(prefers-reduced-motion:reduce){
  .tavern-relations *{animation:none !important;transition:none !important}
}
</style>
