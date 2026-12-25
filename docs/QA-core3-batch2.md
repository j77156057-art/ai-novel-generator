# QA 验证报告：三项核心能力 · 批次 2（分区形态 + QA 两项 P3 修复）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `82325c8`（批次 2）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `e4379ab`（批次 1 QA）→ `6ef10fd`（批次 1 实现）→ `b183b7c`（架构） |
| 依据 | `docs/ARCH-core3.md` §3.9 / T2.1 / T2.2 / T2.3；`docs/QA-core3-batch1.md` 的 QA-F1/F2 |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL、门禁 0 failures / 0 errors、6 端点契约与 V1 隔离全部成立、QA-F1/F2 已真正修好；**未发现新缺陷**；4 条观察项（无 P0–P3 阻断项），5 处偏离 4 处成立、1 处是「按批次有序延后」 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 门禁（我跑的，含我的 37 条） | ✅ `tests=6045 failures=0 errors=0 skipped=2` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=6008 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| 6 端点契约 | ✅ 路由表逐条核对，出参键集与 ARCH §3.9.2 一致 | §1.3 |
| V1 隔离（≥2 款游戏 ≥2 局互不串状态） | ✅ 世界状态 objects 互不相交、回合链不相交、`turn_count` 各自为 1 | §1.4 |
| `bind` 四种失败 + 幂等 | ✅ 非根 409 / 他项目 404 / 换根 409 / 同根 200 | §1.5 |
| `world_state.checkpoint` 覆盖（偏离 2） | ✅ 打点后覆盖成该 `turn_id`；**兄弟分支的打点不串过来** | §1.6 |
| U1 `list_messages` 黑名单（偏离 3） | ✅ 黑名单 12→13 条（只加一个词）；`plain` 一条不少，既有 kind 行为一字未变 | §1.7 |
| QA-F1（R7 七字段） | ✅ 六类字段逐个复现；**不是只把 xfail 删了**，源码确实改了 7 字段 | §1.8 |
| QA-F2 / N2（前端判据） | ✅ 部分采纳不再显示「已保留原稿」；`rounds==0` 跑过被拒不再显示「未触发」 | §1.9 |
| 前端 | ✅ `vue-tsc` 干净 · `vitest` **40 文件 / 301 用例** · `vite build` 成功（`dist` 已删） | §1.10 |
| 既有测试不回归 | ✅ 世界状态/文游链路 216 passed；助手 17 文件 + 去 AI 味 4 文件 485 passed | §1.11 |
| **路由判定** | **NoOne（无源码缺陷）**；4 条观察项见 §3，均**不阻断** | §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL 与提交规模

```
$ git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git show --stat --oneline 82325c8 | tail -1
 18 files changed, 1476 insertions(+), 18 deletions(-)
```

与实现者自报一致。`play_session` 落在 `AssistantMessage(kind="play_session")` 的
`payload`（JSON 列，`models.py` 未改）；新 kind 12 字符 ≤ `kind String(32)`（`models.py:1950`）。
`UniqueConstraint("project_id","dedupe_key")` 已存在 → 幂等键不需要迁移。

### 1.2 门禁 XML（两份，都从 XML 读）

```
# 实现者那份（D:/Temp/gate-20261225-batch2.xml，18:24）
tests=6008 failures=0 errors=0 skipped=2 time=1388.6s

# 我自己跑的（D:/Temp/gate-20261225-batch2-qa.xml，2026-12-25 19:03）
tests=6045 failures=0 errors=0 skipped=2 time=1348.0s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch2-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6045 0 0 2
```

差值 `6045 - 6008 = 37` = 我的 `tests/test_qa_core3_batch2.py`（37 条），逐 `classname` 数过：
`tests.test_qa_core3_batch2 37`。另外三个既有 QA 文件的用例数未变
（`test_qa_core3_world` 54 / `test_qa_core3_theatre` 15 / `test_qa_core3_deslop` 52），
遗留脚本套件仍是 233。

`skipped=2` 与批次 1 基线一致（`test_beat` / `test_era_dimension` 缺语料）——注意
批次 1 QA 结束时是 3（我留的那条 `xfail`），本批次把过期 `xfail` 删掉后回到 2，**数值自洽**。

### 1.3 六个端点与出参契约（偏离 1）

`tests/test_qa_core3_batch2.py::test_router_exposes_exactly_six_play_endpoints` 直接读
FastAPI 路由表，确认 `/play` 下正好 6 条：

```
/api/projects/{pid}/play/sessions            （GET 列表 / POST 建局 201）
/api/projects/{pid}/play/sessions/{sid}      （GET → {session, performance}）
/api/projects/{pid}/play/sessions/{sid}/bind
/api/projects/{pid}/play/sessions/{sid}/checkpoints
/api/projects/{pid}/play/sessions/{sid}/seal
```

`Session` 出参键集 = `{id, genre, mode, title, root_id, status, turn_count,
last_turn_id, checkpoints, created_at, sealed_at}`，与 ARCH §3.9.2 **逐字一致**（我的用例
`assert set(session) == SESSION_KEYS`）。`GET /sessions` 的 `genres` 4 款、每款
`{genre,label,modes,description}`，`theatre` 的 `modes == ["scene","tavern"]`。

其他契约点：

| 判据 | 结果 |
| --- | --- |
| `POST /sessions` → **201**，幂等重放同 201 且同 id，库中只 1 行 | ✅ |
| 同一 `request_id` 换 body（签名不符）→ 409 | ✅ |
| 未知 genre → 422；5 组跨 genre 的 mode → 422；`StrictRequest` 多字段 → 422 | ✅ |
| 未知项目 → 404；`theatre` genre 两个 mode 都可用，缺省取第一个（`scene`） | ✅ |
| 缺省标题 = 该 genre 中文名（`文字冒险`） | ✅ |

### 1.4 V1：两局两游戏互不串状态

`test_two_games_two_saves_never_share_state`：同项目开 `theatre/scene` 与 `adventure`
各一局、各绑各自的根，断言

- `world_state.objects.item` 分别是 `{旧船票}` 与 `{铜钥匙}`（互不相交）
- 两局 `performance.summary.root` 各指向自己的根
- 两局 `rounds` 的 id 集合 `isdisjoint`
- 两局 `turn_count` 各自为 1（不是 2）

`test_second_save_of_the_same_genre_is_an_independent_root`：同一款游戏开两局 →
两个不同 `root_id`，两局 `turn_count` 各为 1。

`test_turn_count_and_last_turn_id_are_computed_from_the_tree`：根 + 子 + 孙 → `turn_count == 3`、
`last_turn_id == 孙`；另开一局 `turn_count == 0`。**`turn_count` / `last_turn_id` 确实是后端按
`root_id` 算的**（`routers/play.py:121-144`），前端没有自己数。

### 1.5 `bind` 的边界（偏离 5 的实质）

| 情形 | 实现 | 我的断言 |
| --- | --- | --- |
| 绑本项目的**根行**（`path == []`） | 200，`root_id` 落库 | ✅ `test_bind_accepts_only_the_root_of_this_project` |
| 绑**中间回合**（`path` 非空） | 409 | ✅ 同左 |
| 绑**不存在的 id** | 404 | ✅ 同左 |
| 绑**别的项目的根** | 404（不是 403/409，不泄漏存在性） | ✅ `test_bind_rejects_a_theatre_turn_from_another_project` |
| 已绑**同一根**再绑 | 200（幂等） | ✅ `test_bind_is_idempotent_on_the_same_root_and_409_on_another` |
| 已绑**别的根** | 409「已经绑定到另一场排演」 | ✅ 同左（偏离 5 定的值） |
| `root_id` 非正整数 / 字符串 | 422（`strict=True`） | ✅ `test_bind_requires_a_positive_root_id` |
| 封存 + **未绑定**再 bind | 409 | ✅ `test_seal_is_idempotent_and_blocks_writes` 末段 |

### 1.6 `performance` 与 `world_state.checkpoint`（偏离 2）

`test_performance_is_the_branch_shape_plus_world_state`：

- 未绑定时 `performance` 是** `None`**（不是 `{}`）—— 与 `parse_quality` / `project_public`
  同一条「没有 ≠ 查过且为空」的纪律 ✅
- 已绑定后 `performance` 键集 == 既有 `branch()` 的 6 键
  （`scene/summary/rounds/recollections/plans/world_state`），`world_state` 又是
  `to_payload()` 的 6 键（含 `ledger`/`dropped`）✅

`test_checkpoint_is_overwritten_onto_world_state`：在子孙回合上打点 → `GET` 的
`performance.world_state.checkpoint == 该 turn_id`（而 `branch()` 自己算出来的是 `None`，
所以这条断言只能由 `play.py` 的覆盖满足）✅

`test_checkpoint_on_another_branch_is_not_applied`（**这条更能说明实现是对的**）：
左支打点 → 再从根分出右支 → 当前分支是右支（id 更大）→ `checkpoint` 必须仍是 `None`；
同时存档点本身仍在 `session.checkpoints` 里（作者还能回那一支）。实现按
`path ∪ {last.id}` 过滤（`routers/play.py:264-271`），通过 ✅

`test_checkpoints_are_sorted_deduped_and_branch_checked`：未绑定打点 409、树外 turn_id 409、
按 `turn_id` 升序、同一 `turn_id` 覆盖不重复、`created_at` 有值 ✅

### 1.7 U1：`list_messages` 黑名单（偏离 3，**你特别要我审的一条**）

改动只有一处、一个词：

```
# e4379ab（前）     12 个 kind：creative_feedback, agent_feedback, revision_candidate,
#                   revision_metadata, edit_review, outline_turn, story_turn, story_active,
#                   story_review, story_reader, theatre_turn, theatre_plan
# 82325c8（后）     + "play_session"   → 13 个
```

**为什么不可能影响既有对话历史**：这是 `kind.notin_(...)` **黑名单**，追加一个此前
**从不存在的 kind** 只会多排除一类行；对既有 12 个 kind 与所有未被列出的 kind（`plain`、
`user`/`assistant` 等）的谓词结果**逐字不变**。我的 `test_play_session_rows_are_not_chat_history`
用同一张表里混放 `plain`×2 / `theatre_turn` / `theatre_plan` / `story_turn` / `play_session`
来验证：`play_session` 不出现，`plain` 两条都在，其余三类仍被排除。

**回归面**：全仓 `AssistantMessage` 读取点逐个查过（`agents/creative_intent.py:57`、
`assistant_memory.py:291`、`creative_feedback.py:38`、`generation/literary_editor.py:129`、
`agents/registry.py:888` 等）——除 `list_messages` 外**全部是显式 `kind ==` 白名单**，
`play_session` 天然读不到，不需要第二处改动。`tests/test_assistant_*.py` 17 个文件 + 4 个
去 AI 味文件 **485 passed**（§1.11），没有一条因为这个改动变红。

`test_theatre_never_creates_sessions_on_its_own`：连开两场 `/theatre` 后 `play_session` 行数为 0，
证明「不自动建 session」这条也真的守住了（`POST /theatre` 一行未改）。

### 1.8 QA-F1 复核（我自己构造复现，不看它的测试）

源码改动（`play_world.py:251-257`）：扫描元组从
`(target, after, reason or "")` → `(kind, target, after, reason or "", before, unit, owner)`，
与 `theatre._leaks_private:135` 的 7 字段**同一份**。

我的独立用例（`tests/test_qa_core3_batch2.py`，参数化 7 条）：

| 字段 | 结果 |
| --- | --- |
| `target` / `after` / `reason` | ✅ `contains_secret` |
| `before` | ✅ `contains_secret`（新增覆盖） |
| `unit` | ✅ `contains_secret`（**批次 1 漏的那条**） |
| `owner` | ✅ `contains_secret`（**批次 1 漏的那条**） |
| `kind`（用秘密当 kind） | ✅ 仍被 R1 `malformed` 拦下（kind 只能是六类，构造不出「kind 是秘密」的合法 change） |

外加两条「不误杀 / 只抹命中字段」用例：`owner="秋"`、`unit="张"` 正常被接受并写进
`objects.item.旧船票.after`；`owner` 命中秘密时 `target`/`reason`/`after`（不含秘密）**原样保留**、
`reject_reason` 不带秘密。`SECRET not in json.dumps(render_for_prompt(state))` 也断言了。

**关于删 `xfail`**：`git diff e4379ab..HEAD -- tests/test_qa_core3_world.py` 只有 6 行
（`@pytest.mark.xfail(...)` 装饰器），**断言体一字未改**；`test_r7_should_also_cover_owner_and_unit`
现在是真绿（我复跑：`tests/test_qa_core3_world.py` 54 passed, 0 xfail）。

### 1.9 QA-F2 + N2 复核

前端改动：`manuscriptReview.ts:160-181`（`deslopLine`）判据从 `d.rewrite?.applied === true`
换成 `rounds > 0`；`:196` 的 `deslopCheck` 去掉 `issue` 分支。

我自己写的 8 条 vitest（`frontend/tests/vitest/qaBatch2.test.ts`，**不复用它的期望值**）：

| 输入 | 期望 | 结果 |
| --- | --- | --- |
| `rounds=2, rewrite.applied=false, 7→3` | 不说「已保留原稿」，含「改写 2 轮」与「7 → 3」 | ✅ |
| 同上 → 质量报告 `文风引擎` 项 | `state === "ok"`，detail 仍含「第 2 轮字数越界」 | ✅ |
| `rounds=0, rounds_detail[0].applied=false`（N2） | 「文风引擎：未改写，已保留原稿」，**不再**是「未触发」 | ✅ |
| `rounds=3, applied=true, 9→2` | 「文风引擎：改写 3 轮，AI 味 9 → 2」（旧行为不变） | ✅ |
| `mode=report, rounds=0` / 无 deslop / `restored=true` | 三条旧文案一字不变 | ✅ |
| 源码级 | `manuscriptReview.ts` 里已无 `d.rewrite?.applied === true / !== true` | ✅ |

路由与导航（同文件）：

- `/play` → `PlayHub.vue`；`/play/:sid` → `TheatreView.vue`；`/theatre` 的
  `redirect → name: "play"` **逐字保留**（正则核对）
- `App.vue` 的 `active` 判断新增 `route.path.includes("/play/")`（否则进一局后「文游」不再高亮）
- `TheatreView.vue`：5 个 mode 字样都在；`bindPlaySession` 只在 `if (hasSession)` 里发，
  无 `sid` 的旧直链不发请求、行为不变

### 1.10 前端

```
$ npx vue-tsc --noEmit          # 干净（TSC_OK）
$ npx vitest run                # Test Files 40 passed (40) / Tests 301 passed (301)
$ npx vite build                # ✓ built in 15.32s
$ rm -rf dist                   # 已清理
```

实现者自报 39 文件 / 293 用例；差值是**我的 8 条**（293 + 8 = 301）✅ 自洽。

### 1.11 既有测试不回归（定向）

```
$ pytest tests/test_theatre.py tests/test_theatre_writer_snapshot.py tests/test_qa_core3_world.py \
         tests/test_qa_core3_theatre.py tests/test_play_world.py tests/test_play_sessions.py \
         tests/test_qa_core3_batch2.py
216 passed

$ pytest tests/test_assistant_*.py backend/tests/test_deslop_guard.py \
         backend/tests/test_deslop_rounds.py backend/tests/test_deslop_restore.py \
         backend/tests/test_ai_flavor_catalog.py
485 passed
```

`445 行` / `151 行` 两个大文件全绿；`POST /theatre` 的 diff 为空（本批次没碰它）。

---

## 2. 5 处「与架构不符」的逐条判定

| # | 偏离 | 判定 | 理由 |
| --- | --- | --- | --- |
| 1 | 6 个端点（§3.9.2 表格只列 5 个，`bind` 在正文） | **成立，可接受** ✅ | 表里漏列的是 `bind`；正文（§3.9.2 末段）确实写了「**新增端点** `POST …/{sid}/bind`」。我的用例直接读路由表确认 6 条，路径与正文逐字一致 |
| 2 | `performance` 额外覆盖 `world_state.checkpoint` | **成立，必须这么做** ✅ | §3.9.3 明写「`play_world` 不知道 session，故由 `routers/play.py` 在返回时覆盖」。§3.9.2 那句「= 既有 branch() 形状 + world_state」是省略写法；两节合起来才是完整语义。我的 `test_checkpoint_on_another_branch_is_not_applied` 证明过滤口径（只认当前分支）也是对的 |
| 3 | 既「不自动建 session」又把 `play_session` 加进 `list_messages` 黑名单 | **成立，方向正确** ✅ | 我复核了 `list_messages` 的谓词是 `kind.notin_(...)`（黑名单），不是白名单——**新 kind 确实会被读出来**，所以两件事都得做。改动是「清单 12→13 条、追加一个此前不存在的 kind」，对既有 kind 的谓词结果不变；17 个 `test_assistant_*` 全绿（§1.7） |
| 4 | B8（`TheatreView` 删 `latestChanges`/`stateGroups`）本批次未做 | **成立，属有序延后** ✅ | ARCH 任务表把 B7 + B8 一起放在 **T3.1**（批次 3），文件清单也写的是 `TheatreView.vue:100-116`；T2.2 的验收只要求「既有 `TheatreView` 路由不变 + 5 模式下拉保留」——两条我都验了（§1.9）。**若 team-lead 期望本批次就做完 B8，那是排期口径问题，不是实现缺陷** |
| 5 | 「已绑到别的根再 bind」定为 409 | **成立，可接受** ✅ | ARCH 只定义了「绑定非根 409」，没定义换根。409（状态冲突）与全仓语义一致；且我验了「同一根再绑 200 幂等」「换根 409 且 `root_id` 不被改」两条都成立 |

---

## 3. 发现的问题与归属

**批次 2 未发现源码缺陷**（0 条 P0–P3）。以下 4 条是观察项，均**不阻断**，请 team-lead 定是否排期。

### B2-O1 · 观察项 · 可选 · 两个 session 可以 bind 到**同一个根**

- 实测（探针，未入库）：开两局（`theatre/scene` 与 `adventure/adventure`），都
  `POST …/bind {root_id: 同一个根}` → **两次都 200**，两局的
  `performance.world_state.objects` 完全相同，且 adventure 那一局的
  `performance` 是 `theatre` 场的排演（`mode` 对不上）。
- 依据：ARCH 只要求「绑定的必须是本项目的根行」，没有「一个根只能被一局占用」。
- 影响：不破坏 V1（V1 说的是不同根的局互不串）；但作者若误操作，会出现「两局其实是同一场戏」。
- 建议（二选一，都小）：`bind_root` 里判「该 `root_id` 已被别的 `play_session` 绑定 → 409」；
  或在 `PlayHub` 上把这类局标出来。**代码位置**：`backend/app/routers/play.py:292-298`。

### B2-O2 · 观察项 · 可选 · `POST /sessions` 的幂等重放也返回 201

- 实测：同一 `request_id` + 同一 body 连发两次 → 两次都 **201**、同一个 session id。
- ARCH 只写「201 `{session}`」，没写重放该用什么码；`POST /theatre` 的幂等重放走的是 200。
- 影响：纯 REST 语义洁癖，前端两种都 `ok`。若要统一：`if existing is not None: return Response(status_code=200)`。
  **代码位置**：`backend/app/routers/play.py:222-226`。

### B2-O3 · 观察项 · 可接受 · 封存后「绑同一根」仍返回 200

- `play.py:286-291` 先判「`root_id` 已等于本局的 → 直接返回」，再判 `sealed`。
  所以：封存 + 未绑定 → bind 409 ✅（我要的行为成立）；封存 + 已绑定 + 再 bind 同一根 → 200。
- 判定：**该请求不产生任何状态变更**（幂等空操作），我不认为这是缺陷。
  但字面上「封存后拒绝 bind」若被严格解读，应把 `sealed` 判断提到最前。
  属可选的严格化，**不建议本轮改**（改顺序会让「重复点击绑定」在封存态报错，反而更吵）。

### B2-O4 · 观察项 · 可接受 · `GET /sessions` 每局一次 `_branch_rows`（N+1）

- `_row_out` 里每局各查一次树（`play.py:150`）。一个项目几十局也只是一次多几十条
  SQL；局数上限受作者手速约束。**不构成问题**，记录备查。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| `from app.routers import play` 然后 `play.router` | 我自己文件里有个 `def play(...)` 助手把模块名遮住了 | 改 `from app.routers import play as play_router` |
| 断言 `owner` 命中秘密时 ledger 的 `after == ""` | `_rejected` 只抹**含秘密的字段**；`after="一张"` 不含秘密 → 保留。`owner` 根本不进 `LedgerEntry`，所以这条断言本身没意义 | 改成 `after == "一张"` + 只断言不泄漏 |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（只有我新增的 2 个测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_core3_batch2.py` | 37 条：6 端点契约（含路由表硬核对）/ 4 款 genre 与 mode 映射 / 幂等与签名 409 / bind 8 种边界 / `turn_count`·`last_turn_id` / V1 两局隔离 / `performance` 形状 / checkpoint 覆盖与「兄弟分支不串」/ seal 幂等与封锁 / U1 黑名单 / `_same_origin` 403 / QA-F1 七字段 |
| `frontend/tests/vitest/qaBatch2.test.ts` | 8 条：QA-F2 部分采纳、N2 未采纳、旧文案不变、源码级判据、分区路由、导航高亮、TheatreView 只加 bind 钩子 |
| `docs/QA-core3-batch2.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261225-batch2-qa.xml`。
