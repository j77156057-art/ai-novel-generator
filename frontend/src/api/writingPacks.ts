/**
 * 创作工坊（写作包 WritingPack v1）：只读声明式写作包的类型。
 * 三类 surface：workflow（写作工作流清单）/ chapter_view（章节视图）/ setting_panel（设定面板）。
 * 包只读展示与清单，不写数据库、不改生成提示词。
 */
export type WritingPackSurface = "workflow" | "chapter_view" | "setting_panel";

export interface WritingPackWorkflowStep {
  id: string;
  label: string;
  description: string;
  checklist: string[];
}

export interface WritingPackWorkflowSection {
  subtitle: string;
  note: string;
  steps: WritingPackWorkflowStep[];
}

export interface WritingPackChapterColumn {
  id: string;
  label: string;
  source: string;
  hint?: string;
}

export interface WritingPackChapterViewSection {
  title: string;
  subtitle: string;
  columns: WritingPackChapterColumn[];
  footnotes: string[];
}

export interface WritingPackSettingGroup {
  id: string;
  title: string;
  source: string;
  display: "cards" | "list" | "chips";
  fields: string[];
  max_items: number;
}

export interface WritingPackSettingPanelSection {
  title: string;
  subtitle: string;
  groups: WritingPackSettingGroup[];
  footnotes: string[];
}

export interface WritingPack {
  schema_version: string;
  id: string;
  name: string;
  description: string;
  glyph: string;
  accent: string;
  surface: WritingPackSurface;
  workflow?: WritingPackWorkflowSection;
  chapter_view?: WritingPackChapterViewSection;
  setting_panel?: WritingPackSettingPanelSection;
}

// ── 运行/预览渲染结果（后端只读返回；前端只渲染纯文本）─────────────────────

export interface WritingPackRenderMeta {
  pack_id: string;
  name: string;
  glyph: string;
  accent: string;
  revision?: number | string | null;
  enabled_at?: string | null;
}

export interface WritingPackWorkflowPreview extends WritingPackRenderMeta {
  surface: "workflow";
  title: string;
  subtitle: string;
  note: string;
  steps: Array<{
    id: string;
    label: string;
    description: string;
    checklist: Array<{ id: string; text: string }>;
  }>;
}

export interface WritingPackChapterViewPreview extends WritingPackRenderMeta {
  surface: "chapter_view";
  title: string;
  subtitle: string;
  columns: Array<{ id: string; label: string; source: string; hint?: string }>;
  rows: Array<{
    chapter_no: number;
    chapter_title: string;
    chapter_status: string;
    written: boolean;
    cells: Array<{ id: string; label: string; source: string; text: string }>;
  }>;
  footnotes: string[];
  total_chapters: number;
  written_chapters: number;
  outlined_chapters: number;
}

export interface WritingPackSettingItem {
  title: string;
  subtitle: string;
  text: string;
  fields: Array<{ key: string; label: string; value: string }>;
}

export interface WritingPackSettingGroupPreview {
  id: string;
  title: string;
  source: string;
  source_label: string;
  display: "cards" | "list" | "chips";
  fields: Array<{ key: string; label: string }>;
  items: WritingPackSettingItem[];
  total: number;
  shown: number;
  truncated: number;
  empty_text: string;
}

export interface WritingPackSettingPanelPreview extends WritingPackRenderMeta {
  surface: "setting_panel";
  title: string;
  subtitle: string;
  groups: WritingPackSettingGroupPreview[];
  footnotes: string[];
}

export type WritingPackPreview =
  | WritingPackWorkflowPreview
  | WritingPackChapterViewPreview
  | WritingPackSettingPanelPreview;

export interface WritingPackRuntime {
  project_id: number;
  project_title: string;
  active_count: number;
  workflow: WritingPackWorkflowPreview[];
  chapter_views: WritingPackChapterViewPreview[];
  setting_panels: WritingPackSettingPanelPreview[];
  context_summary: {
    outline_chapters: number;
    written_chapters: number;
    characters: number;
    foreshadowing: number;
    story_cards: number;
  };
}

export interface WritingPackGeneration {
  source: "builtin" | "local_template" | "local_fallback" | "llm" | string;
  prompt: string;
  attempts: Array<{
    attempt: number;
    ok: boolean;
    phase: string;
    errors: string[];
    preview_ok?: boolean | null;
  }>;
  repaired: boolean;
  notes: string[];
  usage?: Record<string, number>;
  forked_from: string | null;
  created_at?: string;
}

export interface WritingPackValidation {
  ok: boolean;
  errors: string[];
  warnings: string[];
  validated_at?: string;
}

export interface WritingPackRecord {
  id: string;
  revision: number;
  builtin: boolean;
  enabled_projects: number[];
  enabled_at: Record<string, string>;
  created_at: string;
  updated_at: string;
  generation: WritingPackGeneration;
  validation: WritingPackValidation;
  preview: WritingPackPreview | null;
  pack: WritingPack;
}

export interface WritingPackListResponse {
  packs: WritingPackRecord[];
  builtin_pack_ids: string[];
  schema_version: string;
  surfaces?: Array<{ id: WritingPackSurface; label: string }>;
}

export interface WritingPackAuthoringPayload {
  ok: boolean;
  source: string;
  error: string;
  attempts: Array<{
    attempt: number; ok: boolean; phase: string; errors: string[]; preview_ok?: boolean | null;
  }>;
  notes: string[];
  usage?: Record<string, number>;
  validation?: WritingPackValidation | { ok: boolean; errors: string[]; warnings: string[] };
  preview?: WritingPackPreview | null;
}

export interface GenerateWritingPackBody {
  prompt: string;
  pack_id?: string;
  base_revision?: number;
  max_attempts?: number;
}

export interface GenerateWritingPackResponse {
  ok: boolean;
  created: boolean;
  edited: boolean;
  forked: boolean;
  forked_from: string | null;
  record: WritingPackRecord;
  authoring: WritingPackAuthoringPayload;
}

export interface ValidateWritingPackResponse {
  ok: boolean;
  record: WritingPackRecord;
  validation: WritingPackValidation;
  preview: WritingPackPreview | null;
}

export interface EnableWritingPackResponse {
  ok: boolean;
  record: WritingPackRecord;
  validation: WritingPackValidation;
  preview: WritingPackPreview | null;
}

export interface DisableWritingPackResponse {
  ok: boolean;
  record: WritingPackRecord;
}
