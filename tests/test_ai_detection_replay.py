"""等长语料回放，使用合成文本，不依赖任何本地小说。"""
import json
import sqlite3
import sys
import zipfile

import pytest

from app.ai_detection.calibration import build_baseline, robust_z
from app.ai_detection.engine import detect
from app.ai_detection.features import extract
from app.ai_detection.replay import replay, _windows
from tools import build_ai_detection_corpus as cli


def test_duplicates_and_custom_aliases():
    sources = [
        {"id": 1, "title": "书甲.TXT", "text": "库" * 10},
        {"id": "download:书甲", "title": "书甲", "text": "原文"},
        {"id": 2, "title": "另名", "text": "副本"},
        {"id": 3, "title": "书乙", "text": "  "},
    ]
    books, excluded = cli.prepare(sources, {"书甲"}, {"aliases": {"另名": "书甲"}})
    assert len(books) == 1
    assert books[0]["reference"] and books[0]["text"] == "原文"
    assert {d["excluded"] for d in excluded} == {1, 2}


def test_favorites_and_series_partition():
    titles = ["云边有个小卖部", "青梅暗恋我十年，还好我重生了", "你凭什么认为我会一直喜欢你呢",
              "龙族Ⅰ·火之晨曦", "白日梦我", "没钱上大学的我只能去屠龙了"]
    books, _ = cli.prepare([{"id": i, "title": t + ".txt", "text": "书"} for i, t in enumerate(titles)],
                           cli.FAVORITES | cli.DRAGON, {})
    assert [b["reference_group"] for b in books] == ["favorites"] * 3 + ["dragon"] + ["unassigned"] * 2
    assert [b["title"] for b in books if b["series_holdout"]] == titles[3:4]


def test_replay_excludes_work_series_and_controls():
    books = [{"title": str(i), "genre": "甲" if i < 4 else "乙", "text": "某个原文片段。" * 2200,
              "control": i == 4, "series_holdout": i > 4} for i in range(7)]
    report = replay(books, [("甲", "短"), ("乙", "另一段生成文字。" * 300)])
    assert report["pool_size"] == 4
    assert report["fiction"]["windows"] == 72
    assert report["books"][0]["same_genre"]["reference_books"] == 3
    assert report["books"][0]["pooled"]["reference_books"] == 3
    assert report["books"][-1]["pooled"]["reference_books"] == 4
    assert report["books"][-1]["same_genre"] is None
    assert report["generated"]["too_short"] == 1
    assert report["generated"]["pooled"]["windows"] == 1
    assert "原文片段" not in json.dumps(report, ensure_ascii=False)
    assert "生成文字" not in json.dumps(report, ensure_ascii=False)
    with pytest.raises(ValueError):
        replay(books[:3], [])


def test_equal_length_nonoverlap():
    assert list(_windows("a" * 999)) == []
    assert list(_windows("a" * 1000 + "b" * 1000)) == ["a" * 1000, "b" * 1000]
    assert len(list(_windows("a" * 80000))) == 12


def test_sparse_and_missing_baselines():
    p = build_baseline([{"a": 0}, {"a": 0}, {"a": 0, "b": 10}])
    assert robust_z(100, p, "b") == 0
    assert robust_z(1, p, "a") == 0
    assert robust_z(300, p, "absent") == 0
    assert extract("复杂" + "字" * 998)["modifier_per_k"] == 1


def test_rhythm_requires_repeated_short_bursts_outside_quotes():
    long = "天亮之前她一直没有把那封沾了水的信从怀里取出来，谁也猜不到原因。"
    short = "门开了。他停步。她低头。"
    profile = build_baseline([extract(long * i) for i in range(12, 19)])
    def flagged(text):
        result = detect(text, baseline=profile)
        assert result["reference_sample_count"] == 7
        return [f for f in result["findings"] if f["id"] == "fragmented_rhythm"]
    assert flagged((short + long) * 5)[0]["evidence"]
    assert not flagged(short * 10)
    assert not flagged(("“快走！”\n「不行！」\n" + long) * 20)
    assert not flagged(short)
    assert extract("“谁？”\n“我。”")["sentences"] == 2


def test_cli_reads_txt_zip_and_db_without_exporting_prose(tmp_path, monkeypatch):
    db = tmp_path / "fixture.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table raw_novels(id,title,genre);
        create table novel_chunks(novel_id,chapter_no,idx,text);
        insert into raw_novels values (1,'书名.txt','丙');
        insert into novel_chunks values (1,1,1,'短文');
    """)
    con.close()
    before = db.read_bytes()
    text = "兴许我们明天还能看见它。" * 5000
    (tmp_path / "书名.txt").write_bytes(text.encode("gb18030"))
    archive = tmp_path / "novels.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("卷/中文名.txt", text.encode("utf-8"))
    out = tmp_path / "reports"
    monkeypatch.setattr(sys, "argv", ["scan", "--db", str(db), "--source-dir", str(tmp_path),
        "--archive", str(archive), "--output", str(out), "--reference-title", "书名"])
    assert cli.main() == 0
    raw = (out / "corpus-report.json").read_text(encoding="utf-8")
    report = json.loads(raw)
    assert {b["title"] for b in report["books"]} == {"书名", "中文名"}
    assert report["reference_selection"] == ["书名"]
    assert report["source"]["duplicates"] == [{"title": "书名", "excluded": 1}]
    assert "兴许" not in raw and str(tmp_path) not in raw
    assert db.read_bytes() == before
