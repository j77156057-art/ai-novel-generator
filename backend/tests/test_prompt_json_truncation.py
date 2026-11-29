"""提示词里的 JSON 截断：三处同类 bug 的回归。

## 背景

`json.dumps(x)[:N]` 是**字节截断**：x 超过 N 时 JSON 会断在字符串中间，
模型收到的是坏 JSON 片段。实测三处都中招：

  - `agents/draft_review.py`：圣经 7233 字截到 4000 → `Unterminated string`
  - `generation/draft_assist.py`：叙事档案 3.9 MB 截到 1800 → 坏 JSON
  - `generation/power_scale_gen.py`：体系 926 字截到 400 → 坏 JSON

## 被钉住的行为

  T1  审稿提示里的圣经段是合法 JSON（超长时也不坏）。
  T2  行内补全的叙事规则是人话，不是 JSON 片段。
  T3  量级提示里的体系是人话，不是 JSON 片段。
  T4  三处都不因超长而丢关键信息（副本 / 体系名 / 规则条目）。
"""

from __future__ import annotations

import json
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.bible_brief import compact_bible  # noqa: E402
from app.generation.draft_assist import _narrative_text  # noqa: E402
from app.generation.power_scale_gen import _render_power_system  # noqa: E402

#: 超长圣经：7233 字量级，截到 4000 必坏。
BIG_BIBLE = {
    "synopsis": "梗概" * 400,
    "characters": [{"name": f"角色{i}", "role": "配角"} for i in range(20)],
    "foreshadowing": [
        {"name": f"伏笔{i}", "tier": "arc", "truth": "答案" * 100,
         "hints": ["暗示" * 50]}
        for i in range(6)
    ],
    "dungeons": [
        {"seq": i, "title": f"副本{i}", "background": "背景" * 60,
         "rules": ["规则" * 40], "chapter_from": i * 8 - 7, "chapter_to": i * 8}
        for i in range(1, 6)
    ],
}


class _Project:
    """最小项目桩：只带被读的字段。"""

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


# ---------------------------------------------------------------------------
# T1：审稿提示的圣经段
# ---------------------------------------------------------------------------


def test_review_bible_is_valid_json_when_oversize():
    raw = json.dumps(BIG_BIBLE, ensure_ascii=False)
    assert len(raw) > 4000, "测试数据必须超 4000，否则测不到截断路径"
    # 旧写法确实会坏（防止有人改回去）
    try:
        json.loads(raw[:4000])
        old_broken = False
    except ValueError:
        old_broken = True
    assert old_broken

    out = compact_bible(BIG_BIBLE, max_chars=4000)
    data = json.loads(out)  # 不抛异常即通过
    assert len(out) <= 4000
    assert data.get("dungeons"), "副本不能丢"


# ---------------------------------------------------------------------------
# T2：行内补全的叙事规则
# ---------------------------------------------------------------------------


def test_ghost_narrative_is_prose_not_json():
    """叙事档案几 MB，旧写法截 1800 字必坏；新写法输出人话。

    规则条目必须带 `chapter_no` 与 ≥8 字「（证据：…）」——四层选条会把
    无证据/无章号的条目整维过滤掉，这是既有口径，不是本测试要验证的东西。
    """
    narrative = {
        "version": 7,
        "rules": {
            "人物描写手法": [
                {"rule": "常以静态五官与神态构成人物速写"
                         "（证据：少女的眼睛是澄澈明亮的，大大的杏眼。）",
                 "novel_id": 5, "chapter_no": 6}
            ],
            "对白风格": [
                {"rule": "对白短促，多用打断"
                         "（证据：「你——」「别问。」他把门带上。）",
                 "novel_id": 5, "chapter_no": 7}
            ],
        },
    }
    project = _Project(style_narrative=narrative, reference_novel_ids=[5])
    text = _narrative_text(project)
    assert text, "有档案时应输出内容"
    assert not text.lstrip().startswith("{"), "不能是 JSON 片段"


def test_ghost_narrative_empty_when_no_profile():
    assert _narrative_text(_Project(style_narrative=None)) == ""
    assert _narrative_text(_Project(style_narrative="不是字典")) == ""


def test_ghost_narrative_does_not_raise_on_dirty_profile():
    """脏档案不能让补全崩掉——返回空串即可。"""
    project = _Project(style_narrative={"rules": "不是字典"}, reference_novel_ids=None)
    assert isinstance(_narrative_text(project), str)


# ---------------------------------------------------------------------------
# T3 / T4：量级提示的体系
# ---------------------------------------------------------------------------


def test_power_system_rendered_as_prose():
    raw = {
        "体系": [{
            "名称": "照影",
            "说明": "看见即被看见。" * 30,
            "境界": [
                {"名称": "无觉", "说明": "看不见。" * 20, "档位": "常人"},
                {"名称": "开眼", "说明": "关不上眼。" * 20, "档位": "入门"},
            ],
        }]
    }
    text = _render_power_system(raw)
    assert "照影" in text
    assert "无觉" in text and "开眼" in text
    assert not text.lstrip().startswith("{"), "不能是 JSON 片段"


def test_power_system_truncation_is_safe():
    """人话截断不会产生坏 JSON——这是改用 render_system 的理由。"""
    raw = {"体系": [{"名称": "长体系", "说明": "说明" * 500}]}
    text = _render_power_system(raw, limit=100)
    assert len(text) <= 101  # 100 + 省略号
    assert text.endswith("…")


def test_power_system_empty_on_dirty_input():
    assert _render_power_system(None) == ""
    assert _render_power_system({}) == ""
    # 字符串会被 normalize 当成单个体系名——这是既有宽容口径，不是坏数据。
    assert "不是数组" in _render_power_system({"体系": "不是数组"})
