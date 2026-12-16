export type MaterialEvidenceStatus =
  | "matched_passages"
  | "no_relevant_passage"
  | "no_page_text"
  | "query_unavailable"
  | "unknown";

export interface MaterialEvidenceStatusView {
  status: MaterialEvidenceStatus;
  label: string;
  detail: string;
}

/** Turn the backend evidence state into author-facing language. */
export function materialEvidenceStatusView(evidence: {
  evidence_status?: string | null;
  query?: string | null;
  passages?: unknown[] | null;
  chars?: number | null;
  excerpt?: string | null;
} | null | undefined): MaterialEvidenceStatusView {
  if (!evidence) {
    return {
      status: "unknown",
      label: "没有网页正文快照",
      detail: "目前只有来源信息，打开原网页后再核对。",
    };
  }

  const status = evidence.evidence_status;
  if (status === "matched_passages" || (!status && evidence.passages?.length)) {
    return {
      status: "matched_passages",
      label: "已定位到相关原文段落",
      detail: "匹配度只用于定位，不代表原文已经支持某项事实。",
    };
  }
  if (status === "no_relevant_passage") {
    return {
      status,
      label: "页面中未定位到相关段落",
      detail: "这条来源目前只作线索，不能当作已核实事实。",
    };
  }
  if (status === "no_page_text") {
    return {
      status,
      label: "没有提取到网页正文",
      detail: "可以查看搜索摘要或打开原网页，当前没有正文证据可核对。",
    };
  }
  if (status === "query_unavailable") {
    return {
      status: "query_unavailable",
      label: "缺少调研问题，尚未定位原文",
      detail: "这条来源还没有按具体问题检查相关段落，不能当作已核实事实。",
    };
  }
  return {
    status: "unknown",
    label: "旧记录，定位状态未知",
    detail: "该记录没有保存证据定位状态，请打开来源进一步核对。",
  };
}
