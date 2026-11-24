"""手工置顶词：立即生效，并在重建专名表后自动合并回来。"""
from __future__ import annotations

from app.style import entity_judge, entity_store


def test_merge_pinned_appends_and_dedupes():
    table = {"characters": ["宋书航"], "places": [], "factions": [], "items": []}
    entity_store.merge_pinned(
        table, {"characters": ["宋书航", "常远子"], "places": ["食渊阁"]}
    )
    assert table["characters"] == ["宋书航", "常远子"]
    assert table["places"] == ["食渊阁"]


def test_pin_entities_writes_table(monkeypatch):
    saved = {}

    def _load(_nid):
        return {"characters": [], "places": [], "factions": [], "items": []}

    def _save(_nid, table):
        saved.update(table)

    monkeypatch.setattr(entity_store, "load_table", _load)
    monkeypatch.setattr(entity_store, "save_table", _save)
    entity_store.pin_entities(7, "places", ["食渊阁"])
    assert saved["pinned"] == {"places": ["食渊阁"]}
    assert saved["places"] == ["食渊阁"]


def test_pinned_survives_rebuild(monkeypatch):
    """语料变了要重建表，置顶词必须被合并回去（LLM 看不到它们）。"""
    saved = {}
    monkeypatch.setattr(entity_store, "_read_corpus", lambda _db, _nid: ("正文", 3, 2))
    monkeypatch.setattr(
        entity_store, "load_table",
        lambda _nid: {"pinned": {"places": ["食渊阁"]},
                      "source_chunks": 1, "source_chars": 1},
    )
    monkeypatch.setattr(
        entity_judge, "build_entity_table",
        lambda *a, **k: {"characters": ["宋书航"], "places": [],
                         "factions": [], "items": []},
    )
    monkeypatch.setattr(entity_store, "save_table",
                        lambda _nid, table: saved.update(table))

    table = entity_store.ensure_table(None, 7, provider=object())
    assert "食渊阁" in table["places"]
    assert saved["pinned"] == {"places": ["食渊阁"]}
    assert saved.get("judge_failed") is not True
