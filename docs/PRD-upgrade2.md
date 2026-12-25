# 增量 PRD：以真实体验提升为目标的完整升级（upgrade2）

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `c072779`（core3 全部收口 + CI 绿） |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 门禁口径 | **6374**（478 文件） |
| 上一轮交付（**不要重做**） | `docs/PRD-core3.md` / `ARCH-core3*.md` / `IMPLEMENTATION-core3-*.md` / `QA-core3-*.md` |
| 文档性质 | 增量 PRD · 五条工作流 `U-A`…`U-E` |
| 版本 | v1 |

---

## 0. 全局约束与需求来源

### 0.1 项目铁律

| # | 铁律 | 对本 PRD 的含义 |
| --- | --- | --- |
| 1 | 门禁证据只认 XML JUnit；本轮口径 **6374** | **只在最后统一跑一次全量门禁**（用户明确要求，避免中途拖慢）；报数必须带 `tests/failures/errors/skipped` |
| 2 | **不许改** `backend/app/models.py`、`backend/app/db.py` | 全部方案**零 DDL**：新状态走 `AssistantMessage(kind, payload)` / `project.plot_bible` JSON 键 / `generations.quality_json`。确需新表统一标「**需用户单独批准**」 |
| 3 | 不许 `git push` | 交付以本地提交为准 |
| 4 | 临时文件用 `tmp_path` | 新增测试一律 `tmp_path` |
| 5 | 跑门禁前 `export PYTEST_DEBUG_TEMPROOT=<全新空目录>` | 否则 `test_seed_dir_resolution` 因本机环境噪声变红 |
| 6 | 不伪造状态让测试变绿；不放宽断言、不加 `skip` | 「不达标保留原稿」类需求必须写**双向**测试 |
| 7 | 不做表面改动 —— 用户原话「不要只做表面改动，直接修改实现而非只给方案」 | 每条 P0 必须落到**代码**（有文件、有函数、有验收），不接受「优化体验」类空话 |

### 0.2 用户需求全文（唯一来源）

> 「请对现有项目做一次以实际体验提升为目标的完整升级，不要只做表面改动，直接修改实现而非只给方案。前端：在 agent 对话中实时展示模型当前真实执行的动作与阶段，确保信息来自真实执行事件而非静态占位，参考同类 harness 软件的可观测交互；强化前端效果，加入合适的图片、动画与反馈；升级文游界面，使视觉完成度和交互逻辑接近市面同类产品。后端：充分研究整个后端结构、生成链路与社区相关研究，调整 AI 腔调和剧情结构设计，让生成文章更有人味、偏抒情、减少机械感；各模块需互相支撑形成互补，而非孤立堆叠。大纲引擎：支持生成复杂但受明确复杂度/规模上限约束的大纲，参考知名时间题材游戏与小说，目标是达到完美时间闭环、诡计性叙事、真正时间嵌套（大循环套小循环）、自洽的时间理论，并在结局收束剧情与伏笔。不限制 token、时间、联网搜索次数和 subagent 派发数量；充分调研后一次性完成并迭代到满足上述标准，验收门禁仅在最后统一执行，避免中途拖慢进度。」

### 0.3 五条工作流编号

| 线 | 主题 | 用户原话要点 | 目标文件/模块主战场 |
| --- | --- | --- | --- |
| **U-A** | Agent 对话 · 真实执行可观测 | 「实时展示模型当前真实执行的动作与阶段，信息来自真实执行事件而非静态占位」 | `routers/assistant.py` SSE · `AssistantWorkspace.vue` |
| **U-B** | 前端视觉 / 动效 / 反馈 | 「加入合适的图片、动画与反馈」 | `frontend/src/style/` · 全局组件 |
| **U-C** | 文游界面 | 「视觉完成度和交互逻辑接近市面同类产品」 | `TheatreView.vue` · `PlayHub.vue` · `routers/play.py` |
| **U-D** | 后端文风 + 剧情结构 | 「调整 AI 腔调和剧情结构设计，更有人味、偏抒情、减少机械感；各模块互相支撑」 | `generation/prompts.py` · `ai_flavor_catalog.py` · `deslop_guard.py` · `style/` |
| **U-E** | 大纲引擎 · 时间题材 | 「复杂但受明确复杂度/规模上限约束」「时间闭环 / 诡计性叙事 / 时间嵌套 / 自洽时间理论 / 结局收束」 | `generation/story_plan.py` · `agents/story_plan_pipeline.py` · `outline_qa/` |

### 0.4 上一轮（core3）已交付，本轮**不得**当作缺口重做

| 已交付 | 证据（本轮已复核） |
| --- | --- |
| 35 条 AI 腔规则 + **句级定位** `locate` / `locate_all` / `exempt` | `generation/ai_flavor_catalog.py:701`（`locate`）、`:728`（`locate_all`）、`:748`（`flag_label`）、`:841`（`rewrite_reasons`） |
| `deslop_guard` 统一消费 catalog，删掉四条硬编码正则 | `generation/deslop_guard.py:101`（`flagged_sentences(text, limit=12, *, report, ...)`）、`:148`（`build_report(..., exempt=())`）、`:209`（`deslop_rewrite_once`） |
| `parse_quality` 透传 `deslop` / `ai_flavor_catalog` / `implicit_ai_detection` | 上一轮 A3 已落地（本轮复核：`quality` 读取侧已有三键） |
| 文游世界状态引擎（聚合 / 回灌 / 校验 / 继承 / 投影） | `generation/play_world.py`（1191 行）：`WORLD_STATE_VERSION="play-world-v1"`(`:31`)、`OBJECT_KINDS`(`:34`)、`aggregate`(`:688`)、`apply_turn`(`:738`)、`render_for_prompt`(`:985`)、`project_public`(`:1035`) |
| 物品栏 / 资源结构化 + 数量运算 | `play_world.py:43`（`_QUANTITY_KINDS=("item","resource")`）、`:440`（`_compute_after`）、`:49`（`QTY_MAX=9999`） |
| 数值与检定 + 成长 + 规则层 | `generation/rulesets/tabletop.py`（380 行）；`theatre.py:200`（`_tabletop_check`） |
| **地图与场景移动**（上一轮标 P2，实际已交付） | `play_world.py:90-126`（`Places`/`PlaceNode`/`MoveLog`）、`:561`（`build_places`）、`:637`（`_apply_move`）；`theatre.py:94`（`PlaceMove`）、`:187`（`_place_rule`）、`:548`（`runtime_places`） |
| 大分区 + 多款游戏（`PlayHub` / `play_session`） | `frontend/src/views/PlayHub.vue`（206 行）；`routers/play.py`（375 行：`/sessions`、`/sessions/{sid}`、`/bind`、`/checkpoints`、`/seal`） |
| 大纲两段式提案态 | `generation/outline_proposal.py`（339 行：`Proposal`(`:85`)、`parse_proposal`(`:120`)、`scan_detail_leak`(`:152`)、`to_architecture`(`:235`)、`proposal_gate`(`:284`)） |

> **结论**：本轮五条线**不是补功能缺口**，而是把已经有数据的能力**抬到「体验可感知」**（A/B/C）与**抬到叙事层**（D/E）。

---

## 1. 调研结论（五组，可借鉴点 → 对应到具体需求）

> 每组写：调研发现（具体产品/作品名）+ 可借鉴点 + 落到哪条需求。

### 1.1 同类 harness 的可观测交互

| 来源 | 调研发现（可核对） | 可借鉴点 | 落到 |
| --- | --- | --- | --- |
| **Claude Code CLI / Agent SDK** | ① 工具进度行 `ToolProgress` 是**实时行进**的状态行（独立于 `Spinner` 与 `TurnDuration`）；② `ToolUse` / `ToolResult` / **`ToolGroup`（可折叠的一组工具调用）** 是独立可渲染单元；③ **Spinner 是状态机**而非转圈：`requesting`（等首 token，50ms/帧快速 shimmer）、`thinking`（收到 thinking_delta，200ms/帧慢速 shimmer）、`responding`（text_delta，旋转字符）、`tool-input`（input_json_delta，旋转+换色）、`tool-use`（工具执行中，旋转+进度）；④ 工具自身可 `yield {type:'progress'}` 把 stdout/stderr 实时推给 UI；⑤ turn 结束有 `TurnDuration` 行 | **「阶段 → 视觉节律」映射**；**工具调用可分组折叠**；**进度行与耗时行分离** | U-A 的 `phase` 事件与 Spinner 节律；U-A 的步骤折叠 |
| **LangGraph Studio** | ① 图模式下**节点路径实时点亮**；② 每个节点**输入/输出/状态**可展开，`Pretty` / `JSON` 双视角切换；③ 支持**中断**与**时间旅行**（从检查点重跑）；④ 线程历史按回合/节点/键折叠 | **双视角切换（人读 / 机器读）**；**节点级可展开**；**中断/回放** | U-A 的 `detail` 面板 Pretty/JSON 切换；U-A 的「重试/中断」回显 |
| **Manus** | ① 「Take Over」：遇到需要人工的验证时**从自动切到人接管**再交回；② 全程可实时观看（云浏览器/本地浏览器） | **接管点是一个显式状态**（不是错误） | U-A 的 `needs_human` 状态；U-C 的「暂停后接管」 |

**本仓现状取证（这是 U-A 的问题陈述）**：

| 事实 | 证据 |
| --- | --- |
| SSE 只发 `steps` / `meta` / `delta` / `done` / `error` | `routers/assistant.py:2569-3090`（`chat/stream` 全段） |
| **有一条写死的静态占位**：`name="工具检索" / meta="进行中" / detail="模型正在选择只读工具"` | `assistant.py:2662-2665` |
| 真实工具事件只带 **3 个字段** | `assistant.py:1512-1518`：`{"name", "meta": f"第 {step} 步 · {状态}", "detail": arguments}` |
| 真实轨迹里**其实有** `step/seq/status/latency_ms/cached`，但 SSE 没带 | `assistant.py:1310-1319`（`entry` 构造）、`:1488`（`latency_ms` 落 invocation 记录）；`frontend/src/api/types.ts:1400` 已有 `latency_ms?: number` |
| `thinking`（推理字数 + 首正文前耗时）**只在 `done` 里下发** → 流式期间界面完全不知道模型在思考 | `assistant.py:2213-2229`（`_thinking_meta`）、`:3053`（`"thinking": _thinking_meta(provider)`）；前端 `AssistantWorkspace.vue:5049-5054` 只在 `!turn.loading && !turn.streaming` 时渲染 |
| 前端 `liveSteps` 只保留 3 字段 | `AssistantWorkspace.vue:960-966`（`{name, meta, detail}`） |
| 增量追加时靠**字符串匹配**识别占位 | `AssistantWorkspace.vue:2689-2694`：`turn.liveSteps[0]?.meta === "进行中"` —— 一旦本地化/改文案就失效 |
| 已有 4 个 detail 面板（本质是「已读资料」） | `AssistantWorkspace.vue:4083-4088`：`steps`「本轮读取的资料」/ `evidence`「证据原文」/ `tools`「工具调用轨迹」/ `web`「联网检索来源」 |
| 文游页也有**静态流程条**（01 读取卡片 → 02 推理行动 → 03 裁决后果 → 04 记账与续接），固定文字，不是真实进度 | `TheatreView.vue:472-475` |

### 1.2 市面同类文游产品

| 来源 | 调研发现 | 可借鉴点 | 落到 |
| --- | --- | --- | --- |
| **橙光** | ① **变量系统**分普通（单存档）/ 永久（跨存档）/ 系统（内置）变量；② 数值操作 + **条件分歧**（`beauty≥60` → 不同剧情）；③ **文字选项组 / 图片选项组**（图片选项专门用于大地图探索 / 触摸系统）；④ 立绘左·中·右 + 远景图 / 背景图 / 前景图；⑤ 画面效果：天气（刮风/下雨/下雪）、**等待帧数**、画面闪烁、画面震动；⑥ **剧情树**（可折叠、可跳转、跳转前需测试）；⑦ 结局 1/2/3；⑧ **二周目数值**（不随完结清除）；⑨ CG 鉴赏 / BGM 鉴赏 / **碎片收集**；⑩ 存档显示日期时间 | **数值面板**、**条件分歧可视化**、**二周目（跨周目持久值）**、**收集物（CG/碎片）**、**结局清单**、**图片选项（地图）** | U-C 的 `P1/P2` 需求（数值面板、结局图鉴、跨周目值） |
| **易次元** | ① 数值面板：横版立绘建议 340×480、竖版 670×450；② **解锁式好感**（未遇见 → 灰色未解锁；遇见后 → 彩色）；③ 数值条控件绑变量；④ 面板图片可按条件切换（换装玩法） | **「未解锁→已解锁」的视觉状态**；**数值条 + 绑定变量** | U-C 的角色状态卡（灰/彩色 + 数值条） |
| **NovelAI** | ① 记忆三件套：Memory（顶部）+ Author's Note（末尾）+ **Lorebook**（关键词触发、regex 键）；② **会话级难度档**（默认 / 轻度挑战 / 有挑战 / 高难度）**实时保存到会话**，且「不改写设定、不进可缓存的前缀」；③ **下一组选项带风险标签，但标签只是预告层** | **难度档（会话级）** + **选项风险标签** | U-C：把 `adventure` 三选一加上「风险预告」；U-C：`tabletop` 加会话级难度档 |
| **AI Dungeon** | ① Story Cards / Plot Essentials / Story Summary / Author's Note / **Memory Bank**（25→800 条）；② 自动摘要 + 检索 + **定时重写 running summary**；③ Do / Say / Story 三种动作前缀 | **「动作前缀」降低输入成本** | U-C：输入区加 `行动/说/旁白` 三态前缀（P1） |
| **SillyTavern** | ① Character Card / Group chats（多 bot 同场）/ 世界书 World Info / 自动摘要扩展 / TTS / **角色表情 sprites**；② 重试（重抽）与分支对话是**一等公民按钮** | **「重抽 / 分支」必须是一级按钮**（不是藏菜单） | U-C 回合操作条：重抽 / 另演一版 放主位 |
| **The Sexy Brutale / Elsinore（时间题材参考）** | 循环内「在正确的分钟插入一个小动作」；Elsinore 有 **timeline interface** 追踪「谁在哪、何时」 | **时刻表界面** | U-E 的「时刻表」投影（U-C 也可用） |

### 1.3 时间题材游戏与小说（U-E 必读）

| 作品 | 结构可工程化的点 | 落到 U-E |
| --- | --- | --- |
| **《命运石之门》** | **世界线收束法则** = 收束事件（无论如何都会发生）+ 非收束事件（可改）**两层**；`D 短信`（信息回过去）、`Time Leap`（意识回过去，只能回到自己身体存在的时刻）、`FG/C-204`（物质传送）三种回跳手段，**代价与可达时间各不相同** | `anchored`（收束）vs `free`（可改）双层标记；**回跳手段 = 有前置条件的能力**（时间跳跃不能到「自己不存在」的时刻） |
| **《Ever17》/《Remember11》** | 叙述性诡计靠 **reader_knows 与 character_knows 的错位**（读者以为的人的同一性/位置/时间被欺骗） | 复用既有 `ThreadEcho.reader_knows` / `character_knows`（`story_plan.py:94-95`）；新增 `TrickPoint` |
| **《极限脱出 999》** | 「数字根 / 门号」约束 = **硬规则生成的可判定路径**（不是作者拍脑袋） | 时间规则写成**可判定的约束**（见 §6.4） |
| **《星际拓荒》Outer Wilds** | ① 22 分钟硬循环；② **唯一进度是知识**（世界重置，认知留下）；③ 「**何时**可达」是第二张地图（同一地点在不同时刻通/不通）；④ 循环内**不可兼得**（同一轮只能做一件事） | `carry`（跨循环携带）只许 `knowledge/memory`；「时刻表 + 可达窗」字段；**互斥选择**约束 |
| **《梅祖拉的假面》** | ① 三天 = 24 分钟分段，NPC 有**日程表**（Bombers' Notebook 记日程 + 可做时段）；② 循环末尾**主动回跳**与**被动回跳**两种入口；③ 循环内同一轮**冲突选项不可兼得**（送信给邮差 vs 自己送） | `LoopLayer.entry/exit` 两种入口；`exclusive_with`（互斥）标记 |
| **《Braid》** | 时间回溯是**可逆维度**，但不同维度的可逆性不同（有的能回、有的只能回一点） | **「可逆性」不是二值**：`rewindable: full|partial|none` |
| **《恐怖游轮》/《前目的地》** | 自证循环（bootstrap）：信息/物件**无起源** | `CausalEdge.kind="bootstrap"`，必须显式声明「无起源但要被 `TrickPoint` 或 `anchor` 认领」 |
| **《十二猴子》/《信条》** | 诺维科夫自洽原则（固定环）与逆熵；「尝试阻止反而造成」 | `fixed_loop` 模型下的 **「无效企图」检查**（见 §6.4 条件 C4） |
| **《你的名字》/《Re:从零》** | 跨时间交换身体 / 死亡回归（= 存档点读档）；**代价是记忆与痛感** | `carry` 的「代价」必填；`anchor` 的「已发生」不可删 |
| **规则来源（散文/论文）** | 三种（实为四种）时间模型**必须在开篇选一种且中途不换**：`fixed loop`（过去不可改，你的到访一直是历史的一部分）/ `branching`（改开新线，原线仍在）/ `overwrite`（改替换后续，旧现在消失）/ `plastic causality`（可改但时间线抵抗，兜回同一结果）；**「record」**（哪次跳转恢复哪些事实、哪些故意保留）与 **「carry」**（什么跨过去）是必须回答的两个问题；**「把时钟拨回去不等于恢复世界」**（状态分散存放，必须显式恢复）；**loop 需要计数器**（ink 的 `label` 就是「这段被看过几次」的整数；第二次读必须读起来不一样）；**AI narrator 只有在拿到「历次 pass 的记录」而不是滚动 transcript 时才能跑 loop** | **`TimeModel.kind` 四选一 + 校验不变性**；**`TimeLayer.record` / `carry`**；**`pass_count` 计数器** |

### 1.4 社区关于 AI 腔 / 抒情文风 / 叙事结构的研究

| 来源 | 调研发现（有数字） | 可借鉴点 | 落到 |
| --- | --- | --- | --- |
| **StoryScope**（马里兰大学 + Google DeepMind，2026-04，10272 提示 × 6 作者 = 61608 篇） | **仅用叙事特征**（不看用词/句式/标点）就能 **93.2%** 准确率区分人/AI；五维差异：① **主题明示** 77% vs 52%，对话里出现哲学讨论 59% vs 34%，引用作品靠「模糊暗指」72% vs 人类更常点名；② **单线程**：79% AI 故事无支线（人类 57%），主角驱动结局 69% vs 46%，AI 必须给每个角色交代（顿悟/接受 47% vs 27%）；③ **身体描写过度承担情绪**：81% vs 38%，嗅觉意象 82% vs 57%，**AI 直接用情绪标签仅 8%（人类 29%）**；④ **打破第四面墙** 7% vs 28%；⑤ **道德单一**：人类 59% 有道德矛盾主角，AI 38%；⑥ 换提示词**改不了叙事层差异** | **叙事层检测必须有**（本仓完全没有）：`theme_statement`（主题明示）/ `subplot_count`（支线数）/ `nonlinearity`（非线性）/ `protagonist_driven_ending` / `body_emotion_ratio`（身体代情绪占比）/ `moral_ambiguity` / `fourth_wall` | U-D 的 **叙事层判据**（新增，非规则库） |
| **写景散文实证**（社科院 / 广西民族大学，DeepSeek 60 篇 vs 人类 60 篇） | ① **比喻密度** AI 7.089/千字 > 人类 5.178/千字（**密度高但更空洞**）；② **比喻类型**：明喻为主，**隐喻 14.12% vs 19.48%、借喻 2.10% vs 4.47%**；③ **比喻词**前五占 **82.4%**（如/如同/宛如），「宛然/恍如」0 次；④ **音节节奏**：双音节 33.09%（偏「2+2+2」平稳），三/五音节以上成语不足，ABB 重叠构式少；⑤ 词汇：对数型例比 0.849 < 0.869，熵 10.448 < 10.596，**单现词 0.0496 < 0.0663** | **「偏抒情」可工程化到 5 个可测量**：比喻**密度 + 类型配比**、**比喻词多样性**、**音步交替**、**低频/单现词**、**意象的具体性** | U-D 的「抒情判据」 |
| **文学编辑对 AI 稿的判断** | 「语言空洞扁平、**没有颗粒感、没有粗粝感**」「意象是**无缝拼接**（例：『WiFi 信号结出瓷质的霜』）——缺乏基于生活经验的情感逻辑纽带」「小毛病没有，但**逻辑链条断裂**」；高频意象词：「褶皱、量子、钟摆、纬度、半个月光、一亩沉默」 | **「意象缝合」是一个可测的坏征**（两个意象共现但没有同一场景里的锚点）；**意象白名单/黑名单不可硬编码**（会随着流行过时）→ 用参考语料对账（本仓已有 `reference_texts` 冲突裁决机制） | U-D |
| **AI 编辑实操（三轮回改）** | 「去 AI 味的关键**不是换词**，是打断 AI 的**结构习惯**——对**对称性与『总-分-总』的执念**」；建议逐条清单：删除「值得注意的是 / 不难看出」、少用「首先其次总之 / 然而因此综上」、破折号 >3 削到 ≤3、**统一并列清单改回叙述** | 现有 catalog 35 条已覆盖大半；**缺的是「对称性」**（本仓有 `p_para_cv` 段长 CV，但没有**句内对称/对仗**之外的「三连并列清单」与「总-分-总」） | U-D（补「对称度」判据） |

**本仓现状取证（U-D 的问题陈述）**：

| 事实 | 证据 |
| --- | --- |
| **现有提示词明确禁止「抒情」**（与用户新诉求「偏抒情」直接冲突） | `generation/prompts.py:1635`：「禁止段尾升华：不要在段落结尾习惯性地总结、拔高、**抒情**」；`:955`「不写总结式**抒情**」；`:1547`「不要用总结句、**抒情**句或『从此……』式收尾」 |
| catalog 把「段尾升华」定为 **high 严重度**（强制重写） | `ai_flavor_catalog.py` 的 `p_uplift`（段尾升华，`uplift_ratio ≥ 0.20`） |
| 比喻过密阈值 `p_simile` = 3.0/千字 | catalog `p_simile` → **只测密度，不测类型**（隐喻/借喻/明喻配比完全没有） |
| 词汇层 / 音节层 / 对称层：**零检测** | 全仓无「单现词」「音步」「对仗」类指标 |
| **叙事层：零检测** | `ai_flavor_catalog`（35 条）、`deslop_guard`、`ai_detection/`（11 维）**全部是句/段/节奏级信号**，没有一条测「主题明示 / 支线 / 非线性 / 道德矛盾」 |
| 11 维隐性检测里最接近叙事的是 `outline_vagueness`（大纲空泛）与 `promise_gap`（悬念失配） | `ai_detection/engine.py:11-23` `DIMENSIONS` —— 都是**大纲字段级**，不是**正文叙事结构级** |
| 参考语料对账机制已存在（可直接复用来做「参考作者也这么抒情 ⇒ 不判错」） | `ai_flavor_catalog.py` 的 `conflict` 裁决（参考侧密度 ≥ 生成侧 ×0.8 且命中 ≥2） |

### 1.5 本仓现状 —— E 的核心缺口

| 事实 | 证据 |
| --- | --- |
| `story_plan.Plan` **没有任何时间结构** | `generation/story_plan.py:27-134`：`Overview` / `Volume` / `Event(chapter,time,cause,event,tension)` / `Character` / `Relationship` / `Thread` / `Plan`。**无 layer / 无 loop / 无 收束标记 / 无 因果边** |
| `Event.time` 是**自由文本**（`Line`），不是结构化时间 | `story_plan.py:43` |
| 已有**信息不对称**基础设施（叙述性诡计的地基） | `ThreadEcho`（`story_plan.py:90-96`）：`reader_knows` / `character_knows` / `interpretation_shift` / `cost` |
| 已有 `Thread`（plant → echo → resolve + evidence） | `story_plan.py:99-108` |
| 生成链是**多角色串行 pipeline**（8 个阶段） | `agents/story_plan_pipeline.py:960-1110` `run()`：`architecture` → `characters` → `relationships` → `threads` → 3 个 reviewer → `integrated` → 分章展开 → blueprint review → chapter consistency → fact registry |
| 已有提案态（两段式第一段）与门禁 | `outline_proposal.py`（339 行）；`outline_qa/`（`gate.py` / `audit.py` / `dedup.py` / `repair.py` / `timeline.py` / `structure_gate.py` …） |
| 文游世界状态有 **六类对象**（可作时间题材的「状态」底座） | `play_world.py:34` `OBJECT_KINDS = ("scene","character","relationship","resource","rule","item")` |
| 规模上限已有先例（不是「不限制」） | `play_world.py:37,40,43,49,90,92`：`LEDGER_LIMIT=50` / `MAX_OBJECTS_IN_PROMPT=40` / `MAX_CHANGES_PER_TURN=8` / `QTY_MAX=9999` / `PLACES_MOVES_LIMIT=20` / `MAX_PLACE_NODES=24` |

---

## 2. U-A：Agent 对话 · 真实执行可观测

### 2.1 问题陈述

用户原话要求「实时展示模型当前真实执行的动作与阶段，确保信息来自真实执行事件而非静态占位」。

现状是**四类「假/半假」**：

1. **假占位**：`assistant.py:2662-2665` 写死 `{"name":"工具检索","meta":"进行中","detail":"模型正在选择只读工具"}`，它不是事件，是文案。
2. **真数据被丢**：工具执行的 `step / seq / status / latency_ms / cached` 都在 `tool_trace` 里（`assistant.py:1310-1319`、`:1488`），SSE `steps` 事件（`:1512-1518`）**只发 3 个字段**，**耗时与缓存标记在前端彻底看不见**。
3. **阶段信息最后才到**：`thinking`（推理字数 / 首正文前耗时）只在 `done` 里给（`:3053`），流式期间界面不显示「模型在推理」；前端甚至只在**流式结束后**才渲染（`AssistantWorkspace.vue:5049-5054`）。
4. **没有阶段模型**：SSE 只有 `steps` / `meta` / `delta` / `done` / `error`，**没有 `phase`**。前端只能靠「有 steps 说明在读」「有 delta 说明在写」猜状态。
5. **文游页也是静态**：`TheatreView.vue:472-475` 的 01→04 流程条是写死的四段文字，与真实执行无关。

### 2.2 目标

| # | 目标 | 可度量判据 |
| --- | --- | --- |
| GA1 | **界面上的每一个「正在做什么」都可追溯到一条真实事件** | 前端不再存在硬编码的「进行中 / 模型正在选择只读工具」文案；所有活动行由 `exec_event` 驱动 |
| GA2 | 展示**阶段 + 动作 + 耗时 + 结果**四要素 | 每个工具事件带 `step` / `name` / `status` / `latency_ms` / `cached` / `at_ms` |
| GA3 | 阶段切换**节律化**（不是同一个转圈） | `phase ∈ {queued, retrieving, thinking, tool, writing, finalizing, done, error}` 各自有可区分的视觉 |
| GA4 | 信息层级**三层收敛**：一行摘要 → 步骤列表 → 单步详情 | 默认只占一行；点击展开步骤；再点开单步（Pretty/JSON 双视角） |

### 2.3 事件协议（**这是本节的核心设计**）

新增 `exec_event`，与既有 `steps` **并存**（兼容旧前端，不破坏 `tests/` 现有断言）。契约：

```jsonc
// SSE: {"type":"exec_event", "seq": 1, "phase":"tool", "tool":{...}, "at_ms": 1234}
{
  "type": "exec_event",
  "seq": 7,                  // 单调递增，前端按它去重/排序
  "phase": "tool",           // queued|retrieving|thinking|tool|writing|finalizing|done|error
  "status": "started",       // started|ok|failed|denied|cached|skipped
  "at_ms": 1234,             // 相对本轮开始（不是绝对时间戳，前端不依赖时钟同步）
  "tool": {                  // phase=tool 时存在
    "step": 2, "seq": 5, "name": "read_outline",
    "status": "ok", "latency_ms": 312, "cached": false,
    "args_preview": "chapter_range=1-3"
  },
  "thinking": {"chars": 1024, "elapsed_ms": 2100},   // phase=thinking 时的心跳
  "message": ""              // phase=error / denied 时的人话
}
```

**字段来源（全部是真实值，不许新造）**：

| 字段 | 真实来源 |
| --- | --- |
| `tool.step` / `seq` / `name` / `status` / `cached` | `assistant.py:1310-1319` 的 `entry` |
| `tool.latency_ms` | `assistant.py:1421-1423`（实测 `perf_counter`）/ `:1445`（另一路径） |
| `tool.args_preview` | `entry["arguments"]`（已 `clip_with_mark(300)`，`:1314`） |
| `thinking.chars` | `provider.last_stream_stats["reasoning_chars"]`（`:2217`） |
| `thinking.elapsed_ms` | `_thinking_meta` 里的 `duration_ms`；**流式期间改用「当前已用时」**（从 `first_reasoning_ms` 起算的心跳） |
| `phase` | 由后端状态机给出（见下） |

**后端阶段状态机（`routers/assistant.py` 内新增 `_ExecPhase`）**：

```
queued ──► retrieving ──► thinking ──► tool ──► writing ──► finalizing ──► done
                          ▲                       │
                          └───────────────────────┘（工具轮结束回到 thinking）
                                                    └──► error
```

- `retrieving`：`_build_chat_context` + `attachment_tools` + `web_search` 进行中；
- `thinking`：**模型请求已发出、首个 delta 还没到**（这是现在**最长的空白**，也是用户最想看的）；
- `tool`：单个工具的 `started → ok/failed/denied/cached`；
- `writing`：`delta` 开始；
- `finalizing`：正文写完、正在收卡/落库/抽记忆；
- `done` / `error`。

**节流与顺序（硬约束）**：

| 规则 | 值 |
| --- | --- |
| `seq` 严格递增、不复用 | 后端单点自增 |
| `phase` 变化**必发** | 不受节流 |
| 同一 phase 内 `tool` 事件**每个工具一次** | 不合并（有 `step` 可排序） |
| `thinking` 心跳 | **每 500ms 一条**，上限 20 条（超时不发，避免长等待把流灌满） |
| `tool` 事件合并阈值 | 同一步内并发工具：**逐个发**（`step` 同、`seq` 不同），不合并 |
| 总事件数上限 | 每轮 ≤ 200 条（超限只发 `phase` 与 `sep` 汇总） |
| 幂等 | 同 `seq` 重复到达，前端丢弃 |

**前端呈现（三层）**：

| 层 | 呈现 | 数据 |
| --- | --- | --- |
| L1 一行活动条 | `读资料 2 项 · 思考 2.1s · 写正文` + 状态点（复用 `live-dot` 语义，扩展 phase 色） | `phase` + 计数 |
| L2 步骤列表（折叠） | 每步：`图标 / 名称 / 耗时徽标 / 状态徽标 / 参数摘要`；失败项**留在原位**（不消失） | `exec_event.tool` |
| L3 单步详情 | 参数 Pretty / JSON 切换；`cached` 显示「命中缓存」；`latency_ms` 显示毫秒；失败显示 `message` | `tool.args_preview` + `tool_trace` |

**视觉节律借鉴 Claude Code 的 Spinner 状态机**：

| phase | 动效 | 参考（Claude Code Spinner 模式） |
| --- | --- | --- |
| `queued` / `retrieving` | 快闪（短周期） | `requesting` 50ms/帧 shimmer |
| `thinking` | 慢闪（长周期） | `thinking` 200ms/帧 |
| `tool` | 旋转 + 进度 | `tool-use` 旋转 |
| `writing` | 光标闪烁（已有 `stream-blink 1s`，`AssistantWorkspace.vue:5867`） | `responding` |
| `done` | 收成一行「耗时 x.y s · 工具 N 次」 | 借鉴 `TurnDuration` |

**「失败与重试回显」**（现在没有）：工具 `denied` / `failed` **必须留在时间线上**，并显示可读原因（`_tool_status_label` 已有映射）；`denied` 单独一种色（不是红，因为「本轮只讨论」是正常拒绝）。

**「接管 / 中断」**（借鉴 Manus 的 Take Over）：`needs_human` 作为一等状态——当模型需要作者决定（pending_action 卡 / 追问）时，活动条切到 `phase="needs_human"` 并**停止**「正在工作」动效，避免看起来像还在跑。

### 2.4 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | UA1 | 后端 `exec_event` 协议 + `_ExecPhase` 状态机；`phase` 变化必发；`thinking` 500ms 心跳（上限 20） | `routers/assistant.py`（`chat/stream`，约 `:2569-3090`） |
| **P0** | UA2 | 工具事件补 `step` / `seq` / `status` / `latency_ms` / `cached` / `at_ms`（数据已在 `entry`，`assistant.py:1310-1319`） | `assistant.py:1512-1518` |
| **P0** | UA3 | **删除静态占位** `:2662-2665`（「模型正在选择只读工具」）以及前端 `:2689-2694` 的 `meta === "进行中"` 字符串匹配（改成 `phase` 判断） | `assistant.py:2662-2665`、`AssistantWorkspace.vue:2689-2694` |
| **P0** | UA4 | 前端 L1 活动条（phase 驱动、可区分节律） | `AssistantWorkspace.vue`（新增组件 `ExecActivity.vue`） |
| **P0** | UA5 | 前端 L2 步骤列表：耗时徽标 / 状态徽标 / 失败留位 / `cached` | 同上 |
| **P0** | UA6 | 双向测试：`exec_event` 顺序与幂等（乱序 / 重复 seq）；**没有静态占位字符串**（源码级断言）；`latency_ms` 在流式期间可见；`tool denied` 不显示为红/不消失 | 新 `tests/test_assistant_exec_events.py` |
| **P1** | UA7 | L3 单步详情 + Pretty / JSON 双视角（借鉴 LangGraph Studio） | `AssistantWorkspace.vue` |
| **P1** | UA8 | `needs_human` 一等状态 | 同上 |
| **P1** | UA9 | 文游页静态流程条 `engine-protocol`（`TheatreView.vue:472-475`）改为读真实事件（复用同一 `exec_event` 语义；`play` 端新增 `turn.progress`） | `TheatreView.vue`、`routers/play.py` |
| **P1** | UA10 | 单轮耗时汇总行（借鉴 `TurnDuration`）：`耗时 3.2s · 工具 2 次 · 思考 1.1s` | `AssistantWorkspace.vue` |
| **P2** | UA11 | 前端可「只展开失败项」一键过滤 | 同上 |
| **P2** | UA12 | 跨轮轨迹对照（同一项目最近 5 轮的步骤树对比） | 同上 |

### 2.5 验收标准

| # | 判据 |
| --- | --- |
| VA1 | 源码级断言：`assistant.py` 中**不再存在**「模型正在选择只读工具 / 进行中」字面量；`AssistantWorkspace.vue` 中不再出现 `=== "进行中"` 字符串比较 |
| VA2 | 一轮真实工具调用：SSE 收到 ≥1 条 `exec_event{phase:"tool"}` 且带 `latency_ms`（整数）与 `cached`（布尔） |
| VA3 | `phase` 序列合法（从 `queued` 开始，`done` 或 `error` 结束，中间不跳跃如 `queued→writing`） |
| VA4 | `thinking` 心跳：构造 6 秒无 delta 的假 provider → 收到 ≤12 条心跳、间隔 ≈500ms、每条带 `elapsed_ms` |
| VA5 | `seq` 单调且不回退；重复 `seq` 前端去重后长度不变 |
| VA6 | 工具 `denied` 事件在界面**保留**且不呈现 danger 色 |
| VA7 | 每轮 `exec_event` 总数 ≤200（构造 300 工具调用的假场景断言） |
| VA8 | 6374 口径全量门禁绿（最后统一跑） |

### 2.6 明确不做

- 不做「后端执行日志页」（不新增 `/api/runs` 类端点；只做对话内可观测）。
- 不把模型**推理内容全文**透传前端（`_thinking_meta` 已明确「推理内容本身由 provider 剥离，只报客观数字」，`:2213-2221`）——只报字数与耗时。
- 不做跨项目执行监控看板。
- 不改 `tool_trace` 存储形态。
- 不引入 WebSocket（继续 SSE + POST 流式）。

---

## 3. U-B：前端视觉 / 动效 / 反馈

### 3.1 问题陈述（取证）

| 事实 | 证据 |
| --- | --- |
| **前端零图片资源**：`frontend/src/assets` 目录**不存在**；`frontend/public/` 只有 `favicon.svg` | 实测 `ls frontend/src/assets` → 不存在 |
| 设计 token 体系**健全**（三主题 + 排版三栈 + 语义色） | `frontend/src/style/tokens.css`（238 行）：`editorial`（纸白/墨/松绿），另附 `brutalist` / `soft`；`--font-sans` / `--font-display`（宋体） / `--font-mono` |
| 动效 token **只有一个** | `tokens.css:88` 只有 `--ease-out-quart`；无 `--dur-*` |
| 全站 keyframes **只有 2 个** | `base.css:531`（`skeleton-pulse`）、`:542`（`spin`） |
| 文游页有 3 个（含 `prefers-reduced-motion` 兜底，做法正确） | `TheatreView.vue:973-976`：`enter` / `spin` / `pulse` + `@media (prefers-reduced-motion:reduce)` |
| 状态反馈**在别处有**但未统一 | `AssistantWorkspace.vue:5867` `stream-blink`；`TheatreView.vue:844` `live-dot` 四态（`ready/running/sealed/idle`） |

**结论**：不是「缺视觉体系」，是**缺「有物可看」的图像层 + 缺动效的语义分级（时长/缓动 token）+ 缺即时反馈（点击/成功/失败/空态）**。

### 3.2 目标

| # | 目标 | 判据 |
| --- | --- | --- |
| GB1 | 有**可用的图像层**（不引入第三方插画，用**确定性生成**的 SVG/CSS 图形） | 至少 3 类：文游场景底图 / 角色印记（seal）/ 收集物（CG 卡面）——全部由**代码生成**（SVG），零外部素材依赖 |
| GB2 | 动效**分级**（不再是「一个 ease 全局用」） | 新增 `--dur-1..4` 与 `--ease-standard/out/in`；所有新动效引用 token |
| GB3 | 有**四类即时反馈**：悬停 / 按下 / 成功 / 失败 | 每类都有可感知的视觉变化 + 可测（类名/属性） |
| GB4 | **无障碍与性能**：动效可被 `prefers-reduced-motion` 关闭；无布局抖动 | 新动效全部包在 media query 内；描边/变换类为主（不触发重排） |

### 3.3 方案

**（1）图像层：用「确定性 SVG 生成器」替代「素材库」**

```ts
// frontend/src/utils/proceduralArt.ts（新增）
export function sceneBackdrop(seed: string, mode: string): string
//   ← 种子确定性（同 seed 同图），返回内联 SVG（<linearGradient> + 噪声滤镜 + 剪影）
export function characterSeal(name: string): string
//   ← 由姓名哈希取色相/字形，生成「篆印」风格印记（替换现在的 name[0] 纯文字）
export function itemGlyph(kind: string, seed: string): string
//   ← 道具图标（几何化）
```

**为什么不用外部插画**：① 仓库无 `assets/`，加二进制素材会显著增大仓库；② 用户要「图片」但没说「插画」；**确定性生成**能做到「同 seed 同图」，可测试（断言两次调用输出相同）。若后续要真插画，只改 `proceduralArt` 一个文件。

**（2）动效 token 与语义分级**

| 名称 | 值 | 用于 |
| --- | --- | --- |
| `--dur-1` | 90ms | 悬停/按下 |
| `--dur-2` | 180ms | 展开/折叠 |
| `--dur-3` | 320ms | 进入/过场 |
| `--dur-4` | 700ms | 强调/结果揭示 |
| `--ease-standard` | `cubic-bezier(.2,.7,.2,1)` | 通用 |
| `--ease-out` | `cubic-bezier(.25,1,.5,1)` | 出现 |
| `--ease-in` | `cubic-bezier(.5,0,.75,0)` | 消失 |

**（3）四类反馈**

| 反馈 | 形态 | 命中判据 |
| --- | --- | --- |
| 悬停 | 描边提亮 + 1px 上浮（`transform: translateY(-1px)`，不改布局） | 类名 `.is-hover` 或 `:hover` 下 computed 变化 |
| 按下 | `scale(.985)` + 内阴影 | 同上 |
| 成功 | 绿色点 pulse 一次（`--dur-4`）+ 文案 `已写入` | 有 aria-live 播报 |
| 失败 | 抖动一次（`--dur-3`）+ 行为保留 + 可读原因 | 同上 |

### 3.4 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | UB1 | 动效 token（时长/缓动）落 `tokens.css`；覆写 `prefers-reduced-motion` 全局兜底 | `frontend/src/style/tokens.css`、`base.css` |
| **P0** | UB2 | `proceduralArt.ts`：`sceneBackdrop` / `characterSeal` / `itemGlyph`（纯确定性，可单测） | 新文件 `frontend/src/utils/proceduralArt.ts` |
| **P0** | UB3 | 空态/失败态统一组件（`StateView.vue`）：`loading`/`empty`/`error` 三态 + 插图（用 UB2 的生成器） | 新 `frontend/src/components/StateView.vue` |
| **P0** | UB4 | 无障碍：新动效全在 `prefers-reduced-motion` 内；`aria-live` 用于成功/失败播报 | 同上 |
| **P1** | UB5 | 文游场景底图接入（`sceneBackdrop` 按 mode + place 生成） | `TheatreView.vue` |
| **P1** | UB6 | 角色印记（`characterSeal`）替换 `c.mini-seal` 的纯文字 | 同上 |
| **P1** | UB7 | 收集物卡面（CG/碎片） | 同上（U-C 承接） |
| **P2** | UB8 | 页面级过场（切页淡入 + stagger 入场） | `base.css` |
| **P2** | UB9 | 主题第三套 `warm`（纸感偏暖）——若用户要拍板再说 | `tokens.css` |

### 3.5 验收标准

| # | 判据 |
| --- | --- |
| VB1 | `sceneBackdrop('同一seed','adventure')` 两次调用返回**逐字节相同**字符串（确定性测试） |
| VB2 | 每个生成 SVG 都有 `role="img"` + `aria-label` 或 `aria-hidden="true"` |
| VB3 | 在 `prefers-reduced-motion: reduce` 下，全部 `animation` 计算值为 `none`（可测：`getComputedStyle`） |
| VB4 | 新动效 token 被至少 3 处引用（静态断言） |
| VB5 | 空态组件三态可切换（vitest） |
| VB6 | 6374 口径全量门禁绿 |

### 3.6 明确不做

- 不引入第三方 UI 库 / 图标库（保持现有 lucide 与自绘）。
- 不引入图片二进制素材（不新增 >100KB 的文件）。
- 不做全站深/浅色切换的新开关（三套主题已经存在）。
- 不做位移动画（避免布局抖动）——只用 `transform` / `opacity`。

---

## 4. U-C：文游界面

### 4.1 问题陈述

用户原话：「升级文游界面，使视觉完成度和交互逻辑接近市面同类产品」。

**后端已有（不能重做）**：世界状态六类对象（`play_world.py:34`）、物品栏含数量（`:43`、`:440`）、数值与检定 + 成长（`rulesets/tabletop.py` 380 行、`theatre.py:200`）、**地图**（`play_world.py:90-126`、`theatre.py:94/187/548`）、分支树 + 存档点（`routers/play.py`：`/checkpoints`、`/seal`、`/bind`）、分区首页（`PlayHub.vue` 206 行）。

**前端缺的（用户吐槽的）**：

| 缺口 | 证据 |
| --- | --- |
| 有数值系统，**前端没有数值面板** | `play_world.py` 有 `ObjectEntry.qty/unit`，但 `TheatreView.vue:463-469` 只有 4 张纯文字状态卡 |
| 有地图数据，**前端没有地图视图** | `Places` 有 `nodes` / `adjacency` / `MoveLog`；`TheatreView.vue` 无任何地图渲染 |
| 检定有结果，**前端只显示数字** | `TheatreView.vue` 的 check-result 显示 `roll / difficulty / success`（纯文本）——无掷骰动效、无风险预告 |
| 有分支树与存档点，**前端无树形视图** | core3 已交付 `PlayHub`/`play_session`，但树形语义未在 `TheatreView` 铺开 |
| **固定流程条** | `TheatreView.vue:472-475` 的 `engine-protocol` 01-04 是静态文案（与 U-A 同病） |
| 选项无风险标签 | `adventure` 的三选一（`AdventureResult.choices`）纯文本；NovelAI 的「风险标签是预告层」经验未落 |
| 无会话级难度档 | `_tabletop_check` 无难度旋钮的 UI（只有规则卡） |
| 无结局图鉴 / 收集物 | 橙光/易次元的「CG 鉴赏 / 碎片收集」在体验上是强留存点 |
| 无「动作前缀」 | 输入区只有自由文本 |

### 4.2 目标

| # | 目标 | 判据 |
| --- | --- | --- |
| GC1 | 界面能**看见**后端已有的四样东西：数值 / 物品 / 地图 / 检定 | 各有一个可视化块，数据全部来自 `/play` / `/theatre` 现成返回 |
| GC2 | 选项**带风险预告**（不改变规则、只预告） | `adventure` 每选项带 `risk: low|mid|high`（由引擎给或前端按规则派生） |
| GC3 | 有「过场/结算」反馈 | 检定结算有揭示动效（`--dur-4`） |
| GC4 | 有留存型收集物 | 结局 / 关键抉择截图（存档点）进「图鉴」 |

### 4.3 方案（与后端接口对齐，不新增表）

| 块 | 数据源（已存在） | 呈现 |
| --- | --- | --- |
| **数值面板** | `world_state.objects.character`（`play_world` 已有 `attrs` 类字段）+ `rulesets/tabletop.load_actor_state` | 横/竖两版（借鉴易次元尺寸比例 340×480 / 670×450）；属性条；**未解锁灰、解锁彩色** |
| **物品栏** | `world_state.objects.item/resource`（`qty`/`unit`/`owner`） | 网格 + 数量徽标 + 持有者；数量变化时用 `--dur-4` 高亮一次 |
| **地图** | `Places{nodes, adjacency, current}`（`play_world.py:90-126`） | 节点图（SVG 力导向或手工坐标 + 邻接线）；当前地点高亮；`MoveLog` 作为轨迹虚线；**不可达节点灰显** |
| **检定结算** | `turn.check{roll, difficulty, success}` | 掷骰揭晓：`roll` 滚动 → 停在值 → 与 `difficulty` 对比 → `success` 变色；**数字仍保留**（不隐藏数值） |
| **风险预告** | 选项 + 属性（`resolve_check` 可预算） | 选项右端 `低/中/高` 标签；点击前可展开「为什么是这个风险」（命中的属性/规则卡） |
| **难度档** | 会话级（`play_session.payload`） | 四档：默认/轻度/有挑战/高难（借鉴 NovelAI）；**只影响 DC 与代价幅度，不改设定**（可测：同输入不同档 ⇒ DC 变，角色卡不变） |
| **分支树** | `_tree_stats`（`routers/play.py:139`）+ `summary()` 的 `parent_id/root/number` | 树形 + 当前节点高亮 + 存档点标记（★）+ 一键「从存档点继续」 |
| **结局/收集** | 存档点 + `end` 回合 | 图鉴（卡面由 `proceduralArt.itemGlyph` 生成） |
| **动作前缀** | `Action{action, speech, leave}` | 输入区三态：`行动 / 说 / 旁白`（P1，借鉴 AI Dungeon 的 Do/Say/Story） |

### 4.4 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | UC1 | 数值面板（属性条 + 解锁态） | 新 `frontend/src/components/play/StatPanel.vue`；数据 `play_world` |
| **P0** | UC2 | 物品栏网格（数量徽标 + 持有者） | 新 `.../ItemGrid.vue` |
| **P0** | UC3 | 地图视图（节点 + 邻接 + 当前 + 可达性） | 新 `.../PlaceMap.vue`；`play_world.Places` |
| **P0** | UC4 | 检定结算动效（数值可见、非隐藏） | `TheatreView.vue` 的 check-result 段 |
| **P0** | UC5 | **删除静态流程条**（`engine-protocol` 01-04）改为真实进度（与 UA9 同源） | `TheatreView.vue:472-475` |
| **P0** | UC6 | 双向测试：地图不可达节点不可点（组件断言）；数值面板在 `qty=0` 时显示「已用尽」；检定动画结束后 DOM 仍含数字 | vitest |
| **P1** | UC7 | 选项风险标签 + 展开说明 | `TheatreView.vue`；`rulesets/tabletop.py`（暴露 `preview_check`） |
| **P1** | UC8 | 会话级难度档（四档，落 `play_session.payload`） | `routers/play.py`、`rulesets/tabletop.py` |
| **P1** | UC9 | 分支树视图 + 存档点 ★ + 从存档点继续 | `TheatreView.vue`、`PlayHub.vue` |
| **P1** | UC10 | 结局图鉴 / 收集物 | 同上 + `proceduralArt` |
| **P2** | UC11 | 动作前缀（行动/说/旁白） | `TheatreView.vue` 输入区 |
| **P2** | UC12 | 「重抽 / 另演一版」提到一级按钮位 | `TheatreView.vue` 回合操作条 |

### 4.5 验收标准

| # | 判据 |
| --- | --- |
| VC1 | 数值面板能渲染出 ≥2 属性条且值来自 `/play` 返回（非前端算） |
| VC2 | 地图视图渲染 `nodes` 全量、可达性正确（不进 `adjacency` 的节点灰显且不可点） |
| VC3 | 检定结算动效结束后，DOM 仍含 `roll` / `difficulty` 的数字（不允许「只做动画删数字」） |
| VC4 | 难度档切换**不改变**角色卡与场景文本（只变 DC/代价）——查库断言 |
| VC5 | `TheatreView.vue` 不再含写死的 `01 读取卡片 → …04 记账与续接` 四段字面量 |
| VC6 | 分支树 ≥3 层可渲染；从存档点继续会新建分支且不继承存档点之后的变更 |
| VC7 | 6374 口径全量门禁绿 |

### 4.6 明确不做

- 不新增后端表 / 不新增 `play_world` 之外的状态机。
- 不改 `PlayHub.vue` 的分区语义（四款游戏 + 一局一档）。
- 不做联机 / 多人。
- 不做真·立绘（不上传图片素材）。
- 不重写 `theatre.py`（874 行）与 `play_world.py`（1191 行）的既有算法——只在前端加可视化与少量只读暴露（如 `preview_check`）。

---

## 5. U-D：后端文风 + 剧情结构

### 5.1 问题陈述

用户原话：「调整 AI 腔调和剧情结构设计，让生成文章更有人味、偏抒情、减少机械感；各模块需互相支撑形成互补，而非孤立堆叠」。

现状三处矛盾/缺口：

1. **矛盾**：现有提示词**禁止抒情**（`prompts.py:1635 / :955 / :1547`），catalog 把「段尾升华」定为 high（`p_uplift`）。用户现在要「偏抒情」——**必须把「抒情」与「AI 式升华」分开**，否则两者打架。
2. **缺口（风格层）**：35 条规则全是**表层风格**（字面/正则/密度）。调研显示「偏抒情」还需测：**比喻类型配比**（隐喻/借喻 vs 明喻）、**比喻词多样性**、**音步**、**低频/单现词**、**对称度**。
3. **缺口（叙事层）**：StoryScope 证明**仅叙事特征就能 93.2% 分辨人/AI**，而本仓叙事层**零检测**（`ai_detection` 11 维全是句/段/节奏 + 大纲字段级）。

### 5.2 目标

| # | 目标 | 判据 |
| --- | --- | --- |
| GD1 | **抒情合法化**（与「升华」解耦） | 提示词不再一刀切禁抒情；新增「抒情承载」判据：**意象/感官/留白式收束** 判合规，**判断/总结/主题明示式收束** 判违规 |
| GD2 | 风格层补 4 个新判据 | 比喻类型配比 / 比喻词多样性 / 音步交替 / 低频词比 |
| GD3 | 叙事层建 6 个新指标 | 主题明示率 / 支线数 / 非线性度 / 身体代情绪比 / 道德矛盾 / 第四面墙 |
| GD4 | **模块互补**：至少 3 条联动链落地 | 见 §5.4 |

### 5.3 方案

**（1）抒情 vs 升华：用「承载方式」判定（不是用「有没有」判定）**

| 类别 | 特征 | 判定 | 例 |
| --- | --- | --- | --- |
| **判断式总结**（AI 腔，禁） | 作者出面下判断 / 「这意味着」「这正是」「说到底」 | `p_uplift` 继续 high | 「这才是真正的代价。」 |
| **主题明示**（AI 腔，禁） | 「这个故事告诉我们」/ 对话里讲主题 | 新 `n_theme_statement` | 「他终于明白，信任才是最重要的。」 |
| **意象式抒情**（用户要的，鼓励） | 意象/感官/动作/物件收尾，**不做判断** | 新 `p_lyric_close`（正向指标，**不触发重写**） | 「雨水顺着瓦到檐角，一滴一滴敲在门前的铁皮上。」 |
| **留白**（鼓励） | 对话中断 / 未回答 / 单句成段 | 新 `p_blank_space`（正向） | 「他没说。」 |

**关键工程**：`p_uplift` 的判据要拆开——目前它只测「段尾是否命中拔高模板」（`_UPLIFT_TAIL` 正则）。改为：
- `p_uplift`（high）：命中**判断/总结模板** → 延续现行
- `p_lyric_close`（info）：段尾为**物件/动作/感官**收束 → 计入正向分，**不触发重写**

**（2）新增 4 个风格层判据**（放 `ai_flavor_catalog.py`，纯函数）

| id | 判据 | 阈值（起点，需以参考语料校准） | 怎么测 |
| --- | --- | --- | --- |
| `p_simile_type` | **明喻占比过高** | 明喻/比喻总数 > 0.75（参考侧不冲突才判） | 已有 `_SIMILE_MARKERS` 扩展：区分「本体+如/像+喻体」（明喻）、「是/成为 X」（隐喻）、「直接用喻体代本体」（借喻） |
| `p_simile_word` | 比喻词高度集中 | 前 2 个比喻词占比 > 0.6 | 统计 `如/像/仿佛/宛如/好似/如同` 分布 |
| `p_syllable_rhythm` | 音步过于均匀 | 连续 ≥5 句全部为「2+2/2+2」型 | 按中文音节切分（纯规则：以字数为近似，标注为**待验证**） |
| `p_low_freq` | 单现词比例过低 | 单现词/总词数 < 0.03（参考侧对比） | 分词后用 Counter |

> **阈值全部标注「起点·需参考语料校准」**——沿用既有 `_CONFLICT_RATIO` 哲学（参考作者自己这么写就不判）。

**（3）新增 6 个叙事层指标**（新模块，不塞进 catalog）

```python
# backend/app/generation/narrative_signals.py（新增，纯函数、零 LLM）
def analyze(text: str, *, outline=None, threads=None) -> dict:
    """返回 6 个叙事层信号。全部是**可回归到文本证据**的计数/比例。"""
```

| 指标 | 定义（可测） | 人/AI 参考差（StoryScope） |
| --- | --- | --- |
| `theme_statement` | 显式主题句出现次数（「这说明/正因如此/他终于明白 + 抽象名词」） | 77% vs 52% |
| `subplot_count` | 在 outline 有支线定义的前提下，正文是否触达支线（触达即计数） | 79% vs 57%（无支线） |
| `nonlinearity` | 正文内时间指示词的前后跳转次数 / 倒叙标记 | 非线性几乎不存在 |
| `body_emotion_ratio` | 「生理反应/环境映射」句 占 情绪传达句 的比例 | 81% vs 38% |
| `moral_ambiguity` | 主角做有代价的可辩选择（需 outline `Choice{good,bad}` 标记） | 59% vs 38% |
| `fourth_wall` | 面向读者的第二人称（极低频，仅作统计） | 28% vs 7% |

**（4）模块互补（用户明确要求「各模块互相支撑，而非孤立堆叠」）**：

当前模块**已各自独立生效**，缺的是**它们之间的数据流**。设计 5 条联动链（directional，不是新增第 6 个模块）：

| 链 | 从 → 到 | 联动内容（必须是可测的数据传递） |
| --- | --- | --- |
| L1 | `ai_flavor_catalog` → `deslop_guard` | 已在 core3 落地（`deslop_guard` 消费 `locate`）。**本轮加**：`narrative_signals` 的 `theme_statement` 也可作为重写目标句（按 span 定位） |
| L2 | `style/narrative` 蒸馏档案 → `prompts` | `_narrative_block` 里加「抒情承载」条目（来自作者参考语料的写作习惯），而不是硬编码禁令 |
| L3 | `narrative_signals` → `quality_json` → `deslop` 的下一轮目标 | 段落级指标落 `quality["narrative_signals"]`；若 `theme_statement` 超阈值，下一轮重写把「删主题明示」作为一条 hint |
| L4 | **`story_plan.threads` → 正文写作** | `writer_snapshot` / `chapter_brief` 已有伏笔边界；本轮把 `narrative_signals.subplot_count` 与 outline 的 `Character.arc_checkpoints` **对账**——「本章应触达的弧光点未被触及」= 情节停滞的可测证据 |
| L5 | **`play_world` 世界状态 → 抒情素材** | 文游角色状态/物品/Hook 可作为正文的「具体物件」来源（抒情需要**具体物件**，而不是空比喻）。落点：`prompts._profile_block` 注入「本场关键物件」。 |

### 5.4 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | UD1 | 抒情/升华解耦：`p_uplift` 不改语义但加 `p_lyric_close` 正向指标；`prompts.py:1635/955/1547` 三处「禁止抒情」改为「禁止**总结式/判断式**抒情」 | `ai_flavor_catalog.py`；`generation/prompts.py:955/1547/1635` |
| **P0** | UD2 | 新增 4 个风格判据（`p_simile_type` / `p_simile_word` / `p_syllable_rhythm` / `p_low_freq`），全部**可被参考语料冲突裁决豁免** | `ai_flavor_catalog.py`（RULES 追加，改规则数 → 需同步口径测试） |
| **P0** | UD3 | 新增 `narrative_signals.py`：6 个信号 + 落 `quality["narrative_signals"]` + 经 `parse_quality` 透传 | 新文件；`repetition.py:parse_quality` |
| **P0** | UD4 | **双向测试**：①判据在合成样例上命中/不命中（正反例）；②组合参考语料时 `conflict` 生效（参考作者也这么写 ⇒ 不判）；③`p_lyric_close` **不触发重写**（断言 `rewrite_reasons` 不含它） | `backend/tests/test_ai_flavor_catalog.py` 等 |
| **P1** | UD5 | L5：把 `play_world` 关键物件注入正文提示词（「具体物件」供抒情） | `prompts._profile_block`；`theatre.py` 的 `writer_snapshot` |
| **P1** | UD6 | L4：`narrative_signals` 与 `arc_checkpoints` 对账，落 `quality` 的「应触达未触达」清单 | `narrative_signals.py`、`engine.py` |
| **P1** | UD7 | L2：`style/narrative` 蒸馏出的「抒情习惯」进 `_narrative_block` | `style/narrative.py`、`prompts._narrative_block` |
| **P2** | UD8 | 16 字以内的「颗粒感」指标（生僻词/方言词/口语词比例）——**仅为统计，不判错** | `narrative_signals.py` |
| **P2** | UD9 | 意象白名单/黑名单机制（可选）——建议不做，见 §5.6 | — |

### 5.5 验收标准

| # | 判据 |
| --- | --- |
| VD1 | 构造「段尾是判断句」样例 → `p_uplift` 命中；构造「段尾是物件/动作句」样例 → `p_lyric_close` 正向、`p_uplift` 不命中 |
| VD2 | 同一段文本在「无参考语料」与「参考语料也这么写」两种输入下，`p_simile_type` 的 `conflict` 分别为 false / true |
| VD3 | `narrative_signals.analyze()` 对构造样本返回 6 个键（数值型），且 `theme_statement` 在明显说教样本上 > 0 |
| VD4 | `parse_quality` 返回含 `narrative_signals` 键（透传） |
| VD5 | 规则总数从 35 变化后，**口径测试**与 catalog 计数断言同步更新（不靠「精确等于 35」的硬编码断言） |
| VD6 | `p_lyric_close` 永不进入 `catalog.enforced`（源码/行为断言） |
| VD7 | 6374 口径全量门禁绿 |

### 5.6 明确不做

- **不做**「抒情专用生成模式」（不做第二套 prompt 体系 / 不做「抒情开关」）。
- **不做**意象黑白名单（会随流行过时，且与参考语料对账机制冲突）。
- 不改 `ai_detection` 11 维的既有阈值。
- 不做「AI 率」单一分数（StoryScope 的结论是叙事层多指标，不做「一个数」）。
- 不做模型评分（LLM-as-judge）当验收依据（用户要代码可判定）。

---

## 6. U-E：大纲引擎 · 时间题材（本轮最需要深度的设计）

### 6.1 问题陈述

用户原话要求：「支持生成复杂但**受明确复杂度/规模上限约束**的大纲，参考知名时间题材游戏与小说，目标是达到**完美时间闭环、诡计性叙事、真正时间嵌套（大循环套小循环）、自洽的时间理论**，并在**结局收束剧情与伏笔**」。

现状（§1.5）：`story_plan.Plan` **没有任何时间结构**——没有层、没有环、没有收束标记、没有因果边；`Event.time` 是自由文本；唯一相关的基础是 `Thread`+`ThreadEcho.reader_knows/character_knows`（信息差）。

### 6.2 目标

| # | 目标 | 判据（可判定） |
| --- | --- | --- |
| GE1 | 大纲能表达**时间层 / 循环嵌套 / 因果边 / 收束 / 诡计点** | 新增 4 个 pydantic 模型 + 1 个 `Plan` 扩展字段（**零 DDL**，`Plan` 存在 `AssistantMessage.payload["plan"]` JSON） |
| GE2 | **规模有硬上限**（不是「不限制」） | 见 §6.4 上限表；超限**拒绝**并返回具体超限项 |
| GE3 | **完美时间闭环**可判定 | 见 §6.5 条件 C1–C4（4 组断言，全 code-verifiable） |
| GE4 | **自洽时间理论**可判定 | 见 §6.5 条件 C5–C8 |
| GE5 | **诡计性叙事**可判定 | 见 §6.5 条件 C9–C11 |
| GE6 | **结局收束**可判定 | 见 §6.5 条件 C12–C14 |

### 6.3 结构模型（v1）

`generation/story_plan.py` 内新增（pydantic 模型，**不影响 DB**）：

```python
# ── 1. 时间理论（四选一，开篇定死，全篇不变）────────────────────
class TimeModel(StrictRequest):
    kind: Literal["fixed_loop", "branching", "overwrite", "plastic"]
    # fixed_loop  = 诺维科夫自洽：过去不可改，你的到访一直是历史的一部分
    # branching   = 改了就开新线，原线仍在
    # overwrite   = 改就替换后续，旧现在消失
    # plastic     = 可改但时间线抵抗，兜回同一结果
    rules: list[TimeRule] = Field(default_factory=list, max_length=8)
    # 每条规则是「可判定的约束」，例：{"id":"r1","kind":"carry","text":"只有记忆跨循环"}
    rewrites: list[RewindKind] = Field(default_factory=list, max_length=4)

class TimeRule(StrictRequest):
    id: str = Field(pattern=r"^r\d{1,3}$")
    kind: Literal["carry", "reset", "anchor", "cost", "reachability"]
    text: Line            # 人话规则

class RewindKind(StrictRequest):
    """回跳手段：每种手段的可达范围与代价都不同（借鉴 SD 的 D-message / Time Leap / FG-C204）。"""
    id: str = Field(pattern=r"^w\d{1,2}$")
    name: Line
    reach: Literal["same_body_only", "same_line_any", "material", "consciousness"]
    cost: Line
    precondition: Line

# ── 2. 循环层（嵌套）────────────────────────────────────────────
class LoopLayer(StrictRequest):
    depth: int = Field(strict=True, ge=0, le=3)     # 上限 3（含最外层）
    span_start: Chapter
    span_end: Chapter
    rounds: int = Field(strict=True, ge=1, le=12)   # 本层循环几轮
    entry: Literal["trigger", "voluntary", "death", "timeout"]
    exit: Literal["resolve", "escape", "collapse"]
    carry: Literal["knowledge", "memory", "item", "none"]  # 跨轮携带
    reset: list[Literal["knowledge", "memory", "item", "relationship", "scene", "world"]] = Field(default_factory=list)
    exclusive: list[str] = Field(default_factory=list, max_length=6)  # 同轮互斥（可兼得需多轮）

# ── 3. 时间节点（事件）──────────────────────────────────────────
class TimeEvent(StrictRequest):
    id: str = Field(pattern=r"^t\d{1,3}$")
    chapter: Chapter
    layer: int = Field(strict=True, ge=0, le=3)
    pass_no: int = Field(strict=True, ge=1, le=12)  # 第几轮（pass 计数器）
    time_label: Line                                 # 故事内时间（取代自由文本 Event.time 的硬约束部分）
    kind: Literal["plant", "echo", "resolve", "loop_enter", "loop_exit", "anchor", "reveal"]
    anchored: bool = False                           # 收束事件（不可改）
    failed_attempt: bool = False                     # C4 判定用：该事件是「注定失败」的尝试（team-lead 拍板补，ARCH §8-U1）
    cause: list[str] = Field(default_factory=list, max_length=4)   # 因果入边（id 引用）
    effect: list[str] = Field(default_factory=list, max_length=4)  # 因果出边

# ── 4. 诡计揭示点（叙述性诡计）─────────────────────────────────
class TrickPoint(StrictRequest):
    id: str = Field(pattern=r"^k\d{1,2}$")
    kind: Literal["narrator_identity", "dual_pov", "time_displacement", "unreliable", "double_loop"]
    plant: Chapter                 # 埋下误导
    reveal: Chapter                # 揭示
    fair_clues: list[Line] = Field(min_length=2, max_length=6)   # 公平线索（≥2）
    reader_believed: Line          # 读者当时以为
    truth: Line                    # 真相
    layer: int = Field(strict=True, ge=0, le=3)   # 诡计在哪一层
```

`Plan` 追加（默认值 ⇒ **老数据不需要迁移**）：

```python
class Plan(Architecture):
    time_model: TimeModel | None = None
    loop_layers: list[LoopLayer] = Field(default_factory=list, max_length=4)
    time_events: list[TimeEvent] = Field(default_factory=list, max_length=120)
    trick_points: list[TrickPoint] = Field(default_factory=list, max_length=5)
    # 既有字段全部不动
```

### 6.4 复杂度 / 规模上限（**硬上限表**）

> 用户说「受明确复杂度/规模上限约束」——上限是**产物**的上限（防图爆炸、防失控），**不是**计算资源的限制（token / 时间 / 联网 / subagent 不做上限，与用户要求一致）。

| 维度 | 上限 | 理由 / 参照 |
| --- | --- | --- |
| 时间模型 | **唯一**（`kind` 四选一，不可中途换） | 三种模型混用是读者最先抓到的逻辑洞（§1.3 规则来源） |
| 循环嵌套层数 | **≤ 3**（0 外层 / 1 中层 / 2 内层；`depth` 从 0 连续） | 「大循环套小循环」= 2 层起；3 层是复杂度悬崖，超过读者无法跟踪 |
| 每层 `rounds` | **≤ 12** | 参考 Re:Zero 的「死亡回归」次数与 Outer Wilds 的 loop 次数；超 12 轮读者疲劳（Majora's Mask 反而是 3 天 × N 次的紧凑结构） |
| 每层 `exclusive` | **≤ 6** | 同轮互斥项（§1.3 梅祖拉假面「送信给邮差 vs 自己送」）；超过 6 项就没有「取舍」只剩「清单」 |
| `TimeEvent` 总数 | **≤ 120** | 与既有 `Architecture.timeline`（`max_length=120`，`story_plan.py:114`）对齐 |
| 每 `TimeEvent` 入/出边 | **≤ 4 / ≤ 4** | 控制图稠密度；避免「全员互指」的假复杂度 |
| `CausalEdge` 隐含总数 | ≤ 480（120×4） | 同上 |
| `TrickPoint` | **≤ 5** | 叙述性诡计过量会让「公平线索」失去可信度 |
| 每 `TrickPoint.fair_clues` | 2–6 | 「公平推理」的最低门槛是 2 条线索 |
| `Thread` | **≤ 60**（既有 `max_length=60`） | 不新增 |
| `Volume` | **≤ 40**（既有） | 不新增 |
| `Characters` | **≤ 60**（既有） | 不新增 |
| `pass_no` | 1–12（与 `rounds` 同界） | 与 loop 计数器对齐 |
| 整份 `Plan` JSON 字符 | **≤ 160,000 字符** | 防止 pipeline 后续阶段上下文爆炸（该值需与现有 `Plan` 的实测体量对账，**标「待校准」**） |
| pipeline 阶段调用 | 不设上限 | 用户明确不限制 token/时间/subagent |

**超限的行为**（必须可测）：`validate_limits(plan) -> list[LimitViolation]`，超限时**不带病落库**——返回可读违规项，由 pipeline 重试/收敛；**绝不静默截断**（截断会让闭环判定在残缺数据上通过）。

### 6.5 可判定验收条件（**这一节就是「完美闭环」的定义**）

> 每条都写成**可执行断言**（纯函数，`outline_qa/time_consistency.py` 或 `story_plan` 的 `validate_time_*`），全部走 `outline_qa.gate` 的既有闸口。

#### A. 完美时间闭环（C1–C4）

| # | 条件 | 判定式 | 违反时 |
| --- | --- | --- | --- |
| **C1 引用完整性** | 所有 `cause`/`effect` 引用的 id 必须存在 | 集合差为空 | `dangling_ref` |
| **C2 层连通** | 每个 `TimeEvent.layer` 在 `0..d` 连续，且 `d == len(loop_layers)-1` | `sorted({e.layer}) == range(d+1)` | `layer_gap` |
| **C3 环的存在与归属** | 有向图（`cause`→`event`）中**至少存在一个环**；**每个环**必须含 ≥1 个 `kind=="reveal"` 的节点 **或** 被 ≥1 个 `TrickPoint` 认领 | DFS 找环 + 环覆盖检查 | `no_loop` / `orphan_loop` |
| **C4 固定环下的「无效企图」**（`kind=="fixed_loop"` 时） | 对每个 `anchored=True` 的 `anchor` 事件：在它之前必须存在 ≥1 个**非 anchored** 事件，其 `effect` 指向该 anchor 且该事件**注定失败**（显式标 `failed_attempt=True`） | 计数 ≥1 | `fixed_loop_without_tension`（否则「不可改」等于没有戏剧） |

> C3 的「环」就是用户要的「时间闭环」；C4 保证闭环**不是干巴巴的循环**（§1.3 诺维科夫：尝试阻止反而造成）。

#### B. 自洽时间理论（C5–C8）

| # | 条件 | 判定式 | 违反时 |
| --- | --- | --- | --- |
| **C5 模型唯一** | `time_model.kind` 在全篇唯一，且与 `threads` / `time_events` 行为兼容 | `kind=="fixed_loop"` ⇒ 不允许「成功改写历史」的 `resolve`（有一组禁用组合表） | `model_conflict` |
| **C6 carry/reset 不相交** | 同一层的 `carry` 与 `reset` 不能同一变量（「携带记忆」又「重置记忆」= 矛盾） | `carry not in reset`（`carry=="none"` 除外） | `carry_reset_conflict` |
| **C7 可达性**（回跳手段的可达范围） | `rewind.reach == "same_body_only"` ⇒ 不能出现「回到该角色存在之前」的 `time_event` | 章节号比较 | `reach_violation` |
| **C8 每轮必须不同** | 同一 `layer` 相邻 `pass_no` 不能有完全相同的 `time_label` + `kind` 组合（否则「重复但 0 差异」，§1.3 的「第二次读必须读起来不一样」） | 去重后条数 == 条数 | `pass_identical` |

#### C. 诡计性叙事（C9–C11）

| # | 条件 | 判定式 | 违反时 |
| --- | --- | --- | --- |
| **C9 公平线索** | 每个 `TrickPoint`：`plant < reveal`，且 `fair_clues ≥ 2`，且线索出现在 `[plant, reveal)` 章节区间内 | 章节比较 | `unfair_trick` |
| **C10 信息差真实存在** | 每个 `TrickPoint` 在 `reveal` 之前，`reader_believed != truth`（必须真的被骗） | 字符串不等 | `no_deception` |
| **C11 伏笔可回收** | `TrickPoint` 与 `Thread` 不冲突：同一 `question` 不得既被 `TrickPoint.truth` 否定又被 `Thread.answer` 肯定 | 交叉比对 | `contradiction` |

#### D. 结局收束（C12–C14）

| # | 条件 | 判定式 | 违反时 |
| --- | --- | --- | --- |
| **C12 伏笔全回收** | 末章 = `volumes[-1].end`；**所有** `Thread.resolve <= 末章`，且**有** `resolve` 落在末章或末卷 | 计数 | `unresolved_thread` |
| **C13 收束事件在末章** | 至少 1 个 `anchored=True` 的 `anchor` 事件在末章 | 存在性 | `no_final_anchor` |
| **C14 闭环在末章闭合** | 末章必须包含 ≥1 个 `kind in ("reveal","loop_exit")` 的事件，且 C3 的环中有 ≥1 个环的闭合点在末章 | 存在性 | `loop_not_closed` |

**结果落点**：`outline_qa.gate` 新增 `time_gate`（与既有 `structure_gate` 并行）；不通过则 **报告 + 指出违规项**，不阻断提案态（提案态只描述方向）；阻断「确认后深入」的 pipeline 落库。

### 6.6 与既有 pipeline 的衔接（不改 8 阶段）

| 变更 | 说明 |
| --- | --- |
| 新增 1 个 `role`：`time`（时间结构 Agent） | 放在 `threads` 之后、3 个 reviewer 之前。产物：`time_model` / `loop_layers` / `time_events` / `trick_points` |
| 新增 1 个 reviewer：`time_review` | 检查 C1–C14，返回证据型 findings（沿用既有 `Finding` 结构） |
| `architecture` 阶段不变 | 但 `_ARCHITECT` prompt 要加一句「若题材涉及时间，只留出 `time_model.kind` 的候选，不写细节」（防偷跑，与 `outline_proposal` 的四道闸同一哲学） |
| `integrated` 阶段不变 | 但 integrator 允许 patch `time_events[i].anchored` 等路径（它已支持点分路径 patch） |
| 计数 | 阶段数从 8 → **10**（`time` + `time_review`）；用户明确「不限制 subagent 派发数量」，**不设上限**；但**每个阶段仍需 `checkpoint`**（断点续跑，既有机制） |
| `outline_proposal` 提案态 | `ProposalOverview` 加 1 句「若涉及时间题材，在 `answer` 里先声明 `time_model.kind` 候选」——**不新增必填字段**，避免把第一段撑大 |

### 6.7 参考作品 → 结构字段的映射（给架构师/工程师的对齐表）

| 作品 | 结构特征 | 对应字段 |
| --- | --- | --- |
| 命运石之门 | 收束事件 vs 可改事件 | `TimeEvent.anchored` |
| 命运石之门 | 三种回跳手段（D-mail / Time Leap / 物理传送） | `RewindKind.reach / cost / precondition` |
| Ever17 / Remember11 | 视角欺骗、读者与角色信息差 | `TrickPoint{dual_pov}` + 既有 `ThreadEcho.reader_knows/character_knows` |
| 极限脱出 999 | 硬规则生成路径（数字根） | `TimeRule{kind:"reachability"}` |
| Outer Wilds | 知识为唯一跨循环进度、何时可达 | `LoopLayer.carry="knowledge"`；`TimeRule{kind:"reachability"}` |
| 梅祖拉的假面 | 同轮互斥、主动/被动回跳 | `LoopLayer.exclusive`、`entry/exit` |
| Braid | 可逆性分级 | `LoopLayer.reset`（只回一部分） |
| 恐怖游轮 / 前目的地 | 自证循环（无起源） | `CausalEdge` 隐含在 `TimeEvent.cause` 的环里（C3） |
| 十二猴子 / 信条 | 尝试阻止反而造成 | 条件 C4 |
| Re:从零 / 你的名字 | 死亡回归/跨时间交换，代价是记忆 | `RewindKind.cost`；`LoopLayer.carry/reset` |

### 6.8 需求池

| 优先级 | # | 需求 | 涉及文件 |
| --- | --- | --- | --- |
| **P0** | UE1 | `TimeModel` / `TimeRule` / `RewindKind` / `LoopLayer` / `TimeEvent` / `TrickPoint` 六个 pydantic 模型 + `Plan` 扩展（默认值，零迁移） | `generation/story_plan.py`（`Plan:131` 附近） |
| **P0** | UE2 | `validate_limits(plan)`：§6.4 全表（超限返回可读违规项，绝不静默截断） | 同上（或新 `generation/time_model.py`） |
| **P0** | UE3 | `time_consistency.py`：C1–C14 全部判定（纯函数）；导出 `time_gate(plan) -> {ok, violations}` | 新 `outline_qa/time_consistency.py` |
| **P0** | UE4 | `outline_qa/gate.py` 接入 `time_gate` | `outline_qa/gate.py` |
| **P0** | UE5 | pipeline：新增 `time` 角色 + `time_review` reviewer（复用既有 `_phase` / `checkpoint` / `Finding`） | `agents/story_plan_pipeline.py`（`run:960-1110`） |
| **P0** | UE6 | **双向测试**（最关键）：① 合法时间大纲全过 14 条；② 逐条构造违规样本（14 个）各自命中对应违反码；③ 超限样本（层数 4 / rounds 13 / trick 6 / event 121 / 边 5）各自报对应违反 | 新 `tests/test_time_consistency.py` |
| **P0** | UE7 | 老数据兼容：`Plan` 无 `time_model` 时（core3 时期的大纲）**不报错**、`time_gate` 返回 `skipped`（不是 fail） | 同上 |
| **P1** | UE8 | `_ARCHITECT` 加「时间题材先声明 kind 候选，不写细节」；`_TIMELINE` prompt（含上限表原文） | `story_plan_pipeline.py:113-125` |
| **P1** | UE9 | 前端：时间结构可视化（层 / 环 / 收束点 / 诡计点），并在违规项上可跳转 | `StoryPlanView.vue` / `OutlineRoomView.vue` |
| **P1** | UE10 | `time_review` findings 的 UI 与「修复建议」对话（沿用既有 `outline_qa/repair.py`） | 同上 |
| **P2** | UE11 | 时间结构 → 章纲投影（把 `TimeEvent` 的 `time_label` / `pass_no` 注入章纲写作） | `chapter_outline` / `prompts` |
| **P2** | UE12 | 「时刻表」界面（借鉴 Elsinore 的 timeline interface） | `StoryPlanView.vue` |

### 6.9 验收标准

| # | 判据 |
| --- | --- |
| VE1 | C1–C14 共 14 条判定，**每条**至少 1 个正例（通过）+ 1 个反例（命中具体违反码） |
| VE2 | 全部违反码是**稳定枚举**（不拼自然语言），可被前端直接映射到跳转 |
| VE3 | 超限：`loop_layers=4` / `rounds=13` / `trick_points=6` / `time_events=121` / `cause=5` → 各自返回对应 `LimitViolation`（5 条） |
| VE4 | 老 `Plan`（无 `time_model`）：`time_gate` 返回 `skipped`，不报错、不影响既有 6374 口径 |
| VE5 | 一个真实时间题材 `Plan`（构造 3 层循环 / 8 事件 / 2 诡计点 / 3 伏笔）通过 `time_gate` 且通过 §6.4 上限 |
| VE6 | `time_gate` 是**纯函数**（无 db、无 LLM），可独立单测 |
| VE7 | 6374 口径全量门禁绿 |

### 6.10 明确不做

- 不做「第四个时间模型」（`fixed_loop / branching / overwrite / plastic` 四选一，不再加）。
- 不做**跨作品**时间结构复用（跨项目模板库 = 需新表 → 需用户单独批准，本 PRD 不做）。
- 不做**运行时**时间引擎（那是文游 `play_world` 的领域；本节只做**大纲层**的结构与判定）。
- 不做「无限层循环 / 无限事件」——**上限即护栏**（用户明确要「受明确复杂度/规模上限约束」）。
- 不改 `Thread` / `Character` / `Relationship` / `Volume` 的既有校验语义。
- 不做 LLM 判定（14 条全是确定性断言）。

---

## 7. 全局不做清单（防扩大）

| 不做 | 理由 |
| --- | --- |
| 改 `models.py` / `db.py` | 铁律 2 |
| 新增数据库表 | 全部走 JSON 列；**唯一**潜在需求（跨项目时间模板 / 跨项目文游模板）标注「需用户单独批准」 |
| 新增二进制图片素材 | U-B 用确定性 SVG 生成器 |
| 引入第三方 UI / 图标库 | 保持现有栈 |
| 把 `inference` 内容透传前端 | `_thinking_meta` 已有红线（只报字数与耗时） |
| 用一个「AI 率」总分代替多指标 | StoryScope 结论 |
| LLM-as-judge 当验收依据 | 用户要 code-verifiable |
| 改动 `ai_detection/` 11 维阈值 | 已过对账 |
| 重写 `theatre.py` / `play_world.py` | core3 已交付，本轮只加可视化与只读暴露 |
| 任何 `git push` | 铁律 3 |

---

## 8. 待确认问题（只列确实需要用户拍板的）

| # | 问题 | 我的推荐 | 理由 | 需谁拍板 |
| --- | --- | --- | --- | --- |
| **Q1** | **「抒情」与已有「禁止段尾升华」冲突**：是把 `p_uplift` 拆成「判断式（禁）/意象式（鼓励）」，还是给全书加一个「抒情强度」档？ | **拆判据（不加档）** | 加档要进 setting + 提示词 + 前端，改的是「风格总开关」，会让同一本书前后不一致；拆判据只改检测与提示词，**可被参考语料对账**，风险小 | 用户（政策层面） |
| **Q2** | **时间题材的循环嵌套层数上限 3** 是否接受？ | **3 层** | 2 层是「大循环套小循环」底线；4 层以上读者无法跟踪；上限是护栏不是限制创造力 | 用户 |
| **Q3** | **U-E 的 `Plan` 扩展字段**（`time_model` 等）是否允许改 `story_plan.py` 的 pydantic 模型？ | **允许** | 这是**纯内存模型**（存在 `AssistantMessage.payload` JSON，零 DDL），不动 `models.py` / `db.py`；但会动 `story_plan.py`（核心模型文件），风险等级要用户知悉 | 用户（需知情） |
| **Q4** | **UtB 的「确定性 SVG 生成器」是否接受**（替代插画素材）？ | **接受** | 仓库现无 `assets/`，加二进制素材会撑大仓库；确定性生成可单测、同 seed 同图 | 用户 |
| **Q5** | **U-A 的 `exec_event` 是否与既有 `steps` 并存**（不删旧事件）？ | **并存** | 删会破既有前端与测试；并存只是多一种事件，前端优先读 `exec_event`，缺省回落 `steps` | 架构师（可自行定，标注即可） |

**其余不需拍板**（按推荐直接定稿）：
- U-A 的节流参数（500ms 心跳 / 20 条上限 / 200 总事件上限）
- U-B 的动效 token 值（90/180/320/700ms）
- U-C 的难度档四档取值
- U-D 的 4 个新判据阈值起点（全部标「待参考语料校准」）
- U-E 的其余 12 项上限（除层数外，均与既有 `max_length` 对齐）

---

## 9. 分期与门禁

### 9.1 建议实施顺序（三条可并行，一条串行）

| 批次 | 内容 | 依赖 | 说明 |
| --- | --- | --- | --- |
| **批次 1（可三条并行）** | ① U-A（UA1–UA6）② U-B（UB1–UB4）③ U-D（UD1–UD4） | 互不依赖 | U-A 动 SSE `assistant.py`；U-B 动 `style/`；U-D 动 `ai_flavor_catalog.py` + 新 `narrative_signals.py` |
| **批次 2（串行于 1）** | U-C（UC1–UC6）+ U-B 的 UB5–UB6 | 依赖 UB1/UB2 | 文游界面依赖动效 token 与 `proceduralArt` |
| **批次 3（独立大线）** | U-E（UE1–UE7） | 无依赖，**可与 1、2 并行** | `story_plan.py` + 新 `outline_qa/time_consistency.py`；与其它三条线零文件重叠 |
| **批次 4** | 收口 + **最后一次全量门禁** | 全部完成 | 用户明确「验收门禁仅在最后统一执行」 |

**风险点**：
1. **U-D 改 `ai_flavor_catalog.py` 的 RULES 数量**（35 → 39）——任何断言「规则数 == 35」的既有测试要同步。**建议在 PRD 验收标准中以「规则数变化时同步口径测试」处理**，不要用 `skip`。
2. **U-A 改 SSE 协议**——`tests/` 里有对 SSE 的既有断言（`steps` 形状）。**不删旧事件**，新增 `exec_event` 是**加**不是改。
3. **U-E 改 `story_plan.Plan`**——`Plan` 的 `extra="forbid"`（`StrictRequest`），新增字段**必须带默认值**，否则老 JSON 反序列化直接炸。**这是 U-E 最容易踩的坑**（已写进 UE7）。

### 9.2 门禁（只在最后跑一次）

```bash
export PYTEST_DEBUG_TEMPROOT=<全新空目录>
python -m pytest -p no:cacheprovider --junitxml=<路径>.xml
```

- 报数只从 XML 读 `tests / failures / errors / skipped`
- 报数必须注明「**6374 口径**」与覆盖到的 HEAD
- 校验 `git diff --stat backend/app/models.py backend/app/db.py` **为空**
- 不 push
