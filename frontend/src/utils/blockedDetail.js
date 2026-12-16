/**
 * 把后端的「写库前阻断」明细翻成一句人话（全站唯一实现）。
 *
 * 这类 422 的 `detail` 是结构化对象（`{status:"blocked", blocked_by, ...}`），
 * **没有 `message` 字段**——只取 `detail.message` 会退化成 `[object Object]`，
 * 用户看到的就是一句无意义的占位符。四种 `blocked_by` 的字段各不相同，
 * 这里按类型分别拼。
 *
 * 认不出的 `blocked_by` 返回 null，交给调用方走通用兜底（不吞掉未知结构）。
 *
 * 为什么放在 `.js` 而不是 `.ts`：`frontend/tests/*.test.mjs` 用 node 直接跑，
 * 不经过 vite/tsc；纯函数放这里才能被单测覆盖（与 structureStatus.js 同口径）。
 */

/**
 * @param {Record<string, unknown>} detail 后端 422 的 detail 对象
 * @returns {string | null} 可读文案；不是阻断结构或类型未知时返回 null
 */
export function blockedDetailText(detail) {
  if (!detail || typeof detail !== "object") return null;
  if (detail.status !== "blocked") return null;
  const kind = detail.blocked_by;
  const seg = detail.segment_no;
  const where = typeof seg === "number" ? `第 ${seg} 段` : "这一段";
  const label =
    typeof detail.chapter_label === "string" && detail.chapter_label
      ? `（${detail.chapter_label}）`
      : "";

  if (kind === "continuity_conflict") {
    const high = Number(detail.high ?? 0);
    const conflicts = Array.isArray(detail.conflicts) ? detail.conflicts : [];
    const samples = conflicts
      .slice(0, 2)
      .map((c) => {
        const item = c && typeof c === "object" ? c : {};
        const subject = String(item.subject ?? "");
        const canon = String(item.canon ?? "");
        const got = String(item.got ?? "");
        if (!subject) return "";
        return `${subject}（台账「${canon}」，本章「${got}」）`;
      })
      .filter(Boolean);
    return (
      `${where}${label}没有保存：连续性检测仍有 ${high} 条 high 冲突` +
      (samples.length ? `：${samples.join("；")}` : "") +
      "。请先修正冲突再重试。"
    );
  }

  if (kind === "length_over_limit") {
    const chars = Number(detail.chars ?? 0);
    const limit = Number(detail.limit ?? 0);
    return (
      `${where}${label}没有保存：终稿 ${chars} 字，超过上限 ${limit} 字，` +
      "压缩后仍然超。请缩短本章或调高单章字数上限。"
    );
  }

  if (kind === "length_under_floor") {
    const chars = Number(detail.chars ?? 0);
    const before = Number(detail.before_chars ?? 0);
    const floor = Number(detail.floor_chars ?? 0);
    return (
      `${where}${label}没有保存：重写后 ${chars} 字，低于原文 ${before} 字的地板 ` +
      `${floor} 字（不得低于原文 92%）。旧正文未改动。`
    );
  }

  if (kind === "chapter_identity") {
    const reason = String(detail.reason ?? "章号认不出来");
    return `${where}没有写入：${reason}。章号必须由系统按章纲生成，不能用段号顶替。`;
  }

  if (kind === "narrative_runtime") {
    const report = detail.narrative_runtime && typeof detail.narrative_runtime === "object"
      ? detail.narrative_runtime
      : {};
    const count = Number(report.hard_violation_count ?? 0);
    const evidence = Array.isArray(report.blocking_evidence) ? report.blocking_evidence : [];
    const samples = evidence.slice(0, 2).map((item) => {
      const row = item && typeof item === "object" ? item : {};
      const card = String(row.card ?? row.name ?? "设定卡");
      const rule = String(row.rule ?? row.missing ?? "规则冲突");
      return `${card}：${Array.isArray(rule) ? rule.join("、") : rule}`;
    });
    return (
      `${where}${label}没有保存：作者标为强制的设定卡仍有 ${count} 条冲突` +
      (samples.length ? `：${samples.join("；")}` : "") +
      "。原正文保持不变，请先修正设定冲突再重试。"
    );
  }

  return null;
}
