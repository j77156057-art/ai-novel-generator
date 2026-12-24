/**
 * 阶段 D · 导出面板的展示层纯函数（无 vue / 无 fetch，可直接单测）。
 *
 * 文案约定：状态名与格式名在本文件；**不复制后端 AI 标识文案**——面板只渲染
 * 服务端返回的 message，判定与文案唯一来源在后端 exporting / preflight。
 */
import type {
  ExportFormat,
  PreflightCheck,
  PreflightCheckStatus,
  PreflightItem,
  PreflightStatus,
} from "@/api/types";

const STATUS_LABELS: Record<PreflightStatus | PreflightCheckStatus, string> = {
  ok: "通过",
  warn: "需确认",
  block: "阻断",
  info: "提示",
};

export function preflightStatusLabel(
  status: PreflightStatus | PreflightCheckStatus,
): string {
  return STATUS_LABELS[status] ?? status;
}

const FORMAT_LABELS: Record<ExportFormat, string> = {
  txt: "TXT",
  md: "Markdown",
  epub: "EPUB",
};

export function exportFormatLabel(format: ExportFormat): string {
  return FORMAT_LABELS[format] ?? format;
}

function formatItem(checkId: PreflightCheck["id"], item: PreflightItem): string {
  switch (checkId) {
    case "body":
      return `第 ${item.segment_no ?? 0} 段（${item.chapter_range || "无章标签"}）`;
    case "word_count":
      if (item.segment_no === 0) {
        return `全书 ${item.chars ?? 0} 字（阈值 ${item.threshold ?? 0}）`;
      }
      return `第 ${item.segment_no ?? 0} 段 ${item.chars ?? 0} 字（阈值 ${item.threshold ?? 0}）`;
    case "coherence":
      return `第 ${item.segment_no ?? 0} 段 · ${item.check || "—"} · ${item.message || ""}`;
    case "continuity":
      return `第 ${item.segment_no ?? 0} 段 · ${item.kind || "—"} · ${item.reason || ""}`;
    case "eval_regression":
      return `${item.label || item.metric || "指标"}：${item.baseline ?? 0} → ${item.current ?? 0}（${item.delta ?? 0}）`;
    default:
      return item.message || item.reason || "";
  }
}

export interface PreflightItemsView {
  lines: string[];
  more: number;
}

/** 把一个检查项的 items 文本化（默认最多 5 行）；more = 真实条数 − 已显示行数。 */
export function preflightCheckItems(
  check: PreflightCheck,
  limit = 5,
): PreflightItemsView {
  const safeLimit = Math.max(0, limit);
  const lines = (check.items || [])
    .slice(0, safeLimit)
    .map((item) => formatItem(check.id, item));
  return { lines, more: Math.max(0, check.count - lines.length) };
}

function ensureExt(name: string, ext: ExportFormat): string {
  const trimmed = name.trim();
  if (!trimmed) return "";
  const suffix = `.${ext.toLowerCase()}`;
  return trimmed.toLowerCase().endsWith(suffix) ? trimmed : `${trimmed}.${ext}`;
}

/**
 * 从 Content-Disposition 解析下载文件名：优先 RFC 5987 的 `filename*=UTF-8''…`
 * （decodeURIComponent），再退 `filename="…"`，都无/解析失败用 `${fallbackName}.${ext}`；
 * 结果缺扩展名时补 `.{ext}`。
 */
export function parseDispositionFilename(
  header: string | null,
  fallbackName: string,
  ext: ExportFormat,
): string {
  if (header) {
    const utf8 = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
    if (utf8 && utf8[1]) {
      try {
        const raw = utf8[1].trim().replace(/^"(.*)"$/, "$1");
        const decoded = decodeURIComponent(raw);
        const withExt = ensureExt(decoded, ext);
        if (withExt) return withExt;
      } catch {
        // 非法百分号编码：退回 ASCII 回退名或 fallback 名。
      }
    }
    const plain =
      /filename\s*=\s*"([^"]*)"/i.exec(header) ||
      /filename\s*=\s*([^;]+)/i.exec(header);
    if (plain && plain[1]) {
      const withExt = ensureExt(plain[1].replace(/^"|"$/g, ""), ext);
      if (withExt) return withExt;
    }
  }
  return ensureExt(fallbackName || "novel", ext) || `novel.${ext}`;
}
