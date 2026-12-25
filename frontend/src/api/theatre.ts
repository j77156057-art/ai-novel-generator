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
  /** upgrade2（U-C / UC5 + U-A / UA9）：回合里四段真实进度（老回合没有 → 不渲染）。 */
  progress?: RoundProgressStep[];
}

/** 回合里的一个进度段（`ms` 由后端 `perf_counter` 实测）。 */
export interface RoundProgressStep {
  step: number;
  key: string;
  label: string;
  ok: boolean;
  ms: number;
  count?: number;
}

/** 会话级难度档（upgrade2 / U-C / UC8）。 */
export type PlayDifficulty = "default" | "light" | "hard" | "brutal";

/** 不掷骰的成功概率预告（upgrade2 / U-C / UC7）。 */
export interface CheckPreview {
  difficulty: number;
  modifier: number;
  need: number;
  probability: number;
  risk: "low" | "mid" | "high";
}
export interface StateChange {
  kind: "scene"|"character"|"relationship"|"resource"|"rule"|"item";
  target: string;
  before?: string;
  after: string;
  reason?: string;
  // B11：结构化数量声明（全部可选；不填即自由文本，老数据零影响）。
  op?: "gain"|"lose"|"set"|null;
  qty?: number|null;
  unit?: string;
  owner?: string|null;
}

/** 世界状态聚合后的一个对象（后端 `play_world` 的唯一真相，前端不重算）。 */
export interface ObjectEntry {
  after: string | Record<string, unknown>;
  reason: string;
  turn_id: number;
  seq: number;
  origin?: string;
  origin_ref?: string;
  mixed?: boolean;
  depleted?: boolean;
}

export interface LedgerEntry {
  turn_id: number;
  seq: number;
  kind: string;
  target: string;
  before: string | Record<string, unknown> | null;
  after: string | Record<string, unknown>;
  reason: string;
  accepted: boolean;
  reject_reason: string;
}

/** `theatre_turn.payload["world_state"]`：一条分支上折叠出的当前状态。 */
export interface WorldState {
  version: string;
  objects: Partial<Record<StateChange["kind"], Record<string, ObjectEntry>>>;
  ledger?: LedgerEntry[];
  checkpoint?: number | null;
  turn_count?: number;
  dropped?: LedgerEntry[];
  /** B16：地图（新顶层键）；未启用地图时**不出这个键**。 */
  places?: WorldPlaces;
}

/** B16：地点节点（字段名照抄后端 snake_case）。 */
export interface PlaceNode {
  location: string; time: string; atmosphere: string; senses: string;
  card_id: number | null; neighbors: string[]; origin: string;
}

/** B16：一次移动的留痕（含被拒的）。 */
export interface MoveLog {
  turn_id: number; seq: number; to: string; origin_from: string;
  cost: number; reason: string; accepted: boolean; reject_reason: string;
}

/** B16：本分支的地图 + 当前位置 + 移动留痕。 */
export interface WorldPlaces {
  current: string | null;
  nodes: Record<string, PlaceNode>;
  moves: MoveLog[];
  spent: number;
  adjacency: string;
  budget: number | null;
  origin: string;
}

export type PlayGenre = "adventure"|"tabletop"|"simulation"|"theatre";

export interface PlayGenreSpec {
  genre: PlayGenre;
  label: string;
  description: string;
  modes: string[];
}

export interface PlayCheckpoint {
  turn_id: number;
  label: string;
  created_at: string;
}

/** 一局（`AssistantMessage(kind="play_session")`）。 */
export interface PlaySession {
  id: number;
  genre: PlayGenre | string;
  mode: string;
  title: string;
  root_id: number | null;
  status: "active"|"sealed";
  turn_count: number;
  last_turn_id: number | null;
  checkpoints: PlayCheckpoint[];
  created_at: string | null;
  sealed_at: string | null;
}

export interface PlayPartition {
  sessions: PlaySession[];
  genres: PlayGenreSpec[];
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
  /** B8：状态面板读引擎投影（后端唯一口径）；老行可能缺席。 */
  world_state?: WorldState;
}
export interface TheatreInput {
  request_id: string;
  opening?: Setting & {seats: Seat[]; continuity?:{source:number;keep:string[];plan_ids?:string[]}};
  parent_id?: number;
  event: string;
  player?: string;
  move?: Move;
}
