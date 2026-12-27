# -*- coding: utf-8 -*-
"""创作工坊（WritingPack v1）：协议校验、只读渲染、离线模板、助手修复循环、存储/启停。"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.llm.provider import LocalFallbackLLMProvider
from app.writing_packs import author as wp_author
from app.writing_packs import workshop
from app.writing_packs.demo import (
    BUILTIN_PACK_IDS, LocalComposeError, builtin_packs, compose_local,
)
from app.writing_packs.runtime import dry_run_errors, render_pack, render_runtime, sample_context
from app.writing_packs.schema import PROTOCOL_SUMMARY, SCHEMA_VERSION, SURFACES, WritingPack
from app.writing_packs.store import WritingPackStore
from app.writing_packs.validation import validate_pack_dict, validate_with_preview


def pack_by_id(pid: str) -> dict:
    return next(copy.deepcopy(p) for p in builtin_packs() if p["id"] == pid)


class FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.last_usage = {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20}

    def chat(self, system: str, user: str, *args, **kwargs) -> str:
        self.prompts.append(user)
        if not self.replies:
            raise AssertionError("FakeProvider 调用次数超出预期")
        return self.replies.pop(0)


class BrokenProvider:
    def chat(self, *args, **kwargs):
        raise RuntimeError("upstream 503")


def custom_workflow_pack() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": "my-daily-flow",
        "name": "日更节奏工作流",
        "description": "给日更连载加一套节奏自查清单。",
        "glyph": "日",
        "accent": "#335577",
        "surface": "workflow",
        "workflow": {
            "subtitle": "稳定更新，不断线",
            "steps": [
                {"id": "prep", "label": "开写前", "description": "先定目标。",
                 "checklist": ["写下今天要推进的一个情节点", "确认上一章结尾的钩子"]},
            ],
        },
    }


# ── 协议与校验 ─────────────────────────────────────────────────────────────

class TestWritingPackSchema:
    def test_three_builtin_packs_validate_and_preview(self):
        assert BUILTIN_PACK_IDS == ("suspense-workflow", "suspense-chapter-board", "character-motive-panel")
        packs = builtin_packs()
        assert [p["surface"] for p in packs] == ["workflow", "chapter_view", "setting_panel"]
        for p in packs:
            checked = validate_with_preview(p)
            assert checked["ok"] is True, checked["errors"]
            assert checked["errors"] == []
            assert checked["preview"] and checked["preview"]["surface"] == p["surface"]
            model = WritingPack.model_validate(p)
            assert model.id == p["id"] and model.schema_version == SCHEMA_VERSION
        assert set(SURFACES) == {"workflow", "chapter_view", "setting_panel"}
        assert "WritingPack v1" in PROTOCOL_SUMMARY and "bible.foreshadowing" in PROTOCOL_SUMMARY

    @pytest.mark.parametrize("mutate,needle", [
        (lambda p: p.update(schema_version="writing-pack.v2"), "不支持的 schema_version"),
        (lambda p: p.pop("schema_version"), "缺少 schema_version"),
        (lambda p: p.update(surface="chapter_view"), "workflow"),  # 缺 chapter_view 段
        (lambda p: p.update(chapter_view={"title": "多余", "columns": [{"id": "c", "label": "章", "source": "chapter_no"}]}), "不能提供无关段"),
        (lambda p: p.update(extra_top="x"), "不支持的字段"),
        (lambda p: p.update(id="Bad ID!"), "id"),
        (lambda p: p.update(accent="red"), "accent"),
        (lambda p: p.update(name="x"), "name"),
        (lambda p: p["workflow"].update(steps=[]), "steps"),
    ])
    def test_top_level_protocol_violations_are_rejected(self, mutate, needle):
        raw = copy.deepcopy(custom_workflow_pack())
        mutate(raw)
        res = validate_pack_dict(raw)
        assert res.ok is False and res.pack is None
        assert needle in " ".join(res.errors), res.errors

    @pytest.mark.parametrize("mutate,needle", [
        (lambda p: p["workflow"]["steps"][0].update(id="Bad Id"), "id"),
        (lambda p: p["workflow"]["steps"][0]["checklist"].append(""), "检查项需为 1–80"),
        (lambda p: p["workflow"]["steps"][0]["checklist"].append("字" * 81), "检查项需为 1–80"),
        (lambda p: p["workflow"]["steps"].append(copy.deepcopy(p["workflow"]["steps"][0])), "不能重复"),
        (lambda p: p["workflow"].update(steps=[{"id": "s", "label": "步", "checklist": ["ok"], "html": "<b>x</b>"}]), "不支持的字段"),
    ])
    def test_workflow_section_violations(self, mutate, needle):
        raw = custom_workflow_pack()
        mutate(raw)
        res = validate_pack_dict(raw)
        assert res.ok is False
        assert needle in " ".join(res.errors), res.errors

    @pytest.mark.parametrize("columns,needle", [
        ([{"id": "a", "label": "章", "source": "chapter_no"}, {"id": "b", "label": "章2", "source": "chapter_no"}], "不能重复引用"),
        ([{"id": "a", "label": "未知", "source": "secret_field"}], "source"),
        ([{"id": "a", "label": "章", "source": "chapter_no", "html": "<b>"}], "不支持的字段"),
        ([{"id": "Bad Id", "label": "章", "source": "chapter_no"}], "id"),
        ([], "columns"),
    ])
    def test_chapter_view_column_whitelist(self, columns, needle):
        raw = pack_by_id("suspense-chapter-board")
        raw["chapter_view"]["columns"] = columns
        res = validate_pack_dict(raw)
        assert res.ok is False
        assert needle in " ".join(res.errors), res.errors

    @pytest.mark.parametrize("group,needle", [
        ({"id": "g", "title": "梗概", "source": "bible.synopsis", "display": "chips", "fields": []}, "不支持版式"),
        ({"id": "g", "title": "人物", "source": "bible.characters", "display": "cards", "fields": ["relation"]}, "不支持字段"),
        ({"id": "g", "title": "前提", "source": "project.premise", "display": "list", "fields": ["genre"]}, "不支持字段"),
        ({"id": "g", "title": "未知", "source": "kg.events", "display": "cards", "fields": []}, "source"),
        ({"id": "g", "title": "人物", "source": "bible.characters", "display": "cards", "fields": ["role", "role"]}, "不能重复"),
        ({"id": "g", "title": "人物", "source": "bible.characters", "display": "cards", "fields": [], "max_items": 99}, "max_items"),
    ])
    def test_setting_panel_group_whitelist(self, group, needle):
        raw = pack_by_id("character-motive-panel")
        raw["setting_panel"]["groups"] = [group]
        res = validate_pack_dict(raw)
        assert res.ok is False
        assert needle in " ".join(res.errors), res.errors

    def test_duplicate_setting_groups_and_non_dict_rejected(self):
        raw = pack_by_id("character-motive-panel")
        raw["setting_panel"]["groups"].append(copy.deepcopy(raw["setting_panel"]["groups"][0]))
        res = validate_pack_dict(raw)
        assert res.ok is False and "不能重复" in " ".join(res.errors)
        assert validate_pack_dict([]).ok is False
        assert validate_pack_dict("not-a-pack").ok is False
        assert validate_pack_dict({}).ok is False

    def test_warning_for_chapter_view_without_locator_column(self):
        raw = pack_by_id("suspense-chapter-board")
        raw["chapter_view"]["columns"] = [{"id": "state", "label": "进度", "source": "chapter_status"}]
        checked = validate_with_preview(raw)
        assert checked["ok"] is True
        assert any("章号/章名" in w for w in checked["warnings"])


# ── 只读渲染 ───────────────────────────────────────────────────────────────

class TestWritingPackRuntime:
    def test_workflow_render_and_runtime_grouping(self):
        ctx = sample_context()
        workflow_pack = pack_by_id("suspense-workflow")
        rendered = render_pack(workflow_pack, ctx, revision=2)
        assert rendered["surface"] == "workflow" and rendered["pack_id"] == "suspense-workflow"
        assert rendered["revision"] == 2
        assert [s["label"] for s in rendered["steps"]] == ["开篇立约", "线索埋设", "收束与回收", "修订复核"]
        assert rendered["steps"][0]["checklist"][0]["id"] == "hook_promise_1"
        assert "核心悬念" in rendered["steps"][0]["checklist"][0]["text"]
        # runtime 三块分组 + 只含启用记录
        records = [
            {"id": "suspense-workflow", "revision": 1, "pack": workflow_pack, "enabled_at": "t1"},
            {"id": "suspense-chapter-board", "revision": 3, "pack": pack_by_id("suspense-chapter-board"), "enabled_at": "t2"},
            {"id": "character-motive-panel", "revision": 1, "pack": pack_by_id("character-motive-panel"), "enabled_at": "t3"},
        ]
        rt = render_runtime(1, "示例作品", ctx, records)
        assert rt["active_count"] == 3 and rt["project_title"] == "示例作品"
        assert len(rt["workflow"]) == 1 and len(rt["chapter_views"]) == 1 and len(rt["setting_panels"]) == 1
        assert rt["context_summary"] == {
            "outline_chapters": 3, "written_chapters": 1, "characters": 2,
            "foreshadowing": 2, "story_cards": 2,
        }
        assert rt["chapter_views"][0]["revision"] == 3
        empty = render_runtime(1, "空", ctx, [])
        assert empty["active_count"] == 0 and empty["workflow"] == [] and empty["chapter_views"] == []

    def test_chapter_view_renders_outline_progress_and_words(self):
        raw = pack_by_id("suspense-chapter-board")
        ctx = sample_context()
        rendered = render_pack(raw, ctx)
        assert rendered["total_chapters"] == 3
        assert rendered["outlined_chapters"] == 3 and rendered["written_chapters"] == 1
        row1, row2, row3 = rendered["rows"]
        assert [c["text"] for c in row1["cells"]] == ["第1章", "末班车票", "沈砚在旧书里翻出一张缺角的车票。", "已写正文", "3,700 字"]
        assert [c["text"] for c in row2["cells"]][-2:] == ["已列章纲", "0 字"]
        assert [c["text"] for c in row3["cells"]][-2:] == ["已列章纲", "0 字"]
        assert all(set(c) == {"id", "label", "source", "text"} for c in row1["cells"])
        assert rendered["footnotes"] and rendered["columns"][0]["source"] == "chapter_no"
        # 空项目不崩：没有章纲/正文/drafts 时 rows 为空
        empty = render_pack(raw, {"project": {"title": "空"}, "outline": [], "chapter_drafts": [], "generations": []})
        assert empty["rows"] == [] and empty["total_chapters"] == 0

    def test_chapter_view_handles_raw_json_strings_and_dict_outline(self):
        raw = pack_by_id("suspense-chapter-board")
        ctx = {
            "project": {"title": "旧项目", "genre": "悬疑"},
            "outline": json.dumps([
                {"title": "雨夜", "summary": "旧票出现"},
                {"title": "钟声", "summary": "水下传来钟声"},
            ], ensure_ascii=False),
            "plot_bible": json.dumps({"synopsis": "梗概"}, ensure_ascii=False),
            "chapter_drafts": [{"chapter_no": None, "segment_no": 2, "word_count": 0, "text": "一二三"}],
            "generations": [{"segment_no": 1, "chapter_range": "1-2", "text": "正文"}],
        }
        rendered = render_pack(raw, ctx)
        assert rendered["total_chapters"] == 2 and rendered["written_chapters"] == 2
        assert rendered["rows"][0]["cells"][1]["text"] == "雨夜"
        assert rendered["rows"][1]["cells"][3]["text"] == "已写正文"

    def test_setting_panel_renders_bible_cards_relationships_and_cards(self):
        raw = pack_by_id("character-motive-panel")
        rendered = render_pack(raw, sample_context())
        groups = {g["id"]: g for g in rendered["groups"]}
        assert groups["synopsis"]["items"][0]["text"].startswith("两位旧友")
        chars = groups["characters"]
        assert [i["title"] for i in chars["items"]] == ["沈砚", "顾临"]
        assert chars["items"][0]["fields"] == [
            {"key": "role", "label": "角色 / 身份", "value": "调查记者"},
            {"key": "motivation", "label": "动机", "value": "找到失踪的妹妹"},
        ]
        rel = groups["relations"]["items"][0]
        assert rel["title"] == "沈砚 × 顾临" and rel["fields"] == [{"key": "relation", "label": "关系", "value": "互相试探的旧友"}]
        assert [i["title"] for i in groups["foreshadowing"]["items"]] == ["第一章出现的旧车票", "每夜十点的钟声"]
        cards = groups["cards"]
        assert cards["items"][0]["title"] == "旧车票"
        assert any("旧车票" in f["value"] or "缺角" in f["value"] for f in cards["items"][0]["fields"])
        assert all(set(i) == {"title", "subtitle", "text", "fields"} for i in chars["items"])

    def test_setting_panel_max_items_truncates_and_empty_context_is_safe(self):
        raw = pack_by_id("character-motive-panel")
        raw["setting_panel"]["groups"] = [
            {"id": "chars", "title": "人物", "source": "bible.characters", "display": "list",
             "fields": ["role"], "max_items": 1},
            {"id": "meta", "title": "作品信息", "source": "project.meta", "display": "list",
             "fields": ["genre", "work_type", "target_length"], "max_items": 2},
            {"id": "missing", "title": "空伏笔", "source": "bible.foreshadowing", "display": "chips",
             "fields": [], "max_items": 3},
        ]
        ctx = sample_context()
        ctx["plot_bible"]["foreshadowing"] = []
        rendered = render_pack(raw, ctx)
        chars, meta, missing = rendered["groups"]
        assert chars["total"] == 2 and chars["shown"] == 1 and chars["truncated"] == 1
        assert [i["title"] for i in chars["items"]] == ["沈砚"]
        assert [f["value"] for f in meta["items"][0]["fields"]] == ["悬疑", "连载", "80,000 字"]
        assert missing["items"] == [] and missing["total"] == 0 and missing["empty_text"]
        empty = render_pack(raw, {"project": {"title": "空作品", "genre": "", "work_type": "short", "premise": ""},
                                  "plot_bible": {}, "story_cards": [], "outline": []})
        assert empty["groups"][0]["items"] == []  # 没有人物
        assert empty["groups"][2]["items"] == []  # 没有伏笔
        assert empty["groups"][1]["items"][0]["title"] == "空作品"
        assert [f["value"] for f in empty["groups"][1]["items"][0]["fields"]] == ["短篇"]

    def test_dry_run_catches_unknown_surface_and_bad_sources(self):
        errors, preview = dry_run_errors({"surface": "workflow", "id": "x", "name": "x", "workflow": {"steps": []}})
        assert errors and "没有任何步骤" in errors[0] and preview["steps"] == []
        errors, preview = dry_run_errors({"surface": "weird"})
        assert errors and preview is None
        # 结构合法但源里出现未登记 source 时预览/渲染仍拒绝（防御性）
        errors, preview = dry_run_errors({"surface": "setting_panel", "id": "x", "name": "x",
                                          "setting_panel": {"title": "x", "groups": [{"id": "g", "title": "g", "source": "nope"}]}})
        assert errors and preview is None


# ── 离线模板 / 助手循环 ────────────────────────────────────────────────────

class TestWritingPackAuthoring:
    def test_local_compose_routes_by_keywords(self):
        cases = [
            ("给悬疑连载做一套章节视图，能看到章名、章纲、进度和字数", "chapter_view", "悬疑章板（定制）"),
            ("做一个设定面板，突出人物动机和待回收伏笔", "setting_panel", "人物动机板（定制）"),
            ("给写作工作流加一套悬疑三幕检查清单", "workflow", "悬疑三幕工作流（定制）"),
        ]
        for prompt, surface, name in cases:
            pack, notes = compose_local(prompt)
            assert pack["surface"] == surface and pack["name"] == name
            assert notes and "未调用真实模型" in notes[0]
            assert validate_with_preview(pack)["ok"] is True
        with pytest.raises(LocalComposeError, match="只支持三类"):
            compose_local("帮我写一个自动续写插件")

    def test_local_edit_appends_checklist_item_to_workflow(self):
        existing = pack_by_id("suspense-workflow")
        pack, notes = compose_local("给工作流加一条检查项「每个线索都要有回收」", existing)
        assert pack["name"] == "悬疑三幕工作流（定制）"
        assert pack["workflow"]["steps"][0]["checklist"][-1] == "每个线索都要有回收"
        assert len(pack["workflow"]["steps"][0]["checklist"]) == 4
        assert len(existing["workflow"]["steps"][0]["checklist"]) == 3, "不得修改传入的现有包"
        assert "每个线索都要有回收" in notes[1]
        pack2, _ = compose_local("给工作流加一条检查项：核对时间线是否自洽", existing)
        assert pack2["workflow"]["steps"][0]["checklist"][-1] == "核对时间线是否自洽"
        with pytest.raises(LocalComposeError, match="用「」或冒号"):
            compose_local("给工作流加一条检查项", existing)
        with pytest.raises(LocalComposeError, match="只支持给「写作工作流」"):
            compose_local("给工作流加一条检查项「x」", pack_by_id("suspense-chapter-board"))

    def test_author_local_template_and_honest_failure(self, monkeypatch):
        monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: LocalFallbackLLMProvider())
        res = wp_author.author_writing_pack("做一个设定面板，突出人物动机")
        assert res.ok is True and res.source == "local_template" and res.pack["surface"] == "setting_panel"
        assert res.attempts[0]["phase"] == "local_template" and res.validation["ok"] is True
        assert any("未调用真实模型" in n for n in res.notes)
        bad = wp_author.author_writing_pack("帮我写一个自动续写插件")
        assert bad.ok is False and bad.source == "none" and "只支持三类" in bad.error
        too_short = wp_author.author_writing_pack("x")
        assert too_short.ok is False and "具体" in too_short.error

    def test_agent_mode_new_pack_failure_then_repair(self, monkeypatch):
        monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: None)
        good = custom_workflow_pack()
        bad = copy.deepcopy(good)
        bad["workflow"]["steps"][0]["checklist"] = []  # 触发校验失败
        provider = FakeProvider([
            json.dumps(bad, ensure_ascii=False),
            "not json at all",
            "```json\n" + json.dumps(good, ensure_ascii=False) + "\n```",
        ])
        res = wp_author.author_writing_pack("做一个日更节奏工作流", provider=provider, pack_id="my-daily-flow")
        assert res.ok is True and res.source == "llm"
        assert res.pack["id"] == "my-daily-flow"
        assert [a["phase"] for a in res.attempts] == ["validate", "parse", "complete"]
        assert res.usage == {"calls": 3, "prompt_tokens": 39, "completion_tokens": 21, "total_tokens": 60}
        assert res.attempts[0]["errors"] and "checklist" in " ".join(res.attempts[0]["errors"])
        # 第二次提示带上一轮错误修复反馈 + 协议
        assert "上一次输出没有通过" in provider.prompts[1] and "WritingPack v1" in provider.prompts[1]
        assert "上一次输出没有通过" in provider.prompts[2]
        assert any("第 3 次尝试通过" in n for n in res.notes)
        assert res.preview["surface"] == "workflow" and res.validation["ok"] is True

    def test_agent_mode_edit_existing_pack_keeps_surface_and_id(self, monkeypatch):
        monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: None)
        existing = pack_by_id("suspense-chapter-board")
        edited = copy.deepcopy(existing)
        edited["chapter_view"]["columns"].append({"id": "drafts", "label": "段数", "source": "draft_count"})
        edited["chapter_view"]["subtitle"] = "加上正文段数"
        provider = FakeProvider([json.dumps(edited, ensure_ascii=False)])
        res = wp_author.author_writing_pack(
            "在章板里加一列正文/草稿段数", existing_pack=existing, provider=provider,
            pack_id="suspense-chapter-board-custom",
        )
        assert res.ok is True and res.pack["id"] == "suspense-chapter-board-custom"
        assert res.pack["surface"] == "chapter_view"
        assert res.pack["chapter_view"]["columns"][-1]["source"] == "draft_count"
        assert "现有写作包" in provider.prompts[0] and "保持" in provider.prompts[0]

    def test_agent_mode_exhausted_attempts_fails_without_pretending(self, monkeypatch):
        monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: None)
        provider = FakeProvider(["{}", "{}", "{}"])
        res = wp_author.author_writing_pack("给写作工作流加一套三幕检查清单", provider=provider, max_attempts=3)
        assert res.ok is False and res.source == "llm" and len(res.attempts) == 3
        assert "连续输出" in res.error and "预览" in res.error
        assert res.validation["ok"] is False and res.preview is None

    def test_agent_call_error_falls_back_only_when_local_template_supports(self, monkeypatch):
        monkeypatch.setattr(wp_author, "build_role_provider", lambda *a, **k: None)
        res = wp_author.author_writing_pack("给悬疑作品做章节视图", provider=BrokenProvider())
        assert res.ok is True and res.source == "local_fallback"
        assert res.pack["surface"] == "chapter_view"
        assert any("真实模型不可用" in n and "upstream 503" in n for n in res.notes)
        assert res.usage["calls"] == 0
        failed = wp_author.author_writing_pack("帮我写一个自动续写插件", provider=BrokenProvider())
        assert failed.ok is False and failed.source == "llm"
        assert "模型调用失败" in failed.error and "upstream 503" in failed.error


# ── 存储 / 工坊 / 预览 / 按项目启停 ─────────────────────────────────────────

class TestWritingPackWorkshop:
    def test_store_seeds_builtins_idempotently_and_per_project_enable(self, tmp_path):
        store = WritingPackStore(tmp_path / "writing_packs")
        records = store.list_records()
        assert [r["id"] for r in records] == list(BUILTIN_PACK_IDS)
        assert all(r["builtin"] is True and r["enabled_projects"] == [] and r["revision"] == 1 for r in records)
        raw = (tmp_path / "writing_packs" / "packs" / "suspense-workflow.json")
        before = raw.read_text(encoding="utf-8")
        store.ensure_seeded()
        assert raw.read_text(encoding="utf-8") == before and len(store.list_records()) == 3
        # 按项目启停互不影响
        assert store.list_active(1) == [] and store.list_active(2) == []
        store.mark_enabled("suspense-workflow", 1)
        store.mark_enabled("character-motive-panel", 1)
        store.mark_enabled("suspense-chapter-board", 2)
        assert [r["id"] for r in store.list_active(1)] == ["suspense-workflow", "character-motive-panel"]
        assert [r["id"] for r in store.list_active(2)] == ["suspense-chapter-board"]
        store.mark_disabled("suspense-workflow", 1)
        assert [r["id"] for r in store.list_active(1)] == ["character-motive-panel"]
        assert store.get_record("suspense-workflow")["pack"]["id"] == "suspense-workflow"
        assert store.unique_pack_id("suspense-workflow") == "suspense-workflow-2"
        assert store.unique_pack_id("Bad ID!!") == store.new_id() or store.unique_pack_id("Bad ID!!").startswith("bad-id")
        assert store.get_record("no-such-pack") is None
        with pytest.raises(Exception):
            store._path("../escape")

    def test_workshop_generate_new_for_each_surface_and_edit_in_place_or_fork(self, tmp_path):
        store = WritingPackStore(tmp_path / "writing_packs")
        # 1) 新建三类自定义包（离线模板，不改内置）
        builtins_before = {r["id"]: copy.deepcopy(r["pack"]) for r in store.list_records() if r["builtin"]}
        prompts = {
            "chapter_view": "给悬疑连载做一套章节视图，能看到章名、章纲、进度和字数",
            "setting_panel": "做一个设定面板，突出人物动机和待回收伏笔",
            "workflow": "给写作工作流加一套悬疑三幕检查清单",
        }
        created = {}
        for surface, prompt in prompts.items():
            res = workshop.generate_pack(store, prompt)
            assert res["ok"] is True and res["created"] is True and res["edited"] is False and res["forked"] is False
            rec = res["record"]
            assert rec["pack"]["surface"] == surface and rec["builtin"] is False and rec["revision"] == 1
            assert rec["enabled_projects"] == [] and rec["generation"]["source"] == "local_template"
            assert rec["validation"]["ok"] is True and rec["preview"]["surface"] == surface
            assert rec["pack"]["id"] not in builtins_before
            created[surface] = rec
        assert len(store.list_records()) == 6
        assert {r["id"]: r["pack"] for r in store.list_records() if r["builtin"]} == builtins_before
        # 2) 编辑内置工作流 → fork 新草稿，内置不变
        fork = workshop.generate_pack(
            store, "给工作流加一条检查项「每个线索都要有回收」",
            pack_id="suspense-workflow", base_revision=1,
        )
        assert fork["created"] is True and fork["edited"] is False and fork["forked"] is True
        assert fork["forked_from"] == "suspense-workflow"
        fork_rec = fork["record"]
        assert fork_rec["id"].startswith("suspense-workflow-") and fork_rec["id"] != "suspense-workflow"
        assert fork_rec["pack"]["name"].startswith("悬疑三幕工作流（定制")
        assert store.get_record("suspense-workflow")["pack"] == builtins_before["suspense-workflow"]
        assert fork_rec["enabled_projects"] == []
        # 3) 编辑自定义工作流 → 原地 revision+1，重置启用项目
        store.mark_enabled(fork_rec["id"], 1)
        in_place = workshop.generate_pack(
            store, "给工作流加一条检查项：核对每章开头是否承接上一章",
            pack_id=fork_rec["id"], base_revision=1,
        )
        assert in_place["created"] is False and in_place["edited"] is True and in_place["forked"] is False
        rec2 = in_place["record"]
        assert rec2["id"] == fork_rec["id"] and rec2["revision"] == 2 and rec2["enabled_projects"] == []
        assert rec2["pack"]["workflow"]["steps"][0]["checklist"][-2:] == [
            "每个线索都要有回收", "核对每章开头是否承接上一章",
        ]
        assert store.list_active(1) == []
        # 4) 过期 revision / 缺 base_revision / 未知包
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.generate_pack(store, "给工作流加一条检查项「a」", pack_id=fork_rec["id"], base_revision=1)
        assert ei.value.status_code == 409
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.generate_pack(store, "给工作流加一条检查项「a」", pack_id=fork_rec["id"])
        assert ei.value.status_code == 422
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.generate_pack(store, "给工作流加一条检查项「a」", pack_id="missing-pack", base_revision=1)
        assert ei.value.status_code == 404
        # 5) 离线不支持的修改：明确失败，不落盘
        count_before = len(store.list_records())
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.generate_pack(store, "随便改点别的", pack_id="suspense-workflow", base_revision=1)
        assert ei.value.status_code == 422
        assert "离线编辑示范" in ei.value.message or "只支持" in ei.value.message
        assert len(store.list_records()) == count_before

    def test_validate_enable_disable_and_runtime_for_project(self, tmp_path):
        store = WritingPackStore(tmp_path / "writing_packs")
        val = workshop.validate_record(store, "suspense-chapter-board")
        assert val["ok"] is True and val["validation"]["ok"] is True and val["preview"]["surface"] == "chapter_view"
        # 启用前必须存在（项目存在性由 router 校验）
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.enable_record(store, "suspense-chapter-board", 1, revision=99)
        assert ei.value.status_code == 409
        en = workshop.enable_record(store, "suspense-chapter-board", 1, revision=1)
        assert en["ok"] is True and 1 in en["record"]["enabled_projects"]
        assert [r["id"] for r in store.list_active(1)] == ["suspense-chapter-board"]
        # 另一个项目未启用
        assert store.list_active(2) == []
        # 启用工作流与设定面板
        workshop.enable_record(store, "suspense-workflow", 1)
        workshop.enable_record(store, "character-motive-panel", 1)
        assert {r["id"] for r in store.list_active(1)} == set(BUILTIN_PACK_IDS)
        dis = workshop.disable_record(store, "suspense-workflow", 1)
        assert dis["ok"] is True and 1 not in dis["record"]["enabled_projects"]
        assert "suspense-workflow" not in {r["id"] for r in store.list_active(1)}
        assert store.list_active(2) == []
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.enable_record(store, "nope-nope", 1)
        assert ei.value.status_code == 404
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.disable_record(store, "nope-nope", 1)
        assert ei.value.status_code == 404
        # 损坏的包记录不能被启用（校验/预览不通过 → 422 且不标记启用）
        rec = store.get_record("character-motive-panel")
        rec["pack"]["setting_panel"]["groups"][0]["source"] = "bible.synopsis"  # 结构合法
        rec["pack"]["setting_panel"]["groups"][0]["display"] = "chips"  # 非法版式
        store.put_record(rec)
        with pytest.raises(workshop.WritingPackError) as ei:
            workshop.enable_record(store, "character-motive-panel", 2)
        assert ei.value.status_code == 422
        assert store.list_active(2) == []

    def test_runtime_for_project_reads_enabled_packs_from_session(self, tmp_path):
        # 用内存 DB + 最小真实行验证「只读现有项目数据」；不写任何业务表。
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app.db import Base
        from app.models import ChapterDraft, Generation, Project, StoryCard

        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        factory = sessionmaker(engine)
        with factory.begin() as db:
            db.add(Project(
                id=1, title="雨夜渡口", genre="悬疑", work_type="serial", premise="雨夜循环。",
                target_length=60000, generation_length=1500,
                outline=["第1章《靠岸》：旧船票出现。", "第2章《回摆》：钟声从水下传来。"],
                plot_bible={
                    "synopsis": "摆渡人在雨夜循环里寻找真相。",
                    "characters": [{"name": "阿澄", "role": "摆渡人", "motivation": "回家"}],
                    "relationships": [{"a": "阿澄", "b": "老周", "relation": "师徒"}],
                    "foreshadowing": ["旧船票背面的印章"],
                },
            ))
            db.add(StoryCard(project_id=1, kind="item", title="旧船票", fields={"summary": "褪色印章"}, enabled=True, sort_order=1))
            db.add(StoryCard(project_id=1, kind="item", title="已停用卡", fields={"summary": "不应出现"}, enabled=False, sort_order=2))
            db.add(ChapterDraft(project_id=1, segment_no=1, chapter_no=1, word_count=1800, text="x", status="editing", revision=1))
            db.add(Generation(project_id=1, segment_no=2, chapter_range="2", text="正文" * 500, source="ai"))
        store = WritingPackStore(tmp_path / "writing_packs")
        workshop.enable_record(store, "suspense-workflow", 1)
        workshop.enable_record(store, "suspense-chapter-board", 1)
        workshop.enable_record(store, "character-motive-panel", 1)
        with factory() as db:
            project = db.get(Project, 1)
            rt = workshop.runtime_for_project(store, db, project)
        assert rt["active_count"] == 3 and rt["project_title"] == "雨夜渡口"
        board = rt["chapter_views"][0]
        assert board["total_chapters"] == 2 and board["written_chapters"] == 2
        r1, r2 = board["rows"]
        assert [c["text"] for c in r1["cells"]] == ["第1章", "靠岸", "旧船票出现。", "已写正文", "1,800 字"]
        assert [c["text"] for c in r2["cells"]][-2:] == ["已写正文", "1,000 字"]
        panel = rt["setting_panels"][0]
        groups = {g["id"]: g for g in panel["groups"]}
        assert groups["characters"]["items"][0]["title"] == "阿澄"
        assert groups["cards"]["items"][0]["title"] == "旧船票"
        assert [i["title"] for i in groups["cards"]["items"]] == ["旧船票"], "disabled StoryCard 不得出现"
        assert groups["synopsis"]["items"][0]["text"] == "摆渡人在雨夜循环里寻找真相。"
        assert rt["workflow"][0]["pack_id"] == "suspense-workflow"
        assert rt["context_summary"]["written_chapters"] == 2
        # 读取不写库：重读 Project/StoryCard 未被改动
        with factory() as db:
            assert db.get(Project, 1).title == "雨夜渡口"
            assert db.query(StoryCard).count() == 2
