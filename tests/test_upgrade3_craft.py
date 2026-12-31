# -*- coding: utf-8 -*-
"""upgrade3 工艺链路：冲突豁免 / 主题信号闭环 / 累计护栏 / 本场质感卡 / 重生成同源。

跑法：pytest tests/test_upgrade3_craft.py -q
"""
from __future__ import annotations

import inspect
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base
from app.generation import ai_flavor_catalog as catalog
from app.generation import deslop_guard as guard
from app.generation import engine, narrative_signals, narrative_texture, prompts
from app.generation import story_plan
from app.models import Generation, Project


# ── 公共替身 ────────────────────────────────────────────────────────────────


class _Provider:
    def __init__(self, replies=(), *, stream_text="", summary="重算摘要"):
        self.replies = list(replies)
        self.stream_text = stream_text
        self.summary = summary
        self.calls = 0
        self.summaries = 0
        self.systems: list[str] = []
        self.users: list[str] = []

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        self.systems.append(system)
        self.users.append(user)
        return self.replies.pop(0) if self.replies else ""

    def stream_chat(self, system, user, constraints=None, **kwargs):
        self.calls += 1
        self.systems.append(system)
        self.users.append(user)
        yield self.stream_text

    def summarize(self, text, **kwargs):
        self.summaries += 1
        return self.summary


def _project(plot_bible=None):
    return SimpleNamespace(id=1, plot_bible=plot_bible or {}, reference_novel_ids=None)


@pytest.fixture
def rewrite_on(monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 3)
    monkeypatch.setattr(settings, "deslop_gaze_max", 6)
    monkeypatch.setattr(settings, "deslop_max_rounds", 3)
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 131072)
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.10)
    return settings


# ── A1：参考语料冲突豁免 ────────────────────────────────────────────────────

CONFLICT_TEXT = "他推门进来。空气仿佛凝固。"
GAZE_TEXT = "\n".join([
    "他盯着门口。", "她盯着窗户。", "他盯着地板。", "她盯着水面。",
    "他盯着钟表。", "她盯着天花板。", "他盯着门。",
])


def test_conflict_rules_stay_out_of_report_but_keep_raw_gaze_count():
    """复现探针：参考语料冲突时 enforced==[]，旧 build_report 却 hits=4。"""
    refs = [CONFLICT_TEXT * 8]
    raw = catalog.scan(CONFLICT_TEXT, reference_texts=refs)
    assert raw["enforced"] == []
    assert "t_air_freeze" in {r["id"] for r in raw["conflicts"]}
    # 改造前口径（不带参考语料）确实命中 4 条——探针的旧数字来源。
    assert guard.build_report(CONFLICT_TEXT)["hits"] == 4

    report = guard.build_report(CONFLICT_TEXT, refs)
    assert report["hits"] == 0
    assert report["score"] == 0
    assert report["rules"] == []
    assert "t_air_freeze" in {r["id"] for r in report["conflicts"]}
    assert all("hint" in r and "severity" in r for r in report["conflicts"])
    assert "t_air_freeze" not in {item["rule_id"] for item in report["flagged"]}
    # 默认调用（无 reference_texts）形状与旧版逐字节相同：不加 conflicts。
    plain = guard.build_report(CONFLICT_TEXT)
    assert set(plain) == {"hits", "score", "gaze_count", "rules", "flagged", "exempted"}

    gaze_refs = [GAZE_TEXT * 8]
    gaze_raw = catalog.scan(GAZE_TEXT, reference_texts=gaze_refs)
    assert "p_gaze" in {r["id"] for r in gaze_raw["conflicts"]}
    assert gaze_raw["enforced"] == []
    gaze_report = guard.build_report(GAZE_TEXT, gaze_refs)
    assert gaze_report["gaze_count"] == 7        # 原始计数保留
    assert gaze_report["hits"] == 0 and gaze_report["rules"] == []
    assert guard.gaze_forced(gaze_report, 6) is False
    # 即使调用方强行 force_gaze=True，conflict 的 p_gaze 也不能进候选。
    kept = guard.flagged_sentences(
        GAZE_TEXT, report=gaze_raw, respect_thresholds=True, force_gaze=True)
    assert all(item["rule_id"] != "p_gaze" for item in kept)
    # 没有参考语料冲突时，强制降凝视路径照常生效。
    plain_gaze = guard.build_report(GAZE_TEXT)
    assert guard.gaze_forced(plain_gaze, 6) is True
    in_plain = guard.flagged_sentences(
        GAZE_TEXT, report=catalog.scan(GAZE_TEXT),
        respect_thresholds=True, force_gaze=True)
    assert "p_gaze" in {item["rule_id"] for item in in_plain}


def test_guard_does_not_force_gaze_or_rerwrite_on_conflict(rewrite_on, monkeypatch):
    refs = [GAZE_TEXT * 8]
    monkeypatch.setattr(engine, "_catalog_reference_texts", lambda db, p: refs)
    monkeypatch.setattr(
        engine, "_narrative_signals",
        lambda db, p, text: narrative_signals.analyze(text))

    class _Boom(_Provider):
        def chat(self, system, user, **kwargs):
            raise AssertionError("p_gaze 已冲突，不应触发降凝视改写")

    text, info = engine._deslop_guard(
        None, _project(), _Boom(), GAZE_TEXT, max_chars=3000, chapter=1)
    assert text == GAZE_TEXT
    assert info["force_gaze"] is False
    assert info["gaze_count"] == 7
    assert info["hits"] == 0 and info["rules"] == []
    assert "p_gaze" in {c["id"] for c in info["conflicts"]}
    assert info["stop_reason"] == "below_threshold"


# ── A2：主题明示闭环（纯主题句 / 无 catalog spans 也生效）──────────────────


def test_pure_theme_sentence_is_flagged_even_without_catalog_spans():
    theme_before = (
        "他终于明白，成长就是学会放手。\n"
        "他推开门，风灌进来，雨声落在台阶上。\n"
        "她没有回头，只把伞靠在墙边。"
    )
    signals = narrative_signals.analyze(theme_before)
    assert signals["theme_statement"] == 1
    assert catalog.scan(theme_before)["enforced"] == []
    assert guard.build_report(theme_before)["flagged"] == []   # 旧路径：永远到不了
    flagged = guard.flagged_sentences(theme_before, signals=signals)
    assert [item["rule_id"] for item in flagged] == ["n_theme_statement"]
    assert flagged[0]["severity"] == "mid" and flagged[0]["label"] == "主题明示"
    report = guard.build_report(theme_before, signals=signals)
    assert report["hits"] == 0 and report["score"] == 0
    assert report["theme_count"] == 1 and report["theme_score"] == 1
    assert "n_theme_statement" in {i["rule_id"] for i in report["flagged"]}
    # 改写轮阈值过滤 + 纯主题句同样保留。
    masked = guard.flagged_sentences(
        theme_before, report=catalog.scan(theme_before), signals=signals,
        respect_thresholds=True)
    assert [item["rule_id"] for item in masked] == ["n_theme_statement"]
    # 不传 signals（theme=0）时与旧形状一致，不出现 theme 键。
    plain = guard.build_report(theme_before)
    assert "theme_count" not in plain and "theme_score" not in plain
    assert plain["flagged"] == []


def test_rewrite_once_accepts_theme_drop_even_when_catalog_score_is_flat():
    theme_before = (
        "他终于明白，成长就是学会放手。\n"
        "他推开门，风灌进来，雨声落在台阶上。\n"
        "她没有回头，只把伞靠在墙边。"
    )
    theme_after = (
        "他把手按在门框上，风灌进来，雨声落在台阶上。\n"
        "她没有回头，只把伞靠在墙边。\n"
        "桌上的茶凉了，杯沿有水痕。"
    )
    signals = narrative_signals.analyze(theme_before)
    report = guard.build_report(theme_before, signals=signals)
    info_provider = _Provider([theme_after])
    got, info = guard.deslop_rewrite_once(
        info_provider, theme_before, report["flagged"], 3000, signals=signals)
    assert info["applied"] is True, info["reason"]
    assert got == theme_after
    assert info["before_score"] == info["after_score"] == 0
    assert info["before_theme"] == 1 and info["after_theme"] == 0
    assert narrative_signals.analyze(got)["theme_statement"] == 0
    # 候选保留元信息：主题信息进 lessons，且系统提示已把「删解释不删质感」写清。
    assert "主题明示" in info_provider.users[0]
    assert "不要整段删掉有情绪和意象功能的句子" in info_provider.systems[0]


def test_guard_runs_theme_only_round_below_min_hits(rewrite_on, monkeypatch):
    theme_before = (
        "他终于明白，成长就是学会放手。\n"
        "他推开门，风灌进来，雨声落在台阶上。\n"
        "她没有回头，只把伞靠在墙边。"
    )
    theme_after = (
        "他把手按在门框上，风灌进来，雨声落在台阶上。\n"
        "她没有回头，只把伞靠在墙边。\n"
        "桌上的茶凉了，杯沿有水痕。"
    )
    monkeypatch.setattr(settings, "deslop_min_hits", 50)
    monkeypatch.setattr(
        engine, "_narrative_signals",
        lambda db, p, text: narrative_signals.analyze(text))
    provider = _Provider([theme_after])
    text, info = engine._deslop_guard(
        None, _project(), provider, theme_before, max_chars=3000, chapter=1,
        summary="原摘要")
    assert text == theme_after
    assert info["rounds"] == 1 and info["rewrite"]["applied"] is True
    assert info["stop_reason"] == "below_threshold"
    assert provider.calls == 1
    assert info["original_text"] == theme_before
    assert info["original_to_final_ratio"] >= 0.92
    assert info["before_score"] == 0 and info["after_score"] == 0
    assert info["rewrite"]["after_theme"] == 0


# ── A3：累计地板 / 新 high 拒绝 / p_lyric_close 保护 ───────────────────────


def _gaze_paragraphs(count: int) -> str:
    return "\n".join(
        "他盯着门口，灯还亮着，手指按在门把上。" for _ in range(count))


def test_cumulative_floor_blocks_three_rounds_of_shrinking(rewrite_on, monkeypatch):
    """每轮删 ~5%（单轮 92% 地板放行）三轮会跌破原文 92% → 累计地板拒绝。"""
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.01)
    original = _gaze_paragraphs(20)
    round1 = _gaze_paragraphs(19)
    round2 = _gaze_paragraphs(18)
    round3 = _gaze_paragraphs(17)
    floor = guard.length_floor(len(original))
    assert len(round1) >= int(len(original) * 0.92)
    assert len(round2) < floor                       # 累计跌破原文 92%
    assert len(round2) >= int(len(round1) * 0.92)    # 但单轮旧地板本来会放行

    provider = _Provider([round1, round2, round2, round3])
    text, info = engine._deslop_guard(
        None, _project(), provider, original, max_chars=3000, chapter=1,
        summary="原摘要")
    assert text == round1
    assert len(text) >= floor
    assert info["rounds"] == 1
    assert info["floor_chars"] == floor
    assert info["original_to_final_ratio"] >= 0.92
    assert info["stop_reason"].startswith("guard_rejected:")
    assert "字数越界" in info["rewrite"]["reason"]
    assert "original_text" in info and info["original_text"] == original


def test_rewrite_once_rejects_new_or_worsened_high_rule():
    before = "陈默盯着屏幕没说话。\n他盯着手机屏幕。\n顾长生盯着门口。\n她盯着窗户。"
    after = "陈默合上电脑。\n他瞳孔骤缩。\n顾长生没抬头。\n她也慢慢把门带上。"
    report = guard.build_report(before)
    assert report["hits"] == 1 and report["score"] >= 4
    assert "t_pupil" not in {r["id"] for r in report["rules"]}
    after_scan = catalog.scan(after)
    assert "t_pupil" in {r["id"] for r in after_scan["enforced"]}
    assert sum(int(r["count"] or 0) for r in after_scan["enforced"]) < report["score"]

    provider = _Provider([after, after])
    got, info = guard.deslop_rewrite_once(
        provider, before, report["flagged"], max_chars=3000)
    assert info["applied"] is False and got == before
    assert "high" in info["reason"]
    assert info["new_high_rules"] == ["t_pupil"]


def test_rewrite_once_protects_p_lyric_close_from_significant_drop():
    before = (
        "他盯着门口，手按在门把上。\n"
        "她盯着窗户，灯还亮着。\n"
        "他盯着地板，风停在台阶上。\n"
        "她盯着桌上，茶已经凉透。"
    )
    after = (
        "他把门推开，屋里安静得很。\n"
        "她把窗推开，外面还是老样子。\n"
        "他低下头，手指在衣角上缓缓摩挲。\n"
        "她把茶杯放回原处。"
    )
    before_lyric = guard.lyric_close_metric(before)
    after_lyric = guard.lyric_close_metric(after)
    assert before_lyric["value"] == 1.0 and after_lyric["value"] == 0.25
    report = guard.build_report(before)
    assert report["score"] >= 4
    # 候选修掉了全部凝视命中（catalog 分降到 0）→ 旧护栏会采纳；新护栏必须拒绝。
    got, info = guard.deslop_rewrite_once(
        _Provider([after, after]), before, report["flagged"], max_chars=3000)
    assert info["applied"] is False and got == before
    assert "意象式收束保护" in info["reason"]
    assert "p_lyric_close" in info["reason"]
    assert info["lyric_close_before"] == 1.0
    assert info["new_high_rules"] == []

    # 多段文本按 95% 比例保护：即使还留着一半意象（1.0→0.5）也拒绝。
    half_after = (
        "他把门推开，屋里没有人说话。\n"
        "她把窗推开，外面一点声音都没有。\n"
        "他低下头，手指在衣角上摩挲着。\n"
        "她把茶放回原处。"
    )
    assert guard.lyric_close_metric(half_after)["value"] == 0.5
    got2, info2 = guard.deslop_rewrite_once(
        _Provider([half_after, half_after]), before, report["flagged"],
        max_chars=3000)
    assert info2["applied"] is False and got2 == before
    assert "意象式收束保护" in info2["reason"] and "95%" in info2["reason"]


# ── A4：quality 里 positive / conflicts 与追责不吃冲突 ─────────────────────


def test_attach_ai_flavor_report_splits_hits_conflicts_and_positive(monkeypatch):
    # 第二段是具体物件收束（单句短段 → p_lyric_close 命中），让正向指标有非零计数。
    text = CONFLICT_TEXT + "\n灯还亮着。"
    refs = [text * 8]
    monkeypatch.setattr(engine, "_catalog_reference_texts", lambda db, p: refs)
    quality: dict = {}
    warnings: list[str] = []
    engine._attach_ai_flavor_report(None, _project(), text, quality, warnings)
    cat = quality["ai_flavor_catalog"]
    assert cat["hits"] == []                       # conflict 不再混进 hits
    assert cat["enforced"] == []
    assert any(c["id"] == "t_air_freeze" for c in cat["conflicts"])
    assert all(c["verdict"] == "conflict" for c in cat["conflicts"])
    lyric = next(p for p in cat["positive"] if p["id"] == "p_lyric_close")
    raw = next(r for r in catalog.scan(text)["positive"]
               if r["id"] == "p_lyric_close")
    for key in ("value", "count", "threshold"):
        assert lyric[key] == raw[key]
    assert lyric["count"] == raw["count"] == 1
    parsed = json.loads(json.dumps(quality, ensure_ascii=False))
    assert parsed["ai_flavor_catalog"]["positive"][0]["id"] == "p_lyric_close"

    # 没有冲突时 hits 正常走 hit，且带有 verdict 供追责侧筛选。
    quality2: dict = {}
    engine._attach_ai_flavor_report(None, _project(), "他盯着门口。", quality2, [])
    cat2 = quality2["ai_flavor_catalog"]
    assert cat2["hits"] and all(h["verdict"] == "hit" for h in cat2["hits"])
    assert cat2["conflicts"] == []


def test_blame_and_lens_feedback_ignore_conflict_verdict_hits():
    """旧 quality 里若把 conflict 混进了 hits，追责/镜头反馈也只当没失败。"""
    quality = {
        "style_gate": {"passed": True},
        "ai_flavor_catalog": {
            "hits": [{"id": "t_air_freeze", "category": "tone",
                      "label": "空气凝固式套话", "verdict": "conflict"}],
            "conflicts": [{"id": "t_air_freeze", "label": "空气凝固式套话"}],
        },
    }
    dims, reasons = engine._narrative_blame_dims(None, quality, [])
    assert dims == set() and reasons == []

    class _DB:
        def __init__(self):
            self.commits = 0

        def commit(self):
            self.commits += 1

    lens = {"id": "lens-a", "name": "冷色镜头", "usage": 0, "win_rate": 0.5,
            "status": "active"}
    project = SimpleNamespace(
        id=1, plot_bible={},
        narrative_lenses={"lenses": [dict(lens)]})
    db = _DB()
    updated = engine._apply_lens_feedback(
        db, project, quality, [{"id": "lens-a", "name": "冷色镜头"}])
    assert updated == 1 and db.commits == 1
    row = project.narrative_lenses["lenses"][0]
    assert row["usage"] == 1
    assert row["win_rate"] == 0.5       # 未因 conflict 被记成失败而降权


# ── B：prose_contract 去反抒情冲突 ─────────────────────────────────────────


def _contract_profile():
    return {"rules": {"文笔量化审计": [{"rule": (
        "本块实测：句长 25.5±14.7 字，短句(≤5字)占 5.8%，"
        "对白占正文 23.3%，情绪直陈 0.92/千字，动作承载 0.61/千字，"
        "问号 4.46/千字，省略号 2.09/千字")}]}}


def test_prose_contract_allows_unexplained_imagery_close_and_keeps_ban_on_judgment():
    from app.style.prose_contract import render_contract

    text = render_contract(_contract_profile())
    assert "段尾停在动作或一句对白上" in text
    assert "意象式收束" in text and "鼓励的抒情" in text
    assert "不必点明含义" in text and "心理总结" in text
    # 不再一刀切禁止「景物/环境」；只禁空泛比喻、套话与总结判断。
    assert "不要用比喻、景物或心理总结收尾" not in text
    assert "不要用空泛比喻、景物套话或心理总结" in text
    assert "删掉不推动场景的回忆与环境特写" not in text
    assert "能一句写完的，不写三句" in text
    assert len(text) < 900


# ── C：本场质感卡纯函数 ────────────────────────────────────────────────────


def _texture_plan():
    return {
        "characters": [{
            "name": "阿澄", "debut": 1,
            "arc_checkpoints": [
                {"chapter": 2, "pressure": "渡口要拆，村里逼她表态",
                 "choice": "留下守渡口", "cost": "失去回城的车",
                 "belief_before": "她觉得自己撑不住",
                 "belief_after": "她愿意留下来试一试"},
                {"chapter": 5, "pressure": "未来压力",
                 "choice": "未来选择", "cost": "未来代价",
                 "belief_before": "未来之前", "belief_after": "未来之后"},
            ],
        }],
        "threads": [{
            "question": "谁留下船票", "plant": 1, "clue": "褪色印章",
            "echo": 3, "escalation": "印章背面出现新刻痕", "resolve": 6,
            "answer": "船长把船票给了阿澄",
            "evidence": ["旧船票"],
            "echo_points": [{
                "chapter": 3, "escalation": "印章背面出现新刻痕",
                "interpretation_shift": "原来印章是船票的信物",
                "cost": "阿澄被人盯上",
            }],
        }],
        "timeline": [
            {"chapter": 2, "time": "黄昏", "cause": "回村",
             "event": "阿澄在渡口捡到褪色印章", "tension": 3},
            {"chapter": 5, "time": "深夜", "cause": "未来",
             "event": "未来事件不要出现", "tension": 2},
        ],
    }


def _texture_world():
    return {
        "objects": {
            "item": {
                "旧船票": {"after": 1, "depleted": False},
                "灯油": {"after": 0, "depleted": True},
                "褪色印章": {"after": 1, "depleted": False},
            },
            "resource": {"铜钱": {"after": "七枚", "depleted": False}},
            "character": {"阿澄": {"after": "在场", "secret": "她是船长的私生女"}},
        },
        "secret": "隐藏真相",
        "ledger": [{"answer": "账本里的秘密"}],
    }


def test_texture_brief_empty_data_renders_empty():
    for plan, chapter, world in (
        (None, 3, None), ({}, 3, None), (None, None, _texture_world()),
        ({}, 3, {"objects": {"character": {"阿澄": {"secret": "秘密"}}}}),
    ):
        brief = narrative_texture.build_texture_brief(
            plan, chapter, world_state=world)
        assert brief["has_data"] is False
        assert narrative_texture.render_texture_block(brief) == ""
    assert narrative_texture.render_texture_block(None) == ""
    assert narrative_texture.render_texture_block({}) == ""


def test_texture_brief_extracts_real_fields_and_never_leaks_future_answer():
    plan, world = _texture_plan(), _texture_world()
    brief = narrative_texture.build_texture_brief(
        plan, 2, world_state=world, prior_texts=["上一章她攥着旧船票"])
    blob = json.dumps(brief, ensure_ascii=False)
    # 真实到期数据在；未来章节的检查点/事件不在。
    assert brief["arcs"] and brief["arcs"][0]["pressure"] == "渡口要拆，村里逼她表态"
    assert brief["arcs"][0]["cost"] == "失去回城的车"
    assert len(brief["arcs"]) == 1
    assert "未来压力" not in blob and "未来选择" not in blob
    assert brief["timeline"] and brief["timeline"][0]["event"] == "阿澄在渡口捡到褪色印章"
    assert "未来事件不要出现" not in blob
    # 已埋设但尚未回收：clue/evidence 可作实物候选；answer 绝不出现。
    assert brief["threads"] and brief["threads"][0]["stage"] in ("plant", "active")
    assert brief["threads"][0]["clue"] == "褪色印章"
    assert brief["threads"][0]["answer"] == ""
    assert "船长把船票给了阿澄" not in blob
    # 公开世界物件：只取 item/resource 未 depleted；depleted/character/secret 不读。
    assert brief["objects"] == ["旧船票", "褪色印章", "铜钱"]
    assert brief["prior_objects"] == ["旧船票"]
    assert brief["materials"][0] == "旧船票"
    assert "灯油" not in blob
    assert "私生女" not in blob and "隐藏真相" not in blob and "账本里的秘密" not in blob
    assert "阿澄" not in brief["objects"]         # character 不是物件

    block = narrative_texture.render_texture_block(brief, max_chars=900)
    assert narrative_texture.TEXTURE_TITLE in block
    assert "渡口要拆，村里逼她表态" in block
    assert "留下守渡口" in block
    assert "失去回城的车" in block
    assert "旧船票" in block and "褪色印章" in block
    assert "闲笔" in block and "不推进剧情" in block
    assert "不解释的意象收束" in block and "不点明含义" in block
    assert "不写总结判断" in block
    assert "船长把船票给了阿澄" not in block
    assert "私生女" not in block and "隐藏真相" not in block
    assert "未来压力" not in block and "未来事件不要出现" not in block
    assert len(block) <= 900
    # 确定性：同输入两次逐字节一致；brief 原样不被渲染修改。
    snapshot = json.dumps(brief, ensure_ascii=False, sort_keys=True)
    again = narrative_texture.render_texture_block(
        narrative_texture.build_texture_brief(
            plan, 2, world_state=world, prior_texts=["上一章她攥着旧船票"]),
        max_chars=900)
    assert again == block
    assert json.dumps(brief, ensure_ascii=False, sort_keys=True) == snapshot


def test_texture_brief_thread_stages_echo_resolve_resolved_and_char_cap():
    plan = _texture_plan()
    # echo 章：只露回响/理解变化/代价，不含答案。
    echo = narrative_texture.build_texture_brief(plan, 3, world_state=_texture_world())
    blob = json.dumps(echo, ensure_ascii=False)
    assert echo["threads"][0]["stage"] == "echo"
    assert echo["threads"][0]["escalation"] == "印章背面出现新刻痕"
    assert echo["threads"][0]["interpretation_shift"] == "原来印章是船票的信物"
    assert echo["threads"][0]["cost"] == "阿澄被人盯上"
    assert echo["threads"][0]["answer"] == ""
    assert "船长把船票给了阿澄" not in blob
    echo_block = narrative_texture.render_texture_block(echo)
    assert "印章背面出现新刻痕" in echo_block
    assert "船长把船票给了阿澄" not in echo_block

    # resolve 章：回收由正文落地，提示里仍不预先给答案。
    resolve = narrative_texture.build_texture_brief(plan, 6)
    assert resolve["threads"][0]["stage"] == "resolve"
    assert resolve["threads"][0]["answer"] == ""
    assert "船长把船票给了阿澄" not in json.dumps(resolve, ensure_ascii=False)
    assert "回收只借" in narrative_texture.render_texture_block(resolve)

    # 只有已回收之后（chapter > resolve）答案才是公开事实，可进余味。
    resolved = narrative_texture.build_texture_brief(plan, 7)
    assert resolved["threads"][0]["stage"] == "resolved"
    assert resolved["threads"][0]["answer"] == "船长把船票给了阿澄"

    # 只有未来检查点/未来伏笔 → 渲染为空。
    future_plan = {
        "characters": [{"name": "阿澄", "arc_checkpoints": [
            {"chapter": 9, "pressure": "未来", "choice": "未来"}]}],
        "threads": [{"plant": 8, "echo": 9, "resolve": 10, "clue": "未来线索"}],
    }
    assert narrative_texture.render_texture_block(
        narrative_texture.build_texture_brief(future_plan, 2)) == ""

    # 字数上限：120 / 50 / 0 都严格守住。
    brief = narrative_texture.build_texture_brief(plan, 2, world_state=_texture_world())
    for cap in (120, 50, 1):
        out = narrative_texture.render_texture_block(brief, max_chars=cap)
        assert len(out) <= cap
    assert narrative_texture.render_texture_block(brief, max_chars=0) == ""
    # character_names 白名单：不在名单里的角色不抽。
    none_named = narrative_texture.build_texture_brief(
        plan, 2, world_state=_texture_world(), character_names=["别人"])
    assert none_named["arcs"] == []


# ── D：质感卡进入 user prompt + engine helper ──────────────────────────────


class _PlanRow:
    def __init__(self, payload):
        self.payload = payload


def test_build_user_prompt_texture_block_empty_is_byte_identical_and_injected():
    base = prompts.build_user_prompt([], [], None, 3000, work_type="serial")
    empty = prompts.build_user_prompt(
        [], [], None, 3000, work_type="serial", texture_block="")
    blank = prompts.build_user_prompt(
        [], [], None, 3000, work_type="serial", texture_block="   \n ")
    assert base == empty == blank
    assert "本场质感卡" not in base

    block = (
        "【本场质感卡｜只约束写法，不改变事件与知情边界】\n"
        "- 可停留的实物或声音：旧船票、褪色印章。"
    )
    injected = prompts.build_user_prompt(
        [], [], None, 3000, work_type="serial",
        advance_block="【本章推进】把船票交出去。",
        texture_block=block)
    assert block in injected
    assert injected.index("【本章推进】") < injected.index("本场质感卡")
    assert injected.index("本场质感卡") < injected.index("【续写指令】")
    # 短篇路径同样位于写作指令之前。
    short = prompts.build_user_prompt(
        [], [], None, 3000, work_type="short", texture_block=block)
    assert short.index("本场质感卡") < short.index("【写作指令】")


def test_texture_block_helper_reads_active_plan_and_redacts(monkeypatch):
    plan = _texture_plan()
    world = _texture_world()
    monkeypatch.setattr(
        story_plan, "active_row",
        lambda db, pid: _PlanRow({"plan": plan}))
    block = engine._texture_block(
        object(), SimpleNamespace(id=7), 2, world_state=world)
    assert "本场质感卡" in block
    assert "渡口要拆，村里逼她表态" in block
    assert "旧船票" in block and "褪色印章" in block
    assert "船长把船票给了阿澄" not in block
    assert "私生女" not in block and "隐藏真相" not in block
    # 不传 world_state：不编造物件，只留总纲里真实有的弧光/伏笔。
    no_world = engine._texture_block(
        object(), SimpleNamespace(id=7), 2, world_state=None)
    assert "渡口要拆，村里逼她表态" in no_world
    assert "铜钱" not in no_world          # 世界状态独有的公开物件不会凭空出现
    assert "旧船票" in no_world             # 总纲 thread.evidence 的真实字符串仍可用
    # 无 active plan / 读失败 / 非 dict 计划 → ""（不阻断、prompt 不变）。
    monkeypatch.setattr(story_plan, "active_row", lambda db, pid: None)
    assert engine._texture_block(object(), SimpleNamespace(id=7), 2) == ""

    def _boom(db, pid):
        raise RuntimeError("plan store down")

    monkeypatch.setattr(story_plan, "active_row", _boom)
    assert engine._texture_block(object(), SimpleNamespace(id=7), 2) == ""
    assert engine._texture_block(None, None, 2) == ""


def test_engine_wires_texture_block_into_first_draft_and_regenerate_prompts():
    prep_src = inspect.getsource(engine._prepare_generation)
    build_src = inspect.getsource(engine._build_generation_prompts)
    for src in (prep_src, build_src):
        assert "texture_block = _texture_block(" in src
        assert "texture_block=texture_block" in src
        assert 'world_state=(theatre_context or {}).get("world_state")' in src
    # 重生成同源（E1）：合同 / 镜头 / 目录 / 叙事规则 used 记录补进 system。
    assert "lens_block=_lens_prompt_block(db, project, lens_used," in build_src
    # Phase 1：合同块多了 db 参数（新引擎优先时跳过旧合同）。
    assert "prose_contract_block=_prose_contract_block(project, db)" in build_src
    assert "catalog_skeleton=None if short else _catalog_skeleton(db, project)" in build_src
    assert "narrative_used_rules=narrative_used_rules" in build_src
    assert 'runtime_context_out["narrative_used_rules"] = narrative_used_rules' in build_src
    assert 'runtime_context_out["lens_used"] = lens_used' in build_src


# ── E：重生成同源（真实 regenerate_segment_stream）────────────────────────


DRAFT = (
    "他终于明白，成长就是学会放手，人总要一个人走夜路。\n"
    "他把手按在门框上，风从门外灌进来，雨声落在台阶上。\n"
    "她没有回头，只把伞靠在墙边，伞尖还在往下滴水。\n"
    "桌上的茶已经凉了，杯沿留着一圈浅浅的水痕。\n"
    "他把手机翻过来，屏幕亮着，时间显示三点整。\n"
    "窗外的路灯闪了一下，又安静地亮着。"
)
CAND = (
    "他把手按在门框上，风从门外灌进来，雨声落在台阶上。\n"
    "她没有回头，只把伞靠在墙边，伞尖还在往下滴水。\n"
    "桌上的茶已经凉了，杯沿留着一圈浅浅的水痕。\n"
    "他把手机翻过来，屏幕亮着，时间显示三点整。\n"
    "窗外的路灯闪了一下，又安静地亮着。\n"
    "门缝里慢慢透进来一线凉气，落在脚边。"
)


@pytest.fixture
def regen_env():
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    session = factory()
    project = Project(
        id=1, title="工艺重生成", plot_bible={}, reference_novel_ids=[],
        generation_length=3000, mode="quick", status="created")
    session.add(project)
    session.commit()
    session.add_all([
        Generation(id=1, project_id=1, segment_no=1, chapter_range="第1章",
                   text="起始段。", summary={"text": "段1摘要"}),
        Generation(id=2, project_id=1, segment_no=2, chapter_range="第2章",
                   text="旧段。", summary={"text": "段2摘要"}),
    ])
    session.commit()
    try:
        yield session, project
    finally:
        session.close()
        engine_.dispose()


def test_regenerate_stream_runs_deslop_and_records_quality(regen_env, monkeypatch):
    from app.generation.engine import regenerate_segment_stream

    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 3)
    monkeypatch.setattr(settings, "deslop_gaze_max", 6)
    monkeypatch.setattr(settings, "deslop_max_rounds", 3)
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 131072)
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.10)

    db, project = regen_env
    provider = _Provider([CAND, CAND], stream_text=DRAFT)
    events = list(regenerate_segment_stream(
        db, project, segment_no=2, provider=provider, max_chars=140,
        chapter_label="第2章"))
    assert any(e.get("type") == "done" for e in events), events
    db.expire_all()
    row = db.get(Generation, 2)
    assert row.text == CAND
    assert row.text != DRAFT
    quality = json.loads(row.quality_json or "{}")
    deslop = quality.get("deslop")
    assert isinstance(deslop, dict)
    assert deslop["mode"] == "rewrite"
    assert deslop["rounds"] == 1
    assert deslop["original_text"] == DRAFT
    assert deslop["rewrite"]["applied"] is True
    assert deslop["original_to_final_ratio"] >= 0.92
    # 重生成链确实把草稿交给 `_deslop_guard`（候选由 provider.chat 返回）。
    assert provider.calls >= 1
    assert any("【原文】" in user and DRAFT in user for user in provider.users)
    # 质量报告同样从重生成链产出（与首稿同键；positive 可验收偏抒情）。
    cat = quality.get("ai_flavor_catalog") or {}
    assert any(p.get("id") == "p_lyric_close" for p in cat.get("positive") or [])


def test_regenerate_stream_source_runs_deslop_and_writes_quality_deslop():
    src = inspect.getsource(engine.regenerate_segment_stream)
    assert "_deslop_guard(" in src
    assert 'quality["deslop"] = deslop_info' in src
    assert "deslop_text, deslop_info = _deslop_guard(" in src
    # 局部补丁/快速模式跳过；顺序在复述/回忆修订之前（与首稿同序）。
    assert "if not local_patch and not fast_mode:" in src
    assert src.index("deslop_text, deslop_info = _deslop_guard(") < src.index(
        "revised = recall_revision.repair(")
