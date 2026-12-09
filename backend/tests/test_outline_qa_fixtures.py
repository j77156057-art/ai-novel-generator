# -*- coding: utf-8 -*-
"""C12：脱敏 fixtures 与「扩写 → 审计 → 去重 → 门禁」全链路回归。

fixtures 来自真实 1,000 章项目的脱敏快照：
- `project50_original_34.json`：原始前 34 章（受保护前缀）；
- `project50_expanded_1000.json`：扩写后的 1,000 章、23 张人物卡、966 条时间线；
- `project50_audit_full.json`：全书语义审计报告（114 条 high/medium）。

测试只使用 `tests/conftest.py` 守卫过的临时库，不读写 `backend/novel_dev.db`。
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import qa_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402
from app.outline_qa import (  # noqa: E402
    check_characters,
    check_timeline,
    check_titles,
    evaluate_gate,
    find_adjacent_duplicates,
    select_targets,
)
from tools.outline_qa.dedup_io import apply_dedup_to_db  # noqa: E402

Base.metadata.create_all(bind=engine)

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "outline_qa"
CHAPTER_RE = re.compile(r"^第\s*(\d+)\s*章")


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


ORIGINAL = _load("project50_original_34.json")
EXPANDED = _load("project50_expanded_1000.json")
AUDIT = _load("project50_audit_full.json")


class _Provider:
    """固定回执的假模型：每调用一次取一条，避免测试联网。"""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls += 1
        if not self.replies:
            raise AssertionError("假模型没有更多回执")
        return self.replies.pop(0)


def _chapter_numbers(outline: list[str]) -> list[int]:
    numbers: list[int] = []
    for item in outline:
        matched = CHAPTER_RE.match(str(item))
        assert matched, f"章纲缺少章号：{str(item)[:40]}"
        numbers.append(int(matched.group(1)))
    return numbers


def test_expanded_outline_keeps_original_prefix():
    outline = [str(item) for item in EXPANDED["outline"]]
    original = [str(item) for item in ORIGINAL["outline"]]
    assert len(original) == 34
    assert len(outline) == 1000
    assert outline[:34] == original
    assert all(item.strip() for item in outline)
    assert _chapter_numbers(outline) == list(range(1, 1001))


def test_fixtures_are_desensitized():
    blob = json.dumps(EXPANDED, ensure_ascii=False) + json.dumps(
        AUDIT, ensure_ascii=False)
    for raw in ("陈默", "林甜甜", "顾长生", "都市异能·新书", "甜甜奶茶"):
        assert raw not in blob
    assert "样例项目" in blob
    assert "甲一" in blob


def test_fixture_passes_deterministic_checks():
    outline = [str(item) for item in EXPANDED["outline"]]
    timeline = EXPANDED["timeline"]
    characters = EXPANDED["characters"]
    prefix = [str(item) for item in ORIGINAL["outline"]]

    assert find_adjacent_duplicates(outline, threshold=0.4) == []
    assert check_timeline(timeline) == []
    assert check_characters(characters, outline=outline) == []
    assert check_titles(outline) == []

    gate = evaluate_gate(
        outline, timeline, characters, prefix_outline=prefix)
    assert gate.status == "pass"
    assert gate.blocking == []
    assert gate.checks["chapters"]["total"] == 1000
    assert gate.checks["chapters"]["empty"] == 0
    assert gate.checks["chapters"]["prefix_ok"] is True
    assert gate.checks["timeline"]["issues"] == 0


def test_audit_fixture_can_drive_dedup_targets():
    issues = AUDIT["issues"]
    assert len(issues) == 114
    assert {str(issue.get("severity")) for issue in issues} <= {"high", "medium"}
    targets = select_targets(issues, max_chapters=60)
    assert 1 <= len(targets) <= 60
    chapters = [int(target["chapter"]) for target in targets]
    assert chapters == sorted(chapters)
    assert all(35 <= chapter <= 1000 for chapter in chapters)


def test_full_chain_reproduces_on_empty_project(monkeypatch, tmp_path):
    outline = [str(item) for item in EXPANDED["outline"][:60]]
    timeline = [
        item for item in EXPANDED["timeline"]
        if 1 <= int(item.get("chapter") or 0) <= 60
    ]
    characters = EXPANDED["characters"]
    prefix = [str(item) for item in ORIGINAL["outline"]]

    db = SessionLocal()
    project = Project(title="C12 全链路样例")
    project.outline = outline
    project.plot_bible = {
        "characters": characters,
        "outline_agent": {"timeline": timeline},
    }
    db.add(project)
    db.commit()
    db.refresh(project)
    project_id = project.id
    db.close()

    # 1) 审计：假模型返回第 36、37 章两条问题。
    audit_reply = json.dumps({"issues": [
        {
            "chapter": 36, "type": "filler", "severity": "high",
            "reason": "本章没有推进主线",
            "evidence": "第36章：事件36推进",
            "fix": "换到旧仓库支线",
        },
        {
            "chapter": 37, "type": "semantic_duplicate", "severity": "high",
            "reason": "与上一章重复追问同一件事",
            "evidence": "第36章：事件36推进；第37章：事件37推进",
            "fix": "给出新决定",
        },
    ]}, ensure_ascii=False)
    monkeypatch.setattr(
        qa_jobs, "_load_provider", lambda _db: _Provider([audit_reply]))
    db = SessionLocal()
    audit_run = qa_jobs.create_qa_run(db, project_id, "audit", chapters=60)
    audit_run_id = audit_run.id
    db.close()
    qa_jobs.run_qa_audit_job(audit_run_id, project_id, {
        "from_chapter": 1,
        "to_chapter": 60,
        "chunk_size": 100,
        "overlap": 0,
        "severity": ["high", "medium"],
    })

    db = SessionLocal()
    run = db.get(OutlineRun, audit_run_id)
    project = db.get(Project, project_id)
    assert run is not None and run.status == "success"
    assert run.stage == "qa:audit:done"
    audit = project.plot_bible["outline_qa"]["last_audit"]
    assert [issue["chapter"] for issue in audit["issues"]] == [36, 37]
    db.close()

    # 2) 去重计划：假模型给两章各一条改写。
    dedup_reply = json.dumps({"events": [
        {
            "chapter": 36,
            "title": "旧仓库",
            "summary": (
                "戊五托人带来一张旧停车票，票背写着半单补全的地址；"
                "甲一没去殡仪馆，先绕到城北旧仓库，在货架底层找到一只没有编号的杯。"
            ),
        },
        {
            "chapter": 37,
            "title": "刻名杯",
            "summary": (
                "旧仓库的杯底刻着乙二的名字，甲一拍照留证；己六突然出现，"
                "说这只杯三年前就该销毁，劝他立刻把杯送回总店，否则记名会落到乙二头上。"
            ),
        },
    ]}, ensure_ascii=False)
    monkeypatch.setattr(
        qa_jobs, "_load_provider", lambda _db: _Provider([dedup_reply]))
    db = SessionLocal()
    plan_run = qa_jobs.create_qa_run(db, project_id, "dedup", chapters=60)
    plan_run_id = plan_run.id
    db.close()
    qa_jobs.run_qa_dedup_plan_job(plan_run_id, project_id, {
        "max_chapters": 10,
        "batch_size": 5,
        "context": 3,
        "prefix_chapters": 34,
    })

    db = SessionLocal()
    run = db.get(OutlineRun, plan_run_id)
    project = db.get(Project, project_id)
    assert run is not None and run.status == "success"
    plan = project.plot_bible["outline_qa"]["last_dedup_plan"]
    assert [row["chapter"] for row in plan["proposals"]] == [36, 37]
    proposals = {
        int(row["chapter"]): {
            "title": row["title"],
            "summary": row["summary"],
        }
        for row in plan["proposals"]
    }

    # 3) 应用改写：前缀保护 + 备份 + 单事务。
    result = apply_dedup_to_db(
        db,
        project_id,
        proposals,
        backup_dir=tmp_path,
        prefix_outline=prefix,
        prefix_chapters=34,
    )
    assert result["applied"] == [36, 37]
    assert result["chapters"] == 60
    assert result["backup"]
    assert pathlib.Path(result["backup"]).exists()

    # 4) 门禁：章数、前缀、空章、时间线全部不变。
    db.expire_all()
    project = db.get(Project, project_id)
    new_outline = [str(item) for item in project.outline]
    new_timeline = [
        item for item in (project.plot_bible.get("outline_agent") or {}).get("timeline") or []
        if isinstance(item, dict)
    ]
    assert len(new_outline) == 60
    assert new_outline[:34] == prefix
    assert all(item.strip() for item in new_outline)
    assert _chapter_numbers(new_outline) == list(range(1, 61))
    assert check_timeline(new_timeline) == []

    gate = evaluate_gate(
        new_outline, new_timeline, characters, prefix_outline=prefix)
    assert gate.status == "pass"
    assert gate.blocking == []
    assert gate.checks["chapters"]["prefix_ok"] is True
    db.close()


def test_test_engine_never_points_to_real_database():
    database = str(engine.url.database or "")
    assert database
    if database in (":memory:", ""):
        return
    resolved = pathlib.Path(database).resolve()
    assert resolved.name not in {"novel_dev.db", "novel_demo.db", "live_dev.db"}
    assert resolved != (BACKEND / "novel_dev.db").resolve()
