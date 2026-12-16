import { diffChars, diffLines } from "diff";

/** 小改按字标，大改按行标。超时或篇幅极长时仍可核对两份完整稿。 */
export function compareManuscripts(before: string, after: string) {
  const size = before.length + after.length;
  const parts = size < 32000 ? diffChars(before, after, { timeout: 45, maxEditLength: 1800 }) : undefined;
  return parts ?? (size < 100000 ? diffLines(before, after, { timeout: 40, maxEditLength: 1200 }) : undefined)
    ?? [{ value: before, removed: true, added: false }, { value: after, removed: false, added: true }];
}

/** 以两侧文本各自的偏移定位，短小的共同标点不拆成多个跳转目标。 */
export function changeLocations(parts: ReturnType<typeof compareManuscripts>) {
  const locations: { start: number; end: number; left: number; right: number }[] = [];
  let left = 0, right = 0;
  for (const [index, part] of parts.entries()) {
    if (part.removed || part.added) {
      const last = locations[locations.length - 1];
      const gap = parts[index - 1]?.value;
      if (last && (last.end === index - 1 ||
          (last.end === index - 2 && gap.length <= 12 && !gap.includes("\n")))) {
        last.end = index;
      } else {
        locations.push({ start: index, end: index, left, right });
      }
    }
    if (!part.added) left += part.value.length;
    if (!part.removed) right += part.value.length;
  }
  return locations;
}

export function revisionExcerpt(text: string, at: number) {
  const start = Math.max(0, Math.min(text.length - 1200, at - 400));
  const end = start + 1200;
  return (start ? "…" : "") + text.slice(start, end) + (end < text.length ? "…" : "");
}
