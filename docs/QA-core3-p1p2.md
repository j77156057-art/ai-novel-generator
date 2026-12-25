# QA 验证报告：core3 P1/P2 收尾（T5.1–T5.9：A8–A12 / B16–B18 / C9–C10 + P4 三条）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `24adf73`（本轮）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `09dc4b9`（ARCH-core3-p1p2 的 U1–U3 批准版）→ `d3d1eef`（P1/P2 设计）→ `4d12406`/`6b97e0c`（B4-O1 修复） |
| 依据 | `docs/ARCH-core3-p1p2.md`（T5.1–T5.9 / §9 验收映射）、`docs/PRD-core3.md` A8–A12 / B16–B18 / C9–C10 |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL、零新增 kind、门禁 0 failures / 0 errors；**4 处既有测试改动全部不是放宽断言**（2 处按批准行为改期望、1 处只改桩签名、1 处修既有日期炸弹）；**新发现 1 项 P3**（`MoveLog` 留痕含秘密）+ 2 条观察项 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 零新增 `AssistantMessage.kind` | ✅ `git diff 09dc4b9..HEAD -- backend/app` 里没有任何新 kind 常量（只有注释/文档里的 `kind="scene"`/`kind="rule"` 既有值） | §1.1 |
| 门禁（我跑的，含我的 42 条） | ✅ `tests=6373 failures=0 errors=0 skipped=3` | §1.2 |
| 门禁（实现者 r4 那份） | ✅ `tests=6331 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| `+76` 的构成 | ✅ 逐 `classname` 核过（`play_world +19`、`theatre +5`、`outline_proposal +2`、storyroom 15、exemptions 16、lessons 7、rerun 11、implicit +1）——实现记录写的 `play_world 20 / theatre 4+1` 是记账笔误，总数 76 对 | §1.2 |
| **4 处既有测试改动** | ✅ **没有一处放宽断言**（详见 §1.3） | §1.3 |
| A9 豁免 | ✅ 缺省 `scan` 与改造前**逐字节相同**（我用 `git show 09dc4b9:` 的旧源码跑同一段文本做了比对）；豁免在 `scan()` 内部、`locate_all`/`flagged_sentences`/`build_report`/`rewrite_reasons` 同步；`deslop_rewrite_once` 的 before/after 用同一份 | §1.4 |
| A12 记忆进主链 | ✅ 注入位在 `_prompt` 的 **user 末尾**（`【上一轮没改动的教训】`），不是 `catalog.prompt_block()`；`lessons=""` 时 prompt 逐字节不变 | §1.4 |
| A11 再跑一次 | ✅ `force_mode` 不越过项目级 `off`（409）；`routers/deslop.py` 无第二套循环（源码级 grep）；不调 `provider.summarize`；`original_text` 只首次写；`rerun.count`/`passes` 递增 | §1.5 |
| A10 隐测 status | ✅ 跟随 `mode`；缺省 `shadow` 输出不变（`status=shadow`, `mode=shadow`） | §1.5 |
| B16/B17 地图 | ✅ `places` 是**新顶层键**、节点为 0 时**三处都不出键**；反向边、兜底全联通、R13–R17 五类拒绝、`seed_for_inherit` 带 places 且 `moves==[]`、`_place_rule` 无图/兜底为 `""` | §1.6 |
| C9/C10-a | ✅ `Turn.mode="propose"` 落两条行、`detail()` 带 `proposal`；`proposal_gate` pass/warn/block 三态；`accept(deep=true)` 且 block → **409 且提案仍 pending**；`deep=false` 不拦 | §1.7 |
| P4 三条 | ✅ B4-O2 真修（源码级 + 行为）；B3-O2 空 reason 不再拼「：；；」；B2-O2 首次 201 / 重放 200 | §1.8 |
| 7 处偏离 | ✅ 全部成立（含 `_TITLE_RE` 实测只认「第N章《…》」） | §2 |
| 前端 | ✅ `vue-tsc` 干净 · `vitest` **49 文件 / 363 用例** · `vite build` 成功（`dist` 已删） | §1.9 |
| 既有测试不回归 | ✅ 11 个关键文件 **357 passed**（含被改期望的 2 个文件） | §1.10 |
| **路由判定** | **Engineer（1 项 P3，非阻断）+ 2 条观察项** | §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL / 零新增 kind

```
$ git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git diff 09dc4b9..HEAD -- backend/app | grep -E "^\+.*(kind|KIND)\s*=\s*[\"']"
（只命中两行注释/文档里的既有 kind="scene" / kind="rule"）
```

`places` 走 `AssistantMessage.payload["world_state"]["places"]`（JSON 列）；
`ai_flavor_exemptions` 走 `Project.plot_bible`（JSON 列）；`rerun` 走
`Generation.quality_json`（Text 列）——三处都零迁移。

### 1.2 门禁 XML 与 `+76`

```
# 实现者那份（D:/Temp/gate-20261225-core3-p1p2-r4.xml，02:27）
tests=6331 failures=0 errors=0 skipped=2 time=1333.8s

# 我自己跑的（D:/Temp/gate-20261225-core3-p1p2-qa.xml，2026-12-25 18:56）
tests=6373 failures=0 errors=0 skipped=3 time=779.1s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-core3-p1p2-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6373 0 0 3
```

`6373 - 6331 = 42` = 我的 `tests/test_qa_core3_p1p2.py`（42 条，逐 `classname` 已核：
`tests.test_qa_core3_p1p2 42`；其余既有 QA 类数未变，`legacy_script_suite` 仍 228）。

**`skipped` 2 → 3 的原因**：第 3 条是我留的 `xfail`（`test_rejected_move_does_not_keep_the_secret_in_the_move_log`，
留痕 B5-O1）；前 2 条仍是 `test_beat` / `test_era_dimension` 缺语料。**无新增环境缺料。**

**基线不是 6248**：在我的批次 4 QA 之后还有 `6b97e0c` / `4d12406`（修 B4-O1，+7 条并把我的
`xfail` 删了 → skipped 3 回到 2）。所以 `6248 + 7 = 6255` 是实现记录说的基线，`6331 - 6255 = 76` ✅。
我逐 `classname` 相减的实测（相对我的 6248）：

| 文件 | Δ | 说明 |
| --- | --- | --- |
| `tests.test_play_world` | **+19** | 52 → 71（实现记录写 20） |
| `tests.test_theatre` | **+5** | 36 → 41（实现记录写 4 + B3-O2 的 1） |
| `tests.test_outline_proposal` | **+9** | 31 → 40 = B4-O1 修复的 **+7** + 本轮 **+2**（实现记录写 1） |
| `tests.test_outline_proposal_storyroom` | **+15** | 新文件（14 个 def + 1 处参数化） |
| `tests.test_deslop_exemptions` | **+16** | 新文件 |
| `tests.test_deslop_lessons` | **+7** | 新文件 |
| `tests.test_deslop_rerun` | **+11** | 新文件 |
| `tests.test_implicit_ai_detection` | **+1** | 6 → 7 |
| 合计 | **+83** | = 上一轮 B4-O1 的 7 + 本轮 **76** ✅ |

`tests.test_legacy_script_suite` 仍 **228**（我批次 3 补的白名单生效，本轮没动）。

### 1.3 **4 处既有测试改动：逐条判定是否放宽断言**

| # | 改动 | 判定 | 证据 |
| --- | --- | --- | --- |
| 1 | `tests/test_play_sessions.py:126` + `tests/test_qa_core3_batch2.py:210`：`first == again == 201` → `first == 201 and again == 200` | **不是放宽**，是**按批准行为（U1）改期望** | 两处仍然把两个状态码各自钉成具体值（没有 `in (200,201)` 这类松绑）。实现侧我读了：`create_session` 加 `response: Response`，两条重放分支 `response.status_code = 200`（`routers/play.py:226-228`、`:243-245`），首次仍由装饰器给 201；`conflict → 409`、`again.json() == first.json()` 两条断言一字未动 |
| 2 | `tests/test_qa_core3_batch4.py:242`：`info["violations"]` 非空 → `== []` | **不是放宽**：原断言**记录的是缺陷行为**（B4-O2，我自己在批次 4 §3 挂的账），现在改成修好后的期望 | 源码核实（`outline_proposal.py:215-222`）：`info["violations"] = violations` 被**上移到** `if not violations:` 之前 → 干净返回时必为 `[]`。我另有独立用例 `test_b4_o2_clean_generate_returns_empty_violations`（脏→干净两轮，断言 `violations == []` 且提案是干净那版） |
| 3 | `tests/test_regenerate_auto_rewrite.py:105`：桩 `lambda text, refs: []` → `lambda text, refs, exempt=(): []` | **只改桩签名**，断言一条没动 | `git diff` 只有这一行（+1/-1）；根因是 `_catalog_rewrite_reasons` 本轮新增 `exempt=` 可选入参，旧桩吃不下关键字 |
| 4 | `tests/test_llm_metering.py`：两条用例加 `monkeypatch.setattr(metering, "_utcnow", lambda: NOW)` | **修既有日期炸弹**（不是放宽、更不是本轮引入） | 我核实了说法属实：`tests/test_llm_metering.py:36` 硬编码 `NOW = datetime(2026, 12, 25, 4, 0 UTC)`，`_record()` 用 `now=NOW` 落库（`:63-75`），而 `budget_status` 走 `local_date(now or _utcnow())`（`metering.py:454`、`:115`/`:122`）→ **真实时钟**。任何一天不是 2026-12-25 就跑出 `today_used=0` → `blocked` 为假 → 断言红。加桩把「现在」钉到 `NOW` 反而更确定。断言与 `db` 夹具一字未动（diff 只多一行 monkeypatch + 注释 + 参数） |

**结论**：4 处都不是把断言放宽；其中 1/2 是行为按批准口径变了、期望跟着变（2 还关掉了我挂的 P4），3/4 是让既有用例在本轮改动/跨日环境下仍然有效。

### 1.4 A9 豁免 + A12 记忆进主链（T5.1）

**「缺省逐字节不变」我做了真比对**（不只是读代码）：把 `git show 09dc4b9:` 的旧
`ai_flavor_catalog.py` 源码在独立模块里 `exec` 出来，对同一段文本比

```
old.scan(TEXT)                == new.scan(TEXT)                 → True
old.scan(TEXT, refs=[REF])    == new.scan(TEXT, reference_texts=[REF]) → True
old.locate_all(TEXT)          == new.locate_all(TEXT, exempt=())      → True
```

并把这组的计数固化成我的金标（`test_scan_default_is_the_pre_change_baseline`）：

- 35 条规则一条不少；命中计数 `{t_pupil:1, t_summary:1, p_dash:1, p_uplift:1, p_punct:1,
  p_para_cv:2, p_gaze:2, p_opening_repeat:1, p_colon_reveal:1, p_emotion_gesture:1}`；
  `enforced == [t_pupil, p_dash, p_uplift]`
- `scan(TEXT)` 与 `scan(TEXT, exempt=())` **dict 全等**；带参考语料一路也仍是 35 条 + `conflict` 键在

其它判据（都是我自己写的用例）：

| 判据 | 结果 |
| --- | --- |
| `exempt=("p_dash",)` → 规则 35→34、`p_dash` 不在 `rules` 也不在 `enforced`、其余 34 条全在 | ✅ |
| **豁免是 rule_id 不是 label**：`exempt=("破折号过密",)`（label）与 `("不存在的规则",)` 都**不生效**（仍 35 条、`p_dash` 还在） | ✅ |
| `locate_all` / `flagged_sentences` / `build_report` / `rewrite_reasons` 四处都认 `exempt` | ✅ |
| `build_report` 出参**只追加** `exempted`，其余 5 键不变；`score` 少 1（p_dash 是 high 计 1） | ✅ |
| **`deslop_rewrite_once` 的 before / after 用同一份 exempt**：豁免 `p_dash` 后 `info["before_score"] == build_report(text, exempt=...)["score"]`、`after_score == build_report(cleaner, exempt=...)["score"]`，且差 2（两处凝视都消掉）→ 采纳 | ✅ `test_rewrite_once_uses_the_same_exempt_on_before_and_after` |
| `_prompt(lessons="")` 与不带 `lessons` **逐字节相同**；带 lessons 时块在 **`【原文】` 之后**（user 末尾），且 user 以原 base user 为前缀 | ✅ |
| `engine._flavor_exemptions`：只吃 rule_id（label/乱写/非字符串丢掉）、保序去重；无 plot_bible / 非 dict → `()` | ✅ |
| `engine._deslop_lessons(db=None)` → `""` | ✅ |

### 1.5 A11 再跑一次 + A10（T5.2）

| 判据 | 结果 |
| --- | --- |
| 源码级：`routers/deslop.py` **没有** `while rounds <`、没有 `deslop_rewrite_once`，而是 `force_mode="rewrite"` 借 `engine._deslop_guard` | ✅ 我自己 grep 复核 |
| `deslop-rerun`：`text_version` 不符 → 409；**项目级 `off` → 409「关闭」（`force_mode` 不越过）**；项目不存在 → 404 | ✅ |
| 项目级 `report` 时手动再跑仍会改正文（`force_mode` 覆盖 report） | ✅（我的用例把开关设 `report`） |
| 正文真的被改（`还是·盯着` 少一处）、**不调 `provider.summarize`**（`summarize_calls == 0`）、`summary` 仍是旧摘要、`summary_stale=True` 进 quality 与响应 | ✅ |
| 首次写入 `original_text == 动手前正文` + `original_summary`；`restored` 置回 `False`；`rerun.count==1`、`before_text_version` 正确 | ✅ |
| 第二次再跑：`rerun.count==2`、`passes==2`、**`original_text` 仍是第一次的**（不被覆盖） | ✅ |
| 一轮都没采纳（模型原样吐回）→ 200 `applied=False`，正文与 `quality_json` **一字未写** | ✅ |
| `ai_detection.detect`：缺省 `status == "shadow"`、`mode == "shadow"`；`mode="report"/"rewrite"` 时 `status` 跟随 | ✅ |

### 1.6 B16/B17 地图与节点（T5.3）

| 判据 | 结果 |
| --- | --- |
| `place_nodes` 为空 → `Places()`；`to_payload` / `render_for_prompt` / `project_public` **三处都无 `places` 键**；`to_payload` 键集仍是老 6 键 | ✅ |
| 有节点时 `places` 是**新顶层键**（不在 `objects` 里）；7 个键 `current/nodes/moves/spent/adjacency/budget/origin` | ✅ |
| 正向声明补反向边（北港—码头—镇上 成链）；**无任何声明 → `adjacency="fallback_fully_connected"` 且不发明边** | ✅ |
| 移动：`current` 前移、`spent` 累加、`origin_from` 记链、`render_for_prompt` / `from_payload` 往返一致 | ✅ |
| R13–R17：`unknown_place`（不存在/无图）、`malformed_move`（空 to / cost 0 / cost 9）、`not_adjacent`（**兜底全联通时可走**）、`move_budget_exhausted`（rule 卡 `移动预算`）、`move_contains_secret` —— 被拒时 `current`/`spent` 不变、留痕有原因 | ✅ |
| 无图时 `move` 声明被整体忽略、不出 `places` 键 | ✅ |
| 分支隔离（左支走到镇上 / 右支在码头互不影响）与 `moves` 封顶（25 次 → 20 条） | ✅ |
| `_place_rule`：无图 `""`、兜底态 `""`（host prompt 逐字节不变）、有声明邻接才追加含 `move`/`neighbours`/「相邻」的约束 | ✅ |
| `seed_for_inherit` 带 `places`（7 键）且 **`moves == []`**；下一场从 seed 恢复 `current/spent`，留痕不继承 | ✅ |
| `theatre.Result.move` 可选（缺省 None）；`cost` 只收 1–5 的 strict int（0/6/`"1"` 全拒） | ✅ |
| **新发现（§3 B5-O1）**：`move_contains_secret` 被拒时留痕仍带秘密 | ❌ 见 §3 |

### 1.7 C9 提案入口 + C10-a 门禁（T5.4）

| 判据 | 结果 |
| --- | --- |
| `proposal_gate`：干净提案 `pass`（blocking/warnings 都空，`source="proposal_gate_v1"`）；结局复述简介 → `warn`（含「复述」）；相邻卷重复 → `block` | ✅ |
| 偏离 3 的前提：`outline_qa.titles._TITLE_RE` **只**匹配 `第N章《…》`，`第3卷《雨夜》` 不匹配；`check_titles(["第1卷《雨夜》","第4卷《雨夜》"])` 返回 `[]`（喂卷号解析不出标题） | ✅ |
| `accept(deep=true)` 且门禁 `block` → **409「门禁」**、不排 job、提案**仍 `pending`**、`payload` 里没有 `gate`（不消费） | ✅ |
| 门禁 `pass` → 200、排 job、`payload["gate"]["status"] == "pass"`、状态仍 `pending`（成功才 accepted） | ✅ |
| `accept(deep=false)`（快速粗纲）**不拦** | ✅ |
| `Turn.mode="propose"` + `section` / `plan` → 422；`discussion_only` → 422 | ✅ |
| `propose` 成功：落 **2 条行**（`outline_proposal` 1 + `story_turn` 1）、`story_turn.payload["proposal_id"]` 指向提案、`project.outline` 未动、**无 `story_active` 行** | ✅ |
| `detail()` 带 `proposal`（对象）——同一 request_id 重放返回同一轮（幂等） | ✅ |
| `Turn` 仍 `extra="forbid"`：带 `proposal_id` 的 body 被拒（不会静默吞掉） | ✅ `test_turn_extra_field_still_forbidden_with_propose_mode` |

### 1.8 P4 三条（T5.5）

| # | 判据 | 结果 |
| --- | --- | --- |
| B4-O2 | 脏→干净重试后 `info["violations"] == []`（不再残留首轮）；源码 `info["violations"] = violations` 上移 | ✅ |
| B3-O2 | `world_state_warning` 的 `dropped` 条目缺 reason 时不再拼出「：；；」，`；`/`：` 都不出现 | ✅ |
| B2-O2 | 首次 201 / 重放 200（我在 §1.3 第 1 条核过实现与两处期望） | ✅ |

### 1.9 前端

```
$ npx vue-tsc --noEmit     # 干净
$ npx vitest run           # Test Files 49 passed (49) / Tests 363 passed (363)
$ npx vite build           # ✓ built in 5.88s
$ rm -rf dist              # 已清理
```

实现者自报 48 文件 / 356 用例；差值是**我的 7 条**（356 + 7 = 363）✅ 自洽。
我的 7 条（`frontend/tests/vitest/qaCore3P1P2.test.ts`）：`DeslopReport` 在**默认关闭**的
`<details>` 里且 8 个 `data-testid` 齐全（rules/rounds/rejects/diff/implicit/restore/rerun/exempt）；
diff 复用 `compareManuscripts`、有 `deslop-summary-stale`；**V7 常驻元素仍是 1 行 + 1 开关**
（折叠节挂在 `ProjectWorkspace`，不在写作面板头部）；`TheatreView` 的 `v-if="places"` 地点面板 +
兜底标注 + `recentMoves`；`theatre-to-writing` 跳转带 `theatre_round` 且写作面板按 query 预填；
`StoryPlanView` 有 `propose`/「先出提案」；`Z4`：`qa-repair` 与 `qaRunning`/`rememberQaJob`/`watchQaJob`
的 `kind` 联合与守卫（`["audit","dedup","repair"]`）都扩到 `repair`。

### 1.10 既有测试不回归（定向）

```
$ pytest tests/test_deslop_exemptions.py tests/test_deslop_lessons.py tests/test_deslop_rerun.py \
         backend/tests/test_qa_core3_deslop.py tests/test_qa_core3_batch4.py tests/test_qa_core3_batch2.py \
         tests/test_play_sessions.py tests/test_play_world.py tests/test_theatre.py \
         tests/test_outline_proposal.py tests/test_implicit_ai_detection.py
357 passed
```

`test_qa_core3_batch2.py` / `test_qa_core3_batch4.py` 在**改后的**期望下通过 —— 这两条本身
就是「行为真的变了」的证据（否则会红）。

### 1.11 环境偶发（实现者 §12.1 提到的两处）

| 现象 | 是否本轮引入 | 依据 |
| --- | --- | --- |
| `test_legacy_script_suite[...]` 子进程 `PermissionError (WinError 5)` | **不是** | `git diff --stat 09dc4b9..HEAD -- tests/test_legacy_script_suite.py` **为空**；该文件 `:238` 用的是 `subprocess.run(...)` 而没捕获 `OSError`/重试 → Windows 偶发（杀软/占用）会穿透 |
| `test_materials.py::test_year_enrichment_fetches_pages_concurrently` 多得一条 URL | **不是** | `git diff --stat 09dc4b9..HEAD -- backend/tests/test_materials.py` **为空**；该用例用局部 `seen` 列表 + 打桩 `fake_fetch`，多出来的条目只能来自**同一共享库/共享模块级缓存里别的用例留下的 raw 素材** → 跨用例数据污染 |

两条都是**既有隐患**，本轮未碰；记录备查。

---

## 2. 7 处「与 ARCH 不符」的逐条判定

| # | 偏离 | 判定 | 理由 |
| --- | --- | --- | --- |
| 1 | 留痕类叫 **`MoveLog`**（§3.2 片段写 `PlaceMove`） | **成立，可接受** ✅ | §8.1/§3.4 明确「留痕叫 MoveLog、模型声明叫 PlaceMove」。实现里两者都在：`play_world.MoveLog`（留痕）与 `theatre.PlaceMove`（模型声明，`to/cost/reason`）→ 口径统一；我的用例两个名字都用到 |
| 2 | `build_places` 在 `place_nodes` 为空时**不合成** opening 节点，直接空 `Places()` | **成立，必须** ✅ | 若合成，**每个**既有场景都会多一个节点 → `places` 恒存在 → 打破 Z5「空则不出键」，也会让既有 `test_play_world`/`test_theatre_writer_snapshot` 的形状断言变红。合成分支只在「`place_nodes` 非空且 `scene["place"]` 不在节点里」时生效（我验了空态三处无键、有节点时正常） |
| 3 | 标题检查**另用** `第N章《卷名》` 行 | **成立，必须** ✅ | 我实测 `outline_qa/titles.py:14` 的 `_TITLE_RE = r"第\s*(\d+)\s*章\s*《([^》]*)》"` **只认「第N章」**；喂「第N卷」时 `check_titles` 返回 `[]` → 卷名重复的警告**永不触发**。两行分开是对的 |
| 4 | 端点步骤 4 用 `_effective_mode(project) == "off"` 而非 `stored == "off"` | **成立，可接受** ✅ | 全局 `deslop_enabled=False` 也应算「关」；同一把开关两处口径一致。我验了项目级 `off` → 409「关闭」 |
| 5 | 测试文件放 `frontend/tests/vitest/deslopReport.test.ts` 而非 `components/DeslopReport.spec.ts` | **成立，可接受** ✅ | 本仓 `vitest.config` 只收 `frontend/tests/vitest/*.test.ts`（我批次 3 也照此放过 `qaBatch3.test.ts`）；放 `.spec.ts` 进 `components/` 根本不会被收集 |
| 6 | **被拒的移动也进 `moves`**（`accepted=false` + `reject_reason`） | **成立，可接受**（但见 B5-O1）✅ | §3.2 的 `MoveLog` schema 本来就有 `accepted`/`reject_reason`，且前端要显示拒绝原因（「不静默」纪律）。**代价是留痕要把秘密脱敏——没做全 → B5-O1** |
| 7 | `runQaRepair` 结果只给一句可读结论 + 刷新，不逐键渲染 | **成立，可接受** ✅ | `run_semantic_pipeline` 的 result 是多键异构字典，逐键渲染属 UI 细化；本轮保证了「有反馈、不静默」（`qa-repair` 按钮 + 结果条 + 刷新） |

---

## 3. 发现的问题与归属

### B5-O1 · **P3** · 归属 **Engineer** · `move_contains_secret` 被拒后，留痕仍把秘密写进 `MoveLog`

- **位置**：`backend/app/generation/play_world.py:651-655`（`rejected()` 把 `to` 与 `reason` 原样写进
  `MoveLog`）× `:664-665`（秘密判定在 `to`/`reason` 上）。
- **复现**（实测）：

```python
from app.generation import play_world as pw
S = {"chapter":1,"place":"北港","cast":[{"name":"秋","secret":"秋的女儿在城南"}],
     "engine_cards":[],"place_nodes":[{"name":"北港","neighbors":["码头"]},{"name":"码头"}]}
st = pw.aggregate([{"id":1,"changes":[],
                    "move":{"to":"码头","cost":1,"reason":"因为秋的女儿在城南"}}],
                  scene=S, secrets=["秋的女儿在城南"])
pw.to_payload(st)["places"]["moves"]
# → [{"...","reason":"因为秋的女儿在城南","accepted":false,
#       "reject_reason":"move_contains_secret：..."}]
```

- **期望**：R7 / 批次 1 的 P2 已确立口径——「被拒条目**逐字段**抹掉含秘密的部分，且
  `reject_reason` 不带 target」；这里被拒的 `MoveLog` 应该把含秘密的 `reason`（或 `to`）抹空，
  保留 `accepted=false` 与 `reject_reason` 以便审计。**实际**：秘密原样留在
  `world_state.places.moves[].reason`（若秘密在 `to` 里，`to` 也留）。
- **影响面**：**不进提示词**（我验了 `render_for_prompt` 里搜不到秘密，`_places` 的 prompt 投影
  只有 `current/nodes/adjacency/budget_left`），只随 `world_state` 回给作者自己的前端 → 故定 **P3**
  （不是 P2）。但同一份 payload 里 `ledger` 早已逐字段脱敏，`moves` 漏了 → 同判据两套口径。
- **修法（一对）**：给 `_apply_move` 加一个 `secret_clean` 形参或在 `rejected()` 里判
  `if code.startswith("move_contains_secret"):` 把 `to`/`reason` 置空（`reason` 换成固定串或
  `""`），与 `_rejected()`（`play_world.py:201-227`）同款。
- **留痕**：`tests/test_qa_core3_p1p2.py::test_rejected_move_does_not_keep_the_secret_in_the_move_log`
  （`xfail`，non-strict，修好会 XPASS 不会红）。

### 观察项（不阻断）

- **B5-O2** · `project_public()` 在「**只有 `places`、没有任何 `objects`**」时仍返回 `None`
  （`play_world.py:1052-1054` 的 `if not projected: return None` 在 `places` 之前）：即作者开了
  场景地图但还没产生任何对象变更时，`writer_snapshot` 的 `world_state` 是 `None`，地图在写手
  投影里看不到。规格只说「有节点时加 `places`」（§3.3），没规定这种情形；**影响很小**
  （地图是文游玩法辅助，写手侧主要看 objects）。建议后续在 `places.nodes` 非空时放行。
- **B5-O3** · 实现记录 §12 的 +76 构成里有记账笔误：`play_world 20`（实际 **19**）、
  `theatre 4 + 1`（实际 **5**）、`outline_proposal 1`（实际**本轮 +2**，另有 B4-O1 修复的 +7）。
  总数 76 与我的逐类相减一致；仅文档记账。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| `{r["id"] for r in catalog.RULES}` | `RULES` 是 `Rule` dataclass（属性 `.id` 不是下标） | 改 `.id` |
| 以为「不传 exempt 时 p_dash 会把 rewrite 拦下」 | before/after **都不带**豁免时是自洽的（都含 p_dash），照样能采纳 | 改成两侧分数各自等于「带同一份 exempt 的 `build_report`」的断言 |
| 地图数据里给「镇上」也声明了「北港」，却断言「北港—码头」是唯一邻接 | 反向边补齐后 北港↔镇上 也连通 | 把数据改成链（镇上只由码头声明），连带修了 `not_adjacent` 与分支两条用例 |
| 断言「秘密不进 `to_payload`」 | **它确实进了** → 由此发现 **B5-O1** | 把该断言改为 xfail 用例，另一条只断言 prompt 侧干净 |
| 一次 rerun 把两处凝视都消掉，却断言能跑第二次 | 原文 2 处凝视、一次只消一处；我第一版回复把两处都改了 | 改成每轮只改一处，再跑两次分别计数 |
| `/api/projects/1/story-plan` | 路由前缀是 `/story-room` | 改 URL |
| 只桩了 `app.llm.provider.get_assistant_provider` | `routers/story_plan.py` 在模块级 `from ... import`，有自己的引用 | 同时桩 `story_router.get_assistant_provider` |

**源码侧零改动**：`git diff --stat` 对已跟踪文件为空（只有我新增的 2 个测试文件未跟踪）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_core3_p1p2.py` | 42 条（41 通过 + 1 xfail）：A9 豁免（金标计数/缺省全等/label 不生效/四处同步/同 exempt 双侧/lessons 注入尾部/`_flavor_exemptions` 只吃 id）、A11（force_mode 不越 off、`report` 下可手跑、原稿只首次、count/passes、无轮次不写、`summarize` 零调用、源码级无第二套循环）、A10（status 跟随 mode，缺省 shadow）、B16/B17（三处空则不出键、反向边、兜底、R13–R17 五类、分支隔离、moves 封顶、`_place_rule`、seed 带 places 无 moves、`Result.move` 边界）、C9/C10-a（`proposal_gate` 三态、`accept` 门禁 409 且仍 pending、pass 写 gate、`deep=false` 不拦、`mode=propose` 两行 + detail + 幂等 + 422 + extra=forbid、`_TITLE_RE`）、P4 三条 |
| `frontend/tests/vitest/qaCore3P1P2.test.ts` | 7 条：折叠节默认关闭 + 八个 testid、diff 复用 `compareManuscripts` + 摘要未同步提示、V7 常驻元素、地点面板 `v-if="places"` 与兜底标注、`theatre-to-writing` 带 query + 写作面板预填、`propose` 模式与 `startOutlineQaRepair`、Z4 的 `kind` 联合与守卫扩到 `repair` |
| `docs/QA-core3-p1p2.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261225-core3-p1p2-qa.xml`。
