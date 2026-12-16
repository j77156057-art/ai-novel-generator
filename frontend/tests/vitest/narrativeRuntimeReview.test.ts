import { describe, expect, it } from "vitest";
import type { NarrativeRuntimeReport } from "@/api/types";
import {
  narrativeRuntimeRepairInstruction,
  narrativeRuntimeReview,
} from "@/utils/narrativeRuntimeReview";

describe("正文叙事预检展示", () => {
  it("按类别提取疑点与证据，并生成受限的重写指令", () => {
    const report: NarrativeRuntimeReport = {
      status: "repair",
      checks: {
        scene_continuity: {
          status: "repair",
          reasons: ["地点变化缺少移动或转场"],
          evidence: [{ from: "候船室", to: "码头" }],
        },
        dialogue_repetition: {
          status: "warn",
          reasons: ["对白与前文重复"],
          evidence: [{ quote: "先等等。" }],
        },
        ooc: { status: "pass", reasons: [], evidence: [] },
      },
      summary: { checked_characters: 2 },
    };
    const review = narrativeRuntimeReview(report);
    expect(review?.summary).toBe("发现需要复核的剧情问题");
    expect(review?.checkedCharacters).toBe(2);
    expect(review?.findings.map(row => row.label)).toEqual(["场景连续", "对白重复"]);
    expect(review?.findings[0].evidence[0]).toContain("候船室");
    expect(narrativeRuntimeRepairInstruction(review)).toContain("保持原有事件顺序");
    expect(narrativeRuntimeRepairInstruction(review)).toContain("场景连续");
  });

  it("坏数据和无问题报告不会伪装成待处理问题", () => {
    expect(narrativeRuntimeReview(undefined)).toBeNull();
    const review = narrativeRuntimeReview({ status: "pass", checks: { ooc: { status: "pass" } } });
    expect(review?.summary).toBe("本次预检未发现明显问题");
    expect(review?.findings).toEqual([]);
    expect(narrativeRuntimeRepairInstruction(review)).toBe("");
  });

  it("强制设定冲突保持醒目状态", () => {
    const review = narrativeRuntimeReview({
      status: "block", blocked: true,
      checks: { cards: { status: "repair", reasons: ["道具卡要求信封必须保留"] } },
    });
    expect(review?.blocked).toBe(true);
    expect(review?.summary).toBe("检测到强制设定冲突，需要先处理");
  });

  it("复核故障显示为未完成，不能伪装成通过", () => {
    const review = narrativeRuntimeReview({
      status: "unavailable",
      warning: "叙事运行时复核未完成，请人工核对角色与场景连续性。",
    });

    expect(review?.unavailable).toBe(true);
    expect(review?.findings).toEqual([]);
    expect(review?.summary).toContain("未完成");
    expect(narrativeRuntimeRepairInstruction(review)).toBe("");
  });
});
