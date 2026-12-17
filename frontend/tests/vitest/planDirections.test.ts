import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { api } from "@/api/client";
import type { GenerationOut, PlanProposal } from "@/api/types";
import PlanDirections from "@/components/PlanDirections.vue";

const proposal: PlanProposal = {
  choice: "auto", recommend: "bridge", why: "不能抹掉封路的后果", revision: "b".repeat(64),
  revise: { action: "缩小雪崩范围", cost: "削弱压迫感", tactic: "cost" },
  keep: { action: "留在站里重听录音", cost: "误了归期", tactic: "clue" },
  bridge: { action: "先找绕行的路", cost: "多花一天", tactic: "deadline" },
};
function render(latest = true) {
  return mount(PlanDirections, { props: {
    item: { id: 3, source_id: 9, due: 10, kind: "卷末转折", goal: "南下", status: "blocked",
      chapter: 10, quote: "风雪已经堵死了山路", reason: "山路不通" },
    generationId: 11, projectId: 1, latest, proposal,
  } });
}

afterEach(() => vi.restoreAllMocks());
describe("重规划方向", () => {
  it("切换预览和讨论均不保存，采用时提交当前版本与节点", async () => {
    const save = vi.spyOn(api, "choosePlanDirection").mockResolvedValue({} as GenerationOut);
    const wrapper = render();
    const button = (label: string) => wrapper.findAll("button").find(b => b.text() === label)!;
    expect(wrapper.text()).toContain("先找绕行的路");
    await button("回修原章").trigger("click");
    await button("打开原章试改").trigger("click");
    expect(wrapper.emitted("revise")![0][0]).toMatchObject({ source_id: 9 });
    await button("保留转折").trigger("click");
    await button("讨论这版").trigger("click");
    const draft = String(wrapper.emitted("discuss")![0][0]);
    expect(draft).toContain("留在站里重听录音");
    expect(draft).toContain("风雪已经堵死了山路");
    expect(save).not.toHaveBeenCalled();
    await button("下一章采用").trigger("click");
    await flushPromises();
    expect(save).toHaveBeenCalledWith(1, 11, 3, proposal.revision, "keep");
    expect(wrapper.emitted("refresh")).toHaveLength(1);
    await wrapper.setProps({ proposal: { ...proposal, revision: "c".repeat(64), choice: "pause" } });
    expect(wrapper.text()).toContain("已暂停");
    await button("恢复自动").trigger("click");
    expect(save).toHaveBeenLastCalledWith(1, 11, 3, "c".repeat(64), "auto");
    wrapper.unmount();
  });
  it("保存冲突不伪造采纳状态，旧章只提供讨论", async () => {
    vi.spyOn(api, "choosePlanDirection").mockRejectedValue(new Error("请重新核对"));
    const wrapper = render();
    await wrapper.get(".apply").trigger("click");
    await flushPromises();
    expect(wrapper.get('[role="alert"]').text()).toContain("请重新核对");
    expect(wrapper.text()).toContain("自动参考");
    expect(wrapper.emitted("refresh")).toBeUndefined();
    wrapper.unmount();
    const historical = render(false);
    expect(historical.text()).toContain("历史建议");
    expect(historical.findAll(".actions button").map(b => b.text())).toEqual(["讨论这版"]);
    historical.unmount();
  });
});
