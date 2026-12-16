export interface StoryPlan {
  overview: {premise:string; synopsis:string; ending:string};
  volumes: {title:string; start:number; end:number; goal:string; turn:string}[];
  timeline: {chapter:number; time:string; cause:string; event:string; tension:number}[];
  characters: {name:string; debut:number; desire:string; motive:string; flaw:string; change:string}[];
  threads: {question:string; plant:number; clue:string; echo:number; escalation:string; resolve:number; answer:string; evidence:string[]}[];
}
export type Section = keyof StoryPlan;
export const sections:Record<Section,string> = {
  overview:"全书概况", volumes:"分卷推进", timeline:"时间线", characters:"人物弧光", threads:"伏笔与回收",
};
export type Mode = "discuss"|"draft"|"manual";
export interface StoryReview {result:"resolved"|"partial"|"unresolved"; reason:string; quote:string}
export interface StoryCheck {
  state:"missing"|"ambiguous"|"matched"|"check"|"oversized"; hits:string[]; chapter:number; question:string; review:StoryReview|null;
  task?:"pending"|"running"|"waiting"|"failed"|"done"; attempts?:number; error?:string;
}
export interface StoryEdge {source:number;target:number;reason:string}
export interface ReaderVote {chapter:number;version:string;reader:string;pace:"slow"|"right"|"fast";anticipation:number;note:string}
export interface ReaderStat {chapter:number;count:number;anticipation:number;slow:number;right:number;fast:number;notes:string[]}
export interface StoryHistory {
  parent_id?:number|null; draft_id?:number|null; changed?:Section[]; restart?:boolean;
  id:number; message:string; mode:Mode; section:Section|null; applied_at:string|null; created_at:string;
}
export interface StoryRoom {
  automation?:{enabled:boolean;revision:number};links?:StoryEdge[];link_revision?:number;readers?:ReaderStat[];
  title:string; base:string; active:number|null; checks:StoryCheck[]; history:StoryHistory[]; before:number|null;
}
export interface StoryTurn extends Omit<StoryHistory,"created_at"> {
  audit?:StoryAudit|null;
  trial?:{label:string;before:string;after:string;why:string;cost:string};
  links?:StoryEdge[];
  parent_id:number|null; base:string; memo:string; plan:StoryPlan|null; changed:Section[]; restart:boolean;
  conversation:{id:number; message:string; answer:string}[];
}
export interface StoryRequest {
  request_id:string; parent_id?:number; mode:Mode; section?:Section; plan?:StoryPlan; message:string; base:string; restart:boolean;
}

interface Original {label:string;text:string}
export interface EditorNote {title:string;why:string;category:string;target:string;original:Original}
export interface EditorFinding extends EditorNote {
  evidence:{ref:string;label:string;quote:string}[];
  options:{title:string;cost:string;replacement:string}[];
}
export interface StoryAudit {
  revision:string; structural:EditorNote[]; strength:string|null;
  findings:EditorFinding[]; preserve:Record<string,Original>;
}
