import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import ContractAcceptanceReport from "@/components/ContractAcceptanceReport.vue";
import type { GenerationQuality } from "@/api/types";

type Delivery = NonNullable<GenerationQuality["delivery"]>;
type Audit = NonNullable<GenerationQuality["authorial_contract_audit"]>;
type Blocking = Delivery["blocking"];

function passingDelivery(over: Partial<Delivery> = {}): Delivery {
  return {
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
    note: "final_delivery_passed 表示自动结构/连续性/作者性/终章门通过；文学表现需人工或独立评审，未自动判定。",
    ...over,
  };
}

function passingAudit(over: Partial<Audit> = {}): Audit {
  return {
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
    attempts: 1,
    ...over,
  };
}

const blockedBlocking: Blocking = [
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

function blockedQuality(): GenerationQuality {
  const audit = passingAudit({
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
    ledger_after: [
      {
        entry_id: "st_6_01", subject: "船票", category: "object", action: "burned",
        state: "已烧毁", chapter: 6, evidence: "船票卷成灰", restriction_class: "unrecoverable",
      },
      {
        entry_id: "st_7_01", subject: "信", category: "object", action: "opened",
        state: "已拆开", chapter: 7, evidence: "老周拆开了那封信", restriction_class: "state",
      },
    ],
    focus_usage: [{
      entry_id: "ae_obs1", kind: "obsession", used: true, changed_since_last: false,
      evidence: "他又把耳朵贴在收音机壳上", evidence_verified: true,
      change_note: "同一意象原样复读", status: "reviewed",
    }],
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
    continuity_passed: false,
    authorial_passed: false,
    finale_passed: false,
    blocking: blockedBlocking,
    warnings: ["最终交付未通过", "连续性未通过：1 项不可逆状态/证据问题"],
  });
  const delivery = passingDelivery({
    continuity_passed: false,
    authorial_passed: false,
    finale_required: true,
    finale_passed: false,
    final_delivery_passed: false,
    status: "blocked",
    blocking: blockedBlocking,
  });
  return { delivery, authorial_contract_audit: audit };
}

function passedQuality(): GenerationQuality {
  const audit = passingAudit({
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
  });
  const delivery = passingDelivery({
    finale_required: true,
    finale_passed: true,
  });
  return { delivery, authorial_contract_audit: audit };
}

function mountReport(quality?: GenerationQuality | null) {
  return mount(ContractAcceptanceReport, { props: { quality } });
}

describe("ContractAcceptanceReport（分层交付 + 章节合同验收）", () => {
  it("最终交付未通过醒目警示，五层状态不把文学表现或失败层显示为通过", () => {
    const wrapper = mountReport(blockedQuality());
    const report = wrapper.get('[data-testid="acceptance-report"]');
    expect(report.text()).toContain("交付验收");
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.attributes("data-passed")).toBe("false");
    expect(verdict.text()).toContain("连续性未通过");
    expect(verdict.classes()).toContain("tone-fail");
    expect(wrapper.get('[data-testid="acceptance-explainer"]').text())
      .toContain("最终交付 = 自动结构 + 连续性 + 作者性 + 终章收束门");
    expect(wrapper.get('[data-testid="acceptance-explainer"]').text())
      .toContain("不代表文学表现已经过");

    expect(wrapper.get('[data-testid="acceptance-layer-structure"]').text()).toContain("结构通过");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性未通过");
    expect(wrapper.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("作者性未通过");
    const literary = wrapper.get('[data-testid="acceptance-layer-literary"]');
    expect(literary.text()).toContain("文学表现未自动评估/需人工评审");
    expect(literary.text()).not.toContain("通过");
    expect(wrapper.get('[data-testid="acceptance-layer-finale"]').text()).toContain("终章收束门未通过");
    wrapper.unmount();
  });

  it("展示阻断原因、must_not 逐条结果、required_change 状态与原文证据", () => {
    const wrapper = mountReport(blockedQuality());
    const blocking = wrapper.get('[data-testid="acceptance-blocking"]');
    expect((blocking.element as HTMLDetailsElement).open).toBe(true);
    expect(blocking.text()).toContain("阻断原因（3）");
    const items = wrapper.findAll('[data-testid="acceptance-blocking-item"]');
    expect(items).toHaveLength(3);
    expect(items[0].attributes("data-layer")).toBe("authorial");
    expect(items[0].text()).toContain("违反负向约束 must_not_001");
    expect(items[0].text()).toContain("原文证据：「老周说：我原谅你」");
    expect(items[0].text()).toContain("原因：正文直接说破原谅");
    expect(items[1].text()).toContain("连续性");
    expect(items[1].text()).toContain("原文证据：「他从怀里摸出那张船票」");
    expect(items[1].text()).toContain("前章证据：「船票卷成灰」");
    expect(items[2].text()).toContain("终章门");
    expect(items[2].text()).toContain("终章收束门未通过");

    const mustNot = wrapper.get('[data-testid="acceptance-must-not"]');
    expect(mustNot.text()).toContain("must_not_001");
    expect(mustNot.text()).toContain("不得让老周说出“我原谅你”");
    expect(mustNot.text()).toContain("违反（violated）");
    expect(mustNot.text()).toContain("原文证据：「老周说：我原谅你」");
    expect(mustNot.text()).toContain("已核验");
    expect(mustNot.text()).toContain("0/1 满足");
    expect(mustNot.text()).toContain("1 违反");

    const required = wrapper.get('[data-testid="acceptance-required-change"]');
    expect(required.text()).toContain("required_change：老周拆开信并承认那晚没拦姐姐");
    expect(required.text()).toContain("已兑现（satisfied）");
    expect(required.text()).toContain("原文证据：「老周拆开了那封信」");
    expect(wrapper.get('[data-testid="acceptance-required-status"]').attributes("data-status")).toBe("satisfied");
    wrapper.unmount();
  });

  it("展示状态事件、前序状态核对、终章门逐项证据、账本与焦点冷却", () => {
    const wrapper = mountReport(blockedQuality());
    const audit = wrapper.get('[data-testid="acceptance-audit"]');
    expect(audit.text()).toContain("已完成（reviewed）");
    expect(audit.text()).toContain("第 7 章");
    expect(audit.text()).toContain("终章");
    expect(audit.text()).toContain("收束章");

    const events = wrapper.get('[data-testid="acceptance-state-events"]');
    expect(events.text()).toContain("船票");
    expect(events.text()).toContain("烧毁（burned）");
    expect(events.text()).toContain("状态：已烧毁");
    expect(events.text()).toContain("原文证据：「船票卷成灰」");
    expect(events.text()).toContain("已核验");
    expect(events.text()).toContain("不可逆");

    const prior = wrapper.get('[data-testid="acceptance-prior-check"]');
    expect(prior.text()).toContain("船票");
    expect(prior.text()).toContain("st_6_01");
    expect(prior.text()).toContain("前章第 6 章状态：已烧毁");
    expect(prior.text()).toContain("违反（violated）");
    expect(prior.text()).toContain("前章证据：「船票卷成灰」");
    expect(prior.text()).toContain("本章证据：「他从怀里摸出那张船票」");
    expect(prior.text()).toContain("原因：已烧毁的船票再次出现");

    const finale = wrapper.get('[data-testid="acceptance-finale-gate"]');
    expect(finale.text()).toContain("终章收束门");
    expect(finale.text()).toContain("未通过（failed）");
    expect(wrapper.get('[data-testid="acceptance-finale-status"]').attributes("data-status")).toBe("failed");
    const checks = wrapper.findAll('[data-testid="acceptance-finale-check"]');
    expect(checks).toHaveLength(2);
    expect(checks[0].text()).toContain("未把具体动作说破成主题总结");
    expect(checks[0].text()).toContain("未通过（failed）");
    expect(checks[0].text()).toContain("原文证据：「原来原谅就是放下」");
    expect(checks[0].text()).toContain("原因：直接说破主题");
    expect(checks[1].text()).toContain("停在合同指定的最后动作上");
    expect(checks[1].text()).toContain("原文证据：「他转身走向渡口」");
    expect(checks[1].text()).toContain("原因：最后动作之后又加了一段总结");
    expect(finale.text()).toContain("结尾最后动作 ending_action：老周把船票压在碗底");
    expect(finale.text()).toContain("老周说：我原谅你。");

    const extra = wrapper.get('[data-testid="acceptance-ledger-extra"]');
    expect(extra.text()).toContain("状态账本与焦点冷却（账本 2 条 · 焦点 1 条）");
    expect(extra.text()).toContain("已拆开");
    expect(extra.text()).toContain("ae_obs1");
    expect(extra.text()).toContain("仅复读（冷却 2 章）");
    expect(extra.text()).toContain("同一意象原样复读");
    expect(extra.text()).toContain("原文证据：「他又把耳朵贴在收音机壳上」");
    wrapper.unmount();
  });

  it("全部自动层通过时显示最终交付通过，文学表现仍不显示通过", () => {
    const wrapper = mountReport(passedQuality());
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：通过");
    expect(verdict.text()).not.toContain("未通过");
    expect(verdict.attributes("data-passed")).toBe("true");
    expect(verdict.classes()).toContain("tone-pass");
    expect(wrapper.get('[data-testid="acceptance-layer-structure"]').text()).toContain("结构通过");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性通过");
    expect(wrapper.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("作者性通过");
    expect(wrapper.get('[data-testid="acceptance-layer-finale"]').text()).toContain("终章收束门通过");
    const literary = wrapper.get('[data-testid="acceptance-layer-literary"]');
    expect(literary.text()).toContain("未自动评估/需人工评审");
    expect(literary.text()).not.toContain("通过");
    expect(literary.attributes("data-state")).toBe("not_automated");
    expect(wrapper.get('[data-testid="acceptance-must-not"]').text()).toContain("满足（satisfied）");
    expect(wrapper.get('[data-testid="acceptance-must-not"]').text()).toContain("1/1 满足");
    expect(wrapper.find('[data-testid="acceptance-blocking"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="acceptance-audit-unfinished"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="acceptance-finale-status"]').text()).toBe("通过（passed）");
    wrapper.unmount();
  });

  it("仅结构层交付（未启用章节合同验收）明确标注，不冒充连续性/作者性已验收", () => {
    const quality: GenerationQuality = {
      delivery: passingDelivery({
        audit_required: false,
        audit_status: "not_applicable",
        continuity_passed: null,
        authorial_passed: null,
        finale_required: false,
        finale_passed: null,
        status: "structure_only",
        final_delivery_passed: true,
        note: "未配置章节合同验收；沿用结构闸门口径，不代表连续性或文学表现已验收。",
      }),
    };
    const wrapper = mountReport(quality);
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：通过（仅结构层）");
    expect(verdict.attributes("data-passed")).toBe("true");
    expect(verdict.classes()).toContain("tone-warn");
    expect(verdict.text()).toContain("未启用章节合同验收");
    expect(wrapper.get('[data-testid="acceptance-layer-structure"]').text()).toContain("结构通过");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性未启用");
    expect(wrapper.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("作者性未启用");
    expect(wrapper.get('[data-testid="acceptance-layer-finale"]').text()).toContain("终章收束门未启用");
    expect(wrapper.get('[data-testid="acceptance-layer-literary"]').text()).toContain("未自动评估/需人工评审");
    expect(wrapper.find('[data-testid="acceptance-finale-gate"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="acceptance-audit"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="acceptance-audit-unfinished"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("审计不可用时明确提示“验收未完成，不能交付”，不显示通过", () => {
    const audit = passingAudit({
      status: "unavailable",
      must_not: ["不得让老周说出“我原谅你”", "不得新增第二个知情者"],
      must_not_results: [],
      must_not_passed: null,
      required_change_check: {
        status: "uncertain", evidence: "", evidence_verified: false, reason: "验收未完成",
      },
      required_change_passed: null,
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
      attempts: 2,
    });
    const delivery = passingDelivery({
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
    });
    const wrapper = mountReport({ delivery, authorial_contract_audit: audit });
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.text()).toContain("章节合同验收未完成");
    expect(verdict.classes()).toContain("tone-fail");
    const unfinished = wrapper.get('[data-testid="acceptance-audit-unfinished"]');
    expect(unfinished.text()).toContain("验收未完成，不能交付");
    expect(unfinished.text()).toContain("审计暂不可用");
    expect(unfinished.text()).toContain("provider timeout");
    expect(wrapper.get('[data-testid="acceptance-audit-status"]').text()).toBe("不可用（unavailable）");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性未评估");
    expect(wrapper.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("作者性未评估");
    expect(wrapper.get('[data-testid="acceptance-layer-finale"]').text()).toContain("终章收束门未启用");
    // 审计未返回逐条结果时，已配置的 must_not 按无法确认展示，不冒充满足。
    const mustNotRows = wrapper.findAll('[data-testid="acceptance-must-not-item"]');
    expect(mustNotRows).toHaveLength(2);
    expect(mustNotRows[0].text()).toContain("must_not_001");
    expect(mustNotRows[0].text()).toContain("无法确认（uncertain）");
    expect(mustNotRows[0].text()).toContain("验收未完成");
    expect(mustNotRows[0].attributes("data-status")).toBe("uncertain");
    expect(wrapper.get('[data-testid="acceptance-required-change"]').text()).toContain("无法确认（uncertain）");
    expect(wrapper.text()).not.toContain("最终交付：通过");
    wrapper.unmount();
  });

  it("final_delivery_passed 为 true 但连续性/终章显式失败时仍判定未通过", () => {
    const audit = passingAudit({
      continuity_passed: false,
      finale_passed: false,
      finale_gate: {
        required: true,
        status: "failed",
        passed: false,
        checks: [{
          key: "ending_action", label: "停在合同指定的最后动作上",
          status: "failed", evidence: "他转身走向渡口", evidence_verified: true,
          reason: "最后动作之后又加了一段总结",
        }],
        last_paragraph: "他转身走向渡口。",
        ending_action: "老周把船票压在碗底",
        required_change: null,
      },
      blocking: [blockedBlocking[2]],
    });
    const delivery = passingDelivery({
      continuity_passed: false,
      authorial_passed: false,
      finale_required: true,
      finale_passed: false,
      final_delivery_passed: true,
      blocking: [blockedBlocking[2]],
    });
    const wrapper = mountReport({ delivery, authorial_contract_audit: audit });
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.text()).not.toContain("最终交付：通过");
    expect(verdict.attributes("data-passed")).toBe("false");
    expect(verdict.classes()).toContain("tone-fail");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性未通过");
    expect(wrapper.get('[data-testid="acceptance-layer-finale"]').text()).toContain("终章收束门未通过");
    wrapper.unmount();
  });

  it("只有 audit 没有 delivery 时不宣称最终交付通过；旧数据完全不渲染", () => {
    const wrapper = mountReport({ authorial_contract_audit: blockedQuality().authorial_contract_audit });
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.text()).toContain("缺少分层交付结论");
    expect(wrapper.get('[data-testid="acceptance-missing-delivery"]').text())
      .toContain("不能视为最终交付通过");
    expect(wrapper.get('[data-testid="acceptance-layer-structure"]').text()).toContain("结构未评估");
    expect(wrapper.get('[data-testid="acceptance-must-not"]').text()).toContain("must_not_001");
    wrapper.unmount();

    const legacy = mountReport({});
    expect(legacy.find('[data-testid="acceptance-report"]').exists()).toBe(false);
    expect(legacy.html()).toBe("<!--v-if-->");
    legacy.unmount();

    const empty = mountReport(undefined);
    expect(empty.find('[data-testid="acceptance-report"]').exists()).toBe(false);
    empty.unmount();
  });
});
