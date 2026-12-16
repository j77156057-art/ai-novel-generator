export interface TheatreCard {
  key: string;
  version: string;
  name: string;
  source: string;
  debut: number;
  profile: Record<string, string>;
}
export interface Seat {
  key: string;
  version: string;
  goal: string;
  secret: string;
  boundary: string;
}
export type CastMember = Seat & TheatreCard;
export interface Shift {
  target: string;
  direction: "靠近"|"戒备"|"疏远"|"动摇";
  quote: string;
  reason: string;
}
export interface SceneSource {
  id: number;
  chapter: number;
  place: string;
}
export interface Recollection {
  id: string;
  turn: number;
  chapter: number;
  place: string;
  owner: string;
  card: string;
  version: string;
  kind: "action"|"outcome"|"shift"|"intent"|"belief";
  text: string;
  target?: string;
  direction?: Shift["direction"];
  quote?: string;
  evidence_turn?: number;
}
export interface TheatrePlan {
  id: string;
  owner: string;
  card: string;
  version: string;
  horizon: number;
  objective: string;
  next_action: string;
  trigger: string;
  risk: string;
  signal: string;
}
export interface TheatreRecord {
  id: number;
  root: number;
  parent_id: number | null;
  previous_id?: number | null;
  chapter?: number | null;
  place: string;
  number: number;
  hook: string;
  end: boolean;
  mode?: "scene"|"adventure"|"tavern"|"tabletop"|"simulation";
}
export interface Lobby {
  title: string;
  short: boolean;
  cards: TheatreCard[];
  places: string[];
  history: TheatreRecord[];
  before: number | null;
  limit: number;
  card_inventory?: {kind: string; label: string; total: number; enabled: number}[];
  engine?: {label: string; model: string; provider: string; is_fallback: boolean; ready: boolean};
}
export interface Move {
  action: string;
  speech: string;
  leave: boolean;
}
export interface Round {
  id: number;
  event: string;
  player: string | null;
  moves: (Move & {name: string})[];
  memories: {name: string; belief: string; intent: string; shift?: Shift}[];
  consequence: string;
  hook: string;
  end: boolean;
  reason: string;
  choices?: string[];
  state?: string;
  check?: {roll:number; difficulty:number; success:boolean};
  changes?: StateChange[];
}
export interface StateChange {
  kind: "scene"|"character"|"relationship"|"resource"|"rule"|"item";
  target: string;
  before?: string;
  after: string;
  reason?: string;
}
interface Setting {
  chapter: number;
  place: string;
  conflict: string;
  mode?: "scene"|"adventure"|"tavern"|"tabletop"|"simulation";
  engine_cards?: EngineCard[];
}
export interface EngineCard {
  id: number;
  kind: string;
  title: string;
  fields: Record<string, string>;
}
export interface Performance {
  summary: TheatreRecord;
  scene: Setting & {cast: CastMember[]; previous?:SceneSource; retained?:Recollection[]; plans?:TheatrePlan[]};
  recollections?: Recollection[];
  plans?: TheatrePlan[];
  rounds: Round[];
}
export interface TheatreInput {
  request_id: string;
  opening?: Setting & {seats: Seat[]; continuity?:{source:number;keep:string[];plan_ids?:string[]}};
  parent_id?: number;
  event: string;
  player?: string;
  move?: Move;
}
