"""以临时 SQLite 跑完整的单章写前、同步/SSE、落库、回执与断流流程。"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as database
from app.config import settings
from app.generation import chapter_state, engine, ensemble, ensemble_consent, inflight, opening_seeds, timeline
from app.llm import provider
from app.methods import auto
from app.models import AgentRun, Generation, Project, StoryCard
from app.routers import diagnostics, generation, story_cards
from app.web_search import service as search
from test_ensemble import CAST, SCENE, Model, finish

OLD = "剧院正在换椅子。门卫把一把铜钥匙交给沈郁，沈郁揣进衣兜。裴宜站在街边等他。"
DRAFT = """“这几个字你自己认得吗？”林未踮起脚，把那张纸从玻璃上揭下来，折了两折。

“哎，还我。”沈郁伸手去夺，胶带粘着衣袖，扯下一截线。

裴宜的手还摊着。沈郁把铜钥匙交给裴宜，裴宜接过来，在手心里掂了一下。

“哟，门房的差事也归我啦？”

“明早九点锁门。来不来随你。”

“来得及。”裴宜低头按住箱角，试了两下，终于把那只坏掉的拉链头扯掉了。“我把车票退了。”

林未还在跟那半张纸较劲，背冲着他们喊，“你俩谁买胶带了？我得把这窟窿补上。”

沈郁伸手去接她的箱子。这回她没把手让开。"""
REQUEST = {"project_id": 91, "foreshadow_mode": "auto", "instruction": "不要直接告白。"}


class Writer(Model):
    def __init__(self):
        super().__init__()
        self.written = []
        self.crash = False

    def chat(self, system, user, *args, **kw):
        if system in (ensemble.SELECT, opening_seeds.SYSTEM) or system.endswith(ensemble.INERT):
            return super().chat(system, user, **kw)
        if system == chapter_state.EXTRACT:
            rows = json.loads(user)["body"]
            event = dict(actor="沈郁", value="铜钥匙", paragraphs=[next(n for n, s in rows if "铜钥匙" in s)])
            if "衣兜" in str(rows):
                event.update(kind="持有")
            else:
                event.update(kind="交给", other="裴宜")
            return json.dumps({"events": [event]})
        if system == chapter_state.VERIFY:
            return '{"checks":["成立"],"missing":[]}'
        if "JSON" in system and ensemble.WRITER not in user:
            return "{}"
        return self.write(user)

    def write(self, user):
        self.written.append(user)
        if self.crash:
            raise RuntimeError("fixture chat 调用失败")
        return DRAFT

    def summarize(self, *args, **kw):
        return "沈郁将钥匙交给裴宜，裴宜退了车票。"

    def stream_chat_events(self, system, user, *args, **kwargs):
        self.last_finish_reason = "stop"
        yield "content", self.write(user)

    def complete_message(self, *args, **kwargs):
        return dict(content="{}", tool_calls=[], finish_reason="stop", usage=None, model="flash")


@pytest.fixture
def app(tmp_path, monkeypatch):
    sql = create_engine("sqlite:///" + (tmp_path / "ensemble.sqlite").as_posix())
    database.Base.metadata.create_all(sql)
    sessions = sessionmaker(bind=sql)
    model = Writer()
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(provider, "get_llm_provider", lambda: model)
    for key, value in dict(plot_design_enabled=False, literary_editor_enabled=False, candidate_pool_size=1,
                           candidate_review_enabled=False, scene_rehearsal_enabled=False, chapter_state_enabled=True,
                           ensemble_proposals_enabled=True, world_state_enabled=True, continuity_guard_enabled=True,
                           continuity_guard_prompt_enabled=True, author_research_enabled=False,
                           narrative_runtime_mode="report", genre_pack_auto_research=False,
                           genre_pack_research_on_quality=False, web_search_enabled=False,
                           web_search_writer_enabled=False).items():
        monkeypatch.setattr(settings, key, value)
    for key in ("_enqueue_v3_extraction", "_shadow_ingest", "_schedule_async_audit_kg"):
        monkeypatch.setattr(engine, key, lambda *a, **kw: None)
    monkeypatch.setattr(engine, "_merge_segment_into_graph", lambda *a, **kw: {"merged": True, "facts": 0})
    monkeypatch.setattr(auto, "maybe_start_after_quality", lambda *a, **kw: None)
    monkeypatch.setattr(search, "writer_research", lambda *a, **kw: {})
    with sessions() as db:
        project = Project(id=91, title="散场", genre="都市", generation_length=320, premise=SCENE,
                          plot_bible={"characters": [{"name": c, "personality": "从来不直说心事"} for c in CAST]},
                          outline=[SCENE] * 4, status="planned", reference_novel_ids=[])
        db.add(project)
        db.flush()
        plan = timeline.plan_timeline(engine._total_segments(project))
        for i, node in enumerate(plan.nodes.values(), 1):
            node.title = f"散场的第{i}个夜晚"
            node.entry_condition, node.exit_condition, node.source = SCENE, "交接钥匙或退票。", "user"
        timeline.assign_chapter_ranges(plan, 4)
        project.plot_timeline = timeline.state_to_dict(plan)
        quality = {"repetition": {"verdict": "ok"}}
        chapter_state.attach(db, project, model, OLD, quality, "第1章", 1)
        db.add(Generation(project_id=91, text=OLD, summary={"text": "沈郁拿到铜钥匙。"},
                          chapter_range="第1章", segment_no=1, quality_json=json.dumps(quality)))
        db.commit()
    local = FastAPI()
    local.include_router(generation.router)
    local.include_router(story_cards.router)
    local.include_router(diagnostics.router)
    with TestClient(local) as client:
        yield client, sessions, model
    sql.dispose()


def authorize(client, choice="approve_once"):
    res = client.post("/api/generation/ensemble-proposal", json=REQUEST)
    assert res.status_code == 200, res.text
    offer = res.json()
    assert offer["status"] == "offered" and offer["chapter"] == 2
    decision = dict(choice=choice, token=offer["token"], offer_id=offer["offer_id"])
    return dict(REQUEST, ensemble_decision=decision)


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("mode", ["approved", "ordinary", "failed", "crash"])
def test_http_generation_and_billing(app, mode, stream):
    client, sessions, model = app
    request = authorize(client, "standard" if mode == "ordinary" else "approve_once")
    if mode == "failed":
        model.fail_at = ensemble.PERFORM
    if mode == "crash":
        model.crash = True
    with sessions() as db:
        assert "首次出场章节" not in str(db.get(Project, 91).plot_bible)
    route = "/api/generate-stream" if stream else "/api/generate"
    res = client.post(route, json=request)
    assert res.status_code == (503 if mode == "crash" and not stream else 200), res.text
    if stream:
        frames = [json.loads(s[6:]) for s in res.text.splitlines() if s.startswith("data: ")]
        assert frames[-1]["type"] == ("error" if mode == "crash" else "done"), frames[-1]
        assert any(ev.get("stage") == "ensemble" for ev in frames) == (mode != "ordinary")
    decision = request["ensemble_decision"]
    assert decision["token"] not in res.text and "的私念" not in res.text
    assert not inflight.is_in_flight(91)
    assert any(ensemble.WRITER in t for t in model.written) == (mode in ("approved", "crash"))
    with sessions() as db:
        run = db.get(AgentRun, decision["offer_id"])
        assert run.finished_at is not None
        assert decision["token"] not in run.payload_json and "的私念" not in run.payload_json
        assert run.status == {"ordinary": "declined", "approved": "success"}.get(mode, "failed")
        if mode != "ordinary":
            calls = json.loads(run.payload_json)["calls"]
            assert len(calls) == (4 if mode == "failed" else 19)
            assert run.input_tokens == (30 if mode == "failed" else 190)
            assert run.output_tokens == (24 if mode == "failed" else 152)
            assert all("actor" not in r and "line" not in r for r in calls)
        if mode in ("failed", "crash"):
            assert run.error_code == ("fallback" if mode == "failed" else "interrupted")
            detail = diagnostics.diagnostic_run_detail(run.id, db)
            assert detail["recovery"]["available"] is False
            if mode == "crash":
                assert detail["recovery"]["action"] == "重新发起"
            with pytest.raises(HTTPException, match="没有安全"):
                diagnostics.retry_run(run.id, db)
    rows = client.get("/api/generations/91").json()
    if mode == "crash":
        assert len(rows) == 1
    else:
        assert len(rows) == 2
        last = rows[-1]["quality"]
        changes = last["chapter_state"]["events"]
        assert changes[0]["parent"] == "#1.1" and changes[0]["holder"] == "裴宜"
        if mode == "ordinary":
            assert "ensemble" not in last
        else:
            assert last["ensemble"]["draft_source"] == ("standard" if mode == "failed" else "ensemble")
            assert last["ensemble"]["status"] == ("fallback" if mode == "failed" else "completed")
    previous = len(model.seen)
    assert client.post(route, json=request).status_code == 409
    assert len(model.seen) == previous


def test_diagnostics_handoff_resumes_verified_stages_without_repeating_calls(app):
    client, sessions, model = app
    model.whisper = False
    model.crash = True
    request = authorize(client)
    failed = client.post("/api/generate-stream", json=request)
    assert failed.status_code == 200
    run_id = request["ensemble_decision"]["offer_id"]
    with sessions() as db:
        detail = diagnostics.diagnostic_run_detail(run_id, db)
        assert detail["recovery"]["available"] is True
        assert detail["recovery"]["resume"]["completed_calls"] == 19
    handoff = client.post(f"/api/diagnostics/runs/{run_id}/resume")
    assert handoff.status_code == 200, handoff.text
    assert handoff.json()["writing_url"].endswith(f"resume_run={run_id}")
    calls_before = len(model.seen)
    model.crash = False
    resume_request = {key: value for key, value in request.items() if key != "ensemble_decision"}
    resume_request["resume_run_id"] = run_id
    resumed = client.post("/api/generate-stream", json=resume_request)
    assert resumed.status_code == 200, resumed.text
    frames = [json.loads(line[6:]) for line in resumed.text.splitlines() if line.startswith("data: ")]
    assert frames[-1]["type"] == "done"
    assert len(model.seen) == calls_before  # 已完成的合演调用从快照回放
    with sessions() as db:
        run = db.get(AgentRun, run_id)
        assert run.status == "success", (run.error_code, run.error_message, run.note)
        assert len(json.loads(run.payload_json)["calls"]) == 19


def test_diagnostics_rejects_a_truncated_snapshot(app):
    client, sessions, model = app
    model.whisper = False
    model.crash = True
    request = authorize(client)
    client.post("/api/generate-stream", json=request)
    run_id = request["ensemble_decision"]["offer_id"]
    with sessions() as db:
        run = db.get(AgentRun, run_id)
        payload = json.loads(run.payload_json)
        payload["resume"] = payload["resume"][:-1]
        run.payload_json = json.dumps(payload, ensure_ascii=False)
        db.commit()
        detail = diagnostics.diagnostic_run_detail(run_id, db)
        assert detail["recovery"]["available"] is False
        assert "完整调用记录" in detail["recovery"]["reason"]


def test_no_browser_cross_origin_or_direct_escalation(app):
    client, _, model = app
    for headers in [{"Origin": "https://outside.invalid"}, {"Sec-Fetch-Site": "same-site"}]:
        assert client.post("/api/generation/ensemble-proposal", json=REQUEST, headers=headers).status_code == 403
    assert not model.seen
    request = authorize(client)
    for url in ("/api/generate", "/api/generate-stream", "/api/generation/ensemble-dismiss"):
        assert client.post(url, json=request, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    request["ensemble_decision"]["choice"] = "cancel"
    res = client.post("/api/generation/ensemble-dismiss", json=request)
    assert res.status_code == 200
    request["ensemble_decision"]["choice"] = "approve_once"
    assert client.post("/api/generate", json=request).status_code == 409
    assert len(model.seen) == 1 and not model.written


def test_preflight_failure_precedes_paid_offer(app, monkeypatch):
    client, _, model = app
    def block(*args, **kw):
        raise HTTPException(409, {"status": "needs_planning"})
    monkeypatch.setattr(generation, "preflight_timeline_gate", block)
    res = client.post("/api/generation/ensemble-proposal", json=REQUEST)
    assert res.status_code == 409 and res.json()["detail"]["status"] == "needs_planning"
    assert not model.seen and not inflight.is_in_flight(91)


def test_one_permit_has_one_winner_even_across_sessions(app):
    client, sessions, model = app
    body = generation.GenerateBody.model_validate(authorize(client))
    plan = {"chapter": 2, "chapter_end": 2}
    def race():
        with sessions() as db:
            try:
                return ensemble_consent.consume(db, db.get(Project, 91), body, plan, None, model)
            except ValueError:
                return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        permits = [p for p in pool.map(lambda _: race(), range(2)) if p]
    assert len(permits) == 1
    with sessions() as db:
        project = db.get(Project, 91)
        prep = SimpleNamespace(chapter=2, written=1, provider=model, ctx={"constraints": {"characters": CAST}})
        permit = permits[0]
        with pytest.raises(ValueError):
            ensemble_consent.claim(db, project, prep, replace(permit, actors=CAST[::-1]))
        ensemble_consent.claim(db, project, prep, permit)
        with pytest.raises(ValueError):
            ensemble_consent.claim(db, project, prep, permit)
        ensemble_consent.finish(db.get_bind(), permit)
    assert len(model.seen) == 1


def test_diagnostics_cancellation_halts_next_model_call(app):
    client, sessions, model = app
    request = generation.GenerateBody.model_validate(authorize(client))
    with sessions() as db:
        project = db.get(Project, 91)
        permit = ensemble_consent.consume(db, project, request, {"chapter": 2, "chapter_end": 2}, None, model)
        prep = SimpleNamespace(chapter=2, written=1, provider=model, ctx={"constraints": {"characters": CAST}})
        steps = ensemble.prepare(db, project, prep, permit)
        assert "编排" in next(steps)["label"]
        assert "世界" in next(steps)["label"]
        with sessions() as second:
            diagnostics.cancel_run(permit.offer_id, second)
        with pytest.raises(ensemble.Interrupted):
            finish(steps)
        ensemble_consent.finish(db.get_bind(), permit)
    assert len(model.seen) == 2
    with sessions() as db:
        run = db.get(AgentRun, permit.offer_id)
        assert run.error_code == "cancelled" and run.input_tokens == 10
        assert len(json.loads(run.payload_json)["calls"]) == 1


@pytest.mark.parametrize("started", [True, False])
def test_browser_stop_before_or_during_performance(app, started):
    client, sessions, model = app
    request = generation.GenerateBody.model_validate(authorize(client))
    with sessions() as db:
        project = db.get(Project, 91)
        permit = ensemble_consent.consume(db, project, request, {"chapter": 2, "chapter_end": 2}, None, model)
        prep = SimpleNamespace(chapter=2, written=1, provider=model, ctx={"constraints": {"characters": CAST}})
        if started:
            steps = ensemble.prepare(db, project, prep, permit)
            next(steps)
            next(steps)
        run_id = permit.offer_id
        request.ensemble_decision.choice = "cancel"
        data = {"project_id":91, "ensemble_decision":request.ensemble_decision.model_dump()}
        url = "/api/generation/ensemble-dismiss"
        wrong = dict(data, ensemble_decision={**data["ensemble_decision"], "token":"0" * 64})
        assert client.post(url, json=wrong).status_code == 409
        info = diagnostics.diagnostic_run_detail(run_id, db)
        assert info["ensemble"]["active"] and info["idempotency_key"] is None
        assert client.post(url, json=data).json()["status"] == "cancel_requested"
        if started:
            with pytest.raises(ensemble.Interrupted):
                finish(steps)
        else:
            with pytest.raises(ValueError, match="失效"):
                ensemble_consent.claim(db, project, prep, permit)
        ensemble_consent.finish(db.get_bind(), permit)
    with sessions() as db:
        run = db.get(AgentRun, run_id)
        assert run.error_code == "cancelled" and run.cancel_requested
        assert run.idempotency_key is None and run.status == "failed"
        assert run.input_tokens == (10 if started else None)
        assert client.post(url, json=data).status_code == 409
    assert len(model.seen) == (2 if started else 1) and not model.written


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("pick", [1, 2])
def test_pool_retains_card_only_draft_and_reports_winning_source(app, monkeypatch, stream, pick):
    from app.generation import candidate
    client, sessions, model = app
    monkeypatch.setattr(settings, "candidate_pool_size", 2)
    original = candidate.rank_candidates
    def select(*args, **kwargs):
        _, ranked = original(*args, **kwargs)
        return next(item for item in ranked if item.source_index == pick), ranked
    monkeypatch.setattr(candidate, "rank_candidates", select)
    request = authorize(client)
    response = client.post("/api/generate-stream" if stream else "/api/generate", json=request)
    assert response.status_code == 200, response.text
    assert len(model.written) >= 2
    assert all("从来不直说心事" in prompt and "铜钥匙" in prompt for prompt in model.written[:2])
    assert ensemble.WRITER not in model.written[0] and ensemble.WRITER in model.written[1]
    with sessions() as db:
        row = db.query(Generation).filter_by(project_id=91, segment_no=2).one()
        report = json.loads(row.quality_json)["ensemble"]
        assert report["draft_source"] == ("standard" if pick == 1 else "ensemble")
        assert report["retained"] == 3
        assert len(report["calls"]) == 19
        assert (ensemble.WRITER in json.loads(row.prompt_json)["user"]) == (pick == 2)
    quality = client.get("/api/generations/91").json()[-1]["quality"]
    assert quality["candidate_selection"]["selected_source_index"] == pick
    assert quality["candidate_selection"]["first_pass_tie"]["basis"] == "identical"
    assert quality["candidate_selection"]["literary_adjudication"]["status"] == "disabled"
    assert quality["candidate_final_audit"]["status"]
    with sessions() as db:
        row = db.query(Generation).filter_by(project_id=91, segment_no=2).one()
        row.text += "终稿已经改变。"
        db.commit()
    updated = client.get("/api/generations/91").json()[-1]["quality"]
    assert "candidate_selection" not in updated and "candidate_final_audit" not in updated


@pytest.mark.parametrize("stream", [True, False])
def test_opening_draw_reaches_draft_and_not_chapter_facts(app, monkeypatch, stream):
    client, sessions, model = app
    monkeypatch.setattr(settings, "plot_design_enabled", True)
    monkeypatch.setattr(settings, "opening_seeds_enabled", True)
    with sessions() as db:
        # 只移除临时夹具的旧章，以真正从第一章开始。
        db.delete(db.query(Generation).filter_by(project_id=91).one())
        db.commit()
    res = client.post("/api/generate-stream" if stream else "/api/generate", json=REQUEST)
    assert res.status_code == 200, res.text
    rows = client.get("/api/generations/91").json()
    assert len(rows) == 1, res.text
    report = rows[0]["quality"]["opening_seeds"]
    assert report["status"] == "drawn" and 0 <= report["seed"] < 2**48
    assert report["picked"] == opening_seeds.draw(report["seed"], opening_seeds.Pack.model_validate(report["pack"]))
    assert sum(s == opening_seeds.SYSTEM for s, data in model.seen) == 1
    assert all(v in model.written[0] for v in report["picked"].values())
    state = rows[0]["quality"]["chapter_state"]
    assert state["status"] == "recorded" and state["events"][0]["holder"] == "裴宜"
    assert "素材" not in str(state)
    assert "ensemble" not in rows[0]["quality"]
    assert not any(s.startswith(ensemble.DIRECT) for s, _ in model.seen)


@pytest.mark.parametrize("legacy", [True, False])
def test_disclosure_updates_writer_actor_and_rewrite_but_never_author_cards(app, legacy):
    client, sessions, model = app
    fact = "剧院已改名"
    original = (dict(known_facts="戏票在前台\n未知：" + fact + "。") if legacy
                else dict(known_facts="戏票在前台", forbidden_knowledge=fact + "。"))
    with sessions() as db:
        old = db.query(Generation).filter_by(project_id=91).one()
        old.text += "\n沈郁对裴宜说：“剧院已改名。”"
        events = chapter_state.Changes(events=[
            chapter_state.Event(kind="持有", actor="沈郁", value="铜钥匙", paragraphs=[1]),
            chapter_state.Event(kind="告知", actor="沈郁", other="裴宜", value=fact, paragraphs=[2]),
        ])
        ledger = chapter_state.Ledger(91)
        old.quality_json = json.dumps({"chapter_state": ledger.pack(events, chapter_state.digest(old.text), 1, 1)})
        for name in ("裴宜", "林未"):
            db.add(StoryCard(project_id=91, title=name, enabled=True, kind="character", fields=original.copy()))
        db.commit()
    request = authorize(client)
    response = client.post("/api/generate", json=request)
    assert response.status_code == 200, response.text
    actors = [data for task, data in model.seen if task.startswith(ensemble.PERFORM)]
    assert len(actors) == 12
    for data in actors:
        name = data["self"]["name"]
        assert (fact in str(data)) == (name != "林未")
    with sessions() as db:
        output = {}
        _, rewrite, _ = engine._build_generation_prompts(
            db, db.get(Project, 91), before_segment=2, chapter=2, world_chapter=2, chapter_outline=SCENE,
            chapter_context=SCENE, runtime_context_out=output, provider=model, fast_mode=True,
        )
        for text in (model.written[0], rewrite):
            assert "【知情变化】" in text and "#1.2" in text
            assert text.count("还不知道的事：" + fact) == 1
            assert "本人已知：戏票在前台 " + fact in text and "未知：" + fact not in text
            assert "forbidden_knowledge=" + fact not in text
        cards = {c["name"]: c for c in output["context"]["characters"]}
        assert cards["裴宜"]["disclosed"] == [dict(fact=fact + "。", source="#1.2")]
        assert cards["林未"]["forbidden_knowledge"] == [fact + "。"]
        assert all(c.fields == original for c in db.query(StoryCard).filter_by(project_id=91))


def test_confirmed_character_voice_patch_survives_until_writer_and_only_reaches_its_actor(app):
    from app.agents.action_catalog import match_actions
    from app.agents.registry import invoke_tool

    client, sessions, model = app
    assert "story_card_update" in [a.key for a in match_actions("帮我调整沈郁的说话方式和台词示例")]
    url = "/api/projects/91/story-cards"
    old = dict(identity="检票员", current_goal="找回散场时丢的围巾", forbidden_knowledge="戏票是假的")
    patch = dict(speech="有人在场才改叫您", sample_lines="您又来早了呀。\n还要我等到几点？")
    created = client.post(url, json=dict(kind="character", title="沈郁", fields=old))
    assert created.status_code == 200, created.text
    def suggest(**params):
        with sessions() as db:
            return invoke_tool("propose_operation", db=db, project_id=91, action_key="story_card_update",
                               params=dict(character_name="沈郁", fields=patch, **params))
    proposal = suggest()["pending_action"]
    assert proposal["body"]["field_patch"] == patch
    assert "台词示例" in proposal["detail"]["new_value"] and "戏票是假的" not in str(proposal)
    assert client.get(url).json()["cards"][0]["fields"] == old
    endpoint = proposal["endpoint"]
    assert client.patch(endpoint, json={"field_patch": patch}).status_code == 422
    assert client.patch(endpoint, json={**proposal["body"], "fields": {}}).status_code == 422
    update = client.patch(endpoint, json=proposal["body"])
    assert update.status_code == 200, update.text
    assert update.json()["fields"] == dict(old, **patch)
    assert client.patch(endpoint, json=proposal["body"]).status_code == 409
    response = client.post("/api/generate", json=authorize(client))
    assert response.status_code == 200, response.text
    assert "还要我等到几点" in model.written[0] and "检票员" in model.written[0]
    payloads = [data for system, data in model.seen if system.startswith(ensemble.PERFORM)]
    assert len(payloads) == 12
    for data in payloads:
        assert ("还要我等到几点" in str(data)) == (data["self"]["name"] == "沈郁")
        assert "戏票是假的" not in str(data)
    assert not suggest(card_id=0)["ok"]
    assert not suggest(enabled=False)["ok"]
    with sessions() as db:
        db.add(StoryCard(project_id=91, title="沈郁", kind="character", fields={}))
        db.commit()
    ambiguous = suggest()
    assert not ambiguous["ok"] and "同名" in ambiguous["note"]
