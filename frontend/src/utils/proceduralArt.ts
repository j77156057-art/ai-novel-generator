/**
 * 确定性 SVG 生成器（upgrade2 / U-B / UB2）。
 *
 * 契约：**全部返回字符串**（内联 SVG 或 `url(/bindings/x.webp)`），不返回 DOM
 * 节点 → 纯函数、可单测（VB1）、SSR 安全。
 *
 * 确定性保证：
 * - 唯一随机源是 `hash32()`（FNV-1a 32bit，纯整数运算）；
 * - 浮点一律 `toFixed(2)`；
 * - 遍历顺序固定（不依赖 `Object.keys` 的无序遍历生成色阶）。
 *
 * 无障碍（VB2）：每个返回的 SVG 必须带 `role="img"` + `aria-label="…"`
 * （叙述性用途）或 `aria-hidden="true"`（纯装饰）。
 */

/** 场景底图：优先复用仓库已有 webp（Z1），无对应素材才返回内联 SVG。 */
export function sceneBackdrop(seed: string, mode: string): string {
  const hit = SCENE_BACKDROP_MAP[mode];
  if (hit) return `url(/bindings/${hit}.webp)`;
  return inlineBackdrop(seed, mode);
}

/** 角色印记：由姓名哈希取色相 + 字形，返回「篆印」风格 SVG。 */
export function characterSeal(name: string): string {
  const seed = hash32(name || "无名");
  const hue = seed % 360;
  const glyph = escapeXml(firstGlyph(name));
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" ` +
    `aria-label="${escapeXml(name || "角色")}的印记" class="seal-svg">` +
    `<rect x="3" y="3" width="58" height="58" rx="10" ` +
    `fill="hsl(${hue} 42% 24%)" stroke="hsl(${hue} 58% 62%)" stroke-width="2"/>` +
    `<text x="32" y="43" text-anchor="middle" font-size="30" ` +
    `fill="hsl(${hue} 78% 88%)" font-family="serif">${glyph}</text>` +
    `</svg>`
  );
}

/** 道具图标：几何化 SVG，按 kind + seed 取形状与配色。 */
export function itemGlyph(kind: string, seed: string): string {
  const hash = hash32(`${kind}:${seed}`);
  const hue = hash % 360;
  const shape = ITEM_SHAPES[hash % ITEM_SHAPES.length];
  const body = shape(hue);
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" role="img" ` +
    `aria-label="${escapeXml(kind || "道具")}" class="item-glyph">${body}</svg>`
  );
}

/** 收集物卡面（结局图鉴用）：由 turn_id + label 生成的卡片底。 */
export function collectibleCard(seed: string, label: string): string {
  const hash = hash32(`${seed}:${label}`);
  const hue = hash % 360;
  const accent = (hue + 42) % 360;
  const stripe = (hash >> 8) % 3;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 240" role="img" ` +
    `aria-label="${escapeXml(label || "收集物")}" class="collectible-card">` +
    `<defs><linearGradient id="g${hash}" x1="0" y1="0" x2="0" y2="1">` +
    `<stop offset="0%" stop-color="hsl(${hue} 46% 30%)"/>` +
    `<stop offset="100%" stop-color="hsl(${accent} 40% 14%)"/>` +
    `</linearGradient></defs>` +
    `<rect width="180" height="240" rx="14" fill="url(#g${hash})"/>` +
    `<rect x="0" y="${(stripe * 60 + 40).toFixed(0)}" width="180" height="6" ` +
    `fill="hsl(${accent} 70% 68%)" opacity="0.7"/>` +
    `<text x="16" y="212" font-size="16" fill="hsl(${accent} 70% 86%)" ` +
    `font-family="serif">${escapeXml(label || "收集物")}</text>` +
    `</svg>`
  );
}

/** FNV-1a 32bit 哈希：返回无符号整数（唯一随机源，可单测）。 */
export function hash32(input: string): number {
  const text = String(input ?? "");
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash >>> 0;
}

/** 模式 → 仓库已有素材（只列 `frontend/public/bindings` 里真实存在的文件）。 */
export const SCENE_BACKDROP_MAP: Record<string, string> = {
  adventure: "harbour",
  tabletop: "lake",
  simulation: "midnight",
  scene: "mist",
  tavern: "orchard",
  celestial: "celestial",
  express: "express",
};

function inlineBackdrop(seed: string, mode: string): string {
  const hash = hash32(`${mode}:${seed}`);
  const hue = hash % 360;
  const horizon = 40 + (hash >> 7) % 25;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180" role="img" ` +
    `aria-label="场景底图" class="backdrop-svg">` +
    `<defs><linearGradient id="b${hash}" x1="0" y1="0" x2="0" y2="1">` +
    `<stop offset="0%" stop-color="hsl(${hue} 34% 22%)"/>` +
    `<stop offset="100%" stop-color="hsl(${(hue + 26) % 360} 30% 8%)"/>` +
    `</linearGradient></defs>` +
    `<rect width="320" height="180" fill="url(#b${hash})"/>` +
    `<path d="M0 ${horizon} Q80 ${horizon - 14} 160 ${horizon} T320 ${horizon} ` +
    `V180 H0 Z" fill="hsl(${hue} 22% 10%)" opacity="0.85"/>` +
    `</svg>`
  );
}

const ITEM_SHAPES: Array<(hue: number) => string> = [
  (hue) =>
    `<circle cx="16" cy="16" r="11" fill="hsl(${hue} 46% 34%)" ` +
    `stroke="hsl(${hue} 70% 70%)" stroke-width="1.5"/>`,
  (hue) =>
    `<rect x="6" y="8" width="20" height="16" rx="3" fill="hsl(${hue} 46% 34%)" ` +
    `stroke="hsl(${hue} 70% 70%)" stroke-width="1.5"/>`,
  (hue) =>
    `<polygon points="16,4 28,26 4,26" fill="hsl(${hue} 46% 34%)" ` +
    `stroke="hsl(${hue} 70% 70%)" stroke-width="1.5"/>`,
];

function firstGlyph(name: string): string {
  const text = String(name ?? "").trim();
  return text ? Array.from(text)[0] : "？";
}

function escapeXml(value: string): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
