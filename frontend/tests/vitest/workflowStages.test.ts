import { describe, expect, it } from "vitest";
import { workflowStages } from "@/utils/workflowDisplay";
import type { WorkflowStage, WorkflowState } from "@/api/types";

function stage(partial: Partial<WorkflowStage> & Pick<WorkflowStage, "id">): WorkflowStage {
  return {
    id: partial.id,
    title: partial.title ?? partial.id,
    state: partial.state ?? "pending",
    state_label: partial.state_label,
    reason: partial.reason ?? "",
    artifact: partial.artifact ?? {
      kind: partial.id,
      count: 0,
      summary: "",
      view: { route: "/" },
    },
    deepen_hint: partial.deepen_hint ?? "",
    requires: partial.requires ?? [],
    actions: partial.actions ?? [],
    focus: partial.focus,
  };
}

function stateWith(stages: WorkflowStage[] | undefined): WorkflowState {
  return {
    project_id: 1,
    status: "active",
    current_step: null,
    summary: "",
    steps: [],
    stages,
    gates: [],
    needs_decision: null,
    open_proposals: [],
    round: 1,
    updated_at: null,
  };
}

describe("workflowStages", () => {
  it("按 requires 判断阶段是否就绪", () => {
    const views = workflowStages(stateWith([
      stage({ id: "concept", state: "done" }),
      stage({ id: "outline", state: "pending", requires: ["concept"] }),
      stage({ id: "body", state: "pending", requires: ["outline"] }),
    ]));

    expect(views[0].ready).toBe(true);
    expect(views[1].ready).toBe(true);
    expect(views[1].blockers).toEqual([]);
    // outline 还没完成 → body 未就绪，并指出卡在哪个前置。
    expect(views[2].ready).toBe(false);
    expect(views[2].blockers).toEqual(["outline"]);
  });

  it("skipped 的前置视为已完成", () => {
    const views = workflowStages(stateWith([
      stage({ id: "outline", state: "skipped" }),
      stage({ id: "body", state: "pending", requires: ["outline"] }),
    ]));
    expect(views[1].ready).toBe(true);
  });

  it("旧后端没有 stages 时返回空数组，交给前端回退", () => {
    expect(workflowStages(stateWith(undefined))).toEqual([]);
    expect(workflowStages(null)).toEqual([]);
  });
});
