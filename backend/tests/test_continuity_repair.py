# -*- coding: utf-8 -*-
"""连续性修复：只修真问题，跳假阳性。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.continuity_repair import (  # noqa: E402
    repair_continuity_issues,
)

OUTLINE = [
    "第1章《第一天》：陈默到奶茶店取单，林甜甜递来一杯热奶茶，他决定先守店查倒计时。",
    "第2章《第二天》：周大勇把加盟商周大勇、老钱约到城南店，两人一进门就说要撤店。",
    "第3章《第三天》：陈默去站点找周大勇，查清灰伞人昨晚的路线，周大勇答应帮他盯人。",
    "第4章《第四天》：陈默在旧仓找到半截木片，顾长生认出这是老赵留下的记号。",
    "第5章《第五天》：林甜甜独自看店，赵小满来报灰伞人在巷口出现，两人决定先关门。",
    "第6章《第六天》：陈默拿木片去修伞铺，老板否认见过灰伞人，却露出同样的划痕。",
    "第7章《第七天》：周大勇在跑单群发暗号，陈默顺着暗号找到城西旧楼。",
    "第8章《第八天》：陈默在旧楼遇到灰伞人，顾长生赶来用黑伞挡住对方。",
    "第9章《第九天》：林甜甜把第二杯券塞给陈默，说等他回来再喝。",
    "第10章《第十天》：陈默决定不划名，先把灰伞人的路线交给议会。",
]

VALID = (
    "陈默把老钱和周大勇约到城南店，决定先听两人把撤店的话说完。"
    "老钱说匿名帖把家属单说成私账，他怕老客被连累；周大勇以群主身份"
    "保证跑单群不撤，查清匿名帖是骨伞旧部放的。陈默答应公开家属单账目，"
    "让李想把收支、退单记录和送行簿原件逐页贴到店门口。三人当场定下"
    "先稳客再查人的顺序，老钱答应再撑三天，周大勇负责盯匿名号。"
)


class _Provider:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 20,
                           "total_tokens": 30}

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.reply


class _DB:
    def commit(self):
        pass


def _project():
    return SimpleNamespace(
        id=1,
        title="测试书",
        outline=list(OUTLINE),
        plot_bible={
            "outline_agent": {
                "characters": [
                    {"name": "陈默", "role": "主角"},
                    {"name": "周大勇", "role": "跑单群主/骑手"},
                    {"name": "老钱", "role": "店主"},
                    {"name": "林甜甜", "role": "女主"},
                    {"name": "赵小满", "role": "守店人"},
                ],
            },
        },
    )


def test_repair_continuity_fixes_role_conflict(tmp_path):
    project = _project()
    provider = _Provider(json.dumps(
        {"chapter": 2, "summary": VALID}, ensure_ascii=False))
    result = repair_continuity_issues(
        _DB(), project, provider, 1, 10, backup_dir=tmp_path,
    )
    assert result["fixed"] == [2]
    assert "加盟商周大勇" not in project.outline[1]
    assert list(tmp_path.glob("continuity_*.json"))


def test_repair_continuity_clean_when_no_issue():
    project = _project()
    project.outline = [OUTLINE[0]] + OUTLINE[2:]
    provider = _Provider(json.dumps(
        {"chapter": 1, "summary": VALID}, ensure_ascii=False))
    result = repair_continuity_issues(
        _DB(), project, provider, 1, 9,
    )
    assert result["status"] == "clean"
    assert provider.calls == 0
