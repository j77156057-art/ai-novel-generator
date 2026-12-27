export interface StoryPlan {
  overview: {premise:string; synopsis:string; ending:string};
  volumes: {title:string; start:number; end:number; goal:string; turn:string}[];
  timeline: {chapter:number; time:string; cause:string; event:string; tension:number}[];
  characters: {name:string; debut:number; desire:string; motive:string; flaw:string; change:string; arc_checkpoints?:CharacterCheckpoint[]}[];
  relationships?: {left:string;right:string;initial_state:string;each_desire:string;dependency:string;tension:string;target_state:string;checkpoints:{chapter:number;pressure:string;choice:string;effect:string;cost:string}[]}[];
  threads: {question:string; plant:number; clue:string; echo:number; escalation:string; resolve:number; answer:string; evidence:string[]; echo_points?:ThreadEcho[]}[];
}
export interface CharacterCheckpoint {
  chapter:number; pressure:string; choice:string; cost:string; belief_before:string; belief_after:string;
  relationship_shift:string; spotlight:"primary"|"secondary"|"offscreen"; evidence:string[];
}
export interface ThreadEcho {
  chapter:number; escalation:string; interpretation_shift:string; reader_knows:string; character_knows:string; cost:string;
}
export type Section = keyof StoryPlan;
export const sections:Record<Section,string> = {
  overview:"全书概况", volumes:"分卷推进", timeline:"时间线", characters:"人物弧光", relationships:"人物关系", threads:"伏笔与回收",
};
export type Mode = "discuss"|"draft"|"manual" | "propose";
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
  canonical_change?:{counts?:Record<string,{added:number;removed:number;changed:number}>;chapter_ranges?:Record<string,number[][]>;examples?:{kind:string;action:string;label:string;before:string;after:string}[];omitted_examples?:number}|null;
  id:number; message:string; mode:Mode; section:Section|null; applied_at:string|null; created_at:string;
}
export interface StoryRoom {
  automation?:{enabled:boolean;revision:number};links?:StoryEdge[];link_revision?:number;readers?:ReaderStat[];
  deep_jobs?:DeepStoryJob[];
  canonical_plan?:{schema_version:string;plan_id:string;status:string;nodes?:unknown[];character_arcs?:unknown[];threads?:unknown[]}|null;
  chapter_outline_count:number;
  title:string; base:string; active:number|null; checks:StoryCheck[]; history:StoryHistory[]; before:number|null;
}
export interface SharedStoryFact {
  id:string; statement:string;
  anchors:{thread:number;chapter:number;stage:"plant"|"echo"|"resolve";quote:string}[];
  milestones:{chapter:number;kind:"hint"|"reader"|"character"|"public"|"consequence";character:string;note:string}[];
}
export interface BlueprintRepair {
  chapter:number; thread:number; issue:"early_reveal"|"missing_payoff";
  status:"applied"|"kept"|"author_locked"|"false_positive";
  quote:string; updated_quote?:string; reason:string; retryable?:boolean;
}
export interface StoryUncheckedWindow {
  key:string; kind?:string; thread?:number|null; window_start?:number|null;
  label:string; code?:string; error:string; attempts?:number;
}
export interface StoryPendingReview {
  blueprint_findings:number; unchecked_windows:StoryUncheckedWindow[];
  unchecked_count:number; fact_registry_issue:string|null; advisory_count:number;
}
export interface ChapterConsistencyFinding {
  finding_id:string;
  chapter:number;related_chapter:number|null;
  category:"character_name"|"timeline"|"countdown"|"event_continuity";
  finding_type:"hard_conflict"|"duplicate_event"|"identity_mismatch"|"needs_author_context";
  quote:string;related_quote:string;plan_reference:string;reason:string;suggestion:string;
}
export type ConsistencyDecisionKind="confirmed"|"false_positive"|"needs_context"|"deferred"|"repair_applied";
export interface ConsistencyDecision {decision:ConsistencyDecisionKind;note:string;updated_at:string}
export interface ConsistencyRepairReview {verdict:"resolves"|"unresolved"|"regresses";evidence:string;reason:string}
export interface ConsistencyRepairCandidate {
  chapter:number;source_fingerprint:string;candidate_entry:string;
  validation:unknown;review:ConsistencyRepairReview;status:"pending"|"applied"|"withdrawn";
  updated_at:string;applied_at?:string;stale:boolean;
}
export interface StoryTurn extends Omit<StoryHistory,"created_at"> {
  audit?:StoryAudit|null;
  /** C9：这一轮对话产出的提案（`mode="propose"` 才有）；只增不改。 */
  proposal?:import("./types").OutlineProposal|null;
  trial?:{label:string;before:string;after:string;why:string;cost:string};
  links?:StoryEdge[];
  parent_id:number|null; base:string; memo:string; plan:StoryPlan|null; changed:Section[]; restart:boolean;
  conversation:{id:number; message:string; answer:string}[];
  planning_pipeline?:{
    version:string;roles:string[];
    planning_profile?:string;
    story_web?:StoryWebSummary;
    findings:{severity:"high"|"medium"|"low";area:string;reference:string;issue:string;consequence:string;suggestion:string}[];
    chapter_outline:string[];chapter_outline_count:number;
    blueprint_findings?:{
      chapter:number;thread:number;question:string;due:number;
      issue:"early_reveal"|"missing_payoff";quote:string;reason:string;suggestion:string;
      basis_chapter?:number;basis_quote?:string;source?:"before_repair";
    }[];
    blueprint_author_review?:{
      chapter:number;thread:number;question:string;due:number;
      issue:"early_reveal"|"missing_payoff";quote:string;reason:string;suggestion:string;
      basis_chapter?:number;basis_quote?:string;source?:"before_repair";
    }[];
    chapter_consistency_findings?:ChapterConsistencyFinding[];
    consistency_source_fingerprint?:string;
    consistency_decisions?:Record<string,ConsistencyDecision>;
    consistency_repair_candidates?:Record<string,ConsistencyRepairCandidate>;
    blueprint_review_unchecked?:number;
    blueprint_unchecked_windows?:StoryUncheckedWindow[];
    fact_registry?:SharedStoryFact[];
    fact_registry_issue?:string;
    blueprint_repairs?:BlueprintRepair[];
  };
}
export interface StoryRequest {
  request_id:string; parent_id?:number; mode:Mode; section?:Section; plan?:StoryPlan; message:string; base:string; restart:boolean;
  /** Upgrade4：仅深度规划（/story-room/deep）使用；普通讨论不发送。 */
  planning_profile?:"classic"|"universal";
  planning_complexity?:"standard"|"intricate"|"maximal";
  protocol_version?:2|3;
}
export interface StoryWebSummary {
  version:number; profile:string; complexity:"standard"|"intricate"|"maximal";
  devices:string[]; layers:number; nested_layers:number; nodes:number;
  secrets:number; clues:number; promises:number; bonds:number; motifs:number;
  temporal_loop_required:boolean; web_hash:string;
}
export interface DeepStoryJob {
  job_id:number;status:"pending"|"running"|"success"|"failed";stage:string;error:string|null;
  can_resume:boolean;turn_id:number|null;request_id:string|null;
  pending_review?:StoryPendingReview|null;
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
