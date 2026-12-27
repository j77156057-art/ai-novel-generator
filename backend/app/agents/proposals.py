"""EditProposal 提案状态机 + Version 快照 / 回滚（ADR-2026-10-12 第 5 步第 4 步）。

这是全项目**第一条写入路径**，因此本模块的写法与其它 agent 模块刻意不同：
其它模块是「只读 + 尽量不出错」，这里是「只写经过审批的那一处，且失败不留半截」。

## 四条不可协商的产品红线

1. **Assistant 依然不能写任何东西。**
   本模块的所有写函数（`apply_proposal` / `restore_version`）**只**由
   `routers/assistant_proposals.py` 的用户审批端点调用，且前置状态机校验
   （必须 `approved`）。`app.agents.registry` 的白名单里没有任何写工具，
   Assistant 模型无法触达这里 —— 它只能通过 `/api/assistant/proposals`
   把「想改什么」写成一条 `pending` 提案，然后**停下来等人**。

2. **提案的创建必须由用户显式指定改什么。**
   `build_proposal()` 要求 `type` + `target_kind` + `target_id` + `after_text`
   四者齐全，缺一不可。诊断 issue 可以作为 `reason` / `evidence` 的**素材**
   被引用（`from_issue`），但它**不能**替用户决定改哪儿、改成什么 ——
   那部分只能来自请求体本身。

3. **目标漂移即 stale，绝不静默重算。**
   提案创建时把目标的 sha256 存进 `scope_json.base_content_hash`；
   apply 前重算当前目标哈希，不一致 → 提案置 `stale`（终态）+ HTTP 409，
   要求重新生成提案。任何「看着差不多就自动打补丁」都是错的方向。

4. **要么都成，要么都不成。**
   `apply_proposal` 与 `restore_version` 把「写业务表 + 写 Version 快照 +
   改提案状态」放在**同一个事务**里：全部成功才`db.commit()`，
   任一步抛错立即 `db.rollback()` 并把异常原样冒泡。
   不存在「业务表改了但快照没写」的中间态。

## 为什么最终引入 LangGraph 审批子图

本模块最初刻意不用 LangGraph：状态只有 5 个、单向为主，用显式转移表
（`ALLOWED_TRANSITIONS`）就能表达，且转移条件是纯函数、可离线枚举。
后来按产品要求引入 `langgraph`，但**只把「审批转移」这一步交给
`app.agents.approval_graph` 的子图编排**：

- 状态事实仍由本模块的 `ALLOWED_TRANSITIONS` + `validate_action` 决定；
  子图节点只调用这里的 `approve_proposal` / `reject_proposal` /
  `apply_proposal`，不另抄一份状态集合；
- 批量应用（`apply_selected`）与回滚（`restore_version`）仍是直接调用，
  不被子图包一层，避免「整批同事务」的语义被拆散；
- Writer 主链路零改动，也不存在「图里偷偷写业务表」的路径。

一句话：图负责把「谁先谁后」画出来，能不能做仍然由状态机说了算。

## patch 的能力边界（硬约束 4）

`EditProposal.patch_json` **只能**描述对以下四处的修改：

| target_kind | 落点 | type | 说明 |
|---|---|---|---|
| `generation_text` | `generations.text` | `text_edit` | 段落正文 |
| `project_plot_bible` | `projects.plot_bible` | `fact_resolution` | 剧情圣经（权威层） |
| `prompt_override` | `prompt_overrides.override_text` | `prompt_edit` | 提示词**运行时覆写表** |
| `novel_chunk_text` | `novel_chunks.text` | `corpus_text_edit` | 参考语料分片正文（第 10 步） |

明确**不**提供：删除 Project、删除 Generation、删除 NovelChunk、修改
AppSetting（LLM key）。这些能力即使将来也不走提案审批 —— LLM key 是运维配置，
不是创作产物。`validate_patch()` 用白名单 + 黑名单双重把关：出现未知键、出现
delete 类op、出现黑名单目标名，一律`ValueError`（router 转 422）。

改提示词**只**写运行时覆写表，`backend/app/generation/prompts.py` 源文件
一个字节都不动（b58c763 基线）。

## `corpus_text_edit`（第 10 步）：语料正文的第一条受审写入通道

错字 / 断字 / 残句的修正（`app.agents.text_clean` 检出、`clean-corpus` 复核）
**绝不静默改文本** —— 它们产出 `corpus_text_edit` 提案（`target_id` = chunk_id），
再走同一条 `approve → apply` 通道落库。三点设计约束：

1. **`novel_chunk_text` 仅接受 `corpus_text_edit`**（一一映射不变）；
2. **漂移判据用 chunk 当前内容的 sha256**（`base_content_hash`，服务端算）——
   提案创建后 chunk 被别处改过 → apply 时 409 stale，不静默覆盖；
3. **改文本即失效向量**：`write_target` 落库时把该分片 `embedding` 置空
   （文本变了、旧向量就是错的），检索对该分片退化为 BM25，由
   `audit.chunks_without_embedding` 提示补跑。这是 `write_target` **唯一**
   会碰到第二列的例外，理由写在 `write_target` 内。

批量可用性（一本 500 万字小说可能上千处修正）走 `apply_selected`：
请求体必须**显式枚举** proposal id、**上限封顶**、每条单独漂移校验、
整批同一事务（任一失败全回滚）。没有通配符入口。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

# ====================================================================
# 取值域常量（fail loud 的第一道闸：非法值在这里就被拒，不进库）
# ====================================================================

#: 提案类型。每一类**恰好**对应一个 target_kind —— 一一映射是刻意的：
#: 多对多会让「这个提案到底改哪儿」变成需要读代码才能回答的问题。
PROPOSAL_TYPES: tuple[str, ...] = (
    "text_edit",
    "prompt_edit",
    "fact_resolution",
    "corpus_text_edit",
)

#: 提案类型 → target_kind 的唯一映射。
TYPE_TO_TARGET_KIND: dict[str, str] = {
    "text_edit": "generation_text",
    "prompt_edit": "prompt_override",
    "fact_resolution": "project_plot_bible",
    "corpus_text_edit": "novel_chunk_text",
}

#: 合法的 target_kind 全集（= set(TYPE_TO_TARGET_KIND.values())）。
TARGET_KINDS: tuple[str, ...] = tuple(TYPE_TO_TARGET_KIND.values())

#: Version.kind 取值域。第 10 步新增 `corpus_text`：语料分片正文的版本
#: 与生成正文（`text`）**分开**，否则 `/versions?kind=text` 会把参考语料的
#: 清洗版本和用户自己的创作正文混在一起。
VERSION_KINDS: tuple[str, ...] = ("text", "prompt", "bible", "mixed", "corpus_text")

#: 风险等级。
RISK_LEVELS: tuple[str, ...] = ("low", "medium", "high")

#: 提案状态机的全部状态。
PROPOSAL_STATUSES: tuple[str, ...] = (
    "pending",
    "approved",
    "rejected",
    "applied",
    "stale",
    "rolled_back",
)

#: 状态 / 动作 → 人话（错误提示用；内部枚举不直接摆给作者）。
STATUS_LABELS: dict[str, str] = {
    "pending": "待批准",
    "approved": "已批准",
    "rejected": "已拒绝",
    "applied": "已应用",
    "stale": "目标已变、需重新生成",
    "rolled_back": "已回滚",
}

ACTION_LABELS: dict[str, str] = {
    "approve": "批准",
    "reject": "拒绝",
    "apply": "应用",
}

#: 状态转移表：`{当前状态: {允许的动作}}`。
#:
#: `restore` 不在这里 —— 它不是提案的动作，而是 Version 的动作，
#: 由 `restore_version()` 单独处理（`applied → rolled_back`）。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"approve", "reject"}),
    "approved": frozenset({"apply"}),
    "applied": frozenset(),
    "rejected": frozenset(),
    "stale": frozenset(),
    "rolled_back": frozenset(),
}

#: patch_json 允许出现的键（白名单）。
ALLOWED_PATCH_KEYS: frozenset[str] = frozenset({"fields", "merge", "prompt_key"})

#: scope_json 里**服务端独占**的键，请求体一律不得指定（P0/P1 修复）。
#:
#: 这四个键共同构成「审批依据 + 漂移判据」：
#: - `base_content_hash`：apply 前漂移比对的基线（= before 的 sha256）。
#:   允许请求体写它 → 传空串即可让 `str(... or "")` 变成 falsy，
#:   再配合漂移判定的 `if expected_hash and ...` 短路，漂移检测**整个失效**，
#:   用户手改内容被静默覆盖。
#: - `diff` / `impact` / `target_snapshot`：审批人看到的「改了什么、影响多大」。
#:   允许请求体写它 → 真实改动是整段替换，审批人看到的是「仅修正一个错别字」。
#:
#: 一句话：这些不是「用户元数据」，是**协议的判定依据**，必须由服务端产出。
SERVER_COMPUTED_SCOPE_KEYS: frozenset[str] = frozenset({
    "base_content_hash",
    "target_snapshot",
    "diff",
    "impact",
})

#: patch_json 里禁止出现的键片段（黑名单）—— 这些名字代表「越过审批流的破坏性操作」。
FORBIDDEN_PATCH_TOKENS: tuple[str, ...] = (
    "delete",
    "drop",
    "truncate_table",
    "app_setting",
    "api_key",
    "llm_key",
    "provider",
    "password",
    "secret",
)

#: 禁止作为修改目标的表名/ 对象名（即便有人伪造 target_kind 也拦一道）。
FORBIDDEN_TARGET_NAMES: frozenset[str] = frozenset({
    "app_settings",
    "app_setting",
    "projects_delete",
    "generations_delete",
    "raw_novels",
    "novel_chunks",
    "kg_nodes",
    "kg_edges",
    "facts",
    "agent_runs",
    "evidence",
})

#: 版本指纹的最大长度（超过即视为异常输入，直接拒）。
MAX_TEXT_LEN = 200_000

#: 单份快照允许的最大字符数（防爆库；正文段落远小于此）。
MAX_SNAPSHOT_LEN = 400_000

#: 受控批量应用的单批上限（proposal 条数）。
#:
#: 取值依据：
#: 1. **事务边界**：整批在同一事务内，每条都要读目标 + 算哈希 + 写业务表 +
#:    写 Version 快照。50 条让单事务的写放大有界（50 行 Version + 50 行状态），
#:    不会因一本 500 万字语料的上千处修正把单个事务撑爆或长锁；
#: 2. **人审单位**：清洗产出的 proposal 是给人逐条/成组核对的，50 约等于
#:    「一屏能过一遍」的规模；超过就应分几次确认，避免「一键放行一大批」；
#: 3. 与 `clean-corpus` 单次提案上限（同取 50）对齐，清洗→审核→应用的
#:    每批规模一致，心智负担统一。
#: 需要更多时**分批调用**即可（显式枚举下一批 id），不支持通配符。
MAX_BULK_APPLY = 50


# ====================================================================
# 异常类型（router 按类型映射 HTTP 状态码）
# ====================================================================


class ProposalError(Exception):
    """提案域的基类异常。"""


class PatchRejected(ProposalError):
    """patch 越界（未知键 / 删除类 op / 黑名单目标）→ router 转 422。"""


class InvalidTransition(ProposalError):
    """状态机拒绝该转移 → router 转 409。"""

    def __init__(self, current: str, action: str, reason: str = "") -> None:
        self.current = current
        self.action = action
        if reason:
            super().__init__(reason)
            return
        status = STATUS_LABELS.get(current, "状态未知")
        act = ACTION_LABELS.get(action, "这个操作")
        allowed = sorted(
            ACTION_LABELS.get(a, a) for a in ALLOWED_TRANSITIONS.get(current, frozenset())
        )
        tail = f"现在只能：{'、'.join(allowed)}" if allowed else "这条提案已经不能再操作"
        super().__init__(f"这条提案{status}，不能{act}；{tail}")


class TargetDrifted(ProposalError):
    """目标内容已变（提案基线哈希与当前哈希不一致）→ 提案置 stale + 409。

    `current_hash` / `expected_hash` 放进异常属性，便于测试与排障直接比对，
    不用再去翻库。
    """

    def __init__(self, expected_hash: str, current_hash: str) -> None:
        self.expected_hash = expected_hash
        self.current_hash = current_hash
        super().__init__(
            "目标内容已被改动，这条提案不能再应用，需要基于最新内容重新生成："
            f"改动前 {expected_hash[:12]}… ≠ 现在 {current_hash[:12]}…"
        )


class TargetMissing(ProposalError):
    """目标行不存在 / 与提案的project 不匹配 → 404。"""


class BulkApplyConflict(ProposalError):
    """受控批量应用：整批未写入（含 stale / 状态不符）→ router 转 409。

    `report` 保留**逐条**的失败原因，让调用方（和用户）能一眼看出「哪条 stale」，
    而不是只收到一句「批量失败」。整批语义：只要有一条不满足，**一条都不写**。
    """

    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report
        super().__init__(report.get("reason") or "批量应用失败，整批未写入")


# ====================================================================
# 小工具：哈希 / 规范化 / diff
# ====================================================================


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def canonical_text(value: Any) -> str:
    """把任意目标内容规范成**稳定字符串**，供哈希与 diff 使用。

    - `str` → 原样（正文段落走这条）；
    - `None` → `""`（未设置的 plot_bible 视作空对象，语义上等价）；
    - dict / list → `json.dumps(sort_keys=True, ensure_ascii=False)`。

    `sort_keys=True` 是哈希稳定的前提：同一个 dict 换了插入顺序也必须得到
    同一个 content_hash，否则漂移检测会被无��的序列化噪声触发。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def content_hash(value: Any) -> str:
    """目标内容的 sha256（对 `canonical_text` 的结果取哈希）。"""
    payload = canonical_text(value).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def request_hash(payload: Any) -> str:
    """请求体哈希（写进 AgentRun.request_hash，同一请求重放可关联）。"""
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def unified_diff(before: str, after: str, *, context: int = 2,
                 before_label: str = "before", after_label: str = "after") -> str:
    """生成人类可读的 unified diff（提案详情与 Version 对比都用它）。

    正文很长时不限制输出长度会导致响应体爆掉，因此统一在源头截断到
    200 行；截断标记写进返回文本，**不静默**丢尾巴。
    """
    before_lines = (before or "").splitlines()
    after_lines = (after or "").splitlines()
    diff_lines = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=before_label,
            tofile=after_label,
            lineterm="",
            n=context,
        )
    )
    if not diff_lines:
        return ""
    truncated = diff_lines[:200]
    if len(diff_lines) > len(truncated):
        truncated.append(f"...（diff 共{len(diff_lines)} 行，已截断）")
    return "\n".join(truncated)


# ====================================================================
# patch 校验：能力边界的 enforcement
# ====================================================================


def validate_patch(
    *,
    proposal_type: str,
    target_kind: str,
    target_id: str,
    patch: dict[str, Any] | None,
    prompt_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    """校验并归一化 patch_json；不合法抛 `PatchRejected`。

    三重把关：

    1. **类型 ↔ 目标一致性**：`target_kind` 必须是 `TYPE_TO_TARGET_KIND[type]`。
       传 `type="text_edit"` + `target_kind="prompt_override"` 会被拒 ——
       这类组合会让审计表里的 type 与实际落点对不上。
    2. **键白名单**：patch 只允许 `fields` / `merge` / `prompt_key`。
       多余的键（哪怕看着无害）一律拒 —— 请求体已经是 StrictRequest，
       patch_json 是嵌套字典，这一层是唯一的把关点。
    3. **破坏性 token 黑名单**：任何键名或值里出现 `delete` / `api_key` 等
       片段即拒。这不是靠字符串匹配的「安全」，而是防止后续有人顺手加一个
       `{"op": "delete"}` 就把破坏性能力带进来。

    返回归一化后的 patch（键序稳定，便于哈希与快照复现）。
    """
    if proposal_type not in PROPOSAL_TYPES:
        raise PatchRejected(
            f"type 必须是 {PROPOSAL_TYPES} 之一，收到 {proposal_type!r}"
        )
    expected_kind = TYPE_TO_TARGET_KIND[proposal_type]
    if target_kind != expected_kind:
        raise PatchRejected(
            f"type={proposal_type!r} 只能作用于 target_kind={expected_kind!r}，"
            f"收到 {target_kind!r}"
        )
    if not str(target_id or "").strip():
        raise PatchRejected("target_id 不能为空（提案必须指向一个确定的目标）")

    normalized: dict[str, Any] = dict(patch or {})

    # —— 黑名单：键名与字符串值里的破坏性 token——
    for key, value in normalized.items():
        key_l = str(key).lower()
        for token in FORBIDDEN_PATCH_TOKENS:
            if token in key_l:
                raise PatchRejected(
                    f"patch 键 {key!r} 命中禁止片段 {token!r}；"
                    "提案通道不提供删除 / 配置类操作"
                )
        if isinstance(value, str):
            value_l = value.lower()
            for token in FORBIDDEN_PATCH_TOKENS:
                if token in value_l:
                    raise PatchRejected(
                        f"patch[{key!r}] 的值命中禁止片段 {token!r}"
                    )

    # —— 黑名单：目标名 ——
    tid_l = str(target_id).strip().lower()
    if tid_l in FORBIDDEN_TARGET_NAMES:
        raise PatchRejected(
            f"target_id={target_id!r} 是禁止的修改目标；"
            "提案只能改generations.text / projects.plot_bible / 提示词运行时覆写"
        )

    # —— 白名单：键集合 ——
    extra = set(normalized) - ALLOWED_PATCH_KEYS
    if extra:
        raise PatchRejected(
            f"patch 含未知键 {sorted(extra)}；只允许 {sorted(ALLOWED_PATCH_KEYS)}"
        )

    # —— 按type 补齐 /校验语义键——
    if target_kind == "generation_text":
        fields = normalized.get("fields", ["text"])
        if list(fields) != ["text"]:
            raise PatchRejected(
                f"text_edit 只能改 fields=['text']，收到 {fields!r}"
            )
        if not str(target_id).strip().isdigit():
            raise PatchRejected(
                f"text_edit 的 target_id 必须是 generations.id（整数），收到 {target_id!r}"
            )
        normalized["fields"] = ["text"]
    elif target_kind == "project_plot_bible":
        fields = normalized.get("fields", ["plot_bible"])
        if list(fields) != ["plot_bible"]:
            raise PatchRejected(
                f"fact_resolution 只能改 fields=['plot_bible']，收到 {fields!r}"
            )
        if str(target_id).strip() != "plot_bible":
            raise PatchRejected(
                "fact_resolution 的 target_id 必须是 'plot_bible'"
            )
        normalized["fields"] = ["plot_bible"]
    elif target_kind == "novel_chunk_text":
        fields = normalized.get("fields", ["text"])
        if list(fields) != ["text"]:
            raise PatchRejected(
                f"corpus_text_edit 只能改 fields=['text']，收到 {fields!r}"
            )
        if not str(target_id).strip().isdigit():
            raise PatchRejected(
                f"corpus_text_edit 的 target_id 必须是 novel_chunks.id（整数），"
                f"收到 {target_id!r}"
            )
        normalized["fields"] = ["text"]
    else:  # prompt_override
        allowed_keys = tuple(prompt_keys or ())
        prompt_key = normalized.get("prompt_key") or str(target_id).strip()
        if allowed_keys and prompt_key not in allowed_keys:
            raise PatchRejected(
                f"prompt_key={prompt_key!r} 不在可覆写范围 {list(allowed_keys)} 内"
            )
        normalized["prompt_key"] = prompt_key
        normalized["fields"] = ["override_text"]
        normalized.setdefault("merge", False)

    return normalized


def validate_action(current_status: str, action: str) -> None:
    """状态机闸门：`(current_status, action)` 不合法抛 `InvalidTransition`。"""
    allowed = ALLOWED_TRANSITIONS.get(current_status)
    if allowed is None:
        raise InvalidTransition(current_status, action)
    if action not in allowed:
        raise InvalidTransition(current_status, action)


def validate_risk_level(value: str | None, *, default: str = "low") -> str:
    """风险等级校验；None 走默认值，非法值抛 `PatchRejected`（→ 422）。"""
    if value is None:
        return default
    if value not in RISK_LEVELS:
        raise PatchRejected(
            f"risk_level 必须是 {RISK_LEVELS} 之一，收到 {value!r}"
        )
    return value


# ====================================================================
# 目标读写：三类目标各自的 before/after 语义
# ====================================================================


@dataclass(frozen=True)
class TargetState:
    """某一时刻的目标内容 + 其指纹。"""

    target_kind: str
    target_id: str
    content: str          # canonical_text 之后的字符串
    hash: str             # sha256(content)
    exists: bool          # 目标行是否存在（generation 不存在时为 False）

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "content_hash": self.hash,
            "exists": self.exists,
        }


def read_target(db: Any, project_id: int, target_kind: str,
                target_id: str) -> TargetState:
    """读目标当前内容并算指纹。**纯读**，不产生任何副作用。

    `prompt_override` 目标读的是「当前生效的覆写文本」；没有覆写时内容是空串
    （= 代码默认），这样「把覆写删掉」等价于「回到代码默认」能被 diff 正确表达。
    """
    if target_kind == "generation_text":
        from app.models import Generation

        gid = int(target_id)
        gen = db.get(Generation, gid)
        if gen is None or int(gen.project_id) != int(project_id):
            raise TargetMissing("要改的那段正文不存在，或不属于这个项目")
        content = canonical_text(gen.text or "")
        return TargetState(target_kind, target_id, content,
                           content_hash(content), True)

    if target_kind == "project_plot_bible":
        from app.models import Project

        proj = db.get(Project, project_id)
        if proj is None:
            raise TargetMissing("这个项目不存在（可能已被删除）")
        content = canonical_text(proj.plot_bible)
        return TargetState(target_kind, target_id or "plot_bible", content,
                           content_hash(content), True)

    if target_kind == "prompt_override":
        from app.agents.prompt_overrides import get_active_override
        from app.agents.prompt_overrides import CODE_DEFAULTS

        key = str(target_id).strip()
        row = get_active_override(db, project_id, key)
        if row is not None:
            content = canonical_text(row.override_text)
        else:
            # 无覆写 → 生效内容是代码默认块
            content = canonical_text(CODE_DEFAULTS.get(key, ""))
        return TargetState(target_kind, key, content, content_hash(content),
                           row is not None)

    if target_kind == "novel_chunk_text":
        from app.models import NovelChunk

        # 语料是**全局**的（raw_novels 不属于任何项目），分片没有 project_id。
        # 因此这里不校验归属，只按 chunk id 取：project_id 在 corpus_text_edit
        # 里只是 AgentRun 的审计锚点，不是访问控制维度。
        chunk = db.get(NovelChunk, int(target_id))
        if chunk is None:
            raise TargetMissing("要改的那段参考语料不存在")
        content = canonical_text(chunk.text or "")
        return TargetState(target_kind, str(target_id), content,
                           content_hash(content), True)

    raise PatchRejected(f"未知 target_kind={target_kind!r}")


def repair_write_allowed(scope: dict[str, Any]) -> str | None:
    """受控修复的写回准入：返回 `'global'` / `'local'` / `None`。

    - `'global'`：整段验收已通过（`semantic_accepted`），全局义务已关闭。
    - `'local'` ：局部修复已被独立复验授权（`local_apply_authorized`）—— 目标违例已解决、
      范围外逐字不变、保留事实未被改动；全局验收义务被重新绑定到 apply 后的新正文上
      （见 `merge_pending_acceptance`），生成守卫继续拦截。
    - `None`   ：两者都不满足 → 拒绝写回。

    这条局部通道是「解除 apply 死锁」的关键：原实现的闸门只认 `semantic_accepted`，
    而它依赖 `unresolved` 为空，`unresolved` 里的 `inventory_partial_coverage` 与
    `full_scope_acceptance_unverified` 恒定读自**原诊断**的 inventory（正文修订不改变它），
    于是任何修复都永远无法落地 —— 修不好就无法验收，不修就无法验收。
    """
    if scope.get("semantic_accepted") is True:
        return "global"
    if scope.get("local_apply_authorized") is True:
        return "local"
    return None


def write_target(db: Any, project_id: int, target_kind: str, target_id: str,
                 new_content: str, repair_context: dict[str, Any] | None = None) -> None:
    """把新内容写入目标（**不 commit** —— 事务边界由调用方掌握）。

    只改目标那一列，不顺手覆盖别的字段：写 `generations.text` 不会动
    title / outline，写 `plot_bible` 不动正文。

    **例外（改正文才有的连锁）**：正文变了，它的摘要、项目摘要树就都过期了；
    派生 KG / 事实必须重建（`derived_state=pending_rebuild`），
    在重建完成前必须挡住生成（`body_revision_requires_review`）。
    不写这个守卫的话，「改了正文 → 派生状态待重建」这条链根本不会启动 ——
    实测踩过：重建入口永远回 `rebuild_requires_body_revision`。

    `repair_context`：受控修复的全局验收义务（`global_acceptance_state`）。
    传入时把未解决义务**重新绑定**到新正文哈希，写进 `plot_timeline['pending_acceptance']`——
    义务不删除、不缩小，只是换了它所针对的正文版本。
    """
    if target_kind == "generation_text":
        from app.models import Generation

        gid = int(target_id)
        gen = db.get(Generation, gid)
        if gen is None or int(gen.project_id) != int(project_id):
            raise TargetMissing("要改的那段正文不存在，或不属于这个项目")
        gen.text = new_content
        gen.summary = None
        # 正文被提案改写：上一版的素材脚注不再描述这段正文，一并清空。
        gen.materials_json = None
        from app.models import Project

        project = db.get(Project, project_id)
        if project is not None:
            project.summary = None
            project.summary_tree = None
            timeline = dict(project.plot_timeline or {})
            new_hash = content_hash(new_content)
            timeline.update(
                completion={}, done=[], last_judged_segment=0,
                body_revision_requires_review={
                    'generation_id': gen.id, 'segment_no': gen.segment_no,
                    'content_hash': new_hash,
                },
            )
            timeline.pop('derived_rebuild', None)
            timeline['derived_state'] = {
                'kg': 'pending_rebuild', 'facts': 'pending_rebuild',
                'changed_generation_id': gen.id, 'body_hash': new_hash,
            }
            if repair_context:
                from app.agents.body_acceptance import (
                    body_fingerprint,
                    merge_pending_acceptance,
                )
                pending = merge_pending_acceptance(
                    timeline.get('pending_acceptance'),
                    repair_context.get('global_acceptance_state'),
                    bound_body_hash=new_hash)
                # 验收义务绑定的是**正文指纹**（不含冻结契约）——与整段验收用的是同一把尺。
                rows = db.query(Generation).filter_by(project_id=project_id) \
                           .order_by(Generation.segment_no, Generation.id).all()
                pending['bound_body_hash'] = body_fingerprint(list(rows))
                pending['diagnostic_run_id'] = (repair_context.get('diagnostic_run_id')
                                                or pending.get('diagnostic_run_id'))
                timeline['pending_acceptance'] = pending
                timeline['body_revision_requires_review']['pending_acceptance'] = {
                    'unresolved_count': len(pending['unresolved']),
                    'bound_body_hash': pending['bound_body_hash'],
                    'diagnostic_run_id': repair_context.get('diagnostic_run_id')}
            project.plot_timeline = timeline
        return

    if target_kind == "project_plot_bible":
        from app.models import Project

        proj = db.get(Project, project_id)
        if proj is None:
            raise TargetMissing("这个项目不存在（可能已被删除）")
        proj.plot_bible = json.loads(new_content) if new_content else None
        return

    if target_kind == "prompt_override":
        from app.agents.prompt_overrides import set_active_override

        set_active_override(
            db,
            project_id=project_id,
            prompt_key=str(target_id).strip(),
            override_text=new_content,
        )
        return

    if target_kind == "novel_chunk_text":
        from app.models import NovelChunk

        chunk = db.get(NovelChunk, int(target_id))
        if chunk is None:
            raise TargetMissing("要改的那段参考语料不存在")
        chunk.text = new_content
        # —— 唯一会碰第二列的一处，理由如下 ——
        # 分片的 embedding 是**旧文本**的向量。文本改了还留着旧向量，检索会
        # 拿"对不上的向量"召回这个分片 —— 这是静默错配，比"暂时没有向量"危险
        # 得多。故置空，让该分片的向量路退化为 BM25（确定的正确行为），由
        # audit 的 `chunks_without_embedding` 提示补跑 embedding。
        chunk.embedding = None
        return

    raise PatchRejected(f"未知 target_kind={target_kind!r}")


def _coerce_after_content(proposal_type: str, after_text: str | None) -> str:
    """校验并归一化 after_text。

    `fact_resolution` 写的是 plot_bible，必须是**合法 JSON** —— 让它在写库前
    就失败，而不是等到下一次读 plot_bible 的代码里炸出一个 KeyError。
    """
    text = after_text or ""
    if len(text) > MAX_TEXT_LEN:
        raise PatchRejected(
            f"after_text 超长（{len(text)} > {MAX_TEXT_LEN}）"
        )
    ensure_encoding_clean(text, field="after_text")
    if proposal_type == "fact_resolution":
        if not text.strip():
            return "{}"
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PatchRejected(
                f"fact_resolution 的 after_text 必须是合法 JSON：{exc}"
            ) from exc
        if not isinstance(parsed, dict):
            raise PatchRejected(
                "fact_resolution 的 after_text 必须是 JSON **对象**（plot_bible 是 dict）"
            )
        # 也必须检查解析后的规范文本：`\ufffd` 作为 ASCII 转义写进 JSON
        # 时原文扫描看不到 U+FFFD，解析后却会变成真正的损坏字符。
        normalized = canonical_text(parsed)
        ensure_encoding_clean(normalized, field="after_text")
        return normalized
    if proposal_type == "prompt_edit" and not text.strip():
        raise PatchRejected("prompt_edit 的 after_text 不能为空（空串语义是「回到代码默认」，"
                            "那应该用删除覆写的独立流程，不在提案通道里表达）")
    if proposal_type == "corpus_text_edit" and not text.strip():
        raise PatchRejected(
            "corpus_text_edit 的 after_text 不能为空 —— 本通道**只改正文、不删分片**；"
            "如需移除整个分片，请在语料管理里删除（那是另一条独立流程）"
        )
    return text


# ====================================================================
# 编码损坏与整份文本改动差异校验（卡片 / 创建 / 批准共用）
# ====================================================================

_BAD_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LONE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def encoding_issues(text: str | None) -> list[str]:
    """识别编码损坏与不可见控制字符（U+FFFD / NUL / 未配对代理项）。"""
    value = str(text or "")
    issues: list[str] = []
    replacements = value.count("\ufffd")
    if replacements:
        issues.append(f"含 {replacements} 个 Unicode 替换字符 U+FFFD（典型为 UTF-8 编码损坏）")
    controls = len(_BAD_CONTROL_RE.findall(value))
    if controls:
        issues.append(f"含 {controls} 个不可见控制字符")
    surrogates = len(_LONE_SURROGATE_RE.findall(value))
    if surrogates:
        issues.append(f"含 {surrogates} 个未配对代理项字符")
    return issues


def ensure_encoding_clean(text: str | None, *, field: str = "after_text") -> str:
    """含编码损坏的整份文本不得构造待确认卡、创建或批准提案。

    整份剧情圣经/正文重写一旦夹带 U+FFFD，确认后会把无关段落写坏；在最早
    的卡片构造点与最后的创建/批准/应用闸门都拒绝，避免只靠前端肉眼发现。
    """
    value = str(text or "")
    issues = encoding_issues(value)
    if issues:
        raise PatchRejected(
            f"{field} 未通过编码校验：{'；'.join(issues)}。"
            "请重新读取原文后再生成，切勿确认这张卡。"
        )
    return value


def _json_diff_paths(before: Any, after: Any, path: str = "") -> list[str]:
    """递归列出 JSON 改动路径（叶子值变更 / 增删键 / 数组长度变化）。"""
    if type(before) is not type(after):
        return [path or "$"]
    if isinstance(before, dict):
        out: list[str] = []
        for key in sorted(set(before) | set(after)):
            child = f"{path}.{key}" if path else str(key)
            if key not in before or key not in after:
                out.append(child)
            else:
                out.extend(_json_diff_paths(before[key], after[key], child))
        return out
    if isinstance(before, list):
        out = []
        if len(before) != len(after):
            out.append(f"{path}.length" if path else "length")
        for index, (left, right) in enumerate(zip(before, after)):
            out.extend(_json_diff_paths(left, right, f"{path}[{index}]"))
        return out
    return [] if before == after else [path or "$"]


def json_change_paths(before: Any, after: Any) -> list[str]:
    """公开给整份设定卡构造点复用的 JSON 差异路径列表。"""
    return _json_diff_paths(before, after)


def describe_proposal_change(
    before_text: str | None,
    after_text: str,
    *,
    proposal_type: str = "",
    target_kind: str = "",
) -> dict[str, Any]:
    """给人看的差异摘要，用于卡片 detail 与失败提示。

    整份 JSON（plot_bible）按字段列出改动；其余整段文本按字数增减描述。
    这里只负责告诉作者「整份替换实际改了几处」，不替作者决定是否允许修改。
    """
    after_text = str(after_text or "")
    before_text = str(before_text or "")
    after_json = None
    before_json = None
    if proposal_type == "fact_resolution" or target_kind == "project_plot_bible":
        try:
            before_json = json.loads(before_text) if before_text.strip() else None
            after_json = json.loads(after_text)
        except (TypeError, ValueError):
            before_json = after_json = None
    if isinstance(before_json, (dict, list)) and isinstance(after_json, (dict, list)):
        paths = _json_diff_paths(before_json, after_json)
        shown = "、".join(paths[:4]) + (" 等" if len(paths) > 4 else "")
        summary = (
            f"改动 {len(paths)} 处字段：{shown}" if paths
            else "未检测到字段变化"
        )
        return {"summary": summary, "changed_count": len(paths),
                "changed_paths": paths[:30], "kind": "json"}
    if not before_text:
        return {"summary": f"整段写入：新 {len(after_text)} 字",
                "changed_count": 0, "changed_paths": [], "kind": "text"}
    matcher = difflib.SequenceMatcher(None, before_text, after_text)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    summary = (
        f"整段改写：原 {len(before_text)} 字 → 新 {len(after_text)} 字"
        f"（新增 {added} / 删除 {removed} 字）"
    )
    return {"summary": summary, "changed_count": 0, "changed_paths": [],
            "kind": "text"}


# ====================================================================
# 提案构建（写入 pending 行；由用户审批端点调用）
# ====================================================================


def build_proposal(
    db: Any,
    *,
    run_id: int,
    project_id: int,
    proposal_type: str,
    target_kind: str,
    target_id: str,
    after_text: str | None,
    reason: str,
    scope: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    risk_level: str | None = None,
    created_by: str | None = None,
    prompt_keys: Iterable[str] | None = None,
) -> Any:
    """构造一条 `pending` 提案并 `db.add`（**不 commit**，事务由caller 收口）。

    此刻**零业务表写入** —— 只往 `edit_proposals` 落一行待审记录。
    before/after、影响范围、关联证据、风险等级在创建时就固化，
    这样审批人看到的就是将要发生的事，而不是一句「建议优化」。

    `scope_json` 里存 `base_content_hash`（= before 的 sha256）——
    这是第4 条红线（漂移即 stale）的判据来源。
    """
    from app.models import EditProposal

    patch = validate_patch(
        proposal_type=proposal_type,
        target_kind=target_kind,
        target_id=target_id,
        patch=scope.get("patch") if isinstance(scope, dict) else None,
        prompt_keys=prompt_keys,
    )

    before = read_target(db, project_id, target_kind, target_id)
    after = _coerce_after_content(proposal_type, after_text)
    if isinstance(scope, dict) and "fixed_range" in scope:
        from app.agents.body_consistency import build_body_candidate

        r = scope["fixed_range"]
        try:
            candidate = build_body_candidate(
                before.content, r["start"], r["end"], r["replacement"],
                allow_delete=r["replacement"] == "")
            if target_kind != "generation_text" or candidate["after_text"] != after:
                raise ValueError("outside_fixed_range")
            if (r.get("range_hash", candidate["fixed_range"]["range_hash"])
                    != candidate["fixed_range"]["range_hash"]):
                raise ValueError("stale_range")
        except (ValueError, KeyError, TypeError) as exc:
            raise PatchRejected("invalid_fixed_range:" + str(exc)) from exc
    if isinstance(scope, dict) and scope.get("fixed_ranges"):
        # 链式多区间修订：范围外必须逐字不变，服务端按区间重建并比对 after_text。
        from app.agents.body_consistency import build_body_candidate_multi

        ranges = scope["fixed_ranges"]
        try:
            candidate = build_body_candidate_multi(
                before.content,
                [{"start": r["start"], "end": r["end"], "replacement": r["replacement"]}
                 for r in ranges],
                allow_delete=any(r["replacement"] == "" for r in ranges))
            if target_kind != "generation_text" or candidate["after_text"] != after:
                raise ValueError("outside_fixed_ranges")
            for r, built in zip(ranges, candidate["fixed_ranges"]):
                if r.get("range_hash", built["range_hash"]) != built["range_hash"]:
                    raise ValueError("stale_range")
        except (ValueError, KeyError, TypeError) as exc:
            raise PatchRejected("invalid_fixed_ranges:" + str(exc)) from exc
    if content_hash(after) == before.hash:
        raise PatchRejected(
            "after_text 与目标当前内容完全一致（无变化）；"
            "不生成空提案，避免审批列表被无意义条目淹没"
        )

    scope_payload: dict[str, Any] = {
        "base_content_hash": before.hash,
        "target_snapshot": before.to_dict(),
        "diff": unified_diff(before.content, after,
                             before_label=f"{target_kind}:{target_id}",
                             after_label="proposed"),
        "impact": _describe_impact(target_kind, target_id),
    }
    if isinstance(scope, dict):
        for key, value in scope.items():
            if key == "patch":
                # patch 是 validate_patch 的输入，不是产物；已被上面消费掉
                continue
            if key in SERVER_COMPUTED_SCOPE_KEYS:
                # 服务端独占键：**显式拒绝**，不静默丢弃。
                #
                # 这四个键是审批人判断「该不该批准」的唯一依据，也是 apply 时
                # 漂移检测的判据。允许请求体覆盖它们 = 把「 diff 说改了一个字，
                # 实际整段替换」和「关掉漂移检测、静默覆盖别人手改的内容」
                # 两条攻击路径敞开给任意调用方。
                #
                # 为什么不静默丢弃：静默丢弃会让调用方以为自己的值生效了 ——
                # 传了空 base_content_hash 以为关闭了检测，实际检测到与否全凭
                # 服务端当次的计算结果。这类「自以为的安全感」比直接报错危险
                # 得多：它会让人放心地依赖一个根本不存在的保证。fail loud 才是
                # 把契约讲清楚的做法。
                raise PatchRejected(
                    f"scope.{key} 是服务端计算的结果，禁止由请求体指定；"
                    f"服务端独占键：{sorted(SERVER_COMPUTED_SCOPE_KEYS)}"
                )
            scope_payload[key] = value
    scope_payload["patch"] = patch

    proposal = EditProposal(
        run_id=run_id,
        project_id=project_id,
        type=proposal_type,
        target_kind=target_kind,
        target_table=_legacy_target_table(target_kind),
        target_id=str(target_id),
        patch_json=patch,
        scope_json=scope_payload,
        before_text=before.content if len(before.content) <= MAX_SNAPSHOT_LEN else "",
        after_text=after,
        reason=reason or "",
        evidence_json=list(evidence or []),
        risk_level=validate_risk_level(risk_level, default=_default_risk(proposal_type)),
        status="pending",
        version_id=None,
        created_by=created_by,
        created_at=_now_utc(),
        approved_by=None,
        approved_at=None,
        applied_at=None,
    )
    db.add(proposal)
    db.flush()
    return proposal


def _legacy_target_table(target_kind: str) -> str:
    """`target_kind` → 旧 `target_table` 字段的镜像值（NOT NULL 兼容用）。"""
    return {
        "generation_text": "generations",
        "project_plot_bible": "projects",
        "prompt_override": "prompt_overrides",
        "novel_chunk_text": "novel_chunks",
    }[target_kind]


def _default_risk(proposal_type: str) -> str:
    """默认风险等级：改权威层与正文为 high/medium，纯提示词附加块为 low。

    理由：`fact_resolution` 直接改剧情圣经（后续所有段落的约束来源），
    `text_edit` 改已生成正文（用户可能已基于它做了后续决策），
    两者出错的影响面都超出「再加一句话」；
    `corpus_text_edit` 改参考语料分片正文，会改变后续检索召回与文风拟合的
    输入 —— 面比提示词大，故取 medium（不动剧情走向，可回滚）；
    `prompt_edit` 只是追加一段提示块，最坏结果是文风漂移，可一键回滚。
    """
    return {
        "fact_resolution": "high",
        "text_edit": "medium",
        "corpus_text_edit": "medium",
        "prompt_edit": "low",
    }[proposal_type]


def _describe_impact(target_kind: str, target_id: str) -> str:
    """人可读的影响范围（一句话，进scope_json.impact）。"""
    return {
        "generation_text": f"仅改写第 {target_id} 段的正文（generations.text），"
                           f"不影响其它段、summary 与剧情圣经",
        "project_plot_bible": "改写剧情圣经（projects.plot_bible）；"
                              "后续生成的角色锁定 / 伏笔约束会随之变化",
        "prompt_override": f"改写提示词运行时覆写键 {target_id!r}；"
                           f"只影响后续生成的 system/user 附加段，代码默认提示不变",
        "novel_chunk_text": f"仅改写参考语料分片 novel_chunks.id={target_id} 的正文；"
                            f"该分片旧向量失效（置空，检索退化为 BM25，补跑 embedding 后恢复）；"
                            f"不影响生成正文与其它分片",
    }[target_kind]


# ====================================================================
# Version 快照与 apply / restore
# ====================================================================


def insert_version_row(
    db: Any,
    *,
    proposal_id: int,
    project_id: int,
    kind: str,
    snapshot: dict[str, Any],
    content_hash_value: str,
    created_by: str | None,
    source_proposal_id: int | None = None,
    is_restore: bool = False,
) -> Any:
    """写一条 Version 快照行并 `db.flush()`（**不 commit**）。

    独立成函数有两个理由：
    1. apply / restore 共用同一份快照口径，不会出现两处各写一遍渐渐跑偏；
    2. 测试可以 monkeypatch 本函数让它抛错，从而**真实**验证
       「业务表写入后失败 → 整个事务回滚，Version 与业务表都不留痕迹」，
       而不是靠 mock 假装失败。
    """
    from app.models import Version

    version = Version(
        proposal_id=proposal_id,
        project_id=project_id,
        kind=kind,
        snapshot_json=snapshot,
        content_hash=content_hash_value,
        source_proposal_id=source_proposal_id if source_proposal_id is not None else proposal_id,
        created_by=created_by,
        created_at=_now_utc(),
        is_restore=is_restore,
    )
    db.add(version)
    db.flush()
    return version


def _version_kind_for(target_kind: str) -> str:
    return {
        "generation_text": "text",
        "project_plot_bible": "bible",
        "prompt_override": "prompt",
        "novel_chunk_text": "corpus_text",
    }[target_kind]


def _build_snapshot(
    *,
    target_kind: str,
    target_id: str,
    proposal_type: str,
    before: TargetState,
    after_content: str,
    reason: str | None,
    evidence: list[dict[str, Any]] | None,
    source_proposal_id: int | None,
) -> dict[str, Any]:
    """组装 Version.snapshot_json（键序稳定 → 同样内容得到同样哈希）。"""
    return {
        "target_kind": target_kind,
        "target_id": target_id,
        "proposal_type": proposal_type,
        "before": before.content,
        "after": after_content,
        "before_hash": before.hash,
        "after_hash": content_hash(after_content),
        "reason": reason or "",
        "evidence": list(evidence or []),
        "source_proposal_id": source_proposal_id,
    }


def _expected_base_hash(proposal: Any) -> str:
    """读提案的漂移基线（`scope_json.base_content_hash`），归一成 str。

    None 与空串都归一成空串 —— 两者都意味着「没有基线」，由校验分支 fail loud 接住。
    """
    scope = proposal.scope_json if isinstance(proposal.scope_json, dict) else {}
    raw = scope.get("base_content_hash")
    return "" if raw is None else str(raw)


def _apply_one_no_commit(
    db: Any,
    *,
    proposal: Any,
    actor: str | None,
    version_writer: Callable[..., Any],
    prechecked: TargetState | None = None,
) -> dict[str, Any]:
    """应用单条提案的**核心**：漂移校验 + 写业务表 + 写 Version + 置 applied。

    **不** commit、**不** rollback —— 事务边界由调用方掌握。单条 apply 与
    受控批量 apply 共用本函数，保证「怎么写」只有一份实现、不会两处跑偏。

    失败语义：
    - 状态机非法 → `InvalidTransition`；
    - 缺基线 → `ProposalError`（fail loud，见下）；
    - 目标漂移 → 置 `stale` 并抛 `TargetDrifted`（**stale 落库由调用方负责**）；
    - after 与当前内容一致 → `PatchRejected`。

    `prechecked`：调用方已读到的目标状态（批量场景先做一遍只读预检时传入），
    避免同一次批量里对同一目标重复 SELECT。
    """
    validate_action(proposal.status, "apply")
    repair_scope = proposal.scope_json or {}
    if (repair_scope.get("independent_verification_required")
            and repair_write_allowed(repair_scope) is None):
        raise InvalidTransition(
            proposal.status, "apply",
            reason="这条定点修订还没通过独立验收，暂时不能应用；"
                   "请先完成验收，再回来应用。",
        )
    if prechecked is not None:
        current = prechecked
    else:
        current = read_target(
            db, int(proposal.project_id), str(proposal.target_kind),
            str(proposal.target_id),
        )

    expected_hash = _expected_base_hash(proposal)
    # 缺基线 → fail loud，**不**当成「无需检测」跳过。
    #
    # 旧写法是 `if expected_hash and current.hash != expected_hash:` ——
    # falsy 的 expected_hash（空串 / None）会让整个漂移分支短路，等于把
    # 「目标漂移即拒绝」这条不变量的开关交给了请求体。base_content_hash
    # 由 build_proposal 无条件写入，它缺失只有一种解释：提案构造有 bug
    # （或被污染），此时正确的动作是拒绝应用并让人来查，而不是放行。
    if not expected_hash.strip():
        raise ProposalError(
            "这条提案缺少改动前的基线记录（漂移检测基线缺失）；"
            "拒绝应用——没有基线的改动可能覆盖别处的并发修改。"
        )
    if current.hash != expected_hash:
        proposal.status = "stale"
        raise TargetDrifted(expected_hash, current.hash)

    project_id = int(proposal.project_id)
    target_kind = str(proposal.target_kind)
    target_id = str(proposal.target_id)
    after_content = _coerce_after_content(str(proposal.type), proposal.after_text)
    if content_hash(after_content) == current.hash:
        raise PatchRejected(
            "提案的 after 与目标当前内容一致（可能已被其它改动达成）——拒绝重复应用"
        )

    snapshot = _build_snapshot(
        target_kind=target_kind,
        target_id=target_id,
        proposal_type=str(proposal.type),
        before=current,
        after_content=after_content,
        reason=proposal.reason,
        evidence=proposal.evidence_json if isinstance(proposal.evidence_json, list) else [],
        source_proposal_id=proposal.id,
    )

    # 写业务表 → 写 Version → 改状态（事务由调用方收口 submit/commit）。
    write_target(db, project_id, target_kind, target_id, after_content)
    db.flush()
    version = version_writer(
        db,
        proposal_id=proposal.id,
        project_id=project_id,
        kind=_version_kind_for(target_kind),
        snapshot=snapshot,
        content_hash_value=snapshot["after_hash"],
        created_by=actor or proposal.approved_by,
        source_proposal_id=proposal.id,
        is_restore=False,
    )
    proposal.status = "applied"
    proposal.version_id = version.id
    proposal.applied_at = _now_utc()
    return {
        "proposal_id": proposal.id,
        "version_id": version.id,
        "kind": version.kind,
        "content_hash": version.content_hash,
        "target_kind": target_kind,
        "target_id": target_id,
        "status": proposal.status,
        "applied_at": proposal.applied_at.isoformat() if proposal.applied_at else None,
    }


def approve_proposal(
    db: Any, *, proposal: Any, actor: str | None = None
) -> dict[str, Any]:
    """`pending --approve--> approved`：只改状态，不写任何业务表。

    审批与落库刻意分成两步：审批是人的判断，落库是系统的动作。本函数
    只做前者，且与 `apply_proposal` 同样的失败纪律——抛错即回滚。
    """
    try:
        validate_action(proposal.status, "approve")
        # 历史 pending 行若夹带乱码，也不允许在批准阶段放行。
        ensure_encoding_clean(proposal.after_text, field="after_text")
        _coerce_after_content(str(proposal.type), proposal.after_text)
        proposal.status = "approved"
        proposal.approved_by = actor
        proposal.approved_at = _now_utc()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"status": proposal.status}


def reject_proposal(
    db: Any, *, proposal: Any, actor: str | None = None, note: str | None = None
) -> dict[str, Any]:
    """`pending --reject--> rejected`（终态）：永不写业务表。"""
    try:
        validate_action(proposal.status, "reject")
        proposal.status = "rejected"
        proposal.approved_by = actor
        proposal.approved_at = _now_utc()
        if note:
            proposal.reason = f"{proposal.reason or ''}\n[reject] {note}".strip()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"status": proposal.status}


def apply_proposal(
    db: Any,
    *,
    proposal: Any,
    actor: str | None = None,
    version_writer: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """应用一条 `approved` 提案：写业务表 + 写 Version + 置 applied，**同一事务**。

    步骤与每一步的失败处理：

    1. 状态机校验 `approved --apply--> applied`；不是 approved → 409。
    2. 重算目标哈希，与 `scope_json.base_content_hash` 比对；
       不一致 → 置 `stale`（**单独 commit 这一条状态变更**，
       因为「提案过期」这个事实本身必须留痕，不能随 apply 的失败一起回滚）
       → 抛 `TargetDrifted` → 409。
    3. 写业务表 → 写 Version → 置 `applied` / `version_id` / `applied_at`。
       任一步抛错 → `db.rollback()` → 异常原样冒泡 → 500/409，
       **业务表与 versions 表都不留痕迹**（无半版本）。

    幂等：已 `applied` 的提案再 apply 会被状态机拒（409），不会重复写 Version。

    `version_writer` 默认为 None → 运行期才解析成 `insert_version_row`
    （**刻意不用默认参数绑定**）：默认参数在函数定义时就固化了函数对象，
    测试 monkeypatch `insert_version_row` 将完全不起作用，回滚测试就会
    变成「测了个寂寞」。
    """
    writer = version_writer if version_writer is not None else insert_version_row
    try:
        result = _apply_one_no_commit(
            db, proposal=proposal, actor=actor, version_writer=writer
        )
        db.commit()
    except TargetDrifted:
        # 目标漂移：只把「提案过期」这一事实落库（业务表未被触碰），再冒泡。
        # 「过期」必须留痕 —— 它不能随 apply 失败一起回滚。
        try:
            db.commit()
        except Exception:
            db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    return result


def _preflight_selected(
    db: Any, proposals: list[Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """受控批量应用的**只读**预检：逐条判断能否应用。

    返回 `(stale, blocked)`：

    - `stale`：目标漂移（基线 ≠ 当前）；
    - `blocked`：状态不是 `approved` / 缺基线 / 目标行不存在。

    纯 SELECT，不写任何表 —— 「整批要么都成要么都不成」要求先把不能应用的原因
    全部找出来，再决定动不动手。
    """
    stale: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for p in proposals:
        pid = getattr(p, "id", None)
        if p.status != "approved":
            blocked.append({
                "proposal_id": pid, "status": p.status,
                "reason": "这条提案还没批准，不能应用",
            })
            continue
        expected = _expected_base_hash(p)
        if not expected.strip():
            blocked.append({
                "proposal_id": pid, "status": p.status,
                "reason": "这条提案缺少改动前的基线记录，无法判断目标是否已被改动",
            })
            continue
        try:
            current = read_target(
                db, int(p.project_id), str(p.target_kind), str(p.target_id)
            )
        except TargetMissing as exc:
            blocked.append({"proposal_id": pid, "status": p.status, "reason": str(exc)})
            continue
        if current.hash != expected:
            stale.append({
                "proposal_id": pid,
                "expected_hash": expected,
                "current_hash": current.hash,
                "reason": "这条提案要改的内容已经被改过了，请基于最新内容重新生成",
            })
    return stale, blocked


def apply_selected(
    db: Any,
    *,
    proposals: list[Any],
    actor: str | None = None,
    version_writer: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """受控批量应用：显式枚举的若干 `approved` 提案，**整批同成同败**。

    这是「一本 500 万字小说可能上千处修正、逐条点不现实」的解法，但能力被
    硬约束封死 —— 它**只**接受调用方已经加载好的一组提案对象（路由器负责
    「请求体显式枚举 id + 上限校验 + 拒绝通配符」），本函数：

    1. **阶段 1（只读预检）**：逐条查漂移与状态。只要有 stale / blocked →
       **一条业务表都不写**，只把 stale 标记落库（「过期」这一事实要留痕），
       返回带逐条原因的失败报告；
    2. **阶段 2（单事务写入）**：全部可应用时，在**一个事务**内逐条
       `_apply_one_no_commit`，最后一次性 commit。任一步抛错 → `db.rollback()`，
       整批回滚，**不留半批次**（也不留半版本）；
    3. 写入期若检出漂移（预检与写入之间的 TOCTOU）→ 同样整批回滚，重新标记
       stale 并报告。

    每条应用都写 Version（与单条 apply 同一条快照通道），故整批可逐条回滚。

    返回 `{ok, applied[], stale[], blocked[], reason}`；`ok=False` 表示整批未写入。
    """
    from app.models import EditProposal

    writer = version_writer if version_writer is not None else insert_version_row
    if not proposals:
        return {"ok": True, "applied": [], "stale": [], "blocked": [], "reason": ""}

    # —— 阶段 1：只读预检 ——
    stale, blocked = _preflight_selected(db, proposals)
    if stale or blocked:
        for item in stale:
            row = db.get(EditProposal, item["proposal_id"])
            if row is not None:
                row.status = "stale"
        db.commit()
        return {
            "ok": False,
            "applied": [],
            "stale": stale,
            "blocked": blocked,
            "reason": (
                f"{len(stale)} 条要改的内容已被改动、{len(blocked)} 条状态不符；"
                "整批未写入（请基于最新内容重新生成对应提案）"
            ),
        }

    # —— 阶段 2：单事务内逐条应用 ——
    applied: list[dict[str, Any]] = []
    try:
        for p in proposals:
            applied.append(_apply_one_no_commit(
                db, proposal=p, actor=actor, version_writer=writer
            ))
        db.commit()
    except TargetDrifted:
        # TOCTOU：预检与写入之间目标被改。整批回滚，重新标记 stale 并报告。
        db.rollback()
        cur_stale, cur_blocked = _preflight_selected(db, proposals)
        if not cur_stale:
            cur_stale = [
                {"proposal_id": getattr(p, "id", None),
                 "reason": "应用过程中目标又被改动了（预检之后）"}
                for p in proposals
            ]
        for item in cur_stale:
            row = db.get(EditProposal, item.get("proposal_id"))
            if row is not None:
                row.status = "stale"
        db.commit()
        return {
            "ok": False,
            "applied": [],
            "stale": cur_stale,
            "blocked": cur_blocked,
            "reason": "应用过程中目标又被改动了，整批已回滚（一条都没写入）",
        }
    except Exception:
        db.rollback()
        raise

    return {"ok": True, "applied": applied, "stale": [], "blocked": [], "reason": ""}


def restore_version(
    db: Any,
    *,
    version: Any,
    actor: str | None = None,
    version_writer: Callable[..., Any] | None = None,
    expected_hash: str | None = None,
) -> dict[str, Any]:
    """从 Version 快照恢复目标内容；**恢复本身也生成一条新 Version**。

    语义（三条，缺一不可）：

    - **历史不丢**：不 UPDATE / DELETE 任何既有 Version 行，也不删提案。
      `v0 → v1 → v2 → restore(v1)` 得到 4 条 Version 记录。
    - **回滚是新版本**：`restore` 产出的 Version 记录的是「恢复前」的内容作为
      `before`、「被恢复的内容」作为 `after`，因此再回滚一次能原路返回。
    - **同事务**：写业务表 + 写新 Version + 置提案 `rolled_back` 一起提交；
      中途失败 → 整体回滚，目标内容保持恢复前的状态。

    提案状态：只有 `applied` / `approved` / `rolled_back` 的提案能被置
    `rolled_back`（它们确实落地过）。`pending` / `rejected` / `stale` 的提案
    没有生效过，restore 它们的版本没有意义 → 409。

    `expected_hash`：调用方预览「恢复会改成什么」时读到的当前内容基线。
    restore 会覆盖当前内容，因此携带基线时先在**同一条写路径**上核对 ——
    预览之后若有人并发改过目标，这里拒绝（`TargetDrifted` → 409），
    而不是把那些修改一并覆盖掉。不传 = 调用方没有预览过，不做漂移判定。
    """
    from app.models import EditProposal

    writer = version_writer if version_writer is not None else insert_version_row
    snapshot = version.snapshot_json if isinstance(version.snapshot_json, dict) else {}
    target_kind = str(snapshot.get("target_kind") or "")
    target_id = str(snapshot.get("target_id") or "")
    after_content = canonical_text(snapshot.get("after"))
    if not target_kind or not target_id:
        raise ProposalError(
            "这个历史版本的快照缺少目标信息，无法恢复"
        )

    source_proposal_id = (
        version.source_proposal_id if version.source_proposal_id is not None
        else version.proposal_id
    )
    source_proposal = (
        db.get(EditProposal, source_proposal_id) if source_proposal_id else None
    )
    if source_proposal is not None:
        if source_proposal.status not in {"applied", "approved", "rolled_back"}:
            raise InvalidTransition(source_proposal.status, "restore")

    project_id = int(version.project_id or (
        source_proposal.project_id if source_proposal is not None else 0
    ))
    current = read_target(db, project_id, target_kind, target_id)
    # 恢复会覆盖当前内容。调用方若提供了影响预览时的基线，必须先在
    # 同一写路径上核对，避免把预览之后发生的并发修改一并覆盖。
    if expected_hash is not None and current.hash != expected_hash:
        raise TargetDrifted(expected_hash, current.hash)

    restore_snapshot = _build_snapshot(
        target_kind=target_kind,
        target_id=target_id,
        proposal_type=str(
            (snapshot.get("proposal_type") or "")
            or (source_proposal.type if source_proposal is not None else "")
        ),
        before=current,
        after_content=after_content,
        reason=f"restore from Version.id={version.id}",
        evidence=[],
        source_proposal_id=source_proposal_id,
    )

    try:
        write_target(db, project_id, target_kind, target_id, after_content)
        db.flush()
        new_version = writer(
            db,
            proposal_id=source_proposal_id or version.proposal_id,
            project_id=project_id,
            kind=str(version.kind or _version_kind_for(target_kind)),
            snapshot=restore_snapshot,
            content_hash_value=restore_snapshot["after_hash"],
            created_by=actor,
            source_proposal_id=source_proposal_id,
            is_restore=True,
        )
        if source_proposal is not None:
            source_proposal.status = "rolled_back"
            source_proposal.version_id = new_version.id
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "restored_from_version_id": version.id,
        "version_id": new_version.id,
        "kind": new_version.kind,
        "content_hash": new_version.content_hash,
        "target_kind": target_kind,
        "target_id": target_id,
        "proposal_id": source_proposal_id,
        "proposal_status": source_proposal.status if source_proposal else None,
        "is_restore": True,
    }


# ====================================================================
# 出参构造（proposal / version 的统一 dict 形状）
# ====================================================================


def proposal_to_dict(proposal: Any) -> dict[str, Any]:
    """提案的统一出参形状（含 diff 与目标基线指纹，便于前端直接渲染）。"""
    scope = proposal.scope_json if isinstance(proposal.scope_json, dict) else {}
    return {
        "id": proposal.id,
        "run_id": proposal.run_id,
        "project_id": proposal.project_id,
        "type": proposal.type,
        "target_kind": proposal.target_kind,
        "target_table": proposal.target_table,
        "target_id": proposal.target_id,
        "patch": proposal.patch_json,
        "status": proposal.status,
        "risk_level": proposal.risk_level,
        "reason": proposal.reason,
        "before_text": proposal.before_text,
        "after_text": proposal.after_text,
        "diff": scope.get("diff", ""),
        "impact": scope.get("impact", ""),
        "base_content_hash": scope.get("base_content_hash"),
        "evidence": proposal.evidence_json if isinstance(proposal.evidence_json, list) else [],
        "version_id": proposal.version_id,
        "created_by": proposal.created_by,
        "created_at": _iso(proposal.created_at),
        "approved_by": proposal.approved_by,
        "approved_at": _iso(proposal.approved_at),
        "applied_at": _iso(proposal.applied_at),
    }


def version_to_dict(version: Any) -> dict[str, Any]:
    """Version 的统一出参形状。"""
    snapshot = version.snapshot_json if isinstance(version.snapshot_json, dict) else {}
    return {
        "id": version.id,
        "project_id": version.project_id,
        "proposal_id": version.proposal_id,
        "source_proposal_id": version.source_proposal_id,
        "kind": version.kind,
        "content_hash": version.content_hash,
        "is_restore": bool(version.is_restore),
        "target_kind": snapshot.get("target_kind"),
        "target_id": snapshot.get("target_id"),
        "before_hash": snapshot.get("before_hash"),
        "after_hash": snapshot.get("after_hash"),
        "reason": snapshot.get("reason", ""),
        "created_by": version.created_by,
        "created_at": _iso(version.created_at),
    }


def version_diff(version: Any, other: Any) -> str:
    """两个 Version 之间的正文 diff（历史对比用；内容相同则空串）。"""
    a = version.snapshot_json if isinstance(version.snapshot_json, dict) else {}
    b = other.snapshot_json if isinstance(other.snapshot_json, dict) else {}
    return unified_diff(
        canonical_text(a.get("after")),
        canonical_text(b.get("after")),
        before_label=f"Version {version.id}",
        after_label=f"Version {other.id}",
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


# ====================================================================
# 自检：常量之间的相容性（import 时跑，O(1)，失败即 fail loud）
#
# 这几条断言的价值在于「改了一处忘了改另一处」时在import 阶段就炸，
# 而不是等到某个用户的提案莫名其妙走错分支才被发现。
# ====================================================================

assert set(TYPE_TO_TARGET_KIND) == set(PROPOSAL_TYPES), "type ↔ target_kind 必须一一对应"
assert set(TYPE_TO_TARGET_KIND.values()) == set(TARGET_KINDS)
assert set(PROPOSAL_STATUSES) == set(ALLOWED_TRANSITIONS), "状态集与转移表必须同步"
assert set(_default_risk(t) for t in PROPOSAL_TYPES) <= set(RISK_LEVELS)
assert {_version_kind_for(t) for t in TARGET_KINDS} <= set(VERSION_KINDS)
