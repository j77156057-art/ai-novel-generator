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
  /** upgrade3 模式体验：酒馆本回合的话题与桌边氛围（新回合才有；缺失不显示、不编造）。 */
  tavern?: TavernRound;
  /** upgrade3 模式体验：模拟的时段记录（旧回合没有 → 前端按 rounds 索引推导并标注旧数据）。 */
  simulation?: SimulationRound;
  /** upgrade3 模式体验：冒险三条路的走法/风险/赌注；仅当与 choices 恰好同长 3 时消费。 */
  choice_details?: ChoiceDetail[];
  /**
   * 可选的检定明细（例如 modifier / attribute / skill / dc_source）。
   * 后端新回合会落真实明细；旧回合缺席时不渲染、不由前端补算或编造修正值。
   */
  check_detail?: CheckDetail;
  changes?: StateChange[];
  /** upgrade2（U-C / UC5 + U-A / UA9）：回合里四段真实进度（老回合没有 → 不渲染）。 */
  progress?: RoundProgressStep[];
}

/** 检定明细：所有字段可选，只显示后端真的给了的。 */
export interface CheckDetail {
  modifier?: number;
  attribute?: string;
  skill?: string;
  total?: number;
  dc_source?: string;
  rules_source?: string;
  /** 规则引擎 `CheckResult.breakdown` 的落库形状（可选）。 */
  breakdown?: {
    attr_mod?: number;
    skill_mod?: number;
    total?: number;
    dc_source?: string;
    rules_source?: string;
    [key: string]: unknown;
  };
  /** 成功带来的技能成长（仅后端真的写回时才给）。 */
  growth?: {skill: string; from: number; to: number};
  [key: string]: unknown;
}

/** 酒馆回合的公开桌风信息（`round.tavern`）。 */
export interface TavernRound {
  topic?: string;
  atmosphere?: string;
}

/** 模拟回合的时段信息（`round.simulation`）。 */
export interface SimulationRound {
  period: number;
  total_periods: number;
  previous_state: string;
}

/** 冒险一条路的走法/风险/赌注（`round.choice_details[]`）。 */
export interface ChoiceDetail {
  approach: "direct"|"probe"|"detour";
  risk: "low"|"mid"|"high";
  stakes?: string;
}

/** `GET /theatre/{tid}/check-options?actor=...`：跑团可选属性/技能与本场规则。 */
export interface CheckOptionAttribute {
  name: string;
  value?: number;
  modifier?: number;
  missing?: boolean;
}

export interface CheckOptionSkill {
  name: string;
  rank?: number;
  modifier?: number;
  difficulty?: number;
}

export interface CheckOptions {
  actor: string;
  known_actor: boolean;
  rules_source: string;
  default_attribute?: string;
  default_skill?: string;
  difficulty_tier?: string;
  difficulty_offset?: number;
  attributes: CheckOptionAttribute[];
  skills: CheckOptionSkill[];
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
/** `POST /theatre/{tid}/preview-check` 的只读请求体（actor 必填，attribute/skill 可选）。 */
export interface CheckPreviewRequest {
  actor: string;
  attribute?: string;
  skill?: string;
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
  /** upgrade2 / U-C / UC8：会话级难度档（老响应可能省略，按 default）。 */
  difficulty?: PlayDifficulty;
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
  /** upgrade2 / U-C / UC8：四档难度（`default` 时不改变既有签名与 DC）。 */
  difficulty?: PlayDifficulty;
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
  /**
   * 跑团：只有作者**显式选择**了属性或技能才带这个键；默认「按规则默认」时不发送。
   * 后端也只认显式声明，不会把空串当成选择。
   */
  declare?: {tabletop: {attribute?: string; skill?: string}};
}
