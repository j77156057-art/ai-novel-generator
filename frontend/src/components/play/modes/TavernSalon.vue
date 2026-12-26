<script setup lang="ts">
/**
 * 酒馆「桌边沙龙」：对白是第一视觉层。
 *
 * 只接收公开数据（event / moves / consequence / hook / 话题 / 氛围 / 在座名单），
 * 不接收幕后记忆或秘密，因此不可能把私下风向泄露到台前。
 * 有 speech 时大字呈现对白、动作降为辅助；没有 speech 时把动作/神态摆在主位。
 */
import {computed} from "vue";
import {characterSeal} from "@/utils/proceduralArt";

const props = defineProps<{
  event?: string;
  moves: {name: string; action: string; speech: string; leave?: boolean}[];
  player?: string | null;
  consequence?: string;
  hook?: string;
  topic?: string;
  atmosphere?: string;
  members?: {name: string}[];
}>();

const topic = computed(() => typeof props.topic === "string" ? props.topic.trim() : "");
const atmosphere = computed(() => typeof props.atmosphere === "string" ? props.atmosphere.trim() : "");
const event = computed(() => typeof props.event === "string" ? props.event.trim() : "");
const consequence = computed(() => typeof props.consequence === "string" ? props.consequence.trim() : "");
const hook = computed(() => typeof props.hook === "string" ? props.hook.trim() : "");
const moves = computed(() => Array.isArray(props.moves) ? props.moves : []);

const seated = computed(() => {
  const names: string[] = [];
  const add = (name: unknown) => {
    const value = typeof name === "string" ? name.trim() : "";
    if (value && !names.includes(value)) names.push(value);
  };
  for (const member of props.members || []) add(member?.name);
  for (const move of moves.value) add(move?.name);
  return names.map(name => ({
    name,
    spoke: moves.value.some(move => move.name === name && !!(move.speech || move.action)),
    isPlayer: props.player === name,
    left: moves.value.some(move => move.name === name && move.leave === true),
  }));
});

function seal(name: string): string {
  return characterSeal(name || "无名");
}
</script>

<template>
  <section class="tavern-salon" data-testid="tavern-salon" aria-label="酒馆桌边">
    <div class="salon-lanterns" aria-hidden="true"><i></i><i></i><i></i></div>

    <header class="salon-head">
      <div class="salon-head-copy">
        <div class="section-kicker">酒馆 · 灯影与桌边</div>
        <h4 class="salon-title">先听他们怎么说</h4>
        <p class="salon-lede">对白摆在前头；动作、神态和世界回声都退半步。</p>
      </div>
      <dl v-if="topic || atmosphere" class="salon-meta">
        <div v-if="topic" class="salon-meta-item">
          <dt>今晚的话题</dt>
          <dd data-testid="tavern-topic">{{ topic }}</dd>
        </div>
        <div v-if="atmosphere" class="salon-meta-item">
          <dt>桌边氛围</dt>
          <dd data-testid="tavern-atmosphere">{{ atmosphere }}</dd>
        </div>
      </dl>
    </header>

    <p v-if="event" class="salon-event" data-testid="tavern-event">
      <span>场记</span>{{ event }}
    </p>

    <ul v-if="seated.length" class="salon-seats" aria-label="桌边人物">
      <li
        v-for="seat in seated"
        :key="seat.name"
        class="salon-seat"
        :class="{speaking: seat.spoke, 'is-player': seat.isPlayer, 'is-left': seat.left}"
      >
        <span class="salon-seal" aria-hidden="true" v-html="seal(seat.name)"></span>
        <b>{{ seat.name }}</b>
        <small v-if="seat.isPlayer" class="salon-role">你扮演</small>
        <small v-else-if="seat.left" class="salon-role salon-gone">已离场</small>
        <small v-else-if="!seat.spoke" class="salon-role">未开口</small>
      </li>
    </ul>

    <div class="salon-dialogue" role="group" aria-label="桌边对白">
      <article
        v-for="(m, i) in moves"
        :key="m.name + '-' + i"
        class="salon-turn"
        :class="{'is-silent': !m.speech, 'is-left': m.leave}"
        :style="{'--n': i}"
      >
        <header class="salon-speaker">
          <span class="salon-seal" aria-hidden="true" v-html="seal(m.name)"></span>
          <b class="salon-name">{{ m.name }}</b>
          <small v-if="m.name === player" class="salon-role">你扮演</small>
          <small v-if="m.leave" class="salon-role salon-gone">已离场</small>
        </header>
        <blockquote v-if="m.speech" class="salon-speech">{{ m.speech }}</blockquote>
        <p v-else class="salon-gesture" data-testid="tavern-gesture">
          <small>动作 / 神态</small>{{ m.action || '没有留下台词或动作。' }}
        </p>
        <p v-if="m.speech && m.action" class="salon-action">
          <small>动作</small>{{ m.action }}
        </p>
      </article>
    </div>
    <p v-if="!moves.length" class="salon-empty">这一回没有人开口，也没有留下动作。</p>

    <section v-if="consequence" class="salon-echo" data-testid="tavern-consequence" aria-label="世界回声">
      <small>世界回声</small>
      <p>{{ consequence }}</p>
    </section>
    <section v-if="hook" class="salon-hush" data-testid="tavern-hook" aria-label="桌边未说出口">
      <small>桌边未说出口</small>
      <p>{{ hook }}</p>
    </section>
  </section>
</template>

<style scoped>
.section-kicker{color:#e7b57c;font-size:10px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.tavern-salon{
  position:relative;
  min-width:0;
  overflow:hidden;
  padding:20px 20px 16px;
  border:1px solid #5c3b2a;
  border-radius:18px;
  color:#f7e8d3;
  background:
    radial-gradient(circle at 12% -6%,rgba(255,196,120,.34),transparent 40%),
    radial-gradient(circle at 88% 8%,rgba(224,128,86,.18),transparent 36%),
    linear-gradient(155deg,#2b1b16 0%,#3b251c 52%,#20130f 100%);
  box-shadow:0 16px 34px -26px #000,inset 0 0 0 1px rgba(255,214,160,.06);
  overflow-wrap:anywhere;
}
.salon-lanterns{position:absolute;inset:0 0 auto 0;height:0;pointer-events:none}
.salon-lanterns i{
  position:absolute;
  top:8px;
  width:12px;
  height:12px;
  border-radius:50%;
  background:radial-gradient(circle at 40% 35%,#ffe2a6,#e59e52 55%,rgba(229,158,82,0) 74%);
  box-shadow:0 0 22px 10px rgba(255,196,120,.24);
  opacity:.86;
  animation:lantern-flicker 4.2s ease-in-out infinite;
}
.salon-lanterns i:nth-child(1){left:11%}
.salon-lanterns i:nth-child(2){left:44%;top:14px;animation-delay:-1.3s;opacity:.68}
.salon-lanterns i:nth-child(3){right:12%;animation-delay:-2.4s}
.salon-head{
  position:relative;
  display:flex;
  align-items:flex-end;
  justify-content:space-between;
  gap:12px 18px;
  flex-wrap:wrap;
  min-width:0;
}
.salon-head-copy{min-width:0;flex:1 1 240px}
.salon-title{
  margin:5px 0 0;
  font-family:var(--font-serif);
  font-size:clamp(22px,2.6vw,28px);
  letter-spacing:.03em;
  color:#fff4e2;
  font-weight:700;
}
.salon-lede{margin:5px 0 0;font-size:12px;line-height:1.7;color:#d9bb9a;max-width:48ch}
.salon-meta{
  display:flex;
  flex-wrap:wrap;
  gap:7px;
  margin:0;
  min-width:0;
  max-width:100%;
}
.salon-meta-item{
  min-width:0;
  max-width:100%;
  padding:6px 10px;
  border:1px solid rgba(255,205,146,.25);
  border-radius:10px;
  background:rgba(16,8,5,.34);
}
.salon-meta-item dt{font-size:9px;letter-spacing:.14em;text-transform:uppercase;color:#d7a26d}
.salon-meta-item dd{margin:2px 0 0;font-size:12px;line-height:1.65;color:#fae7ce;font-weight:600}
.salon-event{
  position:relative;
  margin:12px 0 0;
  padding:7px 11px;
  border-left:2px solid rgba(255,205,146,.45);
  border-radius:0 9px 9px 0;
  background:rgba(15,8,5,.3);
  color:#e9cfae;
  font-size:12.5px;
  line-height:1.8;
  font-style:italic;
  font-family:var(--font-serif);
}
.salon-event span{
  display:inline-block;
  margin-right:8px;
  padding:0 5px;
  border-radius:4px;
  background:rgba(255,205,146,.14);
  color:#e7b57c;
  font-size:9px;
  font-style:normal;
  letter-spacing:.12em;
  text-transform:uppercase;
}
.salon-seats{
  list-style:none;
  display:flex;
  flex-wrap:wrap;
  gap:6px 8px;
  margin:13px 0 0;
  padding:0;
  min-width:0;
}
.salon-seat{
  display:inline-flex;
  align-items:center;
  gap:6px;
  min-width:0;
  max-width:100%;
  padding:3px 9px 3px 4px;
  border:1px solid rgba(255,205,146,.18);
  border-radius:999px;
  background:rgba(16,8,5,.28);
  color:#ecd4b7;
  font-size:11px;
  opacity:.72;
}
.salon-seat.speaking{opacity:1;border-color:rgba(255,205,146,.42)}
.salon-seat.is-player{border-color:#e9b374;color:#ffe9c8}
.salon-seat.is-left{opacity:.5;text-decoration:line-through}
.salon-seat b{font-family:var(--font-serif);font-size:12px;white-space:nowrap}
.salon-role{
  display:inline-flex;
  align-items:center;
  min-height:18px;
  padding:0 6px;
  border-radius:999px;
  border:1px solid rgba(255,205,146,.3);
  color:#f2c894;
  font-size:9px;
  line-height:1.4;
  white-space:nowrap;
}
.salon-role.salon-gone{color:#c9a98b;border-color:rgba(255,205,146,.16)}
.salon-seal{
  display:grid;
  place-items:center;
  width:26px;
  height:26px;
  flex:none;
  border-radius:46% 52% 48% 54%;
  overflow:hidden;
  background:#4a2b1e;
  box-shadow:0 0 0 1px rgba(255,205,146,.22);
}
.salon-seal :deep(svg){width:100%;height:100%;display:block}
.salon-dialogue{
  position:relative;
  display:grid;
  gap:4px;
  margin-top:14px;
  padding-top:14px;
  border-top:1px solid rgba(255,205,146,.16);
  min-width:0;
}
.salon-turn{
  position:relative;
  min-width:0;
  padding:12px 4px 14px 14px;
  border-left:2px solid rgba(255,205,146,.22);
  animation:salon-enter var(--dur-3,320ms) var(--ease-standard,cubic-bezier(.2,.7,.2,1)) both;
  animation-delay:calc(var(--n,0) * 70ms);
}
.salon-turn + .salon-turn{border-top:1px dashed rgba(255,205,146,.12)}
.salon-turn.is-silent{border-left-style:dashed;border-left-color:rgba(255,205,146,.34)}
.salon-turn.is-left{border-left-color:rgba(255,175,150,.42)}
.salon-speaker{display:flex;align-items:center;flex-wrap:wrap;gap:6px;min-width:0}
.salon-name{font-family:var(--font-serif);font-size:14px;letter-spacing:.04em;color:#f6d9b5}
.salon-speech{
  margin:9px 0 0;
  padding:0;
  border:0;
  font-family:var(--font-serif);
  font-size:clamp(22px,2.5vw,30px);
  line-height:1.68;
  letter-spacing:.01em;
  color:#fff6e7;
  white-space:pre-line;
  text-wrap:pretty;
}
.salon-speech:before{content:"「";color:#dba66b}
.salon-speech:after{content:"」";color:#dba66b}
.salon-gesture{
  margin:8px 0 0;
  padding:0;
  font-family:var(--font-serif);
  font-size:clamp(18px,2vw,23px);
  line-height:1.72;
  color:#f0d9bc;
  white-space:pre-line;
}
.salon-gesture small,.salon-action small{
  display:inline-block;
  margin-right:7px;
  padding:0 5px;
  border-radius:4px;
  border:1px solid rgba(255,205,146,.18);
  color:#c99d6e;
  font-family:var(--font-sans);
  font-size:9px;
  font-weight:600;
  letter-spacing:.1em;
  vertical-align:2px;
  white-space:nowrap;
}
.salon-action{
  margin:8px 0 0;
  font-size:12.5px;
  line-height:1.8;
  color:#cfb18f;
}
.salon-empty{
  margin:12px 0 0;
  padding:12px;
  border:1px dashed rgba(255,205,146,.22);
  border-radius:10px;
  color:#d9bb9a;
  font-size:12px;
}
.salon-echo{
  margin-top:14px;
  padding:11px 13px;
  border:1px solid rgba(255,205,146,.13);
  border-radius:11px;
  background:rgba(12,7,5,.28);
}
.salon-echo small,.salon-hush small{
  display:block;
  font-size:9px;
  letter-spacing:.16em;
  text-transform:uppercase;
  color:#c79a6a;
}
.salon-echo p{margin:4px 0 0;font-size:13px;line-height:1.9;color:#e3c8a7;white-space:pre-line}
.salon-hush{
  margin-top:10px;
  padding-top:9px;
  border-top:1px dashed rgba(255,205,146,.18);
}
.salon-hush p{
  margin:4px 0 0;
  font-family:var(--font-serif);
  font-size:15px;
  line-height:1.85;
  color:#d7b58d;
  white-space:pre-line;
}
@keyframes salon-enter{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:translateY(0)}}
@keyframes lantern-flicker{0%,100%{opacity:.86}50%{opacity:.62}}
@media(max-width:760px){
  .tavern-salon{min-width:0;padding:15px 13px 13px;border-radius:15px}
  .salon-head{gap:9px}
  .salon-meta{width:100%}
  .salon-meta-item{flex:1 1 100%}
  .salon-turn{padding:10px 2px 12px 10px}
  .salon-speech{font-size:22px;line-height:1.7}
  .salon-gesture{font-size:19px}
  .salon-seat b{white-space:normal}
  .salon-event{font-size:12px}
  .salon-echo p{font-size:12.5px}
  .salon-hush p{font-size:14px}
}
@media(prefers-reduced-motion:reduce){
  .salon-turn,.salon-lanterns i{animation:none !important}
  .tavern-salon *{transition:none !important}
}
</style>
