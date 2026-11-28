import { describe, expect, it } from "vitest";
import { renderMarkdown } from "@/utils/markdown";

describe("renderMarkdown", () => {
  it("渲染标题 / 粗体 / 列表 / 引用", () => {
    const html = renderMarkdown(
      "### 方向一\n\n**先收紧**\n\n1. 第一步\n2. 第二步\n\n> 好处：更有劲",
    );
    expect(html).toContain("<h3>方向一</h3>");
    expect(html).toContain("<strong>先收紧</strong>");
    expect(html).toContain("<ol>");
    expect(html).toContain("<li>第一步</li>");
    expect(html).toContain("<blockquote>");
  });

  it("转义模型输出里的 HTML，不把标签当结构", () => {
    const html = renderMarkdown('<img src=x onerror="alert(1)"> 与 **重点**');
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;img");
    expect(html).toContain("<strong>重点</strong>");
  });

  it("渲染行内代码与表格", () => {
    const html = renderMarkdown(
      "用 `plot_bible` 记录\n\n| 方向 | 风险 |\n| --- | --- |\n| 设局 | 反派降智 |",
    );
    expect(html).toContain("<code>plot_bible</code>");
    expect(html).toContain("<table>");
    expect(html).toContain("<td>设局</td>");
    // 宽表要放进可横向滚动的容器，否则窄屏会把每列挤成一列字。
    expect(html).toContain('class="md-table-wrap"');
  });

  it("表格按表头列数补齐，少写/多写单元格不错位", () => {
    const html = renderMarkdown(
      "| 角色 | 动机 | 状态 |\n| --- | --- | --- |\n| 许砚 | 查真相 |\n| 罗建平 | 守住旧账 | 在场 | 多余 |",
    );
    expect(html).toContain("<td>许砚</td><td>查真相</td><td></td>");
    expect(html).toContain("<td>罗建平</td><td>守住旧账</td><td>在场</td>");
    // 表头三列，多余单元格被丢弃。
    expect(html).not.toContain("多余");
  });

  it("允许只写一根连字符的分隔行", () => {
    const html = renderMarkdown("| A | B |\n| - | - |\n| 1 | 2 |");
    expect(html).toContain("<th>A</th>");
    expect(html).toContain("<td>1</td>");
  });

  it("空文本返回空串", () => {
    expect(renderMarkdown("")).toBe("");
  });
});
