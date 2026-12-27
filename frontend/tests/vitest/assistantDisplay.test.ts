import { describe, expect, it } from "vitest";
import {
  checkStatusLabel,
  ingestAttachmentResultText,
  pendingActionKindLabel,
  pendingActionRiskMeta,
  rewriteFeedbackLines,
  toolFallbackNoticeText,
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

describe("工具轮降级提示", () => {
  it("明示本次未启用工具并保留原因，且说明不会生成待确认卡", () => {
    const text = toolFallbackNoticeText("工具轮调用失败（连接重置）；无法生成或执行待确认卡。");
    expect(text).toContain("本次未启用工具");
    expect(text).toContain("工具轮调用失败（连接重置）");
    expect(text).toContain("不会生成待确认卡");
    // 不该把空原因/旧后端缺字段渲染成 scary 的「未启用」提示
    expect(toolFallbackNoticeText("")).toBe("");
    expect(toolFallbackNoticeText(undefined)).toBe("");
  });
});

describe("重写结果的三类提示", () => {
  it("局部指令被整段重写时，把后端原话列出来", () => {
    const lines = rewriteFeedbackLines({
      scope_mismatch: {
        message: "你的指令限定了局部修改（命中「段尾」），但这次新旧正文只有开头 0 字、结尾 0 字相同。",
      },
    });
    expect(lines).toHaveLength(1);
    expect(lines[0]).toContain("限定了局部修改");
  });

  it("篇幅跌幅提示与局部范围提示分列，不互相覆盖", () => {
    const lines = rewriteFeedbackLines({
      scope_mismatch: { message: "更像整段重写。" },
      length_drop: { message: "原文 2273 字，重写后 1212 字（53.3%）。" },
    });
    expect(lines).toEqual(["更像整段重写。", "原文 2273 字，重写后 1212 字（53.3%）。"]);
  });

  it("warnings 逐条列出，空串与非法值被丢掉", () => {
    const lines = rewriteFeedbackLines({
      warnings: ["文风硬指标未达标：极短纯对白段占比 0.039", "  ", ""],
    });
    expect(lines).toEqual(["文风硬指标未达标：极短纯对白段占比 0.039"]);
  });

  it("三类都为空时返回空数组，调用方只显示「已改写」", () => {
    expect(rewriteFeedbackLines({})).toEqual([]);
    expect(
      rewriteFeedbackLines({ scope_mismatch: null, length_drop: null, warnings: [] }),
    ).toEqual([]);
  });

  it("结构里没有 message 时不编造提示", () => {
    expect(rewriteFeedbackLines({ scope_mismatch: { before_chars: 100 } })).toEqual([]);
  });
});

describe("批次二：写操作卡片的人话标签与风险说明", () => {
  it("新 kind 都有自己的名字，不落到「待确认动作」", () => {
    expect(pendingActionKindLabel("snapshot_rollback")).toBe("快照回滚");
    expect(pendingActionKindLabel("distill_start")).toBe("启动文风提炼");
    expect(pendingActionKindLabel("kg_rebuild")).toBe("重建图谱");
    expect(pendingActionKindLabel("genre_pack_research")).toBe("研究流派");
  });

  it("破坏性操作标成高风险，且用服务端的 risk_hint 解释后果", () => {
    const meta = pendingActionRiskMeta({
      kind: "bible_character_remove",
      title: "从设定表删除角色「张三」",
      detail: { destructive: true, risk_hint: "角色会从清册移除；不可撤销。" },
      endpoint: "/api/projects/1/bible/characters/remove",
      method: "POST",
      body: { name: "张三" },
    });
    expect(meta.tag).toBe("err");
    expect(meta.label).toContain("删除角色");
    expect(meta.hint).toBe("角色会从清册移除；不可撤销。");
  });

  it("非破坏性写操作说「需确认」，不说成「追加新段落」", () => {
    const meta = pendingActionRiskMeta({
      kind: "distill_start",
      title: "启动文风提炼",
      detail: { tier: "fast" },
      endpoint: "/api/projects/1/distill",
      method: "POST",
      body: { tier: "fast" },
    });
    expect(meta.tag).toBe("warn");
    expect(meta.label).toContain("启动文风提炼");
    expect(meta.hint).not.toContain("新写一段正文");
  });

  it("回滚类操作不再被说成「覆盖已有段落」", () => {
    const meta = pendingActionRiskMeta({
      kind: "snapshot_rollback",
      title: "回滚第 3 段",
      detail: { destructive: true, risk_hint: "该段当前正文会被替换。" },
      endpoint: "/api/assistant/snapshots/rollback",
      method: "POST",
      body: { snapshot_id: 9 },
    });
    expect(meta.label).not.toContain("覆盖已有段落");
    expect(meta.label).toContain("快照回滚");
  });
});

describe("蒸馏工具卡片的人话标签与风险说明", () => {
  it("续跑与镜头蒸馏各有自己的名字", () => {
    expect(pendingActionKindLabel("distill_resume")).toBe("从断点继续提炼");
    expect(pendingActionKindLabel("lens_distill_start")).toBe("启动镜头蒸馏");
  });

  it("镜头蒸馏说「需确认」，并原样带出服务端风险说明", () => {
    const meta = pendingActionRiskMeta({
      kind: "lens_distill_start",
      title: "启动镜头蒸馏（full）",
      detail: { risk_hint: "会消耗模型额度；新结果会替换镜头档案。" },
      endpoint: "/api/projects/1/distill",
      method: "POST",
      body: { kind: "narrative_lens" },
    });
    expect(meta.tag).toBe("warn");
    expect(meta.label).toContain("启动镜头蒸馏");
    expect(meta.hint).toBe("会消耗模型额度；新结果会替换镜头档案。");
  });

  it("续跑卡片不说成「新写一段正文」", () => {
    const meta = pendingActionRiskMeta({
      kind: "distill_resume",
      title: "从断点继续提炼",
      detail: {},
      endpoint: "/api/projects/1/distill/resume",
      method: "POST",
      body: {},
    });
    expect(meta.tag).toBe("warn");
    expect(meta.label).toContain("从断点继续提炼");
    expect(meta.hint).not.toContain("新写一段正文");
  });

  it("规则归纳有自己的名字，并原样使用服务端风险说明", () => {
    expect(pendingActionKindLabel("rule_induction_start")).toBe("归纳写作规则");
    const meta = pendingActionRiskMeta({
      kind: "rule_induction_start",
      title: "从《参考书甲》归纳写作规则（5 对正负例）",
      detail: { risk_hint: "会消耗模型额度；新规则卡会写入本项目。" },
      endpoint: "/api/projects/1/rule-induction",
      method: "POST",
      body: { novel_id: 3, background: true },
    });
    expect(meta.tag).toBe("warn");
    expect(meta.label).toContain("归纳写作规则");
    expect(meta.hint).toBe("会消耗模型额度；新规则卡会写入本项目。");
  });

  it("人物个性 / 声纹 / 文风修复各有独立标签", () => {
    expect(pendingActionKindLabel("persona_save")).toBe("保存角色个性");
    expect(pendingActionKindLabel("voice_cards_build")).toBe("构建人物声纹卡");
    expect(pendingActionKindLabel("style_narrative_repair")).toBe("修复文风档案");
  });

  it("文风档案修复说「需确认」，并带出删除型后果", () => {
    const meta = pendingActionRiskMeta({
      kind: "style_narrative_repair",
      title: "修复文风档案冲突：「然而」",
      detail: { risk_hint: "修复是删除型操作，只能靠 repair_history 回退。" },
      endpoint: "/api/projects/1/style-narrative/repair",
      method: "POST",
      body: { word: "然而", mode: "remove_word", preview: false },
    });
    expect(meta.tag).toBe("warn");
    expect(meta.label).toContain("修复文风档案");
    expect(meta.hint).toContain("删除型");
  });
});
