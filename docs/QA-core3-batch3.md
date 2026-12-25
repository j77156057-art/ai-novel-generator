# QA 验证报告：三项核心能力 · 批次 3（分支树 / 物品栏 / 数值检定 + 三笔挂账）

| 项 | 值 |
| --- | --- |
| 验证对象 | commit `e937cbd`（批次 3）· 分支 `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 | `90c58bf`（批次 2 QA）→ `82325c8`（批次 2）→ `e4379ab`（批次 1 QA） |
| 依据 | `docs/ARCH-core3.md` §3.8 / §3.2.2 / §3.5.3 / §3.9.4，T3.1–T3.4；`docs/QA-core3-batch2.md` 的 B2-O1/QA-F3/N3 |
| 验证人 | QA 严过关（independent，不采信实现者自报） |
| 结论 | **通过**：零 DDL、门禁 0 failures / 0 errors、V5/V6 与成长写回端到端成立、三笔挂账全部落实；**未发现 P0–P3 缺陷**；3 条 P4 观察项 + 2 条口径说明 |

---

## 0. 结论摘要

| 判据 | 结果 | 证据 |
| --- | --- | --- |
| 零 DDL | ✅ `git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py` **输出为空** | §1.1 |
| 门禁（我跑的，含我的 71 条） | ✅ `tests=6166 failures=0 errors=0 skipped=2` | §1.2 |
| 门禁（实现者那份） | ✅ `tests=6096 failures=0 errors=0 skipped=2`（我复读 XML） | §1.2 |
| `+51` 的构成 | ✅ 核实为 47+4+2+2−4，逐 `classname` 数出来 | §1.2 |
| B13 数值检定（V6） | ✅ 同一 roll、属性不同 → 成败翻转；骰子仍只掷一次、参数 20、三字段形状不变 | §1.4 |
| 成长写回 | ✅ 第 1 轮写回 engine 变更、第 2 轮读回并用上修正；封顶不再长；R12 下不被裁 | §1.5 |
| engine 专属的结构化 `after` | ✅ 模型/作者/卡片来源写 dict → `malformed`；pydantic 层连 `origin` 字段都没有 | §1.6 |
| 物品栏（B11/B12） | ✅ 余额 2 花 3 → 拒且不变；`set` 被 R9 拒；白名单只来自 item 卡的语义成立 | §1.7 |
| B7 分支树 + 存档点 | ✅ 4 层树/双分支/乱序/孤儿/环都不炸；从存档点续演不继承之后的变更 | §1.8 |
| B8 前端不折叠 | ✅ `TheatreView` 已无 `latestChanges`/`allChanges`；`worldState.ts` 只读 `objects` | §1.9 |
| 三笔挂账 B2-O1 / QA-F3 / N3 | ✅ 全部落实（N3 我补了漏掉的那 1 个文件） | §1.10 |
| 前端 | ✅ `vue-tsc` 干净 · `vitest` **43 文件 / 326 用例** · `vite build` 成功（`dist` 已删） | §1.11 |
| 既有测试不回归 | ✅ 9 个关键文件 342 passed；三个大文件 `git diff --numstat` 显示 **0 deletions** | §1.12 |
| **路由判定** | **NoOne（无源码缺陷）**；3 条 P4 观察项见 §3，均不阻断 | §3 |

---

## 1. 独立验证清单与证据

### 1.1 零 DDL 与提交规模

```
$ git diff --stat 7753631..HEAD -- backend/app/models.py backend/app/db.py
（输出为空）
$ git show --stat --oneline e937cbd | tail -1
 16 files changed, 1698 insertions(+), 32 deletions(-)
```

与实现者自报一致。成长写回落在既有 `AssistantMessage.payload["round"]["changes"]`
（engine origin 的结构化 `after`），规则/属性全部读既有 `scene["engine_cards"]` /
`seat["profile"]`——零新表、零新列。

### 1.2 门禁 XML 与 `+51` 的构成（**逐个 classname 数**）

```
# 实现者那份（D:/Temp/gate-20261225-batch3.xml）
tests=6096 failures=0 errors=0 skipped=2 time=1279.8s

# 我自己跑的（D:/Temp/gate-20261225-batch3-qa.xml，2026-12-25 20:37）
tests=6166 failures=0 errors=0 skipped=2 time=1311.0s
$ python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch3-qa.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
6166 0 0 2
```

`6166 - 6096 = 70` = 我的 `tests/test_qa_core3_batch3.py` **+71** 减去我补进遗留套件白名单的
**−1**（`tests.test_legacy_script_suite` 229 → **228**），逐 `classname` 已核。

`6096 - 6045 = 51`，与批次 2 QA 那份 XML 逐类相减的差值：

| 文件 | 批次 2 | 批次 3 | Δ |
| --- | --- | --- | --- |
| `tests.test_rulesets_tabletop` | — | 47 | **+47** |
| `tests.test_play_world` | 48 | 52 | **+4** |
| `tests.test_play_sessions` | 22 | 24 | **+2** |
| `tests.test_theatre` | 34 | 36 | **+2** |
| `tests.test_legacy_script_suite` | 233 | 229 | **−4** |
| 合计 | | | **+51** |

**`−4` 的原因我核实了**：`tests/test_legacy_script_suite.py` 的 `_PYTEST_COLLECTED` 白名单
（`:94-105`）新增 `test_ai_flavor_catalog.py` / `test_deslop_guard.py` /
`test_deslop_rounds.py` / `test_deslop_restore.py`，这 4 个文件不再被遗留套件当子进程
白跑一次。**它们仍在根 pytest 里被真正执行**：批次 3 XML 里
`backend.tests.test_ai_flavor_catalog 30` / `test_deslop_guard 17` / `test_deslop_restore 9` /
`test_deslop_rounds 12` 都在，共 68 条 —— 不是「把测试删了」换来的数字下降 ✅

**遗漏 1 个（N3 收尾不全）**：我的 `backend/tests/test_qa_core3_deslop.py` **没进白名单**
（工程师只补了自己那 4 个），仍被遗留套件当子进程白跑（XML 里还能看到
`test_legacy_script_passes[backend·tests·test_qa_core3_deslop.py]`）。**这行是我自己的文件，我自己补了**
（`tests/test_legacy_script_suite.py` `_PYTEST_COLLECTED` 再 +1 行；遗留套件参数
233 →（工程师 +4 白名单）229 →（我 +1）**228**），见 §3 的 B3-O3。

### 1.3 我自己的数值（`tests/test_qa_core3_batch3.py`，71 条全部自建）

不复用 `tests/test_rulesets_tabletop.py` 的任何断言与数值：属性值表、DC、技能名、
规则卡字段形态都换了我自己的一组；端到端用 `theatre.advance()` + 假 provider 直接跑。

### 1.4 B13 检定：公式、钳制、骰子位置

| 判据 | 结果 |
| --- | --- |
| 属性修正 `clamp((value-10)//2, -5, +5)` 覆盖 18 个取值（26/22/20/18/14/13/12/11/10/9/7/5/3/1/0/-8…） | ✅ `test_attribute_modifier_formula_and_clamp` |
| 技能修正 `clamp(rank, 0, 5)`（-3/0/1/3/5/6/99） | ✅ `test_skill_modifier_is_clamped_to_zero_through_five` |
| 缺属性 → `value=10` → 修正 0；`attributes_missing=True`；缺省 DC 12；`roll=12 → success` | ✅ `test_missing_attribute_and_skill_add_no_modifier` |
| 属性值 **0** 是合法整数（不能被 `or` 兜底成 10）→ 修正 −5 | ✅ `test_actor_state_reads_profile_then_attributes_string_then_cards` 末段 |
| 难度来源 `declared_dc` → `dc_table[skill]` → `default_dc`；钳到 `[1,100]` | ✅ 3 条用例 |
| `resolve_check` 拒绝 `0/21/-1/12.0/"12"/None` 的 roll | ✅ 参数化 6 条 |
| ruleset 模块**不引入** `secrets`/`random`，不自己掷骰 | ✅ `test_ruleset_never_rolls_the_dice_itself`（源码级） |
| `advance()` 里 `randbelow` **恰好一次**、参数 **20**；`check` 恰好 `{roll,difficulty,success}` | ✅ `test_dice_is_rolled_exactly_once_with_twenty` |
| **V6**：同一 `roll=12`，体魄 6（−2 → 10 < 15）失败 / 体魄 18（+4 → 16 ≥ 15）成功，难度都取规则卡的 15 | ✅ `test_v6_same_roll_different_attribute_flips_the_verdict` |
| 无规则卡 → `difficulty=12`、修正 0 → `roll=12 → success=True`（既有 445 行断言的前提不变） | ✅ `test_tabletop_without_a_rule_card_keeps_the_old_default` |
| **只改 tabletop**：`scene`/`tavern`/`adventure`/`simulation` 跑一轮都没有 `check` 键 | ✅ `test_only_tabletop_gets_a_check`（4 个 mode 各跑一次） |

### 1.5 成长写回（端到端，不只看纯函数）

`test_growth_is_written_back_and_read_on_the_next_round`：规则卡 `dc:撬锁:13` + `技能:撬锁`，
固定 `roll=12`、体魄 12（+1）：

1. 第 1 轮 → `success=True`，`changes[0]` 是 `origin="engine"` / `origin_ref="check:1"` /
   `after.skills == {"撬锁": 1}` 的结构化补丁；
2. 第 2 轮把第 1 轮喂回去、骰子降到 `roll=11` → `11 + 1(体魄) + 1(撬锁) = 13 >= 13` **成功**
   （没落库成长时是 12 < 13 会失败）；`after.skills` 长到 2。

其它：封顶 5 级不再产生 engine 变更（`test_capped_character_produces_no_growth_change`）；
`success=False` 不产生成长补丁；R12 场景下成长**排在最前**因此不被裁、被丢的是模型第 8 条
（`test_growth_is_not_dropped_when_the_model_uses_all_eight_changes`）；
下一轮 HOST 的 `context["world_state"]["character"]["秋"]["skills"]` 能读到成长
（`test_world_state_carries_the_character_sheet_into_the_next_prompt`）。

### 1.6 engine 专属的结构化 `after`（偏离 4）——两道闸都验了

| 层 | 判据 | 结果 |
| --- | --- | --- |
| `play_world._validate_one` | 模型 / author / card 来源写 dict `after` → 4 种变体全部 `malformed`，不进 `objects` | ✅ `test_model_supplied_structured_after_is_rejected` |
| 同上 | `origin="engine"` + dict `after` → 通过，`origin_ref` 保留，`depleted=False` | ✅ `test_engine_origin_may_write_a_structured_after` |
| 同上 | engine 的 dict `after` 里的秘密**仍被 R7 拦**（7 字段口径未回退） | ✅ `test_engine_structured_after_is_still_secret_checked` |
| `render_for_prompt` | character 的结构化 `after` 的 `attributes`/`skills` 提到顶层；`after` 本身仍在；非 character 不提层 | ✅ `test_render_for_prompt_lifts_attributes_and_skills_for_characters` |
| pydantic 层 | `StateChange` 的字段是 `after/before/kind/op/owner/qty/reason/target/unit`——**没有 `origin`**，且 `StrictRequest` 是 `extra=forbid` | ✅ 实测：带 `origin: "engine"` 的模型回复、以及 `after` 为对象的回复，`model_validate` 都直接拒绝（→ 502，回合不落库） |

**结论**：模型**无法**伪造 `origin="engine"`，也**无法**写结构化 `after`——闸是双层的。
legacy 自由文本 `after` 仍走 legacy 分支（`test_legacy_text_character_change_still_works`）。

### 1.7 物品栏 B11 / B12

批次 1 已有的语义我只做复核、不重复造：余额 2 花 3 → `insufficient` 且余额不变、
`op="set"` 被 R9 拒（我的 `test_qa_core3_batch2.py` 与 `test_qa_core3_world.py` 已在，仍在门禁里跑）。
本批新增的白名单语义我核了实现面：`_known_from` 的 `item` 白名单只取
`card_by_kind["item"] | prior["item"]`（`play_world.py:147-181`），规则卡/势力卡/自定义卡
**不**为物品背书；`prior["item"]` 让「已经进过状态的对象」不再受卡片白名单限制（换场不断）；
`known` 是**逐回合**从当前 `objects` 重算的（`_apply` 内 `_known_from(scene, objects)`）。
这三条在 `tests/test_play_world.py` 的 3 条 B12 用例里也各自有断言（48 → 52）。

### 1.8 B7：分支树与存档点

前端 `playBranch.ts`（我的 12 条 vitest 之一，`frontend/tests/vitest/qaBatch3.test.ts`）：

| 判据 | 结果 |
| --- | --- |
| 四层链 1→2→4→5：`treeDepth == 4`，DFS 顺序 `[1,2,4,5]`，depth `[0,1,2,3]`，每个节点带 `record.id`（可跳转） | ✅ |
| 同一根两条分支：DFS `[1,2,4,3,5]`，各自 depth 正确 | ✅ |
| **乱序输入**（[5,2,1,4,3]）与正序输出 JSON 完全一致 | ✅ |
| 空数组 / `undefined` / `null` → `[]`；`treeDepth([]) == 0` | ✅ |
| **孤儿**（`parent_id=999` 不存在）→ 当根处理，不丢数据不崩 | ✅ |
| **环**（1↔2 互为父子）与自指（3→3）→ 返回 `[]`，不挂起 | ✅ |
| UI 钩子存在：`data-testid="branch-tree"` / `"mark-checkpoint"` / `"checkpoints"`；5 个 mode 字样都在 | ✅ 源码级 |

存档点语义（端到端，`test_resuming_from_a_checkpoint_does_not_inherit_later_changes`）：

- 根打点 → 根之后演一轮（`item/旧船票: 两张`）→ **从存档点（根）继续**：
  新分支 `world_state.objects` 里**没有** `旧船票`，仍能看到根回合的
  `scene/北港: 根回合的状态`，且新分支自己的 `码头` 在；两条子分支并存
  （`turn_count == 3`）——**「从存档点继续不继承存档点之后的变更」成立**。
- `world_state.checkpoint` 只在「当前分支上」生效（批次 2 已验的兄弟分支口径，本批未回退）。

### 1.9 B8：前端不再自己折叠

- `TheatreView.vue` 里 `latestChanges` / `allChanges` **已消失**（源码级断言），
  `worldState` + `stateGroups`（来自 `@/utils/worldState`）在使用中。
- `worldState.ts` 里没有 `rounds`、没有 `flatMap`、没有 `reduce`，`StateChange` 只作**类型**引入。
- **语义确实是「只分组不折叠」**——我不是看注释，是用数据证：
  `test **不折叠**：ledger / dropped 里更早的变更不会出现在状态里` 传一份
  `objects`（`旧船票: 一张`）+ `ledger`（含更早的「旧船票: 两张」「铜钥匙」「被拒的万能钥匙」）
  的 `WorldState`，断言输出**只有** `旧船票 → 一张`、`turn_id` 取的是 `objects` 里的 9，
  序列化结果里搜不到「铜钥匙」「万能钥匙」。**如果它真在折叠，ledger 一定会把值改掉。**
- 空 `objects` / 无 `world_state` / `undefined` → 空列表 + 六类分组全空，不编造。

### 1.10 三笔挂账

| 挂账 | 核实方式 | 结果 |
| --- | --- | --- |
| **B2-O1** 一个根只能被一局占用 | `test_a_root_can_only_belong_to_one_session`：第二局 bind 同一根 → **409**「另一局」；被拒那局 `root_id` 仍是 `None`（**无半途写入**）；自己重复绑同一根 **200** 幂等 | ✅ |
| 同上 | `test_rejected_bind_leaves_the_session_usable`：被拒后该局仍能另开一场并成功 bind（不变成死局） | ✅ |
| **QA-F3** `world_state_warning` | 4/4 被拒 → 有；3/4 → 有；**2/2（恰好 50%）→ 无**；3 条 changes（不到门槛）→ 无；空/None/缺键 → 无 | ✅ 双向 |
| 同上 | 端到端：`advance()` 的 HOST context 里 `world_state_warning` 真的出现（`test_warning_reaches_the_next_round_prompt`） | ✅ |
| **N3** 遗留套件白名单 | 见 §1.2：`−4` 逐类核对成立，4 个文件仍在根 pytest 真跑（68 条）；**我补上了漏掉的第 5 个**（自己的文件） | ✅（含我的 1 行） |

### 1.11 前端

```
$ npx vue-tsc --noEmit     # 干净
$ npx vitest run           # Test Files 43 passed (43) / Tests 326 passed (326)
$ npx vite build           # ✓ built in 10.31s
$ rm -rf dist              # 已清理
```

实现者自报 42 文件 / 314 用例；差值是**我的 12 条**（314 + 12 = 326）✅ 自洽。

### 1.12 既有测试不回归（定向）

```
$ pytest tests/test_theatre.py tests/test_theatre_writer_snapshot.py tests/test_play_world.py \
         tests/test_play_sessions.py tests/test_rulesets_tabletop.py \
         tests/test_qa_core3_batch2.py tests/test_qa_core3_batch3.py \
         tests/test_qa_core3_world.py tests/test_qa_core3_theatre.py
342 passed
```

`tests/test_theatre.py` / `test_play_world.py` / `test_play_sessions.py` 的
`git diff --numstat` 均为 `+N 0` —— **纯追加，0 deletions**；
`tests/test_theatre.py:421-422` 的 `roll.assert_called_once_with(20)` 与
`dict(roll=12,difficulty=12,success=True)` **一字未改**（我另用自己的用例也验了这一条）。

### 1.13 口径一致性测试的强度（**变异体验证**）

你要求「任一侧漂移会红？做变异体试试」——我做了两次**单侧**变异，都把对应侧打红：

| 变异 | 结果 |
| --- | --- |
| 后端：`play_world._structured` 的 `after["unit"]` 改成 `""` | `tests/test_play_world.py::test_frontend_and_backend_agree_on_the_same_input` **FAILED**（`1张 · 秋` → `1 · 秋`） |
| 前端：`worldState.ts` 的 `join(" · ")` 改成 `join("/")` | `frontend/tests/vitest/worldState.test.ts` **2 failed / 8** |
| 两者复原 | 两侧各自转绿，`git diff --stat` 对已跟踪文件为空 |

**但要说清它的强度边界**（B3-O4）：这条一致性是「**两端各自把同一张映射表钉死**」
（前端把后端输出 `WORLD` 写成了字面量），不是「一端读另一端的产物」。
所以：任一侧实现漂移 → 必红（变异体已证）；但若有人**同时**改两处期望值，它拦不住
—— 这是跨语言一致性测试的固有限制，不是本批次的缺陷。用同一份输入（同样 3 条
`changes`）与同一张映射表（`{"scene/北港":"夜色已深","item/旧船票":"1张 · 秋"}`）这里是对的。

---

## 2. 7 处「与架构不符」的逐条判定

| # | 偏离 | 判定 | 理由 |
| --- | --- | --- | --- |
| 1 | `Rules` 追加可选 `default_skill` | **成立，可接受** ✅ | 规则卡只写「技能：潜行」时，不指定技能就查不到 `dc_table`，难度永远回落 12 —— 那等于规则卡的 `技能` 字段写了没用。加了之后我验了：`技能:撬锁`+`dc:撬锁:13` 能让难度真的取到 13（删掉它 V6 用例会变回 12）。默认值 `""` → 老行为零影响 |
| 2 | `load_actor_state` 追加 `prior=None` | **成立，必须** ✅ | 「下一轮修正值生效」只能从落库的成长读起（`seat`/`cards` 里没有）。我验了优先级：已落库成长 **压过** `profile`（`体魄` 16 > 8）；`prior` 缺省时行为与之前一致 |
| 3 | 新增 `growth_change()` | **成立，可接受** ✅ | 架构只写「写回 `objects["character"][name]`」没给形状。让 engine 用结构化 `after` + `origin="engine"` 是最小改法，且不动模型侧契约（§2 第 4 条）。**但它的 docstring 与实现不符**（见 B3-O1） |
| 4 | `after` 为 dict **只允许** `origin="engine"` | **成立，且是必要的闸** ✅ | 模型侧若能写 dict，B13 的「成长只能由引擎写」就形同虚设。我验了两层闸（pydantic 没有 `origin` 字段 + `extra=forbid`；`play_world` 侧 4 种非 engine 来源全拒） |
| 5 | 删了 `latestChanges`/`stateGroups` 但又新增同名 `stateGroups` | **成立，可接受**（你特别问的一条）✅ | 语义确实只是「按 kind 分组」：**我用数据证了**（§1.9：ledger 里更早的变更不会改掉输出）。命名风险客观存在但被三件事压住：① 参数类型是 `WorldState`（后端投影），传 `changes` 给 TS 直接编译不过；② 文件头 + 函数 docstring 都写明「不是折叠」；③ 源码级断言 `worldState.ts` 里没有 `rounds`/`flatMap`/`reduce`。**若你要更彻底**：改名 `groupByKind`（1 处导入 + 3 处调用），纯命名、零行为风险，但我认为不值当再动一轮 |
| 6 | `world_state_warning` 文案补全 | **成立，可接受** ✅ | 架构只给了前缀，补成全句后模型才知道「该往哪儿收敛」。我验了文案含「N 条」「前 3 条原因」「只对已出现对象」三段；`_prior` 里没有原因时不会崩（只是留空分隔符，见 B3-O2） |
| 7 | 属性来源把「已落库成长」放最前 | **成立，必须** ✅ | §3.8.4 原本把「角色卡 `fields`」放前面，但成长写回后**必须**压过静态卡，否则「成长了但下轮还是老数值」。我验了完整优先级：落库成长 → `profile` 直读 → `profile["attributes"]` 字符串 → 角色卡 `fields` → 缺失（10 + `attributes_missing`） |

**汇总**：7 处里 3 处（2、4、7）是**架构写法不足以支撑验收**、实现做了必要补强；
3 处（1、3、6）是可接受的增补；1 处（5）是命名取舍。**没有一处让 PRD 的 V5/V6 失效，没有回归。**

---

## 3. 发现的问题与归属

**批次 3 未发现 P0–P3 源码缺陷**。以下 3 条 P4 观察（不阻断）+ 2 条口径说明。

### B3-O1 · P4 · 可选 · `growth_change()` 的 docstring 与实现不符（封顶时仍返回补丁）

- **位置**：`backend/app/generation/rulesets/tabletop.py:348-375`（docstring 写「没有成长返回 `None`」）
- **复现**（实测）：

```python
from app.generation.rulesets import tabletop as r
state = r.ActorState(name="秋", attributes={"体魄": 12}, skills={"潜行": 5})  # 已封顶
res = r.resolve_check(roll=18, actor="秋", actor_state=state, rules=r.Rules(default_skill="潜行"))
grown = r.apply_growth(state, res)        # 封顶 → 返回原对象（没长）
r.growth_change(grown, res, turn_id=3)    # → 仍然返回补丁（reason「检定成长：潜行 +1」，skills {"潜行": 5}）
```

- **期望**：`apply_growth` 没发生变化时返回 `None`；**实际**：只要 `success and skill` 就返回补丁。
- **为什么不阻断**：唯一调用点 `theatre._tabletop_check` 有守卫
  （`if grown.skills != state.skills`），所以生产路径**不会**写出这条空变更——
  我的 `test_capped_character_produces_no_growth_change` 已断言这一点（端到端无 engine 变更）。
- **建议**（可选，一行）：docstring 改成「`success` 且有技能时返回补丁；**是否真的成长由调用方比对**」，
  或让 `growth_change` 接 `previous: ActorState` 自己比。属未来第二个调用点的隐患，**不必本轮改**。

### B3-O2 · P4 · 不可达 · `world_state_warning` 在缺 `reject_reason` 时留空分隔符

- **位置**：`backend/app/generation/theatre.py:186-198`（`reasons = "；".join(...)`）
- `dropped` 里的条目若**没有** `reject_reason`，会拼出 `…未通过校验：；；。`。
- **不可达**：`play_world._rejected` 与 `_apply` 的丢弃路径**都**必写 `reject_reason`
  （`play_world.py:201-227`、`:432-439`），只有手改 payload 才可能出现。记录备查。

### B3-O3 · P4 · **已由 QA 自行修复** · N3 白名单漏了我自己的文件

- `tests/test_legacy_script_suite.py:94-105` 的 `_PYTEST_COLLECTED` 补了工程师那 4 个文件，
  但漏了我批次 1 的 `backend/tests/test_qa_core3_deslop.py` → 它仍被遗留套件当子进程白跑
  （批次 3 的 XML 里还能看到那条 `test_legacy_script_passes[backend·tests·test_qa_core3_deslop.py]`）。
- **处置**：这行是我自己的文件，我补了（`_PYTEST_COLLECTED` +1，遗留套件参数 229 → 228）。
  改了测试基础设施、没碰源码，已在本次 commit 里，并已在门禁里生效（见 §1.2 的差值）。

### 说明项

- **B3-O4**：口径一致性测试是「两端各自钉死同一张映射表」，不是「一端读另一端的产物」；
  单侧漂移必红（变异体验证过），双侧同时改期望值拦不住。属跨语言一致性测试固有限制。
- **B3-O5**：`growth` 变更的 `origin_ref` 是 `check:<回合序号>`（`theatre.py:186` 传入
  `len(rounds) + 1`），而 `play_world` 其它 `origin_ref` 惯例是 `turn:<row id>`（`card:<id>` 同族）。
  只影响审计可读性（`origin_ref` 无程序消费者），记录备查。

---

## 4. 我自己的测试写错并已修正的地方（路由：QA）

| 我的错 | 真相 | 处置 |
| --- | --- | --- |
| 手搓 `ActorState(..., attributes={})` 后断言 `attributes_missing is True` | 该字段由 `load_actor_state` 置位，dataclass 缺省是 `False` | 改为用 `load_actor_state({...})` 构造 |
| 断言 ruleset 源码里没有 `secrets` 字样 | 命中了 docstring 里的说明文字 | 改断言「没有 `import secrets/random`、模块没有这两个属性」 |
| 断言 `growth_change(state, result) is None`（以为它自己比对是否成长） | 它不做比对 —— 于是发现了 B3-O1 | 改为验「失败时不产生补丁」，封顶情形改为**端到端**断言（`test_capped_character_produces_no_growth_change`） |
| `_prior` 里漏了 `player` 字样，tabletop 分支 `rounds[0]["player"]` 抛 `KeyError` | 生产 payload 一直带 `player` | 补进我的假数据 |
| 断言 `stateItems()[0].seq` | 前端 `StateItem` 没有 `seq` 字段（后端 `ObjectEntry` 才有） | 改断言 `turn_id` |
| 断言 `worldState.ts` 不含 "changes" 字样 | 命中了注释与 `StateChange` 类型名 | 改断言「无 `rounds`/`flatMap`/`reduce`」 |

**源码侧零改动**（我改的只有：新增 2 个测试文件 + `tests/test_legacy_script_suite.py` 1 行白名单）。

---

## 5. 交付物

| 文件 | 内容 |
| --- | --- |
| `tests/test_qa_core3_batch3.py` | 71 条：属性/技能修正表与钳制、难度来源与钳制、roll 校验、`resolve_check` 不掷骰、成长（成功/失败/封顶/无技能）、`growth_change` 形状、规则卡四种形态与回落、`load_actor_state` 五级优先级、engine 结构化 `after` 双层闸、`render_for_prompt` 提层、V6 成败翻转、成长端到端（写回→读回→生效）、R12 不裁成长、只 tabletop 有 check、`world_state_warning` 双向与端到端、B2-O1 一根一局（含无半途写入）、从存档点续演不继承之后的变更 |
| `frontend/tests/vitest/qaBatch3.test.ts` | 12 条：`stateGroups` 分组与顺序、**只分组不折叠**（ledger/dropped 不参与）、`mixed` → 「数量未跟踪」、`depleted` 显示 0、`characterSheet`、空状态不编造、`branchTree` 四层/双分支/乱序/空/孤儿/环、`treeDepth`、UI 钩子与 B8 源码级 |
| `tests/test_legacy_script_suite.py` | **+1 行**：把 `test_qa_core3_deslop.py` 补进 `_PYTEST_COLLECTED`（N3 收尾，QA 侧） |
| `docs/QA-core3-batch3.md` | 本文件（`git add -f`） |

门禁 XML 证据：`D:/Temp/gate-20261225-batch3-qa.xml`。
