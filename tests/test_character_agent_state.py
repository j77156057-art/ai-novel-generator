import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection.plot_progress import digest
from app.db import Base
from app.generation import character_agent_state as agents
from app.models import Generation


def test_role_agents_are_recalled_by_stable_name_and_id():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for segment, intent in ((1, "试探"), (2, "让步"), (3, "拒绝")):
            text = f"第{segment}章正文"
            report = {"status": "completed", "version": digest(text), "agents": [{
                "id": "character:林晚", "name": "林晚", "chapter": segment,
                "segment": segment, "turns": 2, "decisions": 2,
                "last_intent": intent, "last_mode": "speak",
                "last_public": {"line": f"第{segment}章的公开选择", "intent": intent,
                                "mode": "speak"},
            }]}
            db.add(Generation(project_id=1, segment_no=segment, chapter_range=f"第{segment}章",
                              text=text, quality_json=json.dumps({"ensemble": report}, ensure_ascii=False)))
        db.commit()
        state = agents.recall(db, 1, 4, {"林晚", "阿乔"})
        assert state["林晚"]["id"] == "character:林晚"
        assert [row["last_intent"] for row in state["林晚"]["history"]] == ["拒绝", "让步", "试探"]
        assert "阿乔" not in state
        rendered = agents.render(state)
        assert "character:林晚" in rendered and "私念" not in rendered
        assert rendered.index("第1章的公开选择") < rendered.index("第2章的公开选择") < rendered.index("第3章的公开选择")
    engine.dispose()


def test_malformed_public_snapshot_does_not_discard_the_agent_identity():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        text = "第1章正文"
        report = {"status": "completed", "version": digest(text), "agents": [{
            "id": "character:林晚", "name": "林晚", "chapter": 1, "segment": 1,
            "turns": 1, "decisions": 1, "last_intent": "观察", "last_mode": "observe",
            "last_public": "模型错误地写成了字符串",
        }]}
        db.add(Generation(project_id=1, segment_no=1, chapter_range="第1章", text=text,
                          quality_json=json.dumps({"ensemble": report}, ensure_ascii=False)))
        db.commit()
        state = agents.recall(db, 1, 2, {"林晚"})
        assert state["林晚"]["id"] == "character:林晚"
        assert state["林晚"]["history"][0]["last_public"] == {}
    engine.dispose()

