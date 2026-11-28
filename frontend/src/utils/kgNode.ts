/**
 * 图谱节点 → 人话文本（全项目唯一实现）。
 *
 * ## 为什么需要它
 *
 * 不同节点类型把内容放在不同字段里：角色/道具用 `props.name`，坑用
 * `props.question`，事件用 `props.title`。只认 `name` 会让坑节点全部退化成
 * `#8770` 这种内部 id —— 用户看到一排数字，完全不知道是什么坑。
 *
 * ## 为什么要清洗
 *
 * 坑的 `question` 是抽取器从原文切出来的句子，常带跨行与残留引号
 * （实测 `」\n「加油站叫什么？`）。直接塞进 chip 会撑成两行、还露出引号。
 *
 * 写作面板与项目工作台都要显示坑，两处各写一份清洗逻辑必然漂移
 * （同一个坑在两个页面显示不同），所以收在这里。
 */

/** 节点取一个可读的名字；都没有才退回 `#id`。 */
export function kgNodeLabel(node: {
  id: number;
  props?: Record<string, unknown> | null;
}): string {
  const props = node.props ?? {};
  for (const key of ["name", "question", "title", "cue", "summary"]) {
    const value = props[key];
    if (typeof value !== "string") continue;
    const cleaned = cleanNodeText(value);
    if (cleaned) return cleaned;
  }
  return "未命名节点";
}

/**
 * 坑节点的人话文本：只认 `question` / `cue`，取不到给占位。
 *
 * 与 `kgNodeLabel` 分开是因为坑的 `cue` 可能是占位符 `"?"`（抽取器对
 * 「直问句但无线索词」的坑写 `cue="?"`），拿它当内容显示等于显示一个问号。
 */
export function plotholeText(node: {
  id: number;
  props?: Record<string, unknown> | null;
}): string {
  const props = node.props ?? {};
  for (const key of ["question", "cue"]) {
    const value = props[key];
    if (typeof value !== "string") continue;
    const cleaned = cleanNodeText(value);
    if (cleaned && cleaned !== "?") return cleaned;
  }
  return "这条坑没有可读原文";
}

/** 压平空白、剥掉首尾引号与括号。 */
function cleanNodeText(raw: string): string {
  return raw
    .replace(/\s+/g, " ")
    .replace(/^[\s「」『』“”"'‘’]+/, "")
    .replace(/[\s「」『』“”"'‘’]+$/, "")
    .trim();
}
