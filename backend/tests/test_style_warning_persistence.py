"""v2.1：style_warning 存储契约（R90 后：旧存储列已删除，读写都是桩）。

设计：设计记录。
覆盖：读接口形状（空 / 恒空 / 恒不截断）、append 不写库、端点注册、包导出。

R90：`projects.style_narrative` 列已随旧蒸馏引擎删除，告警历史没有落库目标；
`warning_store` 在不新增 DDL 的前提下改为桩。若产品还要历史，另建 `style_warnings` 表。

跑法：python tests/test_style_warning_persistence.py
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

PASS = 0
FAIL = 0
FAILED: list[str] = []


def check(label, got, want):
    global PASS, FAIL
    ok = got == want
    if ok:
        PASS += 1
    else:
        FAIL += 1
        FAILED.append(label)
    print(f"{'PASS' if ok else 'FAIL'}  {label}: got={got!r} want={want!r}")


# === 1. warning_store：桩语义 ===
print("\n=== 1. warning_store：读接口形状 + append 不写库 ===")
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db import Base
import app.models  # noqa
from app.models import Project
from app.style.warning_store import (
    append_style_warning, get_style_warnings, is_truncated,
    _MAX_HISTORY, _TRUNCATE_NOTICE_KEY,
)

engine = create_engine("sqlite:///:memory:", future=True)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine, future=True)
db = Session()
p = Project(title="t", genre="x", style="y", generation_length=800)
db.add(p); db.commit()

# 1a 空状态
check("空状态无 warn", get_style_warnings(p), [])
check("空状态未截断", is_truncated(p), False)

# 1b append 是 no-op：不抛错、也读不到
append_style_warning(db, p, segment_no=5, warn={
    "percentile": 99.0, "mean_abs_z": 1.5, "worst": [("句长CV", 0.3)],
    "message": "test 1"})
check("append 后仍为空（桩不存储）", get_style_warnings(p), [])
check("截断标记退役", is_truncated(p), False)

# 1c 旧存储列已从模型删除
check("Project 无 style_narrative 属性", getattr(p, "style_narrative", None), None)

# 1d 旧上限常量保留（供未来换存储复用）
check("_MAX_HISTORY 保留", _MAX_HISTORY, 500)
check("_TRUNCATE_NOTICE_KEY 保留", _TRUNCATE_NOTICE_KEY, "_truncated_at")
db.close()

# === 2. 端点 ===
print("\n=== 2. GET /api/projects/{id}/kg-v3/style-warnings ===")
from app.main import app


def _iter_route_paths(router, _depth=0):
    if _depth > 8:
        return
    for r in getattr(router, "routes", []) or []:
        rp = getattr(r, "path", "")
        if rp:
            yield rp
        sub = getattr(r, "original_router", None)
        if sub is not None:
            yield from _iter_route_paths(sub, _depth + 1)


routes = list(_iter_route_paths(app))
check("端点 /kg-v3/style-warnings 已注册",
      any("/kg-v3/style-warnings" in rp for rp in routes), True)

# === 3. 不破坏现有 style/__init__.py 导出 ===
print("\n=== 3. 导出检查 ===")
from app.style import append_style_warning as aw
from app.style import get_style_warnings as gw
from app.style import is_truncated as it
check("append_style_warning 导出", aw is not None, True)
check("get_style_warnings 导出", gw is not None, True)
check("is_truncated 导出", it is not None, True)


if FAILED:
    print(f"\n结果：{PASS} 通过 / {FAIL} 失败 -> {FAILED}")
    sys.exit(1)
print(f"\n结果：全部通过（{PASS} 断言）")
