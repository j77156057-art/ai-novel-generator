# QA 验证报告：三项核心能力 · 批次 1（底座）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `6ef10fd`（批次 1）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `7753631`（阶段 D）→ `5d58e54`（PRD）→ `b183b7c`（架构）→ `6ef10fd`（实现） |
| 依据 | `docs/PRD-core3.md`（验收 V1–V8）、`docs/ARCH-core3.md`（T1.1–T1.6 / R1–R12） |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL 成立、门禁 XML 0 failures / 0 errors、8 处偏离 6 处成立且可接受、2 处需 team-lead 知悉；**新增 3 项 P3 缺陷**（非阻断，路由 Engineer） |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 门禁（我自己跑的，含我的 121 条新用例） | ✅ `tests=5984 failures=0 errors=0 skipped=3` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=5862 failures=0 errors=0 skipped=2`（独立复读 XML 确认） | §1.2 |
| 环境缺口未污染仓库 | ✅ `requirements` / `package.json` 零改动；三个包版本与 `requirements.txt` 逐字一致 | §1.3 |
| 既有测试不回归 | ✅ 6 个关键文件 122 passed（含 445 行 / 151 行两个大文件） | §1.12 |
| 前端 | ✅ `vue-tsc` 干净 · `vitest` 38 文件 / 287 用例 · `vite build` 成功（`dist` 已删） | §1.13 |
| **路由判定** | **Engineer（3 项 P3，非阻断；门禁本身 NoOne）** | §3 |

`skipped` 从 2 变 3 的原因（逐条对得上）：
`tests/test_beat.py:253`（缺真书语料）+ `tests/test_era_dimension.py:276`（缺古典长篇语料）
= 与基线一致的那 2 条；第 3 条是我新增的 `xfail`
（`tests/test_qa_core3_world.py::test_r7_should_also_cover_owner_and_unit`，
用来**留痕 QA-F1**）。**没有任何一条 skipped 是新增的环境缺料。**

---

## 1. 独立验证清单与证据

### 1.1 零 DDL

```
$ git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git show --stat 6ef10fd | tail -1
 23 files changed, 3297 insertions(+), 52 deletions(-)
```

与实现者自报的「23 文件 +3297/-52」一致。世界状态落在 `AssistantMessage.payload`（JSON 列）、
原稿落在 `Generation.quality_json`（Text 列）、三态开关落在 `Project.plot_bible`（JSON 列，
`models.py:67` 既有列）——三处都无需 DDL，核实无误。

### 1.2 门禁 XML（两份，都从 XML 读，不用终端末行）

```
# 实现者那份（D:/Temp/gate-20261225-batch1.xml，时间 15:44）
tests=5862 failures=0 errors=0 skipped=2 time=1588.5s

# 我自己跑的（D:/Temp/gate-20261225-batch1-qa.xml，2026-12-25 16:51）
tests=5984 failures=0 errors=0 skipped=3 time=1341.7s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch1-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
5984 0 0 3
```

差值 `5984 - 5862 = 122` 的构成（从我的 XML 里逐 `classname` 数出来的）：

| 来源 | 用例数 |
| --- | --- |
| `tests.test_qa_core3_world` | 54（其中 1 条 `xfail` → 计 skipped） |
| `tests.test_qa_core3_theatre` | 15 |
| `backend.tests.test_qa_core3_deslop` | 52 |
| `tests.test_legacy_script_suite` | 232 → **233**（我的 `backend/tests/test_qa_core3_deslop.py` 被遗留套件当子进程又跑了一次，见 N3） |
| 合计 | **+122** |

> 我的测试**全部新增在独立文件**，没有改工程师任何一行测试，也没有改动任何源码——
> 变异体实验（§1.5）结束后 `git diff` 对已跟踪文件为空。

### 1.3 环境缺口核实（实现者 §4.1 的说法是否成立）

| 核实项 | 结论 |
| --- | --- |
| `git diff --stat 7753631..HEAD -- backend/requirements.txt frontend/package.json` | **空**：环境补齐没有改仓库文件 ✅ |
| `fastapi` 实际版本 vs `requirements.txt:2` | 0.115.0 == 0.115.0 ✅（`starlette 0.38.6`） |
| `zhconv` 实际 vs `requirements.txt:32` | 1.4.3 == 1.4.3 ✅ |
| `langgraph` 实际 vs `requirements.txt:36` | 1.2.23 == 1.2.23 ✅ |

**但要注意一个环境事实（实现者没写）**：门禁用的解释器是
`C:/Users/h'h'h/.workbuddy/binaries/python/envs/default/Scripts/python.exe`，
其中 `SQLAlchemy 2.1.4`（`requirements.txt:4` 锁 `2.0.35`）、
`pydantic 2.13.5`（`:8` 锁 `2.9.2`）**与 requirements 不一致**，是进入本批次前就存在的环境漂移。
本批次没碰这两者的用法，门禁全绿；但**换一台严格按 requirements 装的机器跑同一份代码，
需要复核这两处**（尤其是 SQLAlchemy 2.1 对 JSON 列脏判定的实现细节，见 §1.5）。

### 1.4 世界状态引擎（`play_world`，独立用例 `tests/test_qa_core3_world.py`）

逻辑判定全部**直接调纯函数**，不经 HTTP，也不复用实现者的 fixture。

| 判据 | 结果 | 我的用例 |
| --- | --- | --- |
| R1 脏数据（非对象 / kind 不在六类 / target 空 / after 非文本 / reason 非文本 / 有 op 无 qty）7 种 | ✅ 全部 `malformed` 丢弃 | `test_r1_malformed_entries_are_dropped` |
| R2–R6 未知对象（character / relationship / item / resource / rule） | ✅ 逐条 `unknown_*` | `test_r2_to_r6_unknown_targets_are_rejected` |
| cast 与卡片白名单各自生效（item 卡、faction/custom 卡、rule 卡） | ✅ | `test_r2_r3_accept_cast_members…` / `test_r4_r5_r6_accept_frozen_cards` |
| `scene` 永不校验白名单 | ✅ | `test_scene_kind_is_never_whitelisted` |
| 白名单逐回合重算（prior 里的对象为后续回合背书） | ✅ | `test_prior_objects_extend_the_whitelist_for_later_turns` |
| R7 target/after/reason 三处含秘密 | ✅ 丢弃 + 整份 payload 无秘密 | `test_r7_rejects_when_secret_is_in_target_after_or_reason` |
| R7 秘密 < 3 字不误杀 | ✅ | `test_r7_ignores_secrets_shorter_than_three_chars` |
| **R7 逐字段脱敏**（target 保留、after 抹空、reason 保留、`reject_reason` 不带 target） | ✅ | `test_r7_ledger_entry_is_redacted_field_by_field`、`test_r7_reject_reason_never_carries_the_target_or_the_secret` |
| R8 op 只对 item/resource | ✅ | `test_r8_op_only_for_item_and_resource` |
| R9 模型不能 `set`，engine/author 可以 | ✅ | `test_r9_model_cannot_set_balance_but_engine_can`、`test_author_origin_is_trusted_for_set` |
| R10 透支拒绝且余额不变（`insufficient` 带「现有 N / 尝试 M」） | ✅ | `test_r10_insufficient_keeps_balance_untouched` |
| R11 `no_prior_balance`（lose / engine-set）、`unit_mismatch`、`name_mismatch`、`balance_overflow` | ✅ | 4 条用例逐项 |
| 归零 → 保留条目 + `depleted=True`（不删除） | ✅ | `test_gain_lose_accumulate_and_zero_marks_depleted_without_deleting` |
| `owner` 交接进 ledger | ✅ | `test_owner_handover_is_allowed_and_tracked` |
| R12 >8 条截断为 8（`too_many`） | ✅ | `test_r12_more_than_eight_changes_drops_the_excess` |
| legacy 自由文本 `after` 兼容（origin=`legacy_text`，`mixed=False`） | ✅ | `test_legacy_free_text_changes_still_work_end_to_end` |
| 结构化优先（后续 legacy 只改 reason/turn_id/seq，余额不动并置 `mixed`） | ✅ | `test_structured_entry_wins_over_a_later_legacy_change` |
| 先 legacy 后结构化 → 从 0 起算只收 gain，`mixed=True` | ✅ | `test_legacy_then_structured_starts_from_zero_balance` |
| `aggregate` 纯函数 / 逐字节幂等 / 不回写输入 / 不污染 prior | ✅ | `test_aggregate_is_pure_and_byte_for_byte_idempotent`、`test_aggregate_does_not_leak_mutations…` |
| ledger 封顶 50、objects 不封顶 | ✅ | `test_ledger_is_capped_but_objects_are_not` |
| `dropped` 只含**本回合** | ✅ | `test_dropped_reports_only_the_last_turn` |
| 被拒条目不进 `objects`（只进 ledger） | ✅ | `test_rejected_entries_never_reach_objects` |
| `to_payload` / `from_payload` 无损往返 + 键集契约（§3.2.2） | ✅ | `test_payload_roundtrip_is_lossless` |
| `from_payload(None/坏版本/坏形状, fallback_turns=…)` 回落重算 | ✅ | `test_from_payload_falls_back_on_unknown_version_or_garbage` |
| `render_for_prompt` 只读 objects、超 40 条截断并记 `truncated` | ✅ | `test_render_for_prompt_only_carries_objects_and_truncates` |
| `project_public` 空状态返回 `None`（不是 `{}`）、不投影 ledger | ✅ | `test_project_public_returns_none_for_empty_state`、`…_hides_ledger_and_private_fields` |
| 继承种子不带 ledger、reason 前缀「继承自第 N 场：」、`origin=inherited`、再跑 R7 | ✅ | `test_seed_for_inherit_drops_ledger_and_rewrites_origin` 等 3 条 |
| **`aggregate(rounds, prior=seed)` 在 rounds 非空时不丢 seed**（偏离 1 的实质） | ✅ | `test_inherited_seed_survives_a_non_empty_round_list` |
| 继承来的余额在下一场可继续花（R10 用 seed 余额判透支） | ✅ | `test_inherited_balance_can_be_spent_in_the_next_scene` |
| `apply_turn` ≡ 单步 `aggregate` | ✅ | `test_apply_turn_equals_single_step_aggregate` |

### 1.5 落库时序（P1 坑）——含**变异体实验**

`routers/theatre.py` 的做法：`db.add(row)` → `db.flush()` 拿 `row.id` → 算 world → `row.payload = {**data, …}`（**新 dict**）→ `db.commit()`。

**为什么必须自己验证**：`branch()` 在 payload 缺 `world_state` 时会用 `rounds` 重算
（`routers/theatre.py:126-130`），所以**只断言 HTTP 返回值根本证明不了 UPDATE 发出去过**。
实现者自己的 `test_world_state_injected_and_item_survives_twenty_rounds` 也断言了
`tip["world_state"]["objects"]["item"]["旧船票"]`，但那条走的是同一份兜底逻辑，
**区分不了「落库了」和「没落库但重算得像」**。

我的做法：用**全新 `Session`**（新 identity map）直接 `SELECT` payload：

- `test_world_state_is_really_persisted_not_just_returned`：断言库里真有
  `payload["world_state"]`，且 `objects.item.旧船票.turn_id == row.id`（自增主键确实进了状态）、
  `turn_count == 1`、`round.dropped == []`。
- `test_dropped_changes_are_persisted_with_a_readable_reason`：`round.dropped` 也真的落库。

**变异体实验（证明这两条测试有牙齿）**：

```
# 把 row.payload = {**data, …} 换成「原地改 data 再 dict(data)」（就是 P1 那个坑）
data["round"] = {...}; data["world_state"] = {...}; row.payload = dict(data)
→ FAILED tests/test_qa_core3_theatre.py::test_world_state_is_really_persisted_not_just_returned
→ FAILED tests/test_qa_core3_theatre.py::test_dropped_changes_are_persisted_with_a_readable_reason
# 恢复后：git diff --stat -- backend/app/routers/theatre.py 为空
```

### 1.6 R7 端到端（HTTP + 库）

- `test_r7_redacts_ledger_field_by_field_end_to_end`：`rounds[].dropped[0]` 满足
  `target == "秋"`（保留）、`after == ""`（抹空）、`reason == "说漏嘴"`（保留）、
  `reject_reason` 以 `contains_secret` 开头；整份 `world_state` 里搜不到秘密串。
- `test_secret_is_not_echoed_through_the_reject_reason`：`reject_reason` 不含秘密、也不含 target。
- `test_world_state_is_injected_into_the_host_prompt_and_has_no_secret`：第二轮 HOST 的
  context 里 `world_state` 形状为 6 个 kind + `truncated`，两个座位的秘密都不在 context 里。

### 1.7 `writer_snapshot()` 的 `events[].changes`（偏离 4）

`tests/test_qa_core3_theatre.py::test_snapshot_changes_shape_is_unchanged_and_leaks_are_removed`：

| 断言 | 结果 |
| --- | --- |
| `events[i]` 键集仍为 `{round_id,event,moves,consequence,state,check,changes}`（7 键，未增未减） | ✅ |
| 不合秘密的条目**逐字相等**（dict 全等，不是被改写成别的形状） | ✅ |
| 含秘密的那条被**整条剔除**（列表长度 1） | ✅ |
| 整份快照（含 `content_hash` 以外的所有字段）搜不到秘密 | ✅ |
| 其它回合的 `changes` 不受影响 | ✅ |
| `world_state` 投影照旧追加；`ledger` 不投影；`content_hash` 两次调用相同 | ✅ |

结论：**形状不变、语义收紧**（含私密串的条目不再出门），既有 151 行测试 122 passed 全绿。

### 1.8 `catalog.locate()`（A1/A2）

| 判据 | 结果 |
| --- | --- |
| 34 条可定位规则在饱和文本上逐条**非空**（`p_para_cv` 除外） | ✅ |
| `p_para_cv` 恒 `[]`（`MEGA` / `PLAIN` 两段文本） | ✅ |
| **LOCATE-COUNT-INVARIANT**（`MEGA` 与 `PLAIN` 两段文本、逐条 35 条规则） | ✅ 见下 |
| `locate(unknown_id)` 抛 `KeyError`（fail loud） | ✅ |
| `span` 指向真实文本、命中句能在原文找到、≤160 字、按起点排序 | ✅ |
| `locate_all` 覆盖 34 条且按 `(severity, rule 序, span)` 排序 | ✅ |
| 阈值不影响不变量（`p_colon_reveal` 2 处未超标，`locate` 仍 2 条） | ✅ |
| **`flagged_sentences()` 不看阈值**（冒号阈值 3，1 处也指认） | ✅ |
| flagged 条目既有键 `label`/`sentence` + 新增 `rule_id`/`severity`/`span`/`paragraph` | ✅ |
| 去重、按顺序输出、尊重 `limit`、空文本返回 `[]` | ✅ |
| `build_report` 的 `hits`/`score`/`gaze_count` 可由 `scan()` 复算 | ✅ |
| V2 源码级：4 条旧正则与 `_label(` 已不在 `deslop_guard` 源码里；护栏用的 `_DIALOGUE_RE` / `_STRICT_RULE_IDS` 保留 | ✅ |

不变量断言的三处**刻意例外**（与 ARCH §2.1.3/§2.1.4 逐字一致，不是放宽）：
`p_para_cv`（恒 `[]`）、`o_sequence`（`count` = 不同标记数，`locate` = 全部出现处 → `>=`）、
`p_opening_repeat`（`count == 1` 时 `locate == []`）。

> 顺带修正一处我对架构的误读：`o_sequence` 的重演（同一标记出现两次）确实会让
> `len(locate) > count`，ARCH 的表格第 33 行已写明是 `>=`，实现与文档一致。

### 1.9 多轮收敛（A4/A7 双向）

`backend/tests/test_qa_core3_deslop.py`（fake provider，6 段凝视文本）：

| 分支 | 断言的 `stop_reason` | `rounds` | 正文 | `original_text` |
| --- | --- | --- | --- | --- |
| 每轮都下降（3 轮） | `max_rounds` | 3 | 已改 | 在 |
| 护栏拒绝（末轮 2 次尝试都不过） | `guard_rejected:` | 0 | **原稿** | **缺键** |
| 边际收益 < 10% | `marginal_gain` | 1 | 已改 | 在 |
| `hits < min_hits` | `below_threshold` | 0 | 原稿 | 缺键（`skipped` 可读） |
| token 估算超限 | `token_cap` | 0 | 原稿 | 缺键（**模型一次都没调**） |
| 全局 `report` | `report_only` | 0 | 原稿 | 缺键 |
| 项目级 `off` | 返回 `(text, None)` | — | 原稿 | — |
| N 轮不收敛（`max_rounds=1`） | `guard_rejected:` | 0 | 原稿 | 缺键 |

- 「护栏拒绝**不烧第 2 轮**」：`provider.calls == 2`（单轮内 2 次尝试），第 2 轮没发生 ✅
- `rounds_detail` 逐轮带 `round/before_score/after_score/applied/reason/attempt` ✅
- `info` 可 `json.dumps` 往返 ✅
- 既有契约 `rewrite` 键与 `applied` 键都在 ✅（但见 §3 的 QA-F2）

### 1.10 「还原这一段」（A6）

| 判据 | 结果 |
| --- | --- |
| 正文 + 摘要**同时**回退 | ✅ |
| `quality.deslop.restored = true` + `restored_at`；`quality` 其它键不动 | ✅ |
| `original_summary is None` → **只退正文**，不动 `summary` | ✅ |
| `text_version` 不匹配 → 409「正文已更新」，正文一个字没动 | ✅ |
| 重复还原 → 409「已经还原过」，且不再重建摘要树 | ✅ |
| 没有 `original_text` → 409「没有可还原」 | ✅ |
| 跨项目 / 不存在的 gid → 404 | ✅ |
| body 校验（`expected_text_version` 必须 64 位 hex、必填）→ 422 | ✅ |
| 触发 `rebuild_summary_tree`（恰好 1 次，project 正确） | ✅ |
| 三态开关 `GET/PUT /deslop-mode` 往 `plot_bible["deslop_mode"]` 往返；非法值 422 | ✅ |

补充核对（读代码，非测试）：`restore` 的 CAS 是**读侧 + 写侧双重**
（`routers/deslop.py:127` 读侧比对，`:151-158` `UPDATE … WHERE text=:cur AND quality_json=:raw`，
`rowcount != 1` → rollback + 409）；摘要树重建包在 `try/except` 里，失败只记 warning、不回滚正文（`:166-172`）。

### 1.11 透传（A3）

- 三个键都在时原样透传 ✅
- 老行（`None` / 空串 / `{}` / 非 JSON / 无这三键 / 值为 `None`·`[]`·字符串）→
  **键整体缺席**（`assert key not in quality`），不是 `None` 也不是 `{}` ✅
- 前端 `manuscriptReview.ts` 的「场景文风 / 文风趋势 / 文风校准」三项 check 确实读
  `implicit_ai_detection.calibration / scene_calibration / calibration_trend`（`:206-244`），
  透传一通就复活 ✅

### 1.12 既有测试不回归（定向，另附全量 XML）

```
$ pytest tests/test_theatre.py tests/test_theatre_writer_snapshot.py \
         backend/tests/test_deslop_guard.py tests/test_ai_flavor_detector.py \
         tests/test_implicit_ai_detection.py tests/test_ai_flavor_memory.py
122 passed
```

`tests/test_theatre.py`（445 → 567 行）与 `tests/test_theatre_writer_snapshot.py`（151 → 241 行）
都只**追加**，没有删改既有断言（`git diff` 抽查确认为纯追加）。

### 1.13 前端

```
$ npx vue-tsc --noEmit            # 干净，无输出
$ npx vitest run                  # Test Files 38 passed (38) / Tests 287 passed (287)
$ npx vite build                  # ✓ built in 10.62s
$ rm -rf dist                     # 已清理
```

V7（常驻元素 ≤ 1 行文字 + 1 个开关）由 `manuscriptReview.test.ts` 的源码级断言守住，
我复核了 `WritingPanel.vue`：头部只有 1 个 `data-testid="deslop-line"` 的 `<span>`
与 1 个 `data-testid="deslop-switch"` 的 `<select>`，`<header>` 内没有还原入口 ✅

---

## 2. 8 处「与架构文档不符」的逐条判定

> 判定标准：是否让 PRD 验收标准失效？是否引入回归？是否有更安全做法？

| # | 偏离 | 判定 | 理由 |
| --- | --- | --- | --- |
| 1 | §3.10 注入写法改成 `aggregate(rounds, scene=scene, prior=seed)` | **成立，必须改** ✅ | ARCH 原文 `aggregate(rounds) if rounds else world` 在 `rounds` 非空时**整体丢掉 seed**——第 2 轮起跨场继承就失效，B3 直接不成立。我的 `test_inherited_seed_survives_a_non_empty_round_list` 证明了修正后的行为 |
| 2 | §3.2.3 三个签名各加可选入参（`secrets`/`prior`/`turn_id`/`from_chapter`） | **成立，可接受** ✅ | 全部是**关键字可选**入参，老调用点零改动；R7 与 seed 血缘在原签名下确实无处传 |
| 3 | §2.2.1 要求 `_sentences()` 改薄包装，实现保持独立 | **成立，可接受** ✅ | 若改薄包装，parity 测试会退化成「同义反复」（比的是函数自己）。保留两套实现后，parity 才有证明力。代价是两份实现需同步——已由 parity 测试守住（我另加了 10 个样本的 parity 用例） |
| 4 | §3.5.3 说 `writer_snapshot` 的 `events[].changes` 不改，实现剔除了含私密串的条目 | **成立，推荐保留** ✅（需 team-lead 知悉） | 这是 8 条里唯一**改了对外投影内容**的一处。核实三点：① 形状不变（7 键、仍是 list of dict，非秘密条目**逐字相等**）② 既有 151 行测试全绿 ③ 泄漏是真的：`changes` 是该投影里**唯一没过秘密过滤**的字段（其它字段都过 `public_text`），而这份快照会直接进正文提示词。我的 `test_snapshot_changes_shape_is_unchanged_and_leaks_are_removed` 逐条验证。**残留差异**：ARCH §3.5.3 建议「`dropped` 单独走新键 `events[].dropped`」，实现没加该键（被剔条目在快照里无痕）。属可选增强，不影响验收 |
| 5 | `Span.sentence` 取「命中单元所在整句」，不是 `text[start:end]` | **成立，可接受** ✅ | 字段用途是「喂给重写提示词的标记句」（`_prompt` 会 `[label] {sentence}`），取 `text[start:end]` 会只剩「盯着」两个字，标记句失去意义。token 级规则的 `span` 仍按 ARCH 是命中单元——两边都没破坏契约 |
| 6 | §2.5/§2.6 的 L3「还原这一段」按钮未挂 | **成立，可接受** ✅ | PRD A6（P0）的验收面是「端点 + 原稿载体 + 五条要点」，UI 属 A8（P1），不在 T1.5 文件清单里。端点侧我 10 条用例全绿 |
| 7 | 另加项目级 `plot_bible["deslop_mode"]` | **成立，可接受** ✅ | 全局 `settings.deslop_mode` 无法被前端持久化（零 DDL 下没有 settings 表）。实现是**叠加**：项目级优先、回落全局，没设过则行为与改造前一致（`test_project_switch_overrides_the_global_setting` 双向验证） |
| 8 | §0-X3 说 `test_deslop_guard.py:38-40` 是「集合精确匹配」，实测是 `in` | **成立，实现者说法正确** ✅ | 逐一核对基线文件 `git show 7753631:backend/tests/test_deslop_guard.py` 第 35-40 行：`assert "凝视动作" in labels` / `assert "冒号揭示" in labels`，确实是**子集**判断。这条直接决定了 `FLAG_LABELS` 必须保留历史四个短标签——所以短标签表不是「多余兼容」，是**保住既有测试的必要条件** |

**汇总**：8 处偏离里 6 处是实现者纠正了架构/规格的错，2 处（4、7）是**主动收紧/增强**。
没有一处让 PRD 的 V1–V8 失效，没有一处引入回归。

---

## 3. 发现的问题与归属

### QA-F1 · P3 · 归属 **Engineer** · R7 未覆盖 `owner` / `unit`

- **位置**：`backend/app/generation/play_world.py:251-255`（只扫 `target`/`after`/`reason`）
  vs `backend/app/generation/theatre.py:131-141`（`_leaks_private` 扫 7 个字段，
  含 `before`/`unit`/`owner`）
- **复现**：

```python
from app.generation import play_world as pw
SCENE = {"cast": [{"name": "秋", "secret": "秋的私密"}], "engine_cards": [
    {"kind": "item", "title": "旧船票"}]}
st = pw.aggregate([{"id": 1, "changes": [
    {"kind": "item", "target": "旧船票", "after": "一张", "reason": "捡到",
     "op": "gain", "qty": 1, "unit": "张", "owner": "秋的私密"}]}],
    scene=SCENE, secrets=["秋的私密"])
pw.render_for_prompt(st)     # → after.owner == "秋的私密"，秘密进了 public["world_state"]
```

- **期望**：R7 命中（`contains_secret`）；**实际**：`accepted=True`，秘密出现在
  `public["world_state"]`（HOST 提示词，所有座位共用）。
- **影响**：中等偏低。HOST 本身看不到 secret，要触发得靠模型自己写出该串；
  且 `writer_snapshot` 侧的 `project_public` 有二次过滤（`play_world.py:722-726`），
  **正文链路是安全的**，只有文游提示词这一条路径漏。
- **为什么算缺陷而不是「超出规格」**：同一份 `seat_secret` 判据在 `theatre._leaks_private`
  里扫 7 个字段、在 `play_world` 里扫 3 个字段——同一批改动里出现两套口径，
  早晚会漂。修法一行：把 `owner`/`unit`/`before` 加进 `_validate_one` 的循环
  （`for value in (target, after, reason or "", change.get("owner"), change.get("unit"))`）。
- **留痕**：`tests/test_qa_core3_world.py::test_r7_should_also_cover_owner_and_unit`（`xfail`，non-strict）。
  修好后它会 XPASS，不会红。

### QA-F2 · P3 · 归属 **Engineer** · 「前几轮采纳 + 末轮被拒」时前端会显示成「已保留原稿」

- **位置**：`backend/app/generation/engine.py:2833`（`info["rewrite"] = last_rewrite` 取**最后一轮**）
  → `frontend/src/utils/manuscriptReview.ts:169`（`const applied = d.rewrite?.applied === true;`）
  与 `:188`（`if (rounds > 0 && d.rewrite?.applied !== true)` → state=`issue`）
- **复现**：`tests/test_qa_core3_deslop.py::test_last_round_rejection_after_adopted_rounds_keeps_rewrite_applied_false`
  （2 轮改成功、第 3 轮模型空输出被护栏拒）：

```
text         == 已改写（2 轮都采纳了）
rounds       == 2
stop_reason  == "guard_rejected:空输出"
rewrite.applied == False          # ← 因为是「最后一轮」的单轮 info
original_text   == 原稿（在，可还原）
```

  前端 `deslopLine()` 走 `applied === false` → 显示
  **「文风引擎：改写 2 轮未收敛，已保留原稿」**，而正文其实**已经被改过**、
  而且有原稿可还原。L3 的 `deslopCheck` 也会判成 `state="issue"`。
- **期望**：正文被采纳过就说「已改写 N 轮」；**实际**：说「已保留原稿」。
- **根因**：`rewrite` 这个单轮兼容键（ARCH §2.4.3 明确要求保留、且 `rewrite.applied` 是旧契约）
  在「部分采纳」场景下**表达不了聚合结果**。`rounds > 0` 才是「正文被改过」的等价信号
  （`rounds` 只在 `applied` 后才自增，见 `engine.py:2837`）。
- **修法（二选一，都不动旧契约）**：
  ① 前端两处把判据从 `d.rewrite?.applied === true` 换成 `rounds > 0`
  （`:169` 的 `applied`、`:188` 的 issue 判定）；
  ② 或在 `info` 上再加一个 `applied_rounds` / `applied_any` 字段，前端读它。
- **影响**：作者看到的状态行与事实相反，且会让作者以为「引擎白跑了」而手动去关开关——
  直接命中 PRD「作者怎么知道引擎在起作用」这个需求本身。建议本轮修（前端 2 行）。

### QA-F3 · P3（可延后）· 归属 **Engineer** · §3.5.3 的 `world_state_warning` 未实现

- **位置**：ARCH `docs/ARCH-core3.md:710`；代码里 `grep -rn world_state_warning backend` **零命中**。
- **期望**：丢弃率 > 50% 且本回合 `changes` ≥ 4 时，`public["world_state_warning"]`
  注入下一轮提示词（提示词层收敛，不阻断）。
- **判定**：PRD 需求池**没有**这一条，T1.2 的 4 条验收标准里也没有，属架构侧的实现建议。
  `dropped` 已经有可读原因（V3 达标）。**不阻断批次 1**，建议排到批次 3（B11/B12 一起）或作为 P3 挂账。

### 说明项（不归属任何一方）

- **N1**：`config.deslop_max_tokens_per_segment` 只作「超限即停手」的闸，**不进** provider 调用——
  `deslop_guard.py:243` 的 `max_tokens=131072` 是**改造前就有的硬编码**（`git show 7753631` 同样是 131072）。
  与 ARCH §2.4.2 的循环一致，且默认值恰好相等，故不构成缺陷；但若运维把该配置调到 < 默认值，
  表现是「整段不重写」而不是「按上限重写」。**建议在文档/配置注释里写明这个语义**（可选）。
- **N3**：`tests/test_legacy_script_suite.py:70-105` 的 `_PYTEST_COLLECTED` 是一份
  「已是 pytest 风格、别当子进程跑」的白名单，注释写明「新增同类文件时两边同步」。
  本批次新增/已有的 5 个 `backend/tests/*.py`（`test_ai_flavor_catalog` / `test_deslop_guard` /
  `test_deslop_rounds` / `test_deslop_restore` / 我的 `test_qa_core3_deslop`）**都没进白名单**，
  会被遗留套件当子进程再跑一次（import 完即 exit 0，**假绿**）。
  核实：工程师那份 XML 里 `test_legacy_script_suite` 有 232 条，其中就含
  `test_legacy_script_passes[backend·tests·test_deslop_rounds.py]` 等 4 条。
  **这是改造前就有的做法**（既有的 `test_deslop_guard.py` 也不在白名单里），不是本批次引入的回归；
  但既然它被写成了约定，建议下一批次顺手补齐白名单（纯白名单、零行为风险）。
- **N2**：`frontend` 里 `deslopLine()` 的 `!rounds` 分支（`rounds == 0`）会把「跑过但被护栏拒」的段
  显示成「未触发」。L3 的 `deslopCheck` 会带上护栏原因，所以信息没丢，只是 L1 一行话说得不准。
  这属于 QA-F2 同一处代码，修 QA-F2 时一并处理即可。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

诚实记录——先写后跑，第一版有 8 条红，**全部是我自己的断言写错**，源码是对的：

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| 以为「有 op 无 qty」会先撞 `op_only_for_item_resource` | 该用例的 kind=character 才那样；改回 item 后确实 `malformed` | 改用例输入 |
| 以为 `op="set"`（模型来源）会撞 `no_prior_balance` | 先撞 R9 `model_cannot_set_balance`（顺序正确） | 拆成两条断言 |
| 道具清点段用「一张纸、两把刀、三枚」 | `_ITEM_PATTERN` 的后缀 `[^，。！？；\n]{0,8}` 会吞掉顿号后内容 → 只有 1 个量词；**逗号**分隔才成立 | 改用「，」 |
| 断言 `flagged_sentences` 只返回 1 条 | 同一句同时命中的 `p_gaze`/`p_colon_reveal`/`p_punct` 都该出现（这正是「不看阈值」的表现） | 改成「必须包含 p_colon_reveal」 |
| 用 `"_label(" not in source` | `flag_label(` 里含该子串 | 改正则 `^def _label\b` |
| token 闸文本不够长 | `_segment_tokens = (正文 + 标记句) × 2.2`，240 段只有 ~3.9k | 加到 720 段 |
| 密度类规则以为密度低就不超标 | `p_gaze` 在极短文本里 1 次即 41.7/千 ≥ 2.5 | 只断言 `count`/`locate` 一致性 |
| 重复还原用旧 `text_version` | 端点先校验版本（step 2）再查 `restored`（step 4）→ 拿到的是「正文已更新」 | 第二次用刷新后的版本 |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（只有 3 个新增测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_core3_world.py` | 54 条（1 xfail）：R1–R12 / 数量运算边界 / legacy 兼容 / 幂等 / 投影 / 继承 / 序列化 |
| `tests/test_qa_core3_theatre.py` | 15 条：落库真伪（含变异体验证）/ 注入 / R7 端到端 / 继承 / `writer_snapshot` 形状与秘密隔离 |
| `backend/tests/test_qa_core3_deslop.py` | 52 条：locate 契约与 LOCATE-COUNT-INVARIANT / parity / `flagged_sentences` 不看阈值 / 多轮收敛 8 个分支 / 还原 10 条 / 透传 |
| `docs/QA-core3-batch1.md` | 本文件（`git add -f`，`docs/*` 被 `.gitignore:115` 忽略） |

门禁 XML 证据：`D:/Temp/gate-20261225-batch1-qa.xml`。
