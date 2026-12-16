from app.agents.mission import plan_mission, render_mission


def test_write_mission_assigns_specialists_and_editor():
    plan = plan_mission("继续写下一章，保持角色动机并检查伏笔", mode="free", auto_pilot=True)
    assert plan.intent == "write"
    assert {"director", "character", "scene", "continuity", "critic", "editor"} <= set(plan.roles)
    assert ("character", "editor") in plan.handoffs
    assert "auto_append_only" in plan.write_policy


def test_simulation_mission_keeps_simulator_inside_hidden_contract():
    text = render_mission(plan_mission("模拟这次加点会导致什么后果", mode="free"))
    assert "模拟器 Agent" in text
    assert "state_delta" in text
    assert "不向用户解释实现细节" in text


def test_plain_question_uses_smallest_team():
    plan = plan_mission("这本书现在写到哪里了")
    assert plan.roles == ("editor",)


def test_distill_mission_assigns_research_and_distiller_agents():
    plan = plan_mission("先调查语料画像，再做文风提炼")
    assert plan.intent == "distill"
    assert {"researcher", "distiller", "continuity", "editor"} <= set(plan.roles)
    assert ("distiller", "editor") in plan.handoffs
