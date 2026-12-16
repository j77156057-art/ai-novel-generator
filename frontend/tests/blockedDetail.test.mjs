/**
 * 写库前阻断明细的文案回归测试。
 *
 * 核心断言：后端 422 的 `detail` 是结构化对象（没有 `message` 字段），
 * 前端必须按 `blocked_by` 拼出可读文案，**不能退化成 `[object Object]`**。
 *
 * 跑法：cd frontend && node --test tests/blockedDetail.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";

import { blockedDetailText } from "../src/utils/blockedDetail.js";

test("连续性冲突：带段号、high 数与冲突摘要", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "continuity_conflict",
    segment_no: 31,
    chapter_label: "第31章",
    high: 2,
    conflicts: [
      { subject: "手术费", canon: "还差一万五", got: "已经交齐" },
      { subject: "钥匙归属", canon: "陈默持有", got: "林甜甜持有" },
      { subject: "第三条不该出现", canon: "x", got: "y" },
    ],
  });
  assert.ok(text.includes("第 31 段"));
  assert.ok(text.includes("第31章"));
  assert.ok(text.includes("2 条 high 冲突"));
  assert.ok(text.includes("手术费"));
  assert.ok(text.includes("钥匙归属"));
  // 最多两条摘要，不把整份冲突列表糊上去
  assert.ok(!text.includes("第三条不该出现"));
  assert.ok(!text.includes("[object Object]"));
});

test("篇幅超上限：带实测字数与上限", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "length_over_limit",
    segment_no: 7,
    chapter_label: "第7章",
    chars: 5200,
    limit: 4000,
  });
  assert.ok(text.includes("第 7 段"));
  assert.ok(text.includes("5200 字"));
  assert.ok(text.includes("4000 字"));
  assert.ok(!text.includes("[object Object]"));
});

test("篇幅低于地板：带原文与地板字数", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "length_under_floor",
    segment_no: 3,
    chapter_label: "第3章",
    chars: 1800,
    before_chars: 3000,
    floor_chars: 2760,
  });
  assert.ok(text.includes("1800 字"));
  assert.ok(text.includes("3000 字"));
  assert.ok(text.includes("2760 字"));
  assert.ok(text.includes("旧正文未改动"));
});

test("章号认不出来：带原因", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "chapter_identity",
    segment_no: 5,
    reason: "章标签为空",
  });
  assert.ok(text.includes("第 5 段"));
  assert.ok(text.includes("章标签为空"));
  assert.ok(text.includes("不能用段号顶替"));
});

test("强制设定卡冲突：带规则和旧正文保护说明", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "narrative_runtime",
    segment_no: 9,
    chapter_label: "第9章",
    narrative_runtime: {
      hard_violation_count: 1,
      blocking_evidence: [{ card: "信封", rule: "毁掉信" }],
    },
  });
  assert.ok(text.includes("第 9 段"));
  assert.ok(text.includes("信封：毁掉信"));
  assert.ok(text.includes("原正文保持不变"));
});

test("非阻断结构返回 null，交给通用兜底", () => {
  assert.equal(blockedDetailText({ error: "stale", message: "前提变了" }), null);
  assert.equal(blockedDetailText({ status: "blocked", blocked_by: "unknown_kind" }), null);
  assert.equal(blockedDetailText(null), null);
  assert.equal(blockedDetailText("字符串"), null);
});

test("缺字段不抛错，仍给出可读文案", () => {
  const text = blockedDetailText({
    status: "blocked",
    blocked_by: "continuity_conflict",
  });
  assert.ok(typeof text === "string");
  assert.ok(text.includes("这一段"));
  assert.ok(!text.includes("[object Object]"));
});
