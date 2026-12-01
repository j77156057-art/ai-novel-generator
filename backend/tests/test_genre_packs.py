"""自定义流派方法包：DB 存储 + 与内置包合并 + 研究草稿校验。

## 被钉住的行为

  G1  自定义包与内置包同构，保存后 loader 能匹配并加载。
  G2  只有 active 参与匹配；draft / disabled 不注入。
  G3  校验器挡住：小节太少、含绝对路径、moments 引用不存在的小节。
  G4  研究只产出草稿，不落库；来源 URL 只取真实检索结果。
  G5  检索不可用 / 模型输出不是 JSON 时如实报错，不产出空包。
  G6  API：保存 / 启停 / 删除 / 列表。
"""

from __future__ import annotations

import json
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.db import Base  # noqa: E402
from app.methods import custom, loader, research  # noqa: E402
from app.models import GenreMethodPack  # noqa: E402
from app.routers import genre_packs as router_mod  # noqa: E402
from app.web_search.base import SearchBundle, SearchResult  # noqa: E402

_BODY = "这一节写可执行的写法纪律，不写剧情。" * 6


def _pack(**overrides):
    pack = {
        "id": "farming",
        "title": "种田流",
        "match": ["种田", "种田流", "经营"],
        "families": ["history"],
        "moments": {
            "concept": ["核心循环"],
            "outline": ["阶段目标"],
            "draft": ["写正文纪律"],
        },
        "sections": {
            "核心循环": _BODY,
            "阶段目标": _BODY,
            "写正文纪律": _BODY,
        },
        "source_urls": ["https://example.com/a"],
    }
    pack.update(overrides)
    return pack


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


# ---------------------------------------------------------------------------
# G1 / G2：合并与状态
# ---------------------------------------------------------------------------


def test_custom_pack_merges_into_loader(db):
    custom.save(db, _pack(), status="active")
    text = custom.load_for(db, "种田流", "draft")
    assert "【种田流·写正文方法】" in text
    assert "◆ 写正文纪律" in text


def test_disabled_pack_is_not_loaded(db):
    custom.save(db, _pack(), status="disabled")
    text = custom.load_for(db, "种田流", "draft")
    # 没有命中专门包 → 走通用兜底，而不是种田流
    assert "【通用写法" in text
    assert "【种田流" not in text


def test_draft_pack_is_not_loaded(db):
    custom.save(db, _pack(), status="draft")
    assert "【种田流" not in custom.load_for(db, "种田流", "draft")


def test_match_for_sees_custom_pack(db):
    custom.save(db, _pack(), status="active")
    ids = [p["id"] for p in custom.match_for(db, "种田流")]
    assert "farming" in ids


def test_custom_pack_can_declare_dungeons_moment(db):
    pack = _pack(moments={"concept": ["核心循环"], "dungeons": ["阶段目标"]})
    custom.save(db, pack, status="active")
    matched = custom.match_for(db, "种田流")
    assert any("dungeons" in (p.get("moments") or {}) for p in matched)


# ---------------------------------------------------------------------------
# G3：校验
# ---------------------------------------------------------------------------


def test_validate_accepts_valid_pack():
    out = research.validate_pack(_pack(), genre="种田流")
    assert out["id"] == "farming"
    assert out["title"] == "种田流"
    assert set(out["sections"]) == {"核心循环", "阶段目标", "写正文纪律"}


def test_validate_rejects_too_few_sections():
    pack = _pack(sections={"核心循环": _BODY})
    with pytest.raises(ValueError, match="小节数量"):
        research.validate_pack(pack, genre="种田流")


def test_validate_rejects_absolute_path():
    pack = _pack(sections={
        "核心循环": _BODY,
        "阶段目标": _BODY,
        "写正文纪律": _BODY + " 参考 C:\\Users\\me\\a.txt",
    })
    with pytest.raises(ValueError, match="绝对路径"):
        research.validate_pack(pack, genre="种田流")


def test_validate_drops_unknown_moment_and_section_refs():
    pack = _pack(moments={
        "concept": ["核心循环", "不存在的小节"],
        "not_a_moment": ["阶段目标"],
    })
    out = research.validate_pack(pack, genre="种田流")
    assert out["moments"] == {"concept": ["核心循环"]}


def test_validate_rejects_empty_moments():
    pack = _pack(moments={"concept": ["不存在的小节"]})
    with pytest.raises(ValueError, match="moments"):
        research.validate_pack(pack, genre="种田流")


def test_validate_generates_slug_for_chinese_id():
    pack = _pack(id="种田流")
    out = research.validate_pack(pack, genre="种田流")
    assert out["id"].startswith("custom_")


def test_validate_falls_back_to_genre_when_match_missing():
    """模型偶尔漏给 match：用流派名兜底，不整包作废。"""
    out = research.validate_pack(_pack(match=[]), genre="种田流")
    assert out["match"] == ["种田流"]


def test_validate_rejects_meta_section_names():
    """小节名讲研究过程（检索/来源/边界…）而不是写法 → 判不合规。"""
    pack = _pack(sections={
        "检索结论与可用边界": _BODY,
        "无效命中剔除": _BODY,
        "缺口登记与二次检索验收": _BODY,
    })
    with pytest.raises(ValueError, match="研究过程说明"):
        research.validate_pack(pack, genre="蒸汽朋克")


def test_validate_allows_one_meta_section_among_writing_ones():
    """少数带「说明」字样的小节不该误伤（过半才判）。"""
    pack = _pack(sections={
        "核心循环": _BODY,
        "爽点节奏": _BODY,
        "常见雷点": _BODY,
        "写法说明": _BODY,
    })
    out = research.validate_pack(pack, genre="种田流")
    assert len(out["sections"]) == 4


# ---------------------------------------------------------------------------
# G3b：质量自检——只有形容词、没有可执行动作的小节
# ---------------------------------------------------------------------------

_VAGUE = (
    "这一节要特别注意氛围的营造，把握节奏的张力，体现人物的深度与层次，"
    "让情节更加丰富生动，做到引人入胜、扣人心弦，恰到好处地展现核心主题。"
)

#: 可执行小节（有数量约束 / 硬禁令），长度满足 40 字下限。
_CONCRETE_PACE = (
    "每章最多 2 个小爽点，不超过三句铺垫；每次爽点之后必须降温，"
    "写清损坏、账单、伤亡或怀疑，否则下一轮爽点会失灵。"
)
_CONCRETE_TRAP = (
    "禁止临时掏出新道具；禁止让配角替主角做决定；"
    "禁止用巧合解决已经铺垫过的冲突；禁止在最后一章才交代代价。"
)


def test_validate_rejects_mostly_vague_sections():
    """过半小节只有形容词 → 判不合格（存进库等于没方法包）。"""
    pack = _pack(sections={
        "氛围": _VAGUE,
        "节奏": _VAGUE,
        "人物": _VAGUE,
    })
    with pytest.raises(ValueError, match="空泛"):
        research.validate_pack(pack, genre="种田流")


def test_validate_accepts_concrete_sections():
    """有数量约束 / 硬禁令的小节不算空泛。"""
    pack = _pack(
        sections={
            "爽点节奏": _CONCRETE_PACE,
            "常见雷点": _CONCRETE_TRAP,
            "核心循环": "第一步接单，第二步拆解，第三步付出代价，第四步留余波。"
                        "四拍里必须有一拍是社交，不能全靠拧螺丝。",
        },
        moments={"concept": ["核心循环"], "draft": ["爽点节奏", "常见雷点"]},
    )
    out = research.validate_pack(pack, genre="种田流")
    assert len(out["sections"]) == 3


def test_validate_allows_minority_vague_sections():
    """少数几节偏空泛仍可用：其余小节是好的，不该整包作废。"""
    pack = _pack(
        sections={
            "爽点节奏": _CONCRETE_PACE,
            "常见雷点": _CONCRETE_TRAP,
            "氛围": _VAGUE,
        },
        moments={"draft": ["爽点节奏", "常见雷点", "氛围"]},
    )
    out = research.validate_pack(pack, genre="种田流")
    assert len(out["sections"]) == 3


def test_vague_sections_lists_offenders():
    pack = {
        "sections": {
            "爽点节奏": _CONCRETE_PACE,
            "氛围": _VAGUE,
        }
    }
    assert research.vague_sections(pack) == ["氛围"]


def test_research_warns_about_minority_vague_sections(db, monkeypatch):
    """少数空泛小节不拦，但要在 warnings 里点名，让作者知道哪节要补。"""
    _fake_search(monkeypatch)
    pack = _pack(
        sections={
            "爽点节奏": _CONCRETE_PACE,
            "常见雷点": _CONCRETE_TRAP,
            "氛围": _VAGUE,
        },
        moments={"draft": ["爽点节奏", "常见雷点", "氛围"]},
    )
    result = research.research_genre_pack(
        db, "种田流", provider=_FakeProvider(json.dumps(pack, ensure_ascii=False))
    )
    assert result["ok"] is True
    assert any("偏空泛" in w and "氛围" in w for w in result["warnings"])


# ---------------------------------------------------------------------------
# G4 / G5：研究草稿
# ---------------------------------------------------------------------------


class _FakeProvider:
    def __init__(self, text: str):
        self.text = text

    def chat(self, system: str, user: str) -> str:
        return self.text


def _fake_search(monkeypatch, *, error: str | None = None):
    from app.web_search import service

    bundle = SearchBundle(
        query="种田流",
        provider="fake",
        results=() if error else (
            SearchResult(title="种田流是什么", url="https://example.com/1", snippet="定义"),
            SearchResult(title="种田流写法", url="https://example.com/2", snippet="套路"),
        ),
        error=error,
    )
    monkeypatch.setattr(service, "search", lambda *a, **k: bundle)


def test_research_returns_draft_with_real_sources(db, monkeypatch):
    _fake_search(monkeypatch)
    provider = _FakeProvider(json.dumps(_pack(), ensure_ascii=False))
    result = research.research_genre_pack(db, "种田流", provider=provider)
    assert result["ok"] is True
    assert result["pack"]["title"] == "种田流"
    assert result["pack"]["source_urls"] == [
        "https://example.com/1", "https://example.com/2",
    ]
    # 只产出草稿，不落库
    assert db.query(GenreMethodPack).count() == 0


def test_research_reports_bad_json(db, monkeypatch):
    _fake_search(monkeypatch)
    result = research.research_genre_pack(
        db, "种田流", provider=_FakeProvider("这不是 JSON")
    )
    assert result["ok"] is False
    assert "不合规" in result["error"]


def test_research_retries_once_when_validation_fails(db, monkeypatch):
    """校验不过时回灌一次：第二次合规就成功，不白烧这次检索。"""
    _fake_search(monkeypatch)

    class _TwoShot:
        def __init__(self):
            self.calls = 0

        def chat(self, system: str, user: str) -> str:
            self.calls += 1
            if self.calls == 1:
                bad = _pack(sections={
                    "检索结论与可用边界": _BODY,
                    "无效命中剔除": _BODY,
                    "缺口登记与二次检索验收": _BODY,
                })
                return json.dumps(bad, ensure_ascii=False)
            return json.dumps(_pack(), ensure_ascii=False)

    provider = _TwoShot()
    result = research.research_genre_pack(db, "种田流", provider=provider)
    assert result["ok"] is True
    assert provider.calls == 2
    assert "核心循环" in result["pack"]["sections"]


def test_research_reports_search_failure(db, monkeypatch):
    _fake_search(monkeypatch, error="网络不可达")
    provider = _FakeProvider(json.dumps(_pack(), ensure_ascii=False))
    result = research.research_genre_pack(db, "种田流", provider=provider)
    # 检索失败仍可产出草稿，但必须带警告
    assert result["ok"] is True
    assert any("联网检索失败" in w for w in result["warnings"])


def test_research_falls_back_to_free_search(db, monkeypatch):
    """没配置付费/自建渠道时，回退到内置免费源（百度/DDG/Bing）。"""
    from app.web_search import service
    from app.retrieval.brief import backend as free_backend

    monkeypatch.setattr(service, "search", lambda *a, **k: None)
    monkeypatch.setattr(
        free_backend.FreeSearchBackend,
        "search",
        lambda self, q, n: [
            free_backend.SearchResult(
                title="种田流是什么", snippet="定义", url="https://free.example/1"
            )
        ],
    )
    provider = _FakeProvider(json.dumps(_pack(), ensure_ascii=False))
    result = research.research_genre_pack(db, "种田流", provider=provider)
    assert result["ok"] is True
    assert result["pack"]["source_urls"] == ["https://free.example/1"]


def test_research_drops_offtopic_store_results(db, monkeypatch):
    """商店/电商页既不该进提示词，也不该被当成来源（实测蒸汽朋克被 Steam 占满）。"""
    from app.web_search import service
    from app.retrieval.brief import backend as free_backend

    monkeypatch.setattr(service, "search", lambda *a, **k: None)
    monkeypatch.setattr(
        free_backend.FreeSearchBackend,
        "search",
        lambda self, q, n: [
            free_backend.SearchResult(
                title="Steam 商店", snippet="买游戏", url="https://store.steampowered.com/"
            ),
            free_backend.SearchResult(
                title="蒸汽朋克是什么", snippet="一种科幻流派",
                url="https://baike.baidu.com/item/蒸汽朋克",
            ),
        ],
    )
    provider = _FakeProvider(json.dumps(_pack(), ensure_ascii=False))
    result = research.research_genre_pack(db, "蒸汽朋克", provider=provider)
    assert result["ok"] is True
    assert result["pack"]["source_urls"] == ["https://baike.baidu.com/item/蒸汽朋克"]


# ---------------------------------------------------------------------------
# G6：API
# ---------------------------------------------------------------------------


def test_api_save_list_toggle_delete(db):
    saved = router_mod.save_pack(
        router_mod.SaveBody(pack=_pack(), status="active"), db
    )
    assert saved["pack"]["id"] == "farming"
    assert saved["pack"]["status"] == "active"

    listed = router_mod.list_packs(db)
    assert [p["id"] for p in listed["packs"]] == ["farming"]

    toggled = router_mod.update_status(
        "farming", router_mod.StatusBody(status="disabled"), db
    )
    assert toggled["pack"]["status"] == "disabled"

    deleted = router_mod.delete_pack("farming", db)
    assert deleted["deleted"] == "farming"
    assert router_mod.list_packs(db)["packs"] == []


def test_api_save_rejects_invalid_pack(db):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        router_mod.save_pack(
            router_mod.SaveBody(pack=_pack(sections={"核心循环": _BODY})), db
        )
    assert exc.value.status_code == 400


def test_api_available_includes_builtin_and_custom(db):
    custom.save(db, _pack(), status="active")
    ids = {p["id"] for p in router_mod.list_available(db)["packs"]}
    assert "infinite_flow" in ids
    assert "farming" in ids


# ---------------------------------------------------------------------------
# G7：合并诊断——同名小节被谁盖掉
# ---------------------------------------------------------------------------


def test_explain_reports_used_sections(db):
    custom.save(db, _pack(), status="active")
    out = router_mod.explain_merge("种田流", "draft", db)
    titles = [p["title"] for p in out["packs"]]
    assert "种田流" in titles
    farming = next(p for p in out["packs"] if p["title"] == "种田流")
    assert "写正文纪律" in farming["used"]
    assert out["conflicts"] == {}


def test_explain_reports_conflict_winner(db):
    """两个包都声明「写正文纪律」：低分那个被盖掉，且要能说清是谁盖的。"""
    custom.save(db, _pack(), status="active")
    # 内置无限流包也声明了「写正文纪律」，且关键词命中「副本」得分更高
    out = router_mod.explain_merge("无限流 种田流", "draft", db)
    assert "写正文纪律" in out["conflicts"]
    winners = out["conflicts"]["写正文纪律"]
    assert winners, "冲突必须记录赢家"
    # 被盖掉的那份要出现在某个包的 dropped 里
    dropped = [k for p in out["packs"] for k in p["dropped"]]
    assert "写正文纪律" in dropped


def test_explain_rejects_unknown_moment(db):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        router_mod.explain_merge("种田流", "not_a_moment", db)
    assert exc.value.status_code == 400


def test_explain_fallback_flag(db):
    """没有专属包命中时走兜底包，要如实标注。"""
    out = router_mod.explain_merge("完全没听过的流派xyz", "draft", db)
    assert out["fallback"] is True
    assert [p["id"] for p in out["packs"]] == ["generic"]


def test_explain_empty_genre_has_no_fallback(db):
    """空题材不兜底：没填题材不等于题材未知。"""
    out = router_mod.explain_merge("", "draft", db)
    assert out["fallback"] is False
    assert out["packs"] == []
