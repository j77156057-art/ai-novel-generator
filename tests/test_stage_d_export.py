"""阶段 D · 成品导出 / AI 内容标识 / 发布前检查 验收测试。

含两层：
- 单元层：直接调 app.exporting / app.preflight 纯函数（不需要 HTTP）；
- 契约层：TestClient 走 /api/projects/{id}/export、/preflight、旧 /export-txt。
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from types import SimpleNamespace

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import exporting, preflight  # noqa: E402
from app.db import Base, get_db  # noqa: E402
from app.generation import chapter_evidence  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import EvalRun, Generation, Project  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    fastapi_app.dependency_overrides.clear()


# ─── 构造器 ──────────────────────────────────────────────────────────────


def _project(**kwargs):
    defaults = dict(
        id=12,
        title="押一付三",
        genre="都市",
        style="知乎盐选",
        mode="quick",
        generation_length=4000,
        target_length=5000,
        work_type="serial",
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _gen(**kwargs):
    defaults = dict(
        id=1,
        project_id=12,
        segment_no=1,
        chapter_range=None,
        text="正文内容",
        quality_json=None,
        source="ai",
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _engine_and_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, factory


def _client_and_factory():
    _, factory = _engine_and_factory()

    def _override():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _override
    return TestClient(fastapi_app), factory


# ======================================================================
# T01 · exporting 纯函数层
# ======================================================================


def test_build_body_adds_chapter_headings_once():
    body = exporting.build_body([
        ("第1章《押一付三》", "一正文"),
        ("第1章《押一付三》", "续段"),
        ("第2章《子时后禁止开电梯》", "二正文"),
        ("段3", "段模式正文"),
        ("第3章《炸炉》", "   "),
    ])
    assert body.count("第1章《押一付三》") == 1
    assert body.index("第1章《押一付三》") < body.index("一正文")
    assert body.index("续段") < body.index("第2章《子时后禁止开电梯》")
    assert "段3" not in body


def test_plain_txt_frozen_literal():
    proj = _project()
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章《押一付三》", text="一正文"),
        _gen(id=2, segment_no=2, chapter_range="第1章《押一付三》", text="续段"),
    ]
    expected = (
        "《押一付三》\n"
        "类型：都市 · 风格：知乎盐选 · 构思方式：直接构思 · 共 2 段\n"
        + "—" * 24
        + "\n\n第1章《押一付三》\n\n一正文\n\n续段"
    )
    assert exporting.plain_txt(proj, gens) == expected
    assert not exporting.plain_txt(proj, gens).endswith("\n")


def test_txt_header_counts_all_rows_including_empty():
    proj = _project()
    gens = [
        _gen(id=1, segment_no=1, text="正文一"),
        _gen(id=2, segment_no=2, text="   "),
        _gen(id=3, segment_no=3, text="正文三"),
    ]
    header = exporting.txt_header(proj, gens)
    assert "共 3 段" in header
    assert header.endswith("—" * 24 + "\n\n")


def test_group_chapters_merges_same_chapter():
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章 A", text="甲\n\n乙"),
        _gen(id=2, segment_no=2, chapter_range="第1章 A", text="丙"),
        _gen(id=3, segment_no=3, chapter_range="第2章 B", text="丁"),
    ]
    groups = exporting.group_chapters(gens)
    assert len(groups) == 2
    assert groups[0].title == "第1章 A"
    assert groups[0].labelled is True
    assert groups[0].paragraphs == ("甲", "乙", "丙")
    assert groups[0].segment_nos == (1, 2)
    assert groups[1].title == "第2章 B"


def test_group_chapters_segment_mode_titles():
    gens = [
        _gen(id=1, segment_no=1, chapter_range="段1", text="第一段"),
        _gen(id=2, segment_no=2, chapter_range="段2", text="第二段"),
    ]
    groups = exporting.group_chapters(gens)
    assert [g.title for g in groups] == ["第 1 段", "第 2 段"]
    assert all(g.labelled is False for g in groups)


def test_group_chapters_skips_empty_rows_and_keeps_order():
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章 A", text="甲"),
        _gen(id=2, segment_no=2, chapter_range="第1章 A", text="  "),
        _gen(id=3, segment_no=3, chapter_range="第1章 A", text="乙"),
        _gen(id=4, segment_no=4, chapter_range=None, text="丙"),
    ]
    groups = exporting.group_chapters(gens)
    assert len(groups) == 2
    assert groups[0].paragraphs == ("甲", "乙")
    assert groups[0].segment_nos == (1, 3)
    assert groups[1].title == "第 4 段"
    nos = [n for g in groups for n in g.segment_nos]
    assert nos == sorted(nos)


def test_group_chapters_mixed_labels_keep_segment_order():
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章 A", text="甲"),
        _gen(id=2, segment_no=2, chapter_range="段2", text="乙"),
        _gen(id=3, segment_no=3, chapter_range="第1章 A", text="丙"),
    ]
    groups = exporting.group_chapters(gens)
    assert len(groups) == 3
    assert [g.segment_nos for g in groups] == [(1,), (2,), (3,)]
    assert [g.title for g in groups] == ["第1章 A", "第 2 段", "第1章 A"]


def test_resolve_ai_label_states():
    ai_gens = [_gen(text="正文", source="ai")]
    user_gens = [_gen(text="正文", source="user")]
    assert exporting.resolve_ai_label(True, ai_gens) == "applied"
    assert exporting.resolve_ai_label(True, user_gens) == "not_applicable"
    assert exporting.resolve_ai_label(False, ai_gens) == "disabled"
    assert exporting.resolve_ai_label(False, user_gens) == "disabled"


def _md_gens():
    return [
        _gen(id=1, segment_no=1, chapter_range="第1章 A", text="甲"),
        _gen(id=2, segment_no=2, chapter_range="第1章 A", text="乙"),
        _gen(id=3, segment_no=3, chapter_range="  ", text="  "),
        _gen(id=4, segment_no=4, chapter_range="第2章 B", text="丙"),
    ]


def test_render_markdown_structure_and_segments():
    proj = _project()
    gens = _md_gens()
    md = exporting.render_markdown(proj, gens, ai_label="applied")
    assert md.startswith("---\ntitle: \"押一付三\"\n")
    assert "segments: 3\n" in md
    assert "ai_label: true\n" in md
    assert md.index("# 《押一付三》") > md.index("\n---\n")
    assert "共 3 段" in md
    assert md.count("## ") == 2
    assert md.count(exporting.AI_FILE_NOTICE_LINE) == 1
    assert md.count(exporting.AI_CHAPTER_NOTICE) == 2
    assert md.endswith("\n") and not md.endswith("\n\n")


def test_render_markdown_disabled_has_no_ai_marks():
    proj = _project()
    gens = _md_gens()
    applied = exporting.render_markdown(proj, gens, ai_label="applied")
    for state in ("disabled", "not_applicable"):
        md = exporting.render_markdown(proj, gens, ai_label=state)
        assert "AI 生成" not in md
        assert "ai-novel-generator" not in md
        assert "ai_label: false" in md
        assert md.count("## ") == applied.count("## ")


def test_render_markdown_segment_mode_has_no_heading():
    proj = _project()
    gens = [
        _gen(id=1, segment_no=1, chapter_range="段1", text="第一段"),
        _gen(id=2, segment_no=2, chapter_range="段2", text="第二段"),
    ]
    md = exporting.render_markdown(proj, gens, ai_label="disabled")
    assert "## " not in md
    assert "共 2 段" in md


def test_render_markdown_yaml_scalar_escaping():
    proj = _project(title='书"名\\尾\n下一行', genre="")
    md = exporting.render_markdown(proj, [_gen(text="正文")], ai_label="disabled")
    assert 'title: "书\\"名\\\\尾 下一行"' in md
    assert 'genre: "未指定"' in md
    assert exporting._yaml_str("") == '""'
    assert exporting._yaml_str("a\tb\r\nc") == '"a b  c"'


def _zip_entries(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {info.filename: zf.read(info.filename) for info in zf.infolist()}


def _fixed_moment() -> datetime:
    return datetime(2026, 10, 1, 8, 0, 0, tzinfo=timezone.utc)


def test_render_epub_zip_and_package_structure():
    proj = _project()
    data = exporting.render_epub(
        proj, _md_gens(), ai_label="applied", exported_at=_fixed_moment()
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert infos[0].extra == b""
        assert infos[0].date_time == (1980, 1, 1, 0, 0, 0)
        assert zf.read("mimetype") == b"application/epub+zip"
        names = {info.filename for info in infos}
        assert "OEBPS/content.opf" in names
        container = zf.read("META-INF/container.xml").decode()
        assert 'full-path="OEBPS/content.opf"' in container
        opf_text = zf.read("OEBPS/content.opf").decode()
        root = ET.fromstring(opf_text)
        ns = {"opf": "http://www.idpf.org/2007/opf"}
        manifest = {
            item.attrib["id"]: item.attrib["href"]
            for item in root.findall("opf:manifest/opf:item", ns)
        }
        for href in manifest.values():
            assert f"OEBPS/{href}" in names
        spine = [e.attrib["idref"] for e in root.findall("opf:spine/opf:itemref", ns)]
        assert all(ref in manifest for ref in spine)
        assert spine[0] == "notice"
        assert manifest["notice"] == "notice.xhtml"
        nav = zf.read("OEBPS/nav.xhtml").decode()
        assert 'epub:type="toc"' in nav
        assert nav.count("<li>") == 3
        assert "OEBPS/ch001.xhtml" in names and "OEBPS/ch002.xhtml" in names


def test_render_epub_deterministic_and_timestamp_only_diff():
    proj = _project()
    gens = _md_gens()
    first = exporting.render_epub(
        proj, gens, ai_label="applied", exported_at=_fixed_moment()
    )
    again = exporting.render_epub(
        proj, gens, ai_label="applied", exported_at=_fixed_moment()
    )
    assert first == again
    other = datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    later = exporting.render_epub(
        proj, gens, ai_label="applied", exported_at=other
    )
    first_entries = _zip_entries(first)
    later_entries = _zip_entries(later)
    assert set(first_entries) == set(later_entries)
    for name in first_entries:
        if name in ("OEBPS/content.opf", "OEBPS/notice.xhtml"):
            continue
        assert first_entries[name] == later_entries[name]
    old_ts = b"2026-10-01T08:00:00Z"
    new_ts = b"2027-01-02T03:04:05Z"
    for name in ("OEBPS/content.opf", "OEBPS/notice.xhtml"):
        assert old_ts in first_entries[name]
        assert new_ts in later_entries[name]
        assert first_entries[name].replace(old_ts, b"X") == later_entries[name].replace(new_ts, b"X")


def test_render_epub_disabled_and_not_applicable_omit_ai_marks():
    proj = _project()
    gens = _md_gens()
    for state in ("disabled", "not_applicable"):
        data = exporting.render_epub(
            proj, gens, ai_label=state, exported_at=_fixed_moment()
        )
        entries = _zip_entries(data)
        assert "OEBPS/notice.xhtml" not in entries
        opf = entries["OEBPS/content.opf"].decode()
        assert "dc:description" not in opf
        assert "dc:contributor" not in opf
        assert "ai-novel-generator" not in opf
        chapters = [v.decode() for k, v in entries.items() if k.startswith("OEBPS/ch")]
        assert chapters and all("ai-notice" not in text for text in chapters)
        nav = entries["OEBPS/nav.xhtml"].decode()
        assert nav.count("<li>") == 2 and "notice.xhtml" not in nav


def test_render_epub_escapes_xml_and_strips_control_chars():
    proj = _project(title="A&B <书>\x07")
    gens = [{
        "id": 1,
        "segment_no": 1,
        "chapter_range": "第1章 <危险> & 标题",
        "text": "正文 & <tag> \x07 结束",
        "source": "ai",
    }]
    gens = [_gen(**gens[0])]
    data = exporting.render_epub(
        proj, gens, ai_label="applied", exported_at=_fixed_moment()
    )
    entries = _zip_entries(data)
    for raw in entries.values():
        ET.fromstring(raw) if raw.startswith(b"<?xml") else None
    chapter = entries["OEBPS/ch001.xhtml"].decode()
    assert "&amp;" in chapter and "&lt;tag&gt;" in chapter
    assert "\x07" not in chapter
    opf = entries["OEBPS/content.opf"].decode()
    assert "\x07" not in opf and "A&amp;B &lt;书&gt;" in opf


def test_render_epub_empty_rows_do_not_create_empty_chapters():
    proj = _project()
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章 A", text="正文一"),
        _gen(id=2, segment_no=2, chapter_range="第1章 A", text="   "),
        _gen(id=3, segment_no=3, chapter_range="第2章 B", text="正文二"),
    ]
    entries = _zip_entries(
        exporting.render_epub(
            proj, gens, ai_label="disabled", exported_at=_fixed_moment()
        )
    )
    chapters = sorted(k for k in entries if re.match(r"OEBPS/ch\d+\.xhtml$", k))
    assert chapters == ["OEBPS/ch001.xhtml", "OEBPS/ch002.xhtml"]
    assert all("<p>" in entries[name].decode() for name in chapters)


def test_render_epub_identifier_is_deterministic_uuid5():
    import hashlib
    import uuid

    proj = _project()
    gens = _md_gens()
    digest = hashlib.sha256(exporting.plain_txt(proj, gens).encode("utf-8")).hexdigest()
    expected = uuid.uuid5(
        uuid.NAMESPACE_URL, f"ai-novel-generator:project:{proj.id}:{digest}"
    )
    for state in ("applied", "disabled"):
        entries = _zip_entries(
            exporting.render_epub(
                proj, gens, ai_label=state, exported_at=_fixed_moment()
            )
        )
        assert f"urn:uuid:{expected}" in entries["OEBPS/content.opf"].decode()
    changed = _md_gens()
    changed[0].text = "改过的正文"
    other = _zip_entries(
        exporting.render_epub(
            proj, changed, ai_label="disabled", exported_at=_fixed_moment()
        )
    )
    assert f"urn:uuid:{expected}" not in other["OEBPS/content.opf"].decode()


def test_render_txt_applied_adds_file_and_chapter_notices():
    proj = _project()
    gens = _md_gens()
    txt = exporting.render_txt(proj, gens, ai_label="applied")
    header = exporting.txt_header(proj, gens)
    assert txt.startswith(header + exporting.AI_FILE_NOTICE_LINE + "\n\n")
    assert txt.count(exporting.AI_CHAPTER_NOTICE) == 2
    for state in ("disabled", "not_applicable"):
        assert exporting.render_txt(proj, gens, ai_label=state) == exporting.plain_txt(proj, gens)


def test_safe_filename_disposition_and_headers():
    from urllib.parse import quote

    ascii_name, utf_name = exporting.safe_filename("都市:夜/行?", "txt")
    assert ascii_name == "___"
    assert utf_name == quote("都市_夜_行_.txt", safe="")
    disp = exporting.content_disposition("都市:夜/行?", "epub")
    assert disp.startswith('attachment; filename="___.epub"; filename*=UTF-8\'\'')
    assert exporting.safe_filename("中文书名", "md")[0] == "novel"
    ascii_plain, _ = exporting.safe_filename("Novel 1", "md")
    assert ascii_plain == "Novel 1"
    headers = exporting.export_headers(
        _project(title="中文书名"),
        ext="epub",
        fmt="epub",
        ai_label="applied",
        preflight_status="warn",
    )
    assert headers["X-Export-Format"] == "epub"
    assert headers["X-AI-Label"] == "applied"
    assert headers["X-Preflight-Status"] == "warn"
    assert 'filename="novel.epub"' in headers["Content-Disposition"]
    assert "filename*=UTF-8''%E4%B8%AD" in headers["Content-Disposition"]


# ======================================================================
# T01 · preflight 纯函数层
# ======================================================================


def _fresh_db():
    _, factory = _engine_and_factory()
    return factory()


def test_preflight_empty_project_report_shape():
    db = _fresh_db()
    proj = _project()
    report = preflight.build_report(db, proj, [])
    assert report["project_id"] == proj.id
    assert report["status"] == "block"
    assert report["counts"] == {"block": 1, "warn": 0, "info": 3}
    assert [c["id"] for c in report["checks"]] == [
        "body",
        "word_count",
        "coherence",
        "continuity",
        "eval_regression",
    ]
    by_id = {c["id"]: c for c in report["checks"]}
    assert by_id["body"]["status"] == "block"
    assert by_id["body"]["message"] == "尚无生成内容，无法导出"
    assert by_id["word_count"]["status"] == "ok"
    assert by_id["coherence"]["status"] == "info"
    assert by_id["continuity"]["status"] == "info"
    assert by_id["eval_regression"]["status"] == "info"
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", report["checked_at"])


@pytest.mark.parametrize(
    "payload,expected",
    [
        ("{not json", "info"),
        ("[]", "info"),
        (None, "info"),
        ('{"coherence": 5}', "info"),
        ('{"coherence":{"findings":[{"key":"a"}]}}', "ok"),
    ],
)
def test_preflight_bad_quality_json_degrades(payload, expected):
    db = _fresh_db()
    proj = _project()
    gens = [_gen(text="正文内容", quality_json=payload)]
    report = preflight.build_report(db, proj, gens)
    by_id = {c["id"]: c for c in report["checks"]}
    assert by_id["coherence"]["status"] == expected
    assert by_id["continuity"]["status"] == "info"
    assert report["status"] in {"ok", "warn", "block"}


def test_preflight_body_warn_on_empty_rows():
    db = _fresh_db()
    proj = _project()
    gens = [
        _gen(segment_no=1, chapter_range="第1章", text="正文内容"),
        _gen(segment_no=2, chapter_range="第2章", text="   "),
    ]
    body = preflight.build_report(db, proj, gens)["checks"][0]
    assert body["status"] == "warn"
    assert body["count"] == 1
    assert body["items"] == [{"segment_no": 2, "chapter_range": "第2章"}]
    assert "1 段正文为空" in body["message"] and "共 2 段" in body["message"]


def test_preflight_word_count_serial_deviations():
    db = _fresh_db()
    proj = _project(generation_length=1000)
    gens = [
        _gen(id=1, segment_no=1, chapter_range="第1章", text="短"),
        _gen(id=2, segment_no=2, chapter_range="第2章", text="长" * 2500),
        _gen(id=3, segment_no=3, chapter_range="第3章", text="中" * 1000),
    ]
    wc = preflight.build_report(db, proj, gens)["checks"][1]
    assert wc["status"] == "warn"
    assert wc["count"] == 2
    assert [item["segment_no"] for item in wc["items"]] == [1, 2]
    assert wc["items"][0]["threshold"] == 500
    assert wc["items"][1]["threshold"] == 2000
    assert "2 段字数偏离目标" in wc["message"]


def test_preflight_word_count_short_work_type():
    db = _fresh_db()
    proj = _project(work_type="short", target_length=1000)
    short_wc = preflight.build_report(db, proj, [_gen(text="字" * 300)])["checks"][1]
    assert short_wc["status"] == "warn" and short_wc["count"] == 1
    assert short_wc["items"][0]["segment_no"] == 0
    assert "全书 300 字" in short_wc["message"]
    ok_wc = preflight.build_report(db, proj, [_gen(text="字" * 800)])["checks"][1]
    assert ok_wc["status"] == "ok" and "全书 800 字" in ok_wc["message"]


def _quality(**payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def test_preflight_coherence_blocking_and_ack():
    db = _fresh_db()
    proj = _project()
    findings = [
        {
            "key": "chapter_prohibition@2",
            "check": "chapter_prohibition",
            "message": "必须处理的问题",
        },
        {
            "key": "pov_omniscient@1",
            "check": "pov_omniscient",
            "severity": "advisory",
            "message": "只提示",
        },
        {
            "key": "no_antecedent@1",
            "check": "no_antecedent",
            "severity": "review_required",
            "message": "需复核",
        },
    ]
    pending_quality = _quality(
        coherence={"findings": findings, "acknowledged": ["no_antecedent@1"]}
    )
    gens = [_gen(id=7, segment_no=2, text="正文内容", quality_json=pending_quality)]
    coherence = preflight.build_report(db, proj, gens)["checks"][2]
    assert coherence["status"] == "block"
    assert coherence["count"] == 1
    assert "有 1 条必须处理" in coherence["message"]
    assert [item["key"] for item in coherence["items"]] == ["chapter_prohibition@2"]
    assert coherence["items"][0]["generation_id"] == 7
    assert coherence["items"][0]["severity"] == "blocking"
    acked_quality = _quality(
        coherence={
            "findings": findings,
            "acknowledged": ["no_antecedent@1", "chapter_prohibition@2"],
        }
    )
    gens_ok = [_gen(id=7, segment_no=2, text="正文内容", quality_json=acked_quality)]
    coherence_ok = preflight.build_report(db, proj, gens_ok)["checks"][2]
    assert coherence_ok["status"] == "ok"
    assert coherence_ok["count"] == 0


def test_preflight_coherence_review_only_warn_and_bad_shapes():
    db = _fresh_db()
    proj = _project()
    findings = [
        {"key": "no_antecedent@2", "check": "no_antecedent", "severity": "review_required", "message": "乙"},
        {"key": "no_antecedent@1", "check": "no_antecedent", "severity": "review_required", "message": "甲"},
    ]
    bad_ack = _quality(coherence={"findings": findings, "acknowledged": "oops"})
    gens = [
        _gen(id=1, segment_no=1, text="正文一", quality_json=bad_ack),
        _gen(id=2, segment_no=2, text="正文二", quality_json=_quality(coherence={"findings": "notalist"})),
    ]
    coherence = preflight.build_report(db, proj, gens)["checks"][2]
    assert coherence["status"] == "warn"
    assert coherence["count"] == 2
    assert [item["key"] for item in coherence["items"]] == ["no_antecedent@1", "no_antecedent@2"]
    assert "有 2 条需复核" in coherence["message"]
    shrug = [_gen(id=3, segment_no=1, text="正文", quality_json=_quality(coherence={"findings": [None, {"key": ""}, {"key": "x", "check": "pov_omniscient"}]}))]
    worry = preflight.build_report(db, proj, shrug)["checks"][2]
    assert worry["status"] == "ok" and worry["count"] == 0


def test_preflight_continuity_counts_unhandled_high(monkeypatch):
    monkeypatch.setattr(chapter_evidence, "public_report", lambda gen, report: report)
    db = _fresh_db()
    proj = _project()
    review = {
        "status": "passed",
        "continuity_review": {
            "status": "review",
            "checks": [
                {"id": "continuity:1", "severity": "high", "kind": "position", "reason": "未处理"},
                {"id": "continuity:2", "severity": "high", "kind": "position", "reason": "已接受"},
                {"id": "continuity:3", "severity": "high", "kind": "object", "reason": "要改"},
                {"id": "continuity:4", "severity": "medium", "kind": "object", "reason": "中"},
            ],
            "decisions": {
                "continuity:2": {"decision": "accepted"},
                "continuity:3": {"decision": "revise"},
            },
        },
    }
    gens = [
        _gen(id=21, segment_no=1, text="正文", quality_json=_quality(chapter_evidence=review))
    ]
    continuity = preflight.build_report(db, proj, gens)["checks"][3]
    assert continuity["status"] == "warn"
    assert continuity["count"] == 2
    keys = [item["key"] for item in continuity["items"]]
    assert keys == ["continuity:1", "continuity:3"]
    assert continuity["items"][0]["generation_id"] == 21
    assert continuity["items"][0]["kind"] == "position"
    assert "2 条高优先级" in continuity["message"]


def test_preflight_continuity_stale_report_skipped():
    db = _fresh_db()
    proj = _project()
    stale_report = {
        "status": "passed",
        "version": "not-the-text-version",
        "continuity_review": {
            "status": "review",
            "checks": [{"id": "continuity:9", "severity": "high", "kind": "x", "reason": "y"}],
        },
    }
    gens = [
        _gen(
            id=3,
            segment_no=1,
            text="正文",
            quality_json=_quality(chapter_evidence=stale_report),
        )
    ]
    continuity = preflight.build_report(db, proj, gens)["checks"][3]
    assert continuity["status"] == "info"
    assert continuity["message"] == "尚无有效的跨章连续性报告"


def test_preflight_continuity_public_report_raises_is_skipped(monkeypatch):
    def _boom(gen, report):
        raise RuntimeError("bad report")

    monkeypatch.setattr(chapter_evidence, "public_report", _boom)
    db = _fresh_db()
    proj = _project()
    gens = [
        _gen(
            segment_no=1,
            text="正文",
            quality_json=_quality(chapter_evidence={"status": "passed"}),
        )
    ]
    continuity = preflight.build_report(db, proj, gens)["checks"][3]
    assert continuity["status"] == "info"


def _add_eval_run(
    db, *, project_id=12, chapters=2, regressed=None, raw_regressed=None, scope="project"
):
    run = EvalRun(
        scope=scope,
        project_id=project_id,
        chapters=chapters,
        metrics_json="{}",
        regressed_json=(
            raw_regressed
            if raw_regressed is not None
            else json.dumps(regressed or [], ensure_ascii=False)
        ),
    )
    db.add(run)
    db.commit()
    return run


def _two_text_gens():
    return [
        _gen(id=1, segment_no=1, chapter_range="第1章", text="正文一"),
        _gen(id=2, segment_no=2, chapter_range="第2章", text="正文二"),
    ]


def test_preflight_eval_regression_no_runs_info():
    db = _fresh_db()
    proj = _project()
    ev = preflight.build_report(db, proj, _two_text_gens())["checks"][4]
    assert ev["status"] == "info"
    assert ev["message"] == "尚未做过评测，可在评测看板运行一次"


def test_preflight_eval_regression_stale_when_chapters_differ():
    db = _fresh_db()
    proj = _project()
    _add_eval_run(db, chapters=1, regressed=[{"metric": "dup20"}])
    ev = preflight.build_report(db, proj, _two_text_gens())["checks"][4]
    assert ev["status"] == "info"
    assert "评测结果已过期（评测 1 章 / 当前 2 章）" in ev["message"]
    assert ev["count"] == 0


def test_preflight_eval_regression_ok_when_empty_or_bad_json():
    db = _fresh_db()
    proj = _project()
    _add_eval_run(db, chapters=2, regressed=[])
    ev = preflight.build_report(db, proj, _two_text_gens())["checks"][4]
    assert ev["status"] == "ok" and ev["message"] == "最近一次评测无指标回归"
    _add_eval_run(db, chapters=2, raw_regressed="{not json")
    ev_bad = preflight.build_report(db, proj, _two_text_gens())["checks"][4]
    assert ev_bad["status"] == "ok"


def test_preflight_eval_regression_warn_items_match_regressed():
    db = _fresh_db()
    proj = _project()
    regressed = [
        {
            "metric": "repetition_coverage",
            "label": "重复句覆盖",
            "direction": "lower",
            "baseline": 0.2,
            "current": 0.3,
            "delta": 0.1,
        }
    ]
    _add_eval_run(db, chapters=2, regressed=regressed)
    ev = preflight.build_report(db, proj, _two_text_gens())["checks"][4]
    assert ev["status"] == "warn"
    assert ev["count"] == 1
    assert ev["items"] == regressed
    assert "有 1 项指标回归" in ev["message"]


def test_preflight_is_readonly_across_calls():
    _, factory = _engine_and_factory()
    db = factory()
    proj = Project(id=1, title="只读项目", genre="都市", style="简洁", mode="quick")
    db.add(proj)
    db.add(
        Generation(
            project_id=1,
            segment_no=1,
            chapter_range="第1章",
            text="正文内容" * 30,
            quality_json=_quality(
                coherence={
                    "findings": [
                        {
                            "key": "chapter_prohibition@1",
                            "check": "chapter_prohibition",
                            "message": "必须处理",
                        }
                    ],
                    "acknowledged": [],
                }
            ),
            source="ai",
        )
    )
    db.commit()
    gens = exporting.load_generations(db, 1)
    before = [(g.id, g.segment_no, g.text, g.quality_json) for g in gens]
    first = preflight.build_report(db, proj, gens)
    second = preflight.build_report(db, proj, exporting.load_generations(db, 1))
    after = [
        (g.id, g.segment_no, g.text, g.quality_json)
        for g in exporting.load_generations(db, 1)
    ]
    assert before == after
    assert db.scalars(select(EvalRun)).all() == []
    assert first["status"] == second["status"] == "block"


# ======================================================================
# T02 · HTTP 契约
# ======================================================================


def _seed(factory, gens=None, **project_kwargs):
    project_kwargs.setdefault("title", "押一付三")
    project_kwargs.setdefault("genre", "都市")
    project_kwargs.setdefault("style", "知乎盐选")
    project_kwargs.setdefault("mode", "quick")
    with factory() as db:
        proj = Project(**project_kwargs)
        db.add(proj)
        db.flush()
        for row in gens or []:
            db.add(Generation(project_id=proj.id, **row))
        db.commit()
        return proj.id


def test_http_export_txt_compat_contract():
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {"segment_no": 1, "chapter_range": "第1章《押一付三》", "text": "一正文", "source": "ai"},
        {"segment_no": 2, "chapter_range": "第1章《押一付三》", "text": "续段", "source": "ai"},
    ])
    res = client.get(f"/api/projects/{pid}/export-txt")
    assert res.status_code == 200
    expected = (
        "《押一付三》\n类型：都市 · 风格：知乎盐选 · 构思方式：直接构思 · 共 2 段\n"
        + "—" * 24
        + "\n\n第1章《押一付三》\n\n一正文\n\n续段"
    )
    assert res.content.decode("utf-8") == expected
    cd = res.headers["content-disposition"]
    assert 'filename="novel.txt"' in cd
    assert "filename*=UTF-8''%E6%8A%BC%E4%B8%80%E4%BB%98%E4%B8%89.txt" in cd
    assert res.headers["content-type"].startswith("text/plain")


def test_http_export_error_semantics_404_and_400():
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[])
    missing = client.get("/api/projects/999/export-txt")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "这个项目不存在（可能已被删除）"
    empty = client.get(f"/api/projects/{pid}/export-txt")
    assert empty.status_code == 400
    assert empty.json()["detail"] == "尚无生成内容，无法导出"
    for fmt in ("txt", "md", "epub"):
        res = client.get(
            f"/api/projects/{pid}/export", params={"format": fmt, "force": "true"}
        )
        assert res.status_code == 400
        assert res.json()["detail"] == "尚无生成内容，无法导出"
    assert client.get("/api/projects/999/export").status_code == 404


def test_http_export_txt_false_bytes_equal_export_txt():
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {"segment_no": 1, "chapter_range": "第1章 A", "text": "甲", "source": "ai"},
        {"segment_no": 2, "chapter_range": "第2章 B", "text": "乙", "source": "ai"},
    ])
    legacy = client.get(f"/api/projects/{pid}/export-txt")
    new = client.get(
        f"/api/projects/{pid}/export", params={"format": "txt", "ai_label": "false"}
    )
    assert new.status_code == 200
    assert new.content == legacy.content
    assert new.headers["content-disposition"] == legacy.headers["content-disposition"]
    assert new.headers["x-export-format"] == "txt"
    assert new.headers["x-ai-label"] == "disabled"
    assert new.headers["x-preflight-status"] in {"ok", "warn", "block"}


@pytest.mark.parametrize(
    "params,detail",
    [
        ({"format": "pdf"}, "导出格式只接受 txt / md / epub"),
        ({"format": ""}, "导出格式只接受 txt / md / epub"),
        ({"ai_label": "maybe"}, "ai_label 只接受 true / false"),
        ({"force": "2"}, "force 只接受 true / false"),
    ],
)
def test_http_export_invalid_params_422(params, detail):
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {"segment_no": 1, "chapter_range": "第1章", "text": "正文", "source": "ai"}
    ])
    res = client.get(f"/api/projects/{pid}/export", params=params)
    assert res.status_code == 422
    assert res.json()["detail"] == detail
    assert res.headers["content-type"].startswith("application/json")
    assert "content-disposition" not in res.headers


def test_http_export_block_409_force_and_ack():
    client, factory = _client_and_factory()
    quality = json.dumps(
        {
            "coherence": {
                "findings": [
                    {
                        "key": "chapter_prohibition@1",
                        "check": "chapter_prohibition",
                        "message": "必须处理的问题",
                    }
                ],
                "acknowledged": [],
            }
        },
        ensure_ascii=False,
    )
    pid = _seed(factory, gens=[
        {
            "segment_no": 1,
            "chapter_range": "第1章",
            "text": "正文内容" * 20,
            "quality_json": quality,
            "source": "ai",
        }
    ])
    res = client.get(f"/api/projects/{pid}/export")
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert detail.startswith("发布前检查有阻断项，无法导出：")
    assert "必须处理的一致性问题" in detail
    forced = client.get(f"/api/projects/{pid}/export", params={"force": "true"})
    assert forced.status_code == 200
    assert forced.headers["x-preflight-status"] == "block"
    with factory() as db:
        gid = db.scalars(
            select(Generation).where(Generation.project_id == pid)
        ).one().id
    ack = client.post(
        f"/api/generations/{pid}/{gid}/coherence-ack",
        json={"key": "chapter_prohibition@1", "acknowledged": True},
    )
    assert ack.status_code == 200, ack.text
    after = client.get(f"/api/projects/{pid}/export")
    assert after.status_code == 200


@pytest.mark.parametrize(
    "fmt,ctype",
    [
        ("txt", "text/plain; charset=utf-8"),
        ("md", "text/markdown; charset=utf-8"),
        ("epub", "application/epub+zip"),
    ],
)
def test_http_export_formats_content_type_and_headers(fmt, ctype):
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {"segment_no": 1, "chapter_range": "第1章", "text": "字" * 4000, "source": "ai"}
    ])
    res = client.get(f"/api/projects/{pid}/export", params={"format": fmt})
    assert res.status_code == 200
    assert res.headers["content-type"] == ctype
    assert res.headers["x-export-format"] == fmt
    assert res.headers["x-ai-label"] == "applied"
    assert res.headers["x-preflight-status"] == "ok"
    cd = res.headers["content-disposition"]
    assert f'filename="novel.{fmt}"' in cd
    if fmt == "epub":
        assert res.content[:2] == b"PK"
    elif fmt == "md":
        assert "# 《押一付三》" in res.content.decode("utf-8")
    else:
        assert "共 1 段" in res.content.decode("utf-8")


def test_http_export_ai_label_states_for_user_source():
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {"segment_no": 1, "chapter_range": "第1章", "text": "字" * 4000, "source": "user"}
    ])
    res = client.get(f"/api/projects/{pid}/export", params={"format": "md"})
    assert res.status_code == 200
    assert res.headers["x-ai-label"] == "not_applicable"
    md = res.content.decode("utf-8")
    assert "AI 生成" not in md and "ai-novel-generator" not in md
    off = client.get(
        f"/api/projects/{pid}/export", params={"format": "epub", "ai_label": "false"}
    )
    assert off.status_code == 200
    assert off.headers["x-ai-label"] == "disabled"
    entries = _zip_entries(off.content)
    assert "OEBPS/notice.xhtml" not in entries
    assert "dc:description" not in entries["OEBPS/content.opf"].decode()


def test_http_export_chinese_title_epub_disposition():
    client, factory = _client_and_factory()
    pid = _seed(
        factory,
        title="中文书名",
        gens=[{"segment_no": 1, "chapter_range": "第1章", "text": "字" * 4000}],
    )
    res = client.get(f"/api/projects/{pid}/export", params={"format": "epub"})
    assert res.status_code == 200
    cd = res.headers["content-disposition"]
    assert 'filename="novel.epub"' in cd
    assert "filename*=UTF-8''%E4%B8%AD%E6%96%87%E4%B9%A6%E5%90%8D.epub" in cd


def test_http_preflight_404_and_ok_contract():
    client, factory = _client_and_factory()
    missing = client.get("/api/projects/999/preflight")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "这个项目不存在（可能已被删除）"
    pid = _seed(factory, gens=[
        {
            "segment_no": 1,
            "chapter_range": "第1章",
            "text": "正文内容",
            "quality_json": "{not json",
            "source": "ai",
        }
    ])
    res = client.get(f"/api/projects/{pid}/preflight")
    assert res.status_code == 200
    body = res.json()
    assert body["project_id"] == pid
    assert [c["id"] for c in body["checks"]] == [
        "body",
        "word_count",
        "coherence",
        "continuity",
        "eval_regression",
    ]
    assert body["status"] in {"ok", "warn", "block"}
    ignored = client.get(f"/api/projects/{pid}/preflight", params={"x": "1"})
    assert ignored.status_code == 200


def test_http_preflight_is_readonly_rows_unchanged():
    client, factory = _client_and_factory()
    pid = _seed(factory, gens=[
        {
            "segment_no": 1,
            "chapter_range": "第1章",
            "text": "正文内容",
            "quality_json": _quality(
                coherence={
                    "findings": [
                        {"key": "no_antecedent@1", "check": "no_antecedent", "severity": "review_required"}
                    ]
                }
            ),
            "source": "ai",
        }
    ])
    with factory() as db:
        _add_eval_run(db, project_id=pid, chapters=1, regressed=[])

    def snapshot():
        with factory() as db:
            gens = [
                (g.id, g.segment_no, g.text, g.quality_json)
                for g in db.scalars(select(Generation).order_by(Generation.id)).all()
            ]
            runs = [
                (r.id, r.regressed_json)
                for r in db.scalars(select(EvalRun).order_by(EvalRun.id)).all()
            ]
            return gens, runs

    before = snapshot()
    first = client.get(f"/api/projects/{pid}/preflight")
    second = client.get(f"/api/projects/{pid}/preflight")
    assert first.status_code == second.status_code == 200
    assert snapshot() == before
