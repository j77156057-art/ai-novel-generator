# 实现记录：三项核心能力 · 批次 3（分支树 / 物品栏 / 数值检定 + 三笔挂账）

| 项 | 值 |
| --- | --- |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `90c58bf`（QA 批次 2） |
| 实现规格 | `docs/ARCH-core3.md`（T3.1 / T3.2 / T3.3 / T3.4）+ QA 批次 2 的 B2-O1 / QA-F3 / N3 |
| 零 DDL | `git diff --stat backend/app/models.py backend/app/db.py` **为空** |

---

## 0. 改动文件

| 任务 | 文件 |
| --- | --- |
| **B2-O1** 一个根只能被一局占用 | `backend/app/routers/play.py`（`bind_root` 加占用检查）；`tests/test_play_sessions.py`（+1） |
| **QA-F3** `world_state_warning` | `backend/app/generation/theatre.py`（`world_state_warning()` + `WARNING_*` + `advance()` 注入）；`tests/test_theatre.py`（+2，双向） |
| **N3** 遗留套件白名单 | `tests/test_legacy_script_suite.py`（`_PYTEST_COLLECTED` +4） |
| **T3.1** 分支树 + 存档点 + 状态面板 | `frontend/src/views/TheatreView.vue`（删折叠、读 `world_state`、分支树、存档点）；**新** `frontend/src/utils/worldState.ts`、**新** `frontend/src/utils/playBranch.ts`；**新** `frontend/tests/vitest/worldState.test.ts`、**新** `frontend/tests/vitest/playBranch.test.ts`；`tests/test_play_sessions.py`（+1 存档点续演） |
| **T3.2** 物品栏结构化 + 来源白名单 | `backend/app/generation/play_world.py`（engine origin 的结构化 `after`）；`frontend/src/utils/worldState.ts`（`mixed` → 「数量未跟踪」）；`tests/test_play_world.py`（+3 B12 + 1 口径一致性） |
| **T3.3** 数值检定 + 属性/规则来源 | **新** `backend/app/generation/rulesets/__init__.py`、**新** `backend/app/generation/rulesets/tabletop.py`；`backend/app/generation/theatre.py`（`_tabletop_check` + `advance()` 接线 + 成长写回）；**新** `tests/test_rulesets_tabletop.py`（47 条） |
| **T3.4** 门禁 | 见 §6 |

---

## 1. 三笔挂账

### B2-O1 · 一个根只能被一局占用

`bind_root` 在写入前查「本项目里是否已有**别的** `play_session` 绑了这个 `root_id`」→ 409
「这场排演已经属于另一局，请另开一场。」。
自己重复绑同一个根仍然幂等 200（既有语义不变）；被拒的那一局保持未绑定状态（无半途写入）。

### QA-F3 · `world_state_warning`（ARCH §3.5.3）

`theatre.world_state_warning(rounds)`：上一轮 `changes >= 4` 且 `dropped / changes > 50%` →
`public["world_state_warning"] = "上一轮有 N 条状态变化未通过校验：<前 3 条 reject_reason>。请只对 world_state 里已经出现的对象做变更，不要凭空添加人物、道具或规则。"`

- 提示词层收敛，**不阻断、不报错**；丢弃条目本身仍进 `round["dropped"]`。
- 双向测试：达标注入（3/4 被拒）+ 不达标不注入（1/2 被拒）。

### N3 · 遗留套件白名单

`tests/test_legacy_script_suite.py` 的 `_PYTEST_COLLECTED` 补进
`test_ai_flavor_catalog.py` / `test_deslop_guard.py` / `test_deslop_rounds.py` /
`test_deslop_restore.py`（注释写明「新增同类文件时两边同步」）。
这 4 个文件本来就由根 pytest 真正收集，之前被遗留套件当子进程白跑一次。

---

## 2. T3.1 · 分支树 + 存档点 + 状态面板（B7 + B8）

### B8：前端不再自己折叠

- **删掉** `allChanges` / `latestChanges` / 旧 `stateGroups`（`TheatreView.vue` 原 `:107-120`）。
- 新增 `frontend/src/utils/worldState.ts`：只做「把后端已经折好的
  `world_state.objects` 按 kind 分组 + 渲染成一行字」，**不含任何后写覆盖前写的语义**。
- 状态面板（角色 / 关系 / 资源与道具 / 规则与场景）全部改读 `worldGroups`；
  `characterStates` 也从 `world_state` 取（不再从 `rounds[].changes` 找）。
- 源码级断言：`TheatreView.vue` 里不再出现 `latestChanges` / `allChanges`，
  `worldState.ts` 里不出现 `rounds.flatMap`。

### 口径一致性测试（④）

前端不再折叠，所以「一致性」= **同一份输入 → 同一张 `(kind, target) → 展示文本` 映射**：

- `frontend/tests/vitest/worldState.test.ts`：固定 payload（与后端 `to_payload` 同形）→
  `{"scene/北港": "夜色已深", "item/旧船票": "1张 · 秋"}`。
- `tests/test_play_world.py::test_frontend_and_backend_agree_on_the_same_input`：
  用**同一份 `changes`** 跑后端 `aggregate()`，断言同一张映射表。
  任一侧漂移都会红。

### B7：分支树

- `frontend/src/utils/playBranch.ts`：`branchTree()` / `flattenTree()` / `treeDepth()`。
  数据来自 `GET /theatre` 的 `history`（`id` / `parent_id`），按 id 升序保证渲染稳定。
- `TheatreView.vue` 新增 `data-testid="branch-tree"` 区块：每个节点一行，
  `margin-left = depth * 16px`，标出「N 层」，点击调 `open(node.record.id)` 跳转；
  当前节点高亮；落幕节点带「落幕」标记。
- 测试：4 层树（1→2→4→5）折得出、深度可读、节点带 id、空历史/孤儿记录不炸、
  乱序输入渲染顺序稳定。

### B7：存档点

- 后端端点批次 2 已有（`POST /play/sessions/{sid}/checkpoints`），本批次补的是
  **「从存档点继续不继承存档点之后的变更」**的测试：
  根打点 → 从根继续 → 新分支 `world_state` 只有根及之前的状态，不含存档点之后的变更；
  存档点之后那条分支仍看得到自己的变更（互不影响）；
  `GET /play/sessions/{sid}` 的 `world_state.checkpoint` 覆盖成本分支最近的存档点。
- 前端：`data-testid="mark-checkpoint"`（存一个档）+ `data-testid="checkpoints"`
  （列出存档点，点击 `open(mark.turn_id)` 从该点继续）。只有从分区首页进来
  （`/play/:sid`，`hasSession`）才显示——没有 session 的旧直链行为不变。

---

## 3. T3.2 · 物品栏结构化 + 来源白名单（B11 + B12）

后端 B11/B12 在批次 1 已落地（`op`/`qty`/`unit`/`owner`、R8/R9/R10/R11、`mixed`、
`depleted`、`known_objects` 白名单）。本批次补齐的是**验收缺的那几块**：

- **B12 白名单来源**：新增 3 条测试——白名单就是 `scene["engine_cards"]` 里
  `kind="item"` 的卡；规则卡/势力卡/自定义卡**不**算物品来源；
  已经进过状态的对象不再受卡片白名单限制（否则换场就断）。
- **`mixed=True` 前端显示「数量未跟踪」**：`stateText()` 在 `mixed` 时返回
  `2张 · 数量未跟踪`（有 qty 时带上数字，但一定带「数量未跟踪」——余额已不可信，
  只显示数字会骗人）。
- **V5 / R9 双向**：批次 1 已有（余额 2 消耗 3 → `insufficient` 且余额不变；
  `op="set"` 被 R9 拒），本批次未回退。
- **legacy 兼容**：`StateChange.after` 模型侧仍必须是文本；445 行既有测试全绿。

---

## 4. T3.3 · 数值检定 + 属性来源 + 规则来源（B13–B15）

### 4.1 新模块 `backend/app/generation/rulesets/tabletop.py`

纯函数，零 LLM / 零 DB / 零 IO。`Rules` / `ActorState` / `CheckResult` 与
ARCH §3.8.2 逐字段一致；`load_rules` / `load_actor_state` / `resolve_check` /
`apply_growth` 签名一致。

- **骰子不在这里掷**：`resolve_check(roll=...)` 只接收 `roll`，并 `assert 1..20`。
- 公式：`attr_mod = clamp((value-10)//2, -5, +5)`、`skill_mod = clamp(rank, 0, 5)`、
  `total = roll + attr_mod + skill_mod`、`success = total >= difficulty`；
  `difficulty` = `declared_dc` → `dc_table[skill]` → `default_dc`，钳制 `[1, 100]`。
- 缺属性 → `value = 10` → `attr_mod = 0` + `attributes_missing=True`。

### 4.2 接线（`theatre.advance()`）

```python
world = world_of(scene, rounds)          # 提到检定之前：检定要读已落库的成长
if mode == "tabletop":
    roll = secrets.randbelow(20) + 1     # ← 仍在这里掷，恰好一次
    check, growth = _tabletop_check(scene, present, player, roll, world, len(rounds) + 1)
    public["check"] = extra["check"] = dict(
        roll=check.roll, difficulty=check.difficulty, success=check.success)
```

- **`public["check"]` 三字段形状不变** → `writer_snapshot` 的校验不受影响。
- **默认值让既有测试绿**：无规则卡 → `difficulty=12`、修正 0 → `roll=12` → `success=True`；
  `secrets.randbelow` 仍 `called_once_with(20)`（`tests/test_theatre.py:421-422` 未改）。
- **只改 `tabletop`**：其余 4 个 mode 的裁决路径一行未动（有测试断言它们没有 `check`）。

### 4.3 成长写回

- `apply_growth()` 返回新的 `ActorState`；`skills` 变了才生成变更。
- 写回走 **engine origin**：`{"kind":"character","target":name,"after":{name,attributes,skills},"origin":"engine","origin_ref":"check:<n>"}`，
  排在 `extra["changes"]` **最前**（R12 按 index 丢弃超限条目，排前面不会被裁）。
- `play_world` 只对 `origin="engine"` 放行**结构化 `after`**（模型侧仍必须是文本）。
- `render_for_prompt()` 对 character 的结构化 `after` 把 `attributes` / `skills`
  提到顶层（ARCH §3.10 的输出形状）。
- 下一轮 `load_actor_state(..., prior=world)` 从 `objects["character"][name].after`
  读回成长 → 修正值生效（测试：第 2 轮成长到 2 级，说明读到了第 1 轮的写回）。

### 4.4 来源优先级

- **属性（B14）**：已落库成长 → `seat["profile"]` 的 `体魄/心智/社交` 整数 →
  `profile["attributes"]` 字符串 → 角色卡 `fields` → 缺失（10 + `attributes_missing`）。
- **规则（B15）**：第一张 `kind="rule"` 且**能解析出至少一项**的卡；
  解析失败回落 `Rules()` 缺省并记 `source="default"`。`dc` / `属性` / `技能` / `难度`
  四个字段都认，值支持 `"撬锁:15,说服:10"`、JSON 字符串、dict、list 四种形态。

---

## 5. 与架构文档不符之处

| # | 架构写法 | 实际实现 | 理由 |
| --- | --- | --- | --- |
| 1 | §3.8.2 `Rules` 只有 4 个字段 | 追加可选 `default_skill: str = ""` | 规则卡只写「技能：潜行」时，`resolve_check` 需要一个默认技能才能查 `dc_table`；否则难度永远回落 12 |
| 2 | §3.8.2 `load_actor_state(seat, cards)` | 追加可选 `prior=None` | 成长写回后要能读回来（④「下一轮修正值生效」），`seat`/`cards` 里没有落库后的成长 |
| 3 | §3.8.2 `apply_growth(actor_state, result, rules) -> ActorState` | 一致；另加 `growth_change()` 生成 engine 变更 | 架构只说「写回 `objects["character"][name]`」，没给变更形状；`growth_change` 是那一步的纯函数实现 |
| 4 | §3.2.2 `ObjectEntry.after` 是 `str \| dict` | 一致；但 `after` 为 dict 时**只允许 `origin="engine"`** | 模型侧仍必须是文本（硬约束 4）；engine 的结构化 `after` 是 B13 成长写回的载体 |
| 5 | §3.10 `render_for_prompt` 的 character 条目带 `attributes`/`skills` | 一致（从结构化 `after` 提到顶层） | — |
| 6 | §3.9.4（B8）要求删 `latestChanges`/`stateGroups` | 已删；但**新增**了同名 `stateGroups` 工具函数（在 `utils/worldState.ts`） | 它只做「按 kind 分组」，不做折叠；命名沿用是为了模板可读，语义已完全不同 |
| 7 | §3.5.3 `world_state_warning` 的文案未给全 | 按「上一轮有 N 条状态变化未通过校验：<前 3 条原因>。请只对 world_state 里已经出现的对象做变更…」实现 | 架构只给了前缀；补全后模型才知道该怎么收敛 |

---

## 6. 门禁（T3.4）

**报数（只从 XML 读）**：`5766 口径 · HEAD 90c58bf + 本批次改动 · tests=6096 failures=0 errors=0 skipped=2`

```
python -c "import xml.etree.ElementTree as ET; r=ET.parse('D:/Temp/gate-20261225-batch3.xml').getroot(); \
s=r if r.tag=='testsuite' else r.find('testsuite'); print(s.get('tests'),s.get('failures'),s.get('errors'),s.get('skipped'))"
# → 6096 0 0 2
```

- 基线 6045（QA 批次 2）→ **6096**（+51）：`tests/test_rulesets_tabletop.py` 47 条 +
  `tests/test_play_world.py` 4 条（B12 ×3 + 口径一致性 ×1）+ `tests/test_play_sessions.py` 2 条
  （B2-O1 + 存档点续演）+ `tests/test_theatre.py` 2 条（QA-F3 双向）
  − 4 条（N3：4 个 `backend/tests/*.py` 从遗留套件白名单移除，不再被当子进程白跑）。
- 2 条 skipped 与基线一致（`test_beat` / `test_era_dimension` 缺语料），非缺陷。
- 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` **输出为空**。
- 前端：`npx vue-tsc --noEmit` 干净；`npx vitest run` **42 文件 / 314 用例全绿**
  （新增 `worldState.test.ts` 8 条 + `playBranch.test.ts` 5 条）；
  `npx vite build` 成功（`dist` 用完即删）。

### 6.1 环境

沿用批次 1 已对齐的环境（`langgraph==1.2.23` / `zhconv==1.4.3` / `fastapi==0.115.0`）。
**换机器跑门禁前先核这三项**（详见 `docs/IMPLEMENTATION-core3-batch1.md` §4.1）。

---

## 7. 交付前自检

- [x] 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` 为空
- [x] 掷骰仍由 `theatre.advance()` 掷、恰好一次、参数 20；默认 DC 12、修正 0 时 `roll=12 → success=True`
- [x] `writer_snapshot()` 只追加（`path` 校验与秘密隔离语义未改；空状态 `None`）
- [x] `StateChange.after` 模型侧仍是文本（engine origin 例外已写明）
- [x] R7 秘密隔离 7 字段口径未回退
- [x] 既有 `TheatreView.vue` 5 模式下拉保留、`/projects/:id/theatre` 重定向原样保留
- [x] `tests/test_theatre.py:421-422` 未改
- [x] 未 `git push`、未 `commit --amend`、未 `reset --hard`、未 `checkout --`
- [x] 前端 `vue-tsc --noEmit` 0 错、`vitest` 全绿、`vite build` 成功（`dist` 已删）
