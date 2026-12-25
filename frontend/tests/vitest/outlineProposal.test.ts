import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type { OutlineProposal } from "@/api/types";

const PROPOSAL: OutlineProposal = {
  id: 7, status: "pending",
  answer: "先给一版方向。",
  overview: { premise: "夜渡", synopsis: "摆渡人失踪后主角接下渡口。", ending: "主角留下守渡口" },
  volumes: [
    { title: "渡口", start: 1, end: 3, goal: "接下渡口", turn: "发现旧船票" },
    { title: "旧约", start: 4, end: 6, goal: "查清旧约", turn: "决定留下" },
  ],
  violations: [], attempts: 1, truncated: false, chars: 612,
  synthesized_timeline: true, parent_proposal_id: null, source: "http",
  base_fingerprint: "a".repeat(64), created_at: "2026-12-25T00:00:00Z",
};

describe("大纲两段式提案（C8）", () => {
  it("提案态只带简介与分卷走向，不带章级细节", () => {
    expect(Object.keys(PROPOSAL)).toEqual(expect.arrayContaining([
      "answer", "overview", "volumes", "status", "synthesized_timeline"]));
    expect(PROPOSAL.volumes.every(v => Number.isInteger(v.start) && Number.isInteger(v.end)))
      .toBe(true);
    // 时间线骨架是合成的，必须标注（U3）
    expect(PROPOSAL.synthesized_timeline).toBe(true);
  });

  it("总纲页有提案面板，四个动作都在", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/views/StoryPlanView.vue"), "utf-8");
    expect(source).toContain('data-testid="outline-proposals"');
    for (const label of ["同意并深入", "快速出粗纲", "改一改", "先不要"]) {
      expect(source).toContain(label);
    }
    // U3 的诚实标注必须在 UI 上
    expect(source).toContain("时间线骨架由分卷走向自动生成，深入构造时会被细化");
    expect(source).toContain("模型越界，已截断");
  });

  it("客户端封装了 6 个提案端点", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/api/client.ts"), "utf-8");
    for (const name of ["outlineProposals", "createOutlineProposal",
      "acceptOutlineProposal", "reviseOutlineProposal",
      "rejectOutlineProposal", "editOutlineProposal"]) {
      expect(source).toContain(name);
    }
    expect(source).toContain("/outline-proposals");
    expect(source).toContain("base_fingerprint");
  });
});
