/**
 * 模式工坊 / 模式包局 API 类型（对应 backend/app/mode_packs/* 与 routers/mode_packs.py）。
 * 字段名严格照抄后端响应，不在前端拼造数值/结局/校验结论。
 */

export type ModePackStatus = "draft" | "enabled" | "disabled";
export type AttributeDisplay = "number" | "bar" | "badge";
export type SimulationStrategy = "mixed" | "random" | "ambitious";

export interface ModePackGroup {
  id: string;
  label: string;
  description?: string;
}

export interface ModePackAttribute {
  id: string;
  label: string;
  group: string;
  initial: number;
  min?: number;
  max?: number | null;
  display?: AttributeDisplay;
  unit?: string;
  labels?: Record<string, string>;
  description?: string;
}

export interface ModePackDerived {
  id: string;
  label: string;
  group: string;
  formula: string;
  min?: number | null;
  max?: number | null;
  display?: AttributeDisplay;
  unit?: string;
  labels?: Record<string, string>;
  description?: string;
}

export interface ModePackRequirement {
  when: string;
  message: string;
}

export interface ModePackEffect {
  target: string;
  add?: string;
  set?: string;
}

export interface ModePackOutcome {
  id: string;
  label: string;
  weight: string;
  effects: ModePackEffect[];
  flavor?: string;
}

export interface ModePackAction {
  id: string;
  label: string;
  description?: string;
  icon?: string;
  category?: string;
  requirements: ModePackRequirement[];
  effects: ModePackEffect[];
  outcomes: ModePackOutcome[];
}

export interface ModePackEnding {
  id: string;
  title: string;
  summary: string;
  when: string;
  tone: "good" | "bad" | "neutral";
}

export interface ModePackWriterProjection {
  focus: string[];
  max_events: number;
  instruction?: string;
  summary?: string;
}

export interface ModePackAutoplay {
  priority: string[];
  note?: string;
}

/** v2 权限声明：高风险能力当前运行时一律不支持（scripts/network/filesystem 恒为 false）。 */
export interface ModePackPermissions {
  custom_panels: boolean;
  rule_hooks: boolean;
  scripts: boolean;
  network: boolean;
  filesystem: boolean;
}

/** 声明式自定义面板：只选属性/派生指标 + 版式，不执行模板或脚本。 */
export interface ModePackPanelDef {
  id: string;
  title: string;
  subtitle?: string;
  style: "cards" | "bars";
  metrics: string[];
  footnote?: string;
}

/** 局部规则钩子（after_action）：DSL 条件 + 受限效果，不是任意脚本。 */
export interface ModePackHookDef {
  id: string;
  label: string;
  on: "after_action" | string;
  when: string;
  effects: ModePackEffect[];
  message?: string;
}

export interface ModePack {
  schema_version: string;
  id: string;
  name: string;
  description: string;
  glyph: string;
  accent: string;
  mode: string;
  groups: ModePackGroup[];
  attributes: ModePackAttribute[];
  derived: ModePackDerived[];
  actions: ModePackAction[];
  turn: { label: string; max_turns: number; description?: string };
  endings: ModePackEnding[];
  writer_projection: ModePackWriterProjection;
  autoplay?: ModePackAutoplay | null;
  permissions?: ModePackPermissions;
  panels?: ModePackPanelDef[];
  hooks?: ModePackHookDef[];
}

export interface ModePackValidation {
  ok: boolean;
  errors: string[];
  warnings: string[];
  validated_at?: string;
}

export interface PackLogChange {
  id: string;
  label: string;
  unit?: string;
  before: number;
  after: number;
  delta: number;
}

export interface ModePackLogEvent {
  seq: number;
  turn: number;
  action_id: string;
  action_label: string;
  outcome_id?: string | null;
  outcome_label?: string;
  flavor?: string;
  text: string;
  changes: PackLogChange[];
  triggers?: { id: string; label: string; on?: string; message?: string }[];
  ended?: boolean;
  ending_id?: string | null;
}

export interface ModePackSimulationAnomaly {
  kind: string;
  seed?: number;
  turn?: number;
  action_id?: string;
  message: string;
}

export interface ModePackSimulationCheck {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface ModePackSimulation {
  ok: boolean;
  runs: number;
  completed_runs: number;
  base_seed: number;
  strategy?: SimulationStrategy;
  avg_turns: number;
  max_observed_turn?: number;
  endings: { id: string; title: string; count: number }[];
  actions: { id: string; label: string; count: number }[];
  anomalies: ModePackSimulationAnomaly[];
  checks: ModePackSimulationCheck[];
  warnings: string[];
  sample_events: ModePackLogEvent[];
  sample_projection: string;
  sample_text: string;
  sample_trace?: {
    turn: number;
    action_id: string;
    action_label: string;
    outcome_label?: string;
    changes: PackLogChange[];
    text: string;
    ended: boolean;
  }[];
}

export interface ModePackAuthorAttempt {
  attempt: number;
  ok: boolean;
  phase: string;
  errors: string[];
  simulation_ok: boolean | null;
}

export interface ModePackGeneration {
  source: string;
  prompt?: string;
  attempts: ModePackAuthorAttempt[];
  repaired?: boolean;
  notes: string[];
  usage?: Record<string, number>;
  forked_from?: string | null;
  imported_from?: {
    original_id?: string;
    original_name?: string;
    schema_version?: string;
    format?: string | null;
    source_id?: string | null;
    source_revision?: number | null;
    source_name?: string | null;
  } | null;
  created_at?: string;
}

export interface ModePackRecord {
  id: string;
  revision: number;
  status: ModePackStatus;
  builtin: boolean;
  created_at?: string;
  updated_at?: string;
  enabled_at?: string | null;
  validated_revision?: number;
  generation?: ModePackGeneration;
  validation?: ModePackValidation;
  simulation?: ModePackSimulation | null;
  pack: ModePack;
}

export interface ModePackListResponse {
  packs: ModePackRecord[];
  demo_pack_id: string;
  schema_version: string;
}

export interface ModePackAuthoringResponse {
  ok: boolean;
  source?: string;
  error?: string;
  message?: string;
  attempts?: ModePackAuthorAttempt[];
  notes?: string[];
  usage?: Record<string, number>;
  validation?: ModePackValidation;
  simulation?: ModePackSimulation | null;
}

export interface ModePackGenerateResponse {
  ok: boolean;
  created: boolean;
  edited: boolean;
  forked: boolean;
  forked_from?: string | null;
  record: ModePackRecord;
  authoring: ModePackAuthoringResponse;
}

export interface ModePackEnableResponse {
  ok: boolean;
  record: ModePackRecord;
  validation: ModePackValidation;
  simulation: ModePackSimulation;
}

export interface ModePackValidateResponse {
  ok: boolean;
  record: ModePackRecord;
  validation: ModePackValidation;
  simulation: ModePackSimulation | null;
}

export interface ModePackSimulateResponse {
  ok: boolean;
  record: ModePackRecord;
  simulation: ModePackSimulation;
}

/** 工坊里「启用的模式包」摘要（供 PlayHub 自定义模式区展示）。 */
export interface ModePackSummary {
  id: string;
  name: string;
  description: string;
  glyph: string;
  accent: string;
  status: string;
  builtin: boolean;
  revision: number;
  attribute_count: number;
  derived_count: number;
  action_count: number;
  ending_count: number;
  turn_label: string;
  max_turns: number;
  created_at?: string;
  updated_at?: string;
  enabled_at?: string | null;
}

export interface PackSnapshotItem {
  id: string;
  label: string;
  kind: "attribute" | "derived";
  value: number;
  value_text: string;
  display: AttributeDisplay;
  min: number | null;
  max: number | null;
  unit: string;
  ratio: number | null;
  labels: Record<string, string>;
  description: string;
}

export interface PackSnapshotGroup {
  id: string;
  label: string;
  description?: string;
  items: PackSnapshotItem[];
  base_count: number;
  derived_count: number;
}

export interface PackSnapshotAction {
  id: string;
  label: string;
  description: string;
  icon: string;
  category: string;
  available: boolean;
  reasons: string[];
}

export interface PackSnapshotPanelMetric {
  id: string;
  label: string;
  kind: "attribute" | "derived";
  value: number;
  value_text: string;
  display: AttributeDisplay;
  unit: string;
  ratio: number | null;
  description: string;
}

export interface PackSnapshotPanel {
  id: string;
  title: string;
  subtitle: string;
  style: "cards" | "bars";
  footnote: string;
  metrics: PackSnapshotPanelMetric[];
}

export interface PackWriterProjection {
  pack_id: string;
  pack_name: string;
  text: string;
  focus: { id: string; label: string; value_text: string; value: number }[];
  turn: number;
  max_turns: number;
  turn_label: string;
  status: string;
  ending: ModePackEnding | null;
  recent_events: string[];
  instruction: string;
  summary?: string;
}

export interface PackSnapshot {
  pack_id: string;
  pack_name: string;
  pack_glyph: string;
  pack_accent: string;
  pack_revision: number | null;
  pack_status: string | null;
  session_id: number | null;
  schema_version: string;
  mode: string;
  turn: number;
  max_turns: number;
  turn_label: string;
  turns_left: number;
  status: "active" | "ended";
  ending: ModePackEnding | null;
  groups: PackSnapshotGroup[];
  panels?: PackSnapshotPanel[];
  permissions?: ModePackPermissions;
  actions: PackSnapshotAction[];
  log: ModePackLogEvent[];
  values: Record<string, number>;
  base_attributes: Record<string, number>;
  derived_values: Record<string, number>;
  writer_projection: PackWriterProjection;
  pack: {
    id: string;
    name: string;
    description: string;
    glyph: string;
    accent: string;
    turn: { label: string; max_turns: number; description?: string };
    writer_projection: ModePackWriterProjection;
    endings: ModePackEnding[];
  };
  session_title?: string;
  read_only?: boolean;
}

export interface PackSessionSummary {
  id: number;
  project_id: number;
  pack_id: string;
  pack_revision: number;
  pack_name: string;
  pack_glyph: string;
  pack_accent: string;
  title: string;
  status: "active" | "ended";
  turn: number;
  max_turns: number;
  turn_label: string;
  ending: ModePackEnding | null;
  event_count: number;
  created_at?: string;
  updated_at?: string;
  preview?: boolean;
}

export interface PackPlayOverview {
  packs: ModePackSummary[];
  sessions: PackSessionSummary[];
}

export interface PackSessionView {
  session: PackSessionSummary;
  snapshot: PackSnapshot;
  replayed?: boolean;
}

export interface GenerateModePackBody {
  prompt: string;
  pack_id?: string;
  base_revision?: number;
  simulate_runs?: number;
  max_attempts?: number;
}

/** GET /mode-packs/{id}/export 的导出信封（mode-pack-export.v1）。 */
export interface ModePackExportEnvelope {
  format: string;
  exported_at: string;
  source: { id: string; revision: number; name: string };
  pack: ModePack;
}

export interface ModePackImportResponse {
  ok: boolean;
  record: ModePackRecord;
  created: boolean;
  renamed: boolean;
  original_id: string;
  migrated_from: string | null;
  notice: string;
}

export interface CreatePackSessionBody {
  pack_id: string;
  request_id: string;
  title?: string;
}

export interface PackActionBody {
  action_id: string;
  request_id: string;
}
