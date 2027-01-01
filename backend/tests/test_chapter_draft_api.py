"""作者草稿模式：自动保存 / 实时检查 / 提交入库 / 习惯档案隔离。"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import (
    ChapterDraft,
    ChapterDraftReview,
    Generation,
    GenerationSnapshot,
    Project,
    StoryCard,
    UserHabitProfile,
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _project(db) -> Project:
    project = Project(
        title="草稿测试",
        premise="一个遗物整理师追查母亲旧案。",
        outline=["第1章 起", "第2章 承"],
        generation_length=3000,
        target_length=300000,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_save_and_live_check(client, db):
    project = _project(db)
    saved = client.put(
        f"/api/projects/{project.id}/drafts/1",
        json={"text": "许砚把门推开。", "revision": 0},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["revision"] == 1
    assert body["word_count"] == len("许砚把门推开。")

    # 版本不一致 → 409（防两个标签页互相覆盖）。
    stale = client.put(
        f"/api/projects/{project.id}/drafts/1",
        json={"text": "另一份", "revision": 0},
    )
    assert stale.status_code == 409

    checked = client.post(
        f"/api/projects/{project.id}/drafts/1/live-check",
        json={"text": "许砚把门推开，" * 40, "cursor": 300},
    )
    assert checked.status_code == 200, checked.text
    data = checked.json()
    assert data["word_count"] > 200
    assert "beat" in data and "issues" in data and "missing" in data


def test_submit_writes_user_generation_and_review(client, db, monkeypatch):
    project = _project(db)
    saved = client.put(
        f"/api/projects/{project.id}/drafts/1",
        json={"text": "许砚把门推开。" * 30, "revision": 0},
    )
    revision = saved.json()["revision"]

    # 后台校验用独立 SessionLocal；测试里替换成 no-op，避免打真实库。
    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "许砚把门推开。" * 30, "revision": revision},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["segment_no"] == 1

    gen = db.get(Generation, data["generation_id"])
    assert gen is not None and gen.source == "user"
    assert gen.text.startswith("许砚把门推开。")
    draft = db.get(ChapterDraft, 1)
    assert draft is not None and draft.status == "submitted"
    assert db.get(ChapterDraftReview, data["review_id"]) is not None


def test_user_habit_profile_is_separate_from_reference_archive(db):
    """作者习惯写 user_habit_profiles；绝不写参考书档案（旧 `style_distills` 已删，R90）。"""
    from app.generation.draft_assist import (
        refresh_user_habit_profile, user_profile_key,
    )

    project = _project(db)
    text = "他站在门口，没进去。风从楼道里灌上来，带着一股旧纸味。" * 20
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text=text, source="user", summary={"text": ""},
    ))
    db.commit()

    row = refresh_user_habit_profile(db, project)
    assert row is not None
    assert row.profile_key == user_profile_key(project.id)
    content = json.loads(row.content_json)
    assert content["kind"] == "user_habit"
    assert content.get("features")
    # R90：旧文风档案库表/模型已删除 —— 模型层不该再有它，作者习惯只落在本表。
    import app.models as models_mod
    assert not hasattr(models_mod, "StyleDistill")
    assert db.query(UserHabitProfile).count() == 1


def test_ghost_max_chars_defaults_small_and_can_only_shrink():
    """行内补全默认只补一两行：默认 60 字，前端只能往小调，不能超过硬上限。"""
    from app.generation.draft_assist import (
        GHOST_DEFAULT_MAX_CHARS, GHOST_HARD_MAX_CHARS, ghost_max_chars,
    )

    assert GHOST_DEFAULT_MAX_CHARS <= 60
    assert ghost_max_chars(None) == GHOST_DEFAULT_MAX_CHARS
    # 要得更短 → 允许。
    assert ghost_max_chars(30) == 30
    # 要得更长 → 被默认值挡住（默认值本身就是上限）。
    assert ghost_max_chars(5000) == GHOST_DEFAULT_MAX_CHARS
    # 配置把默认值调大时，仍受硬上限约束。
    from app.config import settings

    original = settings.draft_ghost_max_chars
    try:
        settings.draft_ghost_max_chars = 9999
        assert ghost_max_chars(None) == GHOST_HARD_MAX_CHARS
    finally:
        settings.draft_ghost_max_chars = original


def test_ghost_prompt_is_inline_completion_not_continuation():
    """提示词必须是「接着作者这句话写完」，不是「另起一段续写」。"""
    from app.generation.draft_assist import build_ghost_prompt

    class _Project:
        id = 1
        premise = "旧案"
        outline = ["第1章 起"]
        style_profile = None
        style_narrative = None

    system, user, _used = build_ghost_prompt(
        None, _Project(), "许砚把门推开，屋里", "ai", chapter_no=1, max_chars=60,
    )
    # 定位是行内补全，不是续写作者。
    assert "行内补全" in system
    assert "接着这句话往下写完" in system
    assert "不要另起新段落" in system
    # 必须明令禁止以换行/缩进开头（否则前端会渲染成新段落）。
    assert "不要以换行开头" in system
    assert "60" in system
    # 必须把作者最后写到的位置单独给出来，模型才知道从哪接。
    assert "作者最后写到的位置" in user
    assert "许砚把门推开，屋里" in user


def test_ghost_trim_ends_on_sentence_boundary():
    """硬截断的续写要收在句末，不能停在半句。"""
    from app.routers.drafts import _trim_ghost

    text = "他推开门，屋里没有人。桌上放着一只杯子，杯口还有热气。窗外开始下雨。"
    out = _trim_ghost(text, 30)
    assert len(out) <= 30
    assert out.endswith("。")
    # 短于上限时原样返回。
    assert _trim_ghost("短句。", 120) == "短句。"
    # 流式循环 break 时长度**正好等于**上限，也必须回退到句末。
    exact = "他推开门，屋里没有人。桌上放着一只杯子，杯口还有热气。窗外开始下雨了"
    assert len(exact) == 34
    out = _trim_ghost(exact, 34)
    assert out.endswith("。") and len(out) < 34
    # 句末标点太靠前时退到分句标点，不能断在词中间。
    clause = "他把卷尺放回去，压住纸角，又拿手机拍了一张照片留底"
    out = _trim_ghost(clause, 20)
    assert out.endswith("，") and len(out) <= 20


def test_ghost_trim_strips_leading_newline_and_indent():
    """补全不能以换行/段落缩进开头，否则前端会渲染成「另起一段」。"""
    from app.routers.drafts import _trim_ghost

    assert _trim_ghost("\n他推开门。", 60) == "他推开门。"
    assert _trim_ghost("\n\n他推开门。", 60) == "他推开门。"
    assert _trim_ghost("\u3000\u3000他推开门。", 60) == "他推开门。"
    assert _trim_ghost("\r\n  他推开门。", 60) == "他推开门。"
    # 正文内部的换行不动（只剥开头）。
    assert _trim_ghost("他推开门。\n屋里没人。", 60) == "他推开门。\n屋里没人。"


def test_run_draft_review_writes_report_and_refreshes_habit(db, monkeypatch):
    """后台校验：规则 + 模型报告落库，并刷新作者习惯档案；不改正文。"""
    from sqlalchemy.orm import sessionmaker

    import app.db as db_mod
    import app.llm.provider as provider_mod
    from app.agents.draft_review import run_draft_review

    project = _project(db)
    text = "他站在门口，没进去。风从楼道里灌上来，带着一股旧纸味。" * 20
    gen = Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text=text, source="user", summary={"text": ""},
    )
    db.add(gen)
    db.flush()
    review = ChapterDraftReview(
        project_id=project.id, generation_id=gen.id,
        stage="submit", status="running",
    )
    db.add(review)
    db.commit()
    review_id = review.id

    class StubProvider:
        def chat(self, _system, _user):
            return '{"verdict":"ok","issues":[{"severity":"info","message":"开局略慢"}]}'

    monkeypatch.setattr(db_mod, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(provider_mod, "get_llm_provider", lambda: StubProvider())

    run_draft_review(review_id)

    db.expire_all()
    row = db.get(ChapterDraftReview, review_id)
    assert row is not None and row.status == "done"
    assert row.verdict in ("ok", "warn")
    assert row.model_participated is True
    report = json.loads(row.report_json)
    assert report["note"]
    assert db.query(UserHabitProfile).count() == 1
    # 正文一个字没动。
    assert db.get(Generation, gen.id).text == text


# ---------------------------------------------------------------------------
# 草稿上下文 / 实时体检
# ---------------------------------------------------------------------------


def test_draft_context_carries_outline_items_and_flags(client, db):
    """上下文要带本章大纲、目标字数、道具卡，以及「已有正文/已有习惯档案」两个开关。"""
    project = _project(db)
    project.plot_bible = {
        "characters": [
            {
                "name": "许砚",
                "role": "主角",
                "card": {"声纹": {"自称": "我", "语气底色": "克制", "禁用词": ["人家"]}},
            }
        ]
    }
    db.add(StoryCard(project_id=project.id, kind="item", title="录音笔", enabled=True))
    db.commit()

    resp = client.get(f"/api/projects/{project.id}/draft-context/1")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["chapter_label"] == "第1章"
    assert data["outline_entry"] == "第1章 起"
    assert data["target_chars"] == 3000
    assert [c["name"] for c in data["characters"]] == ["许砚"]
    assert data["characters"][0]["banned"] == ["人家"]
    assert [i["name"] for i in data["items"]] == ["录音笔"]
    # 还没写过正文、也还没有作者习惯档案。
    assert data["has_generation"] is False
    assert data["has_user_profile"] is False
    assert data["draft"]["exists"] is False
    assert data["draft"]["revision"] == 0


def test_live_check_short_text_asks_for_more(client, db):
    """正文太短时不做体检，只提示先写一段（避免满屏噪音）。"""
    project = _project(db)
    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/live-check",
        json={"text": "许砚把门推开。"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["issues"] == []
    assert data["missing"] == []
    assert "太短" in data["note"]


def test_live_check_reports_missing_character_and_banned_word(client, db):
    """实时体检：角色没出现、说了禁用词都要报出来（零 LLM，可复现）。"""
    project = _project(db)
    project.plot_bible = {
        "characters": [
            {"name": "许砚", "card": {"声纹": {"禁用词": ["人家"]}}},
            {"name": "罗建平", "card": {}},
        ]
    }
    db.commit()

    text = "许砚把门推开，屋里没有人。" * 30 + "人家早走了。"
    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/live-check",
        json={"text": text, "cursor": len(text)},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "罗建平" in data["missing"]
    kinds = {i["kind"] for i in data["issues"]}
    assert "ooc" in kinds
    assert any("禁用词" in i["message"] for i in data["issues"])


# ---------------------------------------------------------------------------
# 提交：覆盖旧正文留快照 / 空正文 / 版本冲突
# ---------------------------------------------------------------------------


def test_submit_overwrites_existing_generation_with_snapshot(client, db, monkeypatch):
    """同段已有 AI 正文时，手写提交要覆盖它，并把旧正文留成可回滚快照。"""
    project = _project(db)
    old_text = "旧正文。" * 40
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text=old_text, source="ai", summary={"text": "旧摘要"},
    ))
    db.commit()

    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    new_text = "许砚把门推开。" * 30
    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": new_text, "revision": 0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    gen = db.get(Generation, data["generation_id"])
    assert gen.text == new_text
    assert gen.source == "user"
    # 旧正文进了快照，且带前后哈希。
    snap = db.query(GenerationSnapshot).filter_by(
        project_id=project.id, segment_no=1
    ).one()
    assert snap.before_text == old_text
    assert snap.after_text == new_text
    assert snap.operation == "user_draft"
    assert snap.before_hash and snap.after_hash


def test_submit_writes_dict_summary_and_refreshes_summary_chain(client, db, monkeypatch):
    """摘要必须是 `{"text": ...}` 字典，且要同步进项目摘要链。

    回归：`provider.summarize()` 返回**字符串**，直接落库会让
    `rebuild_summary_tree` 抛 `'str' object has no attribute 'get'`；
    只改 `gen.summary` 而不动 `project.summary_tree` 则会让下一次生成
    继续读到旧正文的摘要（手写内容等于没进前情）。
    """
    from app.generation.summary_tree import empty_tree, record_l1

    project = _project(db)
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text="旧正文。" * 40, source="ai", summary={"text": "旧摘要"},
    ))
    tree = empty_tree()
    record_l1(tree, 1, "旧摘要")
    project.summary_tree = tree
    project.summary = ["旧摘要"]
    db.commit()

    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "许砚把门推开。" * 30, "revision": 0},
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    gen = db.get(Generation, resp.json()["generation_id"])
    assert isinstance(gen.summary, dict)
    assert gen.summary.get("text")

    proj = db.get(Project, project.id)
    assert proj.summary_tree["l1"]["1"] == gen.summary["text"]
    assert proj.summary == [gen.summary["text"]]
    # 下一次生成读到的前情就是新摘要。
    from app.generation.engine import _prior_summaries

    assert _prior_summaries(proj) == [gen.summary["text"]]


def test_submit_marks_derived_state_pending_rebuild(client, db, monkeypatch):
    """覆盖已有正文时：派生数据要标待重建，重建入口才打得开。"""
    project = _project(db)
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text="旧正文。" * 40, source="ai", summary={"text": "旧摘要"},
    ))
    db.commit()

    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "许砚把门推开。" * 30, "revision": 0},
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    timeline = db.get(Project, project.id).plot_timeline or {}
    state = timeline.get("derived_state") or {}
    assert state.get("kg") == "pending_rebuild"
    assert state.get("facts") == "pending_rebuild"
    assert timeline.get("body_revision_requires_review")


def test_submit_new_segment_does_not_block_generation(client, db, monkeypatch):
    """新写一段（不是覆盖）不该打「待重建」标记，否则每写一章都要先重建。"""
    project = _project(db)

    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "许砚把门推开。" * 30, "revision": 0},
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    proj = db.get(Project, project.id)
    timeline = proj.plot_timeline or {}
    assert not timeline.get("body_revision_requires_review")
    assert not (timeline.get("derived_state") or {}).get("kg")
    # 但摘要链照样要登记，下一次生成才读得到这一段。
    assert proj.summary_tree["l1"]["1"]


def test_submit_snapshot_records_bible_hash_so_rollback_works(client, db, monkeypatch):
    """快照必须记下设定指纹，否则回滚会被误判成「设定变过」而永远拒绝。"""
    from app.agents.dialog.rollback import rollback_snapshot

    project = _project(db)
    project.plot_bible = {"characters": [{"name": "许砚"}]}
    old_text = "旧正文。" * 40
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text=old_text, source="ai", summary={"text": "旧摘要"},
    ))
    db.commit()

    import app.agents.draft_review as review_mod

    monkeypatch.setattr(review_mod, "run_draft_review", lambda _id: None)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "许砚把门推开。" * 30, "revision": 0},
    )
    assert resp.status_code == 200, resp.text

    snap = db.query(GenerationSnapshot).filter_by(
        project_id=project.id, segment_no=1
    ).one()
    assert snap.bible_hash, "快照没记设定指纹，回滚会被 bible_changed_since_snapshot 拒绝"

    out = rollback_snapshot(db, db.get(Project, project.id), snap.id)
    assert out.get("ok") is True
    db.expire_all()
    gen = db.query(Generation).filter_by(
        project_id=project.id, segment_no=1
    ).one()
    assert gen.text == old_text
    assert gen.summary == {"text": "旧摘要"}


def test_submit_rejects_empty_text_and_stale_revision(client, db):
    """空正文 422；revision 与库里不一致 409（防两个标签页互相覆盖）。"""
    project = _project(db)
    empty = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "   ", "revision": 0},
    )
    assert empty.status_code == 422

    saved = client.put(
        f"/api/projects/{project.id}/drafts/1",
        json={"text": "许砚把门推开。", "revision": 0},
    )
    assert saved.json()["revision"] == 1

    stale = client.post(
        f"/api/projects/{project.id}/drafts/1/submit",
        json={"text": "另一份正文。", "revision": 0},
    )
    assert stale.status_code == 409
    assert "已在别处更新" in stale.json()["detail"]["message"]


def test_draft_review_is_scoped_to_project(client, db):
    """校验报告按项目隔离：别的项目拿同一个 review_id 必须 404。"""
    project = _project(db)
    other = Project(title="另一个项目", premise="无关", outline=["第1章 起"])
    db.add(other)
    db.commit()

    review = ChapterDraftReview(
        project_id=project.id, stage="submit", status="done", verdict="ok",
    )
    db.add(review)
    db.commit()

    ok = client.get(f"/api/projects/{project.id}/draft-reviews/{review.id}")
    assert ok.status_code == 200
    assert ok.json()["verdict"] == "ok"

    denied = client.get(f"/api/projects/{other.id}/draft-reviews/{review.id}")
    assert denied.status_code == 404


# ---------------------------------------------------------------------------
# 续写建议：SSE 截断、输出预算、三种补写模式
# ---------------------------------------------------------------------------


class _StubGhostProvider:
    """假渠道：记录 variant 参数，按块吐固定文本。"""

    def __init__(self, chunks: list[str]) -> None:
        self.chunks = chunks
        self.variant_kwargs: dict | None = None

    def variant(self, **kwargs):
        self.variant_kwargs = kwargs
        return self

    def stream_chat(self, _system: str, _user: str):
        yield from self.chunks


def _read_sse(resp) -> list[dict]:
    events: list[dict] = []
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: "):]))
    return events


def test_ghost_stream_truncates_to_limit_and_ends_on_sentence(client, db, monkeypatch):
    """续写建议按字符上限截断，并收在句末；输出预算按「几行」给，且关掉思考。"""
    project = _project(db)
    provider = _StubGhostProvider([
        "他推开门，屋里没有人。",
        "桌上放着一只杯子，杯口还有热气。",
        "窗外开始下雨了，雨点砸在铁皮棚上。",
    ])
    import app.llm.provider as provider_mod

    monkeypatch.setattr(provider_mod, "get_llm_provider", lambda: provider)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/ghost-stream",
        json={"text": "许砚把门推开。", "mode": "ai", "max_chars": 40},
    )
    assert resp.status_code == 200, resp.text
    events = _read_sse(resp)
    done = [e for e in events if e["type"] == "done"][-1]

    assert done["max_chars"] == 40
    assert len(done["ghost"]) <= 40
    assert done["ghost"].endswith("。")
    # 流式增量拼起来不超过上限（到点就 break，不再继续读流）。
    streamed = "".join(e["text"] for e in events if e["type"] == "delta")
    assert len(streamed) <= 40
    # 输出预算：要留够给思考型模型（实测 disabled 不生效，reasoning 会吃 100–620 token）。
    assert provider.variant_kwargs is not None
    assert provider.variant_kwargs["thinking_off"] is True
    assert provider.variant_kwargs["max_tokens"] >= 1200


def test_ghost_stream_retries_once_when_thinking_eats_budget(client, db, monkeypatch):
    """思考把预算吃光、正文为空时，换更大预算重试一次；仍为空则如实报错。"""
    project = _project(db)

    class _EmptyThenOk:
        def __init__(self) -> None:
            self.calls = 0
            self.budgets: list[int] = []

        def variant(self, **kwargs):
            self.budgets.append(int(kwargs.get("max_tokens") or 0))
            return self

        def stream_chat(self, _system: str, _user: str):
            self.calls += 1
            if self.calls == 1:
                return iter([])  # 第一次：思考吃光预算，正文 0 字
            return iter(["他推开门，屋里没有人。"])

    provider = _EmptyThenOk()
    import app.llm.provider as provider_mod

    monkeypatch.setattr(provider_mod, "get_llm_provider", lambda: provider)

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/ghost-stream",
        json={"text": "许砚把门推开。", "mode": "ai", "max_chars": 120},
    )
    events = _read_sse(resp)
    done = [e for e in events if e["type"] == "done"][-1]
    assert done["ghost"] == "他推开门，屋里没有人。"
    assert provider.calls == 2
    # 第二次的预算必须比第一次大。
    assert provider.budgets[1] > provider.budgets[0]


def test_ghost_stream_reports_error_when_still_empty_after_retry(client, db, monkeypatch):
    """重试后仍为空：明确报错，不返回空 ghost 让人以为按钮坏了。"""
    project = _project(db)

    class _AlwaysEmpty:
        def variant(self, **_kwargs):
            return self

        def stream_chat(self, _system: str, _user: str):
            return iter([])

    import app.llm.provider as provider_mod

    monkeypatch.setattr(provider_mod, "get_llm_provider", lambda: _AlwaysEmpty())

    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/ghost-stream",
        json={"text": "许砚把门推开。", "mode": "ai"},
    )
    events = _read_sse(resp)
    assert events and events[0]["type"] == "error"
    assert "再试一次" in events[0]["message"]


def test_ghost_stream_reports_error_without_channel(client, db, monkeypatch):
    """没有可用模型渠道时明确报错，不返回空 ghost 让人以为按钮坏了。"""
    project = _project(db)
    import app.llm.provider as provider_mod

    monkeypatch.setattr(
        provider_mod, "get_llm_provider", lambda: provider_mod.LocalFallbackLLMProvider()
    )
    resp = client.post(
        f"/api/projects/{project.id}/drafts/1/ghost-stream",
        json={"text": "许砚把门推开。", "mode": "ai"},
    )
    events = _read_sse(resp)
    assert events and events[0]["type"] == "error"
    assert "模型渠道" in events[0]["message"]


def test_ghost_prompt_modes_and_user_profile_fallback(db):
    """三种补写模式：蒸馏/纯 AI 不读作者档案；作者档案缺失时如实退回纯 AI。"""
    from app.generation.draft_assist import build_ghost_prompt

    project = _project(db)
    project.style_profile = {
        "feat": {
            "句长均值": {"mean": 18.0, "std": 6.0},
            "句长CV": {"mean": 0.42},
            "段均句数": {"mean": 3.1},
            "段长CV": {"mean": 0.55},
            "对白字占比": {"mean": 0.27},
            "对白段占比": {"mean": 0.31},
            "逗号密度": {"mean": 42.0},
            "句号密度": {"mean": 18.0},
            "感叹号密度": {"mean": 1.2},
            "问号密度": {"mean": 2.4},
            "省略号密度": {"mean": 0.8},
            "比喻密度": {"p90": 3.0},
            "情绪直陈密度": {"p90": 2.0},
            "段尾升华率": {"p90": 0.1},
            "四字格密度": {"mean": 5.0},
            "短串占比": {"mean": 0.3},
        },
        "unit_chars": 3000,
    }
    db.commit()

    system, user, used = build_ghost_prompt(
        db, project, "已有正文。", "distill", chapter_no=1, max_chars=120,
    )
    assert used["kind"] == "distill"
    assert "文体基线" in user
    assert "行内补全" in system

    _s, user_ai, used_ai = build_ghost_prompt(
        db, project, "已有正文。", "ai", chapter_no=1, max_chars=120,
    )
    assert used_ai["kind"] == "ai"
    assert "文体基线" not in user_ai
    assert "不模仿任何既有文风" in user_ai

    # 还没有作者习惯档案 → 退回纯 AI，并带上原因。
    _s, _u, used_user = build_ghost_prompt(
        db, project, "已有正文。", "user", chapter_no=1, max_chars=120,
    )
    assert used_user["kind"] == "ai"
    assert used_user["fallback"] == "no_user_profile"


def test_ghost_prompt_uses_user_habit_when_available(db):
    """有作者习惯档案时，提示里要出现统计特征，且不混入参考书档案。"""
    from app.generation.draft_assist import (
        build_ghost_prompt, refresh_user_habit_profile,
    )

    project = _project(db)
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text="他站在门口，没进去。风从楼道里灌上来，带着一股旧纸味。" * 20,
        source="user", summary={"text": ""},
    ))
    db.commit()
    refresh_user_habit_profile(db, project)

    _system, user, used = build_ghost_prompt(
        db, project, "已有正文。", "user", chapter_no=1, max_chars=120,
    )
    assert used["kind"] == "user"
    assert used["key"] == f"user:{project.id}"
    assert "作者本人写法的统计特征" in user
    assert "文体基线" not in user

