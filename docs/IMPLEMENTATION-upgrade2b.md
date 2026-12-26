# 实现说明：大纲引擎通用化（时间系退为上限验收）—— T7.1–T7.6

| 项 | 值 |
| --- | --- |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `bd95fe8`（`docs/ARCH-upgrade2b.md`），父 `ed50582`（upgrade2 收口） |
| 规格 | `docs/ARCH-upgrade2b.md`（701 行，唯一实现规格） |
| 门禁口径 | 6488 → 见 §6（本轮只在 T7.6 跑一次） |
| 零 DDL | `git diff --stat backend/app/models.py backend/app/db.py` **为空** |

**本轮定位**：`time_events` 是**通用因果事件节点**（不是时间题材专用）；
大纲引擎 = 通用复杂叙事结构引擎，时间系只是它的**上限验收**。

---

## 1. 任务与落点

| 任务 | 落点 | 结果 |
| --- | --- | --- |
| **T7.1** `TimeEvent` 通用化 | `generation/story_plan.py`：`layer=0` / `pass_no=1` / `time_label=""` 三个时间专属字段加默认值（`time_label` 从 `Line` 降为 `str(default="", max_length=600)`）；模块 docstring 加「语义约定」节；`TIME_EVENTS_MAX` 注释补「通用因果网的上限」；`TimeEvent` 自身 docstring | ✅ |
| **T7.2** 通用结构层 S1–S9 | 新 `outline_qa/structure_consistency.py`（`STRUCTURE_CODES` / `COVERED_BY_TIME` / `CHECK_KEYS` / `StructureViolation` / `StructureGateResult` / `structure_gate(plan)`）；新 `tests/test_structure_consistency.py`（22 例） | ✅ |
| **T7.3** `gate.py` 接入通用层 | `evaluate_gate` 的 `plan is not None` 分支扩成两块：先 `structure_gate`（任何 plan 都跑）再 `time_gate`（只认 time_model）；`checks["structure"]` 与 `checks["time"]` **同一前提**；`plan is None` 一个键都不多 | ✅ |
| **T7.4** prompt 通用化 | `agents/story_plan_pipeline.py`：`_STRUCTURE` 新 prompt + `_TIME = _STRUCTURE` 别名 + `specs["time"]` 指向 `_STRUCTURE` + `_REVIEWERS["time_review"]` 扩为 S1–S9 + C1–C14 双覆盖（key 与 4 个 reviewer 数量都没变）+ `Finding.area` 加 `"structure"` + checkpoint 文案改「叙事结构…」 | ✅ |
| **T7.5** 上限验收两条 e2e | 新 `tests/test_structure_upper_bound.py`（`_StubProvider` 按 system prompt 前缀分发；用例 A 时间系 24 章 / 3 层 / 12 节点 / 2 非时间诡计 / 2 伏笔 → 全绿；用例 B 非时间科幻 18 章 → `structure_gate.status == "pass"`、`time_gate.status == "skipped"`） | ✅ |
| **T7.6** 全量门禁 + 零 DDL | 见 §6 | ✅ |

### 1.1 「同一条判定只由一层负责」

`structure_gate` 在 `has_time`（`time_model` 是 dict）时把 **S1/S2/S3/S4/S5/S6/S7/S8**
标 `{"skipped": "covered_by_time"}` 让位给时间层；**S9（首尾呼应 + 多线交织）
两种情形都跑**（C1–C14 里没有这一条）。→ `blocking` 不会出现同 code 两条。

其它边界（照 ARCH §1.3/§2.2）：
- `no_loop` 是**时间专属**：普通故事没有因果环是常态 → 通用层**不报**；
- **S2 因果不倒流只在无 `time_model` 时判**（时间题材的倒流是循环语义）；
- **S10 知情边界单调不做**（既有 fixture 的 `echo_points` 只填 chapter+escalation）；
- 全 skip → `status="skipped"`（不伪装 `pass`）；
- `checks` 恒有 **9 个键**（`CHECK_KEYS`），`S9_head_tail_and_lines` 是 S9a+S9b 之和。

### 1.2 复用而不是复制

`structure_consistency` 直接从 `time_consistency` import
`_events / _tricks / _last_chapter / _find_cycles / _common_run / _NEGATIONS`
—— 同一算法只有一份实现，不会两处漂移。
**`time_consistency.py` 一行未改**（`git diff --numstat` 为空；`len(time_gate().checks) == 14` 保持）。

---

## 2. 需要特别注意的既有约束（全部守住）

| 约束 | 验证 |
| --- | --- |
| `len(time_gate().checks) == 14`、`time_gate` 的 skipped 条件不改（Z1/Z5） | 既有用例全绿 |
| `evaluate_gate(plan=None)` **不多任何键**（Z2） | `test_qa_upgrade2.py` 的 `"time" not in baseline.checks` 仍绿 |
| `pipeline._TIME` 仍存在且 `is _STRUCTURE`；`_REVIEWERS` 仍 4 个 key；`call_count == 6`（Z3/Z4） | `tests/test_story_plan_pipeline.py` **一行未改**且全绿 |
| `_phase("time")` **不加** `structure_gate` 强校验（Z10） | 只保留 `validate_limits`；`test_non_time_time_artifact_is_discarded_and_the_stage_reruns` 绿 |
| 3 个既有 fixture（`sample_plan` 去时间字段 / `valid_plan` / `OLD_PLAN`）都要 pass（Z6） | `tests/test_time_consistency.py`、`tests/test_qa_upgrade2.py` 全绿 |
| 前端不动 | 未改 `frontend/` 任何文件 |

**既有测试零改动**：本轮没有修改任何一个既有测试文件（只新增 2 个测试文件）。

---

## 3. 两条上限验收（T7.5）到底证明了什么

`tests/test_structure_upper_bound.py` 的两条用例都走
`pipeline.run()` → `story.Plan` → `validate_limits` → `structure_gate` / `time_gate`
→ `evaluate_gate` 的完整链路，**不调真模型**（`_StubProvider` 按 system prompt 前缀分发，
并记录 `provider.calls`）：

- **用例 A（时间系，上限）**：24 章 / 3 卷 / 3 层嵌套 `fixed_loop` / 12 个因果节点（含环，
  环内有 `reveal`）/ 2 个**非时间**诡计（`unreliable` + `dual_pov`）/ `failed_attempt`
  指向末章 anchored anchor / 末章 `loop_exit` + `anchor` / 2 条伏笔 →
  `validate_limits == []`、`structure_gate == pass`、`time_gate == pass`（14 条）、
  `evaluate_gate.checks["structure"]["status"] == "pass"`、`checks["time"]["status"] == "pass"`；
  并断言 `artifacts["time"]` 里的 3 层 / 12 节点是 **pipeline 产出**（`provider.calls` 含 `_STRUCTURE`）。
- **用例 B（非时间科幻，通用性）**：18 章 / `time_model=None` / `loop_layers=[]` /
  6 个通用因果节点（只写 `id/chapter/kind/cause/effect/time_label`）/ 2 个诡计
  （`narrator_identity` + `unreliable`）/ 2 条伏笔（首尾呼应）→
  `structure_gate.status == "pass"`（**不是 skipped**：S1/S2/S3/S4/S5/S6/S7/S8/S9 真跑过）、
  `time_gate.status == "skipped"`、`evaluate_gate.checks["structure"]["status"] == "pass"`。
- 第三条小用例：只写 5 个键（连 `time_label` 都不写）的非时间节点也能过 `Plan` 反序列化
  （证明 §1.2 的 schema 放宽真的可用），`structure_gate` 仍 pass。

`evaluate_gate` 的断言**只断言本层结论**（`checks["structure"]` / `checks["time"]`
与本层 code 不在 `blocking`），**不断言 `g.status`** —— outline-qa 的 gate 还会跑相邻章
相似度 / 人物档案 / 标题重复等与 plan 无关的判据。

---

## 4. 新增/改动文件清单

**新增**
- `backend/app/outline_qa/structure_consistency.py`
- `tests/test_structure_consistency.py`
- `tests/test_structure_upper_bound.py`
- `docs/IMPLEMENTATION-upgrade2b.md`（本文）

**修改**
- `backend/app/generation/story_plan.py`（`TimeEvent` 三字段默认值 + docstring/注释）
- `backend/app/outline_qa/gate.py`（`evaluate_gate` 接入通用层，`checks["structure"]`）
- `backend/app/agents/story_plan_pipeline.py`（`_STRUCTURE` / `_TIME` 别名 /
  `time_review` prompt / `Finding.area` / checkpoint 文案）

---

## 5. 与 ARCH 的偏差（直说）

1. **`COVERED_BY_TIME` 里含 `S2_causal_order`**，ARCH §2.1 列的 7 条是
   `S1/S3/S4/S5/S6/S7/S8`。但 §2.2 又写「S2 只在无 `time_model` 时判」→ 有 `time_model`
   时 S2 也必须 skipped。实现按 §2.2 走：`has_time` 时 **8 条**（S1–S8）都标
   `{"skipped": "covered_by_time"}`，`COVERED_BY_TIME` 常量相应含 8 个键。
   这不影响 ARCH §5.4 的核对表（`valid_plan` 仍是 S9 跑过 → status pass）。
2. **`structure_gate` 的 `S9a` 在 `volumes` 缺失时**：`first_end` 取不到 → 判为
   `no_head_tail_echo`（因为没有证据说明伏笔埋在首卷）。ARCH 未明确这种退化；
   实际上所有 plan 都有 `volumes`（`Architecture` 必填），所以不影响既有 fixture。
3. **`gate.py` 里 `structure.status == "skipped"` 时** 我比 ARCH 片段多写了一行
   `elif sres.status == "skipped": structure_checks = {"status": "skipped"}`。
   效果与 ARCH 片段一致（`checks["structure"] = {"status": "skipped", "checks": {9 个
   全 skip 的键}}` 会变成 `{"status": "skipped"}`），语义更贴 Z2 的「skipped 不伪装 pass」；
   与 ARCH 的差别只在 `checks["structure"]` 是否还带 `checks` 子字典。
   实际两条 e2e 与 3 个既有 fixture 的 structure 都不是 skipped → 该分支未被这两类路径触发。

---

## 6. 门禁回执（T7.6，本轮唯一一次全量）

| 项 | 值 |
| --- | --- |
| 命令 | `PYTEST_DEBUG_TEMPROOT=<全新空目录> DATABASE_URL=sqlite:///<临时库> python -m pytest -p no:cacheprovider --basetemp=<临时目录> --junitxml=D:/Temp/gate-20261226-upgrade2b.xml` |
| XML 读数 | 见下方「XML 数字」 |
| 零 DDL | `git diff --stat backend/app/models.py backend/app/db.py` 为空 |
| 前端 | 未改动（无 vue-tsc / vitest / build） |
| 未 push | ✅ |

**XML 数字**：`tests=6513 failures=0 errors=0 skipped=2`（口径 6488 + 本轮新增 25 条用例）。
2 条 skip 是既有的语料缺失（`tests/test_beat.py:253`、`tests/test_era_dimension.py:276`）。

---

## 7. 一致性自检（ARCH §9 的 12 条）

- [x] `models.py` / `db.py` 零改动
- [x] `time_consistency.py` 一行未改；`len(time_gate().checks) == 14`
- [x] `evaluate_gate(plan=None)` 没有 `structure` / `time` 任何新键
- [x] `pipeline._TIME` 仍存在（= `_STRUCTURE`）；`_REVIEWERS` 4 个 key、`call_count == 6`
- [x] 有 `time_model` 时通用层让位；`blocking` 里不出现同 code 两条
- [x] §5.4 的四个场景全 pass（`test_time_consistency.py` / `test_qa_upgrade2.py` 绿）
- [x] 用例 A 过四层，且 `provider.calls` 含 `_STRUCTURE`
- [x] 用例 B `structure_gate.status == "pass"` + `time_gate.status == "skipped"`
- [x] `structure_consistency.py` 不 import db/llm（源码级断言在测试里）
- [x] 非时间题材只写 5 个键也能过 schema
- [x] 全 skip → `status == "skipped"`
- [x] 只在 T7.6 跑一次全量门禁；未 push
