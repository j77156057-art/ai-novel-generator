"""阶段 D · 成品导出引擎（TXT / Markdown / EPUB 3）。

职责边界：
- 纯函数为主：除 load_generations（只读查询）外不做任何 IO；不写库、不调 LLM。
- 不 import app.preflight（否则形成环）。
- 不依赖新第三方库：EPUB 用标准库 zipfile 手工打包。
- 文案唯一来源：AI 标识文案与构思方式文案只在这里定义一次。

兼容红线：旧 GET /api/projects/{id}/export-txt 的响应体逐字节不变。
实现方式是把旧 _export_body 与头部拼装整体迁到本模块的 build_body /
txt_header / plain_txt，旧路由改为调用它们（projects.py 保留同名再导出）。

确定性：
- dc:identifier = uuid5(NAMESPACE_URL, "ai-novel-generator:project:{pid}:{正文sha256}")，
  正文 sha256 取 plain_txt（纯文本、不含 AI 标识头），开关标识不改变书号。
- zip 条目时间戳固定 1980-01-01 00:00:00；除 dcterms:modified / 标识页导出时间
  外，同输入导出物逐字节可复现。
"""

from __future__ import annotations

import hashlib
import html
import io
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coherence import split_paragraphs
from app.models import Generation, Project

# ─── 共用文案常量（唯一定义，全仓库只此一份）────────────────────────────

AI_FILE_NOTICE = "本作品正文由 AI 生成或辅助生成（由 ai-novel-generator 导出）。"
AI_LABEL_TITLE = "AI 生成内容标识"
AI_FILE_NOTICE_LINE = f"【{AI_LABEL_TITLE}】{AI_FILE_NOTICE}"
AI_CHAPTER_NOTICE = "本章正文由 AI 生成或辅助生成。"
AI_TOOL_NAME = "ai-novel-generator"
MODE_LABEL_EXPERT = "wayfinder 追问构思"
MODE_LABEL_QUICK = "直接构思"

#: 路由 / preflight 共用的中文提示（唯一来源，避免多处各写一份）。
MSG_PROJECT_MISSING = "这个项目不存在（可能已被删除）"
MSG_NO_BODY = "尚无生成内容，无法导出"
MSG_BLOCK_PREFIX = "发布前检查有阻断项，无法导出："

#: 章标题识别：第12章《标题》 / 第 12 章（与旧 _EXPORT_CHAPTER_RE 同表达式）。
CHAPTER_RE = re.compile(r"^\s*第\s*\d+\s*章")

#: EPUB zip 条目的固定时间戳（1980-01-01 00:00:00）。
_ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
#: 文件权限位（0600），与 create_system=3（Unix）配套。
_ZIP_EXTERNAL_ATTR = 0o600 << 16

#: XML 1.0 非法控制字符（保留 \t \n \r）。
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

#: 文件名清洗式（与旧 export-txt 逐字一致）。
_FILENAME_BAD = re.compile(r'[\\/:*?"<>|\r\n]+')
_NON_ASCII = re.compile(r"[^\x00-\x7f]+")

_STYLES_CSS = """\
body {
  margin: 1em;
  font-family: serif;
  line-height: 1.8;
}
h1 {
  margin: 1em 0 0.8em;
  font-size: 1.4em;
}
p {
  margin: 0 0 0.8em;
  text-indent: 2em;
}
p.ai-notice {
  margin-top: 1.5em;
  padding-top: 0.8em;
  border-top: 1px solid #dddddd;
  color: #666666;
  font-size: 0.85em;
  text-indent: 0;
}
"""


# ─── 基础工具 ────────────────────────────────────────────────────────────


def mode_label(project: Project) -> str:
    """构思方式的展示名（与旧 export-txt 头同表达式）。"""
    return MODE_LABEL_EXPERT if (project.mode or "quick") == "expert" else MODE_LABEL_QUICK


def _xml_text(value: str) -> str:
    """剔除 XML 1.0 非法控制字符后做文本转义（& < >）。"""
    cleaned = _XML_BAD.sub("", str(value or ""))
    return html.escape(cleaned, quote=False)


def _xml_attr(value: str) -> str:
    """同 _xml_text，但连引号一起转义（用于属性值）。"""
    cleaned = _XML_BAD.sub("", str(value or ""))
    return html.escape(cleaned, quote=True)


def _yaml_str(value: str) -> str:
    """Markdown front matter 的 YAML 双引号标量（最小转义）。

    换行 / CR / Tab 折成空格；反斜杠与双引号转义；空串得 ""。
    """
    text = str(value or "")
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


# ─── 数据读取（只读） ────────────────────────────────────────────────────


def load_generations(db: Session, project_id: int) -> list[Generation]:
    """按 segment_no 升序取项目的全部生成行（与旧 export-txt 同序）。

    返回的是当前 session 里的 ORM 行：preflight 调
    chapter_evidence.public_report(gen, report) 依赖 object_session(gen)，
    所以调用方必须把从这里取出的 gens 原样传给 preflight。
    """
    return list(
        db.scalars(
            select(Generation)
            .where(Generation.project_id == project_id)
            .order_by(Generation.segment_no)
        ).all()
    )


def export_rows(gens: Sequence[Generation]) -> list[tuple[str | None, str]]:
    """[(chapter_range, text)]，供 build_body 用。"""
    return [(g.chapter_range, g.text) for g in gens]


def non_empty(gens: Sequence[Generation]) -> list[Generation]:
    """正文去空白后非空的生成行。"""
    return [g for g in gens if (g.text or "").strip()]


def has_ai_text(gens: Sequence[Generation]) -> bool:
    """是否存在非作者手写（即 AI 生成/辅助）的正文。

    source 缺省按 "ai"（历史行与加列前行为一致）。
    """
    return any((g.source or "ai") != "user" for g in non_empty(gens))


def resolve_ai_label(requested: bool, gens: Sequence[Generation]) -> str:
    """AI 标识三态：disabled / applied / not_applicable。"""
    if not requested:
        return "disabled"
    return "applied" if has_ai_text(gens) else "not_applicable"


# ─── 旧 TXT 口径（逐字节兼容） ────────────────────────────────────────────


def build_body(rows) -> str:
    """把 (chapter_range, text) 拼成带章标题的正文。

    与旧 _export_body 逐字一致：空正文跳过；标签去空白后命中 CHAPTER_RE
    且与上一章不同才输出标题行；段落间换行空行，末尾 strip()。
    """
    parts: list[str] = []
    last_label: str | None = None
    for label, text in rows:
        body = (text or "").strip()
        if not body:
            continue
        label = (label or "").strip()
        if label and label != last_label and CHAPTER_RE.match(label):
            parts.append(label)
            last_label = label
        parts.append(body)
    return "\n\n".join(parts).strip()


def txt_header(project: Project, gens: Sequence[Generation]) -> str:
    """旧 TXT 头部（三行 + 分隔线 + 空行）。

    共 len(gens) 段 用全部行数（含空正文行）—— 这是旧行为，兼容红线。
    新格式（Markdown / EPUB）统一改用非空段数。
    """
    return (
        f"《{project.title or '未命名'}》\n"
        f"类型：{project.genre or '未指定'} · 风格：{project.style or '未指定'} · "
        f"构思方式：{mode_label(project)} · 共 {len(gens)} 段\n"
        f"{'—' * 24}\n\n"
    )


def plain_txt(project: Project, gens: Sequence[Generation]) -> str:
    """旧 export-txt 的完整响应体 = 头部 + build_body。逐字节兼容。"""
    return txt_header(project, gens) + build_body(export_rows(gens))


# ─── 分章（唯一口径） ────────────────────────────────────────────────────


@dataclass(frozen=True)
class ChapterGroup:
    """一个导出章节组：标题、是否章标签、段落（split_paragraphs 口径）、段号。"""

    title: str
    labelled: bool
    paragraphs: tuple[str, ...]
    segment_nos: tuple[int, ...]


def group_chapters(gens: Sequence[Generation]) -> list[ChapterGroup]:
    """按 segment_no 升序把生成行分组成章（TXT 标识路径 / MD / EPUB 共用）。

    判定表：
    - 空正文行跳过（不产生空组）；
    - 标签去空白后命中 CHAPTER_RE 且 != 上一标签 → 开新课组，labelled=True；
    - 命中且 == 上一标签 → 并入上一组（同章多段合并）；
    - 标签为空或不命中 → last_label=None，独立成组，标题 第 {segment_no} 段，
      labelled=False；
    - 本行段落统一追加到最后一组，保证输出顺序恒等于输入升序。
    """
    titles: list[str] = []
    labelled: list[bool] = []
    paragraphs: list[list[str]] = []
    segment_nos: list[list[int]] = []
    last_label: str | None = None

    for gen in gens:
        text = gen.text or ""
        if not text.strip():
            continue
        label = (gen.chapter_range or "").strip()
        if label and CHAPTER_RE.match(label):
            if label != last_label:
                last_label = label
                titles.append(label)
                labelled.append(True)
                paragraphs.append([])
                segment_nos.append([])
        else:
            last_label = None
            titles.append(f"第 {gen.segment_no} 段")
            labelled.append(False)
            paragraphs.append([])
            segment_nos.append([])
        paragraphs[-1].extend(split_paragraphs(text))
        segment_nos[-1].append(int(gen.segment_no))

    return [
        ChapterGroup(
            title=titles[index],
            labelled=labelled[index],
            paragraphs=tuple(paragraphs[index]),
            segment_nos=tuple(segment_nos[index]),
        )
        for index in range(len(titles))
    ]


# ─── TXT ─────────────────────────────────────────────────────────────────


def render_txt(project: Project, gens: Sequence[Generation], *, ai_label: str) -> str:
    """TXT 渲染。

    ai_label 不是 applied（即 disabled / not_applicable）时与旧 export-txt
    响应体逐字节相同；applied 时在头部加一行文件级标识、每组章末加一行章末标识。
    """
    if ai_label != "applied":
        return plain_txt(project, gens)
    groups = group_chapters(gens)
    body = "\n\n".join(
        "\n\n".join(
            ([group.title] if group.labelled else [])
            + list(group.paragraphs)
            + [AI_CHAPTER_NOTICE]
        )
        for group in groups
    ).strip()
    return txt_header(project, gens) + AI_FILE_NOTICE_LINE + "\n\n" + body


# ─── Markdown ────────────────────────────────────────────────────────────


def render_markdown(project: Project, gens: Sequence[Generation], *, ai_label: str) -> str:
    """Markdown 渲染（固定顺序：front matter → H1 → 概览 → 标识块 → 章节块）。"""
    applied = ai_label == "applied"
    title = project.title or "未命名"
    genre = project.genre or "未指定"
    style = project.style or "未指定"
    active = non_empty(gens)

    front_matter = "\n".join(
        [
            "---",
            f"title: {_yaml_str(title)}",
            f"genre: {_yaml_str(genre)}",
            f"style: {_yaml_str(style)}",
            f"segments: {len(active)}",
            f"ai_label: {'true' if applied else 'false'}",
            "---",
        ]
    )

    overview = (
        f"> 类型：{genre} · 风格：{style} · 构思方式：{mode_label(project)} · "
        f"共 {len(active)} 段"
    )
    blocks: list[str] = [front_matter, f"# 《{title}》", overview]
    if applied:
        blocks.append(f"> {AI_FILE_NOTICE_LINE}")

    for group in group_chapters(gens):
        parts: list[str] = []
        if group.labelled:
            parts.append(f"## {group.title}")
        parts.extend(group.paragraphs)
        if applied:
            parts.append(f"*{AI_CHAPTER_NOTICE}*")
        blocks.append("\n\n".join(parts))

    return "\n\n".join(blocks) + "\n"


# ─── EPUB 3 ──────────────────────────────────────────────────────────────


def _xhtml(title: str, body_lines: list[str]) -> str:
    """统一 XHTML 外壳（EPUB 3 content document）。"""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">\n'
        f"<head><title>{_xml_text(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="styles.css"/></head>\n'
        "<body>\n"
        + "\n".join(body_lines)
        + "\n</body>\n"
        "</html>\n"
    )


def _write_zip_entry(
    zf: zipfile.ZipFile, name: str, data: bytes | str, compress_type: int
) -> None:
    """按固定元数据写 zip 条目（时间戳 / 权限 / 显式压缩方式 / 无 extra）。"""
    info = zipfile.ZipInfo(name, date_time=_ZIP_DATE_TIME)
    info.compress_type = compress_type
    info.external_attr = _ZIP_EXTERNAL_ATTR
    info.create_system = 3
    info.extra = b""
    payload = data.encode("utf-8") if isinstance(data, str) else data
    zf.writestr(info, payload)


def _normalize_exported_at(exported_at: datetime | None) -> datetime:
    """把导出时刻归一到 UTC（无时区按 UTC 处理）。"""
    if exported_at is None:
        return datetime.now(timezone.utc)
    if exported_at.tzinfo is None:
        return exported_at.replace(tzinfo=timezone.utc)
    return exported_at.astimezone(timezone.utc)


def render_epub(
    project: Project,
    gens: Sequence[Generation],
    *,
    ai_label: str,
    exported_at: datetime | None = None,
) -> bytes:
    """EPUB 3 渲染（标准库 zipfile 手工打包）。

    条目顺序：mimetype（首条、ZIP_STORED、无 extra）→ container.xml →
    content.opf → nav.xhtml → styles.css → chNNN.xhtml… → notice.xhtml（仅 applied）。
    """
    applied = ai_label == "applied"
    modified = _normalize_exported_at(exported_at).strftime("%Y-%m-%dT%H:%M:%SZ")
    title = project.title or "未命名"
    groups = group_chapters(gens)
    digest = hashlib.sha256(plain_txt(project, gens).encode("utf-8")).hexdigest()
    book_uuid = uuid.uuid5(
        uuid.NAMESPACE_URL, f"{AI_TOOL_NAME}:project:{project.id}:{digest}"
    )

    metadata_lines = [
        f'    <dc:identifier id="bookid">urn:uuid:{book_uuid}</dc:identifier>',
        f"    <dc:title>{_xml_text(title)}</dc:title>",
        "    <dc:language>zh-CN</dc:language>",
        "    <dc:creator>未署名</dc:creator>",
        f'    <meta property="dcterms:modified">{modified}</meta>',
    ]
    if applied:
        metadata_lines.append(f"    <dc:contributor>{AI_TOOL_NAME}</dc:contributor>")
        metadata_lines.append(f"    <dc:description>{_xml_text(AI_FILE_NOTICE)}</dc:description>")

    manifest_lines = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="css" href="styles.css" media-type="text/css"/>',
    ]
    spine_lines: list[str] = []
    if applied:
        manifest_lines.append(
            '    <item id="notice" href="notice.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine_lines.append('    <itemref idref="notice"/>')
    for index in range(1, len(groups) + 1):
        ch_id = f"ch{index:03d}"
        manifest_lines.append(
            f'    <item id="{ch_id}" href="{ch_id}.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine_lines.append(f'    <itemref idref="{ch_id}"/>')

    opf = "\n".join(
        [
            '<?xml version="1.0" encoding="utf-8"?>',
            '<package version="3.0" unique-identifier="bookid" xmlns="http://www.idpf.org/2007/opf">',
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">',
            *metadata_lines,
            "  </metadata>",
            "  <manifest>",
            *manifest_lines,
            "  </manifest>",
            "  <spine>",
            *spine_lines,
            "  </spine>",
            "</package>",
        ]
    ) + "\n"

    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    nav_items: list[str] = []
    if applied:
        nav_items.append(
            f'      <li><a href="notice.xhtml">{_xml_text(AI_LABEL_TITLE)}</a></li>'
        )
    for index, group in enumerate(groups, start=1):
        nav_items.append(
            f'      <li><a href="ch{index:03d}.xhtml">{_xml_text(group.title)}</a></li>'
        )
    nav_inner = [
        '<nav epub:type="toc" id="toc">',
        "  <h1>目录</h1>",
        "  <ol>",
        *nav_items,
        "  </ol>",
        "</nav>",
    ]
    nav = _xhtml("目录", nav_inner)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _write_zip_entry(zf, "mimetype", b"application/epub+zip", zipfile.ZIP_STORED)
        _write_zip_entry(
            zf, "META-INF/container.xml", container, zipfile.ZIP_DEFLATED
        )
        _write_zip_entry(zf, "OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
        _write_zip_entry(zf, "OEBPS/nav.xhtml", nav, zipfile.ZIP_DEFLATED)
        _write_zip_entry(zf, "OEBPS/styles.css", _STYLES_CSS, zipfile.ZIP_DEFLATED)
        for index, group in enumerate(groups, start=1):
            body_lines = [f"<h1>{_xml_text(group.title)}</h1>"]
            body_lines.extend(f"<p>{_xml_text(paragraph)}</p>" for paragraph in group.paragraphs)
            if applied:
                body_lines.append(
                    f'<p class="ai-notice">{_xml_text(AI_CHAPTER_NOTICE)}</p>'
                )
            _write_zip_entry(
                zf,
                f"OEBPS/ch{index:03d}.xhtml",
                _xhtml(group.title, body_lines),
                zipfile.ZIP_DEFLATED,
            )
        if applied:
            notice_lines = [
                f"<h1>{_xml_text(AI_LABEL_TITLE)}</h1>",
                f"<p>{_xml_text(AI_FILE_NOTICE)}</p>",
                f"<p>导出工具：{_xml_text(AI_TOOL_NAME)}</p>",
                f"<p>导出时间：{_xml_text(modified)}</p>",
            ]
            _write_zip_entry(
                zf,
                "OEBPS/notice.xhtml",
                _xhtml(AI_LABEL_TITLE, notice_lines),
                zipfile.ZIP_DEFLATED,
            )
    return buf.getvalue()


# ─── 文件名与响应头 ──────────────────────────────────────────────────────


def safe_filename(title: str | None, ext: str) -> tuple[str, str]:
    """(ascii_name, quoted_utf_name)；清洗式与旧 export-txt 逐字一致。

    ascii 回退名只保留 ASCII 字符，空了回退 "novel"；UTF-8 名按 RFC 5987
    做 URL 编码（含扩展名）。
    """
    safe = _FILENAME_BAD.sub("_", title or "novel")
    ascii_name = _NON_ASCII.sub("", safe) or "novel"
    utf_name = quote(f"{safe}.{ext}", safe="")
    return ascii_name, utf_name


def content_disposition(title: str | None, ext: str) -> str:
    """RFC 5987 Content-Disposition（ASCII 回退名 + UTF-8 名）。"""
    ascii_name, utf_name = safe_filename(title, ext)
    return f'attachment; filename="{ascii_name}.{ext}"; filename*=UTF-8\'\'{utf_name}'


def export_headers(
    project: Project, *, ext: str, fmt: str, ai_label: str, preflight_status: str
) -> dict[str, str]:
    """统一导出端点的固定响应头。"""
    return {
        "Content-Disposition": content_disposition(project.title, ext),
        "X-Export-Format": fmt,
        "X-AI-Label": ai_label,
        "X-Preflight-Status": preflight_status,
    }
