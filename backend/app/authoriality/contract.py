"""作者性合约：作者确认的偏爱、留白、POV 注意力与逐章策略（Round 9 P0）。

## 所有权（硬约束）

- 作者写入（新增 / 确认 / 置顶 / 停用 / 恢复 / 章节策略）才可让条目生效；
- Agent 只能写 ``source=agent, status=proposed`` 的候选条目：
  不能确认、置顶、停用，不能改章节策略；
- 所有作者写操作带 ``expected_revision``（CAS），过期返回 409，避免覆盖；
- 请求体（Pydantic）继承 ``StrictRequest``：未知字段与伪造 ``source/status`` 直接 422。

## 存储

新表 ``authorial_contracts``（每项目一行；新表由 ``Base.metadata.create_all`` 自动建，
不改既有表列、不写真实库）。本模块所有读函数不写库；写函数显式 commit。

## 与生成的关系

本模块只负责合约读写/投影；P0 的影子报告在 ``shadow.py``。Phase B（Round 10）起，
Writer 初稿/流式/重生成/预检通过 ``context.py`` 把作者确认/置顶条目作为**软焦点层**
注入提示词并落 prompt trace（硬事实/安全约束优先；无生效合约时旧提示词零变化）。
章节策略支持 ``required_change``（本章必须发生的变化/兑现）；``pov_misread`` 条目
可选带 ``pov_character / misread_target / misread_action`` 结构化三元组（三项须
同时给出，旧文本模式仍兼容）。高收束/收尾章对书级 ``underwrite`` 的限缩在
``context.py`` 选择层实现。
本模块仍不调用模型、不改正文、不改文学仲裁/去 AI 味改写默认逻辑，也不启用 Creative Spark。
"""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuthorialContract, Project
from app.schemas import StrictRequest

SCHEMA_VERSION = 1

#: 容量上限：防止 Agent 提议刷屏；超限时跳过并在结果里回报原因。
MAX_ENTRIES_TOTAL = 80
MAX_ACTIVE_ENTRIES = 50
MAX_PROPOSED_ENTRIES = 20
MAX_PROPOSALS_PER_CALL = 6
MAX_EVIDENCE = 5
MAX_EVIDENCE_CHARS = 300
MAX_TEXT_CHARS = 240
MAX_REF_CHARS = 64
MAX_NOTE_CHARS = 300
MAX_CHAPTER = 9999
#: 章节负向约束（must_not）容量上限；每条复用 MAX_TEXT_CHARS。
MAX_MUST_NOT = 8

EntryKind = Literal[
    "scene_priority",
    "obsession",
    "silence",
    "underwrite",
    "pov_notice",
    "pov_ignore",
    "pov_misread",
]
EntrySource = Literal["author", "agent"]
EntryStatus = Literal["proposed", "confirmed", "pinned", "retired"]
EntryScope = Literal["book", "volume", "chapter", "scene"]
ChapterRole = Literal[
    "normal", "setup", "transition", "aftermath", "quiet", "build_up", "climax", "finale"
]
ClosureLevel = Literal["none", "low", "medium", "high"]
DecisionAction = Literal["confirm", "pin", "retire"]

#: pov_misread 的结构化字段（视角人物 / 误读对象 / 可见行动）；旧文本模式仍兼容。
POV_STRUCTURED_FIELDS: tuple[str, ...] = (
    "pov_character",
    "misread_target",
    "misread_action",
)

KIND_LABELS: dict[str, str] = {
    "scene_priority": "非写不可的瞬间",
    "obsession": "偏爱锚点（道具/动作/关系）",
    "silence": "不解释的内容",
    "underwrite": "允许省略的设定",
    "pov_notice": "视角人物会注意",
    "pov_ignore": "视角人物会忽略",
    "pov_misread": "视角人物会误读",
}

SCOPE_LABELS: dict[str, str] = {
    "book": "全书",
    "volume": "整卷",
    "chapter": "单章",
    "scene": "单场",
}

STATUS_LABELS: dict[str, str] = {
    "proposed": "待作者确认",
    "confirmed": "作者已确认",
    "pinned": "作者已置顶",
    "retired": "已停用",
}

SOURCE_LABELS: dict[str, str] = {
    "author": "作者",
    "agent": "Agent 提议",
}

CLOSURE_LABELS: dict[str, str] = {
    "none": "不强行收束（停在动作/画面/留白）",
    "low": "弱收束",
    "medium": "常规收束",
    "high": "集中兑现 / 收束",
}

#: 各章节角色的**建议**默认值（不是配额；作者可逐章改）。
ROLE_META: dict[str, dict[str, Any]] = {
    "normal": {
        "label": "常规推进",
        "defaults": {"closure_level": "medium", "linger_budget": 0.30, "focus_count": 1},
    },
    "setup": {
        "label": "铺垫",
        "defaults": {"closure_level": "low", "linger_budget": 0.25, "focus_count": 1},
    },
    "transition": {
        "label": "过渡",
        "defaults": {"closure_level": "low", "linger_budget": 0.25, "focus_count": 1},
    },
    "aftermath": {
        "label": "余波",
        "defaults": {"closure_level": "low", "linger_budget": 0.35, "focus_count": 1},
    },
    "quiet": {
        "label": "安静 / 日常",
        "defaults": {"closure_level": "none", "linger_budget": 0.20, "focus_count": 1},
    },
    "build_up": {
        "label": "蓄势",
        "defaults": {"closure_level": "medium", "linger_budget": 0.40, "focus_count": 1},
    },
    "climax": {
        "label": "高潮",
        "defaults": {"closure_level": "high", "linger_budget": 0.70, "focus_count": 2},
    },
    "finale": {
        "label": "终章",
        "defaults": {"closure_level": "high", "linger_budget": 0.80, "focus_count": 2},
    },
}

_ACTIVE_STATUSES = frozenset({"confirmed", "pinned"})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")


class AuthorialContractError(Exception):
    """服务层业务错误；路由映射为 HTTP 状态 + {error, message, ...}。"""

    def __init__(self, code: str, message: str, status_code: int = 422, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)
        self.extra = dict(extra)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="seconds")


def _now_iso() -> str:
    return _iso(_utcnow()) or ""


def _clean_str(
    value: Any,
    *,
    field: str,
    max_len: int,
    required: bool = False,
) -> str:
    text = str(value if value is not None else "").strip()
    if _CONTROL_RE.search(text):
        raise AuthorialContractError(
            "invalid_character", f"{field} 含控制字符或乱码（U+FFFD），已拒绝", 422
        )
    text = re.sub(r"\s+", " ", text).strip()
    if required and not text:
        raise AuthorialContractError("invalid_field", f"{field} 不能为空", 422)
    if len(text) > max_len:
        raise AuthorialContractError(
            "invalid_field", f"{field} 超过 {max_len} 字上限", 422
        )
    return text


def _clean_optional(value: Any, *, field: str, max_len: int) -> str | None:
    text = _clean_str(value, field=field, max_len=max_len, required=False)
    return text or None


def _clean_evidence(items: Any, *, required: bool) -> list[str]:
    if items is None:
        items = []
    if not isinstance(items, (list, tuple)):
        raise AuthorialContractError("invalid_field", "evidence 必须是字符串数组", 422)
    if len(items) > MAX_EVIDENCE:
        raise AuthorialContractError(
            "invalid_field", f"evidence 最多 {MAX_EVIDENCE} 条", 422
        )
    cleaned: list[str] = []
    for index, item in enumerate(items):
        text = _clean_str(
            item, field=f"evidence[{index}]", max_len=MAX_EVIDENCE_CHARS, required=False
        )
        if not text:
            if required:
                raise AuthorialContractError(
                    "evidence_required",
                    "Agent 提议必须至少附带 1 条可核对证据（evidence）",
                    422,
                )
            raise AuthorialContractError(
                "invalid_field", f"evidence[{index}] 不能为空", 422
            )
        if text not in cleaned:
            cleaned.append(text)
    if required and not cleaned:
        raise AuthorialContractError(
            "evidence_required", "Agent 提议必须至少附带 1 条可核对证据（evidence）", 422
        )
    return cleaned


def _structured_pov_fields(
    kind: str,
    *,
    pov_character: Any,
    misread_target: Any,
    misread_action: Any,
    field_prefix: str = "",
) -> dict[str, str]:
    """校验并归一 pov_misread 的三元组；三项全空返回 {}（旧条目兼容）。"""
    values = (pov_character, misread_target, misread_action)
    if kind != "pov_misread":
        if any(value is not None for value in values):
            raise AuthorialContractError(
                "invalid_pov_fields",
                f"{field_prefix}只有 pov_misread 条目可以填写 pov_character / misread_target / misread_action",
                422,
            )
        return {}
    present = [bool(str(value).strip()) if value is not None else False for value in values]
    if not any(present):
        return {}
    if not all(present):
        raise AuthorialContractError(
            "invalid_pov_fields",
            f"{field_prefix}pov_misread 的 pov_character / misread_target / misread_action "
            "需三项同时填写，或全部留空使用旧文本模式",
            422,
        )
    return {
        "pov_character": _clean_str(
            pov_character,
            field=f"{field_prefix}pov_character",
            max_len=MAX_REF_CHARS,
            required=True,
        ),
        "misread_target": _clean_str(
            misread_target,
            field=f"{field_prefix}misread_target",
            max_len=MAX_TEXT_CHARS,
            required=True,
        ),
        "misread_action": _clean_str(
            misread_action,
            field=f"{field_prefix}misread_action",
            max_len=MAX_TEXT_CHARS,
            required=True,
        ),
    }


def normalize_chapter(value: Any) -> int:
    """章节键归一：整数 1..9999；非法 → 422。"""
    try:
        chapter = int(value) if not isinstance(value, bool) else -1
    except (TypeError, ValueError):
        chapter = -1
    if chapter < 1 or chapter > MAX_CHAPTER:
        raise AuthorialContractError(
            "invalid_chapter", f"chapter 必须是 1..{MAX_CHAPTER} 的整数", 422
        )
    return chapter


def normalize_scope_ref(scope: str, value: Any) -> str | None:
    """作用域引用：book 强制 null；非 book 必填；chapter 归一为数字串。"""
    ref = _clean_optional(value, field="scope_ref", max_len=MAX_REF_CHARS)
    if scope == "book":
        if ref:
            raise AuthorialContractError(
                "invalid_scope_ref", "scope=book 时 scope_ref 必须为空", 422
            )
        return None
    if not ref:
        raise AuthorialContractError(
            "scope_ref_required", f"scope={scope} 时必须提供 scope_ref", 422
        )
    if scope == "chapter":
        match = re.fullmatch(r"第?\s*(\d+)\s*章?", ref)
        if match:
            chapter = int(match.group(1))
            if 1 <= chapter <= MAX_CHAPTER:
                return str(chapter)
        raise AuthorialContractError(
            "invalid_scope_ref", "scope=chapter 时 scope_ref 必须是章号（如 3 或 第3章）", 422
        )
    if scope == "scene":
        match = re.match(r"^第?\s*(\d+)\s*章?\s*[-:：]\s*\d+", ref)
        if not match:
            raise AuthorialContractError(
                "invalid_scope_ref", "scope=scene 时 scope_ref 必须形如 3-1（章-场）", 422
            )
    return ref


# ---------------------------------------------------------------------------
# 请求体模型（StrictRequest：未知字段 422）
# ---------------------------------------------------------------------------


class _AuthorialRequest(StrictRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _AuthorEntryFields(_AuthorialRequest):
    """作者条目/Agent 提议条目的共同字段（含 pov_misread 可选结构化三元组）。

    为兼容既有条目与请求，pov_misread 的三个结构化字段可全部留空（旧文本模式）；
    只要填写就必须三项齐全。非 pov_misread 类型不得填写这三个字段。
    """

    kind: EntryKind
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    scope: EntryScope = "book"
    scope_ref: str | None = Field(default=None, max_length=MAX_REF_CHARS)
    expires_when: str | None = Field(default=None, max_length=MAX_REF_CHARS)
    pov_character: str | None = Field(default=None, max_length=MAX_REF_CHARS)
    misread_target: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    misread_action: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)

    @model_validator(mode="after")
    def _validate_pov_structured_fields(self):
        values = (self.pov_character, self.misread_target, self.misread_action)
        if self.kind != "pov_misread":
            if any(value is not None for value in values):
                raise ValueError(
                    "只有 pov_misread 条目可以填写 pov_character / misread_target / misread_action"
                )
            return self
        present = [bool(str(value).strip()) if value is not None else False for value in values]
        if any(present) and not all(present):
            raise ValueError(
                "pov_misread 的 pov_character / misread_target / misread_action 需三项同时填写，"
                "或全部留空使用旧文本模式"
            )
        return self


class AuthorEntryCreate(_AuthorEntryFields):
    """作者新增条目：只能写 source=author、status=confirmed|pinned。"""

    evidence: list[str] = Field(default_factory=list, max_length=MAX_EVIDENCE)
    pinned: bool = False
    expected_revision: int = Field(ge=0)


class AuthorialProposalEntry(_AuthorEntryFields):
    """Agent 提议条目：不含 source/status（服务端强制 proposed）。"""

    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    evidence: list[str] = Field(min_length=1, max_length=MAX_EVIDENCE)


class AuthorialProposalRequest(_AuthorialRequest):
    entries: list[AuthorialProposalEntry] = Field(
        min_length=1, max_length=MAX_PROPOSALS_PER_CALL
    )
    note: str | None = Field(default=None, max_length=MAX_NOTE_CHARS)


class AuthorialDecisionRequest(_AuthorialRequest):
    action: DecisionAction
    expected_revision: int = Field(ge=0)


class ChapterPolicyRequest(_AuthorialRequest):
    chapter_role: ChapterRole
    closure_level: ClosureLevel
    linger_budget: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    focus_count: int = Field(ge=1, le=3)
    #: 本章必须发生的变化 / 关系突破 / 兑现（可选；高收束章为空时仍自动要求一次不可逆选择）。
    required_change: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    #: 本章写后必须逐条验收的负向约束（例：“不得重新出现已烧毁的船票”）。
    must_not: list[str] = Field(default_factory=list, max_length=MAX_MUST_NOT)
    #: 终章/高收束章合同指定的最后动作：收束门据此检查正文是否停在该动作上。
    ending_action: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    expires_when: str | None = Field(default=None, max_length=MAX_REF_CHARS)
    expected_revision: int = Field(ge=0)

    @field_validator("must_not")
    @classmethod
    def _clean_must_not(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in values:
            text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
            if not text:
                raise ValueError("must_not 每条约束不能为空")
            if len(text) > MAX_TEXT_CHARS:
                raise ValueError(f"must_not 每条约束不超过 {MAX_TEXT_CHARS} 字")
            if text in seen:
                continue
            seen.add(text)
            out.append(text)
        return out


# ---------------------------------------------------------------------------
# 读取 / 序列化
# ---------------------------------------------------------------------------


def _project_or_404(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise AuthorialContractError(
            "project_not_found", "这个项目不存在（可能已被删除）", 404
        )
    return project


def _load_row(db: Session, project_id: int) -> AuthorialContract | None:
    return db.scalar(
        select(AuthorialContract).where(AuthorialContract.project_id == project_id)
    )


def _new_row(db: Session, project_id: int) -> AuthorialContract:
    row = AuthorialContract(
        project_id=project_id,
        revision=0,
        entries=[],
        chapter_policies={},
        updated_at=_utcnow(),
        updated_by="author",
    )
    db.add(row)
    return row


def _new_entry_id(entries: list[dict[str, Any]]) -> str:
    import uuid

    used = {str(item.get("id")) for item in entries if isinstance(item, dict)}
    while True:
        candidate = "ae_" + uuid.uuid4().hex[:12]
        if candidate not in used:
            return candidate


def _scope_matches(entry: dict[str, Any], chapter: int) -> bool:
    scope = str(entry.get("scope") or "book")
    ref = str(entry.get("scope_ref") or "").strip()
    if scope == "book":
        return True
    if scope == "chapter":
        match = re.fullmatch(r"第?\s*(\d+)\s*章?", ref)
        return bool(match and int(match.group(1)) == chapter)
    if scope == "scene":
        match = re.match(r"^第?\s*(\d+)\s*章?\s*[-:：]\s*\d+", ref)
        return bool(match and int(match.group(1)) == chapter)
    # volume：P0 无卷范围解析器，先存储/展示，不进入 effective（Phase B 接入）。
    return False


def resolve_chapter_entries(entries: list[dict[str, Any]], chapter: int) -> list[dict[str, Any]]:
    """返回适用于本章的 confirmed/pinned 条目（置顶优先，保持其余相对顺序）。"""
    active = [
        copy.deepcopy(item)
        for item in entries
        if isinstance(item, dict)
        and item.get("status") in _ACTIVE_STATUSES
        and _scope_matches(item, chapter)
    ]
    return sorted(active, key=lambda item: 0 if item.get("status") == "pinned" else 1)


def _default_policy(chapter: int) -> dict[str, Any]:
    defaults = ROLE_META["normal"]["defaults"]
    return {
        "chapter": chapter,
        "chapter_role": "normal",
        "closure_level": defaults["closure_level"],
        "linger_budget": defaults["linger_budget"],
        "focus_count": defaults["focus_count"],
        "required_change": None,
        "must_not": [],
        "ending_action": None,
        "source": "default",
        "status": "default",
    }


def _chapter_policy_row(policies: dict[str, Any], chapter: int) -> dict[str, Any] | None:
    policy = policies.get(str(chapter))
    if isinstance(policy, dict):
        return copy.deepcopy(policy)
    return None


def build_effective(entries: list[dict[str, Any]], policies: dict[str, Any], chapter: int) -> dict[str, Any]:
    """Writer-facing 最小合约投影（仅 confirmed/pinned；Phase B 的 context 基于它再按焦点预算裁剪）。"""
    active = resolve_chapter_entries(entries, chapter)
    grouped: dict[str, list[str]] = {kind: [] for kind in KIND_LABELS}
    for item in active:
        kind = item.get("kind")
        text = item.get("text")
        if kind in grouped and isinstance(text, str) and text:
            grouped[kind].append(text)

    policy = _chapter_policy_row(policies, chapter)
    source = "author" if policy else "default"
    if not policy:
        policy = _default_policy(chapter)
    role = str(policy.get("chapter_role") or "normal")
    defaults = ROLE_META.get(role, ROLE_META["normal"])["defaults"]
    effective = {
        "chapter": chapter,
        "source": "confirmed_only",
        "scene_priority": grouped["scene_priority"][0] if grouped["scene_priority"] else None,
        "obsession": grouped["obsession"],
        "pov_attention": {
            "notices": grouped["pov_notice"],
            "ignores": grouped["pov_ignore"],
            "misreads": grouped["pov_misread"],
        },
        "silence": grouped["silence"],
        "underwrite": grouped["underwrite"],
        "chapter_role": role,
        "closure_level": str(policy.get("closure_level") or defaults["closure_level"]),
        "linger_budget": policy.get("linger_budget", defaults["linger_budget"]),
        "focus_count": policy.get("focus_count", defaults["focus_count"]),
        "required_change": policy.get("required_change") or None,
        "chapter_policy_source": source,
    }
    if policy.get("must_not"):
        effective["must_not"] = list(policy.get("must_not") or [])
    if policy.get("ending_action"):
        effective["ending_action"] = policy.get("ending_action")
    return effective


def meta_payload() -> dict[str, Any]:
    """前后端共用的枚举/默认建议文案；前端不复制一份角色默认表。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "kinds": [{"key": key, "label": label} for key, label in KIND_LABELS.items()],
        "scopes": [{"key": key, "label": label} for key, label in SCOPE_LABELS.items()],
        "statuses": [
            {"key": key, "label": label} for key, label in STATUS_LABELS.items()
        ],
        "sources": [{"key": key, "label": label} for key, label in SOURCE_LABELS.items()],
        "chapter_roles": [
            {
                "key": key,
                "label": meta["label"],
                "defaults": dict(meta["defaults"]),
            }
            for key, meta in ROLE_META.items()
        ],
        "closure_levels": [
            {"key": key, "label": label} for key, label in CLOSURE_LABELS.items()
        ],
        "limits": {
            "max_entries": MAX_ENTRIES_TOTAL,
            "max_active": MAX_ACTIVE_ENTRIES,
            "max_proposed": MAX_PROPOSED_ENTRIES,
            "max_evidence": MAX_EVIDENCE,
            "text_max_chars": MAX_TEXT_CHARS,
            "max_must_not": MAX_MUST_NOT,
            "must_not_max_chars": MAX_TEXT_CHARS,
            "ending_action_max_chars": MAX_TEXT_CHARS,
        },
    }


def _counts(entries: list[dict[str, Any]], policies: dict[str, Any]) -> dict[str, int]:
    counts = {"entries": len(entries), "proposed": 0, "confirmed": 0, "pinned": 0, "retired": 0}
    for item in entries:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status in counts:
            counts[status] += 1
    counts["chapter_policies"] = len(policies)
    return counts


def serialize_contract(
    row: AuthorialContract | None,
    project_id: int,
    *,
    chapter: int = 1,
) -> dict[str, Any]:
    chapter = normalize_chapter(chapter)
    entries = copy.deepcopy(row.entries) if row is not None and isinstance(row.entries, list) else []
    policies = (
        copy.deepcopy(row.chapter_policies)
        if row is not None and isinstance(row.chapter_policies, dict)
        else {}
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "revision": int(row.revision) if row is not None else 0,
        "updated_at": _iso(row.updated_at) if row is not None else None,
        "updated_by": row.updated_by if row is not None else None,
        "entries": entries,
        "chapter_policies": policies,
        "effective": build_effective(entries, policies, chapter),
        "counts": _counts(entries, policies),
        "meta": meta_payload(),
    }


def get_contract_snapshot(db: Session, project_id: int, *, chapter: int = 1) -> dict[str, Any]:
    """只读快照；没有记录也返回空合约（revision=0），**不写库**。"""
    _project_or_404(db, project_id)
    row = _load_row(db, project_id)
    return serialize_contract(row, project_id, chapter=chapter)


def _check_revision(row: AuthorialContract | None, expected_revision: Any) -> int:
    current = int(row.revision) if row is not None else 0
    try:
        expected = int(expected_revision)
    except (TypeError, ValueError):
        expected = -1
    if expected != current:
        raise AuthorialContractError(
            "authorial_contract_stale",
            "作者性合约已被更新，请刷新后再试",
            409,
            revision=current,
        )
    return current


def _bump(row: AuthorialContract, *, by: str, now: datetime) -> None:
    row.revision = int(row.revision or 0) + 1
    row.updated_by = by
    row.updated_at = now


# ---------------------------------------------------------------------------
# 写操作（仅在明确调用时 commit）
# ---------------------------------------------------------------------------


def add_author_entry(
    db: Session,
    project_id: int,
    body: AuthorEntryCreate,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """作者新增条目 → source=author, status=confirmed|pinned。"""
    _project_or_404(db, project_id)
    row = _load_row(db, project_id)
    current = _check_revision(row, body.expected_revision)

    text = _clean_str(body.text, field="text", max_len=MAX_TEXT_CHARS, required=True)
    scope_ref = normalize_scope_ref(body.scope, body.scope_ref)
    expires_when = _clean_optional(body.expires_when, field="expires_when", max_len=MAX_REF_CHARS)
    evidence = _clean_evidence(body.evidence, required=False)
    pov_fields = _structured_pov_fields(
        body.kind,
        pov_character=body.pov_character,
        misread_target=body.misread_target,
        misread_action=body.misread_action,
    )

    entries = copy.deepcopy(row.entries) if row is not None and isinstance(row.entries, list) else []
    active = sum(1 for item in entries if item.get("status") != "retired")
    if len(entries) >= MAX_ENTRIES_TOTAL:
        raise AuthorialContractError(
            "authorial_contract_full", f"作者性合约最多保存 {MAX_ENTRIES_TOTAL} 条；可停用旧条目后再加", 409
        )
    if active >= MAX_ACTIVE_ENTRIES:
        raise AuthorialContractError(
            "authorial_contract_full", f"有效/待确认条目最多 {MAX_ACTIVE_ENTRIES} 条；可先停用旧条目", 409
        )

    now = _utcnow()
    entry = {
        "id": _new_entry_id(entries),
        "kind": body.kind,
        "text": text,
        "source": "author",
        "status": "pinned" if body.pinned else "confirmed",
        "scope": body.scope,
        "scope_ref": scope_ref,
        "confidence": 1.0,
        "expires_when": expires_when,
        "evidence": evidence,
        **pov_fields,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "decided_at": _iso(now),
        "decided_by": "author",
    }
    if row is None:
        row = _new_row(db, project_id)
    row.entries = [*entries, entry]
    row.revision = current + 1
    row.updated_by = "author"
    row.updated_at = now
    if commit:
        db.commit()
        db.refresh(row)
    out = serialize_contract(row, project_id, chapter=1)
    out["entry"] = copy.deepcopy(entry)
    return out


def propose_entries(
    db: Session,
    project_id: int,
    body: AuthorialProposalRequest,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Agent 提议：只追加 source=agent,status=proposed；去重、限流、不覆盖作者。"""
    _project_or_404(db, project_id)
    row = _load_row(db, project_id)
    entries = copy.deepcopy(row.entries) if row is not None and isinstance(row.entries, list) else []
    note = _clean_optional(body.note, field="note", max_len=MAX_NOTE_CHARS)
    added: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    now = _utcnow()
    now_iso = _iso(now)

    for index, proposal in enumerate(body.entries):
        text = _clean_str(proposal.text, field=f"entries[{index}].text", max_len=MAX_TEXT_CHARS, required=True)
        scope_ref = normalize_scope_ref(proposal.scope, proposal.scope_ref)
        expires_when = _clean_optional(
            proposal.expires_when, field=f"entries[{index}].expires_when", max_len=MAX_REF_CHARS
        )
        evidence = _clean_evidence(proposal.evidence, required=True)
        pov_fields = _structured_pov_fields(
            proposal.kind,
            pov_character=proposal.pov_character,
            misread_target=proposal.misread_target,
            misread_action=proposal.misread_action,
            field_prefix=f"entries[{index}].",
        )
        confidence = round(float(proposal.confidence), 4)
        if confidence < 0.0 or confidence > 1.0:
            raise AuthorialContractError("invalid_field", "confidence 必须在 0..1", 422)

        key = _norm_key(text)
        existing = _find_duplicate(entries, proposal.kind, key, proposal.scope, scope_ref)
        if existing is not None:
            skipped.append(
                {
                    "index": index,
                    "reason": "duplicate",
                    "existing_id": existing.get("id"),
                    "kind": proposal.kind,
                    "text": text,
                }
            )
            continue

        active_count = sum(1 for item in entries if item.get("status") != "retired")
        proposed_count = sum(1 for item in entries if item.get("status") == "proposed")
        if (
            len(entries) >= MAX_ENTRIES_TOTAL
            or active_count >= MAX_ACTIVE_ENTRIES
            or proposed_count >= MAX_PROPOSED_ENTRIES
        ):
            skipped.append(
                {
                    "index": index,
                    "reason": "cap_reached",
                    "kind": proposal.kind,
                    "text": text,
                }
            )
            continue

        entry = {
            "id": _new_entry_id(entries),
            "kind": proposal.kind,
            "text": text,
            "source": "agent",
            "status": "proposed",
            "scope": proposal.scope,
            "scope_ref": scope_ref,
            "confidence": confidence,
            "expires_when": expires_when,
            "evidence": evidence,
            **pov_fields,
            "created_at": now_iso,
            "updated_at": now_iso,
            "decided_at": None,
            "decided_by": None,
        }
        entries.append(entry)
        added.append(copy.deepcopy(entry))

    if added:
        if row is None:
            row = _new_row(db, project_id)
        row.entries = entries
        row.revision = int(row.revision or 0) + 1
        row.updated_by = "agent"
        row.updated_at = now
        if commit:
            db.commit()
            db.refresh(row)

    out = serialize_contract(row, project_id, chapter=1)
    out["added"] = added
    out["skipped"] = skipped
    if note is not None:
        out["note"] = note
    return out


def decide_entry(
    db: Session,
    project_id: int,
    entry_id: str,
    body: AuthorialDecisionRequest,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """作者确认/置顶/停用/恢复；`source` 保持不变（agent 提议被确认后仍是 agent 来源）。"""
    _project_or_404(db, project_id)
    row = _load_row(db, project_id)
    if row is None:
        raise AuthorialContractError("authorial_entry_not_found", "作者性条目不存在", 404)
    _check_revision(row, body.expected_revision)
    entries = copy.deepcopy(row.entries) if isinstance(row.entries, list) else []
    target_index = next(
        (i for i, item in enumerate(entries) if isinstance(item, dict) and item.get("id") == entry_id),
        None,
    )
    if target_index is None:
        raise AuthorialContractError("authorial_entry_not_found", "作者性条目不存在", 404)
    target = entries[target_index]
    current = str(target.get("status") or "")
    action = body.action
    if action == "confirm":
        new_status = "confirmed"  # proposed/retired/confirmed/pinned（pinned → 取消置顶）
    elif action == "pin":
        if current == "retired":
            raise AuthorialContractError(
                "invalid_status_transition", "已停用的条目不能直接置顶；请先恢复为已确认", 409
            )
        new_status = "pinned"
    elif action == "retire":
        new_status = "retired"
    else:  # pragma: no cover - Pydantic Literal 已拦截
        raise AuthorialContractError("invalid_action", "未知的作者操作", 422)

    now = _utcnow()
    now_iso = _iso(now)
    target["status"] = new_status
    target["updated_at"] = now_iso
    target["decided_at"] = now_iso
    target["decided_by"] = "author"
    entries[target_index] = target
    row.entries = entries
    row.revision = int(row.revision or 0) + 1
    row.updated_by = "author"
    row.updated_at = now
    if commit:
        db.commit()
        db.refresh(row)
    out = serialize_contract(row, project_id, chapter=1)
    out["entry"] = copy.deepcopy(target)
    return out


def set_chapter_policy(
    db: Session,
    project_id: int,
    chapter: int,
    body: ChapterPolicyRequest,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """作者设置某章策略（按章保存，允许不同章不同角色/收束/预算/焦点数）。"""
    _project_or_404(db, project_id)
    chapter = normalize_chapter(chapter)
    row = _load_row(db, project_id)
    current = _check_revision(row, body.expected_revision)
    expires_when = _clean_optional(body.expires_when, field="expires_when", max_len=MAX_REF_CHARS)
    required_change = _clean_optional(
        body.required_change, field="required_change", max_len=MAX_TEXT_CHARS
    )
    ending_action = _clean_optional(
        body.ending_action, field="ending_action", max_len=MAX_TEXT_CHARS
    )
    must_not: list[str] = []
    for raw in body.must_not:
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
        if text and text not in must_not:
            must_not.append(text)
    now = _utcnow()
    now_iso = _iso(now)
    policy = {
        "chapter": chapter,
        "chapter_role": body.chapter_role,
        "closure_level": body.closure_level,
        "linger_budget": round(float(body.linger_budget), 3),
        "focus_count": int(body.focus_count),
        "required_change": required_change,
        "must_not": must_not,
        "ending_action": ending_action,
        "scope": "chapter",
        "source": "author",
        "status": "confirmed",
        "confidence": 1.0,
        "expires_when": expires_when,
        "evidence": [],
        "updated_at": now_iso,
        "decided_at": now_iso,
        "decided_by": "author",
    }
    policies = copy.deepcopy(row.chapter_policies) if row is not None and isinstance(row.chapter_policies, dict) else {}
    policies[str(chapter)] = policy
    if row is None:
        row = _new_row(db, project_id)
    row.chapter_policies = policies
    row.revision = current + 1
    row.updated_by = "author"
    row.updated_at = now
    if commit:
        db.commit()
        db.refresh(row)
    out = serialize_contract(row, project_id, chapter=chapter)
    out["chapter_policy"] = copy.deepcopy(policy)
    return out


# ---------------------------------------------------------------------------
# 内部工具 / 供 Agent 工具使用
# ---------------------------------------------------------------------------


def _norm_key(text: str) -> str:
    return re.sub(r"[\s，。、；：！？!?,.“”\"'‘’「」『』（）()\[\]【】]+", "", str(text or "")).casefold()


def _find_duplicate(
    entries: list[dict[str, Any]],
    kind: str,
    norm_text: str,
    scope: str,
    scope_ref: str | None,
) -> dict[str, Any] | None:
    for item in entries:
        if not isinstance(item, dict) or item.get("status") == "retired":
            continue
        if (
            item.get("kind") == kind
            and item.get("scope") == scope
            and item.get("scope_ref") == scope_ref
            and _norm_key(str(item.get("text") or "")) == norm_text
        ):
            return item
    return None


def validate_proposal_payload(payload: dict[str, Any]) -> AuthorialProposalRequest:
    """供 Agent 工具调用：把原始 dict 走同一套 StrictRequest 校验。"""
    return AuthorialProposalRequest.model_validate(payload)


__all__ = [
    "AuthorEntryCreate",
    "AuthorialContractError",
    "AuthorialDecisionRequest",
    "AuthorialProposalEntry",
    "AuthorialProposalRequest",
    "ChapterPolicyRequest",
    "build_effective",
    "add_author_entry",
    "decide_entry",
    "get_contract_snapshot",
    "meta_payload",
    "normalize_chapter",
    "propose_entries",
    "resolve_chapter_entries",
    "serialize_contract",
    "set_chapter_policy",
    "validate_proposal_payload",
]
