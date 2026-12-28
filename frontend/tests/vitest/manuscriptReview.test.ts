import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import PlotEvidence from "@/components/PlotEvidence.vue";
import WorldEvidence from "@/components/WorldEvidence.vue";
import WorldMemory from "@/components/WorldMemory.vue";
import PlanEvidence from "@/components/PlanEvidence.vue";
import type { CreativeFeedbackOut, GenerationQuality } from "@/api/types";
import { manuscriptDiscussionHints, manuscriptReview } from "@/utils/manuscriptReview";

const segment = { id: 10, segment_no: 2, text_version: "a".repeat(64) };
const target = `generation:10:${segment.text_version}`;
const decision: CreativeFeedbackOut = {
  id: 5, project_id: 1, target_key: target, target_kind: "generation", feedback: "accepted",
  instruction: "", target_excerpt: "", segment_no: 2, agent_run_id: null, chat_session_id: null,
  created_at: null, revision: 1, preference: "", updated_at: null,
};
const report = (quality: GenerationQuality) => manuscriptReview({ ...segment, quality }, {});

it("shows the exact prose evidence and does not mark an old review as passed", () => {
  const checked = report({ chapter_evidence: {
    status: "repaired", chapter: 3, paragraphs: [2], items: [{
      id: "T1-cost", kind: "cost", thread: "谁拿走钥匙", state: "met",
      reason: "钥匙当场易手", sources: [{ paragraph: 2, start: 10, end: 17, quote: "钥匙塞进他手里" }],
    }],
  } }).results.find(item => item.label === "伏笔验收");
  expect(checked?.state).toBe("ok");
  expect(checked?.detail).toContain("第 2 段「钥匙塞进他手里」");
  const stale = report({ chapter_evidence: { status: "stale" } }).results
    .find(item => item.label === "伏笔验收");
  expect(stale?.state).toBe("unknown");
});

it("shows cross chapter continuity findings with both source passages", () => {
  const review = report({ chapter_evidence: {
    status: "passed", items: [{
      id: "T1-cost", kind: "cost", thread: "钥匙交接", state: "met", reason: "已交接",
      sources: [{ paragraph: 1, start: 0, end: 8, quote: "钥匙递给老周" }],
    }],
    continuity_review: {
      status: "review", prior_chapter: 6, chapter: 7,
      checks: [{
        id: "continuity:test-space",
        kind: "space", severity: "medium", reason: "出口构造前后不一致",
        prior_sources: [{ paragraph: 42, quote: "旧渠口被碎石堵着" }],
        sources: [{ paragraph: 39, quote: "尽头砌着五级砖阶" }],
      }],
    },
  } });
  const check = review.results.find(item => item.label === "跨章连续性");
  expect(check?.state).toBe("issue");
  expect(check?.detail).toContain("第 6 章「旧渠口被碎石堵着」");
  expect(check?.detail).toContain("第 7 章「尽头砌着五级砖阶」");
  expect(manuscriptDiscussionHints(review)).toContain("出口构造前后不一致");
});

it("keeps unavailable cross chapter checks separate from a clean result", () => {
  const review = report({ chapter_evidence: {
    status: "passed", items: [{
      id: "T1-cost", kind: "cost", thread: "钥匙交接", state: "met", reason: "已交接",
      sources: [{ paragraph: 1, start: 0, end: 8, quote: "钥匙递给老周" }],
    }],
    continuity_review: { status: "ambiguous", checks: [] },
  } });
  expect(review.results.find(item => item.label === "跨章连续性")).toMatchObject({
    state: "unknown", detail: "前章正文不唯一，未执行跨章核对",
  });
});

it("keeps an unproven clue visible beside the unchanged prose", () => {
  const check = report({ chapter_evidence: { status: "review", repair: "evidence_review", items: [{
    id: "T1-reader", kind: "reader", thread: "哪封信被盖过两次", state: "missing",
    reason: "印泥盒留下的痕迹无法确定是哪封信",
    sources: [{ paragraph: 3, start: 20, end: 27, quote: "盒里有两道印痕" }],
  }] } }).results.find(item => item.label === "伏笔验收");
  expect(check?.state).toBe("issue");
  expect(check?.detail).toContain("线索证据需核对，已保留现稿");
  expect(check?.detail).toContain("第 3 段「盒里有两道印痕」");
});

it("shows missing provenance when prior character knowledge has no valid source", () => {
  const check = report({ chapter_evidence: {
    status: "passed", items: [{
      id: "T1-character", kind: "character", thread: "谁寄的信", state: "met",
      reason: "本章未越权", sources: [{ paragraph: 1, start: 0, end: 5, quote: "她没有说" }],
    }],
    knowledge_sources: [{ chapter: 2, thread: "谁寄的信", planned: "林秋知道父亲寄信",
      state: "unverified", generation: 7, sources: [] }],
  } }).results.find(item => item.label === "伏笔验收");
  expect(check?.state).toBe("unknown");
  expect(check?.detail).toContain("历史知情依据 1 条待核对");
});

describe("稿本审阅", () => {
  it("多稿只展示验收数量和实际选择，终审弃选时保留原稿", () => {
    const base = { attempted: 4, passed: 2, before: 33 };
    const selected = report({ recall_revision: { ...base, status: "accepted", selected: "voice", after: 5 } });
    const line = selected.results.find(c => c.label === "旧句复用")!;
    expect(line.detail).toContain("试写 4 稿，2 稿通过复核。采用侧重对白的版本");
    expect(line.state).toBe("ok");
    const declined = report({ recall_revision: { ...base, status: "declined" } });
    expect(declined.issues[0].detail).toContain("保留原稿，终审未选中合适的改稿");
  });
  it("区分已采用的返修、被拒绝的候选和失效验收", () => {
    const check = (recall_revision: NonNullable<GenerationQuality["recall_revision"]>) =>
      report({ recall_revision }).results.find(c => c.label === "旧句复用")!;
    expect(check({ status: "accepted", before: 33, after: 5 })).toMatchObject({
      state: "ok", detail: expect.stringContaining("33 字降至 5 字"),
    });
    const rejected = check({ status: "rejected", failed: ["facts", "progress"], before: 33, after: 4 });
    expect(rejected.state).toBe("issue");
    expect(rejected.detail).toContain("事实、剧情推进未通过");
    expect(rejected.detail).not.toContain("4 字");
    expect(check({ status: "stale" }).state).toBe("unknown");
  });
  it("写前引文折叠展示，按稿件 ID 回看，过期后隐藏正文", async () => {
    const source = { chapter: 10, start: 30, quote: "星轨仪交给了守塔人。" };
    const recall = { items: [{ kind: "location", source, source_id: 321 }], expired: 0 };
    const wrapper = mount(WorldMemory, { props: { recall } });
    expect(wrapper.get("details").element.open).toBe(false);
    expect(wrapper.text()).toContain(source.quote);
    await wrapper.get("button").trigger("click");
    expect(wrapper.emitted("open")).toEqual([[321]]);
    await wrapper.setProps({ recall: { items: [], expired: 1 } });
    expect(wrapper.text()).toContain("1 条来源已失效");
    expect(wrapper.text()).not.toContain(source.quote);
    expect(wrapper.find("button").exists()).toBe(false);
    wrapper.unmount();
  });
  it("动作疑点进入讨论，推演通过不替代终稿复核", () => {
    const source = { chapter: 4, start: 0, quote: "她在门外拎起了柜里的药箱。" };
    const rehearsal = { status: "simulated", steps: 4, check: "issue" as const, source };
    const world = { status: "reviewed", facts: [], conflicts: [], rehearsal };
    const review = report({ world_state: world });
    expect(review.issues[0].detail).toContain("动作前提待核实");
    expect(manuscriptDiscussionHints(review)).toContain(source.quote);
    const wrapper = mount(WorldEvidence, { props: { report: world } });
    expect(wrapper.text()).toContain(source.quote);
    wrapper.unmount();
    const unknown = report({ world_state: { ...world,
      rehearsal: { status: "simulated", steps: 4, check: "unavailable" } } });
    expect(unknown.results.find(c => c.label === "场记")?.state).toBe("unknown");
    expect(manuscriptDiscussionHints(report({ world_state: { ...world, status: "stale" } }))).toBe("");
  });
  it("转折展示两章原文，过期场记隐藏关系证据", async () => {
    const before = { chapter: 4, start: 0, quote: "林柯变卖了遗物。" };
    const after = { chapter: 6, start: 0, quote: "沈遥收回了印章。" };
    const links = [{ kind: "relationship" as const, subjects: ["沈遥", "林柯"], before, after }];
    const world = { status: "reviewed", conflicts: [], facts: [], links };
    expect(report({ world_state: world }).results.find(c => c.label === "场记")?.detail).toContain("1 处转折");
    const wrapper = mount(WorldEvidence, { props: { report: world } });
    expect(wrapper.text()).toContain("关系与承诺 · 沈遥与林柯");
    expect(wrapper.findAll("blockquote").map(el => el.text())).toEqual([
      "前因 · 第4章" + before.quote, "后果 · 第6章" + after.quote,
    ]);
    expect(wrapper.find("button").exists()).toBe(false);
    await wrapper.setProps({ report: { ...world, links: [{ ...links[0], effect: "revoked" }] } });
    expect(wrapper.text()).toContain("收回授权 · 沈遥与林柯");
    await wrapper.setProps({ report: { ...world, status: "stale" } });
    expect(wrapper.text()).not.toContain(after.quote);
    wrapper.unmount();
  });
  it("场记支持对照原文和试改，旧证据不会进入讨论", async () => {
    const before = { chapter: 2, quote: "她只带上两根竹竿。", start: 2 };
    const after = { chapter: 2, quote: "她插下七八根竹竿。", start: 32 };
    const conflict = { kind: "quantity", subject: "竹竿", before, after, reason: "数量增加" };
    const world = { status: "reviewed", rejected: 1, conflicts: [conflict], facts: [] };
    const result = report({ world_state: world });
    expect(result.issues[0].detail).toContain("1 项未核实");
    expect(manuscriptDiscussionHints(result)).toContain(before.quote);
    const wrapper = mount(WorldEvidence, { props: { report: world } });
    expect(wrapper.findAll("blockquote").map(el => el.text())).toEqual(["第2章" + before.quote, "第2章" + after.quote]);
    await wrapper.get("button").trigger("click");
    expect(wrapper.emitted("revise")![0][0]).toEqual(conflict);
    wrapper.unmount();
    for (const patch of [{ status: "stale" }, { conflicts: [] }]) {
      const skipped = report({ world_state: { ...world, ...patch } });
      expect(skipped.results.find(c => c.label === "场记")?.state).toBe("unknown");
      expect(manuscriptDiscussionHints(skipped)).toBe("");
    }
  });
  it("总纲对照将阻碍排在前面，讨论时保留正文证据并排除不确定项", () => {
    const plan: NonNullable<GenerationQuality["plan_progress"]> = {
      status: "reviewed", start: 1, end: 10, omitted: 1,
      items: [
        { id: 1, due: 4, kind: "时间线", goal: "取信", status: "met", chapter: 6,
          quote: "邮差亲手把信给她", reason: "已经拿到" },
        { id: 2, due: 8, kind: "强化", goal: "辨认印记", status: "met", chapter: 7,
          quote: "认出父亲的旧印记", reason: "提早认出" },
        { id: 3, due: 3, kind: "时间线", goal: "同窗相遇", status: "uncertain", reason: "缺少证据" },
        { id: 4, due: 10, kind: "卷末转折", goal: "带信离港", status: "blocked", chapter: 10,
          quote: "她仍被拦在岸上", reason: "没赶上船" },
      ],
    };
    const review = report({ plan_progress: plan });
    const check = review.issues[0];
    expect(check.detail).toContain("1 项未检查");
    const wrapper = mount(PlanEvidence, { props: { items: check.targets! } });
    expect(wrapper.findAll("strong").map(el => el.text())).toEqual(["仍受阻", "证据不足", "晚 2 章", "早 1 章"]);
    expect(manuscriptDiscussionHints(review)).toContain("她仍被拦在岸上");
    expect(manuscriptDiscussionHints(review)).not.toContain("同窗相遇");
    wrapper.unmount();
    for (const patch of [{ status: "stale" }, { items: plan.items!.slice(0, 2) }, { items: [] }]) {
      const changed = report({ plan_progress: { ...plan, ...patch } });
      expect(changed.results.find(c => c.label === "总纲对照")?.state).toBe("unknown");
      expect(manuscriptDiscussionHints(changed)).toBe("");
    }
  });
  it("读者独知的进展可逐章核对，不把章中动作埋在结尾对白里", () => {
    const evidence = ["林照第一次走到渡口", "渡工依旧没有回来", "有人把缆绳悄悄割断"].map(
      (quote, i) => ({ quote, chapter: i + 1, state: i === 2 ? "读者知道有人破坏渡船" : "仍在等人" }));
    const review = report({ plot_progress: {
      status: "advanced", thread: "等渡工", reason: "林照还在等，读者看到了危险",
      changes: { world: true, character: false, reader: true }, evidence,
    } });
    const check = review.results.find(item => item.label === "三章推进")!;
    expect(check.detail).toContain("变化涉及局势、读者认知");
    expect(check.state).toBe("ok");
    const wrapper = mount(PlotEvidence, { props: { items: check.evidence! } });
    expect(wrapper.findAll("blockquote").map(item => item.text())).toEqual(evidence.map(e => e.quote));
    expect(wrapper.findAll("li")[2].text()).toContain("读者知道有人破坏渡船");
    wrapper.unmount();
  });
  it("三章推进提示携带逐章原文，失效报告不进入讨论", () => {
    const plot = {
      status: "stalled", thread: "查失踪账册", reason: "三次问询没有改变行动",
      suggestion: "排除一种可能", evidence: [2, 3, 4].map(chapter => ({
        chapter, quote: "仍旧没有看见那人", state: "线索不明",
      })),
    };
    const review = report({ plot_progress: plot });
    expect(review.issues[0].label).toBe("三章推进");
    expect(review.issues[0].evidence).toEqual(plot.evidence);
    expect(review.issues[0].detail).not.toContain("仍旧没有看见那人");
    expect(manuscriptDiscussionHints(review)).toContain("第4章「仍旧没有看见那人」");
    expect(manuscriptDiscussionHints(review)).toContain("排除一种可能");
    for (const status of ["stale", "invalid_evidence", "uncertain", "advanced"]) {
      const other = report({ plot_progress: { ...plot, status } });
      expect(manuscriptDiscussionHints(other)).toBe("");
      expect(other.results.find(c => c.label === "三章推进")?.state)
        .toBe(status === "advanced" ? "ok" : "unknown");
    }
  });
  it("主线推进时仍单列停滞支线，只有该线的证据进入返修讨论", () => {
    const plot: NonNullable<GenerationQuality["plot_progress"]> = {
      status: "advanced", threads: [
        { thread: "保管钥匙", axis: "decision", event: "resource", event_label: "资源或权限转移",
          reason: "她已经接过钥匙", status: "advanced", suggestion: "",
          evidence: [{ chapter: 3, state: "钥匙由她保管", quote: "她把钥匙收进口袋" }] },
        { thread: "寻找信使", axis: "investigation", event: "repeat", event_label: "局面未变",
          reason: "连续三章没有新线索", status: "stalled", suggestion: "检查能否排除一种可能",
          evidence: [1, 2, 3].map(chapter => ({ chapter, state: "没有消息", quote: "依然没人见过信使" })) },
      ],
    };
    const review = report({ plot_progress: plot });
    const transfer = review.results.find(c => c.label === "剧情线 1 · 抉择")!;
    expect(transfer.state).toBe("ok");
    const wrapper = mount(PlotEvidence, { props: { items: transfer.evidence! } });
    expect(wrapper.get("summary").text()).toBe("查看本线原文");
    wrapper.unmount();
    expect(review.issues.map(c => c.label)).toEqual(["剧情线 2 · 调查"]);
    expect(manuscriptDiscussionHints(review)).toContain("依然没人见过信使");
    expect(manuscriptDiscussionHints(review)).not.toContain("钥匙");
    expect(manuscriptDiscussionHints(report({ plot_progress: { ...plot, status: "stale" } }))).toBe("");
    plot.threads![1].evidence.splice(1, 1);
    expect(manuscriptDiscussionHints(report({ plot_progress: plot }))).toBe("");
  });
  it("只关闭完全匹配的稿本，改稿和其他生成记录必须重新决定", () => {
    const history = { [target]: decision };
    expect(manuscriptReview(segment, history).pending).toBe(false);
    expect(manuscriptReview({ ...segment, text_version: "b".repeat(64) }, history).pending).toBe(true);
    expect(manuscriptReview({ ...segment, id: 11 }, history).pending).toBe(true);
    expect(manuscriptReview(segment, { [target]: { ...decision, feedback: "revise" } }).pending).toBe(true);
    expect(manuscriptReview(segment, { [target]: { ...decision, feedback: "rejected" } }).pending).toBe(false);
    expect(manuscriptReview({ ...segment, text_version: undefined }, {}).target).toBeUndefined();
  });
  it("不存在报告、跳过和坏数据不能冒充通过", () => {
    expect(report({}).status).toBe("未检测");
    const result = report({ repetition: {verdict: "skipped_short"}, length: {verdict: "not_applicable"},
      summary_style: {verdict: "unknown"}, coherence: {findings: "bad"} });
    expect(result.results.every(c => c.state === "unknown")).toBe(true);
    expect(report({ repetition: { verdict: "ok" } }).status).toBe("部分未检测");
  });
  it("过滤已确认的疑点，独立标记截断和文体问题", () => {
    const result = report({ coherence: { acknowledged: ["t@1"], findings: [
      {key: "t@1", message: "旧问题"}, {key: "p@2", message: "视角切换"},
    ] }, truncated: true, summary_style: { verdict: "summary_style" } });
    expect(result.issues.map(c => c.label)).toEqual(["文体", "一致性", "结尾"]);
    expect(result.issues[1].detail).toBe("视角切换");
  });
  it("连续文风偏差单独进入审阅清单，并保留修正建议", () => {
    const result = report({ implicit_ai_detection: {
      calibration: { status: "calibrated", suggestions: ["减少连续碎句"] },
      calibration_trend: {
        status: "drifting", sample_count: 4,
        drift_dimensions: ["句子长度", "对白比例"],
        suggestions: ["增加长短句的切换"],
      },
    } });
    const trend = result.issues.find(item => item.label === "文风趋势");
    expect(trend?.state).toBe("issue");
    expect(trend?.detail).toContain("连续 4 段");
    expect(trend?.detail).toContain("增加长短句的切换");
  });
  it("展示多候选实际选择和剧情排序依据", () => {
    const result = report({ candidate_selection: {
      enabled: true, pool_size: 3, selected_rank: 2,
      candidates: [
        { rank: 1, accepted: false, reject: "字数不足" },
        { rank: 2, accepted: true, semantic: { score: 0.1 } },
        { rank: 3, accepted: true, semantic: { score: 0.3 } },
      ],
    } });
    const check = result.results.find(item => item.label === "候选择优");
    expect(check?.state).toBe("unknown");
    expect(check?.detail).toContain("生成 3 稿，选中第 2 稿，淘汰 1 稿");
    expect(check?.detail).toContain("剧情");
  });
  it("用生成顺序区分中选稿，原有疑点不归因于修订", () => {
    const result = report({
      candidate_selection: {
        enabled: true, pool_size: 2, selected_rank: 1, selected_source_index: 2,
        candidates: [
          { rank: 1, source_index: 2, accepted: true, semantic: { structure_blocking: true } },
          { rank: 2, source_index: 1, accepted: true, semantic: { runtime_status: "repair" } },
        ],
      },
      candidate_final_audit: { status: "needs_review", reasons: ["发现重复对白"] },
    });
    const pool = result.issues.find(item => item.label === "候选择优");
    expect(pool?.detail).toContain("选中第 2 稿");
    expect(pool?.detail).toContain("2 稿有剧情或连续性疑点");
    const audit = result.issues.find(item => item.label === "候选终审");
    expect(audit?.detail).toBe("终稿仍有疑点 · 发现重复对白");
  });
  it("明确标记未能核验的初稿引文", () => {
    const result = report({ candidate_selection: {
      enabled: true, pool_size: 3, selected_rank: 1, selected_source_index: 3,
      review: { status: "invalid_evidence" },
    } });
    const check = result.results.find(item => item.label === "候选择优");
    expect(check?.state).toBe("unknown");
    expect(check?.detail).toContain("选中第 3 稿");
    expect(check?.detail).toContain("保留原排序");
  });
  it("未知终审状态不能当作稳定", () => {
    const result = report({ candidate_final_audit: { status: "pending" } });
    expect(result.results.find(item => item.label === "候选终审")?.state).toBe("unknown");
  });
  it("把完整修订后的候选剧情漂移单独提示出来", () => {
    const result = report({ candidate_final_audit: {
      status: "drifted",
      reasons: ["完整修订后章纲覆盖率明显下降"],
    } });
    const check = result.results.find(item => item.label === "候选终审");
    expect(check).toMatchObject({ state: "issue" });
    expect(check?.detail).toContain("章纲覆盖率明显下降");
  });
  it("把角色运行时告警和逐条证据列入审阅清单", () => {
    const result = report({ narrative_runtime: {
      status: "warn",
      checks: {
        agency: {
          status: "warn",
          reasons: ["角色没有主动做决定"],
          evidence: [{ character: "许岚", action: "等待他人决定" }],
        },
      },
    } });
    const runtime = result.issues.find(item => item.label === "角色与场景");
    expect(runtime?.state).toBe("issue");
    expect(runtime?.detail).toContain("角色主动性：角色没有主动做决定");
    expect(runtime?.detail).toContain("证据：角色：许岚；行为：等待他人决定");
  });
  it("讨论提示优先保留角色与场景证据，再附其他审阅问题", () => {
    const result = report({
      repetition: { verdict: "degenerate" },
      narrative_runtime: {
        status: "warn",
        checks: {
          agency: { status: "warn", reasons: ["缺少主动选择"], evidence: [{ action: "停在门外" }] },
        },
      },
    });
    const hints = manuscriptDiscussionHints(result);
    expect(hints.indexOf("角色与场景：")).toBeLessThan(hints.indexOf("重复："));
    expect(hints).toContain("证据：行为：停在门外");
    expect(hints).toContain("重复：相似句段过多，建议合并重复描写");
  });
});

// ── 文风引擎（A3–A7）────────────────────────────────────────────────────

import { deslopLine } from "@/utils/manuscriptReview";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

describe("文风引擎", () => {
  it("L1 只给一行可读状态，不编造", () => {
    expect(deslopLine(undefined)).toBe("文风引擎：未触发");
    expect(deslopLine({})).toBe("文风引擎：未触发");
    expect(deslopLine({ deslop: { mode: "report", rounds: 0 } })).toBe("文风引擎：只报告，未改写");
    expect(deslopLine({ deslop: {
      rounds: 2, rewrite: { applied: true }, before_score: 7, after_score: 2,
    } })).toBe("文风引擎：改写 2 轮，AI 味 7 → 2");
    // QA-F2：`rewrite` 只是「最后一轮」，不能用来判断正文有没有被改过。
    expect(deslopLine({ deslop: {
      rounds: 3, before_score: 9, after_score: 4,
      rewrite: { applied: false }, stop_reason: "guard_rejected:字数越界",
    } })).toBe("文风引擎：改写 3 轮，AI 味 9 → 4（末轮未采纳）");
    // 一轮都没采纳 → 原稿确实没动。
    expect(deslopLine({ deslop: {
      rounds: 0, rewrite: { applied: false },
      rounds_detail: [{ round: 1, applied: false, reason: "字数越界" }],
      stop_reason: "guard_rejected:字数越界",
    } })).toBe("文风引擎：未改写，已保留原稿");
    expect(deslopLine({ deslop: { rounds: 2, restored: true } })).toBe("文风引擎：已还原为原稿");
  });

  it("L3 细节只在质量报告里，护栏拒绝原因可读", () => {
    const review = report({ deslop: {
      mode: "rewrite", rounds: 1, rewrite: { applied: false },
      rules: [{ id: "p_gaze", label: "凝视动作密集", count: 5, severity: "mid", hint: "" }],
      rounds_detail: [
        { round: 1, before_score: 7, after_score: 5, applied: true, reason: "", attempt: 1 },
        { round: 2, before_score: 5, after_score: 5, applied: false, reason: "字数越界", attempt: 2 },
      ],
      stop_reason: "guard_rejected:字数越界",
    } });
    const check = review.results.find(item => item.label === "文风引擎")!;
    // QA-F2：前 1 轮确实采纳过 → 正文已改，不能判成「已保留原稿」。
    expect(check.state).toBe("ok");
    expect(check.detail).toContain("改写 1 轮");
    expect(check.detail).toContain("末轮未采纳");
    expect(check.detail).toContain("凝视动作密集");
    expect(check.detail).toContain("第 2 轮字数越界");
    expect(check.detail).toContain("guard_rejected:字数越界");
  });

  it("V7：正文卡片上关于文风引擎的常驻元素 ≤ 1 行文字 + 1 个开关", () => {
    const source = readFileSync(
      resolve(__dirname, "../../src/components/WritingPanel.vue"), "utf-8");
    const line = source.match(/data-testid="deslop-line"/g) ?? [];
    const sw = source.match(/data-testid="deslop-switch"/g) ?? [];
    expect(line.length).toBe(1);
    expect(sw.length).toBe(1);
    // 「还原这一段」按钮不在常驻区：常驻区里不能出现还原入口。
    const head = source.slice(source.indexOf('<header class="wp-head">'),
      source.indexOf("</header>"));
    expect(head).not.toContain("deslop-restore");
    expect(head).not.toContain("restoreDeslop");
  });
});

// ── 分层交付与章节合同验收 ─────────────────────────────────────────────

type Delivery = NonNullable<GenerationQuality["delivery"]>;
type ContractAudit = NonNullable<GenerationQuality["authorial_contract_audit"]>;

const passingDelivery: Delivery = {
  version: "delivery-layers-v1",
  audit_required: true,
  audit_status: "reviewed",
  structure_passed: true,
  continuity_passed: true,
  authorial_passed: true,
  finale_required: false,
  finale_passed: null,
  literary_passed: null,
  literary_status: "not_automated",
  final_delivery_passed: true,
  status: "passed",
  blocking: [],
};

const passingAudit: ContractAudit = {
  version: "authorial-contract-audit-v1",
  schema: 1,
  status: "reviewed",
  chapter: 7,
  chapter_role: "climax",
  closing_chapter: false,
  required_change: "老周拆开信并承认那晚没拦姐姐",
  ending_action: null,
  must_not: ["不得让老周说出“我原谅你”"],
  must_not_results: [{
    id: "must_not_001",
    text: "不得让老周说出“我原谅你”",
    status: "satisfied",
    evidence: "老周把话咽了回去",
    evidence_verified: true,
  }],
  must_not_passed: true,
  required_change_check: {
    status: "satisfied",
    evidence: "老周拆开了那封信",
    evidence_verified: true,
  },
  required_change_passed: true,
  state_events: [{
    id: "state_7_01",
    subject: "船票",
    category: "object",
    action: "burned",
    resulting_state: "已烧毁",
    evidence: "船票卷成灰",
    evidence_verified: true,
    restriction_class: "unrecoverable",
    irreversible: true,
  }],
  prior_state_checks: [],
  ledger_after: [],
  focus_usage: [],
  finale_gate: null,
  continuity_passed: true,
  authorial_passed: true,
  finale_passed: null,
  blocking: [],
  warnings: [],
};

const failedBlocking: Delivery["blocking"] = [
  {
    layer: "authorial", code: "must_not_violated", ref: "must_not_001",
    message: "违反负向约束 must_not_001：不得让老周说出“我原谅你”",
    evidence: "老周说：我原谅你", reason: "正文直接说破原谅",
  },
  {
    layer: "continuity", code: "irreversible_state_violated", ref: "st_6_01",
    message: "不可逆状态冲突：船票 在第 6 章为“已烧毁”，本章再次出现/被撤销",
    evidence: "他从怀里摸出那张船票", reason: "已烧毁的船票再次出现",
    prior_evidence: "船票卷成灰",
  },
  {
    layer: "finale", code: "finale_ending_action_failed", ref: "ending_action",
    message: "终章收束门未通过：停在合同指定的最后动作上",
    evidence: "他转身走向渡口", reason: "最后动作之后又加了一段总结",
  },
];

const failedAudit: ContractAudit = {
  ...passingAudit,
  chapter_role: "finale",
  closing_chapter: true,
  ending_action: "老周把船票压在碗底",
  must_not_results: [{
    id: "must_not_001",
    text: "不得让老周说出“我原谅你”",
    status: "violated",
    evidence: "老周说：我原谅你",
    evidence_verified: true,
    reason: "正文直接说破原谅",
  }],
  must_not_passed: false,
  prior_state_checks: [{
    entry_id: "st_6_01",
    subject: "船票",
    prior_chapter: 6,
    prior_action: "burned",
    prior_state: "已烧毁",
    prior_evidence: "船票卷成灰",
    status: "violated",
    evidence: "他从怀里摸出那张船票",
    evidence_verified: true,
    reason: "已烧毁的船票再次出现",
    source: "llm+deterministic",
  }],
  continuity_passed: false,
  authorial_passed: false,
  finale_passed: false,
  finale_gate: {
    required: true,
    status: "failed",
    passed: false,
    checks: [
      {
        key: "no_theme_summary", label: "未把具体动作说破成主题总结",
        status: "failed", evidence: "原来原谅就是放下", evidence_verified: true,
        reason: "直接说破主题",
      },
      {
        key: "ending_action", label: "停在合同指定的最后动作上",
        status: "failed", evidence: "他转身走向渡口", evidence_verified: true,
        reason: "最后动作之后又加了一段总结",
      },
    ],
    last_paragraph: "老周说：我原谅你。",
    ending_action: "老周把船票压在碗底",
    required_change: "老周拆开信并承认那晚没拦姐姐",
  },
  blocking: failedBlocking,
  warnings: ["最终交付未通过"],
};

const failedDelivery: Delivery = {
  ...passingDelivery,
  continuity_passed: false,
  authorial_passed: false,
  finale_required: true,
  finale_passed: false,
  final_delivery_passed: false,
  status: "blocked",
  blocking: failedBlocking,
};

describe("分层交付与章节合同验收", () => {
  it("连续性/终章/作者性失败时最终交付必须未通过，且不被已采纳覆盖", () => {
    const review = manuscriptReview({
      ...segment,
      quality: { delivery: failedDelivery, authorial_contract_audit: failedAudit },
    }, { [target]: decision });
    expect(review.status).toBe("最终交付未通过");
    expect(review.status).not.toBe("已采纳");
    expect(review.finalDeliveryBlocked).toBe(true);
    const delivery = review.results[0];
    expect(delivery.label).toBe("最终交付");
    expect(delivery.state).toBe("issue");
    expect(delivery.detail).toContain("最终交付未通过");
    expect(delivery.detail).toContain("连续性未通过");
    expect(delivery.detail).toContain("作者性未通过");
    expect(delivery.detail).toContain("终章收束门未通过");
    expect(delivery.detail).toContain("文学表现未自动评估/需人工评审");
    expect(delivery.detail).toContain("他从怀里摸出那张船票");
    expect(delivery.detail).toContain("已烧毁的船票再次出现");
    expect(delivery.detail).toContain("老周说：我原谅你");
    expect(delivery.detail).toContain("船票卷成灰");

    const audit = review.results.find(item => item.label === "章节合同验收");
    expect(audit?.state).toBe("issue");
    expect(audit?.detail).toContain("must_not must_not_001");
    expect(audit?.detail).toContain("老周说：我原谅你");
    expect(audit?.detail).toContain("连续性违反");
    expect(audit?.detail).toContain("船票");
    expect(audit?.detail).toContain("已烧毁的船票再次出现");
    expect(audit?.detail).toContain("船票卷成灰");
    expect(audit?.detail).toContain("终章门「停在合同指定的最后动作上」未通过");
    expect(audit?.detail).toContain("他转身走向渡口");
    expect(audit?.detail).toContain("最后动作之后又加了一段总结");

    const hints = manuscriptDiscussionHints(review);
    expect(hints).toContain("最终交付阻断");
    expect(hints).toContain("他从怀里摸出那张船票");
    expect(hints).toContain("船票卷成灰");
    expect(hints).toContain("老周说：我原谅你");
  });

  it("即使 final_delivery_passed 被标成 true，连续性或终章失败也不能显示为通过", () => {
    const inconsistent: Delivery = {
      ...passingDelivery,
      continuity_passed: false,
      finale_required: true,
      finale_passed: false,
      blocking: [failedBlocking[1]],
    };
    const review = report({ delivery: inconsistent });
    expect(review.results[0].state).toBe("issue");
    expect(review.results[0].detail).toContain("最终交付未通过");
    expect(review.finalDeliveryBlocked).toBe(true);
    expect(review.status).toBe("最终交付未通过");
  });

  it("全部自动层通过时显示最终交付通过，并说明文学表现未自动评估", () => {
    const passedAudit: ContractAudit = {
      ...passingAudit,
      chapter_role: "finale",
      closing_chapter: true,
      ending_action: "老周把信放回桌上",
      finale_gate: {
        required: true,
        status: "passed",
        passed: true,
        checks: [{
          key: "ending_action", label: "停在合同指定的最后动作上",
          status: "passed", evidence: "老周把信放回桌上", evidence_verified: true,
        }],
        last_paragraph: "老周把信放回桌上。",
        ending_action: "老周把信放回桌上",
        required_change: "老周拆开信并承认那晚没拦姐姐",
      },
      finale_passed: true,
    };
    const passedDelivery: Delivery = {
      ...passingDelivery,
      finale_required: true,
      finale_passed: true,
    };
    const review = manuscriptReview({
      ...segment,
      quality: { delivery: passedDelivery, authorial_contract_audit: passedAudit },
    }, { [target]: decision });
    expect(review.finalDeliveryBlocked).toBe(false);
    expect(review.status).toBe("已采纳");
    const delivery = review.results[0];
    expect(delivery.state).toBe("ok");
    expect(delivery.detail).toContain("最终交付通过");
    expect(delivery.detail).toContain("结构通过");
    expect(delivery.detail).toContain("连续性通过");
    expect(delivery.detail).toContain("作者性通过");
    expect(delivery.detail).toContain("终章收束门通过");
    expect(delivery.detail).toContain("文学表现未自动评估/需人工评审");

    const audit = review.results.find(item => item.label === "章节合同验收");
    expect(audit?.state).toBe("ok");
    expect(audit?.detail).toContain("must_not 1/1");
    expect(audit?.detail).toContain("required_change 已核对");
    expect(audit?.detail).toContain("不可逆状态无冲突");
    expect(audit?.detail).toContain("终章门通过");
  });

  it("审计不可用时明确提示验收未完成、不能交付，且不伪造通过", () => {
    const unavailableAudit: ContractAudit = {
      ...passingAudit,
      status: "unavailable",
      required_change_check: {
        status: "uncertain", evidence: "", evidence_verified: false, reason: "验收未完成",
      },
      required_change_passed: null,
      must_not_results: [],
      must_not_passed: null,
      state_events: [],
      prior_state_checks: [],
      continuity_passed: null,
      authorial_passed: null,
      finale_passed: null,
      blocking: [{
        layer: "audit", code: "audit_unavailable",
        message: "章节合同验收模型不可用；本章不能视为最终交付通过",
        evidence: "provider timeout",
      }],
      warnings: [],
      error: "provider timeout",
    };
    const unavailableDelivery: Delivery = {
      ...passingDelivery,
      audit_status: "unavailable",
      continuity_passed: null,
      authorial_passed: null,
      final_delivery_passed: false,
      status: "blocked",
      blocking: [{
        layer: "audit", code: "audit_unavailable",
        message: "章节合同验收模型不可用；本章不能视为最终交付通过",
        evidence: "provider timeout",
      }],
    };
    const review = report({
      delivery: unavailableDelivery,
      authorial_contract_audit: unavailableAudit,
    });
    expect(review.finalDeliveryBlocked).toBe(true);
    expect(review.status).toBe("最终交付未通过");
    const delivery = review.results[0];
    expect(delivery.state).toBe("issue");
    expect(delivery.detail).toContain("连续性未评估");
    expect(delivery.detail).toContain("作者性未评估");
    expect(delivery.detail).not.toContain("连续性通过");
    expect(delivery.detail).not.toContain("作者性通过");
    const audit = review.results.find(item => item.label === "章节合同验收");
    expect(audit?.state).toBe("issue");
    expect(audit?.detail).toContain("验收未完成，不能交付");
    expect(audit?.detail).toContain("provider timeout");
    expect(manuscriptDiscussionHints(review)).toContain("provider timeout");
  });

  it("无 audit 不显示章节合同验收，无 delivery 不显示最终交付；审计单独失败也不被已采纳掩盖", () => {
    const onlyDelivery = report({ delivery: passingDelivery });
    expect(onlyDelivery.results.some(item => item.label === "最终交付")).toBe(true);
    expect(onlyDelivery.results.some(item => item.label === "章节合同验收")).toBe(false);

    const onlyAudit = manuscriptReview({
      ...segment,
      quality: { authorial_contract_audit: failedAudit },
    }, { [target]: decision });
    expect(onlyAudit.results.some(item => item.label === "最终交付")).toBe(false);
    const audit = onlyAudit.results.find(item => item.label === "章节合同验收");
    expect(audit?.state).toBe("issue");
    expect(onlyAudit.status).toBe("有疑点");
    expect(onlyAudit.status).not.toBe("已采纳");
  });
});

// ── Round 13：关键事实账本、母题上限、自动返修与证据定位修复 ─────────────

const r13Blocking: Delivery["blocking"] = [
  {
    layer: "continuity", code: "fact_contradicted", ref: "fact_5_03",
    message: "事实冲突（口供/知情断言）：那晚是否在船上 第 5 章为“不在”，本章出现冲突且无明确更新过程",
    evidence: "老周说那晚他在船上", reason: "同一说话人改口且未承认",
    prior_evidence: "老周说那晚他不在船上",
  },
  {
    layer: "continuity", code: "fact_uncertain", ref: "fact_5_04",
    message: "事实无法确认（位置）：老周 第 5 章为“船屋”",
    evidence: "老周去了码头", reason: "位置变化未确认更新过程",
    prior_evidence: "老周一直待在船屋",
  },
  {
    layer: "continuity", code: "fact_event_evidence_invalid", ref: "fact_6_03",
    message: "事实事件“时间/期限·试镜日期=后天”的证据未在正文逐字定位，事实账本不可信",
    evidence: "不存在的句子",
  },
  {
    layer: "authorial", code: "motif_cap_exceeded", ref: "ae_obs1",
    message: "焦点母题超出上限：ae_obs1 在正文出现 5 次（上限 3 次）",
    evidence: "他又把耳朵贴在收音机壳上", reason: "同一意象反复出现",
  },
];

const r13Repair: NonNullable<ContractAudit["repair"]> = {
  enabled: true,
  max_rounds: 2,
  rounds: 2,
  text_changed: true,
  outcome: "improved",
  initial_blocking: 4,
  final_blocking: 2,
  initial_score: [4, 3, 2],
  final_score: [2, 1, 0],
  history: [
    {
      round: 1, accepted: true, before_blocking: 4, after_blocking: 2,
      score: [2, 1, 0], candidate_chars: 1420,
    },
    {
      round: 2, accepted: false, before_blocking: 2, after_blocking: 2,
      score: [2, 1, 1], candidate_chars: 1500, reason: "no_improvement",
    },
  ],
};

const repairedAudit: ContractAudit = {
  ...passingAudit,
  chapter: 6,
  fact_events: [
    {
      id: "fact_6_01", category: "number", subject: "改记录时长", value: "30分钟",
      evidence: "老周说改记录花了三十分钟", evidence_verified: true,
    },
    {
      id: "fact_6_03", category: "time", subject: "试镜日期", value: "后天",
      evidence: "不存在的句子", evidence_verified: false,
    },
  ],
  prior_fact_checks: [
    {
      entry_id: "fact_5_01", category: "time", category_label: "时间/期限",
      subject: "试镜日期", value: "明天下午", prior_chapter: 5,
      prior_evidence: "试镜定在明天下午", status: "updated",
      evidence: "试镜改到后天", evidence_verified: true, reason: "明确写出改期过程",
    },
    {
      entry_id: "fact_5_02", category: "number", category_label: "数字/次数/数量",
      subject: "改记录时长", value: "20分钟", prior_chapter: 5,
      prior_evidence: "改记录只花了二十分钟", status: "consistent",
      evidence: "改记录花了二十分钟", evidence_verified: true,
    },
    {
      entry_id: "fact_5_03", category: "testimony", category_label: "口供/知情断言",
      subject: "那晚是否在船上", value: "不在", speaker: "老周", prior_chapter: 5,
      prior_evidence: "老周说那晚他不在船上", status: "contradicted",
      evidence: "老周说那晚他在船上", evidence_verified: true,
      reason: "同一说话人改口且未承认",
    },
    {
      entry_id: "fact_5_04", category: "location", category_label: "位置",
      subject: "老周", value: "船屋", prior_chapter: 5,
      prior_evidence: "老周一直待在船屋", status: "uncertain",
      evidence: "老周去了码头", evidence_verified: false,
      reason: "位置变化未确认更新过程",
    },
  ],
  fact_ledger_after: [
    {
      entry_id: "fact_5_02", category: "number", subject: "改记录时长", value: "30分钟",
      chapter: 6, evidence: "老周说改记录花了三十分钟", updated_by: "llm_updated",
    },
  ],
  fact_continuity_passed: false,
  continuity_passed: false,
  authorial_passed: false,
  focus_usage: [{
    entry_id: "ae_obs1", kind: "obsession", used: true, changed_since_last: true,
    mention_count: 5, motif_cap: 3, prior_mention_count: 2,
    overused: true, repeat_only: true, evidence: "他又把耳朵贴在收音机壳上",
    evidence_verified: true, change_note: "同一意象反复出现", status: "reviewed",
  }],
  motif_cap: 3,
  blocking: r13Blocking,
  repair: r13Repair,
  evidence_repair: {
    attempted: true,
    applied: true,
    issues_found: 2,
    issue_refs: ["prior_fact_checks:fact_5_04", "fact_events:fact_6_03"],
    before_score: [4, 3, 2],
    after_score: [4, 2, 1],
  },
  summary: {
    fact_events: 2,
    fact_ledger_after: 1,
    prior_fact_checks: 4,
    fact_contradicted: 1,
    fact_uncertain: 1,
    motif_overused: 1,
    blocking: 4,
  },
};

const repairedDelivery: Delivery = {
  ...passingDelivery,
  continuity_passed: false,
  authorial_passed: false,
  fact_continuity_passed: false,
  final_delivery_passed: false,
  status: "blocked",
  blocking: r13Blocking,
  repair: r13Repair,
};

describe("Round 13 关键事实账本、母题上限与返修", () => {
  it("事实连续性失败/事实冲突导致最终交付未通过，明细与讨论提示带事实证据", () => {
    const review = report({
      delivery: repairedDelivery,
      authorial_contract_audit: repairedAudit,
    });
    expect(review.status).toBe("最终交付未通过");
    expect(review.finalDeliveryBlocked).toBe(true);
    const delivery = review.results.find(item => item.label === "最终交付")!;
    expect(delivery.state).toBe("issue");
    expect(delivery.detail).toContain("最终交付未通过");
    expect(delivery.detail).toContain("连续性未通过");
    expect(delivery.detail).toContain("作者性未通过");
    expect(delivery.detail).toContain("事实冲突（口供/知情断言）");
    expect(delivery.detail).toContain("老周说那晚他在船上");
    expect(delivery.detail).toContain("老周说那晚他不在船上");

    const audit = review.results.find(item => item.label === "章节合同验收")!;
    expect(audit.state).toBe("issue");
    expect(audit.detail).toContain("事实账本：1 条记录");
    expect(audit.detail).toContain("事实事件 2 / 前序核对 4");
    expect(audit.detail).toContain("事实冲突 1 / 不确定 1");
    expect(audit.detail).toContain("母题超限 1");
    expect(audit.detail).toContain("自动返修 2 轮 outcome=improved（有改善）");
    expect(audit.detail).toContain("证据定位修复已采用");
    expect(audit.detail).toContain("连续性：事实冲突（口供/知情断言）");
    expect(audit.detail).toContain("那晚是否在船上 第 5 章为“不在”");
    expect(audit.detail).toContain("证据「老周说那晚他在船上」");
    expect(audit.detail).toContain("前章证据「老周说那晚他不在船上」");
    expect(audit.detail).toContain("同一说话人改口且未承认");
    expect(audit.detail).toContain("连续性：事实事件「时间/期限·试镜日期=后天」证据未核验");
    expect(audit.detail).toContain("作者性：焦点母题超出上限：ae_obs1 在正文出现 5 次（上限 3 次）");
    // 已在具体原因里说明的事实冲突，不再重复追加一条阻断文本。
    expect(audit.detail.match(/事实冲突（口供\/知情断言）/g)).toHaveLength(1);

    const hints = manuscriptDiscussionHints(review);
    expect(hints).toContain("最终交付阻断");
    expect(hints).toContain("事实冲突（口供/知情断言）");
    expect(hints).toContain("老周说那晚他在船上");
    expect(hints).toContain("老周说那晚他不在船上");
    expect(hints).toContain("焦点母题超出上限：ae_obs1 在正文出现 5 次（上限 3 次）");
    expect(hints).toContain("他又把耳朵贴在收音机壳上");

    const auditOnly = report({ authorial_contract_audit: repairedAudit });
    const auditHints = manuscriptDiscussionHints(auditOnly);
    expect(auditHints).toContain("章节合同验收阻断");
    expect(auditHints).toContain("老周说那晚他在船上");
    expect(auditHints).toContain("他又把耳朵贴在收音机壳上");

    // 仅 delivery.fact_continuity_passed=false（无 audit）也不能显示通过。
    const deliveryOnly = report({
      delivery: { ...passingDelivery, fact_continuity_passed: false },
    });
    expect(deliveryOnly.finalDeliveryBlocked).toBe(true);
    expect(deliveryOnly.results[0].state).toBe("issue");
    expect(deliveryOnly.results[0].detail).toContain("连续性未通过");
  });

  it("overused focus 导致作者性失败，即使汇总布尔值漏标也 fail-closed", () => {
    const overusedFocus = {
      entry_id: "ae_obs1", kind: "obsession", used: true, changed_since_last: true,
      mention_count: 5, motif_cap: 3, prior_mention_count: 2,
      overused: true, repeat_only: true, evidence: "他又把耳朵贴在收音机壳上",
      evidence_verified: true, change_note: "同一意象反复出现", status: "reviewed",
    };
    const audit: ContractAudit = {
      ...passingAudit,
      fact_events: [],
      prior_fact_checks: [],
      fact_ledger_after: [],
      fact_continuity_passed: true,
      authorial_passed: false,
      focus_usage: [overusedFocus],
      motif_cap: 3,
      blocking: [r13Blocking[3]],
    };
    const delivery: Delivery = {
      ...passingDelivery,
      authorial_passed: false,
      fact_continuity_passed: true,
      final_delivery_passed: false,
      status: "blocked",
      blocking: [r13Blocking[3]],
    };
    const review = report({ delivery, authorial_contract_audit: audit });
    expect(review.status).toBe("最终交付未通过");
    expect(review.finalDeliveryBlocked).toBe(true);
    expect(review.results[0].state).toBe("issue");
    expect(review.results[0].detail).toContain("最终交付未通过");
    expect(review.results[0].detail).toContain("作者性未通过");
    expect(review.results[0].detail).toContain("焦点母题超出上限");
    const auditRow = review.results.find(item => item.label === "章节合同验收")!;
    expect(auditRow.state).toBe("issue");
    expect(auditRow.detail).toContain("作者性：焦点母题超出上限：ae_obs1 在正文出现 5 次（上限 3 次）");
    expect(auditRow.detail).toContain("证据「他又把耳朵贴在收音机壳上」");
    expect(auditRow.detail).toContain("母题超限 1");
    expect(auditRow.detail).toContain("事实冲突 0 / 不确定 0");
    expect(auditRow.detail).not.toContain("自动返修"); // 未提供 repair 时不伪造返修摘要
    expect(manuscriptDiscussionHints(review)).toContain("他又把耳朵贴在收音机壳上");

    // 汇总 authorial_passed 仍为 true 且 blocking 为空：明细 overused 必须拦住。
    const hidden = report({
      delivery: { ...passingDelivery, authorial_passed: true, fact_continuity_passed: true },
      authorial_contract_audit: {
        ...passingAudit,
        authorial_passed: true,
        fact_continuity_passed: true,
        fact_events: [],
        prior_fact_checks: [],
        fact_ledger_after: [],
        focus_usage: [overusedFocus],
        motif_cap: 3,
        blocking: [],
      },
    });
    expect(hidden.finalDeliveryBlocked).toBe(true);
    expect(hidden.status).toBe("最终交付未通过");
    expect(hidden.results[0].state).toBe("issue");
    expect(hidden.results[0].detail).toContain("作者性未通过");
    const hiddenAudit = hidden.results.find(item => item.label === "章节合同验收")!;
    expect(hiddenAudit.state).toBe("issue");
    expect(hiddenAudit.detail).toContain("作者性：焦点母题超出上限");
    expect(hiddenAudit.detail).not.toContain("验收未通过（原因未明）");
    expect(manuscriptDiscussionHints(hidden)).toContain("焦点母题超出上限");
  });

  it("纯事实/状态全通过仍 ok，事实/母题/返修摘要出现在明细", () => {
    const cleanRepair: NonNullable<ContractAudit["repair"]> = {
      enabled: true,
      max_rounds: 2,
      rounds: 1,
      text_changed: true,
      outcome: "passed",
      initial_blocking: 1,
      final_blocking: 0,
      initial_score: [1, 0, 0],
      final_score: [0, 0, 0],
      history: [{
        round: 1, accepted: true, before_blocking: 1, after_blocking: 0,
        score: [0, 0, 0], candidate_chars: 1000,
      }],
    };
    const cleanAudit: ContractAudit = {
      ...passingAudit,
      fact_events: [{
        id: "fact_6_01", category: "number", subject: "改记录时长", value: "20分钟",
        evidence: "老周说改记录花了二十分钟", evidence_verified: true,
      }],
      prior_fact_checks: [
        {
          entry_id: "fact_5_01", category: "time", category_label: "时间/期限",
          subject: "试镜日期", value: "明天下午", prior_chapter: 5,
          prior_evidence: "试镜定在明天下午", status: "consistent",
          evidence: "阿宁说试镜改到明天下午", evidence_verified: true,
        },
        {
          entry_id: "fact_5_02", category: "number", category_label: "数字/次数/数量",
          subject: "改记录时长", value: "20分钟", prior_chapter: 5,
          prior_evidence: "改记录只花了二十分钟", status: "updated",
          evidence: "老周说改记录花了二十分钟", evidence_verified: true,
        },
        {
          entry_id: "fact_5_05", category: "custody", category_label: "持有人",
          subject: "旧表", value: "老周", holder: "老周", prior_chapter: 5,
          prior_evidence: "旧表由老周收着", status: "not_referenced",
          evidence: "", evidence_verified: false,
        },
      ],
      fact_ledger_after: [
        {
          entry_id: "fact_5_02", category: "number", subject: "改记录时长", value: "20分钟",
          chapter: 6, evidence: "老周说改记录花了二十分钟", updated_by: "llm_updated",
        },
        {
          entry_id: "fact_5_05", category: "custody", subject: "旧表", value: "老周",
          holder: "老周", chapter: 5, evidence: "旧表由老周收着",
        },
      ],
      fact_continuity_passed: true,
      focus_usage: [{
        entry_id: "ae_obs2", kind: "scene_priority", used: true, changed_since_last: true,
        mention_count: 1, motif_cap: 3, overused: false, repeat_only: false,
        evidence: "老周把旧表交给阿宁", evidence_verified: true,
      }],
      motif_cap: 3,
      repair: cleanRepair,
      evidence_repair: {
        attempted: true,
        applied: true,
        issues_found: 1,
        issue_refs: ["fact_events:fact_6_01"],
        before_score: [1, 0, 0],
        after_score: [0, 0, 0],
      },
      summary: {
        fact_events: 1,
        fact_ledger_after: 2,
        prior_fact_checks: 3,
        fact_contradicted: 0,
        fact_uncertain: 0,
        motif_overused: 0,
      },
    };
    const cleanDelivery: Delivery = {
      ...passingDelivery,
      fact_continuity_passed: true,
      repair: cleanRepair,
    };
    const review = report({ delivery: cleanDelivery, authorial_contract_audit: cleanAudit });
    expect(review.finalDeliveryBlocked).toBe(false);
    const delivery = review.results[0];
    expect(delivery.state).toBe("ok");
    expect(delivery.detail).toContain("最终交付通过");
    expect(delivery.detail).toContain("连续性通过");
    expect(delivery.detail).toContain("作者性通过");
    const audit = review.results.find(item => item.label === "章节合同验收")!;
    expect(audit.state).toBe("ok");
    expect(audit.detail).toContain("must_not 1/1");
    expect(audit.detail).toContain("不可逆状态无冲突");
    expect(audit.detail).toContain("事实账本：2 条记录");
    expect(audit.detail).toContain("事实事件 1 / 前序核对 3");
    expect(audit.detail).toContain("事实冲突 0 / 不确定 0");
    expect(audit.detail).toContain("母题超限 0");
    expect(audit.detail).toContain("自动返修 1 轮 outcome=passed（复验通过）");
    expect(audit.detail).toContain("证据定位修复已采用");
    expect(manuscriptDiscussionHints(review)).not.toContain("阻断");
  });

  it("返修失败与证据定位修复未采用在明细中说明，且 fail-closed", () => {
    const failedRepair: NonNullable<ContractAudit["repair"]> = {
      enabled: true,
      max_rounds: 2,
      rounds: 1,
      text_changed: false,
      outcome: "failed",
      initial_blocking: 2,
      final_blocking: 2,
      initial_score: [2, 2, 1],
      final_score: [2, 2, 1],
      history: [{
        round: 1, accepted: false, before_blocking: 2, after_blocking: 2,
        score: [2, 2, 2], candidate_chars: 1000, reason: "no_improvement",
      }],
    };
    const audit: ContractAudit = {
      ...passingAudit,
      fact_events: [],
      prior_fact_checks: [],
      fact_ledger_after: [],
      fact_continuity_passed: true,
      focus_usage: [],
      blocking: [],
      repair: failedRepair,
      evidence_repair: {
        attempted: true,
        applied: false,
        issues_found: 1,
        issue_refs: ["prior_fact_checks:fact_5_03"],
        before_score: [2, 2, 1],
        after_score: [2, 2, 1],
        error: "TimeoutError: provider timeout",
        note: "keep original",
      },
    };
    const delivery: Delivery = {
      ...passingDelivery,
      fact_continuity_passed: true,
      repair: failedRepair,
    };
    const review = report({ delivery, authorial_contract_audit: audit });
    expect(review.finalDeliveryBlocked).toBe(true);
    expect(review.status).toBe("最终交付未通过");
    expect(review.results[0].state).toBe("issue");
    const auditRow = review.results.find(item => item.label === "章节合同验收")!;
    expect(auditRow.state).toBe("issue");
    expect(auditRow.detail).toContain("自动返修未通过：1 轮，阻断 2 → 2，正文未改（返修失败（failed））");
    expect(auditRow.detail).toContain("证据定位修复未采用：TimeoutError: provider timeout");
    expect(auditRow.detail).toContain("自动返修 1 轮 outcome=failed（返修失败）");
    expect(auditRow.detail).toContain("证据定位修复未采用");
    expect(manuscriptDiscussionHints(review)).toContain("自动返修未通过");
    expect(manuscriptDiscussionHints(review)).toContain("证据定位修复未采用");
  });
});
