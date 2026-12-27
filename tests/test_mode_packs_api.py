# -*- coding: utf-8 -*-
"""模式工坊 + 模式包局 API 端到端（独立内存库；不连任何开发/生产库）。"""
from __future__ import annotations

import copy
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.llm.provider import LocalFallbackLLMProvider
from app.mode_packs import author
from app.mode_packs import pack_play
from app.mode_packs.demo import DEMO_PACK_ID
from app.mode_packs.schema import ModePack
from app.mode_packs.store import ModePackStore
from app.models import Project
from app.routers import mode_packs as mode_api
from app.routers import play as play_api

PACKS = "/api/mode-packs"
PLAY = "/api/projects/1/pack-play"
OLD_PLAY = "/api/projects/1/play/sessions"


class FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.last_usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}

    def chat(self, system: str, user: str, *args, **kwargs) -> str:
        self.prompts.append(user)
        if not self.replies:
            raise AssertionError("FakeProvider 调用次数超出预期")
        return self.replies.pop(0)


def tiny_pack() -> dict:
    return {
        "schema_version": "mode-pack.v1", "id": "tiny-sim", "name": "微型试炼",
        "description": "用于 API 测试的最小可玩模式包。", "glyph": "微",
        "accent": "#166953", "mode": "numeric_sim",
        "groups": [{"id": "core", "label": "核心"}],
        "attributes": [
            {"id": "hp", "label": "气血", "group": "core", "initial": 10,
             "min": 0, "max": 20, "display": "bar"},
            {"id": "stamina", "label": "气力", "group": "core", "initial": 5,
             "min": 0, "max": 10, "display": "number"},
        ],
        "derived": [{"id": "power", "label": "战力", "group": "core",
                     "formula": "hp + stamina", "display": "number"}],
        "actions": [
            {"id": "strike", "label": "出手", "effects": [
                {"target": "stamina", "add": "-2"},
            ], "outcomes": [{"id": "hit", "label": "命中", "weight": "1",
                             "effects": [{"target": "hp", "add": "-3"}]}]},
            {"id": "rest", "label": "休息", "effects": [
                {"target": "hp", "add": "1"}, {"target": "stamina", "add": "2"},
            ]},
        ],
        "turn": {"label": "回合", "max_turns": 3},
        "endings": [
            {"id": "down", "title": "倒下", "tone": "bad", "when": "hp <= 0",
             "summary": "气血耗尽。"},
            {"id": "close", "title": "收工", "tone": "neutral", "when": "turn >= 3",
             "summary": "三回合结束。"},
        ],
        "writer_projection": {"focus": ["hp", "power"], "max_events": 2,
                              "instruction": "只依据投影事实叙事。"},
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="模式测试书"), Project(id=2, title="另一本书")])
    store = ModePackStore(tmp_path / "mode_packs")
    monkeypatch.setattr(
        author, "build_role_provider",
        lambda role="assistant", *args, **kwargs: LocalFallbackLLMProvider(),
    )
    app = FastAPI()
    app.include_router(mode_api.router)
    app.include_router(mode_api.play_router)
    app.include_router(play_api.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    app.dependency_overrides[mode_api.get_store] = lambda: store
    with TestClient(app) as http:
        yield {"http": http, "store": store, "factory": factory}
    engine.dispose()


def _enable(http, pack_id: str, revision: int):
    return http.post(f"{PACKS}/{pack_id}/enable", json={"revision": revision, "simulate_runs": 4})


def _create_session(http, pack_id: str = DEMO_PACK_ID, rid: str = "session-req-0001",
                    pid: int = 1, title: str | None = None):
    body = {"pack_id": pack_id, "request_id": rid}
    if title:
        body["title"] = title
    return http.post(f"/api/projects/{pid}/pack-play/sessions", json=body)


# ── 工坊读取与生成 ────────────────────────────────────────────────────────

def test_first_list_seeds_builtin_demo_pack(env):
    http, store = env["http"], env["store"]
    response = http.get(PACKS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["demo_pack_id"] == DEMO_PACK_ID
    assert data["schema_version"] == "mode-pack.v2"
    assert len(data["packs"]) == 1
    record = data["packs"][0]
    assert record["id"] == DEMO_PACK_ID and record["builtin"] is True
    assert record["status"] == "enabled" and record["revision"] == 1
    assert len(record["pack"]["attributes"]) == 24
    assert len(record["pack"]["derived"]) == 6
    assert record["pack"]["schema_version"] == "mode-pack.v2"
    assert record["pack"]["permissions"]["custom_panels"] is True
    assert record["pack"]["permissions"]["scripts"] is False
    assert len(record["pack"]["panels"]) == 2
    assert record["validation"]["ok"] is True
    assert record["simulation"]["ok"] is True
    assert (store.packs_dir / f"{DEMO_PACK_ID}.json").exists()
    assert http.get(f"{PACKS}/{DEMO_PACK_ID}").json()["record"]["id"] == DEMO_PACK_ID
    assert http.get(f"{PACKS}/nope-nope").status_code == 404


def test_offline_generate_creates_unique_draft_and_saves_reports(env):
    http = env["http"]
    response = http.post(f"{PACKS}/generate", json={
        "prompt": "做一个修仙宗门模拟器，要有灵根、寿元和天劫", "simulate_runs": 4,
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True and data["created"] is True and data["edited"] is False
    record = data["record"]
    assert record["id"] != DEMO_PACK_ID
    assert record["id"].startswith(DEMO_PACK_ID)
    assert record["status"] == "draft" and record["builtin"] is False
    assert record["revision"] == 1
    assert record["pack"]["name"] != "修仙宗门模拟器"  # 与内置同名时自动加“定制”后缀
    assert record["generation"]["source"] == "local_template"
    assert record["validation"]["ok"] is True
    assert record["simulation"]["ok"] is True
    assert data["authoring"]["attempts"][0]["ok"] is True
    # 列表里有内置 + 新草稿；草稿尚未启用
    packs = http.get(PACKS).json()["packs"]
    assert [p["builtin"] for p in packs] == [True, False]
    assert packs[1]["status"] == "draft"
    # 无法识别为修仙模板的离线请求 → 422，且不落盘
    bad = http.post(f"{PACKS}/generate", json={"prompt": "赛博朋克义体诊所经营", "simulate_runs": 4})
    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert "离线示范仅支持" in detail["error"]
    assert len(http.get(PACKS).json()["packs"]) == 2


def test_api_agent_self_repairs_invalid_then_valid_output(env, monkeypatch):
    provider = FakeProvider([
        json.dumps({**tiny_pack(), "actions": [{"id": "broken"}]}, ensure_ascii=False),
        json.dumps(tiny_pack(), ensure_ascii=False),
    ])
    monkeypatch.setattr(author, "build_role_provider", lambda *a, **k: provider)
    response = env["http"].post(f"{PACKS}/generate", json={
        "prompt": "做一个三回合内出手与休息的试炼", "simulate_runs": 4, "max_attempts": 3,
    })
    assert response.status_code == 200, response.text
    data = response.json()
    record = data["record"]
    assert record["id"] == "tiny-sim" and record["status"] == "draft"
    assert record["generation"]["source"] == "llm"
    assert record["generation"]["repaired"] is True
    assert len(record["generation"]["attempts"]) == 2
    assert record["generation"]["attempts"][0]["phase"] == "validate"
    assert record["generation"]["attempts"][1]["ok"] is True
    assert data["authoring"]["source"] == "llm"
    assert len(provider.prompts) == 2 and "未通过校验" in provider.prompts[1]
    assert record["pack"]["name"] == "微型试炼"


def test_generate_request_validation_and_same_origin(env):
    http = env["http"]
    assert http.post(f"{PACKS}/generate", json={"prompt": "  "}).status_code == 422
    assert http.post(f"{PACKS}/generate", json={
        "prompt": "修仙宗门", "unknown_field": 1,
    }).status_code == 422
    cross = http.post(
        f"{PACKS}/generate", json={"prompt": "修仙宗门", "simulate_runs": 4},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert cross.status_code == 403


# ── 校验 / 模拟 / 启用 / 编辑 ────────────────────────────────────────────────

def test_validate_simulate_enable_disable_lifecycle(env):
    http = env["http"]
    gen = http.post(f"{PACKS}/generate", json={
        "prompt": "修仙宗门模拟器", "simulate_runs": 4,
    }).json()
    pack_id = gen["record"]["id"]
    assert gen["record"]["status"] == "draft"
    # 草稿还没启用：不能开局
    blocked = _create_session(http, pack_id=pack_id, rid="session-req-draft")
    assert blocked.status_code == 409 and "尚未启用" in blocked.json()["detail"]
    # 校验 & 模拟接口
    val = http.post(f"{PACKS}/{pack_id}/validate", json={"simulate_runs": 4})
    assert val.status_code == 200, val.text
    assert val.json()["ok"] is True and val.json()["simulation"]["ok"] is True
    sim = http.post(f"{PACKS}/{pack_id}/simulate", json={"runs": 4, "strategy": "mixed"})
    assert sim.status_code == 200, sim.text
    assert sim.json()["ok"] is True and sim.json()["simulation"]["runs"] == 4
    assert http.post(f"{PACKS}/{pack_id}/simulate", json={"strategy": "nope"}).status_code == 422
    # 启用：revision 不匹配 → 409，正确 revision → enabled
    wrong = _enable(http, pack_id, 99)
    assert wrong.status_code == 409
    enabled = _enable(http, pack_id, 1)
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["record"]["status"] == "enabled"
    assert enabled.json()["record"]["validated_revision"] == 1
    assert enabled.json()["record"]["enabled_at"]
    assert pack_id in [p["id"] for p in http.get(f"{PACKS}").json()["packs"]]
    # 停用后从文游可玩列表消失，但工坊仍保留可再启用
    disabled = http.post(f"{PACKS}/{pack_id}/disable", json={})
    assert disabled.status_code == 200
    assert disabled.json()["record"]["status"] == "disabled"
    overview = http.get(f"{PLAY}/overview").json()
    assert pack_id not in [p["id"] for p in overview["packs"]]
    assert http.get(f"{PACKS}/{pack_id}").json()["record"]["status"] == "disabled"
    assert _enable(http, pack_id, 1).status_code == 200


def test_edit_custom_in_place_bumps_revision_back_to_draft(env):
    http = env["http"]
    gen = http.post(f"{PACKS}/generate", json={
        "prompt": "修仙宗门模拟器", "simulate_runs": 4,
    }).json()
    pack_id = gen["record"]["id"]
    assert _enable(http, pack_id, 1).status_code == 200
    # 缺 base_revision / 旧 revision → 拒绝
    missing = http.post(f"{PACKS}/generate", json={"prompt": "增加魔道值", "pack_id": pack_id})
    assert missing.status_code == 422
    stale = http.post(f"{PACKS}/generate", json={
        "prompt": "增加魔道值", "pack_id": pack_id, "base_revision": 99, "simulate_runs": 4,
    })
    assert stale.status_code == 409
    assert http.post(f"{PACKS}/generate", json={
        "prompt": "增加魔道值", "pack_id": "missing-pack", "base_revision": 1,
    }).status_code == 404
    # 正常编辑：revision+1、回 draft、内置不被修改
    edit = http.post(f"{PACKS}/generate", json={
        "prompt": "在现有模式上增加魔道值，魔道值过高会堕入魔道",
        "pack_id": pack_id, "base_revision": 1, "simulate_runs": 4,
    })
    assert edit.status_code == 200, edit.text
    data = edit.json()
    record = data["record"]
    assert data["edited"] is True and data["created"] is False
    assert record["id"] == pack_id and record["revision"] == 2
    assert record["status"] == "draft" and record["enabled_at"] is None
    assert any(a["id"] == "demonic_aura" for a in record["pack"]["attributes"])
    assert any(e["id"] == "demonic_fall" for e in record["pack"]["endings"])
    assert "demonic_aura" in record["pack"]["derived"][0]["formula"] or any(
        "demonic_aura" in d["formula"] for d in record["pack"]["derived"]
    )
    # 旧 revision 不能再启用；新 revision 可以
    assert _enable(http, pack_id, 1).status_code == 409
    assert _enable(http, pack_id, 2).status_code == 200
    builtin = http.get(f"{PACKS}/{DEMO_PACK_ID}").json()["record"]
    assert builtin["revision"] == 1
    assert not any(a["id"] == "demonic_aura" for a in builtin["pack"]["attributes"])


def test_edit_builtin_forks_to_custom_draft(env):
    http = env["http"]
    fork = http.post(f"{PACKS}/generate", json={
        "prompt": "增加魔道值", "pack_id": DEMO_PACK_ID,
        "base_revision": 1, "simulate_runs": 4,
    })
    assert fork.status_code == 200, fork.text
    data = fork.json()
    assert data["forked"] is True and data["forked_from"] == DEMO_PACK_ID
    assert data["edited"] is False
    record = data["record"]
    assert record["id"] != DEMO_PACK_ID and record["id"].startswith(DEMO_PACK_ID)
    assert record["builtin"] is False and record["status"] == "draft"
    assert record["pack"]["name"].endswith("（定制）")
    assert any(a["id"] == "demonic_aura" for a in record["pack"]["attributes"])
    builtin = http.get(f"{PACKS}/{DEMO_PACK_ID}").json()["record"]
    assert builtin["builtin"] is True and builtin["revision"] == 1
    assert not any(a["id"] == "demonic_aura" for a in builtin["pack"]["attributes"])


# ── 模式包局 ────────────────────────────────────────────────────────────────

def test_overview_and_create_session_idempotency(env):
    http = env["http"]
    overview = http.get(f"{PLAY}/overview").json()
    assert [p["id"] for p in overview["packs"]] == [DEMO_PACK_ID]
    assert overview["sessions"] == []
    first = _create_session(http, title="我的修仙局")
    assert first.status_code == 201, first.text
    data = first.json()
    session = data["session"]
    snapshot = data["snapshot"]
    assert session["id"] == 1 and session["status"] == "active" and session["turn"] == 1
    assert session["pack_id"] == DEMO_PACK_ID and session["title"] == "我的修仙局"
    assert session["turn_label"] == "年" and session["max_turns"] == 60
    assert snapshot["session_id"] == 1 and snapshot["status"] == "active"
    assert len([it for g in snapshot["groups"] for it in g["items"]]) == 30
    assert snapshot["writer_projection"]["text"].startswith("【文游状态投影 · 修仙宗门模拟器】")
    assert snapshot["read_only"] is False
    # 幂等重放：200 + replayed + 不新建
    again = _create_session(http, rid="session-req-0001")
    assert again.status_code == 200
    assert again.json()["replayed"] is True
    assert again.json()["session"]["id"] == 1
    # 同一个 request_id 换模式包 → 409
    builtin2 = _create_session(http, pack_id="tiny-sim", rid="session-req-0001")
    assert builtin2.status_code == 409
    # 新请求 → id=2
    second = _create_session(http, rid="session-req-0002")
    assert second.status_code == 201 and second.json()["session"]["id"] == 2
    listed = http.get(f"{PLAY}/overview").json()["sessions"]
    assert [s["id"] for s in listed] == [2, 1]
    assert http.get(f"{PLAY}/sessions/1").status_code == 200
    assert http.get(f"{PLAY}/sessions/999").status_code == 404
    assert http.get("/api/projects/999/pack-play/overview").status_code == 404
    # 与旧文游分区完全隔离：旧接口仍只有 4 款游戏，没有模式包/包局记录
    old = http.get(OLD_PLAY)
    assert old.status_code == 200
    assert [g["genre"] for g in old.json()["genres"]] == [
        "adventure", "tabletop", "simulation", "theatre",
    ]
    assert old.json()["sessions"] == []


def test_action_loop_idempotency_errors_and_projection(env):
    http = env["http"]
    created = _create_session(http)
    assert created.status_code == 201
    sid = created.json()["session"]["id"]
    act = f"{PLAY}/sessions/{sid}/actions"
    first = http.post(act, json={"action_id": "meditate", "request_id": "action-req-0001"})
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["session"]["turn"] == 2 and data["session"]["event_count"] == 1
    snap = data["snapshot"]
    assert snap["log"][-1]["action_id"] == "meditate" and snap["log"][-1]["turn"] == 1
    assert "最近事件" in snap["writer_projection"]["text"]
    assert snap["writer_projection"]["recent_events"]
    assert data["snapshot"]["read_only"] is False
    # 同 request_id 同 action → 幂等重放，不推进、不重复写日志
    replay = http.post(act, json={"action_id": "meditate", "request_id": "action-req-0001"})
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    assert replay.json()["session"]["turn"] == 2 and replay.json()["session"]["event_count"] == 1
    # 同 request_id 不同 action → 409
    conflict = http.post(act, json={"action_id": "rest", "request_id": "action-req-0001"})
    assert conflict.status_code == 409
    # 条件不满足的动作 → 422 带中文原因，状态不变
    bad = http.post(act, json={"action_id": "tribulation", "request_id": "action-req-0002"})
    assert bad.status_code == 422
    assert "渡劫" in bad.json()["detail"]
    # 未知动作 / 无效 request_id / 不存在局
    assert http.post(act, json={"action_id": "nope", "request_id": "action-req-0003"}).status_code == 422
    assert http.post(act, json={"action_id": "rest", "request_id": "short"}).status_code == 422
    assert http.post(f"{PLAY}/sessions/999/actions", json={
        "action_id": "rest", "request_id": "action-req-0004",
    }).status_code == 404
    after = http.get(f"{PLAY}/sessions/{sid}").json()
    assert after["session"]["turn"] == 2 and after["session"]["event_count"] == 1


def test_session_can_end_and_becomes_read_only(env):
    http, store = env["http"], env["store"]
    sid = _create_session(http).json()["session"]["id"]
    session = store.get_session(1, sid)
    pack = ModePack.model_validate(session["pack_snapshot"])
    from app.mode_packs.engine import available_actions, resolve_action
    while session["state"]["status"] != "ended":
        state = session["state"]
        acts = [a["id"] for a in available_actions(pack, state) if a["available"]]
        assert acts
        action_id = "meditate" if "meditate" in acts else acts[0]
        state = resolve_action(
            pack, state, action_id,
            rng_seed=f"{session['seed']}:{sid}:{state['turn']}:{action_id}",
        )["state"]
        session["state"] = state
        if len(session["state"]["log"]) > 70:
            break
    store.put_session(1, session)
    view = http.get(f"{PLAY}/sessions/{sid}").json()
    assert view["snapshot"]["read_only"] is True
    assert view["snapshot"]["status"] == "ended"
    assert view["snapshot"]["ending"]["id"] in {"turn_limit", "lifespan", "demon", "fall", "ascend", "sect_legend", "demonic_fall"}
    assert "结局：" in view["snapshot"]["writer_projection"]["text"]
    blocked = http.post(f"{PLAY}/sessions/{sid}/actions", json={
        "action_id": "meditate", "request_id": "ended-req-0001",
    })
    assert blocked.status_code == 409 and "已经结束" in blocked.json()["detail"]


def test_session_keeps_pinned_pack_snapshot_across_pack_revision(env):
    http, store = env["http"], env["store"]
    gen = http.post(f"{PACKS}/generate", json={
        "prompt": "修仙宗门模拟器", "simulate_runs": 4,
    }).json()
    pack_id = gen["record"]["id"]
    assert _enable(http, pack_id, 1).status_code == 200
    created = _create_session(http, pack_id=pack_id, rid="pinned-req-0001")
    assert created.status_code == 201
    sid = created.json()["session"]["id"]
    assert created.json()["session"]["pack_revision"] == 1
    assert not any(a["id"] == "demonic_aura" for g in created.json()["snapshot"]["groups"] for a in g["items"])
    edit = http.post(f"{PACKS}/generate", json={
        "prompt": "增加魔道值", "pack_id": pack_id, "base_revision": 1, "simulate_runs": 4,
    })
    assert edit.status_code == 200 and edit.json()["record"]["revision"] == 2
    assert _enable(http, pack_id, 2).status_code == 200
    old = http.get(f"{PLAY}/sessions/{sid}").json()
    assert old["session"]["pack_revision"] == 1
    assert not any(a["id"] == "demonic_aura" for g in old["snapshot"]["groups"] for a in g["items"])
    new = _create_session(http, pack_id=pack_id, rid="pinned-req-0002")
    assert new.status_code == 201
    assert new.json()["session"]["pack_revision"] == 2
    assert any(a["id"] == "demonic_aura" for g in new.json()["snapshot"]["groups"] for a in g["items"])
    # 旧存档仍可继续按旧规则行动
    acted = http.post(f"{PLAY}/sessions/{sid}/actions", json={
        "action_id": "meditate", "request_id": "pinned-act-0001",
    })
    assert acted.status_code == 200 and acted.json()["session"]["turn"] == 2


# ── Stage 2：导出 / 导入 / 权限声明 / 自定义面板 / 规则钩子 / 版本迁移 ────────

def _export_demo(http) -> dict:
    response = http.get(f"{PACKS}/{DEMO_PACK_ID}/export")
    assert response.status_code == 200, response.text
    return response.json()


def test_export_envelope_shape_and_headers(env):
    http = env["http"]
    response = http.get(f"{PACKS}/{DEMO_PACK_ID}/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == (
        'attachment; filename="xiuxian-sect-sim-r1.mode-pack.json"'
    )
    assert response.headers["x-mode-pack-export"] == "mode-pack-export.v1"
    envelope = response.json()
    assert set(envelope) == {"format", "exported_at", "source", "pack"}
    assert envelope["format"] == "mode-pack-export.v1"
    assert envelope["source"] == {
        "id": DEMO_PACK_ID, "revision": 1, "name": "修仙宗门模拟器",
    }
    pack = envelope["pack"]
    assert pack["schema_version"] == "mode-pack.v2"
    assert pack["id"] == DEMO_PACK_ID
    assert len(pack["attributes"]) == 24 and len(pack["panels"]) == 2
    assert pack["permissions"]["custom_panels"] is True
    # 导出只含规则包本体：不带内部记录、生成信息、存档、文件路径等
    for forbidden in ("builtin", "generation", "validation", "simulation", "pack_snapshot", "root"):
        assert forbidden not in pack
        assert forbidden not in envelope
    # 未知包导出 404；跨站写保护不影响 GET 导出
    assert http.get(f"{PACKS}/nope-nope/export").status_code == 404


def test_import_export_roundtrip_creates_unique_draft_and_keeps_builtin(env):
    http = env["http"]
    envelope = _export_demo(http)
    response = http.post(f"{PACKS}/import", json={
        "payload": envelope, "simulate_runs": 4,
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True and data["created"] is True
    assert data["renamed"] is True and data["original_id"] == DEMO_PACK_ID
    assert data["migrated_from"] is None
    assert "原 id 已存在" in data["notice"]
    record = data["record"]
    assert record["id"] != DEMO_PACK_ID and record["id"].startswith(DEMO_PACK_ID)
    assert record["status"] == "draft" and record["builtin"] is False
    assert record["revision"] == 1 and record["enabled_at"] is None
    assert record["pack"]["name"].endswith("（导入副本）")
    assert record["pack"]["permissions"] == envelope["pack"]["permissions"]
    assert record["pack"]["panels"] == envelope["pack"]["panels"]
    assert record["generation"]["source"] == "import"
    assert record["generation"]["imported_from"]["original_id"] == DEMO_PACK_ID
    assert record["generation"]["imported_from"]["format"] == "mode-pack-export.v1"
    assert record["validation"]["ok"] is True and record["simulation"]["ok"] is True
    # 导入后先草稿，不能直接开局；启用后可玩
    assert _enable(http, record["id"], 1).status_code == 200
    created = _create_session(http, pack_id=record["id"], rid="imported-play-0001")
    assert created.status_code == 201, created.text
    snap = created.json()["snapshot"]
    assert snap["schema_version"] == "mode-pack.v2"
    assert snap["panels"][0]["metrics"][0]["id"] == "realm"
    assert snap["panels"][0]["metrics"][0]["value_text"] == "炼气"
    assert snap["permissions"]["custom_panels"] is True
    # 内置原包保持不动
    builtin = http.get(f"{PACKS}/{DEMO_PACK_ID}").json()["record"]
    assert builtin["revision"] == 1 and len(builtin["pack"]["attributes"]) == 24

    # 同一个包再导入一次 → 唯一 id 递增、不会覆盖上一份；模拟失败可配置? 仅验证 store 不覆盖
    again = http.post(f"{PACKS}/import", json={"payload": envelope, "simulate_runs": 4})
    assert again.status_code == 200
    assert again.json()["record"]["id"] != record["id"]
    assert again.json()["renamed"] is True


def test_import_v1_legacy_payload_migrates_to_v2_safe_defaults(env):
    http = env["http"]
    envelope = _export_demo(http)
    v1 = copy.deepcopy(envelope["pack"])
    v1["schema_version"] = "mode-pack.v1"
    v1["id"] = "legacy-import-sim"
    v1["name"] = "旧版导入模式"
    for key in ("permissions", "panels", "hooks"):
        v1.pop(key, None)
    response = http.post(f"{PACKS}/import", json={"payload": v1, "simulate_runs": 4})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["migrated_from"] == "mode-pack.v1"
    assert data["renamed"] is False and data["original_id"] == "legacy-import-sim"
    record = data["record"]
    assert record["id"] == "legacy-import-sim" and record["status"] == "draft"
    pack = record["pack"]
    assert pack["schema_version"] == "mode-pack.v2"
    assert pack["permissions"] == {
        "custom_panels": False, "rule_hooks": False, "scripts": False,
        "network": False, "filesystem": False,
    }
    assert pack["panels"] == [] and pack["hooks"] == []
    assert len(pack["attributes"]) == 24 and len(pack["actions"]) == 10
    assert record["simulation"]["ok"] is True
    assert any("mode-pack.v1" in note and "mode-pack.v2" in note for note in record["generation"]["notes"])


def test_import_rejects_bad_payloads_without_touching_store(env):
    http = env["http"]
    before = [p["id"] for p in http.get(PACKS).json()["packs"]]
    envelope = _export_demo(http)
    good = copy.deepcopy(envelope["pack"])

    def post(payload, **kw):
        return http.post(f"{PACKS}/import", json={"payload": payload, **kw})

    # 权限越界：network / scripts 必须 false
    bad_perm = copy.deepcopy(good)
    bad_perm["permissions"]["network"] = True
    r = post(bad_perm, simulate_runs=4)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert isinstance(detail, dict) and detail.get("message")
    assert any("network" in err for err in detail["validation"]["errors"])

    # 面板/钩子未声明对应权限
    bad_panel = copy.deepcopy(good)
    bad_panel["permissions"]["custom_panels"] = False
    r = post(bad_panel, simulate_runs=4)
    assert r.status_code == 422
    assert any("custom_panels" in err for err in r.json()["detail"]["validation"]["errors"])
    bad_hook = copy.deepcopy(good)
    bad_hook["permissions"]["rule_hooks"] = False
    bad_hook["hooks"] = [{
        "id": "h", "label": "钩", "when": "turn >= 1",
        "effects": [{"target": "inner_demon", "add": "1"}],
    }]
    r = post(bad_hook, simulate_runs=4)
    assert r.status_code == 422
    assert any("rule_hooks" in err for err in r.json()["detail"]["validation"]["errors"])

    # 未来版本 / 缺版本 / 无效信封格式
    future = copy.deepcopy(good)
    future["schema_version"] = "mode-pack.v99"
    r = post(future, simulate_runs=4)
    assert r.status_code == 422
    assert any("不支持" in err and "v99" in err for err in r.json()["detail"]["validation"]["errors"])
    missing = copy.deepcopy(good)
    missing.pop("schema_version")
    r = post(missing, simulate_runs=4)
    assert r.status_code == 422
    assert any("schema_version" in err for err in r.json()["detail"]["validation"]["errors"])
    r = post({"format": "mode-pack-export.v99", "pack": good})
    assert r.status_code == 422 and "导出格式" in str(r.json()["detail"])

    # 结构损坏（缺 actions）
    broken = copy.deepcopy(good)
    broken.pop("actions")
    r = post(broken, simulate_runs=4)
    assert r.status_code == 422
    assert any("actions" in err for err in r.json()["detail"]["validation"]["errors"])

    # 体积上限（96 KB）→ 413，不进入校验/落盘
    r = post({"pack": {"blob": "x" * (100 * 1024)}})
    assert r.status_code == 413
    assert "过大" in str(r.json()["detail"])

    # 同源保护
    r = http.post(f"{PACKS}/import", json={"payload": good, "simulate_runs": 4},
                  headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    # 请求体严格校验
    assert http.post(f"{PACKS}/import", json={"payload": good, "junk": 1}).status_code == 422
    assert http.post(f"{PACKS}/import", json={}).status_code == 422
    # 所有失败都没有新增/覆盖记录
    after = [p["id"] for p in http.get(PACKS).json()["packs"]]
    assert after == before


def test_imported_pack_with_panels_and_hooks_plays_and_updates_snapshot(env):
    http = env["http"]
    raw = tiny_pack()
    raw["schema_version"] = "mode-pack.v2"
    raw["id"] = "hooked-trial"
    raw["name"] = "导入试炼 · 带面板与钩子"
    raw["permissions"] = {
        "custom_panels": True, "rule_hooks": True, "scripts": False,
        "network": False, "filesystem": False,
    }
    raw["panels"] = [{
        "id": "trial_overview", "title": "试炼总览", "subtitle": "一屏抓住重点",
        "style": "cards", "metrics": ["hp", "stamina", "power"], "footnote": "只读",
    }]
    raw["hooks"] = [{
        "id": "second_wind", "label": "回光返照", "on": "after_action",
        "when": "hp < 8", "effects": [{"target": "stamina", "add": "1"}],
        "message": "伤痛反而激起斗志。",
    }]
    imported = http.post(f"{PACKS}/import", json={"payload": raw, "simulate_runs": 4})
    assert imported.status_code == 200, imported.text
    record = imported.json()["record"]
    assert record["id"] == "hooked-trial" and record["status"] == "draft"
    assert record["generation"]["source"] == "import"
    assert record["simulation"]["ok"] is True
    # 导入不自动启用
    assert _create_session(http, pack_id="hooked-trial", rid="hooked-play-0001").status_code == 409
    assert _enable(http, "hooked-trial", 1).status_code == 200

    created = _create_session(http, pack_id="hooked-trial", rid="hooked-play-0001")
    assert created.status_code == 201, created.text
    sid = created.json()["session"]["id"]
    snap0 = created.json()["snapshot"]
    assert snap0["schema_version"] == "mode-pack.v2"
    assert snap0["permissions"]["rule_hooks"] is True
    panel0 = snap0["panels"][0]
    assert panel0["id"] == "trial_overview"
    metrics0 = {m["id"]: m["value"] for m in panel0["metrics"]}
    assert metrics0 == {"hp": 10.0, "stamina": 5.0, "power": 15.0}

    acted = http.post(f"{PLAY}/sessions/{sid}/actions", json={
        "action_id": "strike", "request_id": "hooked-act-0001",
    })
    assert acted.status_code == 200, acted.text
    data = acted.json()
    event = data["snapshot"]["log"][-1]
    assert event["action_id"] == "strike" and event["triggers"][0]["id"] == "second_wind"
    assert "回光返照" in event["text"] and event["ending_id"] is None
    values = data["snapshot"]["values"]
    assert values["hp"] == 7.0 and values["stamina"] == 4.0 and values["power"] == 11.0
    panel1 = {m["id"]: m["value"] for m in data["snapshot"]["panels"][0]["metrics"]}
    assert panel1 == {"hp": 7.0, "stamina": 4.0, "power": 11.0}
    assert "回光返照" in data["snapshot"]["writer_projection"]["text"]
    assert data["session"]["turn"] == 2
