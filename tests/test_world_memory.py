"""跨卷场记检索、写作提示和阅读回查。"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection import world_state as audit
from app.config import settings
from app.db import Base
from app.generation import engine, world_memory as memory
from app.models import Generation, Project
from app.routers.assistant_generation import _segment_out
from app.routers.generation import list_generations


OLD = "星轨仪交给林柯保管。"
NEW = "林柯把星轨仪转交给沈遥。"


def row(n, text, pid=1, segment=None):
    return Generation(project_id=pid, chapter_range=f"第{n}章", segment_no=segment or n, text=text)


@pytest.fixture
def book(monkeypatch):
    for key in ("world_state_enabled", "world_memory_enabled", "continuity_guard_enabled",
                "continuity_guard_prompt_enabled"):
        monkeypatch.setattr(settings, key, True)
    db_engine = create_engine("sqlite://")
    Base.metadata.create_all(db_engine)
    with Session(db_engine, expire_on_commit=False) as db:
        project = Project(id=1, title="铜齿", target_length=500000, mode="quick", reference_novel_ids=[])
        rows = {n: row(n, f"第{n}日，海面平静。") for n in range(1, 200)}
        rows[10].text = OLD
        db.add(project)
        db.add_all(rows.values())
        db.commit()
        record(rows, 10)
        db.commit()
        yield db, project, rows
    db_engine.dispose()


def record(rows, n, source=None, *, facts=None, conflicts=None, links=None):
    texts = {i: rows[i].text for i in range(max(1, n - audit.HISTORY), n + 1)}
    ch = source or n
    if facts is None:
        facts = [dict(subject="星轨仪", kind="location", source=dict(chapter=ch, start=0, quote=texts[ch]))]
    report = dict(status="reviewed", start=min(texts), end=n, version=audit.VERSION,
                  signature=audit.signature(texts), facts=facts, conflicts=conflicts or [], rejected=0)
    if links is not None:
        report["links"] = links
    assert audit.present(report, texts)["status"] == "reviewed"
    rows[n].quality_json = json.dumps({"repetition": {"verdict": "ok"}, "world_state": report})


def prompt(book, trace=None, query="修理星轨仪"):
    db, project, _ = book
    return memory.prompt(db, project, 200, 200, context=query, instruction=None, trace=trace)


def turn(rows, n, before, after, names=("林柯", "沈遥"), kind="relationship"):
    rows[n-1].text, rows[n].text = before, after
    link = dict(kind=kind, subjects=list(names), before=dict(chapter=n-1, start=0, quote=before),
                after=dict(chapter=n, start=0, quote=after))
    record(rows, n, facts=[], links=[link])


def test_relationship_pair_reaches_chapter_200_and_rewrite_with_expiring_trace(book):
    db, project, rows = book
    turn(rows, 40, "林柯追回欠款。", "沈遥把库房钥匙交给林柯。")
    turn(rows, 90, "林柯擅自变卖遗物。", "沈遥收回林柯的代理权。", ("沈遥", "林柯"))
    db.commit()
    query = "林柯找沈遥借钥匙"
    assert not prompt(book, query="林柯遇到陈雨")
    trace = {}
    prep = engine._prepare_generation(db, project, provider=object(), chapter_range="第200章", instruction=query)
    rewrite = engine._build_generation_prompts(db, project, before_segment=200, provider=object(),
                                                chapter_context=query, world_chapter=200,
                                                runtime_context_out=trace)[1]
    for text in (prep.user, rewrite):
        assert "【已发生的转折】" in text and rows[89].text in text and rows[90].text in text
        assert rows[40].text not in text
    assert prep.ctx["world_recall"] == trace["world_recall"]
    gen = row(200, "林柯叩门。")
    gen.quality_json = json.dumps(dict(world_recall=trace["world_recall"], repetition=dict(verdict="ok")), ensure_ascii=False)
    assert rows[89].text not in gen.quality_json
    db.add(gen)
    db.commit()
    refs = _segment_out(gen)["quality"]["world_recall"]
    assert [r["source_id"] for r in refs["items"]] == [rows[89].id, rows[90].id]
    rows[89].text = "林柯妥善保管了遗物。"
    db.commit()
    assert _segment_out(gen)["quality"]["world_recall"] == {"items": [], "expired": 2}
    assert not prompt(book, query=query)


def test_short_book_and_unreviewed_intervening_change(book):
    db, project, rows = book
    turn(rows, 2, "林柯追回欠款。", "沈遥把库房钥匙交给林柯。")
    db.commit()
    query = "林柯找沈遥借钥匙"
    def early(n):
        return memory.prompt(db, project, n, n, context=query, instruction=None, trace=None)
    assert not early(3) and rows[2].text in early(4)
    rows[100].text = "沈遥收走林柯的钥匙。"
    db.commit()
    assert not prompt(book, query=query)


def test_custody_supersedes_old_fact_and_yields_to_newer_location(book):
    db, _, rows = book
    turn(rows, 60, "林柯丢了星轨仪。", "沈遥在海底找到了星轨仪。", ("星轨仪",), "custody")
    db.commit()
    assert rows[60].text in prompt(book) and OLD not in prompt(book)
    rows[80].text = "星轨仪被锁在库房。"
    record(rows, 80)
    db.commit()
    assert rows[80].text in prompt(book) and rows[60].text not in prompt(book)


def test_chapter_200_prompts_and_rewrite(book):
    db, project, rows = book
    assert OLD in prompt(book)
    assert not prompt(book, query="晴天出海")
    rows[80].text = NEW
    record(rows, 80)
    db.commit()

    class Offline:
        def chat(self, *args, **kwargs):
            raise AssertionError("不得额外调用模型")

    prep = engine._prepare_generation(db, project, provider=Offline(), chapter_range="第200章",
                                      instruction="修理星轨仪")
    trace = {}
    rewrite = engine._build_generation_prompts(db, project, before_segment=200, provider=Offline(),
                                                chapter_context="修理星轨仪", world_chapter=200,
                                                runtime_context_out=trace)[1]
    for text in (prep.user, rewrite):
        assert "【早期场记】" in text and NEW in text
        assert OLD not in text.split("【早期场记】")[-1]
    assert prep.ctx["world_recall"] == trace["world_recall"]
    assert trace["world_recall"][0]["source_id"] == rows[80].id


def test_chronology_and_repeated_report(book):
    db, _, rows = book
    rows[15].text = NEW
    record(rows, 15)
    record(rows, 18, 10)
    db.commit()
    assert NEW in prompt(book) and OLD not in prompt(book)
    rows[195].text = "沈遥把星轨仪送回了库房。"
    record(rows, 195)
    db.commit()
    assert rows[195].text in prompt(book) and NEW not in prompt(book)
    rows[199].text = "星轨仪回到了修理铺。"
    record(rows, 199)
    db.commit()
    assert not prompt(book)  # 已由紧邻前章提示提供


def test_short_name_is_anchored_in_quote(book):
    db, _, rows = book
    quote = "叶清在事故中失去了右手的拇指和食指。"
    rows[10].text = quote
    record(rows, 10, facts=[dict(subject="叶清右手伤势", kind="spec",
                                 source=dict(chapter=10, start=0, quote=quote))])
    db.commit()
    assert quote in prompt(book, query="叶清填写登记表")
    assert not prompt(book, query="有人举起右手")


@pytest.mark.parametrize("change", ["window", "edit", "duplicate", "merged", "conflict"])
def test_invalid_transfer_does_not_resurrect_old_holder(book, change):
    db, _, rows = book
    rows[80].text = NEW
    record(rows, 80)
    if change == "window":
        rows[74].text += "变更"
    elif change == "edit":
        rows[80].text = "星轨仪改由陆远保管。"
        rows[80].quality_json = None
    elif change in ("duplicate", "merged"):
        rows[120].chapter_range = "第80章" if change == "duplicate" else "第79–81章"
    else:
        rows[81].text = "星轨仪还在林柯手里。"
        record(rows, 81, facts=[], conflicts=[dict(
            subject="星轨仪", kind="location", reason="交接有疑问",
            before=dict(chapter=80, start=0, quote=NEW),
            after=dict(chapter=81, start=0, quote=rows[81].text))])
    db.commit()
    assert not prompt(book)


def test_public_trace_and_changed_window(book):
    db, _, rows = book
    record(rows, 13, 10)
    db.commit()
    trace = {"repetition": {"verdict": "ok"}}
    assert OLD in prompt(book, trace)
    gen = row(200, "修好后，师傅擦净了镜片。")
    gen.quality_json = json.dumps(trace, ensure_ascii=False)
    assert OLD not in gen.quality_json
    db.add(gen)
    db.commit()

    def check(expected):
        assert _segment_out(gen)["quality"]["world_recall"] == expected
        assert list_generations(1, 1, db)[-1]["quality"]["world_recall"] == expected

    check(dict(items=[dict(kind="location", source_id=rows[10].id,
                           source=dict(chapter=10, start=0, quote=OLD))], expired=0))
    rows[11].text += "改稿"
    db.commit()
    check(dict(items=[], expired=1))
    db.expunge(gen)
    assert memory.public_refs(gen, trace["world_recall"]) == dict(items=[], expired=1)


def test_isolation_opt_out_and_recent_context(book, monkeypatch):
    db, _, rows = book
    for key in ("world_state_enabled", "world_memory_enabled", "continuity_guard_enabled",
                "continuity_guard_prompt_enabled"):
        with monkeypatch.context() as patch:
            patch.setattr(settings, key, False)
            assert not prompt(book)
    other = row(1, "另一本书的星轨仪。", pid=2)
    record({1: other}, 1)
    db.add(other)
    rows[199].text = "他打听起星轨仪。"
    record(rows, 199, facts=[])
    rows[170].text = "未来段的星轨仪。"
    rows[170].segment_no = 201
    record(rows, 170)
    db.commit()
    assert OLD in prompt(book, query="")
    assert "另一本书" not in prompt(book) and "未来段" not in prompt(book)
    assert not memory.recall(db, 1, 10, 200, "星轨仪")
    # 若未来段位于第 199 章的校验窗口中，则末章场记也应作废。
    rows[190].segment_no = 202
    db.commit()
    assert not prompt(book, query="")


@pytest.mark.parametrize("size,expected", [(10, 8), (140, 5)])
def test_quote_limit_dedup_and_subject_is_data(book, size, expected):
    db, _, rows = book
    names = [f"手表{ch}" for ch in "甲乙丙丁戊己庚辛壬癸"]
    quotes = [name + "铜" * (size - len(name)) for name in names]
    rows[55].text = "".join(quotes)
    facts = [dict(kind="spec", subject=name + "模型自拟标签",
                  source=dict(chapter=55, start=i*size, quote=quotes[i])) for i, name in enumerate(names)]
    record(rows, 55, facts=facts + [{**facts[-1], "kind": "quantity"}])
    db.commit()
    result = prompt(book, query=" ".join(names))
    assert "模型自拟标签" not in result
    refs = json.loads(result.splitlines()[-1])
    assert len(set(q for _, q in refs)) == len(refs) == expected
    assert sum(len(q) for _, q in refs) <= 800


def test_numbered_items_do_not_share_state(book):
    db, _, rows = book
    for n in (10, 11, 100):
        name = f"古钟{n}"
        rows[n].text = f"他把{name}收进柜子。"
        record(rows, n, facts=[dict(subject=name, kind="location",
                                    source=dict(chapter=n, start=0, quote=rows[n].text))])
    db.commit()
    for n in (10, 11, 100):
        result = prompt(book, query=f"修理古钟{n}")
        assert json.loads(result.splitlines()[-1]) == [[n, rows[n].text]]


def test_handover_mislabeled_as_spec_and_two_sentence_detail(book):
    db, _, rows = book
    a, b = "渡牌有九个缺口。", "第六个嵌着绿松石。"
    rows[1].text = a + b
    record(rows, 1, facts=[
        dict(subject="渡牌", kind="spec", source=dict(chapter=1, start=0, quote=a)),
        dict(subject="渡牌绿松石", kind="spec", source=dict(chapter=1, start=len(a), quote=b)),
    ])
    rows[5].text = "陆遥把渡牌交给苏琴保管。"
    record(rows, 5, facts=[dict(subject="渡牌", kind="spec",
                                source=dict(chapter=5, start=0, quote=rows[5].text))])
    db.commit()
    assert json.loads(prompt(book, query="渡牌").splitlines()[-1]) == [[1, a], [1, b], [5, rows[5].text]]
    rows[80].text = "苏琴把渡牌转交给方陶。"
    record(rows, 80, facts=[dict(subject="渡牌", kind="location",
                                 source=dict(chapter=80, start=0, quote=rows[80].text))])
    db.commit()
    assert json.loads(prompt(book, query="渡牌").splitlines()[-1]) == [[1, a], [1, b], [80, rows[80].text]]
