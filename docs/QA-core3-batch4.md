# QA 验证报告：三项核心能力 · 批次 4（大纲两段式提案态 + 收口）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `7d31484`（批次 4）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `cc46cca`（批次 3 QA）→ `e937cbd`（批次 3） |
| 依据 | `docs/ARCH-core3.md` §4（C1–C6）/ §4.5.3；`docs/PRD-core3.md` §4；`docs/QA-core3-batch2.md`/`batch3.md` |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL、门禁 0 failures / 0 errors、V1–V6 全部成立、四道闸无绕过、既有 agent 流程无回归；**未发现 P0–P3 缺陷**；2 条 P4 观察项 + 3 条口径说明 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 门禁（我跑的，含我的 51 条） | ✅ `tests=6248 failures=0 errors=0 skipped=3` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=6197 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| `+31` 的构成 | ✅ 逐 `classname` 核：`tests.test_outline_proposal` **31**，其余类数与批次 3 一致 | §1.2 |
| V1 第一段只有简介 + 分卷走向 | ✅ `Proposal` 只有 3 键；`timeline`/`chapters`/`characters` 一律拒（含卷内多余字段） | §1.3 |
| V2 整份 ≤ 800 字且**不含卷名** | ✅ 800 通过 / 801 拒；同一份「加上卷名就超 800」仍通过 | §1.3 |
| V3 确认前不写 `outline` / `story_active` | ✅ 建提案、改一改 ×2、手改、拒绝 五个动作后查库都不变 | §1.5 |
| V4 偷跑 → 重试一次 → 截断 + 提示 | ✅ 三条分支（首轮干净 / 重试干净 / 两轮都脏）+ 截断后仍是合法提案 | §1.4 |
| V5 确认后不再调 `architecture` | ✅ 双向：预置 → roles 里没有 architecture；对照组 → 有 | §1.8 |
| V6 改一改多轮仍是提案态 | ✅ 链 `root → 2 → 3`，旧版 `superseded`，新版仍 `pending` | §1.6 |
| 闸 4 在 agent 路径**不可绕过** | ✅ agent 路径同样跑 `parse_proposal` + `scan_detail_leak`，违规 **422 且不落库**（更严：不截断） | §1.7 |
| `to_architecture()` 确定性 | ✅ 两次调用相等 + 过 `Architecture` 校验 + 时间线骨架规则 | §1.9 |
| `action_proposals` 五张表同步 | ✅ 模块级 5 条 assert 通过（import 即验）；`plan_outline` 仍在同一元组里 | §1.10 |
| 前端 | ✅ `vue-tsc` 干净 · `vitest` **45 文件 / 334 用例** · `vite build` 成功（`dist` 已删） | §1.11 |
| 既有测试不回归 | ✅ 9 个关键文件 **207 passed**；`plan_outline` / `story_plan_pipeline` / `agent_contracts` 全绿 | §1.12 |
| B3-O1（上批次观察项） | ✅ docstring 改对，行为一行未改 | §1.13 |
| **路由判定** | **NoOne（无源码缺陷）**；2 条 P4 观察项见 §3 | §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL 与提交规模

```
$ git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git show --stat --oneline 7d31484 | tail -1
 15 files changed, 1706 insertions(+), 12 deletions(-)
```

与实现者自报一致。提案落 `AssistantMessage(kind="outline_proposal")`（`kind String(32)`，
新 kind 16 字符）；`OutlineRun.result_json` 是既有列（既有 `OutlineRun` 表）。
**`payload` 字段另加 5 个留痕键（`accepted_at`/`accepted_mode`/`edited_at`/`superseded_at`/`rejected_at`）
只需 JSON 列，零迁移。**

### 1.2 门禁 XML 与 `+31`

```
# 实现者那份（D:/Temp/gate-20261225-batch4.xml）
tests=6197 failures=0 errors=0 skipped=2 time=1447.5s

# 我自己跑的（D:/Temp/gate-20261225-batch4-qa.xml，2026-12-25 21:51）
tests=6248 failures=0 errors=0 skipped=3 time=1418.3s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch4-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6248 0 0 3
```

`6248 - 6197 = 51` = 我的 `tests/test_qa_core3_batch4.py`（51 条，逐 `classname` 已核）；
`tests.test_legacy_script_suite` 仍是 228。

**`skipped` 2 → 3 的原因**：第 3 条是我故意留的 `xfail`
（`test_repeat_accept_while_the_deep_job_is_in_flight`，留痕 B4-O1）；前 2 条仍是
`test_beat` / `test_era_dimension` 缺语料（与基线一致）。**无新增环境缺料。**

`6197 - 6166 = 31` = `tests/test_outline_proposal.py`（逐 `classname` 数：**31**）；
`tests.test_legacy_script_suite` 仍是 **228**（我上批次补的白名单生效，本批次没动）。

### 1.3 闸 1 / 闸 2（V1 / V2）

| 判据 | 结果 |
| --- | --- |
| `Proposal` 出参恰好 3 键 `{answer, overview, volumes}`；`overview` 3 键；每卷 5 键 | ✅ `test_gate1_accepts_exactly_three_keys` |
| 多带 `timeline` / `chapters` / `characters` → 拒；卷内多带 `events` → 拒 | ✅ `test_gate1_rejects_any_extra_or_missing_shape` / `…_inside_a_volume` |
| `synopsis` 400 通过 / 401 拒 | ✅ `test_gate2_synopsis_cap_is_four_hundred` |
| `premise` / `ending` 走共享 `Line`（600）：500 通过 / 601 拒 | ✅ `test_gate2_premise_and_ending_keep_the_shared_line_limit` |
| `goal`/`turn` 60 通过 / 61 拒 | ✅ `test_gate2_volume_text_cap_is_sixty` |
| 9 卷 → 拒（上限 8） | ✅ `test_gate2_at_most_eight_volumes` |
| **整份 800 通过 / 801 拒，且卷名不计入**（同一份 + 卷名 > 800 仍通过） | ✅ `test_gate2_total_cap_800_and_titles_are_excluded` |
| 分卷从 1 连续 / 不留空 / 不重叠 / 全书 ≥ 2 章 四类非法全拒 | ✅ `test_volume_boundaries_are_continuous_from_one_and_end_at_two_plus` |

### 1.4 闸 4（V4）：双向 + 截断后仍可用

| 判据 | 结果 |
| --- | --- |
| 7 种章级标记（「第 3 章」/埋设/伏笔/回收/时间线/出场章/章纲）都能被 `scan_detail_leak` 抓到，且报出**字段名** | ✅ `test_gate4_marks_are_detected` |
| 卷名带「第1章 到第3章」**不算**越界（只扫正文那几段） | ✅ `test_gate4_does_not_scan_volume_titles` |
| 六段正文（answer/premise/synopsis/ending/goal/turn）逐段都扫 | ✅ `test_gate4_scans_every_text_field_but_not_the_titles` |
| 截断后：`scan_detail_leak == []`、`answer` 含 `（细节已略去）` 与 `⚠️…已截断`、对象仍是**合法 `Proposal`**（能落库）、字数仍 ≤ 800 | ✅ `test_gate4_truncate_is_still_a_valid_proposal_with_a_notice` |
| 首轮干净 → 1 次调用、`truncated=False` | ✅ `test_generate_accepts_a_clean_first_reply` |
| 首轮脏 + 重试干净 → 2 次调用、采纳干净那版 | ✅ `test_generate_retries_once_and_accepts_a_clean_second_reply` |
| 两轮都脏 → 2 次调用、`truncated=True`、`note` 可读、`violations` 记着 | ✅ `test_generate_truncates_when_the_retry_is_still_dirty` |
| 模型不给 JSON / 不给回复 → `ValueError`（不静默返回空提案） | ✅ `test_generate_raises_when_the_model_never_returns_json` |

### 1.5 V3：确认前一个字都不写

`test_v3_creating_and_revising_never_touches_outline_or_story_active` 在**每个动作之后**
都查库断言 `project.outline` 与 `story_active` 行数不变：建提案 → 改一改 → 手改（PUT）→ 拒绝。
（`_outline_state()` 直接读 `Project.outline` 与 `AssistantMessage(kind="story_active")` 行数。）

### 1.6 V6：改一改多轮仍是提案态

`test_v6_revise_chain_keeps_superseded_parent_link`：`root → 2 → 3`，`parent_proposal_id`
逐级串起，`root`/`2` 都 `superseded`、`3` 仍 `pending`；新提案仍**只有** `premise/synopsis/ending`
（没夹带细则）。`test_edit_validates_and_keeps_pending`：作者手改后仍 `pending`、
`answer` 不被手改覆盖、非法内容（60 字上限、章级细节）422。

### 1.7 端点契约与两条 POST 路径（偏离 1 —— **闸 4 不会被绕过**）

路由表实测 6 条（`GET`/`POST` 集合、`accept`/`revise`/`reject`/`PUT`）：

```
['GET']  /api/projects/{pid}/outline-proposals
['POST'] /api/projects/{pid}/outline-proposals
['POST'] /api/projects/{pid}/outline-proposals/{oid}/accept
['POST'] /api/projects/{pid}/outline-proposals/{oid}/revise
['POST'] /api/projects/{pid}/outline-proposals/{oid}/reject
['PUT']  /api/projects/{pid}/outline-proposals/{oid}
```

**你特别要我审的第 1 条**：agent 路径（`{answer, overview, volumes}` 齐全）与 HTTP 路径共用
`POST`，会不会把闸 4 绕过去？——**不会**，而且更严：

| 路径 | 闸 2（字数） | 闸 4（细节） | 落库 |
| --- | --- | --- | --- |
| HTTP（只给 `message`） | 走 `parse_proposal` | 完整版：重试一次 → 截断 + 提示 | 落库（`source="http"`） |
| agent（给 `answer/overview/volumes`） | **同一个 `parse_proposal`**（我验了 1200 字 → 422） | 降级版：**直接 422 拒绝建卡**（不截断） | **不落库** |

我的用例 `test_agent_side_path_validates_instead_of_calling_the_model` 断言：
agent 路径**不调模型**（`provider.chat.call_count` 不变）、干净 → 200 且 `source="agent"`、
`status="pending"`；含章级细节 → **422** 且库里**只有**那条干净提案（违规那条根本没落库）。
`test_agent_side_path_still_enforces_schema_and_total_chars` 补了闸 2 也生效。

其它端点契约（都是我自己写的断言）：

| 判据 | 结果 |
| --- | --- |
| `POST` 幂等（同 `request_id` 同 body → 同 id）；同 `request_id` 换 body → **409** | ✅ |
| `accept` 的 `base_fingerprint` 不符 → 409；**作品资料在确认前被改**（作者手改 outline）→ 409「过期」 | ✅ |
| 已处理（accepted）→ 再 accept / PUT / revise → 409 | ✅ |
| `accept deep=true`：建 `OutlineRun`（`result_json.proposal_id == 提案 id`）、`request` 里**没有** `proposal_id`（`Turn` 是 `extra=forbid`）、后台任务被排、提案**仍 `pending`**、`outline` 未动 | ✅ |
| `accept deep=false`：`project.outline` 写成 4 条（含卷名与章区间）、`status="accepted"`、不排 job | ✅ |
| 项目隔离：`/projects/2/...` 读不到项目 1 的提案（列表空）、`reject`/`PUT` → 404；不存在的项目 → 404 | ✅ 4 条 |
| 写操作同源闸：跨站 `Sec-Fetch-Site: cross-site` → 403（POST/accept/reject） | ✅ |

### 1.8 V5：确认后不再调 architecture（**双向**）

`test_v5_preset_architecture_skips_the_architecture_phase` / `…_control_without_preset_does_call_architecture`：
把 `pipeline._phase` 换成记录 role 的假实现，预置 `artifacts["architecture"] = to_architecture(proposal)` 时
`roles` 里**没有** `architecture`（其余阶段照跑），不预置时**有** `architecture`。
—— 预置那份正是 `to_architecture()` 的真实产物（不是我手搓的 dict）。

### 1.9 `to_architecture()`：确定性 + 过校验 + 骨架规则

| 判据 | 结果 |
| --- | --- |
| 同输入两次相等、重新解析提案后再算也相等 | ✅ `test_to_architecture_is_deterministic_and_valid` |
| 产出能过 `story.Architecture.model_validate`；`timeline >= 2`；章节号严格递增、首章 1、末章 == 末卷 `end` | ✅ 同上 |
| 末卷 `start == end`（末章已有事件）→ **不**追加收束事件：`[1, 4]` | ✅ `test_to_architecture_only_appends_the_closing_event_when_needed` |
| 末卷 `start ← end` 跨章（`4→7`）→ 追加收束事件 `[1, 4, 7]`，其 `event == overview.ending` | ✅ 同上 |
| 单卷提案（1–4）仍产出 2 个事件 `[1, 4]` | ✅ `test_single_volume_proposal_still_yields_two_events` |
| 落库侧 `synthesized_timeline=True`（两条路径都写） | ✅（`test_exec_propose_outline_creates_a_pending_proposal_only`） |

### 1.10 agent 工具侧（C2）+ 偏离 5（**你特别要我审的第 5 条**）

| 判据 | 结果 |
| --- | --- |
| 模块级 5 条 assert（`PRECONDITIONS`/`EXECUTORS`/`ACTION_ENDPOINTS`/`ALLOWED_TRANSITIONS`/`RISK_LEVELS` 与 `ACTION_KINDS` 同步）在 import 时通过 | ✅（我的用例直接 import 即验；实现记录说「三条」，实际是 5 条，仅表述差异） |
| `propose_outline` 在 `ACTION_KINDS`/`PRECONDITIONS`/`EXECUTORS`/`ACTION_ENDPOINTS` 四张表都在，端点以 `/outline-proposals` 结尾 | ✅ `test_action_tables_are_in_sync_for_propose_outline` |
| `STEP_WRITE_KINDS["write_body"]` 同时保留 `plan_outline`（既有动作**没被顶掉**） | ✅ 同上 |
| `build_action_body('propose_outline', …)`：4 个键；`answer`/`overview`/`volumes` 任一为空 → `ActionProposalError` | ✅ `test_build_action_body_for_propose_outline` |
| `_exec_propose_outline`：只落 `outline_proposal` 行（`pending`/`source=agent`/`synthesized_timeline=True`）、**不写 `project.outline`** | ✅ `test_exec_propose_outline_creates_a_pending_proposal_only` |
| `_exec_propose_outline` 遇章级细节 → `ActionProposalError` 且**一行都不落** | ✅ `test_exec_propose_outline_refuses_detail_leak_without_creating_a_row` |
| `_precondition_propose_outline`：仓库里挂上 `pending` 提案后 digest 变化（前提失效 → 不允许再提第二份） | ✅ `test_precondition_propose_outline_tracks_pending_proposals` |

**偏离 5（改 `workflow.py` / `workflow_stages.py`）会不会影响既有流程**——我逐个查了消费者：

- `STEP_WRITE_KINDS` 的唯一读者是 `registry._impl_propose_action`（`registry.py:2046`
  `allowed = STEP_WRITE_KINDS.get(current, ())`）→ **只读不写**的允许清单，**加项只会放宽**；
  现有动作一个没删。实测 `STEP_WRITE_KINDS["write_body"]` 里 `plan_outline`/`extend_plan`/
  `replan_timeline`/`invoke_generation` 都还在。
- 既有测试的断言方式：`tests/test_action_proposals.py:490` 用 `in`（子集）；
  `tests/test_closed_loop_actions.py:109-115` 只精确断言 `review_body`/`repair`/`derived_rebuild`/
  `unlock` 四个**不含 `write_body`** 的元组 → 加项不触及。
- `workflow_stages` 的 `actions` 是给 UI 的「这一步可以提哪些动作」，两处都只是**在列表前部插入**
  `propose_outline`，既有条目原样保留。
- 回归：`tests/test_action_proposals.py` + `test_agent_contracts.py` + `test_closed_loop_actions.py`
  + `test_story_plan*.py` + `test_outline_room.py` 一起跑 **207 passed**（§1.12）。

### 1.11 前端

```
$ npx vue-tsc --noEmit     # 干净
$ npx vitest run           # Test Files 45 passed (45) / Tests 334 passed (334)
$ npx vite build           # ✓ built in 15.06s
$ rm -rf dist              # 已清理
```

实现者自报 44 文件 / 329 用例；差值是**我的 5 条**（329 + 5 = 334）✅ 自洽。

我的 5 条（`frontend/tests/vitest/qaBatch4.test.ts`）：面板 4 个动作齐全且**只在有提案时渲染**
（`v-if="proposals.length"` + `data-testid="outline-proposals"`）；U3 的诚实标注与
「模型越界，已截断」都在 UI 上；四个状态都有中文标签；提案面板只调提案端点
（不出现 `saveOutline`/`patchProject`）；客户端 6 个封装路径与后端路由一致，
`accept` 带 `base_fingerprint`、`revise` 带 `request_id`；类型里**没有** `timeline`/`chapters`/
`characters`/`relationships` 字段（`synthesized_timeline` 是布尔标注，不算）。

### 1.12 既有测试不回归（定向）

```
$ pytest tests/test_story_plan.py tests/test_story_plan_pipeline.py tests/test_outline_room.py \
         tests/test_action_proposals.py tests/test_agent_contracts.py tests/test_repetition_wiring.py \
         tests/test_closed_loop_actions.py tests/test_outline_proposal.py tests/test_qa_core3_batch4.py
207 passed, 1 xfailed
```

`plan_outline` 语义未改（`git diff` 里 `plan_outline` 相关行零改动；`ACTION_ENDPOINTS`/`PRECONDITIONS`
里它的条目原样）。`DeepTurn` 只**追加**了可选 `proposal_id`，且 `request_data`/`signature`
都 `exclude` 它（我在 `test_accept_deep_enqueues…` 里断言了 `payload["request"]` 里没有该键）。

### 1.13 B3-O1 复核（上批次观察项）

`rulesets/tabletop.py::growth_change` 的 docstring 已改成
「返回 `None` 的条件是『这一轮没有成长』：检定失败、或没有技能……技能已封顶时本函数仍会返回补丁，
是否真的写回由调用方比对 `grown.skills != state.skills` 决定」，**代码一行未改**
（我的 `test_b3_o1_docstring_fixed_and_behaviour_untouched` 同时断言 docstring 与行为）。
✅ 观察项关闭。

---

## 2. 7 处「与架构不符」的逐条判定

| # | 偏离 | 判定 | 理由 |
| --- | --- | --- | --- |
| 1 | `POST /outline-proposals` 同时接受 `{answer, overview, volumes}` | **成立，可接受** ✅ | `ACTION_ENDPOINTS['propose_outline']` 指向的就是这个端点，agent 已经产出提案，让服务端重生成等于把 agent 的版本扔掉。**闸 4 没被绕过**：agent 路径走同一 `parse_proposal`（闸 1/2 同样生效）+ `scan_detail_leak`，且比 HTTP 路径**更严**（直接 422 不建卡，不截断）。我另核了「违规那条不落库」与「不调模型」两点 |
| 2 | `accept` 后不立刻置 `accepted`，等深入构造成功才置 | **成立，必须** ✅ | 立刻置会让「job 失败」留下一个已 accepted 却没有总纲的提案，作者无法重试。代价见 **B4-O1**（job 在飞时重复 accept 拦不住）——我判断这个代价可接受，且给出了一行修法建议 |
| 3 | §4.4.3 那行 `Proposal.model_validate({k: row.payload[k] …} \| {...})` 是笔误 | **成立** ✅ | 架构那行同一个 dict 字面量里 `answer` 出现两次（后者覆盖前者），是笔误；实现直接给三个键，等价且可读 |
| 4 | 闸 4 截断改成**逐字段抹掉**违规片段，不整条置空 | **成立，必须** ✅ | 整条置空会撞 `synopsis`/`goal` 的 `min_length=1` → 提案根本落不了库；逐字段抹掉同样「不静默放行」（我验了 `scan == []` + 提示 + 仍是合法对象） |
| 5 | 另加 `workflow.STEP_WRITE_KINDS` / `workflow_stages.actions` | **成立，必须** ✅ | 不加，`registry._impl_propose_action` 会按 `STEP_WRITE_KINDS[current]` 永远回「当前这一步不能提」。**对既有流程无影响**：读者只读、加项只放宽、既有条目全在、既有断言用 `in` 或不含 `write_body`；207 passed 见 §1.12 |
| 6 | `accept` 重复调用定 409 | **成立，可接受** ✅ | 与 `revise`/`reject` 的「已处理就 409」一致；缺点只在「深构造在飞」的窗口内不生效（§3 B4-O1） |
| 7 | `payload` 另加 5 个留痕字段 | **成立，可接受** ✅ | 只增不改；`_out()` 未把它们全暴露给前端，属审计用途。零 DDL（JSON 列） |

---

## 3. 发现的问题与归属

**批次 4 未发现 P0–P3 源码缺陷。** 2 条 P4 观察（不阻断）+ 3 条口径说明。

### B4-O1 · P4 · 可选 · 深入构造**在飞**时重复 `accept` 会排第二个 job

- **位置**：`backend/app/routers/outline_proposal.py:265-266`（只判 `status != "pending"`）
  × `backend/app/routers/story_plan.py:813-820`（成功后才置 `accepted`）。
- **复现**：`tests/test_qa_core3_batch4.py::test_repeat_accept_while_the_deep_job_is_in_flight`
  （`xfail`，non-strict）。把后台 job 换成 no-op（模拟「job 还在队列里」），连发两次
  `accept {deep: true}` → 两次都 200，库里出现 **两个 `OutlineRun`**。
- **期望**：第二次 409（或复用已有的 pending run）；**实际**：两个 job 都排上了。
- **为什么是 P4 而不是 P3**：① 只在「job 未完成」的窗口内可复现（正常路径下第一次 accept 就会
  把 job 跑完，第二次自然 409 —— 我的另一条用例 `test_accept_checks_fingerprint_and_status` 验了）；
  ② 后果是多跑一次深入构造（多花钱/多等），不写坏数据（第二次 job 成功后会把提案置
  `accepted`，两条结果都是合法总纲）；③ 它是偏离 2（延后置 accepted）的直接代价，取舍本身是对的。
- **建议**（可选，一行）：`accept` 里先查「本提案是否已有 `status="pending"` 且 `result_json`
  带同一 `proposal_id` 的 `OutlineRun`」→ 直接返回那个 job（幂等），或 409。

### B4-O2 · P4 · `generate()` 成功返回时 `violations` 仍是首轮的值

- **位置**：`backend/app/generation/outline_proposal.py:217-220`
  （成功分支 `return proposal, info` 前没有把 `info["violations"]` 清空，它在上一轮被赋过值）。
- **复现**：`test_generate_retries_once_and_accepts_a_clean_second_reply`：首轮「第 3 章」违规、
  重试干净 → 返回的提案是干净的（`truncated=False`），但 `info["violations"] == ['volumes[0].goal：第 3 章']`
  → 落库 payload 里 `violations` 非空而 `truncated=false`。
- **影响**：**零用户可见**（前端只读 `truncated`，我查了 `StoryPlanView.vue` 全文没有 `violations`）；
  属 payload 语义含混（读侧若把非空 violations 当「这份提案有问题」会误判）。
- **建议**（可选，一行）：成功返回前 `info["violations"] = []`；**或在字段注释里写明**
  「这是最近一次未通过的违规记录，与 `truncated` 无必然关系」。倾向后者——它其实是有效审计信息。

### 观察项（口径说明，不归属）

- **B4-O3**：`to_architecture()` 追加收束事件的条件是「末卷 `start != end`」（即末章尚无事件）。
  我用 `start == end` 的末卷验了「该加才加」，用 `4→7` 验了「该加就加」。语义与 ARCH §4.4.1
  的「每卷起始章一个 Event + 末章收束」一致，记录备查。
- **B4-O4**：实现记录写「`action_proposals` 三条模块级 assert」，实际模块里有 **5 条**
  （`ALLOWED_TRANSITIONS` / `PRECONDITIONS` / `EXECUTORS` / `ACTION_ENDPOINTS` / `RISK_LEVELS`）。
  仅文档表述差异，5 条都在 import 时通过。
- **B4-O5**：`DeepTurn.proposal_id` 从 `request_data` 与 `signature` 双处 `exclude`
  （`story_plan.py:927-930`）——这是**必须**的（`Turn` 是 `extra=forbid`，多一个键会让 job 内的
  `Turn.model_validate` 直接炸）。我断言了 `payload["request"]` 里没有它。**这条是「实现对了」而不是问题，
  记在这里是因为它是本批次最容易踩空的一处。**

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| 以为 `premise`/`ending` 也有 400 字上限 | 只有 `synopsis` 收紧到 400；`premise`/`ending` 走共享 `Line`（600） | 拆成两条用例，并把 600 的上限也验证 |
| 以为 `generate` 成功时 `violations` 会被清空 | 它保留上一轮值（由此发现 B4-O2） | 改成断言现状 + 记观察项 |
| 把 `Architecture.timeline` 当 dict 下标 | `model_validate` 后是 `Event` 对象 | 改 `event.chapter` |
| 以为末卷 `4→5` 就「不需要收束事件」 | 条件是「末章是否已有事件」：`4→5` 末章 5 没有事件 → 会补；`4→4` 才不补 | 改用 `start == end` 的末卷 |
| `accept` 返回的 job 取 `["id"]` | 字段是 `job_id` | 改键名 |
| 假 `_phase` 对审读阶段返回 `{}` | pipeline 后面要 `artifacts[role]["findings"]` | 返回 `{"findings": []}` |
| V5 里断言 `"characters" in seen` | `characters/relationships/threads` 在 artifacts 里已预置 → 不走 `_phase` | 改断言「有审读阶段、没有 architecture」 |
| 前端类型断言 `not.toContain("timeline")` | 撞到 `synthesized_timeline` 这个布尔标注 | 改成正则匹配「顶层字段行」 |
| 前端 `reviseOutlineProposal` 的窗口 220 字符太窄 | 请求体在 ~250 字符外 | 放宽到 400 |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（只有我新增的 2 个测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_core3_batch4.py` | 51 条（1 xfail）：闸 1/2/4 逐条、`generate` 三分支与异常、`to_architecture` 确定性与骨架规则、6 端点与两条 POST 路径、幂等/签名/过期/重复 accept/项目隔离/同源闸、V3 五个动作后查库、V6 改一改链、V5 双向、agent 侧 4 张表 + `build_action_body` + `_exec_` 落库与拒建卡 + 前提 digest、B3-O1 复核 |
| `frontend/tests/vitest/qaBatch4.test.ts` | 5 条：面板四动作与条件渲染、U3 标注与截断提示、状态标签、只调提案端点、6 个客户端封装与类型契约 |
| `docs/QA-core3-batch4.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261225-batch4-qa.xml`。
