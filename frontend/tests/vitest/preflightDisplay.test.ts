import { describe, expect, it } from "vitest";

import type { PreflightCheck, PreflightCheckStatus } from "@/api/types";
import {
  exportFormatLabel,
  parseDispositionFilename,
  preflightCheckItems,
  preflightStatusLabel,
} from "@/utils/preflightDisplay";

function makeCheck(
  id: PreflightCheck["id"],
  count: number,
  items: PreflightCheck["items"],
): PreflightCheck {
  return { id, label: id, status: "warn", message: "m", count, items };
}

describe("preflightStatusLabel / exportFormatLabel", () => {
  it("maps all preflight statuses to Chinese labels", () => {
    expect(preflightStatusLabel("ok")).toBe("通过");
    expect(preflightStatusLabel("warn")).toBe("需确认");
    expect(preflightStatusLabel("block")).toBe("阻断");
    expect(preflightStatusLabel("info")).toBe("提示");
    const every: PreflightCheckStatus[] = ["ok", "warn", "info", "block"];
    expect(every.map(preflightStatusLabel)).toEqual(["通过", "需确认", "提示", "阻断"]);
  });

  it("maps export formats to display names", () => {
    expect(exportFormatLabel("txt")).toBe("TXT");
    expect(exportFormatLabel("md")).toBe("Markdown");
    expect(exportFormatLabel("epub")).toBe("EPUB");
  });
});

describe("preflightCheckItems", () => {
  it("formats all five check kinds", () => {
    const body = preflightCheckItems(
      makeCheck("body", 1, [{ segment_no: 2, chapter_range: "第2章 B" }]),
    );
    expect(body.lines).toEqual(["第 2 段（第2章 B）"]);
    const bodyNull = preflightCheckItems(
      makeCheck("body", 1, [{ segment_no: 5, chapter_range: null }]),
    );
    expect(bodyNull.lines).toEqual(["第 5 段（无章标签）"]);

    const wc = preflightCheckItems(
      makeCheck("word_count", 1, [{ segment_no: 1, chars: 1200, threshold: 2000 }]),
    );
    expect(wc.lines).toEqual(["第 1 段 1200 字（阈值 2000）"]);
    const wcShort = preflightCheckItems(
      makeCheck("word_count", 1, [{ segment_no: 0, chars: 300, threshold: 500 }]),
    );
    expect(wcShort.lines).toEqual(["全书 300 字（阈值 500）"]);

    const coh = preflightCheckItems(
      makeCheck("coherence", 1, [{ segment_no: 3, check: "no_antecedent", message: "指代无来源" }]),
    );
    expect(coh.lines).toEqual(["第 3 段 · no_antecedent · 指代无来源"]);

    const cont = preflightCheckItems(
      makeCheck("continuity", 1, [{ segment_no: 4, kind: "position", reason: "人物位置矛盾" }]),
    );
    expect(cont.lines).toEqual(["第 4 段 · position · 人物位置矛盾"]);

    const ev = preflightCheckItems(
      makeCheck("eval_regression", 1, [
        { label: "重复句覆盖", baseline: 0.2, current: 0.3, delta: 0.1 },
      ]),
    );
    expect(ev.lines).toEqual(["重复句覆盖：0.2 → 0.3（0.1）"]);
  });
});

describe("preflightCheckItems more calculation", () => {
  const items = (n: number) =>
    Array.from({ length: n }, (_, index) => ({ segment_no: index + 1 }));

  it("count=7, items length 2 -> more=5", () => {
    const view = preflightCheckItems(makeCheck("body", 7, items(2)));
    expect(view.lines).toHaveLength(2);
    expect(view.more).toBe(5);
  });

  it("count=3, items length 3 -> more=0", () => {
    const view = preflightCheckItems(makeCheck("body", 3, items(3)));
    expect(view.lines).toHaveLength(3);
    expect(view.more).toBe(0);
  });

  it("count=9, items length 9 -> lines length 5, more=4", () => {
    const view = preflightCheckItems(makeCheck("body", 9, items(9)));
    expect(view.lines).toHaveLength(5);
    expect(view.more).toBe(4);
  });

  it("respects a custom limit", () => {
    const view = preflightCheckItems(makeCheck("body", 9, items(9)), 2);
    expect(view.lines).toHaveLength(2);
    expect(view.more).toBe(7);
  });
});

describe("parseDispositionFilename", () => {
  it("prefers RFC 5987 UTF-8 name and decodes it", () => {
    const header =
      "attachment; filename=\"novel.epub\"; filename*=UTF-8''%E4%B8%AD%E6%96%87.epub";
    expect(parseDispositionFilename(header, "fallback", "epub")).toBe("中文.epub");
  });

  it("appends the extension when the decoded name lacks it", () => {
    const header = "attachment; filename*=UTF-8''%E4%B8%AD%E6%96%87";
    expect(parseDispositionFilename(header, "fallback", "md")).toBe("中文.md");
  });

  it("falls back to quoted filename when filename* is absent", () => {
    expect(parseDispositionFilename('attachment; filename="novel.txt"', "x", "txt")).toBe(
      "novel.txt",
    );
  });

  it("uses fallback name plus extension when header is null or empty", () => {
    expect(parseDispositionFilename(null, "我的书", "epub")).toBe("我的书.epub");
    expect(parseDispositionFilename("", "book.epub", "epub")).toBe("book.epub");
    expect(parseDispositionFilename(null, "", "txt")).toBe("novel.txt");
  });

  it("ignores malformed percent encoding and uses ASCII filename or fallback", () => {
    const bad = "attachment; filename=\"novel.epub\"; filename*=UTF-8''%E4%B8";
    expect(parseDispositionFilename(bad, "fallback", "epub")).toBe("novel.epub");
    const badOnly = "attachment; filename*=UTF-8''%E4%B8";
    expect(parseDispositionFilename(badOnly, "我的书", "epub")).toBe("我的书.epub");
  });
});
