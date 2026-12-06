/**
 * `blockedDetail.js` 的类型声明。
 *
 * 实现故意放在 `.js`（node 单测直接跑，不经 tsc），这里补声明让 TS 侧可用。
 */
export declare function blockedDetailText(
  detail: Record<string, unknown>,
): string | null;
