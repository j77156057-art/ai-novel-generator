# QA 验证报告：upgrade2（T6.1–T6.9，五条工作流 U-A…U-E）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `157b023`（upgrade2 实现）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `05803f7`（ARCH-upgrade2 + U1/U2 批准）→ `87c3ef4`（PRD-upgrade2） |
| 依据 | `docs/PRD-upgrade2.md`（U-A…U-E）、`docs/ARCH-upgrade2.md`（C1–C14 / §4 规则表 / §7 共享约定 / §9 自检） |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **有条件通过**：零 DDL / 零新增 kind / 门禁 0 failures / 0 errors；U-E 的 14 条判定式与上限体系、U-D 的规则数字与口径、U-A 的事件协议都验通；**2 项 P3**（`narrative_signals` 两指标在主链恒 0；联动链只落 2/3 未达 GD4）+ 3 条观察项 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 05803f7..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 零新增 `AssistantMessage.kind` | ✅ `git diff 05803f7..HEAD -- backend/app \| grep -E "^\+.*kind\s*="` **零命中** | §1.1 |
| 提交规模 | ✅ 49 文件 +4313/−99 | §1.1 |
| 门禁（我跑的，含我的 49 条） | ✅ `tests=6481 failures=0 errors=0 skipped=2` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=6432 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| `+58` 的构成 | ✅ 逐 `classname` 核过（明细见 §1.2；实测相对我上份门禁 +59，因本轮之前的 CI 提交 `0aa6051` 又白名单了 2 个 legacy 文件） | §1.2 |
| U-E C1–C14 | ✅ **14 条各 1 正例 + 1 反例**（我自造一份全绿时间大纲，逐条变异命中具体 code） | §1.3 |
| U-E 上限体系 | ✅ 超限**报可读违规、不截断**；老 Plan（无 `time_*`）反序列化不炸；`PATCH_SECTIONS` 不含时间结构 | §1.4 |
| U-E `evaluate_gate(plan=None)` | ✅ 原路径 `checks` 里**没有** `time` 项；`skipped` 不进 blocking | §1.4 |
| U-D 规则口径 | ✅ `len(RULES)==39`、可定位 36、豁免后 38；`p_lyric_close` 在 `POSITIVE_RULES`、永不进 `enforced` | §1.5 |
| U-D `narrative_signals` | ⚠️ 6 指标 + evidence 都实现且可算，但**主链只喂 text** → 2 个指标恒 0（**B6-F1**） | §1.5 / §3 |
| U-A 事件协议 | ✅ `seq` 严格递增、`phase` 不节流（连发 30 次都在）、`thinking` 节流+封顶、工具预算留收尾位、心跳异常回传不吞 | §1.6 |
| U-A 静态占位 | ✅ 服务端 `"meta": "进行中"` / 「模型正在选择只读工具」已删；前端 `=== "进行中"` 已删 | §1.6 |
| U-C 数据来源 | ✅ 三面板只吃 props / 后端字段，无 `Math.random`；`round.progress` 4 段实测 ms；进度条对**所有 mode** 通用 | §1.7 |
| 骰子/难度 | ✅ `default` 下 `difficulty==12`、`randbelow(20)` 每 `advance()` 恰一次；`dc_offset` 只做 DC 偏移 | §1.7 |
| 前端 | ✅ `vue-tsc` 0 错 · `vitest` **54 文件 / 400 用例** · `vite build` 成功（`dist` 已删） | §1.8 |
| 既有测试不回归 | ✅ 14 个关键文件 **406 passed**（含被改期望的 `test_qa_core3_p1p2` / `test_qa_core3_deslop`） | §1.9 |
| **路由判定** | **Engineer（2 项 P3，非阻断）+ 3 条观察项** | §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL / 零新增 kind / 规模

```
$ git diff --stat 05803f7..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git diff 05803f7..HEAD -- backend/app | grep -E "^\+.*kind\s*=\s*[\"']"
（零命中）
$ git show --stat --oneline 157b023 | tail -1
 49 files changed, 4313 insertions(+), 99 deletions(-)
```

### 1.2 门禁 XML 与构成

```
# 实现者那份（D:/Temp/gate-20261226-upgrade2.xml，06:25）
tests=6432 failures=0 errors=0 skipped=2 time=1248.3s

# 我自己跑的（D:/Temp/gate-20261226-upgrade2-qa.xml，2026-12-26 06:56）
tests=6481 failures=0 errors=0 skipped=2 time=1292.3s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261226-upgrade2-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6481 0 0 2
```

`6481 - 6432 = 49` = 我的 `tests/test_qa_upgrade2.py`（49 条，逐 `classname` 已核：
`tests.test_qa_upgrade2 49`；其余既有 QA 类数未变，`legacy_script_suite` 仍 226）。
`skipped` 仍是 2（`test_beat` / `test_era_dimension` 缺语料），**我这次没留 xfail**。

逐 `classname` 相减（相对我的上一份门禁 `6373`）：

| 文件 | Δ | 说明 |
| --- | --- | --- |
| `tests.test_time_consistency` | **+24** | 新文件（C1–C14 + 上限） |
| `tests.test_assistant_exec_events` | **+12** | 新文件（exec_event 协议） |
| `tests.test_narrative_signals` | **+6** | 新文件 |
| `tests.test_rulesets_tabletop` | **+6** | 难度档 / preview_check |
| `backend.tests.test_ai_flavor_catalog` | **+5** | 新规则 + positive |
| `tests.test_theatre` | **+3** | progress / 难度 / preview |
| `tests.test_play_world` | **+3** | — |
| `tests.test_story_plan_pipeline` | **+2** | `time` 阶段 + `time_review` |
| `tests.test_legacy_script_suite` | **−2** | 本轮**之前**的 CI 提交 `0aa6051` 又白名单了 2 个脚本（`test_evidence_quotes` / `test_stat_evidence`） |
| 合计 | **+59** | 实现记录写「6374 → +58」，我的上一份 XML 是 **6373** → 实测 **+59**（差 1 是基线记账） |

### 1.3 U-E：C1–C14 **逐条**双向（我自造的时间大纲）

我自己写了一份 3 事件 / 2 层 / 1 诡计点的时间大纲（**不用实现者的夹具**），先确认它 **14 项全绿**
（`len(checks) == 14` 且全 `ok`），再逐条只改一处让它命中具体 code：

| 条 | 我构造的反例 | 命中 code |
| --- | --- | --- |
| C1 引用完整性 | `t1.effect = ["t999"]` | `dangling_ref` ✅ |
| C2 层连通 | 某事件 `layer = 3`（跳层）；以及 `loop_layers` 少一层 | `layer_gap` ✅ |
| C3 环归属 | 环里没有 `reveal` 且诡计点 `layer` 与环不同 | `orphan_loop` ✅ |
| C4 fixed_loop 张力 | `time_model.kind = fixed_loop`（无 `failed_attempt`） | `fixed_loop_without_tension` ✅ |
| C5 模型冲突 | fixed_loop + `exit = "escape"` | `model_conflict` ✅ |
| C6 carry/reset | `carry="item"` 且 `reset=["item"]` | `carry_reset_conflict` ✅ |
| C7 可达性 | `reach="same_body_only"` + 角色 `debut=3` 而事件在第 1 章 | `reach_violation` ✅ |
| C8 每轮必须不同 | 同层追加一条 `(time_label, kind)` 相同的相邻轮 | `pass_identical` ✅ |
| C9 公平线索 | 线索只有 1 条；线索不在时间线窗口；`plant == reveal` | `unfair_trick` ✅（三种都命中） |
| C10 信息差 | `reader_believed == truth` | `no_deception` ✅ |
| C11 伏笔矛盾 | 8 字公共串 + 答案含「不是」 | `contradiction` ✅ |
| C12 伏笔全回收 | `resolve = 9`（> 末章）；或全在末卷之前回收 | `unresolved_thread` ✅（两支都命中） |
| C13 末章收束 | 把 anchored anchor 挪到第 2 章 | `no_final_anchor` ✅ |
| C14 闭环在末章 | reveal 挪到第 2 章且改成 `echo` | `loop_not_closed` ✅ |

**读代码时确认的两处口径**（写在这里是因为它们决定了怎么判）：
`_find_cycles` 走的是 **`cause` 图**（`graph[pred].append(node)`），不是 `effect` 图 ——
所以「造环」必须写 `cause`；C4 只在 `fixed_loop` 下生效、C14 的两个分支（末章有 reveal/loop_exit ／
某环最后一环在末章）都要满足。

`time_gate(None / {} / {"time_model": None} / 非字典)` → 全部 `skipped`（不是 fail）✅
`time_consistency` 源码不含 `sqlalchemy` / `requests` / `app.llm` / `SessionLocal`（VE6 纯函数）✅

### 1.4 U-E：上限体系 / 老 Plan 兼容 / gate 接入

| 判据 | 结果 |
| --- | --- |
| 5 层 loop_layers / rounds=13 / 121 个 time_events / 6 个 trick_points → 分别报 `too_many_loop_layers`、`rounds_over_limit`、`too_many_time_events`、`too_many_trick_points` | ✅ |
| depth 越界 / `span_start > span_end` / 线索 <2 / id 重复 / 边 >4 → 五个 code 都出现 | ✅ |
| **不截断**：`validate_limits(plan)` 跑完 `plan == deepcopy(before)`，且每条违规带 `limit`/`actual` | ✅ |
| JSON 字符预算（我塞 >16 万字符）→ `plan_json_too_large` | ✅ |
| **老 Plan**（core3 时期 JSON，无 `time_model/loop_layers/time_events/trick_points`）`Plan.model_validate` 通过且取默认值 | ✅ |
| `PATCH_SECTIONS` 正是 6 个核心段，四个时间字段都不在其中（Z5） | ✅ |
| `evaluate_gate(..., plan=None)` 的 `checks` 里**没有** `time` 键（原路径零影响） | ✅ |
| `evaluate_gate(..., plan=全绿)` → `checks["time"]["status"] == "pass"` | ✅ |
| `evaluate_gate(..., plan=坏)` → `status == block` 且 blocking 里有 `dangling_ref`；老 Plan → `skipped` **不进 blocking** | ✅ |

### 1.5 U-D：规则库口径与叙事信号

| 判据 | 结果 |
| --- | --- |
| `len(catalog.RULES) == 39`；不可定位恰 3 条（`paragraph_cv` / `clause_length_run` / `hapax_ratio`）→ 可定位 **36**；豁免 1 条后 **38** | ✅ |
| `p_lyric_close` **不在** `RULES`、在 `POSITIVE_RULES`；含意象收束的文本 `enforced` 里没有它；`rewrite_reasons` 也不含 | ✅ |
| `scan(text)` **默认**带 `positive`（ARCH §4 明确 `include_positive=True`）；`include_positive=False` 回到改造前 5 键形状，且等于「去掉 positive 的默认结果」 | ✅ |
| 两条全局统计量（`p_syllable_rhythm` / `p_low_freq`）`locate` 恒 `[]`、`locate_all` 不含它们 | ✅ |
| `p_simile_word`：count 是比喻词总数（我构造 4 个「像」→ count ≥3），`locate` 只标前 2 个词（`0 < len(spans) <= count`）——与 ARCH §4.1 表逐字一致 | ✅ |
| `narrative_signals.analyze`：6 个数值键 + `evidence` + `unreached_checkpoints`；空白文本 6 个 0 不抛 | ✅ |
| 主题明示：`他终于明白，这才是代价。` → `theme_statement >= 1` 且有 evidence；**有判断模板但无抽象名词**（`他终于明白，该走了。`）→ 0（不是「明示主题」） | ✅ |
| `prompts.py` 三处措辞：段尾「总结式/判断式」+「意象、物件、感官收束是鼓励的」；续写「总结句、判断句」+「意象、动作、物件收尾不受此限」；段尾升华「下判断、做总结」+「收在具体的物件、动作或感官上是可以的」；旧句「不要用总结句、抒情句」已不存在 | ✅ |
| `analyze(text, threads=[...])` 能算出 `subplot_count=1`（证明纯函数支持）｜**但主链两处调用只传 `text`** → 见 §3 B6-F1 | ⚠️ |
| 10 处硬编码断言：`GOLDEN_COUNTS` 里新增 `p_syllable_rhythm: 2` / `p_low_freq: 30` 与**我实测完全一致**；35→39、34→38 是精确值不是 `len(RULES)` | ✅ |
| `test_e1` 的 `normalized == old_sys` 仍逐字节（新增 `v25_deltas` 两段替换后再比） | ✅ |

### 1.6 U-A：exec_event 协议与静态占位（纯内存 + 源码级）

| 判据 | 结果 |
| --- | --- |
| 5 个 phase 连发 → `seq == 1..5` 严格递增、不复用；`type == "exec_event"` | ✅ |
| **`phase` 不被节流**：连发 30 次 `phase("thinking")` 全部发出（`None` 计数为 0） | ✅ |
| `thinking` 心跳被节流 + 条数封顶（50 次调用后 `events_sent() <= _THINK_HEARTBEAT_LIMIT`） | ✅ |
| 工具预算：300 次 `tool()` 只发 `_EXEC_TOOL_BUDGET`(192) 条，**之后 `finish("done")` 仍发得出去** 且 `seq <= _EXEC_EVENT_LIMIT`(200) | ✅ |
| `_iter_with_heartbeat`：provider 抛异常 → **在主线程以原异常重新抛出**（不吞），已产出的事件仍按序吐出 | ✅ |
| 慢 provider（>timeout）→ 产出 `("heartbeat", None)` 且最后仍收到正文事件 | ✅ |
| 静态占位：服务端 `"meta": "进行中"` 与「模型正在选择只读工具」**已删**；前端 `=== "进行中"` 已删、已挂 `ExecActivity` | ✅ |
| `steps` 事件仍在（Q5 兼容），并以新 kind `("exec", …)` 并存 | ✅ |

### 1.7 U-C：数据来源 / 进度 / 骰子与难度

| 判据 | 结果 |
| --- | --- |
| `default` 难度：`randbelow` 被调用**恰好一次、参数 20**；`check == {roll:12, difficulty:12, success:True}` | ✅ |
| `dc_offset` 只做 DC 偏移：`None`/`0` 与不给时**同值**；`-2 → 10`、`+3 → 15`、`+5 → 17` | ✅ |
| `preview_check` 与 `resolve_check` 对同一输入给出同一个 difficulty（18+3=21） | ✅ |
| `preview-check` 端点存在，且其函数体里**没有** `commit` / `db.add`（只读） | ✅ |
| `advance()` 的 `progress` 是 4 段（`read_cards` / `actor_turns` / `host_verdict` / `apply_state`），每段 `ms` 是 `int >= 0`，`actor_turns` 带真实 `count` | ✅ |
| 进度条**对所有 mode 通用**（tabletop 与 scene 都有 4 段；实现记录只强调 tabletop，我按实测写） | ✅ |

### 1.8 前端

```
$ npx vue-tsc --noEmit     # 0 错
$ npx vitest run           # Test Files 54 passed (54) / Tests 400 passed (400)
$ npx vite build           # ✓ built in 10.35s
$ rm -rf dist              # 已清理
```

实现者自报 53 文件 / 389 用例；差值是**我的 11 条**（389 + 11 = 400）✅ 自洽。
我的 11 条（`frontend/tests/vitest/qaUpgrade2.test.ts`）：同 `seq` 重复到达**丢弃**（返回同一对象，
phase 不被覆盖）；`steps` 按 `tool.seq` 排序、乱序 + 重复注入结果一致、重复 seq 是替换不是追加；
`thinking` 不污染 `steps`；前后端都不再有「进行中」静态占位；
`characterSeal`/`itemGlyph`/`collectibleCard`/`sceneBackdrop` **同 seed 逐字节相同、异 seed 不同**；
SVG 带 `role="img"` + `aria-label`；命中 7 个模式映射 → `url(/bindings/*.webp)`、未命中 → 内联 SVG；
`tokens.css` 有 4 档时长 + 3 条缓动、`base.css` 有 `prefers-reduced-motion` + `animation-duration: .01ms`；
三面板只吃 props/后端字段、无 `Math.random`；`TheatreView` 已无静态四段字面量、挂了三面板、
检定数字仍在 DOM（`last.check.roll` / `difficulty`）。

### 1.9 既有测试不回归（定向）

```
$ pytest tests/test_theatre.py tests/test_play_world.py backend/tests/test_deslop_guard.py \
         tests/test_deslop_exemptions.py tests/test_deslop_rerun.py tests/test_outline_proposal.py \
         tests/test_outline_proposal_storyroom.py tests/test_story_plan.py tests/test_story_plan_pipeline.py \
         tests/test_outline_room.py tests/test_action_proposals.py tests/test_agent_contracts.py \
         tests/test_qa_core3_p1p2.py tests/test_qa_upgrade2.py
406 passed
```

被改期望的两个文件（`test_qa_core3_p1p2.py` 7 处、`test_qa_core3_deslop.py` 3 处）在**新**期望下绿 ——
这本身就是「规则数/可定位数真的变了」的证据。

---

## 2. 10 条 D 的逐条判定

| # | 内容 | 判定 | 证据与理由 |
| --- | --- | --- | --- |
| **D1** | `test_story_plan_pipeline.py` 两个既有 case 改行 | **成立，不是放宽** ✅ | ① `test_all_specialists_run_from_empty_checkpoint`：`assert provider.chat.call_count == 11` 仍是**精确等号**（9→11），`side_effect` 里加入 `{"time_model": None}` 与第 4 条 `{"findings": []}`，与 11 次调用逐槽对应：`architecture/characters/relationships/threads/time`(5) + 4 审读 + 整合 + 章纲审读 = 11；② `test_resume_discards…` 只加 `artifacts["time"] = {"time_model": None}` 以跳过 `time` 阶段（续跑断言一字未动） |
| **D2** | `test_qa_core3_deslop.py` 另加 `p_simile_word` 的 `<=` 分支 | **成立，不是放宽** ✅ | `len(spans) <= count` **与 ARCH §4.1 规则表逐字一致**：「`count` = 比喻词总数，locate 粒度 = token（**前 2 个词**的命中处）」。我独立构造 4 个「像」→ `count >= 3`，`spans` 非空且 `<= count`。另两处把 `metric != "paragraph_cv"` 换成 `metric not in NON_LOCATABLE_METRICS`（3 个 metric）并把 34/35 改成 36/39 —— 方向是**收紧**（可定位集合显式化），不是放宽 |
| **D3** | `types.ts` 不加 `GenerationQuality.positive` | **成立，合理** ✅ | `engine._attach_ai_flavor_report` 写进 `quality["ai_flavor_catalog"]` 的只有 `hits`/`enforced`（我读了代码），`positive` 留在 `scan()` 返回里。加一个永不被写入的字段是假承诺 |
| **D4** | `quality["narrative_signals"]` 只传 `text` | **成立但有代价 → 记为 B6-F1（P3）** | `analyze()` 支持 `threads`/`arc_checkpoints`（我实测传 threads 能出 `subplot_count=1`），但主链两处调用（`engine.py:9683`、`:2779`）只传 `text` → `subplot_count` / `moral_ambiguity` 在主链**结构性恒 0**，`unreached_checkpoints` 恒 `[]`。详见 §3 |
| **D5** | 联动链只落 L1 + L3 | **成立但有缺口 → 记为 B6-F2（P3）** | ARCH §4.4 标题写「**至少 3 条**」且正文写「只挑 3 条落地即可满足 **GD4**」。实现只落 2 条 → **GD4 未达标**。缺的是 L5（`play_world → prompts` 的本场关键物件块，ARCH 自己列为「改动最小、空则逐字节不变」的建议项） |
| **D6** | `sceneBackdrop` 未命中直接内联 SVG（不做 seed 哈希兜底 webp） | **成立，可接受** ✅ | ARCH 自身两处口径冲突（§2.3 表说未命中 → 内联 SVG，兜底段说 0..5.webp 留给 seed 哈希）。选前者可测：命中 7 个模式映射返回 `url(/bindings/<name>.webp)`（映射值就是仓库真实存在的素材基名，我断言了形态）、未命中返回内联 SVG 且同 seed 逐字节一致 |
| **D7** | `steps` 不加字段，另加 `("exec", entry)` | **成立，可接受** ✅ | 符合 ARCH §7.2「`steps` 不加」；我源码级确认 `"type": "steps"` 仍在、`yield ("exec"` 并存，既有 `steps` 消费方不受影响 |
| **D8** | `test_deslop_exemptions.py` 改 `stop_reason` 期望 | **成立，不是掩盖误报** ✅ | 我实测 `"他停了一下——又走。" * 20` 上 `p_low_freq`（`hapax_ratio`，lower_is_bad，阈值 0.03）**确实命中**（20 次重复 → 单现 bigram 比例 0.0 < 0.03）——20 次文本几乎全重复，这正是该规则要抓的东西。豁免 `p_dash` 后 `hits` 只剩 `p_low_freq`（mid、不可定位）→ `flagged` 为空 → `no_flagged`，契约（**不调模型、原样返回**）没变 |
| **D9** | `PROMPT_SHA256` 更新 + ⑮ 注释 | **成立，是按体例登记** ✅ | 注释逐条写清差异来源（`prompts.py` 两处措辞，与 `test_e1` 的 `v25_deltas` 同源）；`test_e1` 的 `normalized == old_sys` 仍是逐字节比较（把新措辞折回旧措辞后再比），断言未放宽；我另核对 `prompts.py` 三处改动与注释文本逐字一致 |
| **D10** | `stream_chat_events` 加回落 | **成立，不改真 provider 行为** ✅ | 真 provider 自己有 `stream_chat_events`（`provider.py:440`、`:1151`），`getattr(provider, "stream_chat_events", None)` **拿得到就用**，回落只在老/假 provider 上生效（`assistant.py:3066`） |

---

## 3. 发现的问题与归属

### B6-F1 · **P3** · 归属 **Engineer** · `narrative_signals` 的 6 个指标里有 2 个主链恒 0

- **位置**：`backend/app/generation/engine.py:9683`（`quality["narrative_signals"] = narrative_signals.analyze(text)`）
  与 `:2779`（L1 联动链同样只传 `text`）。
- **事实**：`analyze(text)` 在 `threads` / `arc_checkpoints` 缺省时，`subplot_count` 与 `moral_ambiguity`
  **必然** 0.0、`unreached_checkpoints` 必然 `[]`（我实测：同一句文本传 `threads=[...]` 时
  `subplot_count` 能从 0 变 1）。
- **为什么算问题**：本仓库自己的纪律是「**没测过 ≠ 零问题**」（`parse_quality` 的 docstring、
  「键整体缺席」的处理都在守这条）。这里把「没喂参数」渲染成 `0`，作者看到 `subplot_count: 0`
  会读成「支线没问题」，而事实是**没测**。
- **影响面**：只报告、不阻断生成（ARCH UD3 也是「只报告」），不影响既有判据与重写闸门 → 定 P3。
- **修法（二选一，都小）**：① 在 `engine` 组装点从 `story_plan.active_row(db, pid).payload["plan"]`
  取 `threads`、从 `outline` 取 `arc_checkpoints` 传进 `analyze`；② 或在未提供时把这 3 个键置
  `None`（或干脆不出键），与「没测过」区分开。

### B6-F2 · **P3** · 归属 **Engineer**（验收缺口，非代码 bug）· 联动链只落 2/3，GD4 未达标

- **依据**：`docs/ARCH-upgrade2.md` §4.4 标题「联动链落位（**至少 3 条**）」、正文「**只挑 3 条落地即可满足 GD4**」。
- **实际**：落地 **L1**（`narrative_signals` 证据 → `deslop_guard.flagged_sentences` 候选）与
  **L3**（`theme_statement > 0` → 拼进 `lessons`），共 2 条；L2 / L4 / L5 未做（标 P1）。
- **建议**：补 **L5**（`play_world → prompts._profile_block` 的「本场关键物件」块，ARCH 自己标注
  「改动最小、空则逐字节不变」）；补完即满足 GD4。若不补，需 team-lead 显式把 GD4 降为「≥2」。

### 观察项（不阻断）

- **B6-O1** · `scan()` 的 `include_positive` **默认是 `True`**（与 ARCH §4 声明一致），所以**直接调
  `scan()` 的既有消费者现在会多一个 `positive` 键**（只增不改）。我自己第一版断言「默认结果不含
  `positive`」就是被这条绊到的；`build_report` / `engine` 都各自按需取键，**无回归**。
  建议：在 `scan()` docstring 的 `Returns` 里把「缺省含 `positive`」写得更显眼一点。
- **B6-O2** · `parse_quality` 的「`repetition`/`length`/`summary_style` 三键全缺」早返回分支会**丢掉**
  `narrative_signals`（我实测 `parse_quality('{"narrative_signals": {...}}')` 不返回该键）。
  真实 `quality_json` 一定有前三键，只有人工构造的 payload 会命中 → 记录备查。
- **B6-O3** · 门禁基线记账：实现记录写「6374 → 6432（+58）」，我的上一份 XML 是 **6373**，
  实测 **+59**（差 1）。构成见 §1.2；另注意 `legacy_script_suite` 的 **−2** 来自本轮**之前**的
  CI 提交 `0aa6051`（它把 `test_evidence_quotes.py` / `test_stat_evidence.py` 也白名单了），
  不是本轮改动。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| 「造环」时只写了 `effect: ["t1"]`，`cause` 留空 | `_find_cycles` 走 **`cause` 图** | 把 `cause` 也串成环（`t1.cause=["t2"]`） |
| 断言 `PATCH_SECTIONS` 里不含子串 `time` | `timeline` 里有 `time` | 改成断言四个时间字段不在其中 |
| JSON 预算用 8 万字符 | 160000 的阈值是**字符** | 改成 160010 字符 |
| 断言 `scan(text)` 不含 `positive` | ARCH 明确缺省 `include_positive=True` | 改成验「缺省含 → 关掉退回旧 5 键形状」并断言默认值是 True |
| `theme_statement` 用「爱」当抽象名词 | 抽象名词表里没有「爱」 | 换「代价」并补一条「有模板无名词 → 0」 |
| 引用了不存在的 `prompts.SYSTEM_PROMPT` | 三处措辞在 `prompts.py` 的模板串里 | 改成对 `prompts` 源码断言三段新措辞 + 旧措辞不在 |
| 以为 `progress` 只有 tabletop 有 | `advance()` 对**所有 mode** 都加 4 段 | 改成断言 4 段形状与 `count`，并接受 scene 也有 |
| 断言工具预算发出 `budget - 1` 条 | 从 `seq=0` 起判 `seq >= 192` → 恰 **192** 条 | 改成 `== _EXEC_TOOL_BUDGET` |
| 引用了 `_EXEC_TOTAL_BUDGET` | 常量名是 `_EXEC_EVENT_LIMIT` | 改常量名 |
| 前端 `ExecEvent` 字面量里写了 `type: "exec_event"` | 该 TS 类型没有 `type` 字段（`vue-tsc` 报错） | 去掉该字段 |
| 断言 `SCENE_BACKDROP_MAP` 的值以 `.webp` 结尾 | 值是**素材基名**（`harbour`…），`sceneBackdrop` 才拼 `url(/bindings/<name>.webp)` | 改断言基名形态 + 命中返回 `url(...)` |
| 断言 `StatPanel`/`ItemGrid` 直接用 `characterSheet`/`worldState` | 两个组件只吃 props（`props.attributes`/`props.items`），上游在 `TheatreView` 取值 | 改成「组件无 `Math.random` + 只吃 props」+「`TheatreView` 里有 `characterSheet`」 |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（只有我新增的 2 个测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_upgrade2.py` | 49 条：C1–C14 双向（1 全绿 + 14 反例 + skipped×5）、上限 6 类 + 不截断、老 Plan 反序列化、`PATCH_SECTIONS`、`evaluate_gate` 三态；规则 39/36/38、`p_lyric_close` 不进 enforced、`include_positive` 缺省与关掉、全局统计量不可定位、`p_simile_word` 只标前 2 词；`narrative_signals` 6 指标/空白/主题明示、`prompts` 三段措辞；`default` 难度 + `randbelow(20)` 恰一次、`dc_offset` 五档、`preview_check` 与 `resolve_check` 同值、`progress` 4 段、`preview-check` 只读；`_ExecPhase` seq/phase 不节流/thinking 节流/工具预算留收尾、`_iter_with_heartbeat` 异常回传与心跳、静态占位已删、`steps` 并存 |
| `frontend/tests/vitest/qaUpgrade2.test.ts` | 11 条：同 seq 去重、steps 按 `tool.seq` 排序（乱序+重复一致）、thinking 不污染 steps、无「进行中」占位、四类 SVG 确定性 + `role=img`/`aria-label`、webp 映射命中与内联兜底、动效 token + reduced-motion、三面板不造数据、`TheatreView` 无静态流程条 + 检定数字在 DOM |
| `docs/QA-upgrade2.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261226-upgrade2-qa.xml`。
