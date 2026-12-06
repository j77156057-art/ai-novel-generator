# -*- coding: utf-8 -*-
"""蒸馏 md 数据包的审核 Agent（机器规则优先，只出回执、不改产物）。

与现有 `audit_narrative` / `draft_review` 同一条纪律：
- **只读产物 + 写回执**，不改 md、不改正文；
- 结论必须可复现：先跑确定性规则，模型复核只是可选的第二层；
- 不通过时给出**原因码 + 目标文件 + 返修范围**，让蒸馏 Agent 知道改哪里。

原因码：
    MISSING_DATA        缺数据（timeline/人物/小纲为空）
    INCOMPLETE_PACKAGE  md 包不完整（必需文件缺失或为空）
    UNSUPPORTED_CLAIM   有结论但没有章节证据
    IMPLAUSIBLE         人物卡之类明显缺项（身份/弧线为空）
    LOW_VALUE           规则空泛、不具备参考价值
"""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select

from app.models import DistillArtifact

REQUIRED_FILES = ("总纲.md", "时间线.md", "文风规则.md", "证据索引.md")
TOO_SHORT_RULE = 15
SHORT_RULE_RATIO = 0.30


def _issue(code: str, severity: str, file: str, message: str,
           fix_hint: str = "") -> dict:
    return {
        "code": code, "severity": severity, "file": file,
        "message": message, "fix_hint": fix_hint,
    }


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return ""


def review_artifact(
    db, artifact: DistillArtifact, *, narrative: dict | None = None
) -> dict:
    """审核一个已打包的 md 数据包，写回 `artifact.review` 与状态。

    `narrative`：项目 `style_narrative`。给了就**按维度**检查规则空泛，
    产出带 `dimension` 的 LOW_VALUE，供维度级重蒸做定向返修。
    """
    root = Path(artifact.path or "")
    manifest = artifact.manifest or {}
    source = manifest.get("source") or {}
    issues: list[dict] = []

    # 1. 必需文件齐全且非空
    for rel in REQUIRED_FILES:
        path = root / rel
        if not path.exists() or path.stat().st_size == 0:
            issues.append(_issue(
                "INCOMPLETE_PACKAGE", "error", rel, "文件缺失或为空",
                fix_hint="由蒸馏 Agent 补齐该文件"))

    # 2. 人物卡至少一张
    card_dir = root / "人物卡"
    cards = sorted(card_dir.glob("*.md")) if card_dir.exists() else []
    if not cards:
        issues.append(_issue(
            "MISSING_DATA", "error", "人物卡/", "没有人物卡",
            fix_hint="从 book_digest.characters 重抽人物"))

    # 3. 时间线 / 人物缺失
    if int(source.get("timeline") or 0) == 0:
        issues.append(_issue(
            "MISSING_DATA", "error", "时间线.md", "timeline 为空",
            fix_hint="重跑 book_digest 或补抽主线事件"))
    if int(source.get("characters") or 0) == 0:
        issues.append(_issue(
            "MISSING_DATA", "error", "总纲.md", "characters 为空",
            fix_hint="补抽人物与弧线"))

    # 4. 证据覆盖：结论必须能回指章节
    evidence_refs = sum(
        int(f.get("evidence_refs") or 0) for f in manifest.get("files") or []
    )
    if evidence_refs == 0:
        issues.append(_issue(
            "UNSUPPORTED_CLAIM", "error", "证据索引.md",
            "全部结论没有章节证据",
            fix_hint="补抽证据或降级为「推测」并标注"))

    # 5. 小纲未提供（不阻断，但要求补）
    outline_text = _read(root / "小纲.md")
    if (not outline_text or "未提供" in outline_text
            or "无法生成" in outline_text):
        issues.append(_issue(
            "MISSING_DATA", "warn", "小纲.md", "小纲未提供",
            fix_hint="由大纲 Agent 根据总纲补小纲"))

    # 6. 人物卡空项
    for card in cards:
        text = _read(card)
        if "## 身份" in text and text.split("## 身份", 1)[1].strip().startswith("（缺失）"):
            issues.append(_issue(
                "IMPLAUSIBLE", "warn", f"人物卡/{card.name}", "身份为空",
                fix_hint="补该角色的身份/立场"))
        if "## 弧线" in text and text.split("## 弧线", 1)[1].strip().startswith("（缺失）"):
            issues.append(_issue(
                "IMPLAUSIBLE", "warn", f"人物卡/{card.name}", "弧线为空",
                fix_hint="补该角色的经历变化"))

    # 7. 文风规则空泛：有 narrative 时按维度定位，便于定向重蒸。
    if isinstance(narrative, dict):
        rules_by_dim = narrative.get("rules")
        if not isinstance(rules_by_dim, dict):
            rules_by_dim = narrative
        for dim, items in rules_by_dim.items():
            if not isinstance(items, list) or not items:
                continue
            texts: list[str] = []
            for item in items:
                text = item.get("rule") if isinstance(item, dict) else item
                if text:
                    texts.append(str(text))
            if not texts:
                continue
            short = sum(
                1 for text in texts
                if len(re.sub(r"[（(]\s*证据\s*[：:].*?[）)]", "", text))
                < TOO_SHORT_RULE
            )
            if short / len(texts) > SHORT_RULE_RATIO:
                issue = _issue(
                    "LOW_VALUE", "error", "文风规则.md",
                    f"{dim}：{short}/{len(texts)} 条规则短于 {TOO_SHORT_RULE} 字",
                    fix_hint="重蒸该维度或剔除空泛套话",
                )
                issue["dimension"] = str(dim)
                issues.append(issue)
    else:
        style_text = _read(root / "文风规则.md")
        rule_lines = [ln[2:].strip() for ln in style_text.splitlines()
                      if ln.startswith("- ")]
        if rule_lines:
            short = sum(
                1 for ln in rule_lines
                if len(re.sub(r"〔第\d+章〕", "", ln)) < TOO_SHORT_RULE
            )
            if short / len(rule_lines) > SHORT_RULE_RATIO:
                issues.append(_issue(
                    "LOW_VALUE", "error", "文风规则.md",
                    f"{short}/{len(rule_lines)} 条规则短于 {TOO_SHORT_RULE} 字，不具备参考价值",
                    fix_hint="重蒸该维度或剔除空泛套话"))

    errors = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] != "error"]
    score = max(0, 100 - 25 * len(errors) - 5 * len(warns))
    verdict = "pass" if not errors and score >= 70 else "fail"

    targets = sorted({i["file"] for i in issues})
    hard_codes = {i["code"] for i in errors}
    if verdict == "pass":
        rework = None
    elif "LOW_VALUE" in hard_codes or len(hard_codes) >= 2:
        rework = {"scope": "full", "targets": targets}
    else:
        rework = {"scope": "targeted", "targets": targets}

    review = {
        "verdict": verdict,
        "score": score,
        "issues": issues,
        "rework": rework,
        "rules": {
            "errors": len(errors),
            "warns": len(warns),
            "required_files": list(REQUIRED_FILES),
            "evidence_refs": evidence_refs,
        },
    }
    artifact.review = review
    artifact.review_round = int(artifact.review_round or 0) + 1
    artifact.status = "passed" if verdict == "pass" else "rework"
    db.commit()
    return review


def pack_and_review(
    db, project, *, novel_id: int | None = None, run_id: int | None = None
) -> tuple[DistillArtifact, dict]:
    """打包 + 审核一步到位（供蒸馏任务收尾与手工重打包共用）。"""
    from app.style.artifact_pack import pack_distill_artifact

    artifact = pack_distill_artifact(
        db, project, novel_id=novel_id, run_id=run_id)
    review = review_artifact(
        db, artifact, narrative=project.style_narrative)
    return artifact, review


def execute_artifact_rework(
    db, project, provider, *, artifact: DistillArtifact | None = None
) -> dict:
    """按审核回执里的维度问题执行定向重蒸，然后重新打包 + 审核。

    只处理带 `dimension` 的 issue（LOW_VALUE）。其他问题（缺文件/缺人物/
    无证据）需要重跑摘要或补数据，不在本函数里自动做，返回 `no_action`。
    """
    if artifact is None:
        artifact = db.scalars(
            select(DistillArtifact)
            .where(DistillArtifact.project_id == project.id)
            .order_by(DistillArtifact.version.desc())
        ).first()
    if artifact is None:
        return {"status": "blocked", "reason": "没有可返修的数据包"}

    review = artifact.review or {}
    dimensions = sorted({
        item.get("dimension")
        for item in review.get("issues") or []
        if item.get("dimension")
    })
    if not dimensions:
        return {
            "status": "no_action",
            "reason": "审核回执里没有可定向重蒸的维度",
        }

    from app.style.rework import rerun_narrative_dimensions

    rerun = rerun_narrative_dimensions(
        db, project, dimensions, provider=provider)
    if rerun.get("status") != "regenerated":
        return {"status": "failed", "dimensions": dimensions, "rerun": rerun}

    new_artifact, new_review = pack_and_review(
        db, project, novel_id=artifact.novel_id,
        run_id=artifact.distill_run_id,
    )
    return {
        "status": "reworked",
        "dimensions": dimensions,
        "rerun": rerun,
        "artifact_id": new_artifact.id,
        "review": new_review,
    }
