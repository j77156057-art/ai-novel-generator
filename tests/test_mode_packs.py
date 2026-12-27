# -*- coding: utf-8 -*-
"""模式工坊第一阶段：ModePack 协议 / 公式 / 运行时 / 自动模拟 / 生成 Agent / 存储。"""
from __future__ import annotations

import copy
import json

import pytest

from app.mode_packs import ModeRuntimeError, available_actions, build_xiuxian_pack, pack_play
from app.mode_packs.author import author_mode_pack
from app.mode_packs.demo import DEMO_PACK_ID
from app.mode_packs.engine import (
    build_writer_projection, compute_context, initial_state, render_snapshot,
    resolve_action,
)
from app.mode_packs.exchange import build_export
from app.mode_packs.expressions import FormulaError, check_formula, evaluate_formula
from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.store import ModePackStore
from app.mode_packs.validation import validate_pack_dict


def tiny_pack() -> dict:
    return {
        "schema_version": "mode-pack.v1",
        "id": "tiny-sim",
        "name": "微型试炼",
        "description": "用于测试协议与引擎的最小规则包。",
        "glyph": "微",
        "accent": "#166953",
        "mode": "numeric_sim",
        "groups": [{"id": "core", "label": "核心"}],
        "attributes": [
            {"id": "hp", "label": "气血", "group": "core", "initial": 10,
             "min": 0, "max": 20, "display": "bar"},
            {"id": "stamina", "label": "气力", "group": "core", "initial": 3,
             "min": 0, "max": 10, "display": "number"},
        ],
        "derived": [
            {"id": "power", "label": "战力", "group": "core",
             "formula": "hp + stamina * 2", "min": 0, "max": 100,
             "display": "number"},
        ],
        "actions": [
            {
                "id": "strike", "label": "出手", "description": "花气力伤气血。",
                "requirements": [{"when": "stamina >= 2", "message": "气力不足 2"}],
                "effects": [{"target": "stamina", "add": "-2"}],
                "outcomes": [{
                    "id": "hit", "label": "命中", "weight": "1",
                    "effects": [{"target": "hp", "add": "-3"}],
                    "flavor": "一拳到肉。",
                }],
            },
            {
                "id": "rest", "label": "休息", "description": "恢复气力与气血。",
                "effects": [
                    {"target": "stamina", "add": "2"},
                    {"target": "hp", "add": "1"},
                ],
            },
        ],
        "turn": {"label": "回合", "max_turns": 3},
        "endings": [
            {"id": "down", "title": "倒下", "tone": "bad", "when": "hp <= 0",
             "summary": "气血耗尽，试炼终止。"},
            {"id": "timeout", "title": "收工", "tone": "neutral", "when": "turn >= 3",
             "summary": "三个回合已满。"},
        ],
        "writer_projection": {
            "focus": ["hp", "power"], "max_events": 2,
            "instruction": "只依据投影事实叙事。",
        },
    }


def validate_or_raise(raw: dict):
    result = validate_pack_dict(raw)
    assert result.ok, result.errors
    assert result.pack is not None
    return result.pack


# ── 协议 / 演示包 ─────────────────────────────────────────────────────────

class TestDemoPack:
    def test_demo_has_20_to_30_grouped_attributes_and_derived(self):
        raw = build_xiuxian_pack()
        result = validate_pack_dict(raw)
        assert result.ok and not result.errors
        pack = result.pack
        assert pack is not None
        assert pack.schema_version == "mode-pack.v2"
        assert pack.id == DEMO_PACK_ID
        assert len(pack.groups) == 5
        assert 20 <= len(pack.attributes) <= 30
        assert len(pack.derived) == 6
        assert len(pack.attributes) + len(pack.derived) == 30
        # 每个组至少有基础属性；派生分布在天赋/修行/风险/宗门
        for group in pack.groups:
            assert any(a.group == group.id for a in pack.attributes)
        assert {d.group for d in pack.derived} == {
            "talent", "cultivation", "risk", "sect",
        }
        assert len(pack.actions) == 10
        assert len(pack.endings) == 6
        labels = {a.id: a.label for a in pack.attributes}
        assert labels["realm"] == "境界" and labels["lifespan"] == "寿元"
        assert "cultivation" in labels and "spirit_stones" in labels
        # v2：声明式自定义面板 + 权限（不授予脚本/网络/文件能力；内置包目前不挂钩子）
        assert pack.permissions.model_dump() == {
            "custom_panels": True, "rule_hooks": False, "scripts": False,
            "network": False, "filesystem": False,
        }
        assert [panel.id for panel in pack.panels] == ["path_overview", "body_mind"]
        assert pack.panels[0].style == "cards"
        assert pack.panels[1].style == "bars"
        assert "demonic_aura" not in pack.panels[1].metrics
        assert pack.hooks == []

    def test_initial_snapshot_covers_all_30_metrics_in_groups(self):
        pack = validate_or_raise(build_xiuxian_pack())
        snap = render_snapshot(pack, initial_state(pack))
        items = [item for group in snap["groups"] for item in group["items"]]
        assert len(items) == 30
        assert sum(1 for item in items if item["kind"] == "attribute") == 24
        assert sum(1 for item in items if item["kind"] == "derived") == 6
        assert snap["turn"] == 1 and snap["max_turns"] == 60
        assert snap["status"] == "active" and snap["ending"] is None
        realm = next(item for group in snap["groups"] for item in group["items"]
                     if item["id"] == "realm")
        assert realm["value_text"] == "炼气" and realm["display"] == "badge"
        # 基础属性 + 派生值都在快照里；派生不写回基础账本
        assert snap["derived_values"]["aptitude_score"] > 0
        assert "aptitude_score" not in snap["base_attributes"]
        # v2：快照带权限与自定义面板（面板值由引擎实时算，不是前端拼的）
        assert snap["permissions"]["custom_panels"] is True
        assert snap["permissions"]["scripts"] is False
        assert len(snap["panels"]) == 2
        overview = snap["panels"][0]
        assert overview["style"] == "cards" and len(overview["metrics"]) == 6
        by_id = {m["id"]: m for m in overview["metrics"]}
        assert by_id["realm"]["value_text"] == "炼气"
        assert by_id["cultivation_speed"]["kind"] == "derived" and by_id["cultivation_speed"]["value"] > 0
        body_mind = snap["panels"][1]
        assert body_mind["style"] == "bars"
        injury_metric = next(m for m in body_mind["metrics"] if m["id"] == "injury")
        assert injury_metric["ratio"] is not None and 0 <= injury_metric["ratio"] <= 1
        # 至少一个无条件动作永远可点；需要资源的动作初始不可用且给原因
        avail = {a["id"]: a for a in snap["actions"]}
        assert avail["meditate"]["available"] is True
        assert avail["breakthrough"]["available"] is False
        assert any("修为" in reason for reason in avail["breakthrough"]["reasons"])

    def test_no_forbidden_fields_and_reserved_names(self):
        raw = build_xiuxian_pack()
        raw["unknown_field"] = 1
        assert not validate_pack_dict(raw).ok
        raw = build_xiuxian_pack()
        raw["attributes"][0]["id"] = "turn"
        assert not validate_pack_dict(raw).ok

    def test_formula_dsl_and_safety(self):
        assert evaluate_formula("round(clamp(x * 1.5, 0, 10), 1)", {"x": 4}) == 6.0
        assert evaluate_formula("if(x >= 5, 10, 20)", {"x": 5}) == 10.0
        assert evaluate_formula("x if x > 2 else 7", {"x": 3}) == 3.0
        assert evaluate_formula("10 / 0 + 5", {}) == 5.0
        assert check_formula("x + y", {"x"}, "test") is not None
        assert check_formula("__import__('os').getcwd()", set(), "test") is not None
        with pytest.raises(FormulaError):
            evaluate_formula("missing + 1", {}, "test")
        assert check_formula("min(1, 2) + max(3, 4)", set(), "test") is None


class TestValidation:
    @pytest.mark.parametrize("mutate,needle", [
        (lambda p: p["attributes"][1].__setitem__("id", "hp"), "重复"),
        (lambda p: p["groups"][0].__setitem__("id", ""), "group"),
        (lambda p: p["actions"][0]["effects"][0].__setitem__("target", "power"), "派生"),
        (lambda p: p["actions"][0]["outcomes"][0].__setitem__("weight", "1 +"), "语法"),
        (lambda p: p["actions"][0]["requirements"][0].__setitem__("when", "stamina >= nope"), "nope"),
        (lambda p: p["endings"][0].__setitem__("when", "ghost > 0"), "ghost"),
        (lambda p: p["writer_projection"].__setitem__("focus", ["ghost"]), "focus"),
        (lambda p: p["actions"].append(copy.deepcopy(p["actions"][0])), "重复"),
        (lambda p: p["attributes"][0].__setitem__("display", "bar"), None),
    ])
    def test_rejects_bad_rule_shapes(self, mutate, needle):
        raw = tiny_pack()
        mutate(raw)
        result = validate_pack_dict(raw)
        if needle is None:
            assert result.ok  # 合法基线（bar 有 max）不误杀
        else:
            assert not result.ok
            assert any(needle in err for err in result.errors), result.errors

    def test_rejects_forward_derived_reference_and_nonpositive_weights(self):
        raw = tiny_pack()
        raw["derived"] = [
            {"id": "bad_order", "label": "乱序", "group": "core", "formula": "power + 1"},
            {"id": "power", "label": "战力", "group": "core", "formula": "hp + stamina"},
        ]
        result = validate_pack_dict(raw)
        # bad_order 引用尚未计算的 power → 未知变量
        assert not result.ok
        assert any("bad_order" in err and "power" in err for err in result.errors)

        raw = tiny_pack()
        raw["actions"][1]["outcomes"] = [{
            "id": "never", "label": "不可能", "weight": "0", "effects": [],
        }]
        # 第二个动作没有自身效果但 outcome 权重为 0；至少应报无有效结果
        result = validate_pack_dict(raw)
        assert not result.ok

    def test_rejects_non_finite_and_empty_groups(self):
        raw = tiny_pack()
        raw["attributes"][0]["initial"] = float("nan")
        assert not validate_pack_dict(raw).ok
        raw = tiny_pack()
        raw["groups"].append({"id": "empty", "label": "空组"})
        result = validate_pack_dict(raw)
        assert not result.ok and any("empty" in err for err in result.errors)


# ── 版本迁移 / 权限声明 / 自定义面板 / 局部规则钩子（v2）───────────────────

def _permissions(**caps: bool) -> dict:
    base = {"custom_panels": False, "rule_hooks": False, "scripts": False,
            "network": False, "filesystem": False}
    base.update(caps)
    return base


def _v1_demo() -> dict:
    raw = copy.deepcopy(build_xiuxian_pack())
    raw["schema_version"] = "mode-pack.v1"
    for key in ("permissions", "panels", "hooks"):
        raw.pop(key, None)
    return raw


def _legacy_demo_record() -> dict:
    """模拟第一阶段留在磁盘上的 mode-pack.v1 记录（旧 schema，无 permissions/panels/hooks）。"""
    raw = _v1_demo()
    return {
        "id": raw["id"], "revision": 1, "status": "enabled", "builtin": True,
        "created_at": "2026-12-27T00:00:00+00:00", "updated_at": "2026-12-27T00:00:00+00:00",
        "enabled_at": "2026-12-27T00:00:00+00:00",
        "generation": {"source": "builtin", "prompt": "v1 内置示范", "attempts": [],
                       "notes": ["旧版内置包"], "created_at": "2026-12-27T00:00:00+00:00"},
        "validation": {"ok": True, "errors": [], "warnings": []},
        "simulation": {"ok": True, "runs": 1},
        "pack": raw,
    }


class TestMigration:
    def test_v1_payload_migrates_to_v2_with_safe_defaults_without_mutating_input(self):
        v1 = _v1_demo()
        before = copy.deepcopy(v1)
        migrated = migrate_pack_payload(v1)
        assert v1 == before, "迁移不能就地修改调用方数据"
        assert migrated["schema_version"] == "mode-pack.v2"
        assert migrated["permissions"] == _permissions()
        assert "panels" not in migrated and "hooks" not in migrated
        assert migrated["id"] == v1["id"]
        assert len(migrated["attributes"]) == len(v1["attributes"])
        # 幂等：已是 v2 的包原样返回（深拷贝，不共享可变结构）
        again = migrate_pack_payload(migrated)
        assert again == migrated and again is not migrated
        again["name"] = "改副本"
        assert migrated["name"] != "改副本"

    def test_validate_auto_migrates_v1_and_preserves_rules(self):
        v1 = _v1_demo()
        result = validate_pack_dict(v1)
        assert result.ok and not result.errors and result.pack is not None
        pack = result.pack
        assert pack.schema_version == "mode-pack.v2"
        assert pack.permissions.model_dump() == _permissions()
        assert pack.panels == [] and pack.hooks == []
        # 玩法数据不变：24 基础 / 6 派生 / 10 动作 / 6 结局；自动模拟仍通过
        assert len(pack.attributes) == 24 and len(pack.derived) == 6
        assert len(pack.actions) == 10 and len(pack.endings) == 6
        report = simulate_pack(pack, runs=4, strategy="mixed")
        assert report["ok"] is True
        # 入参未迁移
        assert v1["schema_version"] == "mode-pack.v1" and "permissions" not in v1

    @pytest.mark.parametrize("mutate", [
        lambda p: p.__setitem__("schema_version", "mode-pack.v0"),
        lambda p: p.__setitem__("schema_version", "mode-pack.v99"),
        lambda p: p.pop("schema_version", None),
        lambda p: p.__setitem__("schema_version", 2),
    ])
    def test_missing_unknown_or_future_versions_are_rejected(self, mutate):
        raw = tiny_pack()
        mutate(raw)
        with pytest.raises(MigrationError):
            migrate_pack_payload(raw)
        result = validate_pack_dict(raw)
        assert not result.ok and result.pack is None
        assert any(("schema_version" in err or "版本" in err) for err in result.errors)

    def test_non_object_payload_rejected(self):
        for bad in ([], "mode-pack.v2", 3, None):
            with pytest.raises(MigrationError):
                migrate_pack_payload(bad)
            assert not validate_pack_dict(bad).ok

    def test_old_record_and_session_snapshot_migrate_on_read_without_rewriting_history(
            self, tmp_path):
        store = ModePackStore(tmp_path / "mode_packs")
        store.ensure_seeded()
        # 直接写一份旧版 v1 记录文件（绕过 put_record 的写入迁移），模拟第一阶段磁盘状态
        old_record = _legacy_demo_record()
        old_record["id"] = "legacy-v1-sim"
        old_record["pack"]["id"] = "legacy-v1-sim"
        store.packs_dir.mkdir(parents=True, exist_ok=True)
        (store.packs_dir / "legacy-v1-sim.json").write_text(
            json.dumps(old_record, ensure_ascii=False), encoding="utf-8")
        loaded = store.get_record("legacy-v1-sim")
        assert loaded is not None
        assert loaded["pack"]["schema_version"] == "mode-pack.v2"
        assert loaded["pack"]["permissions"] == _permissions()
        assert loaded["pack"].get("panels", []) == []
        assert loaded["pack"].get("hooks", []) == []
        listed = {r["id"]: r for r in store.list_records()}
        assert listed["legacy-v1-sim"]["pack"]["schema_version"] == "mode-pack.v2"
        # 磁盘上的历史文件不被 GET/读取悄悄改写
        on_disk = json.loads((store.packs_dir / "legacy-v1-sim.json").read_text(encoding="utf-8"))
        assert on_disk["pack"]["schema_version"] == "mode-pack.v1"

        # 旧存档快照：v1 pack_snapshot + 第一阶段状态；读档、行动都自动兼容迁移
        session_dir = store.sessions_dir / "p1"
        session_dir.mkdir(parents=True, exist_ok=True)
        old_session = {
            "id": 1, "project_id": 1, "pack_id": "legacy-v1-sim", "pack_revision": 1,
            "title": "旧版存档", "create_request_id": "legacy-create-1",
            "seed": 20261227, "created_at": "2026-12-27T00:00:00+00:00",
            "updated_at": "2026-12-27T00:00:00+00:00", "requests": {},
            "last_event": None, "pack_snapshot": old_record["pack"],
            "state": {
                "attrs": {a["id"]: float(a["initial"]) for a in old_record["pack"]["attributes"]},
                "turn": 1, "status": "active", "ending": None, "log": [],
            },
        }
        (session_dir / "s1.json").write_text(
            json.dumps(old_session, ensure_ascii=False), encoding="utf-8")
        view = pack_play.get_session(store, 1, 1)
        assert view["snapshot"]["schema_version"] == "mode-pack.v2"
        assert view["snapshot"]["permissions"] == _permissions()
        assert view["snapshot"]["panels"] == []
        assert view["snapshot"]["status"] == "active"
        acted = pack_play.apply_action(
            store, 1, 1, action_id="meditate", request_id="legacy-act-0001")
        assert acted["session"]["turn"] == 2
        assert acted["snapshot"]["log"][-1]["action_id"] == "meditate"
        assert acted["snapshot"]["log"][-1]["triggers"] == []
        # 历史存档文件里的 pack_snapshot 仍是 v1（只读迁移，不重写历史规则）
        rewritten = store.get_session(1, 1)
        assert rewritten["pack_snapshot"]["schema_version"] == "mode-pack.v1"
        # 旧记录也可被导出（导出时升级到 v2 且带安全默认权限）
        envelope = build_export(store, "legacy-v1-sim")
        assert envelope["pack"]["schema_version"] == "mode-pack.v2"
        assert envelope["pack"]["permissions"] == _permissions()


class TestPermissionsPanelsHooks:
    def test_default_permissions_are_safe_and_privileged_grants_are_rejected(self):
        base = validate_or_raise(tiny_pack())
        assert base.permissions.model_dump() == _permissions()
        for cap in ("scripts", "network", "filesystem"):
            raw = tiny_pack()
            raw["permissions"] = _permissions(**{cap: True})
            result = validate_pack_dict(raw)
            assert not result.ok
            assert any(cap in err for err in result.errors), result.errors
        raw = tiny_pack()
        raw["permissions"] = {**_permissions(), "arbitrary_code": True}
        assert not validate_pack_dict(raw).ok

    def test_panels_require_permission_and_bind_only_known_metrics(self):
        panel = {"id": "overview", "title": "本局总览", "subtitle": "只读",
                 "style": "cards", "metrics": ["hp", "power"], "footnote": "说明"}
        raw = tiny_pack()
        raw["panels"] = [panel]
        denied = validate_pack_dict(raw)
        assert not denied.ok and any("custom_panels" in err for err in denied.errors)
        raw["permissions"] = _permissions(custom_panels=True)
        ok = validate_pack_dict(raw)
        assert ok.ok and ok.pack is not None
        assert ok.pack.panels[0].metrics == ["hp", "power"]
        # 未知指标 / 重复指标 / 重复面板 id
        raw = tiny_pack()
        raw["permissions"] = _permissions(custom_panels=True)
        raw["panels"] = [{**panel, "metrics": ["hp", "ghost"]}]
        result = validate_pack_dict(raw)
        assert not result.ok and any("ghost" in err for err in result.errors)
        raw["panels"] = [{**panel, "metrics": ["hp", "hp"]}]
        result = validate_pack_dict(raw)
        assert not result.ok and any("重复" in err for err in result.errors)
        raw["panels"] = [panel, {**panel, "title": "另一块"}]
        result = validate_pack_dict(raw)
        assert not result.ok and any("overview" in err for err in result.errors)
        # 声明了权限但未使用 → 只提醒不阻断
        raw = tiny_pack()
        raw["permissions"] = _permissions(custom_panels=True)
        result = validate_pack_dict(raw)
        assert result.ok and any("未使用 panels" in w for w in result.warnings)

    def test_panel_snapshot_values_are_computed_by_engine_and_update(self):
        raw = tiny_pack()
        raw["permissions"] = _permissions(custom_panels=True)
        raw["panels"] = [
            {"id": "overview", "title": "总览", "style": "cards",
             "metrics": ["hp", "power", "stamina"]},
            {"id": "bars", "title": "气血条", "style": "bars",
             "metrics": ["hp", "stamina"]},
        ]
        pack = validate_or_raise(raw)
        state0 = initial_state(pack)
        snap0 = render_snapshot(pack, state0)
        assert snap0["permissions"]["custom_panels"] is True
        p0 = {p["id"]: p for p in snap0["panels"]}
        m0 = {m["id"]: m for m in p0["overview"]["metrics"]}
        assert m0["hp"]["value"] == 10.0 and m0["hp"]["value_text"] == "10"
        assert m0["power"]["kind"] == "derived" and m0["power"]["value"] == 16.0
        # cards 面板也带 ratio（供前端按需画条），bars 面板必有 ratio
        assert m0["hp"]["ratio"] == 0.5
        bars0 = {m["id"]: m for m in p0["bars"]["metrics"]}
        assert bars0["stamina"]["ratio"] == 0.3

        result = resolve_action(pack, state0, "strike", rng_seed="panel-seed")
        snap1 = render_snapshot(pack, result["state"])
        p1 = {p["id"]: p for p in snap1["panels"]}
        m1 = {m["id"]: m for m in p1["overview"]["metrics"]}
        assert m1["hp"]["value"] == 7.0
        assert m1["stamina"]["value"] == 1.0
        assert m1["power"]["value"] == 9.0  # 7 + 1*2：派生实时算，不是旧值缓存
        assert abs(m1["hp"]["ratio"] - 0.35) < 1e-6

    def test_hooks_require_permission_and_validate_formulas_and_effects(self):
        hook = {"id": "second_wind", "label": "回光返照", "on": "after_action",
                "when": "hp < 8", "effects": [{"target": "stamina", "add": "1"}],
                "message": "伤痛反而激起斗志。"}
        raw = tiny_pack()
        raw["hooks"] = [copy.deepcopy(hook)]
        denied = validate_pack_dict(raw)
        assert not denied.ok and any("rule_hooks" in err for err in denied.errors)
        raw["permissions"] = _permissions(rule_hooks=True)
        ok = validate_pack_dict(raw)
        assert ok.ok and ok.pack is not None and ok.pack.hooks[0].id == "second_wind"
        # 声明权限但未使用 hooks → 提醒不阻断
        raw_no_hooks = tiny_pack()
        raw_no_hooks["permissions"] = _permissions(rule_hooks=True)
        res = validate_pack_dict(raw_no_hooks)
        assert res.ok and any("未使用 hooks" in w for w in res.warnings)

        def bad(mutate, needle):
            raw = tiny_pack()
            raw["permissions"] = _permissions(rule_hooks=True)
            h = copy.deepcopy(hook)
            mutate(h)
            raw["hooks"] = [h]
            res = validate_pack_dict(raw)
            assert not res.ok, needle
            assert any(needle in err for err in res.errors), (needle, res.errors)

        bad(lambda h: h.__setitem__("when", "ghost > 1"), "ghost")
        bad(lambda h: h["effects"][0].__setitem__("target", "power"), "派生")
        bad(lambda h: h["effects"][0].__setitem__("target", "ghost"), "不存在")
        bad(lambda h: h["effects"][0].__setitem__("add", "1 +"), "语法")
        bad(lambda h: h.__setitem__("when", "__import__('os')"), "__import__")
        bad(lambda h: h.__setitem__("id", "Bad-Hook"), "hooks.0.id")
        bad(lambda h: h.__setitem__("on", "before_action"), "on")
        # 重复钩子 id
        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [copy.deepcopy(hook), {**copy.deepcopy(hook), "label": "重复"}]
        res = validate_pack_dict(raw)
        assert not res.ok and any("重复" in err for err in res.errors)
        # effects 不能为空（Pydantic 约束）
        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [{**copy.deepcopy(hook), "effects": []}]
        assert not validate_pack_dict(raw).ok

    def test_hook_runs_after_outcome_before_endings_and_is_visible_in_log_and_projection(self):
        hook = {"id": "second_wind", "label": "回光返照", "on": "after_action",
                "when": "hp < 8", "effects": [{"target": "stamina", "add": "1"}],
                "message": "伤痛反而激起斗志。"}
        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [copy.deepcopy(hook)]
        pack = validate_or_raise(raw)
        state = initial_state(pack)

        first = resolve_action(pack, state, "strike", rng_seed="hook-seed")
        second = resolve_action(pack, state, "strike", rng_seed="hook-seed")
        assert first == second
        # 动作 -2 气力、结果 -3 气血，然后钩子 +1 气力 → 气力 3→2（合并变化），气血 10→7
        assert first["state"]["attrs"] == {"hp": 7.0, "stamina": 2.0}
        event = first["event"]
        assert event["triggers"] == [{
            "id": "second_wind", "label": "回光返照", "on": "after_action",
            "message": "伤痛反而激起斗志。",
        }]
        assert "触发：回光返照：伤痛反而激起斗志。" in event["text"]
        changes = {item["id"]: item for item in event["changes"]}
        assert changes["hp"]["delta"] == -3.0
        assert changes["stamina"]["before"] == 3.0 and changes["stamina"]["after"] == 2.0
        assert changes["stamina"]["delta"] == -1.0
        assert first["ending"] is None
        # 钩子不进账本独立层，仍是基础属性；log 里带 triggers；写作投影包含钩子触发文本
        snap = render_snapshot(pack, first["state"])
        assert snap["log"][-1]["triggers"][0]["id"] == "second_wind"
        assert "回光返照" in snap["writer_projection"]["text"]
        # 条件不满足时不触发：休息后气血 11（不 < 8）
        rest = resolve_action(pack, state, "rest", rng_seed="x")
        assert rest["event"]["triggers"] == []
        assert "触发：" not in rest["event"]["text"]
        assert rest["state"]["attrs"]["hp"] == 11.0

    def test_hook_effect_clamps_and_hook_triggering_ending_is_checked_after_hooks(self):
        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [{
            "id": "overdraw", "label": "透支气力", "when": "hp <= 7",
            "effects": [{"target": "stamina", "add": "99"}],
            "message": "拼尽最后一丝气力。",
        }]
        pack = validate_or_raise(raw)
        state = initial_state(pack)
        result = resolve_action(pack, state, "strike", rng_seed="x")
        assert result["state"]["attrs"] == {"hp": 7.0, "stamina": 10.0}  # clamp 到 max=10
        changes = {item["id"]: item for item in result["event"]["changes"]}
        assert changes["stamina"]["after"] == 10.0 and changes["stamina"]["delta"] == 7.0

        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [{
            "id": "last_breath", "label": "油尽灯枯", "when": "hp <= 7",
            "effects": [{"target": "hp", "set": "0"}],
            "message": "最后一口气散了。",
        }]
        pack = validate_or_raise(raw)
        result = resolve_action(pack, initial_state(pack), "strike", rng_seed="x")
        assert result["state"]["attrs"]["hp"] == 0.0
        assert result["ending"]["id"] == "down"  # 钩子效果在结局判定前生效
        assert result["state"]["status"] == "ended"
        assert result["event"]["ended"] is True
        assert result["event"]["triggers"][0]["label"] == "油尽灯枯"
        assert "【结局：倒下】" in result["event"]["text"]

    def test_simulation_runs_enabled_hooks_without_anomalies(self):
        raw = tiny_pack()
        raw["permissions"] = _permissions(rule_hooks=True)
        raw["hooks"] = [{
            "id": "second_wind", "label": "回光返照", "when": "hp < 8",
            "effects": [{"target": "stamina", "add": "1"}],
            "message": "伤痛反而激起斗志。",
        }]
        pack = validate_or_raise(raw)
        report = simulate_pack(pack, runs=4, strategy="random")
        assert report["ok"] is True and report["completed_runs"] == 4
        assert report["anomalies"] == []
        all_events = [ev for sample in [report.get("sample_events") or []] for ev in sample]
        assert all("triggers" in ev for ev in all_events)


# ── 运行时 ─────────────────────────────────────────────────────────────────

class TestEngine:
    def test_initial_derived_and_action_availability(self):
        pack = validate_or_raise(tiny_pack())
        state = initial_state(pack)
        values = compute_context(pack, state)
        assert values["power"] == 16.0
        acts = {a["id"]: a for a in available_actions(pack, state)}
        assert acts["strike"]["available"] is True
        assert acts["rest"]["available"] is True
        state["attrs"]["stamina"] = 1
        acts = {a["id"]: a for a in available_actions(pack, state)}
        assert acts["strike"]["available"] is False
        assert acts["strike"]["reasons"] == ["气力不足 2"]
        assert acts["rest"]["available"] is True

    def test_resolve_action_is_deterministic_and_updates_turn_and_log(self):
        pack = validate_or_raise(tiny_pack())
        state = initial_state(pack)
        first = resolve_action(pack, state, "strike", rng_seed="seed-1")
        second = resolve_action(pack, state, "strike", rng_seed="seed-1")
        assert first["state"] == second["state"]
        assert first["event"] == second["event"]
        assert first["state"]["turn"] == 2
        assert first["state"]["attrs"] == {"hp": 7.0, "stamina": 1.0}
        assert first["event"]["action_id"] == "strike"
        assert first["event"]["outcome_id"] == "hit"
        assert first["event"]["changes"] == [
            {"id": "hp", "label": "气血", "unit": "", "before": 10.0, "after": 7.0, "delta": -3.0},
            {"id": "stamina", "label": "气力", "unit": "", "before": 3.0, "after": 1.0, "delta": -2.0},
        ]
        assert "气血 -3" in first["event"]["text"]
        # 原始 state 未被就地改写
        assert state["attrs"]["hp"] == 10.0 and state["turn"] == 1
        # 气力不足：拒绝且不消耗回合
        with pytest.raises(ModeRuntimeError, match="气力不足"):
            resolve_action(pack, first["state"], "strike", rng_seed="x")

    def test_clamp_ending_and_read_only_when_ended(self):
        pack = validate_or_raise(tiny_pack())
        state = initial_state(pack)
        state["attrs"].update({"hp": 3, "stamina": 4})
        result = resolve_action(pack, state, "strike", rng_seed="x")
        assert result["state"]["attrs"]["hp"] == 0.0
        assert result["ending"]["id"] == "down"
        assert result["state"]["status"] == "ended"
        assert result["state"]["turn"] == 1  # 结束回合不再推进
        assert result["event"]["ended"] is True
        with pytest.raises(ModeRuntimeError, match="已经结束"):
            resolve_action(pack, result["state"], "rest", rng_seed="x")
        acts = available_actions(pack, result["state"])
        assert all(not a["available"] for a in acts)
        assert all("结束" in a["reasons"][0] for a in acts)
        assert result["event"]["triggers"] == []

    def test_ending_precedence_and_turn_limit_fallback(self):
        pack = validate_or_raise(tiny_pack())
        state = initial_state(pack)
        state["turn"] = 3  # 已到末回合，下一次行动后触发 timeout
        state["attrs"].update({"hp": 10, "stamina": 4})
        result = resolve_action(pack, state, "rest", rng_seed="x")
        assert result["ending"]["id"] == "timeout"
        assert result["state"]["status"] == "ended"
        # 通用兜底：把结局条件改成不可达后，到达上限也一定收束
        raw = tiny_pack()
        raw["endings"] = [{"id": "never", "title": "不会发生", "when": "false", "summary": "x"}]
        fallback_pack = validate_or_raise(raw)
        state = initial_state(fallback_pack)
        state["turn"] = 3
        result = resolve_action(fallback_pack, state, "rest", rng_seed="x")
        assert result["ending"]["id"] == "turn_limit"
        assert result["state"]["status"] == "ended"

    def test_writer_projection_only_projects_focus_and_recent_events(self):
        pack = validate_or_raise(tiny_pack())
        state = initial_state(pack)
        proj = build_writer_projection(pack, state)
        assert [f["id"] for f in proj["focus"]] == ["hp", "power"]
        assert "当前重点：气血 10；战力 16" in proj["text"]
        assert "最近事件" not in proj["text"]
        result = resolve_action(pack, state, "strike", rng_seed="x")
        proj2 = render_snapshot(pack, result["state"])["writer_projection"]
        assert "最近事件" in proj2["text"]
        assert "出手" in proj2["text"]
        assert len(proj2["recent_events"]) == 1
        # 状态摘要只投影 focus；最近事件本身仍包含公开的数值变化（不属于状态摘要）。
        assert "当前重点：气血 7；战力 9" in proj2["text"]
        assert all(item["id"] in {"hp", "power"} for item in proj2["focus"])
        assert "气力" not in proj2["text"].split("最近事件：")[0]
        assert proj2["instruction"] == "只依据投影事实叙事。"

    def test_demo_runtime_seed_and_meditate(self):
        pack = validate_or_raise(build_xiuxian_pack())
        state = initial_state(pack)
        r1 = resolve_action(pack, state, "meditate", rng_seed="same-seed")
        r2 = resolve_action(pack, state, "meditate", rng_seed="same-seed")
        assert r1 == r2
        assert r1["state"]["turn"] == 2
        assert r1["state"]["attrs"]["cultivation"] > state["attrs"]["cultivation"]
        assert r1["state"]["attrs"]["lifespan"] == state["attrs"]["lifespan"] - 1
        snap = resolve_action(pack, state, "meditate", rng_seed="x")
        rendered = render_snapshot(pack, snap["state"])
        assert rendered["writer_projection"]["focus"]
        assert "炼气" in rendered["writer_projection"]["text"] or "修为" in rendered["writer_projection"]["text"]


class TestSimulation:
    def test_demo_simulation_passes_checks_and_shows_multiple_endings(self):
        pack = validate_or_raise(build_xiuxian_pack())
        report = simulate_pack(pack, runs=12, strategy="mixed")
        assert report["ok"] is True
        assert report["runs"] == 12 and report["completed_runs"] == 12
        assert report["anomalies"] == []
        assert all(check["ok"] for check in report["checks"])
        ids = [item["id"] for item in report["endings"]]
        assert "ascend" in ids and "turn_limit" in ids  # 自动玩家能走通飞升主线
        assert all(item["count"] > 0 for item in report["actions"])
        assert report["sample_projection"]
        assert report["sample_events"]
        assert "自动模拟只验证结构健壮性" in " ".join(report["warnings"])

    def test_simulation_catches_dead_end_and_runtime_failure(self):
        raw = tiny_pack()
        # 把 rest 也加上不可能满足的条件 → 死路
        raw["actions"][1]["requirements"] = [{"when": "hp > 999", "message": "不可能"}]
        raw["actions"][0]["requirements"] = [{"when": "hp > 999", "message": "不可能"}]
        pack = validate_or_raise(raw)
        report = simulate_pack(pack, runs=2)
        assert report["ok"] is False
        assert any(a["kind"] == "dead_end" for a in report["anomalies"])

        raw = tiny_pack()
        # 初始权重为正（过校验），到第 2 回合权重和为 0 → 运行时异常。
        raw["actions"][1]["outcomes"] = [{
            "id": "late", "label": "后手", "weight": "if(turn <= 1, 1, 0)",
            "effects": [{"target": "hp", "add": "1"}],
        }]
        raw["actions"][1]["requirements"] = []
        raw["actions"][0]["requirements"] = []
        raw["actions"][0]["outcomes"][0]["weight"] = "if(turn <= 1, 1, 0)"
        pack = validate_or_raise(raw)
        report = simulate_pack(pack, runs=2, strategy="random")
        assert report["ok"] is False
        assert any(a["kind"] == "runtime_error" for a in report["anomalies"])


# ── 生成 Agent ─────────────────────────────────────────────────────────────

class FakeProvider:
    def __init__(self, replies, usage=None):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.system_prompts: list[str] = []
        self.last_usage = usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def chat(self, system: str, user: str, *args, **kwargs) -> str:
        self.system_prompts.append(system)
        self.prompts.append(user)
        if not self.replies:
            raise AssertionError("FakeProvider 收到了多于预期的调用")
        return self.replies.pop(0)


class BrokenProvider:
    def chat(self, *args, **kwargs):
        raise RuntimeError("upstream 503")


class FlakyProvider:
    """第一次返回非法 JSON，第二次调用直接异常。"""

    def __init__(self):
        self.calls = 0

    def chat(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return "not json"
        raise RuntimeError("upstream 503")


class TestAuthoring:
    def test_offline_generation_for_cultivation_prompt(self):
        result = author_mode_pack("做一个修仙宗门模拟器，要有灵根、寿元和天劫")
        assert result.ok is True
        assert result.source == "local_template"
        assert result.validation["ok"] is True
        assert result.pack is not None
        pack = validate_or_raise(result.pack)
        assert len(pack.attributes) == 24 and len(pack.derived) == 6
        assert any("离线模板" in note for note in result.notes)
        assert result.attempts and result.attempts[0]["ok"] is True

    def test_offline_edit_adds_demon_extension_deterministically(self):
        base = build_xiuxian_pack()
        result = author_mode_pack("在现有模式上增加魔道值，魔道值过高会堕入魔道", existing_pack=base)
        assert result.ok is True and result.source == "local_template"
        assert result.pack is not None
        pack = validate_or_raise(result.pack)
        assert any(a.id == "demonic_aura" and a.label == "魔道值" for a in pack.attributes)
        assert any(e.id == "demonic_fall" for e in pack.endings)
        assert "demonic_aura" in pack.writer_projection.focus
        assert "demonic_aura" in pack.derived_by_id["mind_stability"].formula
        assert pack.id == DEMO_PACK_ID  # author 不负责避开 builtin；service 会 fork
        assert len(base["attributes"]) == 24  # 不修改入参
        # v2 扩展：权限声明 + 自定义面板 + 局部规则钩子
        assert pack.schema_version == "mode-pack.v2"
        assert pack.permissions.custom_panels is True and pack.permissions.rule_hooks is True
        assert pack.permissions.scripts is False and pack.permissions.network is False
        body_panel = next(p for p in pack.panels if p.id == "body_mind")
        assert "demonic_aura" in body_panel.metrics
        assert [h.id for h in pack.hooks] == ["demonic_erosion"]
        assert pack.hooks[0].on == "after_action" and pack.hooks[0].when == "demonic_aura >= 30"
        assert pack.hooks[0].effects[0].target == "inner_demon"
        assert result.simulation and result.simulation["ok"] is True
        assert any("规则钩子" in note for note in result.notes)

    def test_offline_refuses_unrelated_open_ended_prompt_honestly(self):
        result = author_mode_pack("做一个赛博朋克义体改造诊所")
        assert result.ok is False
        assert "离线示范仅支持" in result.error
        assert result.source == "local_template"

    def test_llm_repairs_parse_and_validation_failures_then_succeeds(self):
        good = json.dumps(tiny_pack(), ensure_ascii=False)
        provider = FakeProvider([
            "这不是 JSON，抱歉",
            json.dumps({**tiny_pack(), "actions": [{"id": "bad"}]}, ensure_ascii=False),
            good,
        ])
        result = author_mode_pack("做一个三回合的出手与休息试炼", provider=provider)
        assert result.ok is True and result.source == "llm"
        assert result.pack is not None and result.pack["id"] == "tiny-sim"
        assert len(result.attempts) == 3
        assert result.attempts[0]["phase"] == "parse" and not result.attempts[0]["ok"]
        assert result.attempts[1]["phase"] == "validate" and not result.attempts[1]["ok"]
        assert result.attempts[2]["ok"] is True
        assert len(provider.prompts) == 3
        assert "未通过校验" in provider.prompts[1]
        assert "未通过校验" in provider.prompts[2]
        assert result.usage == {"calls": 3, "prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45}
        assert any("自动修复" in note for note in result.notes)
        assert result.simulation and result.simulation["ok"] is True

    def test_llm_edit_forces_existing_id_and_outputs_full_pack(self):
        existing = build_xiuxian_pack()
        edited = copy.deepcopy(existing)
        edited["name"] = "修仙宗门模拟器 · 改名版"
        edited["id"] = "hijack-attempt"
        provider = FakeProvider([json.dumps(edited, ensure_ascii=False)])
        result = author_mode_pack("把名字改成改名版", existing_pack=existing, provider=provider)
        assert result.ok is True and result.pack is not None
        assert result.pack["id"] == DEMO_PACK_ID
        assert result.pack["name"] == "修仙宗门模拟器 · 改名版"
        assert "现有模式包" in provider.prompts[0]
        assert "请输出修改后的完整 ModePack JSON" in provider.prompts[0]

    def test_llm_provider_failure_falls_back_only_for_supported_local_template(self):
        result = author_mode_pack("修仙宗门模拟器", provider=BrokenProvider())
        assert result.ok is True
        assert result.source == "local_fallback"
        assert any("真实模型不可用" in note for note in result.notes)
        result2 = author_mode_pack("赛博朋克公司经营", provider=BrokenProvider())
        assert result2.ok is False

    def test_llm_failure_after_bad_attempt_keeps_attempt_history_and_falls_back_cleanly(self):
        flaky = FlakyProvider()
        result = author_mode_pack("修仙宗门模拟器", provider=flaky)
        assert result.ok is True and result.source == "local_fallback"
        assert flaky.calls == 2
        # 非模板题材：保留模型输出失败的那一次尝试，错误以调用失败为准
        flaky2 = FlakyProvider()
        result2 = author_mode_pack("赛博朋克公司经营", provider=flaky2)
        assert result2.ok is False and result2.source == "llm"
        assert result2.error.startswith("模型调用失败")
        assert len(result2.attempts) == 1 and result2.attempts[0]["phase"] == "parse"

    def test_llm_exhausts_attempts_and_returns_actionable_errors(self):
        provider = FakeProvider(["not json"] * 3)
        result = author_mode_pack("随便来一个模式", provider=provider)
        assert result.ok is False and result.source == "llm"
        assert len(result.attempts) == 3
        assert "连续输出" in result.error
        assert provider.prompts  # 有回灌重试


# ── 存储 ───────────────────────────────────────────────────────────────────

class TestStore:
    def test_seed_demo_is_idempotent_and_persists(self, tmp_path):
        store = ModePackStore(tmp_path / "mode_packs")
        assert not store.packs_dir.exists()
        assert store.list_records()  # list triggers seed
        first = store.get_record(DEMO_PACK_ID)
        assert first is not None
        assert first["builtin"] is True and first["status"] == "enabled"
        assert first["validation"]["ok"] is True
        assert first["simulation"]["ok"] is True
        mtime = (tmp_path / "mode_packs" / "packs" / f"{DEMO_PACK_ID}.json").stat().st_mtime_ns
        fresh = ModePackStore(tmp_path / "mode_packs")
        assert fresh.get_record(DEMO_PACK_ID)["revision"] == 1
        assert (tmp_path / "mode_packs" / "packs" / f"{DEMO_PACK_ID}.json").stat().st_mtime_ns == mtime

    def test_unique_id_and_path_safety(self, tmp_path):
        store = ModePackStore(tmp_path / "mode_packs")
        store.ensure_seeded()
        assert store.unique_pack_id("xiuxian-sect-sim") == "xiuxian-sect-sim-2"
        assert store.unique_pack_id("Brand New!") == "brand-new"
        assert store.get_record("../escape") is None
        with pytest.raises(Exception):
            store._pack_path("../escape")
