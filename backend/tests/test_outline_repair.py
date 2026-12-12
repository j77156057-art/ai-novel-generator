# -*- coding: utf-8 -*-
"""块配额守卫与缺口修复。"""
from __future__ import annotations

import json
import pathlib
import re
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa import repair  # noqa: E402
from app.plot_state.audit import audit_chapters  # noqa: E402
from app.plot_state.audit import audit_blocks  # noqa: E402


def _line(chapter: int, summary: str) -> str:
    return f"第{chapter}章《第{chapter}章》：{summary}"


#: 每章都覆盖目标/知识/关系，只有第 5 章带反转。
BASE = [
    "陈默原以为码头旧账只有一本，决定查清，林甜甜答应同行，两人约好只查不拿。",
    "李想确认旧货市场的送货单被改过，周大勇答应帮忙盯人。",
    "陈默决定先找老葛核对夜班表，老葛答应把旧本子借出来。",
    "赵小满查清杯库的进出记录，林甜甜答应替她保守消息。",
    "陈默原以为账本只有一本，却在夹层里翻出第二本副本。",
    "顾长生确认伞骨刻号被人磨过，陈默答应先不声张。",
    "林甜甜发现签位杯格发烫，陈默决定当晚去店里守着。",
    "老钱查清十年前那批单的去向，李想答应帮他瞒住家人。",
    "陈默决定把抄件交给周大勇保管，周大勇答应锁进铁柜。",
    "李想确认墙外入口的坐标，陈默答应等天亮再出发。",
]

CANDIDATE = (
    "陈默回到码头旧仓，打算把剩下的木箱逐只核对，林甜甜留在门口记车牌。"
    "他翻到箱底时发现一封没有寄出的信，信里写着守店人名单，"
    "名单上第一个名字竟然是他自己，第二个是早已离场的老赵。"
    "陈默把信纸对着灯看，确认墨迹是新的，说明有人最近才放进去。"
    "他决定不惊动仓管，先让李想调监控，再让周大勇查当晚的派车单。"
    "林甜甜提醒他别一个人扛，陈默答应把发现同步给顾长生，"
    "两人把木箱按原样封好，从侧门离开。"
)

NO_REVERSAL = (
    "陈默回到码头旧仓，打算把剩下的木箱逐只核对，林甜甜留在门口记车牌。"
    "他翻到箱底时发现一封没有寄出的信，信里写着守店人名单，"
    "名单上第一个名字是他自己，第二个是早已离场的老赵。"
    "陈默把信纸对着灯看，确认墨迹是新的，说明有人最近才放进去。"
    "他决定不惊动仓管，先让李想调监控，再让周大勇查当晚的派车单。"
    "林甜甜提醒他别一个人扛，陈默答应把发现同步给顾长生，"
    "两人把木箱按原样封好，从侧门离开。"
)


class _Provider:
    def __init__(self, summary: str):
        self.summary = summary
        self.calls = 0

    def chat(self, system, user, **kwargs):
        self.calls += 1
        matched = re.search(r"只改写第(\d+)章", user)
        assert matched, user[:200]
        chapter = int(matched.group(1))
        return json.dumps(
            {"events": [{"chapter": chapter, "summary": self.summary}]},
            ensure_ascii=False,
        )


class _DB:
    def commit(self):
        pass


def _project(one_reversal: bool = False):
    texts = list(BASE)
    if one_reversal:
        texts[0] = "陈默决定查清码头旧账，林甜甜答应同行，两人约好只查不拿。"
    outline = [_line(index + 1, text) for index, text in enumerate(texts)]
    return SimpleNamespace(
        id=1,
        title="测试书",
        outline=outline,
        plot_bible={
            "outline_agent": {
                "characters": [{"name": "陈默"}, {"name": "林甜甜"}],
                "events": [
                    {"chapter": index + 1, "title": f"第{index + 1}章",
                     "summary": text}
                    for index, text in enumerate(texts)
                ],
                "timeline": [],
            }
        },
    )


def _blocks(outline):
    report = audit_chapters(
        [line.split("：", 1)[1] for line in outline],
        start_chapter=1,
    )
    return audit_blocks(report, block_size=10)


def test_block_guard_reverts_rewrite_that_drops_reversal():
    project = _project()
    outline = project.outline
    proposals = {1: NO_REVERSAL}
    rejected: dict[int, list[str]] = {}
    repair._drop_block_regressions(outline, 1, 10, proposals, rejected)
    assert proposals == {}
    assert 1 in rejected
    assert "反转" in rejected[1][0]


def test_repair_block_quotas_fills_missing_reversal():
    project = _project(one_reversal=True)
    provider = _Provider(CANDIDATE)
    result = repair.repair_block_quotas(
        _DB(), project, provider, 1, 10,
    )
    assert result["status"] == "repaired"
    assert len(result["repaired"]) == 1
    chapter = result["repaired"][0]
    assert provider.calls == 1
    assert CANDIDATE in project.outline[chapter - 1]
    assert all(block["ok"] for block in _blocks(project.outline))
    # 写回 events，避免只改章纲不改账本。
    assert (
        project.plot_bible["outline_agent"]["events"][chapter - 1]["summary"]
        == CANDIDATE
    )


def test_repair_block_quotas_rejects_non_fixing_candidate():
    project = _project(one_reversal=True)
    provider = _Provider(NO_REVERSAL)
    result = repair.repair_block_quotas(
        _DB(), project, provider, 1, 10,
    )
    assert result["status"] == "no_change"
    assert result["repaired"] == []
    assert result["rejected"]
    assert any(
        "块配额仍未达标" in reason
        for reasons in result["rejected"].values()
        for reason in reasons
    )
    assert project.outline == _project(one_reversal=True).outline
