# 增量架构设计：大纲引擎通用化（时间系退为上限验收）

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `ed50582`（upgrade2 已交付：`157b023` 实现 / `bc58cb0` QA / `ed50582` 修 2 P3） |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 当前门禁 | **6488 / 0 / 0 / 2**（本轮**只在最后统一跑一次**） |
| 需求来源 | 用户原话（见下）+ 主理人纠偏交办 |
| 文档性质 | 增量设计（不改已交付的 C1–C14 语义，只**扩通用层** + 补**上限验收**） |

## 用户原话（本次唯一需求来源）

> 「时间大纲不是真的专门为时间系做的大纲引擎，而是说时间系作为各个不同的线串联在一起，经常做到开头或者中间的事情和结尾的时间线能够顺理成章的联系在一起，所以这是代表着大纲引擎的上限，能用大纲引擎做出时间系大纲则证明大纲引擎已经可以做比较复杂的，烧脑洞的，科幻系的大纲了」

**正确的定位**：大纲引擎 = **通用复杂叙事结构引擎**（多线交织 / 开头·中间埋的与结尾连得上 / 伏笔-回收闭环 / 诡计与揭示 / 因果自洽 / 结局收束）。**时间系是这套引擎最难的压力测试用例**，不是专用模块。

---

## 0. 开工前必须知道的坑（已取证，带 `文件:行号`）

| # | 坑 | 证据 | 后果 | 处置 |
| --- | --- | --- | --- | --- |
| **Z1** | **`time_gate().checks` 必须恰好 14 项** | `tests/test_qa_upgrade2.py:88`（`assert len(result.checks) == 14`） | 把通用检查塞进 `time_gate` 的 `checks` → 红 | **通用层另起 `structure_gate()`**（新模块），输出到 `checks["structure"]`；`time_gate` 的 14 条一个不多一个不少（§3） |
| **Z2** | **`evaluate_gate(plan=None)` 的返回值不能多出任何键** | `tests/test_qa_upgrade2.py:309-318`（`assert "time" not in baseline.checks`；`baseline.status == 不传 plan 的 status`） | 让结构层在 `plan is None` 时也跑 → 红 | `checks["structure"]` 与 `checks["time"]` **同一个前提**：`plan is not None`（§3.2） |
| **Z3** | **`_TIME` 与 `_REVIEWERS["time_review"]` 这两个名字被既有测试直接引用** | `tests/test_story_plan_pipeline.py:672-674`（`startswith(pipeline._TIME)`、`call.args[0].startswith(pipeline._REVIEWERS["time_review"])`） | 重命名 prompt 常量/key → `AttributeError` / `KeyError` | prompt **内容**可改，**属性名与 key 名必须留**：`_STRUCTURE = """…"""` + `_TIME = _STRUCTURE`（别名）；`_REVIEWERS` 的 key 仍是 `"time_review"`（§4.1） |
| **Z4** | **不能新增 reviewer**：既有测试硬断言 `call_count == 6` | `tests/test_story_plan_pipeline.py:686`（`assert provider.chat.call_count == 6` = 4 审查 + 1 整合 + 1 章纲审读） | 加 `structure_review` → 7 → 红 | 通用审查**复写进 `time_review` 的 prompt**（一个 reviewer 同时覆盖通用 + 时间），`_REVIEWERS` 仍 4 个 key（§4.2） |
| **Z5** | **`time_gate` 的 skipped 条件不能改** | `tests/test_qa_upgrade2.py:330`（`old.checks["time"]["status"] == "skipped"`）、`tests/test_time_consistency.py:104-106` | 把 `time_events` 也当作「有时间结构」→ skipped 变 pass → 红 | `time_gate` 仍**只**认 `time_model`（§3.1）；「无 time_model 但有 `time_events`」由**通用层**接手 |
| **Z6** | **既有 3 个 fixture 会被新的通用层检查到**（`evaluate_gate(plan=...)` 已接） | `routers/outline_qa.py:212-221` 已传 `plan`；`tests/test_time_consistency.py:124`（`sample_plan` 去时间字段）、`tests/test_qa_upgrade2.py:315/330`（`valid_plan` / `OLD_PLAN`） | 通用层设计一有误报 → 直接打穿这 3 个用例 | §5.4 给出**三个 fixture 逐条核对表**，S1–S9 的每条都按「能让它们 pass」设计 |
| **Z7** | **`echo_points` 的知情边界字段大量为空** | `tests/test_blueprint_repair.py:755`、`tests/test_story_plan_pipeline.py:117-118`、`tests/test_story_fact_registry.py:17`（`echo_points` 只填 `chapter`+`escalation`） | 「`reader_knows`/`character_knows` 必须递增」这类检查**必然误报** | **明确不做**「知情边界单调」检查（§2.2 S10 标不做 + 理由） |
| **Z8** | **pipeline 的 `threads` 阶段产物是 `ThreadDraft`，不是 `Thread`** | `story_plan_pipeline.py:48-58`（`ThreadDraft`：`echo_points` 必填、**无** `echo`/`escalation`）；`:381-385` 由 `_phase` 推导 `echo`/`escalation` | 上限验收测试里把 THREADS artifact 写成 `Thread` 形状 → `extra="forbid"` 直接拒 | e2e 测试的 THREADS 字面量必须按 `ThreadDraft` 写（§5.2 给了字面量） |
| **Z9** | **`writing_gate` 调 `evaluate_gate` 不传 `plan`** | `generation/writing_gate.py:71-74`（只传 `outline/timeline/characters` + `require_start_at_one=False`） | 写作门禁**看不到**结构层（不是回归，但要知道） | 本轮**不改** `writing_gate`（§8-U2）；结构层只在 outline-qa 的 gate 路径生效 |
| **Z10** | **`_phase` 里不能加 `structure_gate` 强校验** | `tests/test_story_plan_pipeline.py:691-703`（`artifacts["time"]={"findings": []}` → 重跑 `time` 阶段 → side_effect 第 0 条是 `TIME_STRUCTURE`，其 `fair_clues` 在 PLAN 的 timeline 里找不到） | 在 `_phase("time")` 的 parse 里跑结构层 → 抛 `PlanningError` → 该用例红 | `_phase` 的校验**保持原样**（只有 `validate_limits`）；结构判定归 gate（§4.3） |

---

## 1. 边界定义：通用层 vs 时间层

### 1.1 一句话

> **`time_events` 的通用语义 = 叙事因果事件节点**（`id` / `chapter` / `kind` / `cause` / `effect` 是通用字段）；`layer` / `pass_no` / `time_label` / `anchored` / `failed_attempt` 是**时间题材专用**语义，在非时间题材下退化为占位。
> **`trick_points` / `threads` / `timeline` 本来就是通用结构**，它们的检查不该等到有 `time_model` 才跑。

### 1.2 为什么不新增 `narrative_events` 字段（**关键取舍**）

| 方案 | 结论 | 理由 |
| --- | --- | --- |
| 新增 `Plan.narrative_events` + 新的 `NarrativeEvent` 模型 | ❌ | ① 两套几乎相同的因果图（`time_events` / `narrative_events`）→ 谁权威？模型要产两个列表、prompt 更长、更容易超限；② S1/S3 的判定式要写两遍（或加一层 adapter）；③ `validate_limits` 要加倍（`too_many_narrative_events` 等新 code）；④ `_TIME_KEYS` 白名单、`PATCH_SECTIONS`、`Plan` 的字段数都要动 —— 全是回归面 |
| 把 `TimeEvent` 改名为 `StoryEvent`、`time_events` 改名 | ❌ | 字段名变更 → `tests/test_time_consistency.py`（302 行）+ `tests/test_qa_upgrade2.py`（654 行）里 `time_events` 字面量全改，C1–C14 的 paths 也变 |
| **复用 `time_events`（不新增字段），给 3 个时间专属字段补默认值** | ✅ | 零新字段、零新 code、`_TIME_KEYS` / `PATCH_SECTIONS` / `validate_limits` **一行不改**；非时间题材的节点只写 `{id, chapter, kind, cause, effect}` 五键即可（§2.1 的 schema 放宽） |

**结论**：**不新增字段**。只把 `TimeEvent` 的三个时间专属字段改成**有默认值**：

```python
# backend/app/generation/story_plan.py::TimeEvent（改 3 行）
class TimeEvent(StrictRequest):
    id: str = Field(pattern=r"^t\d{1,3}$")
    chapter: Chapter
    # ── 通用字段（非时间题材必填）──
    kind: Literal["plant", "echo", "resolve", "loop_enter", "loop_exit",
                  "anchor", "reveal"]
    cause: list[str] = Field(default_factory=list, max_length=TIME_EVENT_EDGES_MAX)
    effect: list[str] = Field(default_factory=list, max_length=TIME_EVENT_EDGES_MAX)
    # ── 时间题材专用：非时间题材可不写（靠默认值占位）──
    layer: int = Field(default=0, strict=True, ge=0, le=TIME_LAYER_MAX)      # 原必填
    pass_no: int = Field(default=1, strict=True, ge=1, le=LOOP_ROUNDS_MAX)   # 原必填
    time_label: str = Field(default="", max_length=600)                      # 原 Line（必填）
    anchored: bool = False
    failed_attempt: bool = False
```

**兼容性证明（四条）**
1. **老 Plan 反序列化**：默认值只是「不写也能过」→ 既有 JSON（都写了这些字段）解析结果**逐字节相同**（已核对：`tests/test_time_consistency.py:18-23`、`tests/test_qa_upgrade2.py:61-69`、`tests/test_story_plan_pipeline.py:631-636` 全部显式提供了三个字段，且**没有任何**测试断言它们必填）。
2. **`validate_limits`**：`layer`/`pass_no` 有默认 → 不写时 `pass_no=1 ≤ 12`、`layer=0` 合法 → 不新增违规。`loop_layers` 的 `depths` 连续性检查只认 `loop_layers`，不认 events 的 `layer`（`story_plan.py:259-261`）→ 非时间题材 `loop_layers=[]` 不受影响。
3. **C1–C14 判定式**：全部显式 `isinstance(...)` 后再用（`time_consistency.py:187,296,301`）→ 默认值不改变任何判定。
4. **`time_label` 从 `Line`（`min_length=1`）降为 `str = Field(default="", max_length=600)`**：max_length 仍守；只放开「允许空」——因为非时间题材下它只是「一句摘要」。**副作用（可接受，且方向安全）**：C8 用 `time_label == time_label` 判同构，若时间题材漏填 label 且相邻 kind 同名 → 会被判 `pass_identical`（原来会 schema 拒）。既有 fixture 都填了 → 零回归。

### 1.3 检查项的归属表（**唯一真相源**）

| 检查 | 层 | 触发前提 | code |
| --- | --- | --- | --- |
| S1 因果引用完整性 | 通用 | `time_events` 非空 且 **无** `time_model` | `dangling_ref` |
| S2 因果不倒流 | 通用 | 同 S1 | `causal_backflow` |
| S3 环必须被认领 | 通用 | 同 S1 | `orphan_loop` |
| S4 诡计公平线索 | 通用 | `trick_points` 非空 且 **无** `time_model` | `unfair_trick` |
| S5 信息差真实 | 通用 | 同 S4 | `no_deception` |
| S6 伏笔与诡计不矛盾 | 通用 | 同 S4 | `contradiction` |
| S7 伏笔全回收 | 通用 | `threads` 非空 且 **无** `time_model` | `unresolved_thread` |
| S8 末章有收束节点 | 通用 | `time_events` 非空 且 **无** `time_model` | `no_final_payoff` |
| **S9 首尾呼应 + 多线交织** | **通用（永远跑）** | `threads` 非空（**与 `time_model` 无关**） | `no_head_tail_echo` / `parallel_line_missing` |
| C1–C14 | **时间** | `time_model` 是 dict | 15 个既有 code（`time_consistency.CODES`） |

> **「无 `time_model`」为什么是前提**：S1/S3/S4/S5/S6/S7/S8 的判定式与 C1/C3/C9/C10/C11/C12/C14 的**完全同源**。若两层都算，`evaluate_gate` 会把同一条违规报两遍（`blocking` 里出现两条 `[unfair_trick] …`）。**规则：同一条判定只由一层负责** —— 有 `time_model` 归时间层，没有归通用层。
> **S9 例外**：C12 不含「首尾呼应」与「多线交织」，所以 S9 在**两种情形下都跑**（时间题材也查）。已核对 3 个既有 fixture 全 pass（§5.4）。

### 1.4 通用层的「跳过」语义（沿用 `None` vs `{}` 纪律）

`structure_gate` 的每个 check 值是 `{"ok": bool, "n": int}` **或** `{"skipped": "<reason>"}`。整体 `status`：

| 情形 | `status` |
| --- | --- |
| 有任何 violation | `"block"` |
| 无 violation 但**至少一条** check 真跑过 | `"pass"` |
| **所有** check 都 skipped（例如 plan 既无 threads 也无 tricks 也无 events） | `"skipped"` |

「没东西可查」≠「查过零问题」——与 `repetition.parse_quality` 的 `undetected` 纪律一致。

---

## 2. 通用结构层（**新文件** `backend/app/outline_qa/structure_consistency.py`）

### 2.1 模块骨架

```python
# backend/app/outline_qa/structure_consistency.py（新，~220 行）
"""大纲引擎的通用复杂结构判据（S1–S9）。纯函数、零 DB、零 LLM。

与 `time_consistency.py` 的分工：**这里只放「任何大纲都该成立」的结构条件**；
时间题材专属的（层连通、环闭合、carry/reset、pass 同构…）留给 `time_gate`。
两者共用同一批 code 名（`dangling_ref` 等），由 `gate.evaluate_gate` 保证
**同一条判定只被一层报告**（有 time_model 归时间层，没有归通用层）。

本模块不 import 任何持久层/模型客户端（与 time_consistency 同纪律）。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 稳定 code（与 time_consistency.CODES 的 6 个重叠是有意的——同一条违规）。
STRUCTURE_CODES = (
    "dangling_ref", "causal_backflow", "orphan_loop",
    "unfair_trick", "no_deception", "contradiction",
    "unresolved_thread", "no_final_payoff",
    "no_head_tail_echo", "parallel_line_missing",
)

#: 与 time_gate 同源、因此在有 `time_model` 时让位的 7 条。
_COVERED_BY_TIME = ("S1_reference", "S3_loop_claim", "S4_fair_clues",
                    "S5_deception", "S6_contradiction", "S7_threads_resolved",
                    "S8_final_payoff")


@dataclass(frozen=True)
class StructureViolation:
    code: str
    paths: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class StructureGateResult:
    status: str                       # "pass" | "block" | "skipped"
    violations: tuple[StructureViolation, ...] = ()
    checks: dict | None = None

    def to_dict(self) -> dict: ...


def structure_gate(plan: dict | None) -> StructureGateResult: ...
```

**辅助函数全部从 `time_consistency` 复用而不是复制**（`time_consistency` 是纯函数、无副作用，可以直接 import）：

```python
from app.outline_qa.time_consistency import (
    _events, _layers, _tricks, _last_chapter, _find_cycles, _common_run,
)
```

> 这也顺手把「同一算法两处实现会漂移」的风险消掉。**不动 `time_consistency.py` 的任何一行**（VE6 的「不 import db/llm」仍成立）。

### 2.2 九条判定式（可执行，逐条含误报分析）

设 `data = plan if isinstance(plan, dict) else {}`、`tricks` / `threads` / `events` / `volumes` / `timeline` 逐个用 `isinstance(x, list)` 兜底、`last = _last_chapter(data)`、`prev_end = volumes[-2]["end"] if len(volumes) >= 2 else 0`、`has_time = isinstance(data.get("time_model"), dict)`。

| # | 检查 | 判定式（直接编码） | code | 误报分析 |
| --- | --- | --- | --- | --- |
| **S1** | 因果引用完整性 | 若 `has_time or not events` → **skipped** (`"covered_by_time"` / `"无可查的因果节点"`)。否则：对每条 `e` 的 `cause ∪ effect`，`str(ref) not in ids` → 违规（`paths=(f"time_events[{i}].{key}",)`） | `dangling_ref` | 与 C1 **同式**。非时间题材的因果边只能引用本列表 id，否则是悬空引用（真问题） |
| **S2** | 因果不倒流 | 若 `has_time or not events` → skipped。否则对每条 `effect` 边 `e → target`：`target.chapter < e.chapter` → 违规 | `causal_backflow` | **只在无 `time_model` 时判**：时间题材「果在因之前」正是循环的语义（C2/C3 管那个）；普通叙事的因果边必须先因后果。**阈值极保守**：仅按章号比，不比较文本 |
| **S3** | 环必须被认领 | 若 `has_time or not events` → skipped。否则：`cycles = _find_cycles(events)`；**没有环不报错**（`no_loop` 是时间专属）；每个环：要么含 `kind=="reveal"` 的节点，要么被某个 `trick` 认领（`plant <= 环上最大章 <= reveal`；**不比较 layer**，非时间题材 layer 退化）→ 否则违规 | `orphan_loop` | 「有环没交代」就是逻辑洞；「没有环」对普通故事是常态 → 不报 |
| **S4** | 诡计公平线索 | 若 `has_time or not tricks` → skipped。否则每条 trick：`plant < reveal`（否则 1 条）；`len(fair_clues) < 2`（1 条）；`plant..reveal` 区间的 `timeline[].event` 拼串里找不到某条 clue（1 条） | `unfair_trick` | 与 C9 同式。要求线索**落在时间线对应区间**，是「公平可得」的可检查下界 |
| **S5** | 信息差真实存在 | 若 `has_time or not tricks` → skipped。否则 `believed` / `truth` 任一为空或相等 → 违规 | `no_deception` | 与 C10 同式。一个「诡计点」如果作者以为和真相一样，它就不是诡计 |
| **S6** | 伏笔与诡计不矛盾 | 若 `has_time or not tricks or not threads` → skipped。否则：`_common_run(thread.question, trick.truth, 8)` 且 `thread.answer` 含 `_NEGATIONS`（`不是/并非/没有`）→ 违规 | `contradiction` | 与 C11 同式；8 字公共子串 + 否定词=双闸，已知无误报 |
| **S7** | 伏笔全回收 | 若 `has_time or not threads` → skipped。否则：`resolve > last` 违规；`threads` 非空且**没有一条** `resolve > prev_end` → 违规（「至少一条落在末卷」） | `unresolved_thread` | 与 C12 同式 |
| **S8** | 末章有收束节点 | 若 `has_time` → skipped；若 `not events` → skipped（无法判定，不报错）。否则：不存在 `chapter == last and kind in ("reveal","resolve","loop_exit")` 的节点 → 违规 | `no_final_payoff` | 只要求「末章有收束证据」，不要求具体哪种；空 `time_events` 时跳过（不误杀） |
| **S9a** | 首尾呼应 | 若 `not threads` → skipped。否则：需**至少一条** thread 满足 `plant <= volumes[0]["end"]` 且 `resolve > prev_end` → 否则违规 | `no_head_tail_echo` | 这**就是**用户说的「开头/中间埋的与结尾顺理成章连上」。单卷本（`len(volumes)==1` → `prev_end==0`）时 `resolve > 0` 恒真 → 退化为「只需 plant 在首卷」，不会误报。**与 `time_model` 无关，永远跑** |
| **S9b** | 多线交织 | 仅在 `len(threads) >= 2` 时跑。否则 skipped。需 `len({t.plant}) >= 2` **且** `len({t.clue}) >= 2`（不共用同一埋设章、不共用同一线索）→ 否则违规 | `parallel_line_missing` | 两条线都挤在同一章埋、用同一线索 = 假多线。**`len(threads) < 2` 时完全不判**（不误杀单线故事） |

**S10（明确不做）**：「`echo_points` 的 `reader_knows` / `character_knows` 必须随章递增」——**已有 3 处 fixture 的 `echo_points` 只填 `chapter`+`escalation`**（Z7），该项必然误报；且 `Plan` 对这两个字段的默认值是空串，**空不一定是「没写」，可能是「作者选择留白」**。**不做**。（如果未来要加，必须先给 `ThreadEcho` 加一个显式的 `knowledge_tracked: bool` 标记。）

**`checks` 的键（9 个）**：`S1_reference` / `S2_causal_order` / `S3_loop_claim` / `S4_fair_clues` / `S5_deception` / `S6_contradiction` / `S7_threads_resolved` / `S8_final_payoff` / `S9_head_tail_and_lines`（S9a + S9b 合成一条，`n` 是两者违规之和）。

---

## 3. 时间层（`time_consistency.py` 保持 14 条不动）

### 3.1 入口条件**不改**（Z5）

`time_gate(plan)` 的第 159-160 行（`if not isinstance(data.get("time_model"), dict): return skipped`）**一字不改**。C1–C14 的 14 条判定式、`CODES`、`checks` 的 14 个键、`status` 的语义**全部不动**（`tests/test_qa_upgrade2.py:88` 的 `len(checks)==14` 守着）。

### 3.2 `gate.py` 的接入（**唯一改动点**）

```python
# backend/app/outline_qa/gate.py，把现有 :139-155 的时间块扩成两块
    structure_checks: dict | None = None
    time_checks: dict | None = None
    if plan is not None:
        # ── 通用结构层（任何 plan 都跑；与 time_model 无关）──
        from app.outline_qa import structure_consistency

        sres = structure_consistency.structure_gate(plan)
        structure_checks = {"status": sres.status, "checks": sres.checks or {}}
        if sres.status == "block":
            for item in sres.violations:
                blocking.append(f"[{item.code}] {item.message}")
            structure_checks["violations"] = [item.code for item in sres.violations]

        # ── 时间特化层（仍只认 time_model；plan 无 time_model 时 skipped）──
        from app.outline_qa import time_consistency

        result = time_consistency.time_gate(plan)
        time_checks = {"status": result.status, "checks": result.checks or {}}
        if result.status == "block":
            for item in result.violations:
                blocking.append(f"[{item.code}] {item.message}")
            time_checks["violations"] = [item.code for item in result.violations]
        elif result.status == "skipped":
            time_checks = {"status": "skipped"}
```

`checks` 字典的合并（`:176-184` 附近）：

```python
    if structure_checks is not None:
        checks["structure"] = structure_checks
    if time_checks is not None:
        checks["time"] = time_checks
```

**`plan is None` → 两个键都不出现** → `test_evaluate_gate_without_plan_is_unchanged` 的 `"time" not in baseline.checks` 成立，且 `baseline.status` 不变（Z2）。

**调用方零改动**：`routers/outline_qa.py:212` 已经在传 `plan`（`story_plan.active_row(db, pid).payload["plan"]`）→ 新的 `checks["structure"]` 自动出现在 `/api/projects/{pid}/outline/qa/gate` 的响应里。`writing_gate.py:71` 不传 `plan` → 不受影响（Z9）。

---

## 4. 引擎侧：prompt 通用化（让**非时间题材**也能产出复杂结构）

### 4.1 `_TIME` → `_STRUCTURE`（保名兼容，Z3）

`agents/story_plan_pipeline.py`：

```python
_STRUCTURE = """你是叙事结构 Agent。产出**因果事件网**与**诡计揭示点**——这两件是任何
复杂叙事（多线、烧脑、反转、科幻）都需要的，不只是时间题材。
输出 JSON：{"time_model": ..., "loop_layers": [...], "time_events": [...], "trick_points": [...]}。

【什么时候写时间结构】只有本作确实是时间题材（循环 / 回溯 / 多重时间线）时才填
time_model 与 loop_layers；否则把 time_model 写 null、loop_layers 写 []，
trick_points 照样要填（不是时间题材也能有叙述者身份、双视角、不可靠叙述这些诡计）。

【通用因果网 time_events（任何题材都填）】每个节点 {"id":"t1","chapter":N,"kind":"plant|echo|
resolve|reveal|anchor|loop_enter|loop_exit","cause":[前驱 id],"effect":[后继 id],
"time_label":"一句摘要"}。cause 只能引用本列表里的 id；effect 指向的节点章号不得早于自己
（时间题材的回溯由 time_model 表达，不靠因果边倒流）。
非时间题材不写 layer / pass_no（默认 0 / 1）。

【诡计揭示点 trick_points（任何题材都填）】kind 取 narrator_identity / dual_pov /
time_displacement / unreliable / double_loop。plant<reveal；fair_clues 2–6 条，
且每条线索的文本必须出现在 [plant, reveal] 章区间的 timeline 条目里；
reader_believed 与 truth 都非空且必须不同（读者被骗了什么 vs 真相是什么）。

上限表（硬约束，超限会整阶段失败重来，绝不自动截断）：…（保留原有那 4 行上限表原文）

【收束】末章至少有一个 kind=resolve 或 reveal 的因果节点，把开篇/中段埋的东西收掉。

硬约束（时间题材沿用）：所有 cause/effect 只能引用已有 id；layer 从 0 连续；
kind=fixed_loop 时至少有一个 failed_attempt=true 的企图把它 effect 指向末章 anchored 的 anchor 事件；
末章必须有 anchored 的 anchor 事件，以及至少一个 reveal 或 loop_exit 事件。"""

#: 旧名保留：`tests/test_story_plan_pipeline.py:672` 用 `pipeline._TIME` 断言。**不要删**。
_TIME = _STRUCTURE
```

`_phase` 的 `specs`（`:359`）改为 `"time": (_STRUCTURE, TimeStructure)`。

**零回归核对**：`test_story_plan_pipeline.py:670-676` 只断言 `startswith(pipeline._TIME)` 与 `args[0].startswith(_REVIEWERS["time_review"])` → 仍成立 ✓；`call_count == 6` 不变（没新增阶段）✓。

### 4.2 `_REVIEWERS["time_review"]` 扩为「结构 + 时间」双覆盖（Z4）

prompt 首段改为：「你是叙事结构与闭环审查 Agent。审查通用结构 S1–S9；**仅当 plan 有 time_model 时**再核对时间专属 C1–C14。」并在末尾追加 S1–S9 的清单（措辞照 §2.2 的判定式，用自然语言）。**`_REVIEWERS` 的 key 仍叫 `time_review`、数量仍 4 个**（`call_count == 6` 守住）。

`checkpoint` 的中文标签（`:1119`）改成 `"叙事结构与闭环 Agent 正在独立审查"`（只是文案，无测试断言）。

### 4.3 `Finding.area` 加 `"structure"`（只增不改）

```python
# story_plan_pipeline.py:78-79
area: Literal["causality", "character", "callback", "pacing",
              "knowledge", "time", "structure"]
```

pipeline prompt 里要求：通用结构项用 `area="structure"`，时间专属项用 `area="time"`。已核对**无任何测试断言这 6 个值**（`grep "causality"` 只命中 review fixture 的 `{"findings": []}`）→ 加值是安全的。

### 4.4 `_phase` 的校验**保持原样**（Z10）

`role == "time"` 的 `parse` 只调 `story.validate_limits`（`:368-378`），**不加** `structure_gate`。理由：现有 `test_non_time_time_artifact_is_discarded_and_the_stage_reruns` 的 `TIME_STRUCTURE` fixture 的 `fair_clues` 在它的 `PLAN.timeline` 里找不到 → 加了必红；且「pipeline 管产出、gate 管判定」的分工更清晰。

---

## 5. 上限验收（**本轮的核心交付**）

> 目标：证明「**引擎能产出**」，不只是「校验器能判」。两条都必须走 **`story_plan_pipeline.run()` → `story.Plan` → `validate_limits` → 通用/时间 gate → `evaluate_gate`** 的完整链路，且**不调真模型**。

### 5.1 测试文件与公共设施

`tests/test_structure_upper_bound.py`（新，~330 行）。顶部 import 别名（下文片段直接用）：

```python
from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan as sp
from app.outline_qa import structure_consistency as sc
from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import STATUS_BLOCK, evaluate_gate
```

**按 system prompt 前缀分发的 stub provider**（比 `side_effect` 位置列表稳，顺序无关）：

```python
class _StubProvider:
    """按 system prompt 前缀分发的桩 provider。顺序无关，可断言哪个阶段真的被调过。"""
    def __init__(self, by_prefix: list[tuple[str, dict]]): ...
    def chat(self, system, user, **kwargs) -> str:
        self.calls.append(system)
        for prefix, payload in self._by_prefix:
            if system.startswith(prefix):
                return json.dumps(payload, ensure_ascii=False)
        return json.dumps({"findings": []}, ensure_ascii=False)   # 各 reviewer 默认空 findings
```

分发映射（**前缀顺序从长到短**，避免 `_ARCHITECT` 与 `_STRUCTURE` 之类互相遮）：

| 前缀 | 返回 |
| --- | --- |
| `pipeline._ARCHITECT` | `{"overview":…, "volumes":…, "timeline":…}`（见 §5.2/§5.3） |
| `pipeline._CHARACTER` | `{"characters":[…]}` |
| `pipeline._RELATIONSHIPS` | `{"relationships":[]}` |
| `pipeline._THREADS` | `{"threads":[…]}`（**`ThreadDraft` 形状**，Z8） |
| `pipeline._STRUCTURE`（= `_TIME`） | 时间系 → 3 层结构；非时间系 → `{"time_model": null, "loop_layers": [], "time_events":[…], "trick_points":[…]}` |
| 其他（4 个 reviewer） | `{"findings": []}` |

同时 monkeypatch（照抄 `tests/test_story_plan_pipeline.py:611-690` 的既有手法）：

```python
monkeypatch.setattr(pipeline, "_expand_chapters", lambda *_: [f"第{i}章蓝图" for i in range(1, N + 1)])
monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
```

**断言（两条用例共用的一段收口函数）**：

```python
def _assert_plan_passes_every_gate(plan_raw: dict, *, chapters: int, with_time: bool):
    plan = story.Plan.model_validate(plan_raw)              # 1) Plan 反序列化
    assert sp.validate_limits(plan_raw) == []               # 2) 14 项上限
    sres = sc.structure_gate(plan_raw)                      # 3) 通用结构层
    assert sres.status == "pass", [(v.code, v.message) for v in sres.violations]
    assert set(sres.checks) == {
        "S1_reference", "S2_causal_order", "S3_loop_claim", "S4_fair_clues",
        "S5_deception", "S6_contradiction", "S7_threads_resolved",
        "S8_final_payoff", "S9_head_tail_and_lines"}
    tres = tc.time_gate(plan_raw)                           # 4) 时间层（有才跑）
    if with_time:
        assert tres.status == "pass", [(v.code, v.message) for v in tres.violations]
        assert len(tres.checks) == 14                       # Z1
    else:
        assert tres.status == "skipped" and tres.violations == ()
    # 5) 端到端：把 plan 交给 outline-qa 的 gate（plan 非 None → 两层都进 checks）
    #    ⚠️ 只断言**本层**的结论，不断言 g.status：outline-qa 的 gate 还会跑
    #    相邻章相似度 / 人物档案 / 标题重复等既有判据，那些与 plan 无关，
    #    被它们干扰会让这条验收变成假红（假绿同理）。
    g = evaluate_gate(
        [f"第{i}章《章{i}》：摘要" for i in range(1, chapters + 1)],
        plan_raw["timeline"], plan_raw["characters"], plan=plan_raw)
    assert "structure" in g.checks
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["structure"].get("violations", []) == []
    # 结构层 / 时间层没有往 blocking 里写任何一条
    for code in sc.STRUCTURE_CODES:
        assert not any(f"[{code}]" in item for item in g.blocking), (code, g.blocking)
    if with_time:
        assert g.checks["time"]["status"] == "pass"
        assert g.checks["time"].get("violations", []) == []
    else:
        assert g.checks["time"]["status"] == "skipped"
```

> `evaluate_gate` 的 `outline` 用 1..chapters 的连续章纲（满足 `sequential` + `require_start_at_one`），`timeline` / `characters` 直接取 plan 里的 —— 这样唯一的判定来源就是 `plan`。

### 5.2 用例 A：**时间系大纲**（上限验收）

**结构**：24 章 · 3 卷（1–8 / 9–16 / 17–24）· **3 层嵌套循环** · `fixed_loop` · 12 个因果节点 · 2 个诡计点（**非时间类型** `unreliable` / `dual_pov`）· 2 条伏笔（末卷回收）· `failed_attempt=True` 指向末章 anchor。

**下界清单（必须同时满足，逐条对应判据）**

| 判据 | 构造 |
| --- | --- |
| 3 层循环 | `loop_layers` 3 条，`depth` 0/1/2，`rounds` 3/4/5，`exit` 全是 `resolve`/`resolve`/`collapse`（**不用 `escape`** → C5） |
| `fixed_loop` + `failed_attempt` | `time_model.kind == "fixed_loop"`；`t12`（`failed_attempt=True`，`effect=["t10"]`，`chapter=24 ≤ 24`）指向 `t10`（`kind="anchor"`, `anchored=True`）→ C4 |
| 至少 1 个非时间诡计 | `k1.kind == "unreliable"`、`k2.kind == "dual_pov"` |
| 因果闭环 | `t1.cause = ["t11"]` → 形成 `t1→t2→…→t11→t1` 环；环内含 `t9`（`kind="reveal"`）→ C3 不 orphan |
| 末章收束 | 末章 24：`t11`（`loop_exit`）、`t10`（`anchored anchor`）→ C13 + C14 |
| 伏笔全回收 | 2 条 thread，`resolve = 24`（> `prev_end=16`） |
| 首尾呼应 / 多线 | `plant` 分别 1 与 9（≤ `volumes[0].end=8`）、`clue` 分别是 `旧船票` 与 `灰衣人`（不共用） |
| 上限 | `validate_limits == []` |

**逐字字面量（可直接抄）**

```python
_TIME_ARCH = {
    "overview": {"premise": "渡口回摆", "synopsis": "他在同一天来过三次。",
                 "ending": "他留下守渡口。"},
    "volumes": [
        {"title": "雨夜", "start": 1, "end": 8, "goal": "上船", "turn": "船开了"},
        {"title": "回摆", "start": 9, "end": 16, "goal": "回到更早", "turn": "旧船票出现"},
        {"title": "落定", "start": 17, "end": 24, "goal": "收束", "turn": "决定留下"},
    ],
    "timeline": [
        {"chapter": 1,  "time": "夜", "cause": "旧信", "event": "雨夜靠岸，抽屉里躺着旧船票", "tension": 2},
        {"chapter": 8,  "time": "夜", "cause": "查票", "event": "褪色印章从票背掉出来", "tension": 3},
        {"chapter": 9,  "time": "夜", "cause": "回摆", "event": "钟声从水下传来", "tension": 3},
        {"chapter": 16, "time": "夜", "cause": "追问", "event": "灰衣人始终站在渡口", "tension": 4},
        {"chapter": 17, "time": "夜", "cause": "再回", "event": "雨又落下来", "tension": 4},
        {"chapter": 24, "time": "晨", "cause": "收束", "event": "铜铃停在窗台，雨夜收束", "tension": 5},
    ],
}
_TIME_CHARS = {"characters": [{"name": "阿澄", "debut": 1, "desire": "回家",
                               "motive": "失约", "flaw": "回避", "change": "承担"}]}
_TIME_RELS = {"relationships": []}
_TIME_THREADS = {"threads": [                       # ThreadDraft 形状（Z8）
    {"question": "抽屉里的票是谁放的", "plant": 1, "clue": "旧船票",
     "echo_points": [{"chapter": 8, "escalation": "票背有褪色印章"},
                     {"chapter": 16, "escalation": "钟声证实了这点"}],
     "resolve": 24, "answer": "上一轮的他自己", "evidence": ["旧船票"]},
    {"question": "灰衣人是谁", "plant": 9, "clue": "灰衣人",
     "echo_points": [{"chapter": 16, "escalation": "他从不眨眼"}],
     "resolve": 24, "answer": "另一轮的阿澄", "evidence": ["灰衣人"]},
]}
_TIME_STRUCTURE = {
    "time_model": {
        "kind": "fixed_loop",
        "rules": [{"id": "r1", "kind": "carry", "text": "每轮只留知识与记忆，不留物件"}],
        "rewinds": [{"id": "w1", "name": "渡口回摆", "reach": "same_body_only",
                     "cost": "忘掉一个人的名字", "precondition": "手里握着旧船票"}],
    },
    "loop_layers": [
        {"depth": 0, "span_start": 1,  "span_end": 8,  "rounds": 3, "entry": "trigger",
         "exit": "resolve", "carry": "knowledge", "reset": ["item"], "exclusive": ["渡口只在雨夜出现"]},
        {"depth": 1, "span_start": 9,  "span_end": 16, "rounds": 4, "entry": "death",
         "exit": "resolve", "carry": "memory", "reset": ["scene"], "exclusive": []},
        {"depth": 2, "span_start": 17, "span_end": 24, "rounds": 5, "entry": "voluntary",
         "exit": "collapse", "carry": "none", "reset": ["memory", "item"], "exclusive": []},
    ],
    "time_events": [
        # 环：t1.cause=[t11] ⇒ t1→t2→…→t11→t1；环内含 t9(reveal) ⇒ P3 不 orphan
        {"id": "t1",  "chapter": 1,  "layer": 0, "pass_no": 1, "time_label": "雨夜·初",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t11"], "effect": ["t2"]},
        {"id": "t2",  "chapter": 4,  "layer": 0, "pass_no": 2, "time_label": "雨夜·再",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t1"],  "effect": ["t3"]},
        {"id": "t3",  "chapter": 8,  "layer": 0, "pass_no": 3, "time_label": "夜·入二重",
         "kind": "loop_enter", "anchored": False, "failed_attempt": False,
         "cause": ["t2"],  "effect": ["t4"]},
        {"id": "t4",  "chapter": 9,  "layer": 1, "pass_no": 1, "time_label": "回摆·初",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t3"],  "effect": ["t5"]},
        {"id": "t5",  "chapter": 12, "layer": 1, "pass_no": 2, "time_label": "回摆·再",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t4"],  "effect": ["t6"]},
        {"id": "t6",  "chapter": 16, "layer": 1, "pass_no": 3, "time_label": "夜·入三重",
         "kind": "loop_enter", "anchored": False, "failed_attempt": False,
         "cause": ["t5"],  "effect": ["t7"]},
        {"id": "t7",  "chapter": 17, "layer": 2, "pass_no": 1, "time_label": "落定前",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t6"],  "effect": ["t8"]},
        {"id": "t8",  "chapter": 20, "layer": 2, "pass_no": 2, "time_label": "落定·二",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t7"],  "effect": ["t9"]},
        {"id": "t9",  "chapter": 23, "layer": 2, "pass_no": 3, "time_label": "落定·三",
         "kind": "reveal",     "anchored": False, "failed_attempt": False,
         "cause": ["t8"],  "effect": ["t10"]},
        {"id": "t10", "chapter": 24, "layer": 2, "pass_no": 4, "time_label": "落定",
         "kind": "anchor",     "anchored": True,  "failed_attempt": False,
         "cause": ["t9"],  "effect": ["t11"]},
        {"id": "t11", "chapter": 24, "layer": 2, "pass_no": 5, "time_label": "收束",
         "kind": "loop_exit",  "anchored": False, "failed_attempt": False,
         "cause": ["t10"], "effect": ["t12"]},
        {"id": "t12", "chapter": 24, "layer": 2, "pass_no": 6, "time_label": "徒劳",
         "kind": "echo",       "anchored": False, "failed_attempt": True,
         "cause": ["t11"], "effect": ["t10"]},          # C4：failed_attempt 指向 t10
    ],
    "trick_points": [
        {"id": "k1", "kind": "unreliable", "plant": 1, "reveal": 8,
         "fair_clues": ["旧船票", "褪色印章"], "reader_believed": "船票是别人塞给他的",
         "truth": "船票是他上一轮自己放的", "layer": 0},
        {"id": "k2", "kind": "dual_pov", "plant": 9, "reveal": 16,
         "fair_clues": ["钟声", "灰衣人"], "reader_believed": "阿澄一直是一个人",
         "truth": "灰衣人是另一轮的阿澄", "layer": 1},
    ],
}
```

**断言**：`_assert_plan_passes_every_gate(result["plan"], chapters=24, with_time=True)` + `assert any(c.startswith(pipeline._STRUCTURE) for c in provider.calls)`（**证明 `time` 阶段真的跑了**，而不是从 artifacts 复用）+ `assert 24 == len(saved_time["loop_layers"])` 之类（按实际 saved 结构断言 3 层）。

### 5.3 用例 B：**非时间科幻复杂大纲**（**通用性验收**）

**结构**：18 章（1–6 / 7–12 / 13–18）· **无 `time_model`** · 6 个通用因果节点 · 2 个诡计点（`narrator_identity` / `unreliable`）· 2 条伏笔（末卷回收、首尾呼应）。

| 判据 | 构造 |
| --- | --- |
| 无时间模型 | `"time_model": null`，`"loop_layers": []` → `time_gate` 必须 `skipped`（Z5） |
| 通用因果网（不写 layer/pass_no） | 6 节点 `t1..t6`，只写 `id/chapter/kind/cause/effect/time_label`（**验证 §1.2 的 schema 放宽真的可用**）→ S1/S2/S8 跑 |
| 因果不倒流 | 章号 1→4→9→13→16→18 单调递增 → S2 pass |
| 无环 | 无回边 → S3 不报（`no_loop` 是时间专属） |
| 2 个非时间诡计 | `k1.kind="narrator_identity"`（plant 1 / reveal 9）、`k2.kind="unreliable"`（plant 7 / reveal 16）→ S4/S5/S6 跑 |
| 末章收束 | `t6`（`chapter=18`, `kind="resolve"`）→ S8 pass；`time_gate` skipped 所以 C13/C14 不跑 |
| 伏笔全回收 + 首尾呼应 + 多线 | 2 条 thread：`plant` 1 / 7，`resolve` 18（> `prev_end=12`），`clue` 分别是 `左手的疤` / `药瓶` |
| 上限 | `validate_limits == []` |

**逐字字面量（可直接抄）**

```python
_SCI_ARCH = {
    "overview": {"premise": "两个人写一本日记", "synopsis": "叙述者到底是谁。",
                 "ending": "他承认自己是弟弟。"},
    "volumes": [
        {"title": "码头", "start": 1,  "end": 6,  "goal": "等人", "turn": "船没来"},
        {"title": "缺页", "start": 7,  "end": 12, "goal": "查日记", "turn": "整章被撕"},
        {"title": "对不上", "start": 13, "end": 18, "goal": "对时间", "turn": "他承认了"},
    ],
    "timeline": [
        {"chapter": 1,  "time": "晨", "cause": "约", "event": "哥哥在码头等他，左手的疤很显眼", "tension": 2},
        {"chapter": 9,  "time": "午", "cause": "翻", "event": "日记本缺页了，缺的正是那一天", "tension": 3},
        {"chapter": 16, "time": "夜", "cause": "问", "event": "药瓶和医生的话对不上", "tension": 4},
        {"chapter": 18, "time": "晨", "cause": "认",
         "event": "他终于承认自己是谁，走出舱门", "tension": 5},
    ],
}
_SCI_THREADS = {"threads": [
    {"question": "左手的疤是谁的", "plant": 1, "clue": "左手的疤",
     "echo_points": [{"chapter": 9, "escalation": "缺页的日记"}],
     "resolve": 18, "answer": "弟弟一直在写日记", "evidence": ["左手的疤"]},
    {"question": "那天他到底在不在", "plant": 7, "clue": "药瓶",
     "echo_points": [{"chapter": 16, "escalation": "医生的话"}],
     "resolve": 18, "answer": "那天他在昏迷", "evidence": ["药瓶"]},
]}
_SCI_STRUCTURE = {
    "time_model": None,
    "loop_layers": [],
    "time_events": [
        {"id": "t1", "chapter": 1,  "kind": "plant",   "time_label": "码头等待",
         "cause": [],    "effect": ["t2"]},
        {"id": "t2", "chapter": 4,  "kind": "echo",    "time_label": "第二次等",
         "cause": ["t1"],"effect": ["t3"]},
        {"id": "t3", "chapter": 9,  "kind": "reveal",  "time_label": "日记缺页",
         "cause": ["t2"],"effect": ["t4"]},
        {"id": "t4", "chapter": 13, "kind": "echo",    "time_label": "对时间",
         "cause": ["t3"],"effect": ["t5"]},
        {"id": "t5", "chapter": 16, "kind": "echo",    "time_label": "药瓶",
         "cause": ["t4"],"effect": ["t6"]},
        {"id": "t6", "chapter": 18, "kind": "resolve", "time_label": "承认身份",
         "cause": ["t5"],"effect": []},
    ],
    "trick_points": [
        {"id": "k1", "kind": "narrator_identity", "plant": 1, "reveal": 9,
         "fair_clues": ["左手的疤", "日记本缺页"],
         "reader_believed": "叙述者是哥哥", "truth": "叙述者是弟弟", "layer": 0},
        {"id": "k2", "kind": "unreliable", "plant": 7, "reveal": 16,
         "fair_clues": ["药瓶", "医生的话"],
         "reader_believed": "他记得那天发生过", "truth": "那天他在昏迷", "layer": 0},
    ],
}
```

**断言**：`_assert_plan_passes_every_gate(result["plan"], chapters=18, with_time=False)` + **关键一条** `assert g.checks["structure"]["status"] == "pass"`（**没被 skipped** → 证明通用层真的在跑）+ `assert g.checks["time"]["status"] == "skipped"`。

### 5.4 三个既有 fixture 的逐条核对表（Z6，**必须全 pass，否则门禁红**）

| fixture | 位置 | S1 | S2 | S3 | S4 | S5 | S6 | S7 | S8 | S9a | S9b |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `sample_plan()` **去掉时间四字段** | `tests/test_time_consistency.py:124` | skip(无 events) | skip | skip | skip(无 tricks) | skip | skip | ✅ resolve 18≤18；18>12 | skip | ✅ plant 1≤6 且 18>12 | ✅ plants{1,12} / clues{旧船票,码头钟} |
| `valid_plan()` | `tests/test_qa_upgrade2.py:315` | **skip（有 time_model）** | skip | skip | skip | skip | skip | skip | skip | ✅ plant 1≤3 且 6>3 | skip(len=1) |
| `OLD_PLAN` | `tests/test_qa_upgrade2.py:330` | skip(无 events) | skip | skip | skip | skip | skip | ✅ resolve 6≤6；6>3 | skip | ✅ plant 1≤3 且 6>3 | skip(len=1) |
| `valid_plan()` **破坏版**（`effect=["t999"]`） | `tests/test_qa_upgrade2.py:325` | skip | skip | skip | skip | skip | skip | skip | skip | ✅ | skip |

→ 四个场景**全部 pass**，其中 `valid_plan` 因为带 `time_model`，通用层 7 条让位 → `structure.status == "pass"`（S9 跑过，非全 skip）✓。
`OLD_PLAN` 的 `not any("dangling_ref" in item for item in old.blocking)` 仍成立（S1 skip）✓。

---

## 6. 任务列表（`T7.1`…`T7.6`，**只在 T7.6 跑一次全量门禁**）

| 任务 | 需求 | 关键文件 | 依赖 | 验收（可执行） | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T7.1 `TimeEvent` 通用化（字段默认值）** | §1.2 | `generation/story_plan.py`（`TimeEvent` 3 个字段改默认值 + 模块 docstring 写明「`time_events` 的通用语义 = 因果事件节点」；`TIME_EVENTS_MAX` 注释补一句） | — | ① `TimeEvent.model_validate({"id":"t1","chapter":3,"kind":"plant"})` 通过且 `layer==0, pass_no==1, time_label==""`；② 既有 5 处 fixture（`tests/test_time_consistency.py`、`tests/test_qa_upgrade2.py`、`tests/test_story_plan_pipeline.py`）× `Plan.model_validate` 仍通过；③ `validate_limits` 无新增违规；④ `test_time_consistency.py` 全绿 | +12 / +8 |
| **T7.2 通用结构层模块** | §2 | `outline_qa/structure_consistency.py`（**新**，S1–S9）、`tests/test_structure_consistency.py`（**新**） | T7.1（可用 dict 直测，也可并行） | ① S1–S9 **每条 正例 + 反例**（≥18 个 case）；② `STRUCTURE_CODES` 稳定且与 `time_consistency.CODES` 重叠项一致；③ 有 `time_model` 时 S1/S3–S8 标 `{"skipped":"covered_by_time"}` 且 `violations==()`；④ 无 `time_model` 但无 threads/tricks/events → `status=="skipped"`；⑤ 源码级：模块**不 import** `sqlalchemy` / `llm` / `provider` | +230 / +210 |
| **T7.3 `gate.py` 接入通用层** | §3.2 | `outline_qa/gate.py`（`evaluate_gate` 里 `plan is not None` 分支扩成两块 + `checks["structure"]`；**`plan is None` 一个键都不多**） | T7.2 | ① `test_qa_upgrade2.py:309`（`"time" not in baseline.checks`）仍绿；② `checks["structure"]["status"]` 在 `plan=valid_plan()` 时为 `pass`、`plan=OLD_PLAN` 时为 `pass`；③ 破坏版 `valid_plan` 仍 `STATUS_BLOCK` 且 `blocking` 含 `dangling_ref` 一次（**不重复**，因 time 层已接管）；④ 三个既有 fixture 核对表（§5.4）全 pass | +40 / +25 |
| **T7.4 prompt 通用化** | §4 | `agents/story_plan_pipeline.py`（`_STRUCTURE` 新 prompt + `_TIME = _STRUCTURE` 别名 + `specs["time"]` 指向 `_STRUCTURE` + `_REVIEWERS["time_review"]` prompt 扩成 S1–S9 + C1–C14 双覆盖 + `Finding.area` 加 `"structure"` + checkpoint 标签改文案） | —（与 T7.2/T7.3 并行） | ① `tests/test_story_plan_pipeline.py` **全绿且一行未改**（`:672-676` 的 `_TIME` / `_REVIEWERS["time_review"]` 断言、`:686` 的 `call_count==6`）；② 源码级：`hasattr(pipeline, "_TIME")` 且 `pipeline._TIME is pipeline._STRUCTURE`；③ `len(pipeline._REVIEWERS) == 4`；④ 新 prompt 文本含 `"narrator_identity"`/`"dual_pov"`/`"unreliable"` 与 `"time_model 写 null"` 字样（证明非时间题材被显式引导） | +70 / +40 |
| **T7.5 上限验收（两条 e2e）** | §5 | `tests/test_structure_upper_bound.py`（**新**：`_StubProvider` + 时间系 3 层循环 + 非时间科幻复杂） | T7.1, T7.3, T7.4 | ① 用例 A（24 章 / 3 层 / `fixed_loop` / `failed_attempt` / `unreliable`+`dual_pov` / 2 伏笔）过 `Plan` + `validate_limits` + `structure_gate` + `time_gate`（`len(checks)==14`）+ `evaluate_gate`，且 `provider.calls` 里**确有** `_STRUCTURE`；② 用例 B（18 章 / **无 time_model**）`structure_gate.status == "pass"`（**不是 skipped**）、`time_gate.status == "skipped"`、`evaluate_gate.checks["structure"]["status"] == "pass"`；③ 断言 **不调真模型**（stub）；④ 两条都断言 `saved`（artifacts）里 `loop_layers`/`time_events` 的真数据（证明是 pipeline 产出而非手写） | +330 / 0 |
| **T7.6 全量门禁 + 零 DDL** | — | — | T7.1–T7.5 | ① XML 读数 `tests=6488+ failures=0 errors=0 skipped=2`（注明 HEAD）；② `git diff --stat backend/app/models.py backend/app/db.py` **为空**；③ 不 push | — |

### 6.1 并行窗口与文件冲突

```mermaid
graph TD
    T71["T7.1 TimeEvent 默认值"] --> T72["T7.2 structure_consistency(S1-S9)"]
    T72 --> T73["T7.3 gate.py 接入"]
    T74["T7.4 prompt 通用化"] --> T75["T7.5 两条 e2e 上限验收"]
    T71 --> T75
    T73 --> T75
    T75 --> T76["T7.6 全量门禁"]
```

| 可并行 | 说明 |
| --- | --- |
| **T7.1 ∥ T7.4 ∥ T7.2** | 三个不同文件（`story_plan.py` / `story_plan_pipeline.py` / 新 `structure_consistency.py`），零重叠 |
| T7.3 等 T7.2（同文件依赖逻辑）、T7.5 等 T7.1+T7.3+T7.4 | |

**无同文件冲突**（`gate.py` 只有 T7.3 动；`story_plan.py` 只有 T7.1 动；`story_plan_pipeline.py` 只有 T7.4 动）。

### 6.2 三条硬风险

| 风险 | 落位 | 说明 |
| --- | --- | --- |
| **新通用层有误报 → 直接打穿 3 个既有用例** | T7.2 + T7.3 | `evaluate_gate(plan=...)` 已经在传 `plan`（`routers/outline_qa.py:212`），所以通用层一上线就会被 3 个 fixture 跑到。§5.4 的核对表是**必须逐行验**的：`sample_plan` 去时间字段、`valid_plan`、`OLD_PLAN` 都要 `pass`。**S9 是最容易误报的一条**（`volumes[0].end` / `prev_end` 的边界、单卷本 `prev_end==0`） |
| **`_TIME` / `time_review` / `call_count` 三处名字与计数被测试锁死** | T7.4 | 只在 prompt **文本**上改；属性名留、key 名留、reviewer 数量留。**不要「顺手」把 `time_review` 改名 `structure_review`**（Z3/Z4） |
| **「两层同源判定」重复报 → `blocking` 里出现两条同 code** | T7.2 + T7.3 | 靠 §1.3 的「同一条判定只由一层负责」：`has_time` 时通用层让位 7 条。若忘了让位，`broken` 版 `valid_plan` 的 `blocking` 会有两条 `dangling_ref`（`test_qa_upgrade2.py:325` 只断言 `any(...)` 不会红，但语义错、且 L3 会看到重复）→ T7.3 的验收专门断言「只出现一次」 |

---

## 7. 共享知识（增量，补齐 §7）

### 7.1 新模块 / 新 code

| 项 | 值 |
| --- | --- |
| 新模块 | `backend/app/outline_qa/structure_consistency.py` |
| 新 entry | `structure_gate(plan) -> StructureGateResult`（`status` ∈ `pass|block|skipped`） |
| 新 code（3 个） | `causal_backflow`、`no_final_payoff`、`no_head_tail_echo`、`parallel_line_missing`（4 个） |
| 复用 code（6 个） | `dangling_ref`、`orphan_loop`、`unfair_trick`、`no_deception`、`contradiction`、`unresolved_thread`（与 `time_consistency.CODES` **同名同义**，由 gate 保证只报一次） |
| `checks` 新键 | `checks["structure"] = {"status", "checks": {S1_reference … S9_head_tail_and_lines}, "violations"?: [code]}` |
| `checks["structure"].status` | `pass` / `block` / `skipped`（全 skip 时） |

### 7.2 prompt / 常量

| 项 | 值 |
| --- | --- |
| 新常量 | `pipeline._STRUCTURE`（通用结构 Agent prompt） |
| 保留别名 | `pipeline._TIME = _STRUCTURE`（**不得删**，测试引用） |
| `_REVIEWERS["time_review"]` | key 不变；prompt 扩为「S1–S9 + C1–C14 双覆盖」 |
| `Finding.area` | 7 值：`causality / character / callback / pacing / knowledge / time / structure` |
| `TimeEvent` 默认值 | `layer=0`、`pass_no=1`、`time_label=""` |

### 7.3 语义约定（**写进 `time_consistency.py` 与 `structure_consistency.py` 的 docstring**）

> `Plan.time_events` = **叙事因果事件节点**（通用）。`layer` / `pass_no` / `time_label` / `anchored` / `failed_attempt` 是时间题材专用语义，非时间题材不写（默认占位）。
> **同一条判定只由一层报告**：`time_model` 在 → 时间层（C1/C3/C9/C10/C11/C12/C14）；不在 → 通用层（S1/S3/S4/S5/S6/S7/S8）。S9（首尾呼应 / 多线）两层都会跑。

### 7.4 测试纪律（沿用）

- 纯函数模块**不 import** 持久层 / 模型客户端（VE6 同纪律，T7.2 也要有源码级断言）
- 既有测试「一行未改」是硬指标（T7.3/T7.4 各有一条）
- `None` vs `{}` 纪律：全 skip → `status="skipped"`，不能伪装成 `pass`
- 门禁只在 T7.6 跑一次；`PYTEST_DEBUG_TEMPROOT=<全新空目录>` + `--junitxml`，只从 XML 读 `tests/failures/errors/skipped`

---

## 8. 待明确事项（2 项，均给判断）

| # | 事项 | 我的判断 | 理由 | 需谁 |
| --- | --- | --- | --- | --- |
| **U1** | 非时间题材用 `time_events` 承载通用因果网，字段名有语义错位（`time_*` 用于科幻/悬疑大纲） | **接受，并把它写进 docstring 的「语义约定」**（§7.3）；不新增 `narrative_events` | 新增第二张图会带来「谁权威 / 判定式写两遍 / `validate_limits` 加倍 / `_TIME_KEYS` 与 `PATCH_SECTIONS` 要动」四个回归面（§1.2）；而字段名的错位是**纯文档成本**。若未来要改名为 `story_events`，那是一次独立的迁移（要同时改 302+654 行测试的 `time_events` 字面量），**不在本轮** | 记录即可 |
| **U2** | 通用结构层是否也要接进 `writing_gate`（写作门禁） | **不接**（保持 `writing_gate.py:71` 只传 outline / timeline / characters） | 写作门禁跑在**每一章落库前**，`plan=...` 需要再查一次 `story_active`（多一次 DB 读）+ 把整份 plan 交给 `structure_gate`（每次落库都算一遍 S1–S9）。它的语义是「写正文前的章纲体检」，不是「总纲结构审计」；主要入口已经是 `POST /outline/qa/gate`（已传 `plan`）。**若后续要接，代价是 1 行 + 1 次 DB 读** | 记录即可 |
| **U3**（补） | 「知情边界单调」（`echo_points` 的 `reader_knows`/`character_knows` 递增）要不要做 | **不做**（§2.2 已写理由） | 3 处既有 fixture 只填 `chapter`+`escalation` → 必误报；空串也可能是作者选择留白。要做必须先给 `ThreadEcho` 加 `knowledge_tracked: bool` 显式标记 | 记录即可 |

---

## 9. 交付前自检（12 条）

- [ ] `models.py` / `db.py` 零改动
- [ ] `time_consistency.py` **一行未改**；`len(time_gate().checks) == 14`（Z1）
- [ ] `evaluate_gate(plan=None)` 返回值**没有** `structure` / `time` 任何新键（Z2）
- [ ] `pipeline._TIME` 仍存在（= `_STRUCTURE`）；`_REVIEWERS` 仍 4 个 key、`call_count == 6`（Z3/Z4）
- [ ] 通用层在有 `time_model` 时让位 7 条；`blocking` 里**不出现同 code 两条**（§6.2）
- [ ] §5.4 的四个场景（`sample_plan` 去时间字段 / `valid_plan` / `OLD_PLAN` / 破坏版）全 pass
- [ ] 用例 A（时间系 3 层）过 `validate_limits` + `structure_gate` + `time_gate` + `evaluate_gate`，且 `provider.calls` 含 `_STRUCTURE`
- [ ] 用例 B（无 `time_model` 的科幻）`structure_gate.status == "pass"`（**不是 skipped**）+ `time_gate.status == "skipped"`
- [ ] `structure_consistency.py` 不 import db/llm（源码级断言）
- [ ] 非时间题材的因果节点只写 `{id, chapter, kind, cause, effect, time_label}` 就能过 schema（证明 §1.2 的放宽可用）
- [ ] 全 skip → `status == "skipped"`（不伪装成 pass）
- [ ] 只在 T7.6 跑一次全量门禁（XML 读数 6488+）；未 push
