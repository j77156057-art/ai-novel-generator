"""文风告警的存储契约（R90 后：旧存储列已删除，读写都是桩）。

覆盖：读接口形状（空状态 / 恒空 / 恒不截断）、append 不写库、端点已注册、
`app.style` 导出不变。

R90 背景：`projects.style_narrative` 列已随旧蒸馏引擎删除（真实库全表 NULL、
零写入方），告警历史的落库目标不存在了。`warning_store` 按「不新增 DDL」口径
改为桩；若产品还要段级告警历史，需要另建 `style_warnings` 表（见模块 docstring）。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))


def _fresh_project():
    """每个用例一套干净的内存库 + 一个项目。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base
    import app.models  # noqa: F401
    from app.models import Project

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    p = Project(title="t", genre="x", style="y", generation_length=800)
    db.add(p)
    db.commit()
    return db, p


def test_warning_store_empty_state():
    from app.style.warning_store import get_style_warnings, is_truncated

    db, p = _fresh_project()
    assert get_style_warnings(p) == [], "没有存储 → 空列表"
    assert is_truncated(p) is False, "没有存储 → 恒 False"
    db.close()


def test_append_style_warning_is_a_noop():
    """append 不再落库（旧存储列已删除）：读回来仍是空，且绝不抛错。"""
    from app.style.warning_store import append_style_warning, get_style_warnings

    db, p = _fresh_project()
    warn1 = {
        "percentile": 99.0,
        "mean_abs_z": 1.5,
        "worst": [("句长CV", 0.3), ("比喻密度", 0.2)],
        "message": "test 1",
    }
    append_style_warning(db, p, segment_no=5, warn=warn1)
    assert get_style_warnings(p) == [], "append 之后仍然读不到（桩，不存储）"
    db.close()


def test_warning_store_does_not_touch_project_column():
    """项目上不再有 `style_narrative` 属性（列已删除），也没有任何列被写脏。"""
    from app.style.warning_store import append_style_warning

    db, p = _fresh_project()
    assert getattr(p, "style_narrative", None) is None, \
        "R90：Project.style_narrative 列已删除"
    append_style_warning(db, p, segment_no=5, warn={"percentile": 99.0})
    assert getattr(p, "style_narrative", None) is None, "桩不会创建/写回该属性"
    db.close()


def test_warning_store_truncation_flags_are_retired():
    """截断语义随存储一起退役：`is_truncated` 恒 False，常量保留以兼容调用点。"""
    from app.style.warning_store import (
        append_style_warning, get_style_warnings, is_truncated,
        _MAX_HISTORY, _TRUNCATE_NOTICE_KEY,
    )

    db, p = _fresh_project()
    for i in range(2, 2 + 3):
        append_style_warning(db, p, segment_no=i, warn={"percentile": 99.0})
    assert get_style_warnings(p) == []
    assert is_truncated(p) is False
    assert _MAX_HISTORY == 500, "旧上限常量保留，供未来换存储时复用"
    assert _TRUNCATE_NOTICE_KEY == "_truncated_at"
    db.close()


def test_style_warnings_endpoint_is_registered():
    from app.main import app

    routes = [r.path for r in app.routes]
    assert any("/kg-v3/style-warnings" in p for p in routes), "端点 /kg-v3/style-warnings 已注册"


def test_style_package_keeps_exports():
    from app.style import append_style_warning as aw
    from app.style import get_style_warnings as gw
    from app.style import is_truncated as it

    assert aw is not None, "append_style_warning 导出"
    assert gw is not None, "get_style_warnings 导出"
    assert it is not None, "is_truncated 导出"
