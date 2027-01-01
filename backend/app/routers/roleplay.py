"""与角色对话：选角色 → 提问 → 以他的身份回答。

## 边界

这是**第三板块**（原创 / 续写 / 角色）里的第三条路。它与「写正文」是**两件事**：

- 写正文 → `generations`，进摘要树，参与续写；
- 角色对话 → `roleplay_messages`，只是问答记录，不进正文主线。

## 三条可见性规则在这里的落点

| 路径 | 参考书原文 | 参考角色 | 参考世界观 |
|---|---|---|---|
| 原创 | ❌ | ❌ | ❌ |
| 续写 | ✅（有边界） | ✅ | ✅ |
| **角色** | ⚠️ **只有他出场/说过的** | ⚠️ **只有他** | ❌ |

角色路径给的证据**带来源标注**（「他亲历」/「他在场听到」）——
因为他「在场」不等于「知情」。标注之后由模型自己判断能不能当作记忆说出口。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Project, RoleplayMessage

router = APIRouter(prefix="/api/projects/{project_id}/roleplay", tags=["roleplay"])


def _require_project(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, detail={"message": "项目不存在"})
    return project


class RoleplayChatBody(BaseModel):
    character: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=1, max_length=4000)
    novel_ids: list[int] | None = None
    #: 检索几条证据（默认 6）
    k: int = Field(6, ge=1, le=12)


@router.get("/characters")
def list_characters(project_id: int, db: Session = Depends(get_db)) -> dict:
    """可选的角色清单，**分两组**返回。

    - `project` —— **这个项目里的角色**（剧情圣经 + 项目实体表里的）。数量少，
      而且通常就是用户想扮演的那几个 ⇒ 默认展示这组。
    - `reference` —— **参考书里的角色**。旧来源是叙事档案的「角色声音词典」，
      随旧蒸馏引擎删除后已恒为空；保留该键以兼容既有前端契约。

    两组都要给：只给一组，用户会觉得「书里明明有这个人却选不到」。

    ## 为什么项目组不取 `kg_nodes`

    2026-10-28 用户报「混进很多不是人的」。取证发现：那一组原先取自
    `get_reminders(source="generated")` ⇒ `kg_nodes(type=character)`，
    那是**抽取器的原始产物** —— 模型把「水下」「边缘」「颜色」这类非人称谓
    也建成了 character 节点（实测 mentions 高达 47 次）。
    同一份数据在 `kg_entities`（v3 归一化实体表）里 **19 个实体个个是人**。

    ⇒ 改用 `kg_entities`（见 `app/roleplay/roster.py`）。别名折叠显示，不单独占格。

    ## 参考组已退役

    旧实现从叙事档案的「角色声音词典」取参考书角色，并剔掉「作者对读者说话」
    的样本；旧蒸馏引擎删除后该档案恒为空，参考组不再有任何来源（恒为空）。
    """
    project = _require_project(db, project_id)
    from app.generation.engine import _roleplay_character_name
    from app.roleplay.roster import project_characters

    project_chars: list[str] = []
    aliases_by_name: dict[str, list[str]] = {}
    # 旧叙事档案已退役：参考书角色组无来源，恒为空（返回键保留，接口不变）。
    reference_chars: list[str] = []
    seen_p: set[str] = set()

    def _add(bucket: list[str], seen: set[str], nm: str) -> None:
        nm = (nm or "").strip()
        if nm and nm not in seen:
            seen.add(nm)
            bucket.append(nm)

    # ① 旧「参考书角色组」已退役：旧叙事档案（`app/style/layers` 的角色声音
    #    词典）随旧蒸馏引擎删除，`project.style_narrative` 恒为空，没有来源可读。

    # ② 剧情圣经里用户自己写的
    bible = project.plot_bible or {}
    for c in (bible.get("characters") or []) if isinstance(bible, dict) else []:
        _add(project_chars, seen_p, str((c.get("name") if isinstance(c, dict) else c) or ""))

    # ③ 这个项目的实体表（kg_entities）—— 归一化后的**人**
    try:
        names, aliases = project_characters(db, project.id)
        for nm in names:
            _add(project_chars, seen_p, nm)
        aliases_by_name.update(aliases)
    except Exception:  # noqa: BLE001
        pass

    current = _roleplay_character_name(project)
    return {
        "characters": project_chars + reference_chars,
        "project": project_chars,
        "reference": reference_chars,
        "aliases": aliases_by_name,
        "current": current,
    }


@router.post("/chat")
def roleplay_chat(
    project_id: int, body: RoleplayChatBody, db: Session = Depends(get_db),
) -> dict:
    """问一句，答一句。产物落 `roleplay_messages`（不进正文主线）。"""
    project = _require_project(db, project_id)
    from app.roleplay.chat import run_chat

    try:
        result = run_chat(
            db, project, body.character, body.question,
            novel_ids=body.novel_ids, k=body.k,
        )
    except ValueError as exc:
        raise HTTPException(400, detail={"message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001 —— 对话失败不该 500 成一团浆糊
        raise HTTPException(502, detail={"message": "角色回答失败，请稍后重试"}) from exc

    novel_ids = body.novel_ids
    if novel_ids is None:
        novel_ids = list(getattr(project, "reference_novel_ids", None) or [])
    row = RoleplayMessage(
        project_id=project.id,
        character=result["character"],
        question=body.question,
        answer=result["answer"],
        sources_json=result["sources"],
        novel_ids_json=list(novel_ids),
    )
    db.add(row)
    db.commit()
    return {
        "id": row.id,
        "character": result["character"],
        "question": result["question"],
        "answer": result["answer"],
        "sources": result["sources"],
        "has_evidence": result["has_evidence"],
        "elapsed": result["elapsed"],
    }


@router.get("/messages")
def list_messages(
    project_id: int,
    character: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """对话记录（最新的在前）。"""
    project = _require_project(db, project_id)
    q = db.query(RoleplayMessage).filter(RoleplayMessage.project_id == project.id)
    if character:
        q = q.filter(RoleplayMessage.character == character)
    rows = q.order_by(RoleplayMessage.id.desc()).limit(limit).all()
    return {
        "messages": [
            {
                "id": r.id,
                "character": r.character,
                "question": r.question,
                "answer": r.answer,
                "sources": r.sources_json or [],
                "novel_ids": r.novel_ids_json or [],
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reversed(rows)
        ]
    }
