from types import SimpleNamespace

from app.web_search import service
from app.web_search.base import SearchBundle, SearchResult


def test_writer_research_disabled_without_flag(monkeypatch):
    monkeypatch.setattr(service, "load_config", lambda db: SimpleNamespace(writer_enabled=False))
    result = service.writer_research(None, query="历史建筑资料")
    assert result["status"] == "disabled"
    assert result["sources"] == []


def test_writer_research_returns_readonly_sources(monkeypatch):
    monkeypatch.setattr(service, "load_config", lambda db: SimpleNamespace(writer_enabled=True))
    bundle = SearchBundle(
        query="历史建筑资料", provider="fake",
        results=(SearchResult("来源", "https://example.com", "摘要"),),
        fetched_at="2026-12-17T00:00:00+00:00",
    )
    monkeypatch.setattr(service, "search", lambda *args, **kwargs: bundle)
    result = service.writer_research(None, query="历史建筑资料")
    assert result["status"] == "ok"
    assert result["sources"][0]["url"] == "https://example.com"
    assert "只读数据" in result["notes_block"]
