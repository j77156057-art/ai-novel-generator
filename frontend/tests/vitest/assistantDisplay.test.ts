import { describe, expect, it } from "vitest";
import {
  checkStatusLabel,
  ingestAttachmentResultText,
  pendingActionKindLabel,
  pendingActionRiskMeta,
} from "@/utils/assistantDisplay";
import type { AssistantPendingAction } from "@/api/types";

function action(
  partial: Partial<AssistantPendingAction> & Pick<AssistantPendingAction, "kind">,
): AssistantPendingAction {
  return {
    kind: partial.kind,
    title: partial.title ?? "清洗并投放附件：参考书.txt",
    detail: partial.detail ?? {},
    endpoint: partial.endpoint ?? "/api/assistant/attachments/ingest",
    method: partial.method ?? "POST",
    body: partial.body ?? {},
  };
}

describe("附件投放卡片的展示", () => {
  it("kind 有自己的人话标签，不落到「待确认动作」", () => {
    expect(pendingActionKindLabel("ingest_attachment")).toBe("附件投放");
  });

  it("风险说明说的是「新增参考语料」，不是「追加新段落」", () => {
    const meta = pendingActionRiskMeta(action({ kind: "ingest_attachment" }));
    expect(meta.label).toContain("新增参考语料");
    expect(meta.hint).toContain("参考语料");
    // 投放不写正文 —— 说成「新写一段正文」会让用户以为点了就出稿。
    expect(meta.hint).not.toContain("新写一段正文");
    expect(meta.tag).toBe("warn");
  });

  it("服务端给了 risk_hint 时以它为准", () => {
    const meta = pendingActionRiskMeta(
      action({
        kind: "ingest_attachment",
        detail: { risk_hint: "这份附件有 3 处未解决残留。" },
      }),
    );
    expect(meta.hint).toBe("这份附件有 3 处未解决残留。");
  });

  it("复核状态三档各有独立文案，不共用「已检查」", () => {
    expect(checkStatusLabel("sample_reviewed")).toBe("抽样复核通过");
    expect(checkStatusLabel("review_required")).toBe("待人工复核");
    expect(checkStatusLabel("blocked")).toBe("未通过，未入库");
    expect(checkStatusLabel("whatever")).toBe("复核状态未知");
  });

  it("投放回执带出语料编号、章数、块数与清洗量", () => {
    const text = ingestAttachmentResultText({
      novel_id: 7,
      title: "参考书.txt",
      chapters: 120,
      chunks: 480,
      check_status: "sample_reviewed",
      clean_report: { cleaned: true, removed_chars: 1234 },
    });
    expect(text).toContain("参考语料 #7");
    expect(text).toContain("《参考书.txt》");
    expect(text).toContain("120 章");
    expect(text).toContain("480 个文本块");
    expect(text).toContain("清洗删除 1,234 字");
    expect(text).toContain("抽样复核通过");
  });

  it("干净语料说「未检出需要清洗的内容」，不谎报删了字", () => {
    const text = ingestAttachmentResultText({
      novel_id: 8,
      chapters: 3,
      chunks: 9,
      clean_report: { cleaned: false, removed_chars: 0 },
    });
    expect(text).toContain("未检出需要清洗的内容");
    expect(text).not.toContain("清洗删除");
  });

  it("待人工复核的语料在回执里明确标出来", () => {
    const text = ingestAttachmentResultText({
      novel_id: 9,
      chapters: 1,
      chunks: 1,
      check_status: "review_required",
    });
    expect(text).toContain("待人工复核");
  });

  it("没有可读字段时返回空串，交给调用方回退", () => {
    expect(ingestAttachmentResultText({})).toBe("");
  });
});
