import json

from app.generation.canonical_plan import build, compare, diff_versions, project, writer_thread_boundaries


PLAN = {
    "overview": {"premise": "找回一封信", "synopsis": "追查寄信人", "ending": "主动赴约"},
    "volumes": [{"title": "寻信", "start": 1, "end": 6, "goal": "找到信", "turn": "决定赴约"}],
    "timeline": [
        {"chapter": 1, "time": "冬至", "cause": "失约", "event": "发现旧邮戳", "tension": 2},
        {"chapter": 3, "time": "夜里", "cause": "追查邮戳", "event": "拿到登记簿", "tension": 3},
        {"chapter": 6, "time": "除夕", "cause": "登记簿指向旧站", "event": "主动赴约", "tension": 5},
    ],
    "characters": [{"name": "林秋", "debut": 1, "desire": "等信", "motive": "思念", "flaw": "不敢主动", "change": "主动赴约",
                    "arc_checkpoints": [{"chapter": 3, "pressure": "旧站关门", "choice": "敲门", "cost": "失去退路",
                                        "belief_before": "等人会来", "belief_after": "必须主动", "relationship_shift": "靠近父亲",
                                        "spotlight": "primary", "evidence": ["敲门"]}]}],
    "relationships": [],
    "threads": [{"question": "谁寄的信", "plant": 1, "clue": "旧邮戳", "echo": 3,
                  "escalation": "登记簿", "resolve": 6, "answer": "父亲寄信", "evidence": ["旧邮戳", "登记簿"]}],
}


def test_build_has_stable_nodes_and_structured_character_thread_records():
    first = build(PLAN, plan_id="story:7")
    second = build(PLAN, plan_id="story:7")
    assert first["schema_version"] == "plan.v1"
    assert [n["id"] for n in first["nodes"]] == [n["id"] for n in second["nodes"]]
    assert first["character_arcs"][0]["checkpoints"][0]["status"] == "planned"
    assert first["threads"][0]["echoes"][0]["chapter"] == 3


def test_version_diff_tracks_chapter_arc_and_callback_changes_with_parent_identity():
    previous = build(PLAN, plan_id="story:1", chapter_outline=["同一章纲"] * 6)
    revised = json.loads(json.dumps(PLAN, ensure_ascii=False))
    revised["timeline"][1]["event"] = "登记簿被烧毁"
    revised["characters"][0]["change"] = "主动焚毁旧站记录"
    revised["threads"][0]["answer"] = "父亲寄信后又取走了登记簿"
    current = build(revised, plan_id="story:2", parent_plan_id="story:1",
                    chapter_outline=["同一章纲"] * 6)
    changes = diff_versions(previous, current)
    assert changes["parent_plan_id"] == "story:1"
    assert changes["plan_id"] == "story:2"
    assert changes["counts"]["chapter"]["changed"] == 1
    assert changes["counts"]["character_arc"]["changed"] == 1
    assert changes["counts"]["thread"]["changed"] == 1
    assert changes["chapter_ranges"]["changed"]
    assert any(item["kind"] == "thread" and item["action"] == "changed"
               and "又取走" in item["after"] for item in changes["examples"])
    assert changes["omitted_examples"] == 0
    truncated = diff_versions(previous, current, detail_limit=1)
    assert truncated["omitted_examples"] == 1


def test_version_diff_tracks_shared_fact_registry_changes():
    previous = build(PLAN, plan_id="story:1")
    current = build(PLAN, plan_id="story:2", parent_plan_id="story:1", fact_registry=[{
        "id": "fact_shared", "statement": "旧站把错拍传给夜船", "milestones": [
            {"chapter": 2, "kind": "character", "character": "林秋"},
        ],
    }])
    changes = diff_versions(previous, current)
    assert changes["counts"]["shared_fact"]["added"] == 1
    assert any(item["kind"] == "shared_fact" and "错拍" in item["after"]
               for item in changes["examples"])


def test_projection_contains_due_thread_and_forbids_early_answer():
    plan = build(PLAN, plan_id="story:7")
    projection = project(plan, 3)
    assert projection["due_threads"][0]["stage"] == "echo"
    assert projection["forbidden_reveals"][0]["until"] == 6
    assert projection["current"]["chapter"] == 3


def test_projection_keeps_current_payoff_ahead_of_carry_threads_and_reports_omissions():
    threads = [
        {**PLAN["threads"][0], "question": f"前置线索{i}", "plant": 1, "echo": 2,
         "resolve": 6, "answer": f"第六章答案{i}"}
        for i in range(1, 4)
    ]
    threads.append({**PLAN["threads"][0], "question": "本章到期回收", "plant": 1, "echo": 2,
                    "resolve": 5, "answer": "第五章必须揭开的真相"})
    plan = build({**PLAN, "threads": threads}, plan_id="story:dense")
    projection = project(plan, 5)
    assert projection["due_threads"][0]["name"] == "本章到期回收"
    assert projection["due_threads"][0]["stage"] == "resolve"
    assert projection["omitted"]["due_threads"] == 1
    assert projection["omitted"]["forbidden_reveals"] == 0


def test_compare_marks_missing_payoff_and_early_reveal_without_rewriting_plan():
    plan = build(PLAN, plan_id="story:7")
    missed = compare(plan, 6, "林秋走到旧站，却没有见到寄信人。")
    assert missed["status"] == "unverified"
    assert any(item["kind"] == "thread" and item["status"] == "unverified" for item in missed["checks"])
    early = compare(plan, 3, "林秋打开登记簿，发现父亲寄信。")
    assert early["status"] == "review"
    assert any(item["kind"] == "forbidden_reveal" and item["status"] == "candidate" for item in early["checks"])


def test_writer_keeps_all_due_beats_and_ranks_carried_threads_by_current_scene():
    def thread(number, echo):
        return {**PLAN["threads"][0], "question": f"伏笔{number}", "clue": f"信记{number}",
                "echo": echo, "answer": f"独立的回收动作{number}"}

    plan = build({**PLAN, "threads": [thread(i, 2) for i in range(1, 7)] +
                  [thread(i, 4) for i in range(7, 13)]}, plan_id="story:dense")
    rows, omitted = writer_thread_boundaries(plan, 4, scene="林秋认出信记6")
    assert len(rows) == 10 and omitted == 2
    assert all(row["stage"] == "echo" and row["current"]["intent"] == "登记簿" for row in rows[:6])
    assert rows[6]["name"] == "伏笔6" and rows[6]["stage"] == "carry"
    assert "独立的回收动作" not in json.dumps(rows, ensure_ascii=False)
    rows, omitted = writer_thread_boundaries(plan, 6)
    assert omitted == 0 and len(rows) == 12
    assert {row["payoff"] for row in rows} == {f"独立的回收动作{i}" for i in range(1, 13)}


def test_shared_fact_projection_hides_unconfirmed_future_claims_until_reader_evidence():
    fact = {
        "id": "fact_shared", "statement": "原册由联络人公开交给群岛",
        "anchors": [
            {"thread": 1, "chapter": 1, "stage": "plant", "quote": "原册只缺一页"},
            {"thread": 2, "chapter": 3, "stage": "echo", "quote": "联络人知道原册由联络人公开交给群岛"},
            {"thread": 1, "chapter": 6, "stage": "resolve", "quote": "联络人公开交出原册"},
        ],
        "milestones": [
            {"chapter": 3, "kind": "character", "character": "联络人", "note": "拿到一页"},
            {"chapter": 6, "kind": "reader", "character": "", "note": "目睹公开"},
            {"chapter": 6, "kind": "public", "character": "", "note": "岛民见证"},
        ],
    }
    plan = build({**PLAN, "threads": [*PLAN["threads"], {**PLAN["threads"][0], "question": "是谁保存册页"}]},
                 plan_id="story:8", fact_registry=[fact])
    before = project(plan, 3)["shared_facts"]
    assert before[0]["statement"] == ""
    assert before[0]["threads"] == [1, 2]
    assert "quote" not in before[0]["anchors"][0]
    assert "note" not in json.dumps(before, ensure_ascii=False)
    assert project(plan, 3, characters={"联络人"})["shared_facts"][0]["private_knowledge"] == []
    private = project(plan, 4, characters={"联络人"})["shared_facts"][0]
    assert private["statement"] == ""
    assert private["private_knowledge"] == [{
        "character": "联络人", "statement": "原册由联络人公开交给群岛", "known_since": 3,
        "boundary": "此角色已知。其他角色是否知情须另有依据；不得提前向读者揭晓。",
    }]
    other = project(plan, 4, characters={"林秋"})["shared_facts"][0]
    assert other["private_knowledge"] == []

    inconsistent = {**fact, "statement": "未有来源的隐藏答案"}
    guarded = build(PLAN, plan_id="story:9", fact_registry=[inconsistent])
    assert project(guarded, 6)["shared_facts"][0]["statement"] == ""
    assert project(guarded, 4, characters={"联络人"})["shared_facts"][0]["private_knowledge"] == []
