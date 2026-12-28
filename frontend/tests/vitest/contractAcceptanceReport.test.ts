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

type Repair = NonNullable<Audit["repair"]>;
type EvidenceRepair = NonNullable<Audit["evidence_repair"]>;

const factBlocking: Blocking = [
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
    layer: "continuity", code: "fact_event_evidence_invalid", ref: "fact_6_04",
    message: "事实事件“时间/期限·试镜日期=后天”的证据未在正文逐字定位，事实账本不可信",
    evidence: "试镜不可能在不存在的地方",
  },
  {
    layer: "authorial", code: "motif_cap_exceeded", ref: "ae_obs1",
    message: "焦点母题超出上限：ae_obs1 在正文出现 5 次（上限 3 次）",
    evidence: "他又把耳朵贴在收音机壳上", reason: "同一意象反复出现",
  },
];

const factEvents: NonNullable<Audit["fact_events"]> = [
  {
    id: "fact_6_01", category: "number", subject: "改记录时长", value: "30分钟",
    evidence: "老周说改记录花了三十分钟", evidence_verified: true,
  },
  {
    id: "fact_6_02", category: "custody", subject: "旧表", value: "阿宁", holder: "阿宁",
    evidence: "老周把旧表交给阿宁", evidence_verified: true,
  },
  {
    id: "fact_6_03", category: "testimony", subject: "那晚是否在船上", value: "在船上", speaker: "老周",
    evidence: "老周说那晚他在船上", evidence_verified: true,
  },
  {
    id: "fact_6_04", category: "time", subject: "试镜日期", value: "后天",
    evidence: "试镜不可能在不存在的地方", evidence_verified: false,
  },
];

const priorFactChecks: NonNullable<Audit["prior_fact_checks"]> = [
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
  {
    entry_id: "fact_5_05", category: "custody", category_label: "持有人",
    subject: "旧表", value: "老周", holder: "老周", prior_chapter: 5,
    prior_evidence: "旧表由老周收着", status: "not_referenced",
    evidence: "", evidence_verified: false,
  },
];

const factLedgerAfter: NonNullable<Audit["fact_ledger_after"]> = [
  {
    entry_id: "fact_5_02", category: "number", subject: "改记录时长", value: "30分钟",
    chapter: 6, evidence: "老周说改记录花了三十分钟", updated_by: "llm_updated",
  },
  {
    entry_id: "fact_5_03", category: "testimony", subject: "那晚是否在船上", value: "不在",
    speaker: "老周", chapter: 5, evidence: "老周说那晚他不在船上",
  },
  {
    entry_id: "fact_5_05", category: "custody", subject: "旧表", value: "阿宁", holder: "阿宁",
    chapter: 6, evidence: "老周把旧表交给阿宁", updated_by: "deterministic_transfer",
  },
];

const factFocusUsage: Audit["focus_usage"] = [
  {
    entry_id: "ae_obs1", kind: "obsession", used: true, changed_since_last: true,
    mention_count: 5, motif_cap: 3, prior_mention_count: 2,
    overused: true, repeat_only: true, evidence: "他又把耳朵贴在收音机壳上",
    evidence_verified: true, change_note: "同一意象反复出现", status: "reviewed",
  },
  {
    entry_id: "ae_obs2", kind: "scene_priority", used: true, changed_since_last: true,
    mention_count: 1, motif_cap: 3, overused: false, repeat_only: false,
    evidence: "老周把旧表交给阿宁", evidence_verified: true,
    change_note: "带来新信息", status: "reviewed",
  },
];

const factRepair: Repair = {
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

const factEvidenceRepair: EvidenceRepair = {
  attempted: true,
  applied: true,
  issues_found: 2,
  issue_refs: ["prior_fact_checks:fact_5_04", "fact_events:fact_6_04"],
  before_score: [4, 3, 2],
  after_score: [4, 2, 1],
};

function factQuality(
  auditOver: Partial<Audit> = {},
  deliveryOver: Partial<Delivery> = {},
): GenerationQuality {
  const audit = passingAudit({
    chapter: 6,
    fact_events: factEvents,
    prior_fact_checks: priorFactChecks,
    fact_ledger_after: factLedgerAfter,
    focus_usage: factFocusUsage,
    motif_cap: 3,
    fact_continuity_passed: false,
    continuity_passed: false,
    authorial_passed: false,
    blocking: factBlocking,
    warnings: [
      "连续性未通过：3 项不可逆状态/事实/证据问题",
      "焦点母题超出上限：ae_obs1(5>3)",
    ],
    repair: factRepair,
    evidence_repair: factEvidenceRepair,
    summary: {
      fact_events: 4,
      fact_ledger_after: 3,
      prior_fact_checks: 5,
      fact_contradicted: 1,
      fact_uncertain: 1,
      motif_overused: 1,
      blocking: 4,
    },
    ...auditOver,
  });
  const delivery = passingDelivery({
    continuity_passed: false,
    authorial_passed: false,
    fact_continuity_passed: false,
    final_delivery_passed: false,
    status: "blocked",
    blocking: factBlocking,
    repair: factRepair,
    ...deliveryOver,
  });
  return { delivery, authorial_contract_audit: audit };
}

function repairOnlyQuality(
  repair: Repair,
  auditOver: Partial<Audit> = {},
  deliveryOver: Partial<Delivery> = {},
): GenerationQuality {
  const audit = passingAudit({
    fact_events: [],
    prior_fact_checks: [],
    fact_ledger_after: [],
    fact_continuity_passed: true,
    focus_usage: [],
    blocking: [],
    repair,
    ...auditOver,
  });
  return {
    delivery: passingDelivery({ repair, ...deliveryOver }),
    authorial_contract_audit: audit,
  };
}

describe("ContractAcceptanceReport（关键事实账本、母题上限与自动返修）", () => {
  it("展示关键事实账本：前序核对、事实事件、折叠事实账本与事实连续性失败警示", () => {
    const wrapper = mountReport(factQuality());
    const verdict = wrapper.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.attributes("data-passed")).toBe("false");
    expect(wrapper.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("连续性未通过");
    expect(wrapper.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("作者性未通过");

    const facts = wrapper.get('[data-testid="acceptance-fact-ledger-section"]');
    expect(facts.text()).toContain("关键事实账本");
    expect(facts.text()).toContain("前序核对 5 条");
    expect(facts.text()).toContain("事实事件 4 条");
    expect(facts.text()).toContain("事实账本 3 条");
    expect(facts.text()).toContain("冲突 1");
    expect(facts.text()).toContain("不确定 1");
    expect(facts.text()).toContain("母题超限 1");

    const continuity = wrapper.get('[data-testid="acceptance-fact-continuity"]');
    expect(continuity.text()).toBe("事实连续性：未通过");
    expect(continuity.attributes("data-status")).toBe("failed");
    expect(continuity.classes()).toContain("tone-fail");
    const alert = wrapper.get('[data-testid="acceptance-fact-continuity-alert"]');
    expect(alert.text()).toContain("事实连续性未通过");
    expect(alert.text()).toContain("不能视为最终交付通过");

    const prior = wrapper.get('[data-testid="acceptance-prior-fact-checks"]');
    expect(prior.text()).toContain("prior_fact_checks，5 条");
    const priorItems = wrapper.findAll('[data-testid="acceptance-prior-fact-check"]');
    expect(priorItems).toHaveLength(5);
    expect(priorItems[0].attributes("data-entry-id")).toBe("fact_5_01");
    expect(priorItems[0].attributes("data-status")).toBe("updated");
    expect(priorItems[0].classes()).toContain("st-updated");
    expect(priorItems[0].text()).toContain("时间/期限");
    expect(priorItems[0].text()).toContain("试镜日期");
    expect(priorItems[0].text()).toContain("已更新（updated）");
    expect(priorItems[0].text()).toContain("前章第 5 章：明天下午");
    expect(priorItems[0].text()).toContain("前章证据：「试镜定在明天下午」");
    expect(priorItems[0].text()).toContain("本章证据：「试镜改到后天」");
    expect(priorItems[0].text()).toContain("已核验");
    expect(priorItems[0].text()).toContain("原因：明确写出改期过程");

    expect(priorItems[1].text()).toContain("数字/次数/数量");
    expect(priorItems[1].text()).toContain("20分钟");
    expect(priorItems[1].text()).toContain("一致（consistent）");

    expect(priorItems[2].attributes("data-status")).toBe("contradicted");
    expect(priorItems[2].classes()).toContain("st-contradicted");
    expect(priorItems[2].text()).toContain("口供/知情断言");
    expect(priorItems[2].text()).toContain("那晚是否在船上");
    expect(priorItems[2].text()).toContain("说话人：老周");
    expect(priorItems[2].text()).toContain("冲突（contradicted）");
    expect(priorItems[2].text()).toContain("本章证据：「老周说那晚他在船上」");
    expect(priorItems[2].text()).toContain("原因：同一说话人改口且未承认");

    expect(priorItems[3].attributes("data-status")).toBe("uncertain");
    expect(priorItems[3].text()).toContain("位置");
    expect(priorItems[3].text()).toContain("无法确认（uncertain）");
    expect(priorItems[3].text()).toContain("未核验");
    expect(priorItems[3].text()).toContain("原因：位置变化未确认更新过程");

    expect(priorItems[4].attributes("data-status")).toBe("not_referenced");
    expect(priorItems[4].text()).toContain("持有人");
    expect(priorItems[4].text()).toContain("持有人：老周");
    expect(priorItems[4].text()).toContain("未提及（not_referenced）");
    expect(priorItems[4].text()).toContain("本章未提及该事实，无原文证据");

    const events = wrapper.findAll('[data-testid="acceptance-fact-event"]');
    expect(events).toHaveLength(4);
    expect(events[0].attributes("data-verified")).toBe("true");
    expect(events[0].text()).toContain("数字/次数/数量");
    expect(events[0].text()).toContain("改记录时长");
    expect(events[0].text()).toContain("= 30分钟");
    expect(events[0].text()).toContain("原文证据：「老周说改记录花了三十分钟」");
    expect(events[0].text()).toContain("已核验");
    expect(events[1].text()).toContain("持有人：阿宁");
    expect(events[2].text()).toContain("说话人：老周");
    expect(events[3].attributes("data-verified")).toBe("false");
    expect(events[3].classes()).toContain("st-violated");
    expect(events[3].text()).toContain("时间/期限");
    expect(events[3].text()).toContain("试镜日期");
    expect(events[3].text()).toContain("= 后天");
    expect(events[3].text()).toContain("证据未核验");
    expect(events[3].text()).toContain("未核验");

    const ledger = wrapper.get('[data-testid="acceptance-fact-ledger"]');
    expect((ledger.element as HTMLDetailsElement).open).toBe(false);
    expect(ledger.text()).toContain("事实账本 fact_ledger_after（3 条）");
    const ledgerItems = wrapper.findAll('[data-testid="acceptance-fact-ledger-entry"]');
    expect(ledgerItems).toHaveLength(3);
    expect(ledgerItems[0].text()).toContain("改记录时长");
    expect(ledgerItems[0].text()).toContain("= 30分钟");
    expect(ledgerItems[0].text()).toContain("更新：llm_updated");
    expect(ledgerItems[2].text()).toContain("持有人：阿宁");
    expect(ledgerItems[2].text()).toContain("原文证据：「老周把旧表交给阿宁」");
    expect(ledgerItems[2].text()).toContain("更新：deterministic_transfer");

    // 现有阻断列表继续展示新 layer/code，不因新区域而丢条目。
    const blockingItems = wrapper.findAll('[data-testid="acceptance-blocking-item"]');
    expect(blockingItems).toHaveLength(4);
    expect(blockingItems[0].attributes("data-layer")).toBe("continuity");
    expect(blockingItems[0].text()).toContain("fact_contradicted");
    expect(blockingItems[0].text()).toContain("事实冲突（口供/知情断言）");
    expect(blockingItems[0].text()).toContain("前章证据：「老周说那晚他不在船上」");
    expect(blockingItems[2].text()).toContain("fact_event_evidence_invalid");
    expect(blockingItems[3].attributes("data-layer")).toBe("authorial");
    expect(blockingItems[3].text()).toContain("motif_cap_exceeded");
    expect(blockingItems[3].text()).toContain("焦点母题超出上限");
    wrapper.unmount();
  });

  it("焦点使用展示出现次数/上限，overused 使用警示徽标并标注 repeat_only", () => {
    const wrapper = mountReport(factQuality());
    const focus = wrapper.get('[data-testid="acceptance-ledger-extra"]');
    expect(focus.text()).toContain("状态账本与焦点冷却（账本 0 条 · 焦点 2 条）");
    const items = wrapper.findAll('[data-testid="acceptance-focus-usage"]');
    expect(items).toHaveLength(2);

    expect(items[0].attributes("data-overused")).toBe("true");
    expect(items[0].attributes("data-repeat-only")).toBe("true");
    expect(items[0].classes()).toContain("is-overused");
    expect(items[0].text()).toContain("ae_obs1");
    expect(items[0].text()).toContain("出现 5 次 / 上限 3 次 / 上次 2 次");
    expect(items[0].text()).toContain("母题超限（overused）");
    expect(items[0].text()).toContain("仅复读（repeat_only）");
    expect(items[0].text()).toContain("原文证据：「他又把耳朵贴在收音机壳上」");
    const overusedBadge = items[0].get('[data-testid="acceptance-focus-overused"]');
    expect(overusedBadge.classes()).toContain("overused");
    expect(overusedBadge.classes()).not.toContain("st-satisfied");

    expect(items[1].attributes("data-overused")).toBe("false");
    expect(items[1].attributes("data-repeat-only")).toBe("false");
    expect(items[1].classes()).not.toContain("is-overused");
    expect(items[1].text()).toContain("出现 1 次 / 上限 3 次");
    expect(items[1].find('[data-testid="acceptance-focus-overused"]').exists()).toBe(false);
    expect(items[1].find('[data-testid="acceptance-focus-repeat-only"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("展示自动返修状态、逐轮接受结果与证据定位修复 applied / issue_refs / 前后评分", () => {
    const wrapper = mountReport(factQuality());
    const section = wrapper.get('[data-testid="acceptance-repair"]');
    expect(section.text()).toContain("章节合同自动返修 / 证据定位修复");

    const auto = wrapper.get('[data-testid="acceptance-auto-repair"]');
    expect(auto.attributes("data-outcome")).toBe("improved");
    expect(auto.attributes("data-text-changed")).toBe("true");
    const outcome = wrapper.get('[data-testid="acceptance-repair-outcome"]');
    expect(outcome.text()).toBe("有改善（improved）");
    expect(outcome.classes()).toContain("tone-warn");
    const meta = wrapper.get('[data-testid="acceptance-repair-meta"]');
    expect(meta.text()).toContain("轮次：2（上限 2 轮）");
    expect(meta.text()).toContain("已改正文");
    expect(meta.text()).toContain("阻断：4 → 2");
    expect(meta.text()).toContain("评分：4 / 3 / 2 → 2 / 1 / 0");

    const rounds = wrapper.findAll('[data-testid="acceptance-repair-round"]');
    expect(rounds).toHaveLength(2);
    expect(rounds[0].attributes("data-round")).toBe("1");
    expect(rounds[0].attributes("data-accepted")).toBe("true");
    expect(rounds[0].classes()).toContain("st-satisfied");
    expect(rounds[0].text()).toContain("已接受（accepted）");
    expect(rounds[0].text()).toContain("阻断 4 → 2");
    expect(rounds[0].text()).toContain("候选评分 2 / 1 / 0");
    expect(rounds[0].text()).toContain("候选 1420 字");
    expect(rounds[1].attributes("data-accepted")).toBe("false");
    expect(rounds[1].classes()).toContain("st-violated");
    expect(rounds[1].text()).toContain("未接受（not accepted）");
    expect(rounds[1].text()).toContain("阻断 2 → 2");
    expect(rounds[1].text()).toContain("原因：no_improvement");

    const evidence = wrapper.get('[data-testid="acceptance-evidence-repair"]');
    expect(evidence.attributes("data-applied")).toBe("true");
    expect(evidence.text()).toContain("证据定位修复");
    expect(evidence.text()).toContain("已采用（applied）");
    expect(evidence.text()).toContain("待定位问题：2 项");
    expect(evidence.text()).toContain("prior_fact_checks:fact_5_04");
    expect(evidence.text()).toContain("fact_events:fact_6_04");
    expect(evidence.text()).toContain("评分：4 / 3 / 2 → 4 / 2 / 1");
    wrapper.unmount();
  });

  it("覆盖 passed/failed/disabled/audit_unavailable 标签、failed fail-closed 与 delivery.repair 回退", () => {
    // passed
    const passed = mountReport(repairOnlyQuality({
      enabled: true, rounds: 1, text_changed: true, outcome: "passed",
      initial_blocking: 1, final_blocking: 0,
      initial_score: [1, 0, 0], final_score: [0, 0, 0],
      history: [{
        round: 1, accepted: true, before_blocking: 1, after_blocking: 0,
        score: [0, 0, 0], candidate_chars: 880,
      }],
    }));
    const passedOutcome = passed.get('[data-testid="acceptance-repair-outcome"]');
    expect(passedOutcome.text()).toBe("复验通过（passed）");
    expect(passedOutcome.classes()).toContain("tone-pass");
    expect(passed.get('[data-testid="acceptance-repair-meta"]').text()).toContain("阻断：1 → 0");
    expect(passed.get('[data-testid="acceptance-delivery-verdict"]').text()).toContain("最终交付：通过");
    passed.unmount();

    // failed：阻断列表为空、delivery.final_delivery_passed=true 时仍必须判未通过。
    const failed = mountReport(repairOnlyQuality({
      enabled: true, rounds: 1, text_changed: false, outcome: "failed",
      initial_blocking: 2, final_blocking: 2,
      history: [{
        round: 1, accepted: false, before_blocking: 2, after_blocking: 2,
        score: [2, 2, 2], candidate_chars: 1000, reason: "no_improvement",
      }],
    }));
    const failedOutcome = failed.get('[data-testid="acceptance-repair-outcome"]');
    expect(failedOutcome.text()).toBe("返修失败（failed）");
    expect(failedOutcome.classes()).toContain("tone-fail");
    expect(failed.get('[data-testid="acceptance-repair-meta"]').text()).toContain("未改正文");
    expect(failed.get('[data-testid="acceptance-repair-meta"]').text()).toContain("阻断：2 → 2");
    const failedRound = failed.get('[data-testid="acceptance-repair-round"]');
    expect(failedRound.attributes("data-accepted")).toBe("false");
    expect(failedRound.text()).toContain("未接受（not accepted）");
    expect(failedRound.text()).toContain("原因：no_improvement");
    const failedVerdict = failed.get('[data-testid="acceptance-delivery-verdict"]');
    expect(failedVerdict.text()).toContain("最终交付：未通过");
    expect(failedVerdict.attributes("data-passed")).toBe("false");
    expect(failedVerdict.classes()).toContain("tone-fail");
    failed.unmount();

    // disabled
    const disabled = mountReport(repairOnlyQuality({
      enabled: false, rounds: 0, text_changed: false, outcome: "disabled",
      initial_blocking: 0, final_blocking: 0, history: [],
    }));
    const disabledOutcome = disabled.get('[data-testid="acceptance-repair-outcome"]');
    expect(disabledOutcome.text()).toBe("自动返修未启用（disabled）");
    expect(disabledOutcome.classes()).toContain("tone-neutral");
    expect(disabled.get('[data-testid="acceptance-auto-repair"]').text()).toContain("未执行返修轮次。");
    disabled.unmount();

    // audit_unavailable
    const unavailableBlocking: Blocking = [{
      layer: "audit", code: "audit_unavailable",
      message: "章节合同验收模型不可用；本章不能视为最终交付通过",
      evidence: "provider timeout",
    }];
    const unavailableRepair: Repair = {
      enabled: true, rounds: 0, text_changed: false, outcome: "audit_unavailable",
      initial_blocking: 0, final_blocking: 0, history: [],
    };
    const unavailable = mountReport({
      delivery: passingDelivery({
        audit_status: "unavailable", continuity_passed: null, authorial_passed: null,
        final_delivery_passed: false, status: "blocked", blocking: unavailableBlocking,
        repair: unavailableRepair,
      }),
      authorial_contract_audit: passingAudit({
        status: "unavailable", continuity_passed: null, authorial_passed: null,
        finale_passed: null, must_not_results: [], must_not_passed: null,
        required_change_check: {
          status: "uncertain", evidence: "", evidence_verified: false, reason: "验收未完成",
        },
        required_change_passed: null, blocking: unavailableBlocking,
        repair: unavailableRepair,
      }),
    });
    const unavailableOutcome = unavailable.get('[data-testid="acceptance-repair-outcome"]');
    expect(unavailableOutcome.text()).toBe("审计不可用（audit_unavailable）");
    expect(unavailableOutcome.classes()).toContain("tone-neutral");
    expect(unavailable.get('[data-testid="acceptance-delivery-verdict"]').text()).toContain("最终交付：未通过");
    unavailable.unmount();

    // audit.repair 缺失时回退到 delivery.repair
    const fallbackRepair: Repair = {
      enabled: true, max_rounds: 2, rounds: 1, text_changed: true, outcome: "improved",
      initial_blocking: 2, final_blocking: 1,
      history: [{
        round: 1, accepted: true, before_blocking: 2, after_blocking: 1,
        score: [1, 1, 1], candidate_chars: 900,
      }],
    };
    const fallback = mountReport({
      delivery: passingDelivery({ repair: fallbackRepair }),
      authorial_contract_audit: passingAudit(),
    });
    const fallbackAuto = fallback.get('[data-testid="acceptance-auto-repair"]');
    expect(fallbackAuto.attributes("data-outcome")).toBe("improved");
    expect(fallbackAuto.text()).toContain("有改善（improved）");
    expect(fallbackAuto.text()).toContain("阻断：2 → 1");
    fallback.unmount();
  });

  it("证据定位修复未采用时展示问题条目、前后评分、错误与说明", () => {
    const wrapper = mountReport(factQuality({
      evidence_repair: {
        attempted: true,
        applied: false,
        issues_found: 1,
        issue_refs: ["fact_events:fact_6_04"],
        before_score: [3, 2, 1],
        after_score: [3, 2, 1],
        error: "TimeoutError: provider timeout",
        note: "repaired report not better; keep original",
      },
    }));
    const evidence = wrapper.get('[data-testid="acceptance-evidence-repair"]');
    expect(evidence.attributes("data-applied")).toBe("false");
    expect(evidence.text()).toContain("未采用（not applied）");
    expect(evidence.text()).toContain("待定位问题：1 项");
    expect(evidence.text()).toContain("fact_events:fact_6_04");
    expect(evidence.text()).toContain("评分：3 / 2 / 1 → 3 / 2 / 1");
    expect(evidence.text()).toContain("错误：TimeoutError: provider timeout");
    expect(evidence.text()).toContain("说明：repaired report not better; keep original");
    wrapper.unmount();
  });

  it("新字段在 blocking 为空、汇总布尔值全通过时仍 fail-closed；旧报告不渲染新区域", () => {
    const contradicted = priorFactChecks[2];
    const unverifiedEvent = factEvents[3];
    const overused = factFocusUsage[0];
    const hiddenFailures = mountReport({
      delivery: passingDelivery({ fact_continuity_passed: true }),
      authorial_contract_audit: passingAudit({
        fact_continuity_passed: true,
        prior_fact_checks: [contradicted],
        fact_events: [unverifiedEvent],
        fact_ledger_after: factLedgerAfter,
        focus_usage: [overused],
        blocking: [],
      }),
    });
    const verdict = hiddenFailures.get('[data-testid="acceptance-delivery-verdict"]');
    expect(verdict.text()).toContain("最终交付：未通过");
    expect(verdict.text()).toContain("事实连续性未通过");
    expect(verdict.attributes("data-passed")).toBe("false");
    expect(hiddenFailures.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("未通过");
    expect(hiddenFailures.get('[data-testid="acceptance-layer-authorial"]').text()).toContain("未通过");
    expect(hiddenFailures.find('[data-testid="acceptance-blocking"]').exists()).toBe(false);
    expect(hiddenFailures.get('[data-testid="acceptance-fact-continuity"]').text()).toBe("事实连续性：未通过");
    expect(hiddenFailures.find('[data-testid="acceptance-fact-continuity-alert"]').exists()).toBe(true);
    expect(hiddenFailures.find('[data-testid="acceptance-focus-overused"]').exists()).toBe(true);
    hiddenFailures.unmount();

    const deliveryFactFalse = mountReport({
      delivery: passingDelivery({ fact_continuity_passed: false }),
    });
    const deliveryVerdict = deliveryFactFalse.get('[data-testid="acceptance-delivery-verdict"]');
    expect(deliveryVerdict.text()).toContain("最终交付：未通过");
    expect(deliveryVerdict.text()).toContain("事实连续性未通过");
    expect(deliveryFactFalse.get('[data-testid="acceptance-layer-continuity"]').text()).toContain("未通过");
    deliveryFactFalse.unmount();

    const legacy = mountReport(passedQuality());
    expect(legacy.find('[data-testid="acceptance-fact-ledger-section"]').exists()).toBe(false);
    expect(legacy.find('[data-testid="acceptance-repair"]').exists()).toBe(false);
    legacy.unmount();
  });
});
