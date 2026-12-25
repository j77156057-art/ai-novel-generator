# 增量 PRD：去 AI 味引擎化 / 文游大分区与引擎 / 大纲两段式

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `7753631`（阶段 D 成品导出已完成） |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 技术栈 | FastAPI + SQLAlchemy 2 + SQLite + Vue3 + TypeScript + pytest + vitest |
| 文档性质 | 增量 PRD（不重述既有能力，只写三项新增/改造） |
| 需求来源 | 用户原话 + 四个决策点答复（见 §0.2） |
| 版本 | v2（用户已拍板 4 项决策，Q1/Q2/Q3/Q6/Q8/Q9/Q11/Q12 已按推荐定稿，见 §0.4 与 §5） |

---

## 0. 全局约束与需求来源

### 0.1 项目铁律（本 PRD 的所有方案都必须满足）

| # | 铁律 | 对本 PRD 的具体含义 |
| --- | --- | --- |
| 1 | 门禁证据只认 XML JUnit：`python -m pytest -p no:cacheprovider --junitxml=...`，当前口径 **5766 用例** | 三项能力收口时各跑一次全量门禁，报数必须带 `tests=/failures=/errors=/skipped=` |
| 2 | **不许改** `backend/app/models.py` 与 `backend/app/db.py`（保存即触发生产库 `init_db()` / `_migrate_sqlite_columns()` DDL） | 本 PRD 全部方案**零 DDL**：新状态一律走 `AssistantMessage(kind, payload)` 或 `project.plot_bible` JSON 键。确需新表的诉求统一标注「**需用户单独批准**」（见 §5-Q4） |
| 3 | 不许 `git push` | 交付以本地提交为准 |
| 4 | 临时文件用 `tmp_path`，不写死 `<temp>` 路径 | 新增测试一律 `tmp_path` |
| 5 | 跑门禁前必须 `export PYTEST_DEBUG_TEMPROOT=<全新空目录>` | 否则 `test_seed_dir_resolution` 因本机环境噪声变红，与代码无关 |
| 6 | 不伪造状态让测试变绿；不放宽断言、不加 `skip` | 护栏类需求（如「重写未达标保留原稿」）必须写**双向**测试：达标采纳 + 不达标保留 |

### 0.2 需求来源（唯一来源，不扩大）

用户原话：

> 「去ai味道我没打算做成工作台，因为我想要前端保存干净简洁，所以去ai味我是想要做成引擎的，在写的过程中帮忙减少ai味道，文游不满的地方主要是功能好像不太全，和市面上正统的真文游相比应该是缺少功能和对应的引擎了，大纲问题是目前模型做大纲太慢了，我希望与agent聊天的时候，出大纲先出一个大概剧情走向与简介，用户同意以后再深入构造」

四个决策点的答复：

| 决策点 | 用户答复 | 本 PRD 的落点 |
| --- | --- | --- |
| 文游定位 | 「文游是个大分区啊，里面不是有好几款不同的文游吗」 | §3：文游 = 大分区，内含多款可独立进出的游戏，不是单一页面里的一个下拉 |
| 文游引擎优先能力 | 数值与检定、物品栏与资源、地图与场景移动、存档与分支树（**四项全选**） | §3.5 分期：四项都要。**用户已拍板：底座 + 物品栏 + 数值合并为本期**；地图与场景移动留在 P2 |
| 大纲两段式第一段粒度 | 全书简介 + 分卷走向 | §4：提案态 = `overview` + `volumes` |
| 去 AI 味重写预算 | 「可接受多次」——每段生成后都过检测+重写，优先效果 | §2.4：检出即重写、最多 N 轮收敛，N 定为 3 |

### 0.3 本 PRD 明确**不做**的事（防扩大）

| 不做 | 理由 |
| --- | --- |
| 去 AI 味的规则展示面板 / 命中列表页 / 规则编辑器 | 用户明确「前端保持干净简洁」「不做成工作台」 |
| 修改 `models.py` / `db.py` | 铁律 2 |
| 重写 `ai_flavor_catalog` 的 35 条规则定义或阈值 | 规则库已经过参考语料对账与多轮调参（`ai_flavor_catalog.py:160`「阈值刻意保守」）；本次只补**定位能力**，不动判据 |
| 把文游做成「一个通用大模型 + 一个大提示词」 | 用户要的是「正统文游的引擎」，引擎必须是确定性规则层，不是提示词 |
| 大纲链路重构（`story_plan_pipeline` 八阶段不动） | 两段式只需在**入口前**加一个提案态，不改既有阶段 |
| 任何跨项目共享（文游模板库 / 全局角色卡） | 需要新表，属「需用户单独批准」范畴，见 §5-Q4 |
| **地图与场景移动** | **本期不做**（用户已拍板留 P2）。理由见 §3.5 与 §3.9：风险最高、收益最晚，`place` 现为 ≤300 字自由文本，需新写节点 + 邻接表 + 移动代价，且会牵动 HOST 提示词、叙事连贯性与 `writer_snapshot` 的场景投影 |

### 0.4 决策记录（v2 定稿）

**用户已拍板（4 项）**：

| # | 决策 | 落地位置 |
| --- | --- | --- |
| D1 | **文游分期合并**：底座（世界状态引擎 / 分区形态 / 分支树与存档点 / `changes` 代码级校验）+ **物品栏与资源** + **数值与检定** 全部纳入本期；**地图与场景移动留 P2** | §3.5 分期表、§3.6 实施顺序、§3.7 需求池（B11–B15 升为 P0）、§3.9 |
| D2 | **修 `parse_quality` 透传算在本次范围**，且列为去 AI 味 **P0** | §2.6 需求池 A3、§2.7 验收 V5 |
| D3 | **重写前原稿必须可还原**，提到 **P0**；载体定为 `quality["deslop"]["original_text"]`（理由见 §2.5） | §2.5、§2.6 需求池 A6、§2.7 验收 V6 |
| D4 | **PRD 入库**（`docs/*` 被 `.gitignore:115` 忽略，需 `git add -f`） | 本文件已入库 |

**已按推荐定稿（8 项，不再留待确认）**：Q1（N=3）、Q2（token 上限 + N 轮硬顶）、Q3（同一项目多款游戏）、Q6（提案态允许手改）、Q8（自动存档 + 手动打点并存）、Q9（数值规则优先从 `StoryCard(kind="rule")` 读）、Q11（隐性检测本期不参与重写触发）、Q12（保留 5 模式下拉，mode 值不变）。详见 §5。

**仍需用户拍板（0 项）**：v2 无新增待确认问题。

---

## 1. 现状取证

> 本节所有结论均带文件:行号。凡与任务交办描述不一致之处，在 §1.4 显式修正。

### 1.1 去 AI 味：三个模块，两处断链

| 模块 | 规模 | 现状能力 | 断链 |
| --- | --- | --- | --- |
| `backend/app/generation/ai_flavor_catalog.py` | 537 行 | **35 条规则**（腔调 17 / 写法 15 / 排序 3）；severity high 9 条、mid 26 条；三种判据 `literal` / `regex` / `metric`；参考语料冲突裁决（参考侧密度 ≥ 生成侧 × 0.8 且参考侧命中 ≥ 2 ⇒ `conflict=True`，不强制重写，见 `:57-59`、`:429-444`）；纯函数、零 LLM | `_measure()`（`:318`）只返回 `(value, count)`，**不返回命中位置**。这是「35 条规则只有 4 条能进定向重写」的技术根因 |
| `backend/app/generation/deslop_guard.py` | 294 行 | `build_report()` + `deslop_rewrite_once()`；护栏完整：字数 92%–108%（`:13-14`）、段数 ±10%（`:15`）、对白字符 ≥ 90%（`:16`）、strict 规则必须真下降（`:36`、`:268-275`）、总分必须下降（`:276-281`）、最多 2 次尝试（`:223`） | `_label()`（`:92-101`）是**四条硬编码正则**（凝视动作 / 冒号揭示 / 情绪配动作 / 对白解释），与 catalog 的 35 条规则**没有关联**，两套判定各自漂移。`flagged_sentences()` 只认这 4 类 |
| `backend/app/ai_detection/engine.py` | 144 行 | 11 维隐性检测（模板语言 / 抽象词 / 修饰词 / 比喻 / 节奏均匀 / 短句碎片 / 情绪词 / 对白相似 / 场景停滞 / 悬念失配 / 大纲空泛）；用参考语料 MAD 算 `robust_z`；输出 `overall_score` / `risk_level` / `findings` / `calibration` / `scene_calibration` | `status` **硬编码 `"shadow"`**（`:136`）；`risk_level` / `overall_score` **无任何消费点**（全仓 grep 只有 `engine.py` 自身写入）；无 HTTP 端点 |

**调用点**：`backend/app/generation/engine.py:9273-9278`，在定稿摘要之前、长度压缩之后：

```python
deslop_info = None
if not fast_mode:
    text, deslop_info = _deslop_guard(db, project, provider, text,
                                      max_chars=max_chars,
                                      chapter=_chapter_ordinal(chapter_range))
```

**触发门槛**（`engine.py:2739-2742` + `config.py:658-663`）：`deslop_enabled=True`、`deslop_mode="rewrite"`、`deslop_min_hits=3`（**超标的规则条数**，不是命中次数）、`deslop_gaze_max=6`（凝视动作全章硬上限，超过即 `force_gaze` 强制触发）。

**记忆闭环**：`backend/app/agents/ai_flavor_memory.py`（1097 行）+ `AIFlavorMemory` 表。设计明确「检查者与生成者必须分离」，教训写回**下次生成的提示词**，不重写本次文本（模块 docstring `:8-14`）。**只在助手生成分支生效**——主写作链路 `_deslop_guard()` 不读它。

### 1.2 去 AI 味：一条**已验证的死路径**（本次最重要的取证发现）

`quality_json` 里落了三份数据，但读取侧 `parse_quality()`（`backend/app/generation/repetition.py:994-1075`）**一个都不透传**：

| 落库键 | 写入点 | `parse_quality` 是否透传 | 后果 |
| --- | --- | --- | --- |
| `quality["deslop"]` | `engine.py:9837` | ❌ | 作者看不到引擎有没有生效、改了几轮、为什么没收敛 |
| `quality["ai_flavor_catalog"]` | `engine.py:9500-9508` | ❌ | 35 条规则的命中情况对作者不可见 |
| `quality["implicit_ai_detection"]` | `engine.py:9515-9518` | ❌ | 前端 `frontend/src/utils/manuscriptReview.ts:167-200` 读的 `q?.implicit_ai_detection?.calibration` / `.scene_calibration` / `.calibration_trend` **恒为 undefined**——「场景文风 / 文风趋势 / 文风校准」三项 check 永不渲染 |

> **结论**：现状不是「引擎在跑但作者看不到细节」，而是「引擎在跑、作者**完全看不到**」。任何「作者怎么知道引擎在起作用」的方案，前提是先修 `parse_quality` 的透传。
>
> 已验证：`backend/app/routers/generation.py` 的四处 `parse_quality` 调用（`:264`、`:1196`、`:1326`、`:1532`）与 `backend/app/routers/assistant_generation.py:1272` 全部走同一个函数，无旁路直返 `quality_json` 的端点。

### 1.3 文游：状态「有回灌，但只有 4 轮窗口，且不是聚合状态」

| 事实 | 证据 |
| --- | --- |
| 5 个模式是同一页面的下拉，不是可独立进出的多款游戏 | `theatre.py:108-121` `MODE_RULES`；`frontend/src/views/TheatreView.vue:33-38` `modeOptions`（5 张卡片同一张表单）；路由只有 `/projects/:id/play` → `TheatreView`（`frontend/src/router/index.ts`） |
| `StateChange.kind ∈ scene/character/relationship/resource/rule/item`，每轮随 `payload.round.changes` 落库 | `theatre.py:71-78`、`:634` |
| **`changes` 确实回灌**，但只带最近 4 轮、且是原始列表 | `theatre.py:600`：`history=[{k: r[k] for k in ("event","moves","consequence","changes") if k in r} for r in rounds[-4:]]` |
| 前端**已经**在当前分支内折叠出「当前世界状态」 | `TheatreView.vue:104-116`：`latestChanges` 按 `kind + target` 取最新；`stateGroups` 分六类；`:414-419` 渲染「角色 / 关系 / 资源与道具 / 规则与场景」四张状态卡 |
| `simulation` 模式靠模型自写的自由文本 `state` 顶替聚合状态 | `theatre.py:611`（`previous_state=rounds[-1]["state"]`）、`:104-106` `SimulationResult.state` |
| **无数值系统**：`difficulty` 写死 12，骰子是裸 d20 | `theatre.py:608-609`：`roll = secrets.randbelow(20)+1`；`public["check"] = extra["check"] = dict(roll=roll, difficulty=12, success=roll >= 12)` |
| 无物品栏、无地图：`place` 是开场一段自由文本（≤300 字） | `theatre.py:30` `Text = Annotated[str, StringConstraints(..., max_length=300)]`；`theatre.py:51` `place: Text` |
| 分支：数据层完整（`path` 祖先链 + 完整性校验），界面只有平铺列表 | `theatre.py:141-158`（`writer_snapshot` 强制校验 `path` 链）；`routers/theatre.py:59-66` `summary()` 的 `parent_id` / `root` / `number`；`TheatreView.vue:100-101` `branches`（子）/ `siblings`（兄弟）、`:614-620` 平铺按钮 |
| 存储落点：`AssistantMessage(kind="theatre_turn" / "theatre_plan", payload=JSON)` | `routers/theatre.py:229-234`、`:158-160`；`models.py:1942-1944`（`kind` 是 `String(32)`、`payload` 是 `JSON`、`dedupe_key` 是 `String(128)` + `UniqueConstraint(project_id, dedupe_key)`）→ **新增 kind 值无需 DDL** |
| 世界卡片：`StoryCard.kind ∈ character/scene/item/faction/rule/custom`；开场只冻结 faction/item/rule/custom（≤32 张） | `models.py:2523`；`theatre.py:373-386` `runtime_cards()`；`theatre.py:334-344` `roster()` 只取 character/scene |
| `plot_bible` JSON 列是既有的零迁移扩展位 | 既有键：`dungeons`（`generation/dungeons.py:99`）、`power_system`（`generation/power_system.py:47`）、`story_plan` / `story_budget`（`agents/story_plan.py:15`）、`continuity`（`agents/continuity.py:11`）、`qa_profile`（`outline_qa/genre_profile.py:6`）、`realm_order`（`kg/sentinel.py:1102`） |
| 前端已有「把某场排演喂给正文」的入口，文游页**没有**一键送入 | `frontend/src/components/WritingPanel.vue:161-199`、`:1733-1750`（`theatreRoundId` 选择器）；`theatre.py:125` `writer_snapshot()` 由 `agents/registry.py:883-899` 在 agent 工具侧消费 |

### 1.4 对任务交办描述的两处修正

| 交办描述 | 实际（已验证） | 影响 |
| --- | --- | --- |
| 「状态不持久：每轮 `changes` 随回合落库，**下一轮不回灌**，落地即丢」 | **不准确**。`theatre.py:600` 把最近 4 轮的 `changes` 原文带进 `public.history`；前端 `TheatreView.vue:104-116` 也在当前分支内折叠出了最新状态面板 | 真实缺口是：① **只有 4 轮窗口**，第 5 轮起早期的 `item` / `resource` 存量模型看不到；② 回灌的是**原始变更列表**而非**聚合后的当前状态**，模型要自己从一串 before/after 里重建「现在有什么」；③ 状态**不跨分支/跨场继承**（`inherit()` 只继承 `recollections` 与 `plans`，见 `theatre.py:445-475`）。§3 的引擎设计按此修正 |
| 「`ai_detection/engine.py` 的 `risk_level` / `overall_score` 无人消费，无 HTTP 端点」 | **准确**，且比描述更严重：`parse_quality` 连 `calibration` / `scene_calibration` / `calibration_trend` 一起挡掉了（见 §1.2），前端已写好的三项 check 是死代码 | §2 的 P0 必须包含「修透传」（A3，用户拍板 D2），否则「作者能看见」这个需求无法成立 |

### 1.5 大纲：三条链路，慢在「一上来就往细处构造」

| 链路 | 入口 | 一次调用要模型产出什么 | 为什么慢 |
| --- | --- | --- | --- |
| **A. agent 对话**（用户抱怨的那条） | `propose_action(kind="plan_outline", outline=[...])` | 模型在**一次工具调用**里写出整份大纲（每条一个剧情点），`build_action_body` 只做 `str()` 转换，`_exec_plan_outline` 直接 `project.outline = outline` | 工具 schema `registry.py:4058-4059`；`_precondition_plan_outline`（`action_proposals.py:109-120`）要求「项目还没有大纲，且设定/人物没变」。**没有任何中间态**：模型要么一次给全，要么不给 |
| **B. 全书总纲** | `POST /api/projects/{pid}/story-room`（`mode ∈ discuss/draft/manual`） | `draft` 模式 scope = `list(story.Plan.model_fields)`（6 项全量）或单 section（`routers/story_plan.py:641`） | `story.Plan` 的交叉校验极重（`generation/story_plan.py:136-175`）：`volumes` 必须从第 1 章连续无重叠、`timeline` 递增唯一含首末章、`characters` 出场章不越界、每条 `thread` 必须 `plant < echo < resolve`、关系检查点必须在双方出场后且按章递增。模型要一次构造全部细节才能通过校验 |
| **C. 深度规划** | `POST /api/projects/{pid}/story-room/deep`（后台作业 + checkpoint + resume） | `story_plan_pipeline.run()` 八阶段：`architecture` → `characters` → `relationships` → `threads` → 三个 reviewer（因果 / 人物 / 伏笔）→ `integrated` → 分章展开 → blueprint review → chapter consistency → fact registry（`agents/story_plan_pipeline.py:960-1110`） | **没有「停下来等作者」的中间态**：`architecture` 产出后直接进 `characters`（`:986-993`）。作者要等到全部跑完才看到第一版 |

**可复用的既有件**（两段式不需要新造）：

- `story.Overview`（`premise` / `synopsis` / `ending`）与 `story.Volume`（`title` / `start` / `end` / `goal` / `turn`）**已经存在**（`generation/story_plan.py:27-39`）。提案态要的「全书简介 + 分卷走向」= 这两个模型，**零新 schema**。
- `story_plan_pipeline.run()` 支持 `if role in artifacts` 复用（`:981-1011`）→ 确认后的提案可以作为 `artifacts["architecture"]` 预置，**跳过骨架阶段**。这是提案态 → 深入态的干净衔接点。
- `outline_room.parse_reply()` 的 discuss 模式已有「模型多写的 entries 一律忽略」的先例（`generation/outline_room.py:85-94`）→ 「防止模型偷跑细节」有现成范式可抄。
- `outline_qa` 的 `repair` 端点前端**零引用**（已验证：`frontend/src/api/client.ts:2470-2520` 只有 audit / jobs / report / gate / dedup / dedup-apply）。

---

## 2. 能力一：去 AI 味引擎化

### 2.1 问题陈述

去 AI 味目前是**三个互不连通的模块**：

1. 规则库（35 条）能查但**不能定位**——`_measure()` 只给数不给位置；
2. 定向重写只认**4 类硬编码标记句**，与规则库无关联，31 条规则只报告不重写；
3. 隐性检测（11 维）算出的 `risk_level` / `overall_score` 无人消费，且被 `parse_quality` 挡在 API 之外。

同时，作者端**完全看不到**引擎是否生效（§1.2）。用户要的不是工作台，是「在写的过程中帮忙减少 AI 味」的引擎——所以：引擎侧要加强（覆盖 35 条、检出即重写、多轮收敛），界面侧要极简（一句提示 + 一个开关）。

### 2.2 目标

| # | 目标 | 可度量判据 |
| --- | --- | --- |
| G1 | 引擎从「4 类可重写」扩到「35 条规则全部可定位、可进定向重写」 | 35 条规则中 **34 条**能产出句级定位（`p_para_cv` 除外，见 §2.3）；`deslop_guard` 不再有独立于 catalog 的硬编码判定 |
| G2 | 检出即重写、多轮收敛，优先效果 | 单段最多 N 轮（默认 3）；每轮必须**真下降**才继续；不收敛时停手并留下可读原因，**不烧第 4 轮** |
| G3 | 作者**看得见**引擎在起作用，且能在效果不好时干预——但界面保持干净 | 正文卡片上**至多一行**状态 + **一个三态开关**；细节只在「质量报告」展开后可见；干预动作 ≤ 3 个（还原 / 再跑一次 / 豁免这条规则） |

### 2.3 关键技术缺口：规则定位能力（必须先做，否则 G1 不成立）

`catalog._measure()`（`ai_flavor_catalog.py:318-393`）按 metric 分派，**全部只返回 `(value, count)`**。要进定向重写必须先能指认到句。按 metric 分类：

| 类别 | 规则 | 定位方式 | 可行性 |
| --- | --- | --- | --- |
| A. 已有正则/字面串 | 17 条 `literal`（`t_*`）+ 6 条 `regex`（`t_negation` / `t_summary` / `t_jargon` / `t_yuqi` / `p_parallel` / `o_conclusion`） | `re.finditer` 直接给 span | ✅ 直接可做 |
| B. 已有内联正则的 metric | `p_gaze` / `p_colon_reveal` / `p_emotion_gesture` / `p_dialogue_explain` / `p_clue_dump` / `p_simile` / `p_dash` / `p_punct` / `o_sequence` / `o_numbering` | 把 `_measure()` 里内联的 `re.findall` 换成 `finditer` | ✅ 直接可做（**注意**：`deslop_guard` 现有的 4 条正则是这些的**重复实现**，必须统一到 catalog，否则两套漂移） |
| C. 段落级 metric | `p_uplift`（段尾升华）/ `p_inventory`（道具清点）/ `p_recall_list`（排比回忆）/ `p_dialogue_jam`（同段多说话人）/ `p_opening_repeat`（同主语句首） | 定位到**段**，标记句取该段命中子串 | ✅ 可做，标记粒度是段 |
| D. 全局统计 | `p_para_cv`（段长变异系数，越低越可疑） | **原理上不可定位到句** | ❌ 只作为**提示级约束**写进重写提示词（「段落长短要有变化」），不作为标记句、不作为 strict 判据 |

**建议接口形态**（新增，不改既有签名）：

```python
# backend/app/generation/ai_flavor_catalog.py
def locate(text: str, rule_id: str) -> list[dict]:
    """返回某条规则在 text 中的命中位置。

    每项：{"rule_id", "label", "category", "severity",
           "span": [start, end], "sentence": str,   # 命中句（截断 160 字）
           "paragraph": int}                        # 段序号
    D 类（p_para_cv）恒返回 []。
    """
```

`deslop_guard.flagged_sentences()` 改为**消费 `catalog.locate()`**，`_label()` 的四条硬编码正则删除。这是 G1 的核心改动，也是本次唯一「删既有代码」的地方——理由是消除两套判定漂移。

### 2.4 检出即重写：多轮收敛设计

**循环**（改造 `engine.py:_deslop_guard`，`deslop_rewrite_once` 保持单轮语义不变）：

```
rounds = 0
while rounds < N:                                  # N = settings.deslop_max_rounds，默认 3
    report = catalog.scan(text, reference_texts)
    if 未超门槛（hits < deslop_min_hits 且 not force_gaze）: break
    flagged = catalog.locate(...)                  # 按 severity high → mid、count 降序取前 K 条
    candidate, info = deslop_rewrite_once(...)     # 内部仍有 2 次尝试与全部护栏
    if not info["applied"]: break                  # 护栏拒绝 → 停手，不再烧
    text = candidate
    rounds += 1
    if 本轮 score 下降 < 10%: break                # 边际收益衰减 → 停手
```

**N 定为 3**（`deslop_max_rounds: int = 3`，`config.py` 新增，可配 1–5；§5-Q1 已按推荐定稿）。理由：

| 轮次 | 收益 | 依据 |
| --- | --- | --- |
| 1 | 解决大部分 | 现状实测路径（`deslop_guard.py:33-35` 注释记录第 30 章实测：总分降了、凝视清零，但冒号揭示与对白解释原样保留）→ 单轮的典型失败模式是「strict 规则没下降」，不是「整体没降」 |
| 2 | 显著 | 把上一轮**剩余的命中句**重新标记喂回去（现在每轮都从当前 text 重新 scan，天然具备此能力），strict 规则命中率显著上升 |
| 3 | 边际 | 第 3 轮仍不收敛，通常说明**护栏与规则冲突**（如字数下限 92% 挡住删除、段数 ±10% 挡住拆段），继续重试只是重复烧钱 |
| ≥4 | 不做 | 不收敛应把原因写进质量报告让人看，而不是继续调用 |

**成本估算方式**（给架构师的可操作口径）：

- 检测本身**零 LLM**（`catalog.scan` / `locate` 是纯函数）。
- 每轮重写 = 一次 `provider.variant(thinking_off=True, max_tokens=131072).chat(...)`（`deslop_guard.py:218-231`）。
  - 输入 ≈ 原文 + 标记句列表 + 规则块 ≈ **原文 × 1.3**
  - 输出 ≈ **原文 × 1.0**（护栏锁在 92%–108%）
- 因此 **每轮成本 ≈ 1.3 × C_in + 1.0 × C_out**（C 为该章正文一次的输入/输出成本）。
- 最坏 N=3 时为 3 倍；**期望轮数需实测校准**（PRD 不给拍脑袋数字；建议在 `quality["deslop"]["rounds"]` 落每段实际轮数，跑一批后统计中位数，再决定是否调 N）。
- 兜底：单段设 token 上限 `deslop_max_tokens_per_segment`（默认按 `max_chars` 折算），超限即停手。

### 2.5 「作者怎么知道引擎在起作用、怎么干预」——本节是本能力的设计核心

**三层可见性，逐层变细，全部可选展开**：

| 层 | 位置 | 内容 | 常态是否可见 |
| --- | --- | --- | --- |
| L1 一句提示 | 正文卡片（生成结果旁） | `文风引擎：改写 2 轮，AI 味 7 → 2` 或 `文风引擎：未触发` 或 `文风引擎：改写 3 轮未收敛，已保留原稿` | ✅ 常驻一行 |
| L2 一个开关 | 写作面板 | 三态：`关` / `只报告` / `自动改写`（默认自动改写）。**唯一的常驻控件** | ✅ 常驻一个 |
| L3 质量报告 | 质量回执「文风引擎」折叠节 | 触发的规则**中文标签**（不显示正则/阈值/rule id）、每轮前后分数、每轮护栏拒绝原因、原文/改写稿 diff、三个干预按钮 | ❌ 默认折叠 |

**干预动作（只有三个，都不常驻）**：

| 动作 | 语义 | 落点 |
| --- | --- | --- |
| 还原这一段（**P0**） | 把正文换回引擎动手之前的原稿 | `quality["deslop"]["original_text"]` + `original_summary`（载体选型见下） |
| 再跑一次（P2） | 对当前正文重新走一轮检测+重写 | 新端点 `POST /api/projects/{pid}/generations/{gid}/deslop-rerun` |
| 豁免这条规则（P1） | 本项目不再因这条规则触发重写 | 写 `project.plot_bible["ai_flavor_exemptions"]`（JSON 键，零迁移）；或复用 `AIFlavorMemory.active=False`（`models.py:1777`）——**推荐前者**，语义更贴切且不污染记忆表 |

> **明确不做**：逐条规则展示面板、命中列表页、规则编辑器、阈值调节滑块、规则命中热力图。用户原话「前端保存干净简洁」「不做成工作台」。

#### 「还原这一段」的载体选型（**已定：`quality["deslop"]`**）

三个候选，逐一排除：

| 候选 | 结论 | 理由（已验证） |
| --- | --- | --- |
| `GenerationSnapshot`（`models.py:963`） | ❌ **不可用** | 该表 `generation_id = Column(Integer, ForeignKey("generations.id"), nullable=False)`——**非空外键**。而去 AI 味跑在 `engine.py:9273-9278`（`_refine_draft` 内、**落库之前**），那一刻 `generations` 行还不存在，拿不到 id。此外 `uq_gs_pending` 是 `(project_id, segment_no) WHERE status='pending'` 的**部分唯一索引**，同段只允许一个在途重写；生成链路里插 pending 行会与「用户手动重写」的租约（`owner_pid` / `owner_started_at` / `heartbeat_at`）互相踩踏 |
| 新建独立表存原稿 | ❌ **不可用** | 触碰铁律 2（改 `models.py` / `db.py` 会触发生产库 DDL） |
| `AssistantMessage(kind="deslop_original")` | ⚠️ 备选 | 零 DDL、有 `dedupe_key` 幂等、不撑大 `quality_json`；但语义偏离（该表是「对话流」），且还原需要额外读端点 |
| **`quality["deslop"]["original_text"]`** | ✅ **采用** | ① 时点可行（`_deslop_guard` 就在 `quality` 组装链路上，`engine.py:9837` `quality["deslop"] = refined.deslop_info`）；② 读侧零新增端点——A3 修好 `parse_quality` 透传后前端直接可读；③ 语义内聚：原稿、轮次、停止原因同处一处，L3 质量报告一次读全；④ 零 DDL |

**体积评估与逃生口**：`generations.text` 已存正文，再存一份原稿 → 仅对 `rewrite.applied=True` 的段翻倍。单段正文 2–5k 字 ⇒ `quality_json` 增 6–15 KB；300 段全部被改写的极端情况 ≈ 额外 2–5 MB，**可接受**。若实测超预算，降级方案是改存「原稿 ↔ 改写稿的 unified diff」——**标注为 P2 优化，不在 P0**。

**还原动作的实现要点（缺一不可）**：

1. **必须连摘要一起退**。`GenerationSnapshot` 的类注释已写明教训：「`rebuild_summary_tree` 是从 `generations.summary` 重建 L1 的（engine.py:538）。只退正文不退摘要，重建出来的摘要树仍然是重写后的内容——摘要说 A、正文是 B」。故 `quality["deslop"]` 必须同时存 `original_summary`（**可能为 NULL**：去 AI 味跑在 `provider.summarize(text)` 之前，见 `engine.py:9285-9288`，此前可能尚未算过摘要），还原时一起写回。
2. **并发保护**：还原端点必须校验 `text_version`（前端 `GenerationOut.text_version` 已有该字段）做 CAS，正文已被再次修改则 409，不静默覆盖。
3. **状态留痕**：还原后置 `quality["deslop"]["restored"] = true`；L1 提示由「改写 2 轮，AI 味 7 → 2」变为「文风引擎：已还原为原稿」。
4. **不可重复还原**：已还原的段再次点还原返回 409（避免把更早的版本误当原稿）。
5. **摘要树重建**：还原后需触发 `rebuild_summary_tree`，否则摘要树与正文不一致。

### 2.6 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | A1 | `catalog.locate(text, rule_id)` 句级定位，覆盖 A/B/C 三类共 **34 条**；D 类（`p_para_cv`）返回 `[]` 并在文档里写明原因 | `generation/ai_flavor_catalog.py`（新增函数，不改 `RULES` 与阈值） |
| **P0** | A2 | `deslop_guard.flagged_sentences()` 改为消费 `catalog.locate()`，**删除 `_label()` 的四条硬编码正则**；标记句按 severity high → mid、`count` 降序取前 K（K 默认 12，沿用现有 `limit=12`） | `generation/deslop_guard.py:92-118` |
| **P0** | A3 | **【用户拍板 D2】** `parse_quality()` 透传 `deslop` / `ai_flavor_catalog` / `implicit_ai_detection` 三键（形状由写入侧定义，读取侧原样透传，沿用现有 `**({...} if isinstance(...) else {})` 范式）。**这是「作者看得见引擎」的前提** | `generation/repetition.py:994-1075`；`frontend/src/api/types.ts` |
| **P0** | A4 | 多轮收敛循环 + `deslop_max_rounds`（**默认 3**，见 §5-Q1）+ 边际收益 < 10% 停手 + 每段 token 上限（见 §5-Q2）；`quality["deslop"]` 落 `rounds` / `stop_reason` / 每轮前后分数 | `generation/engine.py:2705-2756`、`:9273-9278`；`config.py` 新增 2 项 |
| **P0** | A5 | L1 一句提示 + L2 三态开关（写进 `settings` 与前端写作面板） | `config.py`；`frontend/src/components/WritingPanel.vue`；`frontend/src/api/types.ts` |
| **P0** | A6 | **【用户拍板 D3】**「还原这一段」：`_deslop_guard` 在 `applied=True` 时落 `quality["deslop"]["original_text"]` + `original_summary`；新增还原端点（校验 `text_version` 做 CAS、连摘要一起退、置 `restored=true`、不可重复还原、触发 `rebuild_summary_tree`）。载体选型与五条实现要点见 §2.5 | `generation/engine.py:2705-2756`、`:9837`；新 `routers/deslop.py`；`frontend/src/utils/manuscriptReview.ts` |
| **P0** | A7 | 双向测试：达标采纳 + **不达标保留原稿**（护栏拒绝、字数越界、段数越界、对白被删、strict 未下降、总分未下降、N 轮不收敛）；`catalog.locate()` 对 34 条规则逐条有定位断言、`p_para_cv` 断言为空；**还原链路测试**（正文与摘要同时回退、`text_version` 不匹配返回 409、重复还原返回 409） | `backend/tests/test_deslop_guard.py`（现有 145 行）、`backend/tests/test_ai_flavor_catalog.py`（现有 232 行）、新测试文件 |
| **P1** | A8 | L3 质量报告「文风引擎」折叠节：规则中文标签、每轮前后分、护栏拒绝原因、原文/改写 diff、还原按钮 | `frontend/src/utils/manuscriptReview.ts`（已有死代码可复活）；`frontend/src/views/ProjectWorkspace.vue` |
| **P1** | A9 | 「豁免这条规则」：`plot_bible["ai_flavor_exemptions"]` 写入与读取（`catalog.scan` 前过滤） | `generation/ai_flavor_catalog.py`、`generation/engine.py` |
| **P1** | A10 | `ai_detection/engine.py` 的 `status` 从硬编码 `"shadow"` 改为跟随 `mode` 参数；`risk_level` / `overall_score` 进入 L3 质量报告（**仍不阻断生成**，见 §5-Q11） | `ai_detection/engine.py:136`；`frontend/src/utils/manuscriptReview.ts` |
| **P2** | A11 | 「再跑一次」端点 | 新增 `routers/deslop.py`（**不碰** `routers/assistant.py`——`tests/test_assistant_readonly.py` 对其有源码级断言） |
| **P2** | A12 | 主写作链路读 `ai_flavor_memory` 的教训（当前只在助手分支生效），把「上次改不动的那条」提前写进本轮提示词 | `agents/ai_flavor_memory.py:load_memories` / `render_memory_block`；`generation/engine.py` |

### 2.7 验收标准

| # | 判据 |
| --- | --- |
| V1 | 34 条规则在样例文本上均能产出非空 `locate()` 结果；`p_para_cv` 恒为空且有专门测试说明原因 |
| V2 | `deslop_guard` 中不再存在独立于 catalog 的规则判定（源码级断言：`_GAZE_RE` / `_BARE_COLON_RE` / `_EMOTION_GESTURE_RE` / `_DIALOGUE_EXPLAIN_RE` 已删除或仅用于护栏校验） |
| V3 | 构造一段「单轮改不动」的文本，引擎恰好跑满 3 轮后停手，`quality["deslop"]["stop_reason"]` 可读，`rounds == 3` |
| V4 | 构造一段「护栏必然拒绝」的文本（如对白占比 95%），引擎**不改正文**且不进入第 2 轮 |
| V5 | `GET /api/projects/{pid}/generations` 返回的 `quality` 含 `deslop` / `ai_flavor_catalog` / `implicit_ai_detection` 三键；前端「场景文风 / 文风趋势 / 文风校准」三项 check 在有数据时能渲染 |
| V6 | **还原链路**：被改写过的段点「还原这一段」后，`generations.text` 与 `generations.summary` 同时回到引擎动手前的值；摘要树重建后与正文一致；`text_version` 不匹配时返回 409；重复还原返回 409 |
| V7 | 正文卡片上关于文风引擎的常驻元素 **≤ 1 行文字 + 1 个开关**（前端单测/静态扫描断言）；「还原这一段」按钮只在 L3 折叠节内，**不常驻** |
| V8 | 5766 口径全量门禁绿（`tests=5766 failures=0 errors=0 skipped=2` 或更高），报数带 XML |

### 2.8 本能力明确不做

- 不做规则展示面板 / 命中列表页 / 规则编辑器 / 阈值调节 UI。
- 不改 35 条规则的定义、阈值、severity 分级。
- 不把隐性检测（11 维）升级为阻断闸门——`status` 改为跟随 `mode`，但默认仍只报告；**不参与重写触发**（§5-Q11 已定稿）。
- 不引入第二个检测引擎。
- **还原不做 diff 存储**：P0 存原稿全文（`quality["deslop"]["original_text"]`）；改存 unified diff 是体积超预算时的逃生口，**P2 优化，不在 P0**。
- 不动 `models.py` / `db.py`（含不新增还原用的独立表）。

---

## 3. 能力二：文游 = 大分区 + 多款游戏 + 统一世界状态引擎

### 3.1 问题陈述

用户判断「和市面上正统的真文游相比应该是缺少功能和对应的引擎」，并明确「文游是个大分区，里面有好几款不同的文游」。

现状（§1.3、§1.4）：

1. **形态**：5 个模式是同一张表单里的下拉，不是可独立进出的多款游戏。
2. **引擎**：状态只有 4 轮窗口的原始变更列表，没有聚合的「当前世界状态」；数值系统为零（`difficulty` 写死 12）；无物品栏、无地图。
3. **分支**：数据层有完整的 `path` 链，界面只有平铺列表，没有树、没有显式存档点。

### 3.2 目标

| # | 目标 | 可度量判据 |
| --- | --- | --- |
| G1 | 文游成为**大分区**：分区首页列出多款游戏，每款可独立新建 / 进出 / 继续 / 封存 | 分区首页可见 ≥ 4 款游戏；每款有独立入口与独立存档；同一项目可同时存在多款游戏的多个存档 |
| G2 | 一套**统一世界状态引擎**承载所有游戏的状态，状态跨轮次、跨分支、跨场可继承 | 任意一轮的 `public` 上下文都带**聚合后的当前状态快照**（不是原始变更列表）；第 20 轮仍能读到第 1 轮获得的道具 |
| G3 | 四项引擎能力中**三项本期落地**（存档分支树 / 物品栏资源 / 数值检定），**地图与场景移动留 P2**（用户拍板 D1） | 见 §3.5 分期表与 §3.6 实施顺序；本期不含地图 |
| G4 | 零 DDL | 全部新状态落在 `AssistantMessage(kind, payload)` 或 `project.plot_bible` JSON 键；`models.py` / `db.py` 无改动（`git diff` 为空） |

### 3.3 形态设计：大分区 + 多款游戏

**三层结构**：

```
文游分区（/projects/:id/play）
├── 分区首页 PlayHub          —— 列出「已开的局」+「可开的游戏类型」
├── 游戏页 GameView            —— 一款游戏一局，独立进出
│   ├── 世界状态面板（引擎投影，四款游戏共用）
│   ├── 回合流（叙事）
│   └── 分支树 / 存档面板
└── 规则层 Ruleset（每款一个纯函数模块，不进 DB）
```

**首期四款游戏**（沿用现有 5 个 mode 的语义，合并 `scene` 与 `tavern`）：

| 游戏 | 现有 mode | 核心循环 | 依赖的引擎能力 |
| --- | --- | --- | --- |
| **文字冒险** | `adventure` | 情境 → 三选一或自由输入 → 后果 → 状态变更 → 新情境 | 物品栏（**本期**）、地图（**P2**） |
| **跑团** | `tabletop` | 声明尝试 → 检定（属性 + 技能 + d20 vs DC）→ 成败裁决 → 代价或成长 | 数值检定（**本期**） |
| **模拟经营** | `simulation` | 时段推进 → 资源消耗 → 机会成本 → 局势演化 | 物品栏与资源（**本期**） |
| **角色剧场** | `scene` + `tavern` | 多角色轮流行动 → 关系变化 → 幕后计划 | 关系状态（现状已有，本期纳入统一引擎） |

**「一款游戏」与「一局」的关系**：

- **游戏类型（genre）** 是固定的四种，由规则层模块定义，**不进 DB**。
- **一局（session）** = 一个 `AssistantMessage(kind="play_session", payload={...})` 行，承载：游戏类型、规则参数、世界状态快照、当前回合指针、存档点列表。
- **回合（turn）** 沿用现有 `kind="theatre_turn"`（`payload.path` 祖先链不变），**不新建回合表**——保证 `writer_snapshot()`（`theatre.py:125-267`）与 `tests/test_theatre_writer_snapshot.py` 不受影响。

### 3.4 统一世界状态引擎（本能力的核心）

**引擎职责**（纯函数模块 `backend/app/generation/world_state.py`，不碰 DB、不发 LLM）：

| 职责 | 说明 |
| --- | --- |
| **聚合** | 把一条分支上全部回合的 `changes`（`theatre.py:71-78` 的六类）折叠成**当前状态快照**：`{kind: {target: {after, reason, turn_id}}}`。折叠口径与前端 `TheatreView.vue:104-108` 的 `latestChanges` **必须一致**（`kind + target` 取最新），避免前后端两套口径 |
| **回灌** | 每轮 `advance()` 的 `public` 上下文新增 `world_state` 块（聚合快照），**替代**现在只有 4 轮窗口的原始 `changes` 列表。原始 `history` 保留最近 4 轮不变（叙事连贯性靠它），状态靠快照 |
| **校验** | 主持（HOST）返回的 `changes` 必须能落到已知对象上；新增对象需声明来源（道具卡 / 规则卡 / 已有状态），否则丢弃并记原因。防止模型凭空造物（现有提示词已有此约束 `theatre.py:547-548`，但**无代码级校验**） |
| **继承** | 跨场继承时，状态快照与 `recollections` / `plans` 一起走 `inherit()`（`theatre.py:445-475`），且同样受「不能把后面的经历带回更早的章节」约束 |
| **投影** | `writer_snapshot()` 增加世界状态投影（公开部分），让「把这场排演送进正文」也能带上状态 |

**世界状态的 schema（v1）**：

```python
# 存 AssistantMessage(kind="play_session").payload["world_state"]
{
  "version": "world-state-v1",
  "objects": {
    "scene":        {"<target>": {"after": str, "reason": str, "turn_id": int}},
    "character":    {...},
    "relationship": {...},
    "resource":     {...},
    "rule":         {...},
    "item":         {...},
  },
  "ledger": [                      # 只保留最近 N 条变更，N=50，可回放
    {"turn_id": int, "kind": str, "target": str, "before": str, "after": str, "reason": str}
  ],
  "checkpoint": int | None         # 最近一次显式存档点的 turn_id
}
```

**为什么不新建表**：`AssistantMessage.kind` 是 `String(32)`、`payload` 是 `JSON`、`dedupe_key` 是 `String(128)` 且有 `UniqueConstraint(project_id, dedupe_key)`（`models.py:1936-1948`）。新增 `kind` 值**不触发 DDL**，且与既有 `theatre_turn` / `theatre_plan` / `story_turn` / `outline_turn` / `story_active` 完全同构。

**存储量评估**：`ledger` 封顶 50 条 × ~200 字 ≈ 10 KB/局；`objects` 按实际对象数增长。一局 20 回合（`theatre.py:21` `LIMIT=20`）× 多分支，量级与现有 `theatre_turn` 相当。

### 3.5 四项引擎能力的分期与取舍（**用户已拍板 D1**）

> **本期范围 = 底座 + 物品栏与资源 + 数值与检定**；**地图与场景移动不在本期**。
>
> 用户四项全选，并在 v2 明确「底座 + 物品栏 + 数值一起做」。地图仍留 P2 的理由见下表最后一行——**它不是被砍掉，是风险与收益排序后的结果**。

| 能力 | 优先级 | 取舍理由 | 关键改动 |
| --- | --- | --- | --- |
| **统一世界状态引擎** | **本期** | 底座。现状第 5 轮起模型看不到早期状态（§1.4），这是**体验级缺口**而非功能缺失；且其余三项能力全部挂在它上面 | 新增 `generation/world_state.py`；`theatre.advance()` 的 `public` 加 `world_state` 块；`inherit()` 带状态；`writer_snapshot()` 投影状态 |
| **存档与分支树** | **本期** | 数据层**已经完整**（`payload.path` + `writer_snapshot` 的链校验 `theatre.py:141-158` + `summary()` 的 `parent_id`/`root`），只缺**渲染**与**显式存档点**。投入最小、收益最直接（分支是文游的核心体验） | 前端树形渲染（复用 `branches` / `siblings` 数据，`TheatreView.vue:100-101`）；`world_state.checkpoint` 显式存档点；`/play` 分区首页的「继续 / 另开一局 / 从存档点继续」 |
| **大分区形态** | **本期** | 用户对文游定位的**直接诉求**（「文游是个大分区，里面有好几款不同的文游」）。不做这条，其余都是同一个页面里的功能叠加 | 新增 `kind="play_session"`；分区首页 `PlayHub`；游戏页按 genre 分流；现有 `TheatreView` 保留为「角色剧场」款（**不删不改**，避免 445 行既有测试回归） |
| **`changes` 代码级校验** | **本期** | 现有只有提示词约束（`theatre.py:547-548`「道具卡不能凭空出现在场景里」），**无代码校验**。物品栏的来源白名单必须建立在它之上 | `theatre.py:634` 落库前过滤；丢弃原因进回合 payload |
| **物品栏与资源** | **本期** | 现状 `resource` / `item` 已经是 `StateChange.kind` 的两类（`theatre.py:74`），但 `after` 是自由文本（「两份」→「一份」），**无法做数量运算**。本期把它结构化为 `{name, qty, unit, owner}`，数量运算由引擎算 | `world_state` 的 `item` / `resource` 升级为结构化条目；`runtime_cards()`（`theatre.py:373-386`）的 `item` 卡作为物品来源白名单；前端物品栏面板 |
| **数值与检定** | **本期** | 改动面在 `theatre.py:608-609` 的硬编码 `difficulty=12` + 裸 d20。本期做「属性 + 技能 + DC 表 + 成长」最小集，**不做完整职业系统** | 新增 `generation/rulesets/tabletop.py`（纯函数）；属性来源 = 角色卡 `profile`（`theatre.py:307` `roster()` 的 `fields`）或 `StoryCard(kind="character").fields`；检定结果仍走现有 `public["check"]`（`roll` / `difficulty` / `success` 三字段不变，`writer_snapshot` 的校验 `theatre.py:223-231` 不受影响） |
| **地图与场景移动** | **P2（不在本期）** | **风险最高、收益最晚**。① 现状 `place` 是开场一段 ≤300 字自由文本（`theatre.py:51`），要变成图结构必须新写**节点 + 邻接表 + 移动代价**；② 移动会牵动 HOST 提示词、叙事连贯性与 `writer_snapshot` 的场景投影（`theatre.py:252-260`）；③ `StoryCard(kind="scene")` 虽有 `location` / `time` / `atmosphere` / `senses` 字段（`theatre.py:340-342`）可复用为节点定义，但**移动规则是全新语义**，没有既有实现可参照；④ 本期已合并两项能力，再加地图会让范围失控。**地图不是被砍，是排在底座稳定之后** | 新增 `world_state.places`（节点 + 邻接表）；移动作为玩家动作的一种；HOST 提示词加移动约束 |

### 3.6 本期实施顺序建议（供架构师分解任务）

**依赖总图**：

```
B1 世界状态引擎（聚合/回灌/校验/继承/投影）
 ├─► B2 advance() 注入 world_state        ─┐
 ├─► B3 inherit() 带状态                   ├─ 强依赖，必须串行（同一生成链路，接口互相咬合）
 ├─► B4 writer_snapshot() 投影状态         │
 └─► B9 changes 代码级校验                ─┘
        │
        ├─► B5 play_session 存储  ─► B6 PlayHub 分区首页     （接口依赖 B1 schema，实现可并行）
        │        └─► B7 分支树与存档点 ─► B8 状态面板读引擎投影
        │
        ├─► B11 物品栏结构化 ─► B12 物品来源白名单            （依赖 B9）
        │
        └─► B13 数值检定 ─► B14 属性来源 ─► B15 规则来源      （依赖 B1 的 objects.character 写入协议）
```

**建议分四批**：

| 批次 | 内容 | 串/并行 | 为什么这个顺序 |
| --- | --- | --- | --- |
| **批次 1（底座）** | B1 → B2 → B3 → B4 → B9 | **必须串行** | 五项都在同一条生成链路上（`theatre.advance()` / `inherit()` / `writer_snapshot()` / 落库前校验），接口互相咬合。B1 的**世界状态 schema 必须先定稿**——后面所有批次都要往里写 |
| **批次 2（分区形态）** | B5 → B6 | 与批次 1 后半段**可并行** | B5 的 `play_session.payload` 要承载 `world_state`，**接口依赖 B1 的 schema**，但路由 / 存储 / 前端分区首页的实现与生成链路无耦合。建议 B1 的 schema 一冻结就开工 |
| **批次 3（三条并行线）** | ① B7 → B8（分支树与存档点）<br>② B11 → B12（物品栏）<br>③ B13 → B14 → B15（数值） | **三条线互相独立，可并行** | ① 依赖 B5 的 session 承载 + B1 的 `checkpoint` 字段；② 依赖 B9 的校验位（来源白名单就是校验的一部分）；③ 依赖 B1 的 `objects.character` 写入协议。三条线**只在世界状态 schema 上有交集**，schema 已在批次 1 定稿 |
| **批次 4（收口）** | B10 全量门禁 | — | **注意**：B10 的测试必须**随各批次同步写**，不是最后才补。批次 4 只做 5766 口径全量门禁与回归确认 |

**必须先落地、不能提前开工的项**：

| 项 | 阻塞原因 |
| --- | --- |
| B11 物品栏结构化 | 需要 B1 的 `objects.item` schema + B9 的校验位。**没有 B9，来源白名单无处挂**，「模型凭空造物」会直接污染物品栏 |
| B13 数值检定 | 需要 B1 定好 `objects.character` 的写入协议——「成长」要写回角色状态，而物品栏的 `owner` 也指向角色，两者在同一处交汇，协议不定会互相覆盖 |
| B7 分支树与存档点 | 需要 B5 的 `play_session` 承载 `checkpoint`，以及 B1 的状态快照（否则「从存档点继续」拿不到存档点当时的状态） |
| B8 状态面板读引擎投影 | 需要 B1 的投影函数。**不要让它继续用前端自行折叠**（`TheatreView.vue:104-116`），否则前后端两套口径会长期漂移 |

**可与批次 1 并行的项**：B5 的路由与存储骨架、B6 的前端分区首页（只要先按 B1 的 schema 草稿约定 payload 形状）、B15 的 `StoryCard(kind="rule")` 读取逻辑（纯读，无依赖）。

**风险提示（架构师注意）**：

1. **本期范围显著变大**（底座 + 两项能力），建议**每个批次单独跑一次全量门禁**，不要攒到最后。5766 口径全量约 30 分钟（`AGENTS.md` §2），攒到最后一旦变红，定位成本极高。
2. **B2 与 B9 同批落地**：只注入 `world_state` 而不加校验，等于把模型的幻觉写进权威状态快照——这比现状（4 轮原始列表）更危险，因为快照会被后续所有轮次当成事实。
3. **`writer_snapshot()` 的既有校验不能动**：`path` 链完整性（`theatre.py:141-158`）与秘密隔离（`private_values`）是 `tests/test_theatre_writer_snapshot.py`（151 行）的断言基础，B4 只**追加**状态投影，不改既有语义。

### 3.7 需求池

> 编号 B1–B18 保持稳定（不因优先级调整而重排），**本期 = B1–B15**，P2 = B16–B18。

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **本期** | B1 | 新增 `backend/app/generation/world_state.py`：聚合 / 回灌 / 校验 / 继承 / 投影五个纯函数；折叠口径与前端 `latestChanges` 一致 | 新文件（不改 `models.py`） |
| **本期** | B2 | `theatre.advance()` 的 `public` 增加 `world_state` 聚合块；保留最近 4 轮 `history` 原始 `changes` 不变 | `generation/theatre.py:596-601` |
| **本期** | B3 | `theatre.inherit()` 继承世界状态快照，沿用「不能把后面的经历带回更早的章节」约束 | `generation/theatre.py:445-475` |
| **本期** | B4 | `writer_snapshot()` 投影公开世界状态（私密项按现有 `private_values` 逻辑过滤）；**只追加，不改既有 `path` 校验与秘密隔离语义** | `generation/theatre.py:125-267` |
| **本期** | B5 | `AssistantMessage(kind="play_session")` 承载一局：genre / 规则参数 / `world_state` / 当前回合指针 / 存档点列表；新增 `GET/POST /api/projects/{pid}/play/sessions` 与 `/{sid}` | `routers/theatre.py`（**新增路由文件 `routers/play.py` 更干净**，避免破坏 `tests/test_theatre.py`） |
| **本期** | B6 | 分区首页 `PlayHub.vue`：列出已开的局（按 genre 分组）+ 四款游戏的新建入口；每局可继续 / 另开 / 封存 | 新文件 `frontend/src/views/PlayHub.vue`；`frontend/src/router/index.ts` 加子路由 |
| **本期** | B7 | 分支树：前端树形渲染（数据来自 `summary()` 的 `parent_id` / `root` / `number`）；节点可点选跳转；显式存档点（写 `world_state.checkpoint`）；**每轮自动存档 + 手动打点并存**（§5-Q8） | `frontend/src/views/TheatreView.vue:100-101`、`:614-620`；`frontend/src/api/theatre.ts` |
| **本期** | B8 | 世界状态面板改为**读引擎投影**而非前端自行折叠（消除前后端两套口径） | `TheatreView.vue:104-116`、`:414-419` |
| **本期** | B9 | 代码级校验：HOST 返回的 `changes` 必须落在已知对象或已冻结卡片上，否则丢弃并记原因（提示词已有约束 `theatre.py:547-548`，但无代码校验）。**必须与 B2 同批落地**（见 §3.6 风险提示 2） | `generation/theatre.py:634`；`generation/world_state.py` |
| **本期** | B10 | 双向测试：状态跨 20 轮可读；非法 `changes` 被丢弃；跨场继承受章节约束；`writer_snapshot` 投影不含私密项；物品数量运算正确；检定公式与成长写回正确；既有 `tests/test_theatre.py`(445) / `test_theatre_writer_snapshot.py`(151) 全绿。**测试随批次同步写，不留到最后** | `tests/test_theatre.py` 等 |
| **本期** | B11 | 物品栏与资源结构化：`item` / `resource` 的 `after` 升级为 `{name, qty, unit, owner}`；**数量运算由引擎算，不由模型算**（模型只声明「获得/消耗 N 个」，引擎维护余额并拒绝透支） | `generation/world_state.py`；`theatre.py:71-78` |
| **本期** | B12 | 物品来源白名单：`runtime_cards()` 的 `item` 卡（`theatre.py:373-386`）作为可获得物品的来源；模型凭空造物一律丢弃。**依赖 B9 的校验位** | `generation/theatre.py:373-386` |
| **本期** | B13 | 数值与检定最小集：属性（3–6 项）+ 技能 + DC 表 + 成长；检定 = `d20 + 属性修正 + 技能修正 vs DC`；结果仍写 `public["check"]` 三字段（`roll` / `difficulty` / `success` 不变，不动 `writer_snapshot` 的 `theatre.py:223-231` 校验） | 新文件 `generation/rulesets/tabletop.py`；`theatre.py:607-609` |
| **本期** | B14 | 属性来源：优先读角色卡 `profile`（`theatre.py:307`），其次 `StoryCard(kind="character").fields`；缺失时给默认值并在开场提示 | `generation/theatre.py:296-348` |
| **本期** | B15 | 规则层的规则来源：**优先从 `StoryCard(kind="rule")` 读**（作者可改，零迁移），ruleset 模块只提供缺省（§5-Q9） | `theatre.py:373-386` |
| **P2** | B16 | 地图与场景移动：`world_state.places`（节点 + 邻接表 + 移动代价）；移动作为玩家动作；HOST 提示词加移动约束。**不在本期**，理由见 §3.5 | `generation/world_state.py`；`theatre.py:51`、`:544-553` |
| **P2** | B17 | 复用 `StoryCard(kind="scene")` 的 `location` / `time` / `atmosphere` / `senses` 作为地点节点定义。**不在本期** | `theatre.py:340-342` |
| **P2** | B18 | 文游页「一键送入正文」按钮（当前只有 `WritingPanel.vue:1733-1750` 的选择器，文游页无入口） | `frontend/src/views/TheatreView.vue`；`WritingPanel.vue` |

### 3.8 验收标准

| # | 判据 |
| --- | --- |
| V1 | 分区首页可见 4 款游戏；同一项目可同时存在 ≥ 2 款游戏的 ≥ 2 个存档，互不串状态 |
| V2 | 第 20 轮的 `public.world_state` 仍包含第 1 轮获得的道具 / 资源（构造测试：第 1 轮 `item` 变化，第 20 轮断言仍在快照中） |
| V3 | 模型返回的 `changes` 中，未知对象且无卡片来源的条目被丢弃，回合 payload 中有可读丢弃原因 |
| V4 | 分支树能渲染 ≥ 3 层的分支结构，节点可跳转；显式存档点可创建、可从存档点继续，且从存档点继续**不继承**存档点之后的变更 |
| V5 | **物品栏**：模型声明「消耗 3 个」而余额只有 2 个时，引擎拒绝透支并记原因；数量变化由引擎计算，模型无法直接改写余额 |
| V6 | **数值检定**：同一次尝试在属性/技能修正不同时，`public["check"]` 的 `success` 结果随之变化；`roll` / `difficulty` / `success` 三字段形状不变，`writer_snapshot` 校验仍通过；成长写回后下一轮修正值生效 |
| V7 | `git diff --stat backend/app/models.py backend/app/db.py` 为空 |
| V8 | `tests/test_theatre.py`(445) + `tests/test_theatre_writer_snapshot.py`(151) 全绿；新增测试覆盖状态聚合 / 继承 / 校验 / 投影 / 物品运算 / 检定公式 |
| V9 | 5766 口径全量门禁绿（**每批次各跑一次**，见 §3.6 风险提示 1） |

### 3.9 本能力明确不做

- **本期不做地图与场景移动**（B16 / B17 留 P2）。理由见 §3.5：需新写节点 + 邻接表 + 移动代价，会牵动 HOST 提示词、叙事连贯性与 `writer_snapshot` 的场景投影，且本期已合并两项能力。
- 不新建数据库表（`play_session` / 世界状态全部走 `AssistantMessage`）。若未来要跨项目共享游戏模板，见 §5-Q4（**需用户单独批准**）。
- **不做完整跑团职业系统 / 法术表 / 战斗轮**——B13 只做「属性 + 技能 + DC + 成长」最小集。
- 不删除或重写现有 `TheatreView.vue`（930 行）与 `theatre.py`（638 行）；`scene` / `tavern` 合并为「角色剧场」款时，**保留原 mode 值不变**，只在分区层做映射（§5-Q12）。
- 不改 `writer_snapshot()` 的既有校验语义（`path` 链完整性、秘密隔离）——B4 只追加状态投影。
- 不做多人联机 / 实时对战。
- 不做「数值与检定」对 `adventure` / `simulation` / `scene` 模式的渗透——本期只改 `tabletop` 的检定，其他模式仍走现有叙事裁决。

---

## 4. 能力三：大纲两段式（提案态）

### 4.1 问题陈述

用户：「大纲问题是目前模型做大纲太慢了，我希望与agent聊天的时候，出大纲先出一个大概剧情走向与简介，用户同意以后再深入构造」。

根因（§1.5）：**三条链路都没有中间态**。

- agent 对话链路（`propose_action(kind="plan_outline")`）要模型在**一次工具调用**里写出整份大纲；
- `/story-room` 的 `draft` 模式一次要 6 项全量（`routers/story_plan.py:641`），且 `story.Plan` 的交叉校验极重（`generation/story_plan.py:136-175`）；
- `/story-room/deep` 的 pipeline 从 `architecture` 直接进 `characters`（`agents/story_plan_pipeline.py:986-993`），作者要等八阶段跑完才看到第一版。

### 4.2 目标

| # | 目标 | 可度量判据 |
| --- | --- | --- |
| G1 | agent 对话里出大纲时，**第一段只出全书简介 + 分卷走向**，作者确认后才展开 | 提案态单次模型调用产出 ≤ 800 字；不触发 `story.Plan` 交叉校验；作者确认前 `project.outline` 与 `story_active` **不被写入** |
| G2 | 提案态**明显更快** | 提案态 = 1 次模型调用；深入态沿用既有链路（`plan_outline` 或 `/story-room/deep`），不重复实现 |
| G3 | 模型**不能在第一段偷跑细节** | 提案态回复中不含章号级细节 / 人物全名清单 / 伏笔埋设回收字样；违反则重试一次，仍违反则截断并提示 |
| G4 | 零 DDL、零破坏 | 提案态存 `AssistantMessage(kind="outline_proposal", payload=JSON)`；不写 `project.outline`、不写 `story_active`；既有大纲链路与测试全绿 |

### 4.3 为什么这样会快

| 维度 | 现状（一次到位） | 提案态 |
| --- | --- | --- |
| 模型调用次数 | `plan_outline`：1 次但输出极长；`/story-room/deep`：8+ 阶段 | **1 次，输出 ≤ 800 字** |
| 输出量 | 整份章纲列表 / 6 项全量总纲 | `overview`（≤400 字）+ `volumes`（≤8 卷 × 每卷 goal/turn 各 ≤60 字） |
| 校验成本 | `story.Plan` 全套交叉校验（`volumes` 连续、`timeline` 递增唯一含首末章、`characters` 出场不越界、每条 `thread` 需 `plant < echo < resolve`、关系检查点递增） | **零交叉校验**（`characters` / `relationships` / `threads` / `timeline` 全部留空） |
| 返工代价 | 方向错了要重跑全部 | 方向错了只重出简介，代价 ~1/10 |

### 4.4 提案态设计

**schema（复用既有模型，零新造）**：

```python
# backend/app/generation/outline_proposal.py（新文件）
from app.generation.story_plan import Overview, Volume   # 已存在，story_plan.py:27-39

class Proposal(StrictRequest):        # StrictRequest 已是 extra="forbid"
    answer: str = Field(min_length=1, max_length=2000)   # 给作者的话：取舍、风险、一个关键追问
    overview: Overview                 # premise / synopsis / ending
    volumes: list[Volume] = Field(min_length=1, max_length=8)
```

> `StrictRequest` 已是 `extra="forbid"` → 模型多写的 `characters` / `threads` / `timeline` **在 schema 层就被拒**，这是防偷跑的第一道闸。

**交互形态（三种，缺一不可）**：

| 作者动作 | 语义 | 后续 |
| --- | --- | --- |
| **同意并深入** | 认可简介与分卷走向 | 提案态写入 `artifacts["architecture"]` 预置 → 触发深入构造（默认走 `/story-room/deep`，pipeline 跳过 `architecture` 阶段，见 `story_plan_pipeline.py:981-985`） |
| **改一改** | 方向对但要调整 | 回到讨论态，模型**只重出简介 + 走向**（仍不构造细节）；可多轮，每轮都是提案态 |
| **先不要** | 方向不对 | 提案卡置为 `rejected`，留痕不落库；可让模型换方向重来 |

**提案卡**复用既有 `pending_actions.build_action_proposal_action()`（`agents/pending_actions.py:594`），不新造卡片机制。

**落库**：`AssistantMessage(kind="outline_proposal", payload={status, overview, volumes, base_fingerprint, ...})`。

- **不写** `project.outline`、**不写** `story_active`（`generation/story_plan.py:22`）——作者确认前，写作链路看不到任何提案内容。
- `base_fingerprint` 沿用 `story.fingerprint(project, active)`（`story_plan.py:215-221`），提案过期判定与既有总纲一致。

### 4.5 防「模型在第一段偷跑细节」的四道闸

| # | 闸 | 实现 | 参照先例 |
| --- | --- | --- | --- |
| 1 | **schema 硬约束** | `Proposal` 只接受 `answer` / `overview` / `volumes`，`extra="forbid"` | `StrictRequest` 既有行为 |
| 2 | **字数上限** | `synopsis ≤ 400 字`（`Overview.synopsis` 已是 `max_length=4000`，提案态单独收紧）、每卷 `goal` / `turn` ≤ 60 字、卷数 ≤ 8 | — |
| 3 | **提示词禁令** | 系统提示明确：「本轮只出全书简介与分卷走向。不写章号级事件、不列人物全名清单、不写伏笔埋设与回收、不写时间线。」 | `outline_room.SYSTEM:70`「只讨论时 entries 必须为空…绝不写章纲」 |
| 4 | **服务端后置校验** | 正则扫 `第\s*\d+\s*章` / `埋设` / `回收` / `伏笔` 等章级标记；命中则**带原因重试一次**，仍命中则**截断并提示作者**（不静默放行） | `outline_room.parse_reply()` 的 discuss 模式「模型多写的 entries 一律忽略」（`outline_room.py:85-94`） |

### 4.6 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | C1 | 新增 `backend/app/generation/outline_proposal.py`：`Proposal` 模型 + 系统提示词 + `parse_proposal()`（含四道闸） | 新文件；复用 `generation/story_plan.py:27-39` |
| **P0** | C2 | agent 工具侧新增「出大纲提案」路径：`propose_action` 的 `plan_outline` 之前先出提案态；确认后才走原 `_exec_plan_outline` / `/story-room/deep` | `agents/registry.py:4041-4080`（工具 schema）、`agents/action_proposals.py:109-120`、`:405-426` |
| **P0** | C3 | 提案卡三动作（同意并深入 / 改一改 / 先不要），复用 `build_action_proposal_action` | `agents/pending_actions.py:594` |
| **P0** | C4 | 落库 `AssistantMessage(kind="outline_proposal")`；**不写** `project.outline` / `story_active`；过期判定沿用 `story.fingerprint` | `routers/story_plan.py` 或新 `routers/outline_proposal.py` |
| **P0** | C5 | 深入态衔接：确认后的 `overview` + `volumes` 作为 `artifacts["architecture"]` 预置，pipeline 跳过骨架阶段 | `agents/story_plan_pipeline.py:981-985` |
| **P0** | C6 | 双向测试：提案态不含章级细节（构造「模型偷跑」的假响应，断言被拒/被截断）；确认前 `project.outline` 不变；确认后 pipeline 复用 `architecture` 不重复调用 | `tests/test_story_plan.py`、`tests/test_story_plan_pipeline.py`、新 `tests/test_outline_proposal.py` |
| **P1** | C7 | 提案态可作者手改（改完再确认），沿用 `story-room` 的 `manual` 模式范式（`routers/story_plan.py:44`） | `routers/story_plan.py` |
| **P1** | C8 | 提案态历史列表与回看（多轮提案可对比） | 新端点 + `frontend/src/views/StoryPlanView.vue` |
| **P1** | C9 | `/story-room`（非 agent 路径）也走两段式：`draft` 模式新增「先出提案」选项 | `routers/story_plan.py:603-676` |
| **P2** | C10 | 提案态与 `outline_qa` 的 `gate` 联动（提案通过门禁才允许深入）；顺带补上 `repair` 端点的前端入口（当前零引用） | `routers/outline_qa.py:140`；`frontend/src/api/client.ts:2470-2520` |

### 4.7 验收标准

| # | 判据 |
| --- | --- |
| V1 | agent 对话里说「帮我出大纲」，第一段回复只含全书简介 + 分卷走向，**不含**章号级事件 / 人物全名清单 / 伏笔埋设回收 |
| V2 | 提案态单次模型调用的输出 ≤ 800 字（服务端断言） |
| V3 | 作者点「同意并深入」之前，`project.outline` 与 `story_active` **均无变化**（`git`-clean 级别：查库断言） |
| V4 | 构造「模型偷跑章纲」的假响应，服务端重试一次后仍违规 → 截断 + 提示，**不静默放行** |
| V5 | 确认后深入构造**不重复调用** `architecture` 阶段（pipeline 复用断言） |
| V6 | 「改一改」多轮后仍为提案态，不产生任何细节构造 |
| V7 | 5766 口径全量门禁绿 |

### 4.8 本能力明确不做

- 不重构 `story_plan_pipeline` 的八阶段。
- 不改 `story.Plan` / `story.Architecture` 的既有校验规则。
- 不改 `project.outline` 的存储形态（仍是 `list[str]`）。
- 提案态**不写** `project.outline`、**不写** `story_active`。
- 不做「提案态自动深入」（作者不点头绝不展开，这是本需求的核心）。

---

## 5. 决策定稿（v2）

> **本节不留待确认项。** 12 个问题全部有结论：4 项由用户拍板（D1–D4），8 项按推荐定稿。架构师可直接按结论实现。

| # | 问题 | 结论 | 状态 | 理由 |
| --- | --- | --- | --- | --- |
| **Q1** | 去 AI 味多轮重写的 N 默认值？ | **3**（`deslop_max_rounds`，可配 1–5） | ✅ 已按推荐定稿 | 第 1 轮解决大部分；第 2 轮把剩余命中句重新标记后命中率显著上升；第 3 轮仍不收敛通常说明**护栏与规则冲突**（字数下限 92% / 段数 ±10%），继续只是重复烧钱。实际轮数落 `quality["deslop"]["rounds"]` 统计后再校准 |
| **Q2** | 去 AI 味的成本上限怎么控？ | **单段 token 上限 + N 轮硬顶**双保险，**不做**「按项目预算动态降级」 | ✅ 已按推荐定稿 | 用户说「可接受多次，优先效果」；动态降级会让同一本书前后段质量不一致，作者无法预期。硬顶 + 可读 `stop_reason` 更可控 |
| **Q3** | 文游「一款游戏」的边界：同一项目里多款游戏，还是一个项目就是一款游戏？ | **同一项目里多款游戏**（分区首页 + 多局） | ✅ 已按推荐定稿 | 用户原话「文游是个大分区啊，里面不是有好几款不同的文游」——「大分区」「好几款」明确指向多款共存 |
| **Q4** | 文游是否要跨项目共享（游戏模板库 / 全局角色卡 / 跨书世界状态）？ | **本期不做**（P2 之后再议）；若要做**需用户单独批准新建表** | ✅ 已按推荐定稿 | 跨项目共享必须新表，触碰铁律 2；且当前没有任何用户诉求指向跨项目。**这是本 PRD 唯一的「需用户单独批准」项** |
| **Q5** | 大纲提案态确认后，深入构造走哪条链？ | **默认 `/story-room/deep`**（多 agent 流水线，质量高），同时提供「快速」选项走单次 `plan_outline` | ✅ 已按推荐定稿 | 用户抱怨「太慢」但没说「要粗糙」。提案态已经解决了「第一段慢」的痛点，深入阶段慢是可以接受的（作者已点头）；给一个快速选项能覆盖「就是想要个粗纲」的场景 |
| **Q6** | 提案态是否允许作者直接手改简介/走向再确认？ | **允许** | ✅ 已按推荐定稿 | `story-room` 已有 `manual` 模式（`routers/story_plan.py:44`），手改是既有范式；且「改一改」若只能靠模型重出，方向微调的成本反而更高 |
| **Q7** | 去 AI 味重写前后的原稿是否必须可还原？ | **必须，且已提到 P0**；载体 = `quality["deslop"]["original_text"]` + `original_summary` | ✅ **用户拍板（D3）** | 「引擎改坏了」若无退路，作者会倾向关掉引擎——与「优先效果」的目标相反。载体选型与五条实现要点见 §2.5（`GenerationSnapshot` 因非空外键 + 落库前无 id 而**不可用**） |
| **Q8** | 文游的显式存档点：每轮自动存档，还是只手动打点？ | **每轮自动 + 手动打点并存** | ✅ 已按推荐定稿 | 数据层每轮本来就落一行 `theatre_turn`（`routers/theatre.py:233`），自动存档零额外成本；手动打点解决「我想回到这个关键抉择」的诉求。两者不冲突 |
| **Q9** | 数值系统的规则来源：写死在 ruleset 模块，还是从 `StoryCard(kind="rule")` 读？ | **优先从 `StoryCard(kind="rule")` 读，ruleset 模块只提供缺省** | ✅ 已按推荐定稿 | 零迁移、作者可改、与 `runtime_cards()`（`theatre.py:373-386`）既有机制一致；写死会让「规则怪谈」这类题材无法自定义 |
| **Q10** | 修 `parse_quality` 透传（`deslop` / `ai_flavor_catalog` / `implicit_ai_detection`）是否算在本次范围内？ | **算，且列为去 AI 味 P0（A3）** | ✅ **用户拍板（D2）** | 不修这条，「作者怎么知道引擎在起作用」这个需求**根本无法成立**（§1.2 已验证前端三项 check 是死代码）。这是既有缺口，不是本次新增 |
| **Q11** | 隐性检测（11 维）的 `status` 从硬编码 `"shadow"` 改为跟随 `mode` 后，是否允许它参与重写触发？ | **本期不参与**（仍只报告，进 L3 质量报告） | ✅ 已按推荐定稿 | 它的判据是「偏离参考分布」，与「AI 腔」不是一回事（`ai_detection/engine.py:116-119` 注释明确区分了「执行」与「结果」）。混用会把「作者风格偏离参考」误判成 AI 味 |
| **Q12** | 文游是否需要保留现有 `TheatreView.vue` 的 5 模式下拉作为「角色剧场」款的内部选项？ | **保留**（`scene` / `tavern` 合并为一款，但 **mode 值不变**） | ✅ 已按推荐定稿 | 避免 445 行既有测试回归；且 `tavern`（纯对话）与 `scene`（多角色轮流）的核心循环确实不同，合并会丢能力 |

**用户拍板的另外两项**（不在 Q 编号内）：

| # | 决策 | 状态 |
| --- | --- | --- |
| **D1** | 文游分期合并：底座 + 物品栏 + 数值一起做，地图留 P2 | ✅ 用户拍板（§3.5 / §3.6 / §3.7） |
| **D4** | 本 PRD 入库（`docs/*` 被 `.gitignore:115` 忽略，需 `git add -f`） | ✅ 用户拍板 |

---

## 6. 分期与门禁

| 期 | 内容 | 门禁要求 |
| --- | --- | --- |
| **本期 · 去 AI 味** | A1–A7（定位 / 统一判定 / 透传 / 多轮收敛 / 一句提示 + 开关 / **还原** / 双向测试） | 5766 口径全量绿；`git diff --stat backend/app/models.py backend/app/db.py` 为空 |
| **本期 · 文游** | B1–B15（底座 + 分区形态 + 分支树 + 校验 + **物品栏** + **数值检定**）。实施顺序见 §3.6（四个批次） | 同上 + `tests/test_theatre*.py` 全绿；**每批次各跑一次全量门禁** |
| **本期 · 大纲** | C1–C6（提案态 / 三动作 / 落库 / 衔接 / 测试） | 同上 + `tests/test_story_plan*.py` 全绿 |
| **P1** | A8–A10（L3 质量报告 / 豁免规则 / `status` 跟随 `mode`）、C7–C9 | 同上 |
| **P2** | A11–A12、B16–B18（**地图与场景移动** / 一键送入正文）、C10 | 同上 |

**每期收口必做**：

1. `export PYTEST_DEBUG_TEMPROOT=<全新空目录>`
2. `python -m pytest -p no:cacheprovider --junitxml=<路径>.xml`
3. 从 XML 读 `tests / failures / errors / skipped` 报数，**不用终端最后一行、不用退出码**
4. 报数必须注明「5766 口径」与覆盖到哪个 HEAD
5. 不 `git push`
