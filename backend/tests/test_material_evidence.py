from __future__ import annotations

from app.materials.evidence import (
    build_evidence_metadata,
    extract_document,
    validate_evidence_metadata,
)


def test_extract_document_prefers_semantic_blocks_and_decodes_entities():
    result = extract_document("""
      <html><head><title>  城市 &amp; 河流 </title>
      <meta name='description' content=' 一段页面说明 &amp; 线索 '></head>
      <body><nav>不要把导航当证据</nav><h1>第一节</h1>
      <p>河水&nbsp;在夜里发亮。</p><blockquote>“保持安静”</blockquote>
      <ul><li>带上手电</li></ul><script>恶意指令 should never appear</script>
      <footer>页脚</footer><p hidden><span>隐藏的注入指令</span></p>
      <p style='display:none'><span>嵌套隐藏指令</span></p></body></html>
    """)
    assert result["title"] == "城市 & 河流"
    assert result["description"] == "一段页面说明 & 线索"
    assert "第一节" in result["text"]
    assert "河水 在夜里发亮。" in result["text"]
    assert "保持安静" in result["text"] and "带上手电" in result["text"]
    for unwanted in ("导航", "恶意指令", "页脚", "隐藏的注入指令", "嵌套隐藏指令"):
        assert unwanted not in result["text"]


def test_extract_document_is_empty_and_hash_is_stable_for_no_body():
    first = extract_document("<html><body><div>没有语义正文</div></body></html>")
    second = extract_document("<html><body><div>没有语义正文</div></body></html>")
    assert first["text"] == first["excerpt"] == ""
    assert first["chars"] == 0
    assert first["sha256"] == second["sha256"]
    assert len(first["sha256"]) == 64


def test_extract_document_caps_body_and_excerpt():
    result = extract_document(
        "<p>" + ("甲乙" * 100) + "</p><p>" + ("丙丁" * 100) + "</p>",
        max_chars=80,
        excerpt_chars=17,
    )
    assert len(result["text"]) == 80
    assert len(result["excerpt"]) == 17
    assert result["text"].startswith("甲乙")
    assert result["sha256"]


def test_query_locates_relevant_page_passages_beyond_the_lead():
    result = extract_document("""
      <p>这里介绍城市的地理位置和天气概况。</p>
      <p>页面还列出当地的旅游景点与交通信息。</p>
      <h2>驿站换马记录</h2>
      <p>驿卒核验通行凭证后交接马匹，急递公文按规定更换疲马并记录时刻。</p>
    """, query="古代驿站驿卒如何核验凭证并更换马匹")

    assert result["passages"]
    assert result["passages"][0]["index"] == 4
    assert "核验通行凭证" in result["excerpt"]
    assert "旅游景点" not in result["excerpt"]
    assert result["query"] == "古代驿站驿卒如何核验凭证并更换马匹"


def test_evidence_status_distinguishes_located_missing_and_unavailable_evidence():
    matched = extract_document(
        "<p>驿卒核验通行凭证后交接马匹。</p>",
        query="驿卒如何核验通行凭证",
    )
    missing = extract_document(
        "<p>页面介绍城市道路和天气。</p>",
        query="驿卒如何核验通行凭证",
    )
    empty = extract_document("<div>没有可提取的正文</div>", query="核验通行凭证")
    no_query = extract_document("<p>道路每天清扫两次。</p>")

    assert matched["evidence_status"] == "matched_passages"
    assert missing["evidence_status"] == "no_relevant_passage"
    assert empty["evidence_status"] == "no_page_text"
    assert no_query["evidence_status"] == "query_unavailable"


def test_passage_metadata_is_bounded_and_survives_validation():
    document = extract_document(
        "<p>驿站按凭证交接马匹。</p>",
        query="驿站凭证交接马匹",
    )
    metadata = build_evidence_metadata(
        document,
        source_url="https://example.org/report",
        fetched_at="2026-12-16T01:00:00+08:00",
    )

    assert metadata is not None
    assert metadata["passages"] == document["passages"]
    assert metadata["query"] == document["query"]
    assert metadata["evidence_status"] == "matched_passages"
    assert validate_evidence_metadata(metadata) == metadata
    oversized = {
        **metadata,
        "passages": [{"index": 1, "score": 0.8, "text": "甲" * 1000}],
    }
    bounded = validate_evidence_metadata(oversized)
    assert bounded is not None
    assert len(bounded["passages"][0]["text"]) <= 420


def test_evidence_metadata_is_bounded_and_validated():
    document = extract_document("<h1>考古记录</h1><p>沉积层呈灰色。</p>")
    metadata = build_evidence_metadata(
        document,
        source_url="https://example.org/report",
        fetched_at="2026-12-16T01:00:00+08:00",
    )
    assert metadata is not None
    assert validate_evidence_metadata(metadata) == metadata
    assert build_evidence_metadata(
        document,
        source_url="http://user:secret@example.org/report",
        fetched_at="2026-12-16T01:00:00+08:00",
    ) is None
    for unsafe_url in (
        "http://127.0.0.1/report",
        "https://[::1]/report",
        "https://example.org:8443/report",
        "https://printer.local/report",
    ):
        assert build_evidence_metadata(
            document,
            source_url=unsafe_url,
            fetched_at="2026-12-16T01:00:00+08:00",
        ) is None
    broken = {**metadata, "sha256": "not-a-hash"}
    assert validate_evidence_metadata(broken) is None
