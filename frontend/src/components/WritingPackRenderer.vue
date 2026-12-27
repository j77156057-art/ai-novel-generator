<script setup lang="ts">
/**
 * 只读渲染一个 WritingPack 的预览/运行视图：
 * - workflow：步骤 + 检查清单；
 * - chapter_view：只读章节表格（真实章纲/草稿/正文字数）；
 * - setting_panel：只读设定分组（cards / list / chips）。
 *
 * 纯展示：只渲染后端返回的文本（Vue 插值转义，不用 v-html），不改任何项目数据。
 */
import { computed } from "vue";
import type { WritingPackPreview } from "@/api/writingPacks";

const props = withDefaults(defineProps<{
  preview: WritingPackPreview;
  showPackMeta?: boolean;
}>(), { showPackMeta: false });

const workflow = computed(() => (props.preview.surface === "workflow" ? props.preview : null));
const chapter = computed(() => (props.preview.surface === "chapter_view" ? props.preview : null));
const setting = computed(() => (props.preview.surface === "setting_panel" ? props.preview : null));
const accent = computed(() => props.preview.accent || "#166953");
</script>

<template>
  <div class="wpr" :style="{ '--wpr-accent': accent }">
    <div v-if="showPackMeta" class="wpr-pack-meta">
      <span class="wpr-glyph" aria-hidden="true">{{ preview.glyph || "包" }}</span>
      <div class="wpr-pack-copy">
        <strong>{{ preview.name }}</strong>
        <span>
          {{ preview.surface === "workflow" ? "写作工作流" : preview.surface === "chapter_view" ? "章节视图" : "设定面板" }}
          <template v-if="preview.revision !== undefined && preview.revision !== null"> · r{{ preview.revision }}</template>
          <template v-if="preview.enabled_at"> · 已在本作品启用</template>
        </span>
      </div>
    </div>

    <!-- 写作工作流清单 -->
    <template v-if="workflow">
      <div class="wpr-head">
        <div>
          <h4>{{ workflow.title }}</h4>
          <p v-if="workflow.subtitle">{{ workflow.subtitle }}</p>
        </div>
        <span class="wpr-badge">只读清单</span>
      </div>
      <p v-if="workflow.note" class="wpr-note">{{ workflow.note }}</p>
      <ol class="wpr-steps">
        <li v-for="(step, idx) in workflow.steps" :key="step.id" class="wpr-step">
          <span class="wpr-step-no" aria-hidden="true">{{ idx + 1 }}</span>
          <div class="wpr-step-body">
            <div class="wpr-step-title">
              <strong>{{ step.label }}</strong>
              <span v-if="step.description">{{ step.description }}</span>
            </div>
            <ul class="wpr-checklist">
              <li v-for="item in step.checklist" :key="item.id">
                <span class="wpr-box" aria-hidden="true"></span>
                <span>{{ item.text }}</span>
              </li>
            </ul>
          </div>
        </li>
      </ol>
    </template>

    <!-- 章节视图 -->
    <template v-else-if="chapter">
      <div class="wpr-head">
        <div>
          <h4>{{ chapter.title }}</h4>
          <p v-if="chapter.subtitle">{{ chapter.subtitle }}</p>
        </div>
        <span class="wpr-badge">只读视图</span>
      </div>
      <div class="wpr-chapter-stats">
        <span>共 <strong>{{ chapter.total_chapters }}</strong> 章</span>
        <span>已列章纲 <strong>{{ chapter.outlined_chapters }}</strong></span>
        <span>已写正文 <strong>{{ chapter.written_chapters }}</strong></span>
      </div>
      <div v-if="chapter.rows.length" class="wpr-table-wrap">
        <table class="wpr-table">
          <thead>
            <tr>
              <th v-for="col in chapter.columns" :key="col.id" scope="col">
                {{ col.label }}
                <small v-if="col.hint">{{ col.hint }}</small>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in chapter.rows" :key="row.chapter_no">
              <td v-for="cell in row.cells" :key="cell.id" :class="`wpr-cell-${cell.source}`">
                <span v-if="cell.source === 'chapter_status'" class="wpr-status" :class="{ written: row.written }">{{ cell.text }}</span>
                <template v-else>{{ cell.text }}</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="wpr-empty">这个项目还没有章节数据（章纲 / 草稿 / 正文都为空）。启用写作包不会凭空创建章节。</p>
      <ul v-if="chapter.footnotes?.length" class="wpr-footnotes">
        <li v-for="(note, i) in chapter.footnotes" :key="i">{{ note }}</li>
      </ul>
    </template>

    <!-- 设定面板 -->
    <template v-else-if="setting">
      <div class="wpr-head">
        <div>
          <h4>{{ setting.title }}</h4>
          <p v-if="setting.subtitle">{{ setting.subtitle }}</p>
        </div>
        <span class="wpr-badge">只读设定</span>
      </div>
      <section v-for="group in setting.groups" :key="group.id" class="wpr-group" :data-group="group.id">
        <div class="wpr-group-head">
          <h5>{{ group.title }}</h5>
          <span class="wpr-group-meta">
            {{ group.source_label }} · {{ group.shown }} 项
            <template v-if="group.truncated">（另有 {{ group.truncated }} 项未展示）</template>
          </span>
        </div>
        <p v-if="!group.items.length" class="wpr-empty">{{ group.empty_text }}</p>
        <!-- chips -->
        <div v-else-if="group.display === 'chips'" class="wpr-chips">
          <span v-for="(item, idx) in group.items" :key="idx" class="wpr-chip">{{ item.title }}</span>
        </div>
        <!-- list -->
        <ul v-else-if="group.display === 'list'" class="wpr-list">
          <li v-for="(item, idx) in group.items" :key="idx">
            <div class="wpr-item-title">
              <strong>{{ item.title }}</strong>
              <span v-if="item.subtitle">{{ item.subtitle }}</span>
            </div>
            <p v-if="item.text" class="wpr-item-text">{{ item.text }}</p>
            <dl v-if="item.fields.length" class="wpr-item-fields">
              <div v-for="f in item.fields" :key="f.key">
                <dt>{{ f.label }}</dt><dd>{{ f.value }}</dd>
              </div>
            </dl>
          </li>
        </ul>
        <!-- cards -->
        <div v-else class="wpr-cards">
          <article v-for="(item, idx) in group.items" :key="idx" class="wpr-item-card">
            <strong>{{ item.title }}</strong>
            <span v-if="item.subtitle" class="wpr-item-sub">{{ item.subtitle }}</span>
            <p v-if="item.text" class="wpr-item-text">{{ item.text }}</p>
            <dl v-if="item.fields.length" class="wpr-item-fields">
              <div v-for="f in item.fields" :key="f.key">
                <dt>{{ f.label }}</dt><dd>{{ f.value }}</dd>
              </div>
            </dl>
          </article>
        </div>
      </section>
      <ul v-if="setting.footnotes?.length" class="wpr-footnotes">
        <li v-for="(note, i) in setting.footnotes" :key="i">{{ note }}</li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.wpr { min-width: 0; color: var(--fg); }
.wpr-pack-meta { display: flex; align-items: center; gap: 9px; margin-bottom: 10px; padding-bottom: 9px; border-bottom: 1px solid var(--border); }
.wpr-glyph {
  display: inline-grid; place-items: center; width: 32px; height: 32px; flex: none;
  border: 1px solid color-mix(in srgb, var(--wpr-accent) 35%, var(--border)); border-radius: 9px;
  background: color-mix(in srgb, var(--wpr-accent) 10%, var(--bg-elev)); color: var(--wpr-accent);
  font-family: var(--font-display); font-weight: 700;
}
.wpr-pack-copy { display: flex; flex-direction: column; min-width: 0; }
.wpr-pack-copy strong { font-size: var(--fs-sm); line-height: 1.45; overflow-wrap: anywhere; }
.wpr-pack-copy span { color: var(--fg-muted); font-size: 11px; line-height: 1.55; }
.wpr-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.wpr-head h4 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-xl); font-weight: 600; line-height: 1.3; overflow-wrap: anywhere; }
.wpr-head p { margin: 3px 0 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.6; }
.wpr-badge { flex: none; padding: 2px 8px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 10px; line-height: 1.7; white-space: nowrap; }
.wpr-note { margin: 0 0 10px; padding: 7px 10px; border-left: 3px solid color-mix(in srgb, var(--wpr-accent) 55%, transparent); border-radius: 0 8px 8px 0; background: var(--bg-elev); color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }

.wpr-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 9px; }
.wpr-step { display: flex; align-items: flex-start; gap: 9px; padding: 10px 11px; border: 1px solid var(--border); border-radius: 11px; background: var(--bg-elev); }
.wpr-step-no { display: inline-grid; place-items: center; width: 23px; height: 23px; flex: none; border-radius: 50%; background: color-mix(in srgb, var(--wpr-accent) 13%, var(--bg-elev)); color: var(--wpr-accent); font-family: var(--font-mono); font-size: 11px; font-weight: 700; }
.wpr-step-body { min-width: 0; flex: 1 1 auto; }
.wpr-step-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 9px; }
.wpr-step-title strong { font-size: var(--fs-sm); }
.wpr-step-title span { color: var(--fg-muted); font-size: 11px; line-height: 1.55; }
.wpr-checklist { list-style: none; margin: 7px 0 0; padding: 0; display: flex; flex-direction: column; gap: 5px; }
.wpr-checklist li { display: flex; align-items: flex-start; gap: 7px; color: var(--fg); font-size: var(--fs-xs); line-height: 1.6; }
.wpr-box { flex: none; width: 12px; height: 12px; margin-top: 3px; border: 1.5px solid color-mix(in srgb, var(--wpr-accent) 55%, var(--border)); border-radius: 3px; background: var(--bg); }

.wpr-chapter-stats { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.wpr-chapter-stats span { padding: 3px 9px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--bg-elev); color: var(--fg-muted); font-size: 11px; line-height: 1.6; }
.wpr-chapter-stats strong { color: var(--fg); font-family: var(--font-mono); font-size: 11px; }
.wpr-table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 11px; background: var(--bg-elev); }
.wpr-table { width: 100%; border-collapse: collapse; min-width: 560px; font-size: var(--fs-xs); line-height: 1.6; }
.wpr-table th { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--border); background: color-mix(in srgb, var(--bg-sunken) 55%, var(--bg-elev)); color: var(--fg-muted); font-weight: 700; font-size: 11px; white-space: nowrap; vertical-align: bottom; }
.wpr-table th small { display: block; margin-top: 2px; color: var(--fg-faint); font-weight: 400; font-size: 10px; }
.wpr-table td { padding: 9px 10px; border-bottom: 1px solid color-mix(in srgb, var(--border) 70%, transparent); color: var(--fg); vertical-align: top; overflow-wrap: anywhere; }
.wpr-table tr:last-child td { border-bottom: 0; }
.wpr-cell-chapter_no, .wpr-cell-word_count, .wpr-cell-draft_count { white-space: nowrap; font-family: var(--font-mono); font-size: 11px; }
.wpr-cell-chapter_title { font-weight: 700; min-width: 88px; }
.wpr-cell-outline_status, .wpr-cell-written_flag { white-space: nowrap; color: var(--fg-muted); }
.wpr-cell-chapter_status { white-space: nowrap; }
.wpr-status { display: inline-flex; align-items: center; padding: 1px 7px; border-radius: var(--radius-full); background: color-mix(in srgb, var(--wpr-accent) 9%, var(--bg-elev)); color: var(--fg-muted); font-size: 10px; line-height: 1.7; white-space: nowrap; }
.wpr-status.written { background: color-mix(in srgb, var(--wpr-accent) 14%, var(--bg-elev)); color: var(--wpr-accent); font-weight: 700; }

.wpr-group { margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--border); }
.wpr-group:first-of-type { margin-top: 4px; }
.wpr-group-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 4px 10px; margin-bottom: 6px; }
.wpr-group-head h5 { margin: 0; color: var(--fg); font-family: var(--font-display); font-size: var(--fs-md); font-weight: 600; }
.wpr-group-meta { color: var(--fg-faint); font-size: 10px; line-height: 1.6; }
.wpr-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.wpr-chip { padding: 4px 10px; border: 1px solid color-mix(in srgb, var(--wpr-accent) 28%, var(--border)); border-radius: var(--radius-full); background: color-mix(in srgb, var(--wpr-accent) 7%, var(--bg-elev)); color: var(--fg); font-size: 11px; line-height: 1.6; }
.wpr-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.wpr-list > li { padding: 8px 10px; border: 1px solid var(--border); border-radius: 9px; background: var(--bg-elev); }
.wpr-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 8px; }
.wpr-item-card { display: flex; flex-direction: column; gap: 3px; padding: 9px 10px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-elev); min-width: 0; }
.wpr-item-card strong, .wpr-item-title strong { font-size: var(--fs-xs); color: var(--fg); overflow-wrap: anywhere; }
.wpr-item-sub { color: var(--fg-muted); font-size: 10px; line-height: 1.55; }
.wpr-item-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; }
.wpr-item-title span { color: var(--fg-muted); font-size: 10px; }
.wpr-item-text { margin: 2px 0 0; color: var(--fg); font-size: var(--fs-xs); line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.wpr-item-fields { margin: 4px 0 0; display: flex; flex-direction: column; gap: 3px; }
.wpr-item-fields > div { display: flex; align-items: baseline; gap: 5px; }
.wpr-item-fields dt { flex: none; color: var(--fg-faint); font-size: 10px; line-height: 1.6; }
.wpr-item-fields dd { margin: 0; color: var(--fg); font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
.wpr-empty { margin: 4px 0; color: var(--fg-muted); font-size: var(--fs-xs); line-height: 1.65; }
.wpr-footnotes { margin: 10px 0 0; padding-left: 17px; color: var(--fg-faint); font-size: 10.5px; line-height: 1.65; }
@media (max-width: 520px) {
  .wpr-cards { grid-template-columns: minmax(0, 1fr); }
  .wpr-head h4 { font-size: var(--fs-lg); }
  .wpr-table { min-width: 520px; }
}
</style>
