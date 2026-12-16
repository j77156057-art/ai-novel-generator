import { describe, expect, it } from "vitest";
import { materialEvidenceStatusView } from "@/utils/materialEvidence";

describe("联网素材原文定位状态", () => {
  it("区分四种后端状态，并避免把段落匹配当成事实确认", () => {
    expect(materialEvidenceStatusView({
      evidence_status: "matched_passages",
      passages: [{ index: 2, score: 0.5, text: "原文" }],
    })).toMatchObject({
      status: "matched_passages",
      label: "已定位到相关原文段落",
      detail: expect.stringContaining("不代表原文已经支持"),
    });
    expect(materialEvidenceStatusView({
      evidence_status: "no_relevant_passage",
      query: "旧城征收期限",
    }).label).toBe("页面中未定位到相关段落");
    expect(materialEvidenceStatusView({
      evidence_status: "no_page_text",
      query: "旧城征收期限",
    }).label).toBe("没有提取到网页正文");
    expect(materialEvidenceStatusView({
      evidence_status: "query_unavailable",
    }).label).toBe("缺少调研问题，尚未定位原文");
  });

  it("兼容旧证据行并标出状态未知", () => {
    expect(materialEvidenceStatusView({
      excerpt: "旧网页摘录",
      passages: [],
    })).toMatchObject({
      status: "unknown",
      label: "旧记录，定位状态未知",
    });
    expect(materialEvidenceStatusView(null).label).toBe("没有网页正文快照");
  });
});
