# 实现记录：三项核心能力 · 批次 4（大纲两段式 + 收口门禁）

| 项 | 值 |
| --- | --- |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `cc46cca`（QA 批次 3） |
| 实现规格 | `docs/ARCH-core3.md` §4（T4.1 / T4.2） |
| 零 DDL | `git diff --stat backend/app/models.py backend/app/db.py` **为空** |

---

## 0. 改动文件

| 任务 | 文件 |
| --- | --- |
| **T4.1** 大纲两段式（C1–C6） | **新** `backend/app/generation/outline_proposal.py`；**新** `backend/app/routers/outline_proposal.py`；`backend/app/agents/action_proposals.py`（5 张表 + `_pending_proposal_ids`）；`backend/app/agents/registry.py`（enum + 3 个参数 + 透传）；`backend/app/agents/workflow.py` / `workflow_stages.py`（`propose_outline` 可用性）；`backend/app/routers/story_plan.py`（`DeepTurn.proposal_id` + 注入 `artifacts["architecture"]`）；`backend/app/main.py`（注册路由）；**新** `tests/test_outline_proposal.py`（31 条）；`frontend/src/api/types.ts` / `client.ts`、`frontend/src/views/StoryPlanView.vue`、**新** `frontend/tests/vitest/outlineProposal.test.ts` |
| **B3-O1**（QA 批次 3 观察项） | `backend/app/generation/rulesets/tabletop.py`（`growth_change()` docstring 改对，行为不变） |
| **T4.2** 门禁 | 见 §5 |

---

## 1. 四道闸（C1）

| 闸 | 实现 | 测试 |
| --- | --- | --- |
| **1 schema** | `Proposal(StrictRequest)`（`extra="forbid"`），只接受 `answer`/`overview`/`volumes` | `test_gate1_rejects_unknown_fields` |
| **2 字数** | `synopsis ≤ 400`、`goal`/`turn ≤ 60`、卷数 ≤ 8；整份 ≤ 800（U7 口径，**不含 title**） | `test_gate2_per_field_limits` / `test_gate2_total_chars_excludes_titles` |
| **3 提示词** | `SYSTEM` 明确「只出全书简介与分卷走向」，并逐条列出「不写章号级事件 / 不写伏笔埋设与回收 / 不写时间线」 | `test_gate3_system_prompt_forbids_chapter_detail` |
| **4 后置校验** | `_DETAIL_MARKS` 扫 `answer`/`premise`/`synopsis`/`ending`/各卷 `goal`/`turn`（**不扫 title**）→ 带原因重试一次 → 仍违规**截断 + 提示** | `test_gate4_*`（含双向：干净重试被采纳） |

- `Proposal.contiguous`：分卷从 1 连续、不重叠、不留空，且 `last >= 2`（`to_architecture()` 的硬约束）。
- 截断语义：违规片段替换成「（细节已略去）」，`answer` 末尾追加
  「⚠️ 模型本轮越界写了章级细节，已截断」，`info["truncated"] = True`——**不静默放行**。

---

## 2. 落库与三动作（C3 / C4）

- 落 `AssistantMessage(kind="outline_proposal", dedupe_key="outline-proposal:<request_id>")`。
- **V3**：确认前**不写** `project.outline`、**不写** `story_active`（测试查库断言）。
- 六个端点（`/api/projects/{pid}/outline-proposals`）：
  `POST`（出提案）/ `GET`（历史）/ `POST {id}/accept` / `POST {id}/revise` /
  `POST {id}/reject` / `PUT {id}`（作者手改，Q6）。
- `POST` 两条路径：
  - `{request_id, message}` → 服务端调模型（闸 4 完整版）；
  - `{request_id, answer, overview, volumes}` → **agent 已产出**，服务端只校验
    （闸 4 降级，ARCH §4.5.3）：`parse_proposal` + `scan_detail_leak`，
    违规则 **422 拒绝建卡**并把 violations 回灌。
- `accept`：`deep=true` 建 `OutlineRun`（`result_json` 带 `proposal_id`）并排 job；
  `deep=false` 走快速粗纲（把分卷走向写成 `project.outline` 条目）。
  `base_fingerprint` 不符 → 409。
- `revise`：旧提案 `superseded`，新提案 `parent_proposal_id=旧 id`，**仍 `pending`**（V6）。

---

## 3. 深入态衔接（C5，V5）

- `DeepTurn` 新增可选 `proposal_id`；`request_data` 与 `signature` 都 **exclude** 它
  （`Turn` 是 `extra="forbid"`，多一个键会让 job 里的 `Turn.model_validate` 直接炸）。
- `run_deep_story_plan_job()` 在**算完 `context_key` 之后**注入
  `artifacts["architecture"] = to_architecture(proposal)`；pipeline 的
  `if "architecture" not in artifacts` 分支天然跳过模型调用。
- `to_architecture()` 确定性合成时间线（每卷起始章一个 Event + 末章收束），
  通过 `Architecture` 校验；`payload["synthesized_timeline"] = True`，
  UI 上写明「时间线骨架由分卷走向自动生成，深入构造时会被细化」（U3）。
- **V5 双向测试**：预置 `architecture` → `_phase` 的 roles 里没有 `architecture`；
  不预置（对照组）→ 有。证明不是假绿。

---

## 4. agent 工具侧（C2）

- `ACTION_KINDS` / `PRECONDITIONS` / `EXECUTORS` / `ACTION_ENDPOINTS` /
  `build_action_body` 五张表各加一项 `propose_outline`（三条模块级 assert 通过）。
- `_precondition_propose_outline`：与 `plan_outline` 同源 + 追加
  「没有 pending 的提案」（`_pending_proposal_ids`）。
- `_exec_propose_outline`：只落 `outline_proposal` 行（`status=pending`），
  不写 `project.outline` / `story_active`；闸 4 降级校验。
- `registry.py`：`propose_action.kind` enum 加 `propose_outline`，
  参数 schema 加 `answer` / `overview` / `volumes`，`_impl_propose_action` 透传。
- `workflow.STEP_WRITE_KINDS['write_body']` 与 `workflow_stages` 的 outline 阶段
  `actions` 加 `propose_outline`（否则工具会被「当前这一步不能提」挡掉）。
- `plan_outline` 语义一行未改。

---

## 5. 门禁（T4.2）

**报数（只从 XML 读）**：`5766 口径 · HEAD cc46cca + 本批次改动 · tests=6197 failures=0 errors=0 skipped=2`

```
python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch4.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
# → 6197 0 0 2
```

- 基线 6166（QA 批次 3）→ **6197**（+31）：`tests/test_outline_proposal.py` 31 条。
- 2 条 skipped 与基线一致（`test_beat` / `test_era_dimension` 缺语料），非缺陷。
- 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` **输出为空**。
- 前端：`npx vue-tsc --noEmit` 干净；`npx vitest run` **44 文件 / 329 用例全绿**
  （新增 `outlineProposal.test.ts` 3 条）；`npx vite build` 成功（`dist` 用完即删）。
- 未 `git push`。

### 5.1 环境

沿用批次 1 已对齐的环境（`langgraph==1.2.23` / `zhconv==1.4.3` / `fastapi==0.115.0`）。
**换机器跑门禁前先核这三项**（详见 `docs/IMPLEMENTATION-core3-batch1.md` §4.1）。

---

## 6. 与架构文档不符之处

| # | 架构写法 | 实际实现 | 理由 |
| --- | --- | --- | --- |
| 1 | §4.3.2 `POST /outline-proposals` 只写 `{request_id, message, parent_id?}` | 同时接受 `{answer, overview, volumes}`（agent 已产出） | agent 工具路径的卡确认后打的就是这个端点（`ACTION_ENDPOINTS`），而 agent 已经产出了提案；再让服务端重生成既浪费又会丢掉 agent 的版本。两条路径共用同一端点，闸 4 分别走「完整版」与「降级版」（§4.5.3 已写明降级） |
| 2 | §4.4.3 注入后立刻 `row.payload["status"] = "accepted"` | 改为**深入构造成功后**才置 `accepted` | 立刻置会让「job 失败」留下一个已 accepted 但没有总纲的提案，作者无法重试；成功后置等价且可重试 |
| 3 | §4.4.3 的 `Proposal.model_validate({k: row.payload[k] for k in (...)} \| {...})` 写法有重复键 | 直接 `Proposal.model_validate({"answer":..., "overview":..., "volumes":...})` | 架构那行是笔误（同一个 dict 里 `answer` 出现两次） |
| 4 | §4.2 截断语义「`overview` / `volumes` 若违规则整条置空并要求作者改一改」 | 改为**逐字段抹掉违规片段**（`（细节已略去）`），不整条置空 | 整条置空会让 `Proposal` 的 `min_length=1` 校验直接失败，提案根本落不了库；逐字段抹掉同样「不静默放行」，且提案仍可被作者改一改 |
| 5 | §4.5.1 只列 5 张表 + registry | 另加 `workflow.STEP_WRITE_KINDS` / `workflow_stages.actions` | `propose_action` 工具会按 `STEP_WRITE_KINDS[current]` 拦「当前这一步不能提的动作」；不加的话工具永远返回「不能提」 |
| 6 | §4.3.2 未定义 `accept` 重复调用 | 409「这份提案已经处理过」 | 幂等语义与 `revise`/`reject` 一致 |
| 7 | §4.3.1 `payload` 里 `chars` 等字段 | 一致；另加 `accepted_at` / `accepted_mode` / `edited_at` / `superseded_at` / `rejected_at` 留痕 | 只增不改，便于审计 |

---

## 7. 交付前自检

- [x] 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` 为空
- [x] 新 kind 只有 `outline_proposal`（16 字符 ≤ `String(32)`）
- [x] V3：确认前不写 `project.outline` / `story_active`（查库断言）
- [x] 既有 `test_story_plan.py` / `test_story_plan_pipeline.py` / `test_outline_room.py` / `test_action_proposals.py` / `test_agent_contracts.py` 全绿
- [x] 护栏类双向测试：偷跑被拒（422）/ 被截断（truncated）；干净重试被采纳；V5 预置 vs 不预置
- [x] 未 `git push`、未 `commit --amend`、未 `reset --hard`、未 `checkout --`
- [x] 前端 `vue-tsc --noEmit` 0 错、`vitest` 全绿、`vite build` 成功（`dist` 已删）

---

## 8. B4-O1 修复：在飞时重复 `accept` 不再排第二个 job

### 8.1 问题

- `accept_proposal` 只判 `data.get("status") != "pending"`；而提案的 `status`
  要等深入构造**成功之后**才置 `accepted`（本批 §6 #2 的有意修正：job 失败时提案
  仍是 `pending`，作者可重试）。
- 代价：在飞窗口内连点两次 `accept` → 两次都 200、库里 **2 个 `OutlineRun`**。

### 8.2 修法（**只加一层闸，不动「成功后置 accepted」的语义**）

`backend/app/routers/outline_proposal.py`：

```python
IN_FLIGHT_STATUSES = ("pending", "running")

def _in_flight_run(db, pid, oid) -> bool:
    # 本项目里 status in (pending, running) 的 OutlineRun，json.loads 后比 proposal_id
```

- 在 `accept_proposal` 的 **`if not body.deep:` 之前**查一次（`deep=true` 与
  `deep=false` **都挡**），命中 → `409 "这份提案的深入构造正在进行中，请等待它完成。"`。
  - 口径统一（2026-12-25 复核）：有在飞深入构造时，**这份提案暂时不可再操作**。
    `deep=false` 若插队成功，同一份提案会被「接受」两次（`project.outline` 与
    `story_turn` + `story_active` 两种模式并存），作者看到两份不一致的大纲来源。
- **只查在飞状态**：`failed` / `success` 不在飞 → 重试正常新建 run
  （否则失败一次就永久卡死）。
- **不用 `LIKE` 匹配 `result_json`**：`json.dumps` 默认带空格（`"proposal_id": 12`），
  硬匹配易碎；在飞 run 数量很少，取出来 `json.loads` 比 `proposal_id` 更稳。
- **不改 `story_plan.py` 的「成功后置 accepted」**。没有在飞 run 时，`deep=false`
  照常 200（当次就置 `accepted`、写 `project.outline`）。

### 8.3 测试

- **删掉 QA 的过期 xfail 标记**：`tests/test_qa_core3_batch4.py::test_repeat_accept_while_the_deep_job_is_in_flight`
  的 `@pytest.mark.xfail(...)` 已删（该用例现在真绿；**断言体一字未改**）。
- `tests/test_outline_proposal.py` 追加 7 条：
  1. 在飞时第二次 `accept` → 409「正在进行中」+ 仍只有 1 个 run + 提案仍 `pending`；
  2. `status="running"` 同样被拦；
  3. `failed` 的 run 不挡重试（新建第 2 个 run，双向）；
  4. `success` 的 run 也不挡；
  5. 别的提案的在飞 run 不挡本提案；
  6. **在飞时 `deep=false` 也 409**（提案仍 `pending`、大纲未写、仍只有 1 个 run）；
  7. **没有在飞 run 时 `deep=false` 照常 200**（当次 accepted、写出 2 条大纲、无 run 生成）。

### 8.4 门禁（B4-O1 后重跑）

见文末「B4-O1 门禁结果」段。

**报数（只从 XML 读）**：`5766 口径 · HEAD 184e572 + B4-O1 修复 · tests=6255 failures=0 errors=0 skipped=2`

```
python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-b4o1.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
# → 6255 0 0 2
```

- 基线 6248（QA 批次 4，含 xfail 用例）→ **6255**（+7：本批 `test_outline_proposal.py` 追加）。
- 2 条 skipped 与基线一致（`test_beat` / `test_era_dimension` 缺语料），非缺陷。
- 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` **输出为空**。
- 未 `git push`。
