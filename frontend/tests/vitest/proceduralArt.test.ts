import { describe, expect, it } from "vitest";
import {
  characterSeal,
  collectibleCard,
  hash32,
  itemGlyph,
  sceneBackdrop,
} from "@/utils/proceduralArt";

describe("proceduralArt（UB1 / UB2）", () => {
  it("hash32 是稳定的无符号整数", () => {
    expect(Number.isInteger(hash32("a"))).toBe(true);
    expect(hash32("a")).toBe(hash32("a"));
    expect(hash32("a")).not.toBe(hash32("b"));
    expect(hash32("a")).toBeGreaterThanOrEqual(0);
    expect(hash32("a")).toBeLessThanOrEqual(0xffffffff);
  });

  it("sceneBackdrop 在映射表内复用已有 webp", () => {
    expect(sceneBackdrop("x", "tabletop")).toBe("url(/bindings/lake.webp)");
    expect(sceneBackdrop("x", "adventure")).toBe("url(/bindings/harbour.webp)");
  });

  it("sceneBackdrop 同一 seed 逐字节相同、不同 seed 不同", () => {
    const first = sceneBackdrop("同一seed", "unknown-mode");
    const again = sceneBackdrop("同一seed", "unknown-mode");
    const other = sceneBackdrop("另一个seed", "unknown-mode");
    expect(first).toBe(again);
    expect(first).not.toBe(other);
    expect(first.startsWith("<svg")).toBe(true);
  });

  it("每个生成串都带无障碍属性", () => {
    const outputs = [
      characterSeal("阿澄"),
      itemGlyph("线索", "旧船票"),
      collectibleCard("turn-3", "渡口结局"),
      sceneBackdrop("seed-1", "no-such-mode"),
    ];
    for (const svg of outputs) {
      expect(svg).toContain('role="img"');
      expect(svg).toContain("aria-label=");
    }
    // 非 SVG（webp 映射）不含 role，但它是背景图 URL，不是叙述性子图。
    expect(sceneBackdrop("x", "scene")).toContain("url(/bindings/");
  });

  it("生成串确定性：同参数两次调用完全一致", () => {
    expect(characterSeal("阿澄")).toBe(characterSeal("阿澄"));
    expect(itemGlyph("道具", "旧船票")).toBe(itemGlyph("道具", "旧船票"));
    expect(collectibleCard("t1", "结局")).toBe(collectibleCard("t1", "结局"));
  });
});
