"""style_warning 存储契约（R90 后：段级历史落新表 `style_warnings`）。

覆盖：
- 新表由 `Base.metadata.create_all` 自动建出（不手写 CREATE TABLE），
  且服务启动路径 `ensure_schema()` 在临时库上同样建得出；
- append → 读：按 `segment_no` 倒序、9 字段齐全、同段号按 id 倒序、`limit`；
- 每项目上限裁剪：`_MAX_HISTORY` 缩小到 3 的规模测试 + **真实 501 条 → 剩 500**；
- `is_truncated` 判定（含与旧语义的差别）；
- 落库失败不抛、rollback 后 session 仍可用；
- `GET /kg-v3/style-warnings` 返回 `{warnings, total, truncated}` 且**非空**；
- `app.style` 导出保持、旧 `projects.style_narrative` 列未被恢复。

R90 后旧桩（append no-op / 读恒空）已退役；本脚本按真实表断言。
跑法：python tests/test_style_warning_persistence.py
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime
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


# === 1. 新表由 create_all 建出（不手写 DDL） ===
print("\n=== 1. 新表由 Base.metadata.create_all 建出 ===")
import shutil  # noqa: E402

from sqlalchemy import create_engine, func, inspect, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import Base  # noqa: E402
import app.models  # noqa: F401,E402  (确保模型注册进 Base.metadata)
from app.models import Project, StyleWarning  # noqa: E402
import app.style.warning_store as ws  # noqa: E402

engine = create_engine("sqlite:///:memory:", future=True)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine, future=True)
db = Session()

EXPECTED_COLUMNS = {
    "id", "project_id", "segment_no", "generation_id", "payload", "created_at",
}
insp = inspect(engine)
check("create_all 建出 style_warnings 表",
      "style_warnings" in set(insp.get_table_names()), True)
check("StyleWarning.__tablename__", StyleWarning.__tablename__, "style_warnings")
check("style_warnings 字段",
      {c["name"] for c in insp.get_columns("style_warnings")}, EXPECTED_COLUMNS)
check("project_id 有索引",
      "project_id" in [c for idx in insp.get_indexes("style_warnings")
                       for c in (idx.get("column_names") or [])], True)

# 服务启动路径 `init_db() → ensure_schema() → Base.metadata.create_all`：
# 在**临时库**上真跑一遍，证明真实库下次启动会由 create_all 自动建表。
tmpdir = tempfile.mkdtemp(prefix="style_warn_schema_")
tmp_engine = create_engine(
    "sqlite:///" + (Path(tmpdir) / "schema.db").as_posix(), future=True)
try:
    from app.db import ensure_schema  # noqa: E402

    ensure_schema(target_engine=tmp_engine)
    check("ensure_schema（服务启动路径）建出 style_warnings",
          "style_warnings" in set(inspect(tmp_engine).get_table_names()), True)
finally:
    tmp_engine.dispose()
    shutil.rmtree(tmpdir, ignore_errors=True)


def fresh_project(title="t") -> Project:
    p = Project(title=title, genre="x", style="y", generation_length=800)
    db.add(p)
    db.commit()
    return p


WARN_A = {
    "percentile": 99.0,
    "mean_abs_z": 2.5,
    # 7 个 (特征名, 偏离值)：旧口径只落前 5 个**特征名**。
    "worst": [(f"f{i}", 0.1 * i) for i in range(1, 8)],
    "message": "m-5",
    "bucket": "long",
    "scale_ratio": 2.0,
    "chars": 1200,
}
PAYLOAD_KEYS = sorted([
    "segment_no", "generated_at", "percentile", "mean_abs_z",
    "worst_features", "warn_message", "bucket", "scale_ratio", "chars",
])

# === 2. append → 读：倒序 + 字段齐全 ===
print("\n=== 2. append → 读：倒序 + 字段齐全 ===")
p = fresh_project()
check("空状态无 warn", ws.get_style_warnings(db, p), [])
check("空状态未截断", ws.is_truncated(db, p), False)

ws.append_style_warning(db, p, segment_no=5, warn=WARN_A, generation_id=77)
ws.append_style_warning(db, p, segment_no=2, warn={**WARN_A, "message": "m-2"})
ws.append_style_warning(db, p, segment_no=9, warn={**WARN_A, "message": "m-9"})

history = ws.get_style_warnings(db, p)
check("条数", len(history), 3)
check("segment_no 倒序", [e["segment_no"] for e in history], [9, 5, 2])
check("字段齐全（9 个）", sorted(history[0]), PAYLOAD_KEYS)
seg5 = history[1]
check("worst_features 取前 5 个特征名",
      seg5["worst_features"], ["f1", "f2", "f3", "f4", "f5"])
check("percentile", seg5["percentile"], 99.0)
check("mean_abs_z", seg5["mean_abs_z"], 2.5)
check("warn_message", seg5["warn_message"], "m-5")
check("bucket", seg5["bucket"], "long")
check("scale_ratio", seg5["scale_ratio"], 2.0)
check("chars", seg5["chars"], 1200)
check("generated_at 可解析且带时区",
      datetime.fromisoformat(seg5["generated_at"]).tzinfo is not None, True)
check("limit 只取最近 1 条",
      [e["segment_no"] for e in ws.get_style_warnings(db, p, limit=1)], [9])
check("未截断（3 < 500）", ws.is_truncated(db, p), False)

row = db.execute(
    select(StyleWarning).where(
        StyleWarning.project_id == p.id, StyleWarning.segment_no == 5)
).scalars().one()
check("generation_id 落库", row.generation_id, 77)
check("payload 是 JSON dict", isinstance(row.payload, dict), True)
check("created_at 非空", row.created_at is not None, True)

# === 3. 同段号按 id 倒序 ===
print("\n=== 3. 同段号按 id 倒序（重生成/补跑，新的在前）===")
p_same = fresh_project("same")
ws.append_style_warning(db, p_same, 7, {**WARN_A, "message": "first"})
ws.append_style_warning(db, p_same, 7, {**WARN_A, "message": "second"})
same = ws.get_style_warnings(db, p_same)
check("同段号条数", len(same), 2)
check("同段号按 id 倒序", [e["warn_message"] for e in same], ["second", "first"])

# === 4. 上限：_MAX_HISTORY 缩小到 3 ===
print("\n=== 4. 每项目上限（_MAX_HISTORY 缩到 3）===")
old_cap = ws._MAX_HISTORY
ws._MAX_HISTORY = 3
try:
    p_cap = fresh_project("cap")
    for seg in range(1, 6):
        ws.append_style_warning(db, p_cap, seg, {**WARN_A, "message": f"m-{seg}"})
    cap_history = ws.get_style_warnings(db, p_cap)
    check("裁剪后条数=3", len(cap_history), 3)
    check("保留最近 3 段", [e["segment_no"] for e in cap_history], [5, 4, 3])
    remaining = db.execute(
        select(StyleWarning.segment_no).where(StyleWarning.project_id == p_cap.id)
    ).scalars().all()
    check("库里只剩 3 行且最旧被删", set(remaining), {3, 4, 5})
    check("已达上限 → truncated True", ws.is_truncated(db, p_cap), True)
finally:
    ws._MAX_HISTORY = old_cap

# === 5. 真实上限：501 条 → 剩 500 ===
print("\n=== 5. 真实上限：501 条 append → 只留最近 500 ===")
p500 = fresh_project("real-cap")
for seg in range(1, 502):
    ws.append_style_warning(db, p500, seg, {"percentile": 99.0,
                                            "message": f"m-{seg}"})
check("501 条后只剩 500", len(ws.get_style_warnings(db, p500)), 500)
check("保留 501/500 两段（最旧的 seg=1 被删）",
      [e["segment_no"] for e in ws.get_style_warnings(db, p500, limit=2)], [501, 500])
check("真实 500 条 → truncated True", ws.is_truncated(db, p500), True)
check("表内行数=500", db.execute(
    select(func.count()).select_from(StyleWarning)
    .where(StyleWarning.project_id == p500.id)).scalar_one(), 500)
check("seg=1 已删除", db.execute(
    select(StyleWarning.segment_no).where(
        StyleWarning.project_id == p500.id, StyleWarning.segment_no == 1)
).first(), None)
check("_MAX_HISTORY 恢复为 500", ws._MAX_HISTORY, 500)

# === 6. 落库失败不抛 + rollback 后可继续 ===
print("\n=== 6. 落库失败不抛（生成主流程不能被拖垮）===")
p_fail = fresh_project("fail")
orig_payload = ws._payload


def _boom(*args, **kwargs):
    raise RuntimeError("boom")


ws._payload = _boom
try:
    try:
        ws.append_style_warning(db, p_fail, 1, {"percentile": 99.0})
        raised = False
    except Exception:  # noqa: BLE001
        raised = True
    check("落库失败不向外抛", raised, False)
    check("失败时没落库", ws.get_style_warnings(db, p_fail), [])
finally:
    ws._payload = orig_payload

ws.append_style_warning(db, p_fail, 1, {"percentile": 99.0, "message": "after"})
check("rollback 后 session 仍可用", len(ws.get_style_warnings(db, p_fail)), 1)

# === 7. 路由：真实数据 + 返回形状 ===
print("\n=== 7. GET /api/projects/{id}/kg-v3/style-warnings ===")
from app.main import app  # noqa: E402
from app.routers.kg_v3 import get_style_warnings as route_read  # noqa: E402

payload = route_read(project_id=p.id, db=db)
check("路由返回 keys", sorted(payload), ["total", "truncated", "warnings"])
check("路由 warnings 非空", len(payload["warnings"]), 3)
check("路由 total", payload["total"], 3)
check("路由 warnings 与读接口一致",
      payload["warnings"], ws.get_style_warnings(db, p))
check("路由 truncated=False", payload["truncated"], False)

ws._MAX_HISTORY = 3
try:
    payload_cap = route_read(project_id=p_cap.id, db=db)
finally:
    ws._MAX_HISTORY = old_cap
check("路由 truncated=True（已达上限）", payload_cap["truncated"], True)
check("路由 total=3", payload_cap["total"], 3)

routes = [r.path for r in app.routes]
check("端点 /kg-v3/style-warnings 已注册",
      any("/kg-v3/style-warnings" in rp for rp in routes), True)

# === 8. 导出 / 旧列 / 常量 ===
print("\n=== 8. 导出检查 ===")
from app.style import (  # noqa: E402
    append_style_warning as aw,
    get_style_warnings as gw,
    is_truncated as it,
)

check("append_style_warning 导出", aw is ws.append_style_warning, True)
check("get_style_warnings 导出", gw is ws.get_style_warnings, True)
check("is_truncated 导出", it is ws.is_truncated, True)
check("Project 无 style_narrative（R90 未恢复旧列）",
      getattr(p, "style_narrative", None), None)
check("旧截断标记常量已退役", hasattr(ws, "_TRUNCATE_NOTICE_KEY"), False)

db.close()

if FAILED:
    print(f"\n结果：{PASS} 通过 / {FAIL} 失败 -> {FAILED}")
    sys.exit(1)
print(f"\n结果：全部通过（{PASS} 断言）")
