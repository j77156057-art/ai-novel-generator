# 实现记录：三项核心能力 · 批次 2（分区形态 + QA 修复）

| 项 | 值 |
| --- | --- |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `e4379ab`（QA 独立验证，批次 1 已入库） |
| 实现规格 | `docs/ARCH-core3.md`（T2.1 / T2.2 / T2.3）+ QA 报告的两项 P3 |
| 零 DDL | `git diff --stat backend/app/models.py backend/app/db.py` **为空** |

---

## 0. 改动文件

| 任务 | 文件 |
| --- | --- |
| **QA-F1** R7 覆盖 `owner`/`unit` | `backend/app/generation/play_world.py`（R7 扫描循环 3 字段 → 7 字段）；`tests/test_qa_core3_world.py`（**删掉过期 xfail 标记**）；`tests/test_play_world.py`（**追加** 2 条回归用例） |
| **QA-F2 + N2** 前端判据 | `frontend/src/utils/manuscriptReview.ts`（`deslopLine()` / `deslopCheck()`）；`frontend/tests/vitest/manuscriptReview.test.ts`（改期望 + 补 2 条） |
| **N1** 配置语义注释 | `backend/app/config.py`（`deslop_max_tokens_per_segment` 上方补「只是超限即停手闸，不是 provider max_tokens」） |
| **T2.1** session 存储 + 6 端点 | **新** `backend/app/routers/play.py`；`backend/app/main.py`（注册）；`backend/app/assistant_store.py`（`list_messages` 黑名单加 `play_session`）；**新** `tests/test_play_sessions.py`（22 条） |
| **T2.2** 分区首页 | **新** `frontend/src/views/PlayHub.vue`；`frontend/src/router/index.ts`；`frontend/src/api/client.ts`；`frontend/src/api/theatre.ts`；`frontend/src/App.vue`（导航高亮）；`frontend/src/views/TheatreView.vue`（**只加 bind 钩子**）；**新** `frontend/tests/vitest/playHub.test.ts`（6 条） |
| **T2.3** 门禁 | 见 §5 |

---

## 1. QA 修复

### QA-F1 · R7 只扫 3 个字段（`play_world.py:251-255`）

- 现状：R7 扫 `target`/`after`/`reason`，而 `theatre._leaks_private` 扫 7 个字段
  （`kind`/`target`/`before`/`after`/`reason`/`unit`/`owner`）——**同一判据两套口径**。
- 复现路径成立：`owner` 会被引擎写进结构化 `after`，漏扫即经 `render_for_prompt()`
  进 `public["world_state"]`（HOST 提示词，所有座位共用）。
- 修法：R7 的扫描元组改成与 `_leaks_private` **同一份 7 字段**。
- `tests/test_qa_core3_world.py` 里的 `@pytest.mark.xfail(...)` **已删除**（过期标记
  该删，不是放宽）；`test_r7_should_also_cover_owner_and_unit` 现在**真绿**。
- 新增回归：`test_r7_also_covers_owner_unit_and_before`（owner / unit / before 逐个）
  + `test_r7_redacts_the_leaking_field_only`（只抹掉命中秘密的那个字段，保留
  `target` / `reason` 以便审计）。

### QA-F2 + N2 · 前端把「部分采纳」显示成「已保留原稿」

- 根因：`engine.py` 的 `info["rewrite"]` 是**最后一轮**的结果（ARCH §2.4.3），
  而前端用 `rewrite.applied === true` 判断「正文有没有被改过」。
  「前 2 轮改成功 + 第 3 轮被护栏拒」→ `rounds=2`、`original_text` 在、正文已改，
  但 L1 显示「改写 2 轮未收敛，已保留原稿」、L3 判 `state="issue"`。
- 修法（**不动旧契约**，`rewrite` 语义不变）：判据换成 `rounds > 0`
  （`rounds` 只在真的采纳后自增）。
  - `deslopLine()`：`rounds > 0` + 末轮未采纳 → `改写 N 轮，AI 味 A → B（末轮未采纳）`；
  - `deslopCheck()`：`rounds > 0` → `ok`（不再因为末轮被拒而判 `issue`）。
- **N2**：`rounds == 0` 时不再一律显示「未触发」——若跑过且有轮次被护栏拒，
  显示「未改写，已保留原稿」（L3 detail 仍带逐轮原因与 `stop_reason`）。

### 挂账（未修，记录在此）

| # | 项 | 处置 |
| --- | --- | --- |
| **QA-F3** | ARCH §3.5.3 的 `world_state_warning`（丢弃率 > 50% 且 `changes >= 4` → 注入下一轮提示词）未实现 | PRD 需求池没有这条；**挂到批次 3** |
| **N1** | `deslop_max_tokens_per_segment` 只作「超限即停手」闸，不进 provider 调用 | 已在 `config.py` 注释写明「调小后的表现是整段不重写，不是按上限重写」 |
| **N3** | `tests/test_legacy_script_suite.py:70-105` 的 `_PYTEST_COLLECTED` 白名单未收录本批 `backend/tests/*.py` | 改造前既有做法，非本批回归；批次 3 顺手补齐 |

---

## 2. T2.1 · session 存储 + 6 端点（B5）

### 2.1 U1 实测结论（**先实测再决定**）

`assistant_store.list_messages()` 用的是**黑名单**（`kind.notin_(...)`），不是白名单
——**新 kind 会被当成对话记录读出来**。因此两件事都做了：

1. `assistant_store.py` 的黑名单追加 `"play_session"`（一个词的追加；无测试断言
   该黑名单的具体内容，已核对 `tests/test_creative_feedback.py` /
   `test_revision_studio.py` 只断言「不该出现的没出现」）。
2. **`POST /theatre` 一行未改，且绝不自动建 session**：由前端显式
   `POST /play/sessions` → `POST /theatre` → `POST /play/sessions/{sid}/bind`。

测试 `test_theatre_never_creates_sessions_on_its_own` 与
`test_play_session_rows_are_not_chat_history` 守着这两条。

### 2.2 端点（`backend/app/routers/play.py`，prefix `/api/projects/{pid}/play`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/sessions` | `{sessions, genres}`；4 款游戏目录 + 本项目全部局（倒序） |
| POST | `/sessions` | 201 `{session}`；`dedupe_key = play-session:<request_id>`，signature 不符 409 |
| GET | `/sessions/{sid}` | `{session, performance}`；`performance` = 既有 `branch()` 形状（含 `world_state`） |
| POST | `/sessions/{sid}/bind` | `{root_id}` → 回填根行；只接受本项目的 `path == []` 根行 |
| POST | `/sessions/{sid}/checkpoints` | `{turn_id, label}` → 写 `payload["checkpoints"]` |
| POST | `/sessions/{sid}/seal` | 封存（幂等）；封存后拒绝 bind / checkpoints |

`Session` 出参：`{id, genre, mode, title, root_id, status, turn_count, last_turn_id,
checkpoints, created_at, sealed_at}` —— 与 ARCH §3.9.2 逐字一致。

### 2.3 genre ↔ mode（Q12：既有 5 个 mode 值不变）

`adventure→[adventure]`、`tabletop→[tabletop]`、`simulation→[simulation]`、
`theatre→[scene, tavern]`。跨 genre 的 mode 一律 422，未知 genre 同样 422。

### 2.4 实现要点

- **`turn_count` / `last_turn_id` 由后端算**：按 `root_id` 查这棵分支树上的全部
  `theatre_turn`（`id == root_id OR payload.path[0] == root_id`），前端不自己数。
- **`checkpoint` 覆盖（B7）**：`play_world` 不知道 session，故由 `play.py` 在返回
  `performance` 时把 `world_state.checkpoint` 覆盖成「本分支上最近的存档点」。
- **`bind` 的三种失败**：`root_id` 不在本项目 → 404；不是根行（`path != []`）→ 409；
  已绑定到别的根 → 409（绑定到同一根幂等 200）。
- **`checkpoints` 按 `turn_id` 升序**，同一 `turn_id` 覆盖不重复；`turn_id` 不在这局
  的树上 → 409。
- 写操作都过 `_same_origin`（跨站网页不能用本地开放的 CORS 写）。

---

## 3. T2.2 · 分区首页（B6）

- 新 `frontend/src/views/PlayHub.vue`：4 款游戏卡（每款带 description 与开一局入口；
  `theatre` 因内部保留两个 mode 而给两个入口）+ 进行中/已封存两段列表，每局
  **继续 / 另开 / 封存** 三个动作。
- 路由：`/projects/:id/play` → `PlayHub`（name `play`）；
  新增 `/projects/:id/play/:sid` → **既有 `TheatreView`**（name `play-session`）；
  `/projects/:id/theatre` 的重定向**原样保留**。
- `App.vue` 的顶部导航高亮改成同时认 `/play/:sid`（否则进了一局之后「文游」不再高亮）。
- **`TheatreView.vue` 只加了一个 bind 钩子**（5 模式下拉、既有楼层一行未改）：
  带 `:sid` 进入时，拿到回合并 `bindPlaySession(pid, sid, summary.root)`；
  绑定失败静默（不打断排演）。没有 `sid` 的旧直链行为完全不变。
- 类型：`api/theatre.ts` 追加 `StateChange` 的 `op`/`qty`/`unit`/`owner`、
  `WorldState`/`ObjectEntry`/`LedgerEntry`/`PlaySession`/`PlayGenreSpec`/`PlayPartition`；
  `Performance` 追加可选的 `world_state`。`api/client.ts` 追加 6 个 `/play/*` 封装。

---

## 4. 与架构文档不符之处

| # | 架构写法 | 实际实现 | 理由 |
| --- | --- | --- | --- |
| 1 | §3.9.2 只列 5 个端点，`bind` 在正文里「新增端点」列出 | 一共 6 个端点（含 `bind`），路径 `/sessions/{sid}/bind` | 与正文一致；仅提醒把 `bind` 也算进端点表 |
| 2 | §3.9.2 `GET /sessions/{sid}` 的 `performance`「= 既有 `branch()` 形状 + `world_state`」 | 额外把 `world_state.checkpoint` **覆盖**成本分支最近的存档点 | §3.9.3 明确要求「由 `routers/play.py` 在返回时覆盖」，两节合起来才是完整语义 |
| 3 | §0-U1 只说「若会读到则不自动建 session」 | **会读到**（`list_messages` 是黑名单），所以既「不自动建」也把 `play_session` 加进了黑名单 | 只做前者会让每次开局在助手聊天历史里多一条「对话」；黑名单追加一个词，零风险 |
| 4 | §3.9.4（B8）要求 `TheatreView.vue` 删掉 `latestChanges`/`stateGroups` 改读 `world_state` | **本批次未做** | B8 属 T3.1（批次 3），T2.2 的验收只要求「既有 `TheatreView` 路由不变 + 5 模式下拉保留」 |
| 5 | §3.9.2 未定义 `bind` 重复绑定到不同根时的状态码 | 409「已经绑定到另一场排演」 | 幂等绑定同一根 → 200；换根属于状态冲突 |

---

## 5. 门禁（T2.3）

**报数（只从 XML 读）**：`5766 口径 · HEAD e4379ab + 本批次改动 · tests=6008 failures=0 errors=0 skipped=2`

```
python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch2.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
# → 6008 0 0 2
```

- 基线 5984（QA 验证后）→ **6008**（+24）：`tests/test_play_sessions.py` 22 条 +
  `tests/test_play_world.py` 追加的 2 条 QA-F1 回归。
- 2 条 skipped 与基线一致（`test_beat` / `test_era_dimension` 缺语料），非缺陷。
- 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` **输出为空**。
- 前端：`npx vue-tsc --noEmit` 干净；`npx vitest run` **39 文件 / 293 用例全绿**
  （新增 `playHub.test.ts` 6 条）；`npx vite build` 成功（`dist` 用完即删）。
- 过期的 `@pytest.mark.xfail` 已删除（`test_r7_should_also_cover_owner_and_unit` 真绿）。

### 5.1 环境

沿用批次 1 已对齐的环境（`langgraph==1.2.23` / `zhconv==1.4.3` / `fastapi==0.115.0`，
对应 `backend/requirements.txt`）。**本机若换机器运行，先核这三项**，否则会红在环境上
（详见 `docs/IMPLEMENTATION-core3-batch1.md` §4.1）。

---

## 6. 交付前自检

- [x] 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` 为空
- [x] `POST /api/projects/{pid}/theatre` 一行未改
- [x] 新 kind 只有 `play_session`（12 字符 ≤ `String(32)`）
- [x] `list_messages` 不会读 `play_session`（测试守着）
- [x] 既有 `TheatreView` 路由与 5 模式下拉保留
- [x] 过期 xfail 标记已删（不是放宽断言）
- [x] 未 `git push`、未 `commit --amend`、未 `reset --hard`、未 `checkout --`
- [x] 前端 `vue-tsc --noEmit` 0 错、`vitest` 全绿、`vite build` 成功（`dist` 已删）
