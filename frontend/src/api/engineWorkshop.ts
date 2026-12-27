/**
 * 引擎工坊（阶段三）API 类型：受限任务提案 / 隔离 worktree / 门禁 / 人工审批。
 * 与 ModePack 工坊、旧文游接口独立；批准只应用补丁到基地工作树，不自动 commit/push。
 */
export type EngineTaskType = "runtime_primitive" | "mode_ui" | "state_type";
export type EngineRunnerMode = "agent" | "demo";
export type EngineProposalStatus =
  | "draft" | "running" | "pending_review" | "approved" | "rejected" | "failed" | "abandoned";

export interface EngineTaskTypeInfo {
  task_type: EngineTaskType;
  label: string;
  description: string;
  allowed_files: string[];
  default_target: string;
  gate_profile: "backend" | "frontend" | "auto" | string;
}

export interface EngineRunnerModeInfo {
  mode: EngineRunnerMode;
  label: string;
  description: string;
}

export interface EngineChangedFile {
  status: "M" | "A" | string;
  path: string;
}

export interface EngineGateCheck {
  name: string;
  ok: boolean;
  exit_code?: number;
  summary: string;
  duration_ms?: number;
  tail?: string;
  command?: string;
}

export interface EngineGateResult {
  ok: boolean;
  profiles?: string[];
  checks: EngineGateCheck[];
  new_tests?: string[];
  executed_tests?: string[];
  duration_ms?: number;
}

export interface EngineRunnerInfo {
  mode: string;
  label: string;
  touched_files?: string[];
}

export interface EngineProposal {
  id: string;
  task_type: EngineTaskType | string;
  task_label: string;
  title: string;
  request: string;
  target_file: string | null;
  runner_mode: EngineRunnerMode | string;
  runner_label: string;
  status: EngineProposalStatus;
  revision: number;
  created_at: string;
  updated_at: string;
  base_head: string;
  base_commit: string | null;
  summary: string;
  notes: string[];
  usage?: Record<string, number>;
  runner_info?: EngineRunnerInfo;
  changed_files: EngineChangedFile[];
  source_files: string[];
  new_test_files: string[];
  diff: string;
  gate: EngineGateResult | null;
  error: string;
  applied_files: string[];
  approved_at: string | null;
  approval_note: string;
  rejected_at: string | null;
  reject_reason: string;
  abandoned_at: string | null;
  run_count: number;
  last_run_at: string | null;
  can_run: boolean;
  can_approve: boolean;
  can_reject: boolean;
  can_abandon: boolean;
}

export interface EngineWorkshopOverview {
  proposals: EngineProposal[];
  task_types: EngineTaskTypeInfo[];
  runner_modes: EngineRunnerModeInfo[];
  safety_summary: string;
  base: { git_ready: boolean; error?: string; branch?: string; head?: string; head_short?: string };
  stats: Record<string, number>;
  limits: { max_title_chars: number; max_request_chars: number; max_diff_bytes: number };
}

export interface CreateEngineProposalBody {
  task_type: EngineTaskType;
  title: string;
  request: string;
  target_file?: string;
  runner_mode: EngineRunnerMode;
}
