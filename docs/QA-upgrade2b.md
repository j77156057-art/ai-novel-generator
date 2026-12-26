# QA 验证报告：upgrade2b（T7.1–T7.6 · 大纲引擎通用化 + 时间系作上限验收）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `41080a4`（upgrade2b）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `ed50582`（upgrade2 收口，修完 B6-F1/F2）→ `bd95fe8`（ARCH-upgrade2b） |
| 依据 | `docs/ARCH-upgrade2b.md`（S1–S9 / §1.3 边界表 / §5.4 核对表 / §6 任务表）、`docs/PRD-upgrade2.md` §6 |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL、`time_consistency.py` 一行未改、既有测试零改动；S1–S9 逐条双向成立、让位语义与 `skipped` 口径正确、两条上限验收独立复核通过且**变异体证明测试有牙齿**；**未发现 P0–P3 缺陷**；3 条偏离全部可接受（其中 1 条的**文字描述与代码不符**，代码本身更准确）+ 3 条观察项 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat ed50582..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| `time_consistency.py` 未改 | ✅ `git diff --numstat ed50582..HEAD -- backend/app/outline_qa/time_consistency.py` **为空** | §1.1 |
| 既有测试零改动 | ✅ `git diff --stat ed50582..HEAD -- tests/test_story_plan_pipeline.py tests/test_time_consistency.py tests/test_qa_upgrade2.py` **为空**（只新增 2 个测试文件） | §1.1 |
| 提交规模 | ✅ 7 文件 +1227/−18；前端未动 | §1.1 |
| 门禁（我跑的，含我的 29 条） | ✅ `tests=6542 failures=0 errors=0 skipped=2` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=6513 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| `+25` 的构成 | ✅ `test_structure_consistency` **22** + `test_structure_upper_bound` **3** | §1.2 |
| S1–S9 逐条双向 | ✅ 我自造一份「非时间复杂结构」大纲（全绿）后逐条变异，9 条各自命中具体 code | §1.3 |
| 让位语义 | ✅ 有 `time_model` → S1–S8 标 `covered_by_time` 且 `violations == ()`；S9 两种情形都跑 | §1.4 |
| 全 skip → `skipped` | ✅ 空大纲 9 条全跳 → `status == "skipped"`（不伪装 pass） | §1.4 |
| gate 接入 | ✅ `plan=None` 一个键都不多；`plan` 非空时 `structure`/`time` **同前提**；`dangling_ref` 在有 `time_model` 时**只报一次** | §1.5 |
| §5.4 既有 fixture | ✅ `sample_plan` / `OLD_PLAN` / 我的 `valid_plan` 三个 fixture 的 `structure_gate` 都是 **pass**（零误报） | §1.5 |
| T7.1 通用化 | ✅ `TimeEvent` 只写 5 个通用键即可（`layer=0`/`pass_no=1`/`time_label=""`），显式写三字段的既有 JSON 反序列化不变 | §1.6 |
| T7.4 prompt | ✅ `pipeline._TIME is pipeline._STRUCTURE`；`len(_REVIEWERS)==4` 且含 `time_review`（S1–S9 + C1–C14 双覆盖）；`Finding.area` 接受 `structure`；`call_count == 6` 仍绿 | §1.6 |
| T7.5 两条上限验收 | ✅ 我**独立**把它的两份 plan 原文合并后自己跑两层门禁：时间系 24 章 plan → `structure pass` + `time pass`（14 条全 ok）；非时间科幻 → `structure pass`（**≥8 条真跑过，不是 skipped**）+ `time skipped` | §1.7 |
| **变异体** | ✅ 改坏 S9a → 它的 3 条 e2e 全红；把 gate 的 `structure_gate(plan)` 改成 `structure_gate(None)` → 2 条 e2e 红（**测试有牙齿**） | §1.8 |
| 既有测试不回归 | ✅ 9 个关键文件 **379 passed** | §1.9 |
| **路由判定** | **NoOne（无源码缺陷）**；3 条偏离可接受 + 3 条观察项 | §2 / §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL / 零改动声明逐条核

```
$ git diff --stat ed50582..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git diff --numstat ed50582..HEAD -- backend/app/outline_qa/time_consistency.py
（空 → 时间层一行未改）
$ git diff --stat ed50582..HEAD -- tests/test_story_plan_pipeline.py tests/test_time_consistency.py tests/test_qa_upgrade2.py
（空 → 既有测试零改动）
$ git show --stat --oneline 41080a4 | tail -1
 7 files changed, 1227 insertions(+), 18 deletions(-)
```

改动面与实现记录一致：`story_plan_pipeline.py` / `story_plan.py` / `outline_qa/gate.py` /
新 `outline_qa/structure_consistency.py` / 新 `tests/test_structure_consistency.py` /
新 `tests/test_structure_upper_bound.py` / `docs/IMPLEMENTATION-upgrade2b.md`；**`frontend/` 零改动** ✅

### 1.2 门禁 XML 与 `+25`

```
# 实现者那份（D:/Temp/gate-20261226-upgrade2b.xml，15:00）
tests=6513 failures=0 errors=0 skipped=2 time=1270.6s

# 我自己跑的（D:/Temp/gate-20261226-upgrade2b-qa.xml，2026-12-26 15:42）
tests=6542 failures=0 errors=0 skipped=2 time=1337.3s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261226-upgrade2b-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6542 0 0 2
```

`6542 - 6513 = 29` = 我的 `tests/test_qa_upgrade2b.py`（29 条，逐 `classname` 已核：
`tests.test_qa_upgrade2b 29`；`test_structure_consistency` 仍 22、`test_structure_upper_bound` 仍 3）。
`skipped` 仍 2（`test_beat` / `test_era_dimension` 缺语料，本轮我没留 xfail）。

`6488 + 25 = 6513`：`tests.test_structure_consistency` **22** + `tests.test_structure_upper_bound` **3**；
2 条 skipped 仍是 `test_beat` / `test_era_dimension` 缺语料。

### 1.3 S1–S9 逐条双向（我自造的非时间大纲）

我先写了一份**通用（无 `time_model`）复杂结构大纲**：2 卷（1–3 / 4–6）、1 条伏笔（埋 1 / 收 6）、
1 个 `unreliable` 诡计点（plant 1 / reveal 6 / 2 条公平线索都在 [1,6] 时间线里）、
3 个只写 5 个通用键的因果节点（t1→t2→t3，末章 `resolve`）。确认 **9 条全 `ok`、`status == "pass"`** 后逐条只改一处：

| 条 | 我构造的反例 | 命中 code |
| --- | --- | --- |
| S1 引用完整性 | `t1.effect = ["t2","t99"]` | `dangling_ref` ✅ |
| S2 因果不倒流 | `t3.effect = ["t1"]`（第 6 章的后果指向第 1 章） | `causal_backflow` ✅；**加 `time_model` 后不再报**，`S2_causal_order == {"skipped": "covered_by_time"}` ✅ |
| S3 环被认领 | `t1.cause = ["t3"]` 造环 + 清空诡计点 | `orphan_loop` ✅；被诡计点认领（plant ≤ 环上最大章 ≤ reveal）或环内有 `reveal` → 不报 ✅；**无环的默认大纲一条都不报**（`cycles == 0`，且不出现 `no_loop`）✅ |
| S4 公平线索 | 线索 <2 / 线索不在时间线窗口 / `plant == reveal` | 三种都 `unfair_trick` ✅ |
| S5 信息差 | `reader_believed == truth` | `no_deception` ✅ |
| S6 与诡计不矛盾 | 8 字公共串 + 答案含「不是」 | `contradiction` ✅ |
| S7 伏笔全回收 | `resolve = 9`（> 末章）；或全在末卷前回收 | 两支都 `unresolved_thread` ✅ |
| S8 末章收束 | 把末章节点 kind 改成 `echo` | `no_final_payoff` ✅ |
| S9a 首尾呼应 | 伏笔 `plant = 4`（埋在末卷） | `no_head_tail_echo` ✅ |
| S9b 多线交织 | 两条伏笔共用同一 `plant` / 同一 `clue` | `parallel_line_missing` ✅；两条各埋各的 → `violations == []` 且 S9 `ok` ✅；**只有一条伏笔时不判多线**（不误报）✅ |

`checks` 形状：恒有 **9 个 `CHECK_KEYS`**，每条要么 `{"ok", "n"}` 要么 `{"skipped": <原因>}`（我在三种 plan 上扫过）。

### 1.4 让位语义 / 全 skip / 常量口径

| 判据 | 结果 |
| --- | --- |
| 给通用大纲加上 `time_model` 并**故意弄坏**（悬空引用 + 线索只有 1 条）→ 通用层 `violations == ()`，S1–S8 八条全是 `{"skipped": "covered_by_time"}`，S9 仍 `ok`，`status == "pass"` | ✅ |
| 空大纲 `{}` / `None` → 9 条全 skip → `status == "skipped"` | ✅ |
| **`COVERED_BY_TIME` 实际是 7 条且不含 `S2_causal_order`**（见 §2 D1：实现记录说「8 条含 S2」，与代码不符；代码反而是更准确的写法） | ✅ |
| `structure_consistency` 复用 `time_consistency` 的 `_find_cycles`/`_common_run`/`_events`（`is` 同一对象 → 同一算法只有一份实现）；源码不含 `sqlalchemy`/`app.llm`/`SessionLocal` | ✅ |
| `time_consistency` 仍 14 个 checks 键、无 `time_model` → `skipped`（Z1/Z5） | ✅ |

### 1.5 gate.py 接入

| 判据 | 结果 |
| --- | --- |
| `evaluate_gate(plan=None)`：`"structure" not in checks` 且 `"time" not in checks`（一个键都不多） | ✅ |
| `plan` 非空：`structure` 与 `time` **同时**出现（同一前提） | ✅ |
| 有 `time_model` + 故意 `dangling_ref` → `blocking` 里 `dangling_ref` **只出现一次**（由时间层报），`checks["time"].status == "block"`、`checks["structure"].status != "block"` | ✅ |
| 无 `time_model` + `dangling_ref` → `checks["structure"].status == "block"`、`checks["time"].status == "skipped"`、`blocking` 有该 code 且 **`warnings` 里没有** | ✅ |
| **§5.4 既有 fixture 零误报**：`test_time_consistency.sample_plan()`、`test_qa_upgrade2.OLD_PLAN`、我的 `valid_plan()` 的 `structure_gate` 都是 **pass** | ✅ |
| `structure.status == "skipped"` 时 `checks["structure"] == {"status": "skipped"}`（与 `checks["time"]` 同形，不带 `checks` 子字典） | ✅ 实测 |

### 1.6 T7.1 通用化 + T7.4 prompt

| 判据 | 结果 |
| --- | --- |
| `TimeEvent` 只写 5 个通用键（`id`/`chapter`/`kind`/`cause`/`effect`）→ 反序列化得到 `layer=0`、`pass_no=1`、`time_label=""`、`anchored=False`、`failed_attempt=False` | ✅ |
| 显式写 `layer=2/pass_no=3/time_label="雨夜·第三轮"` 的既有时间题材 JSON 反序列化**不变** | ✅ |
| `hasattr(pipeline, "_TIME")` 且 `pipeline._TIME is pipeline._STRUCTURE` | ✅ |
| `len(pipeline._REVIEWERS) == 4` 且 key 含 `time_review`；该 prompt 同时含 `S1`/`S9` 与 `C1`/`C14`，并写明 `area 用 "structure"` / `area 用 "time"` | ✅ |
| `_STRUCTURE` 含通用非时间引导：`narrator_identity` / `dual_pov` / `unreliable`、**「time_model 写 null」**、「任何题材」 | ✅ |
| `Finding.area` 接受 `"structure"`（也仍接受 `"time"`） | ✅ |
| 既有 `test_story_plan_pipeline.py:666` 的 `assert provider.chat.call_count == 6` 仍绿（该文件一行未改） | ✅ |

### 1.7 T7.5 两条上限验收 —— **我自己重算一遍**

我没有重跑它的测试，而是 import 它的**plan 原文**（`_TIME_ARCH/_TIME_CHARS/_TIME_RELS/_TIME_THREADS/_TIME_STRUCTURE`
与 `_SCI_*`）合并成完整 plan，自己调两层门禁与 `evaluate_gate`：

| 场景 | 结果 |
| --- | --- |
| **用例 A（时间系，24 章 / 3 层）** | `structure_gate.status == "pass"`（violations 空）；`time_gate.status == "pass"`、**`len(checks) == 14` 且 14 条全 `ok`**；`evaluate_gate.checks["structure"]["status"] == "pass"`、`checks["time"]["status"] == "pass"`、`blocking` 无 `[<STRUCTURE_CODE>]` |
| **用例 B（非时间科幻，18 章）** | 实测该 plan 的 `time_model is None`、`loop_layers == []`；`structure_gate.status == "pass"` 且**有 ≥8 条 `ok`（真跑过，不是 skipped）**；`time_gate.status == "skipped"`；`evaluate_gate` 同结论 |
| 它的断言链 | 读了 `_assert_plan_passes_every_gate`：`Plan.model_validate` → `validate_limits == []` → `structure_gate`（含 9 个 CHECK_KEYS 的集合断言）→ `time_gate`（有/无 time_model 两支）→ `evaluate_gate`（`checks["structure"]`/`checks["time"]` + 遍历 `STRUCTURE_CODES` 确认不在 `blocking`）→ 并断言 `provider.calls` 里存在以 `_STRUCTURE` 开头的一次调用 ✅ |

### 1.8 变异体（证明这些测试有牙齿）

| 变异 | 结果 |
| --- | --- |
| 把 S9a 的「收在末卷」写成永远为假（`t["resolve"] > last + 1`） | `tests/test_structure_upper_bound.py` **3 条全红** |
| 把 `gate.py` 里 `structure_consistency.structure_gate(plan)` 改成 `structure_gate(None)`（模拟「忘了接入」） | 2 条 e2e **红**（`test_structure_consistency.py` 22 条仍绿 → **只有 e2e 抓得住这种接入级回归**） |
| 两次复原 | `git diff --stat` 对这两个文件为空；再跑 54 passed |

### 1.9 既有测试不回归（定向）

```
$ pytest tests/test_time_consistency.py tests/test_qa_upgrade2.py tests/test_story_plan.py \
         tests/test_story_plan_pipeline.py tests/test_qa_core3_p1p2.py tests/test_qa_core3_batch4.py \
         tests/test_theatre.py tests/test_play_world.py backend/tests/test_ai_flavor_catalog.py
379 passed
```

---

## 2. 3 条与 ARCH 不符的逐条判定

| # | 内容 | 判定 | 证据与理由 |
| --- | --- | --- | --- |
| **D1** | 实现记录说「`COVERED_BY_TIME` 含 `S2_causal_order`（8 条不是 7 条）」 | **意图成立，但描述的代码与实况不符 → 代码更对** ✅（记 §3 O1） | 我实测 `len(sc.COVERED_BY_TIME) == 7` 且 `"S2_causal_order" not in sc.COVERED_BY_TIME`。代码把「§2.1 的 7 条同源让位」放常量、把「§2.2 的 S2 只在无 `time_model` 时判」写成独立分支 —— **两条 ARCH 口径各自落位**，比「常量塞 8 条」更准确；行为上确实是 **8 条** 被 skip（我逐键断言）。只有实现记录 §5.1 的文字需要改 |
| **D2** | `S9a` 在 `volumes` 缺失时判 `no_head_tail_echo` | **成立，可接受** ✅ | 实测 `structure_gate({threads:[…]})`（无 volumes）→ `block`，含 `no_head_tail_echo`。`Architecture.volumes` 必填 → 生产路径不可达；规格未定义该退化，`no_head_tail_echo`（“没有证据说明伏笔埋在首卷”）是合理判定。附带现象：`last` 取不到时 `S7` 也会报 `unresolved_thread`（同一退化分支）—— 一并记录 |
| **D3** | `gate.py` 多一行 `elif sres.status == "skipped": structure_checks = {"status": "skipped"}` | **成立，可接受** ✅ | 实测 skipped 时 `checks["structure"] == {"status": "skipped"}`，与 `checks["time"]` **完全同形**（我核了 time 的 skipped 分支也是同一形状）。语义比 ARCH 片段更贴 Z2（skipped 不伪装 pass）。该分支在两条 e2e 与三个既有 fixture 上都不触发（它们都不是 skipped） |

---

## 3. 观察项（无 P0–P3 缺陷，均不阻断）

- **O1** · `docs/IMPLEMENTATION-upgrade2b.md` §5.1 的描述与代码不符：文字说 «`COVERED_BY_TIME` 含
  `S2_causal_order`（8 条）»，实际常量是 7 条（`S2_causal_order` 不在其中，S2 的 skip 走独立分支）。
  **代码是对的**（同时满足 ARCH §2.1 与 §2.2），只是记录要改一句。
- **O2** · `structure_gate` 对**退化 plan**（无 `volumes`）的判定：S9a 与 S7 会同时报
  （`no_head_tail_echo` + `unresolved_thread`）。生产路径不可达（`Architecture.volumes` 必填），
  记录备查；若将来允许「无分卷的草稿」跑门禁，需要先定义 `first_end`/`prev_end` 的缺省语义。
- **O3** · 门禁口径：实现记录写「6488 → 6513（+25）」，我上份 XML 是 **6481**（之后 `201b325`/`ed50582`
  又加了用例：B5-O1 修复 + B6-F1/F2 修复的测试），本轮的差值 `6513 - 6481 = 32`，其中本轮新增
  **25**（`test_structure_consistency` 22 + `test_structure_upper_bound` 3）、其余 7 条来自中间两个修复提交。
  这是基线记账差异，不是缺测。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| 我造的通用大纲里，诡计点的公平线索「铜线上的刻痕」没有出现在时间线文本里 | S4 会逐条检查线索文本必须落在 [plant, reveal] 的 `timeline` 窗口内 | 把线索文本写进第 1 章时间线事件（**这正是该规则的正确行为**，不是 bug） |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（变异体实验后已复原；只有我新增的 1 个测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_upgrade2b.py` | 29 条：自造通用大纲全绿 + S1–S9 逐条反例（含 S2 只在无 time_model 时判、S3 无环不报/被认领不报、S9a/S9b 正反例 + 单伏笔不误报）、让位语义（8 条 covered_by_time + `violations == ()`）、全 skip → skipped、`COVERED_BY_TIME` 常量口径、复用 time 工具 + 纯函数、time 层仍是 14 条；gate 的 `plan=None` 不多键 / 同前提 / `dangling_ref` 只报一次 / structure-only 报 block；`TimeEvent` 5 键默认值 + 既有 JSON 不变；`_TIME is _STRUCTURE` / 4 个 reviewer / `_STRUCTURE` 非时间引导 / `Finding.area` 接受 structure；**独立重算**两条上限验收 plan 的两层门禁结果 |
| `docs/QA-upgrade2b.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261226-upgrade2b-qa.xml`。
