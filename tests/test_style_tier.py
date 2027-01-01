"""文风蒸馏三档机制回归：tests/test_style_tier.py

## 要防的 bug（本项目今天已经踩过两次的同类形态）

**缓存键不区分变量 → 静默返回旧结果。** 具体到档位就是：

    用户在完整档（最贵的一档）跑完之后切到快速档 → narrative_fingerprint
    只按 source_ids + narrative_version 算，没变→ 旧档案被当成缓存命中 →
    直接把完整档的旧产出返回给用户。

用户「选了快速档」，拿到的还是完整档结果，**全程零报错**。

所以本文件最重要的断言是 `test_fingerprint_differs_by_tier`：tier 必须在指纹里。

## 2027-01-01 旧文风蒸馏引擎彻底删除后收缩

档位**配置层**（`app/style/tier_config.py`）与指纹（`app/style/content_hash.py`）
保留，继续被新引擎（`corpus_pipeline` / `dimension_discovery` 的 `chunk_call_count`）
复用；但旧蒸馏执行体（`extract_narrative_profile` / `project_narrative` /
`sample_chapters_for_tier` / `_build_character_name_index`）已不存在，因此删掉：
采样轴端到端、切档重算/缓存命中、默认档与完整档产出对照、快速档 LLM 调用量、
快速档产出维度、伪角色清洗强度、项目列档位读取、老档案无 tier 字段不被命中
共 11 条用例（含 `CountingProvider` / `_make_corpus` / `_make_project` 夹具）。

## 其余覆盖

- 三档的维度数 / 清洗强度配置**真的不同**（不是只改了标签）
- 不传 tier 时配置与完整档逐项一致（默认档不能破坏已验证过的行为）
- 未知档位必须报错而不是静默回落到默认档
- 落库列存在 + 迁移清单里有它（护栏 tests/test_schema_migration_completeness.py）
- **写入路径的档位校验**（前端工程师 frontend-tier-selector 实测发现的缺口：
  PATCH /api/projects/{id} 不校验 narrative_tier，任意字符串 200 落库）
"""
from __future__ import annotations

import os
import re
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Project  # noqa: E402
from app.style.content_hash import narrative_fingerprint  # noqa: E402
from app.style.narrative_dimensions import NARRATIVE_DIMENSIONS  # noqa: E402
from app.style.tier_config import (  # noqa: E402
    DEFAULT_TIER,
    TIER_BALANCED,
    TIER_FAST,
    TIER_FULL,
    TIER_REGISTRY,
    list_tiers,
    resolve_tier,
)


# ====================================================================
# fixtures / 工具
# ====================================================================


@pytest.fixture(autouse=True)
def _clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def test_three_tiers_registered_with_readable_names():
    assert set(TIER_REGISTRY) == {TIER_FULL, TIER_BALANCED, TIER_FAST}
    for key, tier in TIER_REGISTRY.items():
        assert tier.key == key
        assert tier.name, f"{key} 缺可读名字（前端要显示）"
        assert tier.description, f"{key} 缺一句话说明（前端要显示）"

    names = [t.name for t in TIER_REGISTRY.values()]
    assert len(set(names)) == 3, f"三档名字必须互不相同：{names}"


def test_dimension_axis_really_differs():
    """维度轴：完整/平衡全维度（18），快速档是 11 的真子集。"""
    full = TIER_REGISTRY[TIER_FULL]
    balanced = TIER_REGISTRY[TIER_BALANCED]
    fast = TIER_REGISTRY[TIER_FAST]

    assert full.dimension_count == 18
    assert balanced.dimension_count == 18
    assert fast.dimension_count == 11, (
        f"快速档维度数应为 11（18 − 7 个增量维度），实际 {fast.dimension_count}"
    )

    # 快速档必须是**真子集**，不是重排
    assert set(fast.dimensions) < set(full.dimensions)
    dropped = set(full.dimensions) - set(fast.dimensions)
    assert dropped == {
        "节拍序列", "潜台词模式", "幽默手法",
        "比喻与修辞", "用词偏好", "段落过渡", "语气正式度",
    }, dropped


def test_cleaning_and_normalization_axes_differ():
    """归一化 / 清洗强度轴：三档三档不同，且第一档最重。"""
    full = TIER_REGISTRY[TIER_FULL]
    balanced = TIER_REGISTRY[TIER_BALANCED]
    fast = TIER_REGISTRY[TIER_FAST]

    assert (full.normalize_character_names, balanced.normalize_character_names,
            fast.normalize_character_names) == (True, False, False)
    assert (full.fake_character_cleaning, balanced.fake_character_cleaning,
            fast.fake_character_cleaning) == ("full", "partial", "none")
    assert full.voice_mode == "targeted"
    assert balanced.voice_mode == "targeted"
    assert fast.voice_mode == "single_batch"


# ====================================================================
# 2.【重点】指纹必须含 tier
# ====================================================================


def test_fingerprint_differs_by_tier():
    """同一组 source_ids，tier 不同时指纹必须不同。

    这是整个档位机制的命门：指纹不含 tier → project_narrative 会把上一档的
    缓存当成命中返回，用户「选了快速档」却拿到完整档产出，且零报错。
    """
    ids = [1, 2]
    fps = {k: narrative_fingerprint(ids, k) for k in (TIER_FULL, TIER_BALANCED, TIER_FAST)}

    # 指纹里必须**显式带** tier key（不是靠别的字段间接区分）
    for key, fp in fps.items():
        assert fp.get("tier") == key, f"{key} 的指纹里没有 tier 字段：{fp}"

    # 三档两两不同
    assert fps[TIER_FULL] != fps[TIER_BALANCED]
    assert fps[TIER_FULL] != fps[TIER_FAST]
    assert fps[TIER_BALANCED] != fps[TIER_FAST]

    # tier_signature 也要跟着变（改了档位配置也要能失效缓存）
    sigs = {fp["tier_signature"] for fp in fps.values()}
    assert len(sigs) == 3, f"三档的 tier_signature 应互不相同：{sigs}"


def test_fingerprint_default_equals_full_tier():
    """不传 tier 的指纹 == 显式传 full 的指纹（默认档不能改老行为）。"""
    assert narrative_fingerprint([1]) == narrative_fingerprint([1], TIER_FULL)
    assert narrative_fingerprint([1]) == narrative_fingerprint([1], None)
    assert resolve_tier(None).key == DEFAULT_TIER == TIER_FULL


def test_fingerprint_still_normalizes_source_id_order():
    """旧语义不许丢：source_ids 顺序不同仍归一。"""
    assert narrative_fingerprint([1, 2]) == narrative_fingerprint([2, 1])


def test_default_tier_config_matches_full_tier_exactly():
    """默认档的**配置**与完整档逐项相同（不只是名字叫「完整」）。"""
    default = resolve_tier(None)
    full = TIER_REGISTRY[TIER_FULL]
    assert default.key == full.key
    assert default.sampling_mode == full.sampling_mode
    assert default.sample_ratio == full.sample_ratio
    assert default.fixed_chapters == full.fixed_chapters
    assert default.dimensions == full.dimensions
    assert default.normalize_character_names == full.normalize_character_names
    assert default.fake_character_cleaning == full.fake_character_cleaning
    assert default.voice_mode == full.voice_mode


def test_unknown_tier_raises_instead_of_silently_defaulting():
    """选了不存在的档位必须报错，不能悄悄跑成默认档。

    「静默回落默认档」和「静默返回上一档缓存」是同一族 bug：用户以为自己
    选到了 X，实际得到的是 Y，且没有任何提示。
    """
    with pytest.raises(ValueError, match="未知提炼档位"):
        resolve_tier("turbo")
    with pytest.raises(ValueError):
        narrative_fingerprint([1], "turbo")


def test_list_tiers_is_ordered_and_complete():
    """前端拿这份列表渲染选档：顺序固定、三档齐全、字段够用。"""
    tiers = list_tiers()
    assert [t["key"] for t in tiers] == [TIER_FULL, TIER_BALANCED, TIER_FAST]
    for t in tiers:
        assert t["name"] and t["description"]
        assert t["sampling_mode"] in {"percentage", "fixed_chapters"}
        assert isinstance(t["dimensions"], list) and t["dimensions"]
        assert t["dimension_count"] == len(t["dimensions"])


def test_list_tiers_exposes_relative_cost_hint():
    """耗时提示必须是**相对档位**，三档都不许出现具体分钟数。

    ## 为什么连完整档也禁

    内部计时记录里完整档只有**一处**：
    语料 2《 网文参考书丙 》833 章 → 采样 764 章 → 42 分钟。语料 1（603 章）
    那段**没有任何计时**，「64 分钟」在计时记录里零命中。

    曾把完整档写成「实测 603 章语料约 64 分钟」——那是把 brief 里的二手分钟数
    配上语料 1 的章数拼出来的组合，仓库里查不到出处，而且 603 章 64 分钟
    比 833 章 42 分钟还慢，与唯一的计时**直接矛盾**。

    界面上的耗时提示是对用户的时间承诺，不能挂在一个自相矛盾、且无出处的
    数字上。要加分钟数，必须先补一行带语料名+ 章数的计时记录。
    """
    hints = {t["key"]: t["cost_hint"] for t in list_tiers()}
    assert set(hints) == {TIER_FULL, TIER_BALANCED, TIER_FAST}
    assert all(hints.values()), "每档都要有耗时提示"
    # 三档一律不许出现「N 分钟」——包括完整档。
    for key, hint in hints.items():
        assert not re.search(r"\d+\s*分钟", hint), (
            f"{key} 的耗时提示里有具体分钟数，但仓库里没有带出处的实测记录：{hint}。"
            "要加分钟数，先在仓库里补一行「语料 X / N 章 / 实测 M 分钟」的计时记录。"
        )
    # 相对档位词要留着——这是从配置事实推导的，不会撒谎
    assert "最高" in hints[TIER_FULL]
    assert "最低" in hints[TIER_FAST]


def test_no_unverifiable_timing_numbers_in_tier_text():
    """三档的对外文案里不得出现无出处的计时数字。

    比上一条更宽：连「64 分钟」这种**没有数字紧跟「分钟」**的写法也一并挡住
    （比如「一小时量级」这种含糊表述同样没有实测支撑）。

    出处文档 `docs/style-distillation-tiers.md` 已在 68181ea「设计文档与
    reports 移出仓库」中移出仓库，仓库内不再有任何可核对的计时记录。因此口径
    收紧为：**三档文案一律不出现分钟数**——没有出处就不许写数字，而不是
    「去 docs 里查」。要恢复分钟数，先把带语料名 + 章数的计时记录放回仓库。
    """
    for t in list_tiers():
        for field in ("cost_hint", "description", "name"):
            text = t[field]
            for minutes in re.findall(r"(\d+)\s*分钟", text):
                assert False, (
                    f"档位 {t['key']} 的 {field} 出现「{minutes} 分钟」，"
                    "但仓库里已无可核对的计时记录（docs 已移出仓库）"
                )
            # 章数 + 分钟数的组合最危险：看起来最像实测，最容易是拼出来的
            assert not re.search(r"\d+\s*章[^。；)）]*\d+\s*分钟", text), (
                f"档位 {t['key']} 的 {field} 同时出现章数和分钟数，"
                f"疑似把不同来源的数字拼在一起：{text}"
            )


def test_cost_hint_key_must_exist_for_every_tier():
    """新增档位时忘了写 _COST_HINTS，必须响亮地失败而不是静默给错提示。"""
    from app.style import tier_config as tier_mod

    assert set(tier_mod._COST_HINTS) == set(tier_mod.TIER_REGISTRY), (
        "新增档位后 _COST_HINTS 必须同步补一项，否则 to_public_dict 会 KeyError"
    )


# ====================================================================
# 7. 落库：列存在 + 迁移清单里有
# ====================================================================


def test_narrative_tier_column_exists_on_project():
    """Project.narrative_tier 必须真实存在（不是只写在 models 的注释里）。"""
    cols = {c.name for c in Project.__table__.columns}
    assert "narrative_tier" in cols


def test_narrative_tier_in_migration_list():
    """迁移清单护栏：漏加 = 老库 SELECT projects.* 直接炸。"""
    import app.db as db_mod

    src = open(db_mod.__file__, encoding="utf-8").read()
    assert '("projects", "narrative_tier"' in src, (
        "db.py 的 migrations 清单里没有 projects.narrative_tier —— "
        "已存在的库升级后 SELECT 会 no such column"
    )


def test_narrative_tier_round_trips_through_db():
    """档位能存进去也能读回来（用户选档是项目级偏好）。"""
    db = SessionLocal()
    try:
        proj = Project(title="落库测试", target_length=5000, mode="quick",
                       status="created", narrative_tier=TIER_FAST)
        db.add(proj)
        db.commit()
        db.refresh(proj)
        assert proj.narrative_tier == TIER_FAST

        db.expire_all()
        reread = db.get(Project, proj.id)
        assert reread.narrative_tier == TIER_FAST
    finally:
        db.close()


def test_narrative_dimensions_unchanged_by_tier_work():
    """档位机制不许改动全局维度清单（全维度档依赖它仍是 18）。"""
    assert len(NARRATIVE_DIMENSIONS) == 18
    assert TIER_REGISTRY[TIER_FULL].dimensions == tuple(NARRATIVE_DIMENSIONS)
    assert TIER_REGISTRY[TIER_BALANCED].dimensions == tuple(NARRATIVE_DIMENSIONS)
    assert len(NARRATIVE_DIMENSIONS) == len(TIER_REGISTRY[TIER_FULL].dimensions)


# ====================================================================
# 9. 写入路径校验（PATCH /api/projects/{id}）
# ====================================================================
#
# 缺口来源：前端工程师 frontend-tier-selector 在 fa410d0 实测发现——
# `PATCH /api/projects/{id}` 逐字段 setattr，不校验 narrative_tier，
# 任意字符串都 200 并落库；旧 `build-narrative` 同步入口已随旧引擎收口删除，
# 现在非法档位只在真正发起后台提炼时才会 400。
#
# 这里只钉 PATCH 的宽松语义（不因未知档位拒绝整次更新）。


@pytest.fixture
def api_client():
    """TestClient（走真实路由 + 真实校验层，不 mock 掉校验）。"""
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        yield client


@pytest.mark.parametrize("tier", [TIER_FULL, TIER_BALANCED, TIER_FAST])
def test_patch_accepts_valid_tiers(api_client, tier):
    """合法档位照常写入并回显。"""
    resp = api_client.post("/api/projects", json={
        "title": "档位校验测试", "target_length": 5000, "mode": "quick",
    })
    assert resp.status_code == 200, resp.text
    pid = resp.json()["id"]

    resp = api_client.patch(f"/api/projects/{pid}", json={"narrative_tier": tier})
    assert resp.status_code == 200, resp.text
    assert resp.json()["narrative_tier"] == tier


def test_patch_rejects_invalid_tier_with_400(api_client):
    """核心回归：非法档位必须 400，且**不能落库**。

    变异检查目标：把 patch_project 里的 resolve_tier 校验删掉 → 本测试转红。
    """
    resp = api_client.post("/api/projects", json={
        "title": "档位校验测试", "target_length": 5000, "mode": "quick",
    })
    pid = resp.json()["id"]

    resp = api_client.patch(f"/api/projects/{pid}", json={"narrative_tier": "nope"})
    assert resp.status_code == 400, (
        f"非法档位应回400，实际 {resp.status_code}；body={resp.text[:200]}"
    )
    assert "档位" in resp.json().get("detail", ""), resp.text

    # 更要紧的：不能只回400 而把脏值写进库
    reread = api_client.get(f"/api/projects/{pid}").json()
    assert reread["narrative_tier"] is None, (
        f"非法档位被落库了：{reread['narrative_tier']!r}"
    )


def test_patch_allows_clearing_tier_with_null(api_client):
    """null 表示「回到未选= 默认完整档」，必须允许（否则用户无法清空偏好）。"""
    resp = api_client.post("/api/projects", json={
        "title": "档位校验测试", "target_length": 5000, "mode": "quick",
    })
    pid = resp.json()["id"]

    api_client.patch(f"/api/projects/{pid}", json={"narrative_tier": TIER_FAST})
    resp = api_client.patch(f"/api/projects/{pid}", json={"narrative_tier": None})
    assert resp.status_code == 200, resp.text
    assert resp.json()["narrative_tier"] is None


def test_patch_invalid_tier_does_not_leak_other_fields(api_client):
    """档位非法时整条 patch 都不该落库（不部分写入）。"""
    resp = api_client.post("/api/projects", json={
        "title": "原始标题", "target_length": 5000, "mode": "quick",
    })
    pid = resp.json()["id"]

    api_client.patch(
        f"/api/projects/{pid}",
        json={"narrative_tier": "turbo", "genre": "悬疑"},
    )
    reread = api_client.get(f"/api/projects/{pid}").json()
    assert reread["genre"] is None, (
        f"档位非法时不该顺带写入其它字段：genre={reread['genre']!r}"
    )


def test_tiers_endpoint_lists_all_three_over_http(api_client):
    """前端选档依赖这个端点（frontend-tier-selector 的 UI 直接渲染它）。"""
    resp = api_client.get("/api/projects/narrative-tiers")
    assert resp.status_code == 200, (
        f"档位清单端点 404/422？（静态路由被 /{project_id} 抢走了）：{resp.text[:200]}"
    )
    body = resp.json()
    assert body["default"] == TIER_FULL
    assert [t["key"] for t in body["tiers"]] == [TIER_FULL, TIER_BALANCED, TIER_FAST]
