import { describe, expect, it } from "vitest";
import { versionKindLabel } from "@/utils/workflowDisplay";

describe("版本类型的人话标签", () => {
  it("五种后端 VERSION_KINDS 都有中文说法", () => {
    expect(versionKindLabel("text")).toBe("正文");
    expect(versionKindLabel("prompt")).toBe("系统提示词");
    expect(versionKindLabel("bible")).toBe("故事设定");
    expect(versionKindLabel("mixed")).toBe("混合改动");
    expect(versionKindLabel("corpus_text")).toBe("参考语料");
  });

  it("corpus_text 与 text 分开：参考语料版本不能显示成「正文」", () => {
    expect(versionKindLabel("corpus_text")).not.toBe(versionKindLabel("text"));
  });

  it("未知类型退回「内容」，不把内部枚举名摆给用户", () => {
    expect(versionKindLabel("something_new")).toBe("内容");
    expect(versionKindLabel("")).toBe("内容");
  });
});
