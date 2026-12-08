"""`_confidence_from_evidence` 的类型容错回归。

## 为什么单独一个文件

这个函数是 `/qa`、`/diagnose`、`/analyze-logs`、`/audit-*` 共用的置信度口径。
它有一个**只在真实请求里才暴露**的缺陷：

`Evidence.score` 在 SQLite 上是 `String(16)` 列（见 `models.py` 注释），
`commit + refresh` 之后读回的是**字符串**。旧实现直接 `sum(r.score)`，
于是真实请求会抛

    TypeError: unsupported operand type(s) for +: 'int' and 'str'

而既有测试全都没暴露它 —— 因为它们在 `commit` 之前就读（内存里还是 float）。
所以这里必须**先 commit + refresh 再读**，否则测的仍是内存态，等于没测。

## 守什么

1. 字符串 score 不抛错，且按数值参与平均；
2. 单行 score 坏掉（None / 非数字串）只按 0 计，其余行照常参与；
3. 行数加成与上限口径不变（<= 3 行无加成，>= 5 行加满 0.2，封顶 1.0）。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db import Base  # noqa: E402
from app.models import AgentRun, Evidence, Project  # noqa: E402
from app.routers.assistant_shared import (  # noqa: E402
    _confidence_from_evidence,
    evidence_rows_to_dicts,
)


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def run_id(db_session) -> int:
    proj = Project(title="置信度口径测试", target_length=5000, mode="quick")
    db_session.add(proj)
    db_session.commit()
    db_session.refresh(proj)
    run = AgentRun(project_id=proj.id, status="running", request_hash="0" * 64)
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run.id


def _persist(db, run_id: int, scores: list) -> list[Evidence]:
    """落库并 refresh —— 必须走这一步，score 才会以字符串形态读回。"""
    rows = [
        Evidence(run_id=run_id, kind="segment", source="generation",
                 ref_id=str(i), snippet=f"片段 {i}", score=s)
        for i, s in enumerate(scores)
    ]
    db.add_all(rows)
    db.commit()
    for r in rows:
        db.refresh(r)
    return rows


def test_string_scores_do_not_raise_and_average_numerically(db_session, run_id):
    """SQLite 读回的字符串 score 必须能参与平均（旧实现这里抛 TypeError）。"""
    rows = _persist(db_session, run_id, [0.8, 0.6, 0.4])
    # 前提校验：确认读回的确实是字符串，否则这条测试等于没测到目标缺陷。
    assert all(isinstance(r.score, str) for r in rows), (
        f"score 读回类型不是 str，测试前提不成立：{[type(r.score) for r in rows]}"
    )

    conf = _confidence_from_evidence(rows)

    # 均分 0.6，3 行无加成 → 0.6
    assert conf == pytest.approx(0.6, abs=1e-6)


def test_broken_score_counts_as_zero_without_killing_the_rest(db_session, run_id):
    """单行 score 坏掉只按 0 计，不能让整次问答 500。"""
    rows = _persist(db_session, run_id, [0.9, "not-a-number", 0.9])
    conf = _confidence_from_evidence(rows)
    # (0.9 + 0 + 0.9) / 3 = 0.6
    assert conf == pytest.approx(0.6, abs=1e-6)


def test_row_count_bonus_and_ceiling_unchanged(db_session, run_id):
    """行数加成口径不变：3 行无加成、5 行加满 0.2、总分封顶 1.0。"""
    three = _persist(db_session, run_id, [1.0, 1.0, 1.0])
    assert _confidence_from_evidence(three) == pytest.approx(1.0, abs=1e-6)

    five = _persist(db_session, run_id, [0.9] * 5)
    # 均分 0.9 + 加成 0.2 → 1.0（封顶）
    assert _confidence_from_evidence(five) == pytest.approx(1.0, abs=1e-6)


def test_no_evidence_returns_floor(db_session):
    """没有 evidence 时返回 0.1（不是 0，也不是抛错）。"""
    assert _confidence_from_evidence([]) == pytest.approx(0.1, abs=1e-6)


# ====================================================================
# 出参转换：`evidence_rows_to_dicts` 的 score 容错
# ====================================================================
#
# 与 `_confidence_from_evidence` 是同一类缺陷的两个出口：`Evidence.score`
# 是 `String(16)` 且 `nullable=True`，真实数据里可能是 NULL。旧实现直接
# `float(r.score)`，`None` 抛 TypeError、坏字符串抛 ValueError —— 而它有
# 8 处调用（/qa、/diagnose、/analyze-logs、/audit-*、/clean-corpus），
# 任何一行坏值都会让整个响应 500。


def test_evidence_dicts_tolerate_null_score(db_session, run_id):
    """score 为 NULL 时出参给 0.0，不抛 TypeError。"""
    rows = _persist(db_session, run_id, [None])
    assert rows[0].score is None, "前提不成立：score 没有以 NULL 读回"

    out = evidence_rows_to_dicts(rows)

    assert out[0]["score"] == 0.0
    assert isinstance(out[0]["score"], float)


def test_evidence_dicts_tolerate_broken_score(db_session, run_id):
    """score 是坏字符串时出参给 0.0，不抛 ValueError。"""
    rows = _persist(db_session, run_id, ["n/a"])
    out = evidence_rows_to_dicts(rows)
    assert out[0]["score"] == 0.0


def test_evidence_dicts_keep_good_scores_and_other_fields(db_session, run_id):
    """好值照常转 float；其余字段原样带出（坏值不能污染整行）。"""
    rows = _persist(db_session, run_id, [0.75, None, "0.25"])
    out = evidence_rows_to_dicts(rows)

    assert [item["score"] for item in out] == [0.75, 0.0, 0.25]
    assert out[0]["kind"] == "segment"
    assert out[0]["source"] == "generation"
    assert out[0]["ref_id"] == "0"
    assert out[0]["snippet"] == "片段 0"


def test_confidence_and_dicts_share_the_same_tolerance(db_session, run_id):
    """两个出口必须同口径：同一批行，坏值都按 0 计。"""
    rows = _persist(db_session, run_id, [0.9, None, 0.9])
    # 出参：坏值 0.0
    assert [i["score"] for i in evidence_rows_to_dicts(rows)] == [0.9, 0.0, 0.9]
    # 置信度：(0.9 + 0 + 0.9) / 3 = 0.6
    assert _confidence_from_evidence(rows) == pytest.approx(0.6, abs=1e-6)
