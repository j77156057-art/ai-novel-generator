import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import CandidateAdjudication from "@/components/CandidateAdjudication.vue";

describe("候选稿文学仲裁", () => {
  it("展示实际调用、作者偏好、六维评分和引文", () => {
    const wrapper = mount(CandidateAdjudication, { props: {
      selection: {
        enabled: true, pool_size: 2, selected_source_index: 2,
        literary_adjudication: {
          status: "checked", changed: true, selected_source_index: 2,
          preference_axes: ["留白", "细节"],
          scores: [{ source_index: 2, score: 2.5, axes: {
            "潜台词": 2, "视角": 3, "信息": 2, "情绪": 3, "留白": 3, "细节": 2,
            "人物声音": 3, "人物互动": 2,
          }, quotes: ["她把票留在窗台上。"], reason: "留白让选择的后果更有余味" }],
        },
      },
    } });
    expect(wrapper.text()).toContain("文学编辑已改选");
    expect(wrapper.text()).toContain("作者倾向：留白、细节");
    expect(wrapper.text()).toContain("第 2 稿");
    expect(wrapper.text()).toContain("她把票留在窗台上。");
    expect(wrapper.text()).toContain("2.50");
    expect(wrapper.text()).toContain("人物声音");
    expect(wrapper.text()).toContain("人物互动");
  });

  it("仲裁失败时明确说明保留结构筛选结果", () => {
    const wrapper = mount(CandidateAdjudication, { props: {
      selection: { enabled: true, pool_size: 2, literary_adjudication: { status: "unavailable" } },
    } });
    expect(wrapper.text()).toContain("文学仲裁暂不可用");
    expect(wrapper.text()).toContain("保留结构筛选的结果");
  });

  it("区分同分初筛、匿名评审、对白缺证和因果复核的结论", () => {
    const wrapper = mount(CandidateAdjudication, { props: {
      selection: {
        enabled: true, pool_size: 2, selected_source_index: 2,
        first_pass_tie: { sources: [1, 2], picked: 2, basis: "stable" },
        literary_adjudication: {
          status: "checked", blind: true, changed: false, confirmation: "causal_risk",
          scores: [{ source_index: 2, dialogue_evidence: 1, score: 2, axes: { "人物互动": 2 } }],
        },
      },
    } });
    for (const note of ["第 1、2 稿初筛同分", "暂选第 2 稿", "隐藏初稿来源", "行动因果存疑", "人物互动取中性分"]) {
      expect(wrapper.text()).toContain(note);
    }
  });
});
