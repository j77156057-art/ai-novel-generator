import { describe, expect, it } from "vitest";
import { claimKindLabel } from "@/utils/assistantDisplay";

describe("无据断言的人话标签", () => {
  it("五类闭集都有中文说法，不把内部枚举名摆给用户", () => {
    expect(claimKindLabel({ kind: "write_done" })).toContain("已写入正文");
    expect(claimKindLabel({ kind: "consistency" })).toContain("一致");
    expect(claimKindLabel({ kind: "absence" })).toContain("没有异常");
    expect(claimKindLabel({ kind: "existence" })).toContain("有记录");
    expect(claimKindLabel({ kind: "numeric" })).toContain("数字");
  });

  it("后端下发的 label 优先于 kind 级默认文案", () => {
    // 「重复」这类断言没有对应的审核规则，后端会覆盖默认文案避免误导。
    const label = claimKindLabel({ kind: "absence", label: "声称没有重复段落" });
    expect(label).toBe("声称没有重复段落");
  });

  it("label 是空串 / 空白时退回 kind 级文案，不显示空标签", () => {
    expect(claimKindLabel({ kind: "write_done", label: "" })).toContain("已写入正文");
    expect(claimKindLabel({ kind: "write_done", label: "   " })).toContain("已写入正文");
    expect(claimKindLabel({ kind: "write_done", label: null })).toContain("已写入正文");
  });

  it("未知 kind 退回「未经核对的断言」，不暴露原始枚举名", () => {
    expect(claimKindLabel({ kind: "something_new" })).toBe("未经核对的断言");
    expect(claimKindLabel({ kind: "" })).toBe("未经核对的断言");
  });
});
