import type {Recollection, TheatreCard} from "@/api/theatre";

export const memoryKinds = {
  action:"我的行动", outcome:"亲眼所见", shift:"关系变化", belief:"我的判断", intent:"未了心愿",
};
export function matchingCard(item:Pick<Recollection,"owner"|"card"|"version">, cast:TheatreCard[]) {
  return cast.some(c=>c.key===item.card && c.name===item.owner && c.version===item.version);
}

// 同一条分支上，按人物保留最近可见的后果和各段关系的最后一次变化。
// 主观猜想、未了心愿和旧台词须由作者自己决定。
export function suggestedMemories(items:Recollection[]) {
  const latest=new Map<string,Recollection>();
  for(const m of items) {
    if(m.kind==="outcome" || m.kind==="shift") {
      latest.set(JSON.stringify([m.owner,m.card,m.kind,m.target]),m);
    }
  }
  const counts=new Map<string,number>();
  const selected:string[]=[];
  for(const m of items.slice().reverse()) {
    if(selected.length>=48) break;
    const owner=JSON.stringify([m.owner,m.card]);
    const count=counts.get(owner) || 0;
    if(count<12 && latest.get(JSON.stringify([m.owner,m.card,m.kind,m.target]))===m) {
      selected.push(m.id);
      counts.set(owner,count+1);
    }
  }
  return selected;
}
