"""批次二（2026-12-08）写操作卡片的契约回归。

守四件事：

1. 每个新 kind 的 endpoint / method 与后端路由一致，路径参数由服务端拼好；
2. 破坏性 kind 一定带 `destructive=True` + `confirm_phrase`，前端才有二次确认；
3. 端点模板缺路径参数时 fail loud，不把 `{version_id}` 发给后端；
4. `collect_operation_cards` 只收 `propose_operation` 产出、且属于本项目的卡。
"""

import pytest

from app.agents.pending_actions import (
    PENDING_ACTION_KINDS,
    build_operation_card,
    build_pending_action,
    collect_operation_cards,
)


def _card(kind: str, **kwargs):
    return build_operation_card(
        kind=kind,
        title="测试卡",
        detail={},
        body=kwargs.pop("body", {"project_id": 7}),
        **kwargs,
    )


def test_new_kinds_are_registered():
    for kind in (
        "snapshot_rollback", "snapshot_rollback_group", "version_restore",
        "proposal_apply", "proposal_apply_selected", "distill_start",
        "distill_apply", "kg_rebuild", "kg_worker_requeue",
        "kg_worker_recover", "kg_worker_backfill", "kg_exemption_delete",
        "bible_character_remove", "corpus_clean", "genre_pack_research",
        "chapter_outline_put", "chapter_outline_remove",
        "material_add", "material_update", "material_delete",
        "story_card_add", "story_card_update", "story_card_delete",
        "power_system_save", "power_system_clear",
        "dungeons_save", "dungeons_clear",
        "character_template_apply", "character_template_clear",
        "character_card_save", "book_digest_start",
        "genre_pack_save", "genre_pack_toggle", "genre_pack_delete",
    ):
        assert kind in PENDING_ACTION_KINDS, kind


def test_chapter_outline_endpoints_and_methods():
    """章纲编辑：单章 PUT / 单章 DELETE，路径参数是 chapter。"""
    put = _card(
        "chapter_outline_put",
        body={"entry": "第2章《验证》：陈默去查铜镜。", "confirm": True,
              "expected_fingerprint": "fp"},
        path_params={"project_id": 7, "chapter": 2},
    )
    assert put["endpoint"] == "/api/projects/7/chapter-outline/2"
    assert put["method"] == "PUT"

    delete = _card(
        "chapter_outline_remove",
        path_params={"project_id": 7, "chapter": 2},
        query={"expected_fingerprint": "fp"},
    )
    assert delete["endpoint"].startswith("/api/projects/7/chapter-outline/2?")
    assert delete["method"] == "DELETE"
    assert delete["detail"]["destructive"] is True


def test_endpoints_and_methods_match_backend_routes():
    cases = {
        "snapshot_rollback": ("/api/assistant/snapshots/rollback", "POST"),
        "snapshot_rollback_group": ("/api/assistant/snapshots/rollback-group", "POST"),
        "proposal_apply_selected": ("/api/assistant/proposals/apply-selected", "POST"),
        "distill_start": ("/api/projects/7/distill", "POST"),
        "kg_rebuild": ("/api/projects/7/build-kg-from-generations", "POST"),
        "kg_worker_backfill": ("/api/projects/7/kg-v3/worker/backfill", "POST"),
        "bible_character_remove": ("/api/projects/7/bible/characters/remove", "POST"),
        "corpus_clean": ("/api/assistant/clean-corpus", "POST"),
        "genre_pack_research": ("/api/genre-packs/research", "POST"),
    }
    for kind, (endpoint, method) in cases.items():
        card = _card(kind, path_params={"project_id": 7})
        assert card["endpoint"] == endpoint, kind
        assert card["method"] == method, kind


def test_path_params_are_substituted_not_left_as_placeholders():
    card = _card(
        "version_restore",
        body={"action": "restore"},
        path_params={"version_id": 12},
    )
    assert card["endpoint"] == "/api/assistant/versions/12/restore"
    assert "{" not in card["endpoint"]

    card = _card(
        "proposal_apply",
        body={"action": "apply"},
        path_params={"proposal_id": 3},
    )
    assert card["endpoint"] == "/api/assistant/proposals/3/apply"


def test_missing_path_param_fails_loud():
    with pytest.raises(ValueError):
        build_pending_action(
            kind="version_restore", title="x", detail={}, body={},
        )


def test_destructive_kinds_carry_confirm_phrase():
    for kind in (
        "snapshot_rollback", "snapshot_rollback_group", "version_restore",
        "proposal_apply", "proposal_apply_selected", "kg_rebuild",
        "kg_exemption_delete", "bible_character_remove",
    ):
        card = _card(kind, path_params={"project_id": 7, "version_id": 1,
                                        "proposal_id": 1})
        assert card["detail"]["destructive"] is True, kind
        assert card["detail"]["confirm_phrase"], kind


def test_non_destructive_kind_has_no_forced_danger_flag():
    card = _card("distill_start", path_params={"project_id": 7})
    assert "destructive" not in card["detail"]


def test_query_params_are_encoded_into_endpoint():
    card = _card(
        "kg_exemption_delete",
        path_params={"project_id": 7},
        query={"rule": "dead_character_has_hole", "entity": "张三"},
    )
    assert card["method"] == "DELETE"
    assert card["endpoint"].startswith("/api/projects/7/kg-v3/exemptions?")
    assert "rule=dead_character_has_hole" in card["endpoint"]
    # 中文必须被 percent-encode，不能把原始字符塞进 URL。
    assert "张三" not in card["endpoint"]


def test_material_and_story_card_endpoints():
    """素材包 / 设定卡：增 POST、改 PATCH、删 DELETE，路径参数已替换。"""
    add = _card("material_add", body={"title": "x"}, path_params={"project_id": 7})
    assert add["endpoint"] == "/api/projects/7/materials"
    assert add["method"] == "POST"

    upd = _card(
        "material_update",
        body={"summary": "y"},
        path_params={"project_id": 7, "material_id": 3},
    )
    assert upd["endpoint"] == "/api/projects/7/materials/3"
    assert upd["method"] == "PATCH"

    rm = _card(
        "material_delete",
        path_params={"project_id": 7, "material_id": 3},
    )
    assert rm["method"] == "DELETE"
    assert rm["detail"]["destructive"] is True

    card_add = _card(
        "story_card_add", body={"kind": "scene", "title": "x"},
        path_params={"project_id": 7},
    )
    assert card_add["endpoint"] == "/api/projects/7/story-cards"
    assert card_add["method"] == "POST"

    card_upd = _card(
        "story_card_update", body={"title": "y"},
        path_params={"project_id": 7, "card_id": 4},
    )
    assert card_upd["endpoint"] == "/api/projects/7/story-cards/4"
    assert card_upd["method"] == "PATCH"

    card_rm = _card(
        "story_card_delete", path_params={"project_id": 7, "card_id": 4},
    )
    assert card_rm["method"] == "DELETE"
    assert card_rm["detail"]["destructive"] is True


def test_project_asset_endpoints_and_methods():
    """力量体系 / 副本结构 / 人物模板：整表保存是 POST，取消模板是 DELETE。"""
    power = _card(
        "power_system_save",
        body={"power_system": {"体系": []}, "tiers": []},
        path_params={"project_id": 7},
    )
    assert power["endpoint"] == "/api/projects/7/power-system"
    assert power["method"] == "POST"

    power_clear = _card(
        "power_system_clear",
        body={"power_system": {}, "tiers": []},
        path_params={"project_id": 7},
    )
    assert power_clear["method"] == "POST"
    assert power_clear["detail"]["destructive"] is True

    dungeons = _card(
        "dungeons_save", body={"dungeons": []},
        path_params={"project_id": 7},
    )
    assert dungeons["endpoint"] == "/api/projects/7/dungeons"
    assert dungeons["method"] == "POST"

    dungeons_clear = _card(
        "dungeons_clear", body={"dungeons": []},
        path_params={"project_id": 7},
    )
    assert dungeons_clear["detail"]["destructive"] is True
    assert dungeons_clear["detail"]["confirm_phrase"]

    apply = _card(
        "character_template_apply",
        body={"template_id": "full:abc:12345678"},
        path_params={"project_id": 7},
    )
    assert apply["endpoint"] == "/api/projects/7/character-templates/apply"
    assert apply["method"] == "POST"

    clear = _card("character_template_clear", path_params={"project_id": 7})
    assert clear["endpoint"] == "/api/projects/7/character-template"
    assert clear["method"] == "DELETE"


def test_character_card_digest_genre_pack_endpoints():
    """角色卡 POST / 全书摘要 POST / 方法包：保存 POST、启停 PATCH、删除 DELETE。"""
    card = _card(
        "character_card_save", body={"name": "陈默", "card": {}},
        path_params={"project_id": 7},
    )
    assert card["endpoint"] == "/api/projects/7/character-cards"
    assert card["method"] == "POST"

    digest = _card(
        "book_digest_start", body={"novel_id": 3},
        path_params={"project_id": 7},
    )
    assert digest["endpoint"] == "/api/projects/7/digests"
    assert digest["method"] == "POST"

    save = _card("genre_pack_save", body={"pack": {}})
    assert save["endpoint"] == "/api/genre-packs"
    assert save["method"] == "POST"

    toggle = _card(
        "genre_pack_toggle", body={"status": "active"},
        path_params={"pack_id": "zhongtian"},
    )
    assert toggle["endpoint"] == "/api/genre-packs/zhongtian"
    assert toggle["method"] == "PATCH"

    removed = _card("genre_pack_delete", path_params={"pack_id": "zhongtian"})
    assert removed["method"] == "DELETE"
    assert removed["detail"]["destructive"] is True


def test_collect_operation_cards_filters_by_project_and_prefix():
    results = {
        "propose_operation": {
            "ok": True,
            "pending_action": {"kind": "distill_start", "body": {"project_id": 7}},
        },
        "propose_operation:1": {
            "ok": True,
            "card": {"kind": "kg_rebuild", "body": {"project_id": 7}},
        },
        # 跨项目的卡：点确认必然 404，必须丢弃。
        "propose_operation:2": {
            "ok": True,
            "pending_action": {"kind": "distill_start", "body": {"project_id": 99}},
        },
        # 其他工具的结果不参与收集。
        "list_actions": {"actions": []},
    }
    cards = collect_operation_cards(results, project_id=7)
    assert [c["kind"] for c in cards] == ["distill_start", "kg_rebuild"]


def test_collect_operation_cards_tolerates_garbage():
    assert collect_operation_cards(None, 7) == []
    assert collect_operation_cards({"propose_operation": "boom"}, 7) == []
    assert collect_operation_cards(
        {"propose_operation": {"ok": False, "note": "没有可回滚的快照"}}, 7
    ) == []
