import type { Performance, Round, TheatreCard } from "@/api/theatre";

export const profileLabels: Record<string,string> = {
  identity:"身份", alias:"称呼", appearance:"外貌", personality:"性格", motivation:"动机",
  speech:"声音", status:"近况", relations:"关系", taboo:"禁忌", notes:"备注", motive:"缘由", flaw:"弱点",
};

export function groupCards(cards: TheatreCard[]) {
  const groups = new Map<string,TheatreCard[]>();
  for (const card of cards) {
    const key = card.name.toLowerCase();
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(card);
  }
  return [...groups.values()];
}

function publicLines(r:Round) {
  return [...(r.event ? [r.event] : []),
    ...r.moves.map(m=>m.name+"　"+m.action+(m.speech ? "「"+m.speech+"」" : "")+(m.leave ? "（离场）" : "")),
    r.consequence];
}

export function comparison(a:Performance, b:Performance) {
  const previous = a.rounds.at(-2);
  if (!previous || b.summary.parent_id!==previous.id || a.summary.id===b.summary.id) {
    throw new Error("请选择从同一回合分出的两个版本");
  }
  return [
    "只讨论这两种互斥的走向。谁的选择更符合人物动机？比较各自的代价、对关系的影响和下一章的悬念，先不要合并或改稿。",
    "第 "+a.scene.chapter+" 章 · "+a.scene.place,a.scene.conflict,"分歧前："+previous.consequence,
    "", "走向甲", ...publicLines(a.rounds.at(-1)!),
    "", "走向乙", ...publicLines(b.rounds.at(-1)!),
  ].join("\n");
}

// 只摘录作者所选回合的公开行动，不带推测、幕后判断、悬念或档案。
export function excerpt(performance: Performance, rounds: Round[]) {
  const {chapter, place, conflict} = performance.scene;
  const lines = [
    "只讨论以下候选场景，先核对原有设定和人物动机，再建议如何铺垫与收束。不要直接写入作品。",
    "第 " + chapter + " 章 · " + place, conflict,
  ];
  for (const r of rounds) {
    lines.push("", "第 " + (performance.rounds.findIndex(item=>item.id===r.id)+1) + " 回合", ...publicLines(r));
  }
  return lines.join("\n");
}
