/**
 * 时间展示的唯一口径：本地时区，`YYYY-MM-DD HH:mm`。
 *
 * 为什么单独成模块：此前四个视图各写一份，其中两处用
 * `toLocaleString("zh-CN")`（输出 `2026/11/28 20:06`），另两处手拼
 * `2026-11-28 20:06` —— 同一份数据在不同页面显示成两种格式。
 *
 * 只到分钟：秒与毫秒对作者没有信息量，还会把表格列挤爆。
 */
export function fmtDateTime(
  value: string | null | undefined,
  fallback = "时间未知",
): string {
  if (!value) return fallback;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return fallback;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
    + `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
