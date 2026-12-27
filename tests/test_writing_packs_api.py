# -*- coding: utf-8 -*-
"""创作工坊（写作包）API 测试：独立内存库 + tmp_path 文件存储；不连真实库、不调真实模型。"""
from __future__ import annotations

import copy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.llm.provider import LocalFallbackLLMProvider
from app.models import ChapterDraft, Generation, Project, StoryCard
from app.routers import writing_packs as wp_api
from app.writing_packs import author as wp_author
from app.writing_packs.store import WritingPackStore

PACKS = "/api/writing-packs"
RUNTIME = "/api/projects/1/writing-packs/runtime"


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(
                id=1, title="雨夜渡口", genre="悬疑", work_type="serial", premise="渡口每逢雨夜重演同一天。",
                target_length=60000, generation_length=1500,
                outline=["第1章《靠岸》：旧船票在抽屉里出现。", "第2章《回摆》：钟声从水下传来。"],
                plot_bible={
                    "synopsis": "摆渡人在雨夜循环里寻找失约的真相。",
                    "characters": [
                        {"name": "阿澄", "role": "摆渡人", "motivation": "回家"},
                        {"name": "老周", "role": "修钟匠", "motivation": "守住渡口"},
                    ],
                    "relationships": [{"a": "阿澄", "b": "老周", "relation": "师徒"}],
                    "foreshadowing": ["旧船票背面的褪色印章", "雨夜零点的钟声"],
                },
            ),
            Project(id=2, title="另一部作品", genre="日常", work_type="serial", premise="另一段故事。"),
        ])
        db.add_all([
            StoryCard(project_id=1, kind="rule", title="夜航检定规则", fields={"dc": "调查:12"}, enabled=True, sort_order=1),
            StoryCard(project_id=1, kind="item", title="旧船票", fields={"summary": "雨夜最后一班渡船票根"}, enabled=True, sort_order=2),
            StoryCard(project_id=1, kind="item", title="已停用卡", fields={"summary": "不应出现"}, enabled=False, sort_order=3),
            StoryCard(project_id=2, kind="item", title="另一本书的卡", fields={"summary": "隔离"}, enabled=True, sort_order=1),
            ChapterDraft(project_id=1, segment_no=1, chapter_no=1, word_count=1800, text="草稿", status="editing", revision=1),
            Generation(project_id=1, segment_no=2, chapter_range="2", text="正文" * 500, source="ai"),
        ])
    store = WritingPackStore(tmp_path / "writing_packs")
    monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: LocalFallbackLLMProvider())
    app = FastAPI()
    app.include_router(wp_api.router)
    app.include_router(wp_api.project_router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    app.dependency_overrides[wp_api.get_store] = lambda: store
    with TestClient(app) as http:
        yield {"http": http, "store": store, "factory": factory, "tmp": tmp_path}


def _gen(http, prompt, **extra):
    return http.post(f"{PACKS}/generate", json={"prompt": prompt, **extra})


def test_list_seeded_builtins_runtime_empty_and_project_404(env):
    http = env["http"]
    r = http.get(PACKS)
    assert r.status_code == 200
    data = r.json()
    assert data["schema_version"] == "writing-pack.v1"
    assert data["builtin_pack_ids"] == ["suspense-workflow", "suspense-chapter-board", "character-motive-panel"]
    assert [p["id"] for p in data["packs"]] == data["builtin_pack_ids"]
    assert all(p["builtin"] is True and p["enabled_projects"] == [] for p in data["packs"])
    assert [s["id"] for s in data["surfaces"]] == ["workflow", "chapter_view", "setting_panel"]
    assert str(env["tmp"]) not in r.text

    for pid in (1, 2):
        rt = http.get(f"/api/projects/{pid}/writing-packs/runtime")
        assert rt.status_code == 200
        body = rt.json()
        assert body["project_id"] == pid and body["active_count"] == 0
        assert body["workflow"] == [] and body["chapter_views"] == [] and body["setting_panels"] == []
        assert body["project_title"] in ("雨夜渡口", "另一部作品")
        assert body["context_summary"]["outline_chapters"] == (2 if pid == 1 else 0)
    assert http.get("/api/projects/999/writing-packs/runtime").status_code == 404
    assert http.get(f"{PACKS}/no-such-pack").status_code == 404
    # 旧路由仍存在且未被本 router 抢占（新页面命名空间独立）
    assert http.get("/api/writing-packs/../overview").status_code in (404, 405)


def test_generate_local_templates_and_validation_matrix(env):
    http = env["http"]
    # 新建章节视图
    r = _gen(http, "给悬疑连载做一套章节视图，能看到章名、章纲、进度和字数")
    assert r.status_code == 200, r.text
    body = r.json()
    rec = body["record"]
    assert body["created"] is True and body["edited"] is False and body["forked"] is False
    assert rec["pack"]["surface"] == "chapter_view" and rec["builtin"] is False
    assert rec["pack"]["name"] == "悬疑章板（定制）" and rec["pack"]["id"] != "suspense-chapter-board"
    assert rec["revision"] == 1 and rec["enabled_projects"] == []
    assert rec["generation"]["source"] == "local_template" and rec["generation"]["prompt"].startswith("给悬疑")
    assert rec["validation"]["ok"] is True and rec["preview"]["surface"] == "chapter_view"
    assert body["authoring"]["source"] == "local_template" and body["authoring"]["validation"]["ok"] is True
    pack_id = rec["id"]
    # 读取一致
    got = http.get(f"{PACKS}/{pack_id}")
    assert got.status_code == 200 and got.json()["record"]["pack"]["id"] == pack_id
    # 其他两类模板
    assert _gen(http, "做一个设定面板，突出人物动机和待回收伏笔").json()["record"]["pack"]["surface"] == "setting_panel"
    assert _gen(http, "给写作工作流加一套悬疑三幕检查清单").json()["record"]["pack"]["surface"] == "workflow"

    # 离线模板不支持的需求 → 422 + 结构化 detail，不产生记录
    count_before = len(http.get(PACKS).json()["packs"])
    bad = _gen(http, "帮我写一个自动续写插件")
    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert "只支持三类" in detail["message"] and detail["source"] == "none"
    assert len(http.get(PACKS).json()["packs"]) == count_before

    # 请求体校验
    assert http.post(f"{PACKS}/generate", json={"prompt": "x"}).status_code == 422
    assert http.post(f"{PACKS}/generate", json={"prompt": "章节视图" + "啊" * 1300}).status_code == 422
    assert http.post(f"{PACKS}/generate", json={"prompt": "做一个章节视图", "junk": 1}).status_code == 422
    assert _gen(http, "做一个章节视图", pack_id="missing-pack", base_revision=1).status_code == 404
    assert _gen(http, "做一个章节视图", pack_id="suspense-chapter-board").status_code == 422
    # 同源保护
    cross = http.post(f"{PACKS}/generate", json={"prompt": "做一个章节视图"},
                      headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    assert http.post(f"{PACKS}/generate", json={"prompt": "做一个章节视图"},
                     headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_edit_builtin_forks_then_custom_edit_in_place_with_revision_cas(env):
    http = env["http"]
    builtin_before = http.get(f"{PACKS}/suspense-workflow").json()["record"]
    edited = _gen(http, "给工作流加一条检查项「每个线索都要有回收」", pack_id="suspense-workflow", base_revision=1)
    assert edited.status_code == 200, edited.text
    e = edited.json()
    assert e["created"] is True and e["edited"] is False and e["forked"] is True and e["forked_from"] == "suspense-workflow"
    fork = e["record"]
    assert fork["id"] != "suspense-workflow" and fork["id"].startswith("suspense-workflow")
    assert fork["pack"]["workflow"]["steps"][0]["checklist"][-1] == "每个线索都要有回收"
    assert fork["pack"]["name"] == "悬疑三幕工作流（定制）"
    builtin_after = http.get(f"{PACKS}/suspense-workflow").json()["record"]
    assert builtin_after["pack"] == builtin_before["pack"] and builtin_after["revision"] == 1

    # 校验接口：通过并刷新预览
    val = http.post(f"{PACKS}/{fork['id']}/validate", json={})
    assert val.status_code == 200 and val.json()["ok"] is True
    assert val.json()["preview"]["steps"][0]["checklist"][-1]["text"] == "每个线索都要有回收"
    assert http.post(f"{PACKS}/missing-pack/validate", json={}).status_code == 404
    # 校验写端点同源
    assert http.post(f"{PACKS}/{fork['id']}/validate", json={},
                     headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 403

    # 启用后再原地编辑：revision+1 且重置启用项目
    en = http.post(f"{PACKS}/{fork['id']}/enable", json={"project_id": 1, "revision": 1})
    assert en.status_code == 200 and 1 in en.json()["record"]["enabled_projects"]
    edit2 = _gen(http, "给工作流加一条检查项：核对每章开头是否承接上一章", pack_id=fork["id"], base_revision=1)
    assert edit2.status_code == 200, edit2.text
    e2 = edit2.json()
    assert e2["created"] is False and e2["edited"] is True and e2["forked"] is False
    rec2 = e2["record"]
    assert rec2["id"] == fork["id"] and rec2["revision"] == 2 and rec2["enabled_projects"] == []
    assert rec2["pack"]["workflow"]["steps"][0]["checklist"][-2:] == ["每个线索都要有回收", "核对每章开头是否承接上一章"]
    # 编辑后不再出现在运行视图，启用旧 revision 被拒
    assert http.get(RUNTIME).json()["active_count"] == 0
    assert http.post(f"{PACKS}/{fork['id']}/enable", json={"project_id": 1, "revision": 1}).status_code == 409
    # 过期/缺失 base_revision
    stale = _gen(http, "给工作流加一条检查项「a」", pack_id=fork["id"], base_revision=1)
    assert stale.status_code == 409 and "r2" in stale.json()["detail"]
    missing = _gen(http, "给工作流加一条检查项「a」", pack_id=fork["id"])
    assert missing.status_code == 422


def test_enable_disable_and_runtime_renders_real_project_data_read_only(env):
    http, factory = env["http"], env["factory"]
    for pid in ("suspense-chapter-board", "suspense-workflow", "character-motive-panel"):
        r = http.post(f"{PACKS}/{pid}/enable", json={"project_id": 1, "revision": 1})
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True and 1 in r.json()["record"]["enabled_projects"]

    with factory() as db:
        before = (
            db.get(Project, 1).title, copy.deepcopy(db.get(Project, 1).outline),
            copy.deepcopy(db.get(Project, 1).plot_bible), db.query(StoryCard).count(),
            db.query(ChapterDraft).count(), db.query(Generation).count(),
        )
    rt = http.get(RUNTIME)
    assert rt.status_code == 200, rt.text
    body = rt.json()
    assert body["active_count"] == 3 and body["project_title"] == "雨夜渡口"
    assert [w["pack_id"] for w in body["workflow"]] == ["suspense-workflow"]
    assert body["workflow"][0]["steps"][0]["label"] == "开篇立约"
    board = body["chapter_views"][0]
    assert board["pack_id"] == "suspense-chapter-board" and board["revision"] == 1
    assert board["total_chapters"] == 2 and board["written_chapters"] == 2
    r1, r2 = board["rows"]
    assert [c["text"] for c in r1["cells"]] == ["第1章", "靠岸", "旧船票在抽屉里出现。", "已写正文", "1,800 字"]
    assert [c["text"] for c in r2["cells"]][-2:] == ["已写正文", "1,000 字"]
    panel = body["setting_panels"][0]
    groups = {g["id"]: g for g in panel["groups"]}
    assert groups["synopsis"]["items"][0]["text"] == "摆渡人在雨夜循环里寻找失约的真相。"
    assert [i["title"] for i in groups["characters"]["items"]] == ["阿澄", "老周"]
    assert groups["characters"]["items"][0]["fields"] == [
        {"key": "role", "label": "角色 / 身份", "value": "摆渡人"},
        {"key": "motivation", "label": "动机", "value": "回家"},
    ]
    assert [i["title"] for i in groups["foreshadowing"]["items"]] == ["旧船票背面的褪色印章", "雨夜零点的钟声"]
    # 只显示启用的设定卡；停用卡不出现；项目 2 的卡不串项目
    card_titles = [i["title"] for i in groups["cards"]["items"]]
    assert card_titles == ["夜航检定规则", "旧船票"] and "已停用卡" not in card_titles and "另一本书的卡" not in card_titles
    assert body["context_summary"] == {
        "outline_chapters": 2, "written_chapters": 2, "characters": 2,
        "foreshadowing": 2, "story_cards": 2,
    }

    # 项目隔离：项目 2 未启用任何包
    rt2 = http.get("/api/projects/2/writing-packs/runtime").json()
    assert rt2["active_count"] == 0 and rt2["setting_panels"] == [] and rt2["project_title"] == "另一部作品"

    # 停用：只影响当前项目；重复停用幂等
    dis = http.post(f"{PACKS}/suspense-chapter-board/disable", json={"project_id": 1})
    assert dis.status_code == 200 and dis.json()["record"]["enabled_projects"] == []
    assert http.post(f"{PACKS}/suspense-chapter-board/disable", json={"project_id": 1}).status_code == 200
    rt_after = http.get(RUNTIME).json()
    assert rt_after["active_count"] == 2 and rt_after["chapter_views"] == []
    assert len(rt_after["workflow"]) == 1 and len(rt_after["setting_panels"]) == 1
    # 停用工作流后，只剩设定面板
    http.post(f"{PACKS}/suspense-workflow/disable", json={"project_id": 1})
    rt2_after = http.get(RUNTIME).json()
    assert rt2_after["active_count"] == 1 and rt2_after["workflow"] == [] and len(rt2_after["setting_panels"]) == 1

    # 启用/停用边界
    assert http.post(f"{PACKS}/no-such-pack/enable", json={"project_id": 1}).status_code == 404
    assert http.post(f"{PACKS}/suspense-workflow/enable", json={"project_id": 999}).status_code == 404
    assert http.post(f"{PACKS}/suspense-workflow/enable", json={"project_id": 0}).status_code == 422
    assert http.post(f"{PACKS}/suspense-workflow/enable", json={"project_id": 1, "revision": 9}).status_code == 409
    assert http.post(f"{PACKS}/suspense-workflow/enable", json={"project_id": 1},
                     headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert http.post(f"{PACKS}/suspense-workflow/disable", json={"project_id": 1},
                     headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 403

    # 全流程只读：数据库行/字段未被改动
    with factory() as db:
        after = (
            db.get(Project, 1).title, copy.deepcopy(db.get(Project, 1).outline),
            copy.deepcopy(db.get(Project, 1).plot_bible), db.query(StoryCard).count(),
            db.query(ChapterDraft).count(), db.query(Generation).count(),
        )
    assert after == before
    # 存储路径在测试隔离目录内，不含绝对路径泄漏
    assert str(env["tmp"]) not in rt.text
    assert sorted(p.name for p in (env["store"].root / "packs").glob("*.json")) == sorted(
        ["suspense-workflow.json", "suspense-chapter-board.json", "character-motive-panel.json"])


def test_corrupted_record_cannot_enable_or_validate(env):
    http, store = env["http"], env["store"]
    rec = store.get_record("suspense-workflow")
    rec["pack"]["workflow"]["steps"][0]["checklist"] = []
    store.put_record(rec)
    r = http.post(f"{PACKS}/suspense-workflow/enable", json={"project_id": 1, "revision": 1})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["validation"]["ok"] is False and detail["errors"]
    assert http.get(RUNTIME).json()["active_count"] == 0
    val = http.post(f"{PACKS}/suspense-workflow/validate", json={})
    assert val.status_code == 200 and val.json()["ok"] is False and val.json()["validation"]["ok"] is False
