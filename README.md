# AI 小说生成器 · AI Novel Generator

**面向长篇连载的 AI 创作工作台：把“写一部长篇”拆成可验证、可防漂移、由作者掌舵的完整流水线。**

[![License: MIT](https://img.shields.io/badge/License-MIT-2ea44f.svg)](LICENSE)
[![CI](https://github.com/j77156057-art/ai-novel-generator/actions/workflows/quality.yml/badge.svg)](https://github.com/j77156057-art/ai-novel-generator/actions/workflows/quality.yml)
[![Python](https://img.shields.io/badge/Python-3.11--3.13-3776AB.svg)](backend/requirements.txt)
[![Vue](https://img.shields.io/badge/Vue-3-42b883.svg)](frontend/package.json)
![Status](https://img.shields.io/badge/status-public%20beta-orange.svg)

> **不只是一个“调用大模型写小说”的聊天壳。** 它把大纲、章纲、正文续写、角色与设定、伏笔、知识图谱、文风、审校、导出，以及可扩展的玩法工坊，放进同一套可追踪的创作系统；AI 负责提案与草拟，作者保留最终决定权。
>
> **English TL;DR** — An MIT-licensed, local-first full-stack studio for long-form Chinese fiction: hybrid RAG, knowledge-graph drift guard, bounded hierarchical context, style distillation, human-in-the-loop agents, interactive fiction/ModePacks, writing packs and a gated engine workshop. UI and docs are currently Chinese-first.

**导航**：[界面预览](#界面预览) · [核心能力](#核心能力) · [快速开始](#快速开始) · [架构](#架构) · [项目状态与边界](#项目状态与边界) · [测试与质量](#测试与质量) · [贡献](#贡献) · [许可证](#许可证)

---

## 为什么是它

长篇创作真正困难的不是“让模型写一段”，而是写到第 80 段、30 万字之后，这本书还是不是同一本书：写法有没有飘、前情有没有爆上下文、人物有没有失忆、伏笔有没有回收、AI 改动有没有越过作者。

| 长篇创作的痛点 | 这个项目的做法 |
|---|---|
| 越写越长，前情撑爆上下文 | **有界层级前情**：段 → 卷 → 主线摘要树按预算裁剪，并校验前情覆盖无洞 |
| 文风漂移、越写越像“AI 腔” | **文风蒸馏库**（三档档案、跨项目复用）+ 40 条规则驱动的去 AI 味引擎（只改被判定的句子，护栏不过就保留原稿） |
| 角色前后矛盾、伏笔被遗忘 | **知识图谱 + 作者意图层**：世界观、角色卡与声纹、设定卡、独立伏笔台账；只把未回收伏笔带回提示词 |
| 怕 AI 擅自改稿、越权操作 | **Writer / Assistant 双轨 + 提案审批 + 版本快照/回滚**；助手工具只读，落库必须过人审 |
| 想扩展玩法又怕改坏核心 | **ModePack v2 模式包 / WritingPack v1 写作包 / Engine Workshop 受限任务**：声明式扩展、白名单、隔离 worktree、真实门禁与人工审批 |
| 担心数据与密钥上云 | **本地优先 + 自托管**：SQLite 起步，密钥只存本机，无遥测；Docker 一键起，备份/恢复/加密/用量与预算文档齐全 |

---

## 界面预览

> 以下均为实际运行界面截图（示例作品与数据为本地演示数据）。更多录屏与画廊见 [在线介绍页](https://37kr8ly196kgggyob7w.traesite.cn)。

<table>
  <tr>
    <td width="50%">
      <img src="assets/readme/writing-workshop.webp" alt="创作工坊：自然语言生成写作包、校验与样例预览" width="100%">
      <br><sub><b>创作工坊</b> — 用一句需求生成 / 修改只读写作包，校验 + 样例预览后按作品启用</sub>
    </td>
    <td width="50%">
      <img src="assets/readme/chapter-view.webp" alt="章节视图：真实章纲、进度与正文字数只读表格" width="100%">
      <br><sub><b>章节视图</b> — 由启用的写作包驱动，只读呈现真实章纲、进度与正文字数</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="assets/readme/setting-panel.webp" alt="设定面板：人物动机、关系、伏笔与设定卡只读渲染" width="100%">
      <br><sub><b>设定面板</b> — 从剧情圣经、人物动机、关系、伏笔与启用设定卡生成只读面板</sub>
    </td>
    <td width="50%">
      <img src="assets/readme/writing-panel.webp" alt="写作面板内的写作包检查清单" width="100%">
      <br><sub><b>写作面板</b> — 折叠的「写作包检查清单」：开写前对照工作流与检查项，不参与生成判定</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="assets/readme/play-tavern.webp" alt="文游 · 酒馆排演：角色在场景中互动" width="100%">
      <br><sub><b>文游 · 酒馆</b> — 让角色在场景里互动；世界状态、分支与角色知识都有边界</sub>
    </td>
    <td width="50%">
      <img src="assets/readme/story-plan.webp" alt="全书总纲：叙事织网与共创讨论" width="100%">
      <br><sub><b>全书总纲</b> — 叙事织网、复杂规划与共创讨论；先确认提案，再进入写作</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="assets/readme/engine-workshop.webp" alt="引擎工坊：隔离 worktree、真实门禁、待审批 diff" width="100%">
      <br><sub><b>引擎工坊</b> — 三类受限任务：白名单 + 隔离 worktree + 真实门禁 + 人工审批，不自动提交/推送</sub>
    </td>
    <td width="50%">
      <img src="assets/readme/playhub.webp" alt="文游大厅：文字冒险、跑团、模拟经营、角色剧场" width="100%">
      <br><sub><b>文游大厅</b> — 文字冒险 / 跑团 / 模拟经营 / 角色剧场；每局独立存档、按节点推进</sub>
    </td>
  </tr>
</table>

---

## 核心能力

### 长篇创作工作台

- **写作台 / 写作面板**：流式生成与逐段查看、章纲/正文/设定联动、保存修改与版本影响提示、章节与全书导出。
- **助手工作台**：对话式构思与续写、工具调用、待确认提案、审批 / 应用 / 回滚；记忆与偏好长期保存。
- **全书总纲 / 章纲 / 大纲室**：两段式提案、复杂叙事织网（因果汇聚、开卷公平线索、读者/角色知情边界、关系弧与承诺兑现）、章纲行内编辑、故事图谱。
- **角色与设定**：世界观与硬规则、角色卡（身份/能力/声纹/量级/关系）、设定卡同步、独立伏笔台账（只注入未回收项）。
- **知识图谱工作台**：实体、事件、关系演化、角色状态、伏笔、时间线因果；模型异步抽取 + 规则兜底与一致性告警。
- **语料与文风**：参考语料导入与切分、三档文风蒸馏库、文风规格书、去 AI 味规则与质量报告。
- **作者性合约、影子报告与软焦点层（Phase B1）**：作者确认的偏爱锚点、留白/省略、POV 注意点与逐章角色策略（逐条显示来源、确认状态、置信度、证据）；Agent 只能经助手提议，作者可在**对话内提议卡**点「确认并启用」或在**项目设置**里确认/置顶/停用。生效合约会作为**软焦点层**进入 Writer 初稿/流式/重生成与 `generate-plan` 预检提示词：按章策略的 `focus_count` 取舍焦点（`pinned → scene_priority → obsession`），其余偏好/POV/留白/允许省略注入；**硬事实与安全约束始终优先且原样保留**；prompt trace 写入 `quality.authorial_context`（含选中/省略原因、硬层通道、块 sha256）。无生效合约时旧提示词与 quality 零变化。**章节级变化/兑现**：逐章策略可填 `required_change`（本章必须发生的变化 / 关系突破 / 兑现）；高潮 / 终章或 `closure_level=high` 的收尾章自动要求一次不可逆选择，且书级 `underwrite`（“只留悬念/不重新交代”）在这些章不再注入（trace 记 `book_underwrite_deferred_ids`/省略原因），章作用域 `underwrite` 仍可用；`pov_misread` 可带结构化“视角人物 / 误读对象 / 可见行动”三元组，渲染为可演的误读（旧文本条目仍兼容；作者面板新增条目时要求三项齐全，Agent 提议可选带）。**章节合同写后验收（Round 12）**：逐章策略可设 `must_not`（最多 8 条负向约束）与 `ending_action`（终章最后动作）；写后逐条返回 `satisfied/violated/uncertain` + 可回查原文证据，`violated`/`uncertain` 均阻断最终交付。不可逆物件/状态账本（烧毁/销毁/交出/遗失/拆开/关闭/停电/伤口等）跨章累积，后续再出现须有明确“归还/找回”证据；已烧毁对象再现由确定性规则直接判违反。终章独立收束门检查情绪兑付、新人物/新物件/新谜团、撤销选择、主题说破与最后动作。书级焦点用后冷却（复读则冷却 2 章），同一母题再次出现须带来变化。质量拆成 `quality.delivery` 五层（结构/连续性/作者性/终章/文学表现）与 `final_delivery_passed`；文学表现保持人工评审、不冒充通过；审阅栏新增可解释的交付验收报告（must_not/状态/终章逐项证据）。**自动返修与事实账本（Round 13）**：审计/返修失败时把阻断证据回灌定向重写并复验（最多 2 轮，保留阻断最少候选稿）；审计网络/JSON 重试 3 次，证据未逐字定位时追加证据定位修复重问；不可逆账本过滤人名/日常动作噪声，并新增时间/数字/口供/位置/持有人五类事实账本（无明确更新的变化降 `uncertain`；交出物有转交证据自动更新持有人；前序事实本章未提及记 `not_referenced` 不阻断，不因主角名出现强升 `uncertain`）；上一章状态/事实账本会注入下一章 Writer 提示；总纲分卷可解析时启用卷权重（章触发 > 卷 > 书），书/卷焦点有冷却+窗口上限，每个焦点母题默认正文出现 ≤4 次，超限触发返修/冷却与 `motif_cap_exceeded` 阻断。**终章闭环与对白治理（Round 14）**：母题 overused 改为按 `mention_count` 确定性判定（等于上限不再误标）；终章 `ending_action` 要求最后一段按顺序覆盖全部动作，证据修复可把无根据 passed 纠正为有最后一段证据的 failed，首轮终章返修未改善时再给一次针对性结尾返修；Writer/返修/去 AI 味提示新增去“规矩体/格言体/金句体/网络热梗”对白约束（人物不替作者讲道理，改用动作/岔开/反问/半截话），并新增 `p_dialogue_maxim` 提示规则（mid，阈值 2，只提示不硬判）。**物件五项账、对白自然度与终章核心行动（Round 15）**：审计新增 `object_events` 与关键物件五项状态账（首次出现/持有人/状态/最后出现/不可逆动作），确定性检测同章重复动作（重复交物/冲洗/泼倒/烧毁等，须 ≥2 条不同逐字证据）、跨章不可逆复用/无归还再交出/遗失再用，证据未定位阻断，并把前序物件账注入下一章 Writer；审计新增 `dialogue_style`（naturalness + maxim/theme_spokesperson/voice_convergence/meme/over_explained），引文逐字定位、旧 raw 缺字段兼容、高置信问题阻断并回灌返修，另有确定性多人同句式/句尾回声检查；终章新增 `core_action_fulfilled`（核心关系/行动须在本章真正完成，停在“等雨停再去/明天再拿/先把片子取出来”等延期即 failed/uncertain，模型误判 passed 也由末段延期检测自动降级），原有严格 `ending_action` 门保留。**确定性修复（Round 16）**：状态账对“回忆/否定句只提及已烧毁物件”降为 consistent（真实再烧/复用仍冲突）；审计 JSON 解析支持围栏/多对象/尾随逗号，非法 JSON 后以强化指令+更大输出上限重问，`object_events/dialogue_style` 缺失在旧 raw 上标未评估、新口径/历史已有时 fail-closed；`object_events` 增 `from_holder` 并检测跨章持有人漂移（`object_holder_conflict`，合法转交/自用/同章重复抽取不误报），物件别名改为仅前后缀省略（`旧表≠旧怀表`、`第二卷旧胶卷≠旧胶卷`）；延期正则删除泛“回头”与裸“没有/还没”，避免“回头看/街上一个人也没有”误报；终章增加确定性 `no_closure_repeat` 检查（末段与前文任一段连续重叠 ≥20 字即失败）。**Round 17 确定性修复**：审计 JSON 漏最外层闭合括号时只补配对括号无损解析（字符串中/逗号后截断仍失败重问），报告记 `audit_json_repairs`；新增表单/证件完成声明与空栏矛盾检测（同份报名表写“姓名空着、照片没贴”却在相邻段说“我填完了”→ `explicit_state_contradiction` 阻断并回灌返修；R13–R16 72 章仅命中 R15 钟楼一例）。**第二份 AI 辅助盲评（GPT-6，非真人）**：同一 R15 B vs R14 B 包，R14 30.00 vs R15 29.33（与 Codex 的 R15 +1.0 胜负相反）；对白均值 3.33/3.33 持平、终章 R15 2.67 vs R14 3.00；R15《暗房》36 vs 28、《钟楼》25 vs 35；两份 AI 均未确认 R15 整体改善。GPT-6 回查出 R14 暗房医院口供/显影液状态、R14 雨夜班次/旧表、R15 钟楼报考/钥匙/铜锤、R14 钟楼时间/怀表转手等 R17 表单检测之外的状态矛盾，列 Round18 扩展候选；报告仍有 3 条引文错配。**Round 18 旧事实门降噪、显性矛盾扩展与终章余韵边界**：证据定位忽略引号类标点、`not_referenced` 原因扩展、custody 别名/转交/收置/销毁与 location 位移的确定性事实更新（无转交/移动线索仍 uncertain）；显性矛盾从表单扩展至材料状态（未拆封 vs 已配好）、口供反转（旧口供正向前缀 vs 本章明确否定；未来计划/气话改主意不报）、时间线（跨日倒计时不递减、船次/末班钟点漂移）与物件转手（前章持有人未转交则乙直接持有）；终章 `ending_action` 允许最后连续 3 段内完成动作 + 最后动作后 ≤30 字极短余韵，长尾声/新场景仍阻断（`authorial_ending_afterglow_chars=30`）。R13–R17 共 90 章离线校准命中 9 条（含 GPT-6 回查的 R14 医院口供/显影液、R14 ferry 班次/旧表、R15 ferry 旧表、R15 报名截止倒计时），R17 事实失败 5 章回放 5/5 通过；开发期诊断发现并修复“气话改主意”口供误报。定向 218、全量 6981 通过，CI success；R18 B（同夹具独立采样）最终交付 **11/18（R17 7/18）**、事实连续性 17/18（R17 13）、终章门 2/3（R17 1/3）、事实账本确定性更新生产命中 7 章（R17 1），但新显性矛盾规则生产 0 命中；残余失败仍来自旧时间/状态/对象/母题门与 ferry 长尾声，成本与文本长度同时下降，不能把交付率提升当文学质量改善。**Round 19 独立域验证与旧门残余收窄**：不新增 B 臂采样，先用确定性基准验证规则是否只对三故事有效——新角色/新场景合成核心集 35 例（12 正/23 负）precision 1.0、recall 1.0、FPR 0.0，但困难改写集 6 例 0/6 命中（合并正例召回 12/18=66.7%，公开召回缺口）；自然语料同章规则扫描 8,602,423 字 / 131,338 段 0 命中，246 个历史结果仅 2 个已知真阳性；108 章 B 臂回放仍 9 命中（R18 0）；R18 三个旧门残余误报（belltower ch3 时间粒度 `fact_uncertain`、ch6 烧毁物未出现 `irreversible_state_uncertain`、darkroom ch4 暗房钥匙链式转手 `object_repeat_action`）回放全部清除，R17 事实失败 5 章仍 5/5 通过。实现上收窄时间粒度、烧毁物未出现、链式 `handed_over`，并按基准修复跨材料/隐式交接/地点限定误报；仍不能称通用平台能力：基准为作者构造自动标签，未新增故事/模型/seed B 臂或真人盲评。**Round 20 语义裁判原型、新 seed 留出集与人工/盲评包**：新增只读 advisory `semantic_judge.py`（Zhipu GLM-4-Flash 新模型两轮生成+复核+逐字证据核对；失败 fail-closed，不接默认阻断；4 单测）。41 例作者自动标签基准：语义裁判 TP17/FP18/FN1/TN5（precision 48.6%、recall 94.4%、FPR 78.3%），困难改写 6/6（确定性规则 0/6），确定性∪语义覆盖正例 18/18 但 18 FP 全来自语义裁判——**只适合高召回候选队列/人工前筛，不能自动阻断**；更强 Zhipu/MiniMax 模型余额不可用。留出集用未参与规则设计的 Round12 seed202/303 B 臂 36 章（旧合同/旧提示）；seed202 18 章 AI 预标（非人工标签）5 条候选、作者复查 5/5 疑似误报，无人工标签。已生成 `heldout_human_annotation/`（36 章+空白标注表+隔离 AI 预标）与 `blind_review_r18b_vs_r17b/`+zip（9 文件匿名盲评包，无映射/AI 评分，映射单独保管）；**真人标注与盲评尚未执行，需负责人安排**。五项只读 shadow 指标（前情重述、设定标签复读、章末总结/升华、段落/句长均匀度、POV 越界/全知解释）逐项给出原文证据、置信度、人工确认提示与局部建议；**只报告、不阻断、不自动改写**。尚未启用 Creative Spark，未改文学仲裁或去 AI 味改写默认逻辑。**极短对白闸门影子化**：当前章选入了作者确认/置顶的 `silence` 或 `pov_misread` 时，`极短纯对白段占比` 单项硬闸降级为仅记录，不阻断落库、不触发重写；度量与证据仍写入 `quality.style_gate.waivers/waived_violations`，告警显示“作者性合约放宽（仅记录，不阻断）”，提示词/预检同步改为“不再按段数或占比硬判”；其它硬指标、无此类条目的章节行为不变。
- **可控收尾**：LLM 用量计量、成本看板、按项目预算护栏、评测/回归看板、成品导出（TXT / Markdown / EPUB 3）与 AI 内容标识、发布前检查。

### 内容可信度与 Agent 边界

- **有界前情与混合检索**：BM25 × 向量 RRF 融合召回；摘要树按预算拼接，前情覆盖不变量可被外部核对。
- **Writer / Assistant 双轨**：生成模型与助手模型可分别配置；助手只读工具，单条审批由 LangGraph 子图编排，状态机仍是唯一事实来源。
- **可选分角色合演（Ensemble）**：需要时让多个角色先各自排演再整合；明确计费/次数上限与显式授权，不适合日常续写时保持关闭即可。
- **向导 Agent**：按题材动态规划向导步骤，登记表 + 校验器 + 熔断兜底，模型输出不合规时回落到确定性流程。
- **思考档位可配**：OpenCode Go 默认关闭思考（实测开启推理会明显变慢并可能截断正文）；可在「模型设置」或助手页头 / 写作面板的「思考」快捷下拉切到「渠道默认」开启，保存后立即热生效。
- **深规划审校可续跑**：逐线审校失败窗口会记录失败原因与尝试次数；任务停在「待处理审校」时，进度区列出未完成窗口并说明续跑只重试这些窗口（不会重跑已完成阶段），重试会带上上次结构失败提示并对引号/空白做等价归一。
- **整份文本提案校验**：改写剧情圣经或整段正文的卡会显示差异摘要；检测 U+FFFD 乱码、不可见控制字符及其 JSON 转义，并在出卡、创建、批准、应用四处拦截。【写设定】卡必须证明只改了声明的那一个字段，否则不出卡。
- **工具未启用提示**：助手工具轮失败或需要工具却未调用时，回答会明确说明「本次未启用工具」且不得承诺提卡；界面同时显示原因与「本次不会生成待确认卡」，不再把文字承诺当成已提卡。

### 文游与可扩展工坊

- **文游分区**：文字冒险 / 跑团 / 模拟经营 / 角色剧场（场景、酒馆）等可玩形态 + 统一世界状态引擎（对象 / 关系 / 资源 / 规则 / 物品）、分支树与存档点、物品栏、数值检定、地图移动、排演记录与正文投影。
- **模式工坊（ModePack v2）**：用自然语言让 Agent 生成/修改可玩数值模式包 → schema 校验 + 自动模拟 → 预览 → 启用；支持局部公式 DSL、声明式自定义面板、规则钩子、v1→v2 迁移、导入导出与权限声明；`scripts`/`network`/`filesystem` 权限恒拒绝。
- **创作工坊（WritingPack v1）**：面向写作侧的只读声明式写作包——`workflow`（工作流检查清单）、`chapter_view`（章节视图）、`setting_panel`（设定面板）；自然语言生成/修改、校验与样例预览自检、按作品启用/停用、真实作品数据只读运行视图、助手右栏与写作面板清单。
- **引擎工坊（Engine Workshop）**：只接受三类受限任务——补运行时原语、修模式 UI、加通用状态类型；白名单文件 + 必带定向测试，在隔离 worktree 中运行真实 pytest / 前端门禁；生成待审批提案，人工批准后只应用到工作树，不自动 commit 或 push。

---

## 快速开始

### 方式一：Docker（推荐）

需要：Docker 与 Docker Compose。无需本机安装 Python / Node。

```bash
git clone https://github.com/j77156057-art/ai-novel-generator.git
cd ai-novel-generator
```

在仓库根目录创建 `.env`（不要提交真实密钥）：

```dotenv
# 必填：访问口令（≥8 位）；未设置时不启用登录
APP_PASSWORD=please-change-this-password

# 推荐：密钥静态加密口令（设置后请勿更改或清空）
APP_SECRET_KEY=please-change-this-random-secret

# 至少配置一个模型渠道的 Key（也可启动后在模型设置中配置）
DASHSCOPE_API_KEY=your-api-key
```

```bash
docker compose up -d --build
# 打开 http://localhost:8000 ，输入 APP_PASSWORD
curl -s http://localhost:8000/healthz
```

说明：

- 完整环境变量与其它渠道（智谱 GLM、MiniMax、SiliconFlow、OpenRouter、OpenAI 兼容等）见 [`backend/.env.example`](backend/.env.example) 与 [`docs/DEPLOY.md`](docs/DEPLOY.md)。
- **不要把 `DATABASE_URL=sqlite:///./novel_dev.db` 写进 Docker 使用的根 `.env`**：容器默认把数据放在 `/data` 卷；若需要显式指定，请写 `DATABASE_URL=sqlite:////data/novel.db`（四个斜杠）。
- 需要 PostgreSQL + pgvector 时：`docker compose --profile postgres up -d db`，再把 `DATABASE_URL` 指向 `postgresql+psycopg2://novel:novel@db:5432/novel`。
- 首次构建会编译前端并安装后端依赖；部署 / 备份 / 升级 / 回滚完整手册见 [`docs/DEPLOY.md`](docs/DEPLOY.md)。

### 方式二：本地开发

环境要求：**Python 3.11–3.13**（CI 用 3.12）、**Node.js 20+**（CI 用 22；已在 Node 24 实测构建）。

```bash
# 终端 1：后端（默认 SQLite，首次启动自动建表）
cd backend
python -m venv venv
# Windows: venv\Scripts\activate    macOS / Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 编辑 backend/.env：至少配置一个模型渠道 Key；可设 APP_PASSWORD
uvicorn app.main:app --reload --port 8000

# 终端 2：前端
cd frontend
npm ci
npm run dev          # http://localhost:5173，/api 代理到 :8000
```

- Windows 用户也可以运行 `start-dev.bat`，或先执行 `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1` 安装环境。
- 不配置 Key 也能启动：检索与生成会降级到本地确定性兜底，用于开发与演示；**离线兜底文本不是可发布的正文**，文风蒸馏没有真实模型时会明确失败。
- 启动后可在界面「模型设置」里配置渠道 Key、模型角色与用量；配置入口与参数说明见 [`docs/DEPLOY.md`](docs/DEPLOY.md) 和 `backend/.env.example`。

---

## 架构

```mermaid
flowchart LR
  UI["Vue 3 工作台<br/>写作台 · 助手 · 章纲 · 知识图谱 · 文游 · 工坊"] -->|REST / SSE| API["FastAPI 服务层<br/>鉴权 · 路由"]
  API --> GEN["生成编排<br/>Writer / Assistant 双轨"]
  GEN --> CTX["有界前情<br/>混合检索 · 知识图谱 · 作者意图"]
  CTX --> GEN
  GEN --> PROP["提案 / 人工审批<br/>版本快照 · 回滚"]
  PROP --> DB[("SQLite（默认）<br/>PostgreSQL + pgvector（可选）")]
  GEN --> DB
  API --> PACKS["扩展包与工坊<br/>ModePack v2 · WritingPack v1 · Engine Workshop"]
  PACKS --> DB
  STYLE["文风蒸馏 · 去 AI 味<br/>质检 · 评测"] --> GEN
  API --> EXPORT["导出 TXT / Markdown / EPUB 3<br/>AI 内容标识 · 发布前检查"]
```

**一条正文的生命周期（简化）**：作者意图（世界观 / 角色卡 / 设定卡 / 未回收伏笔）+ 知识图谱提醒 + 有界前情与检索上下文 → Writer 流式写作 → 段长/场景/连续性检查 → 去 AI 味与文风校正 → 段落总结写回摘要树、抽取知识并更新图谱 → 落库为可追溯版本。任何由助手或工坊产生的改动，都先成为提案，经人工审批后才应用。

### 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI · Python 3.11–3.13 · SQLAlchemy 2 · Pydantic v2 |
| 存储 | SQLite（默认，零配置）· PostgreSQL + pgvector（可选） |
| 检索与图谱 | BM25 × 稠密向量 RRF 融合 · 知识图谱 v3（实体/事件/关系/伏笔/状态/时间线） |
| Agent | Writer / Assistant 双轨 · LangGraph 审批子图 · 工具白名单与只读约束 |
| 前端 | Vue 3 · Vite · TypeScript（语义化设计令牌） |
| 模型渠道 | DashScope / 智谱 GLM / MiniMax / SiliconFlow / OpenRouter / OpenAI 兼容 / Ollama 本地；含本地确定性兜底 |
| 交付与质量 | Docker / Docker Compose · pytest（JUnit XML 门禁）· vitest · vue-tsc · GitHub Actions |

### 仓库结构

```text
backend/app/
  generation/        正文生成、上下文、摘要树、审校与导出
  agents/            助手、提案审批、角色对话与编排
  llm/               多渠道 ProviderRegistry、用量计量、预算
  retrieval/         BM25、向量检索、RRF
  style/             文风蒸馏、校验与去 AI 味
  authoriality/      作者性合约（作者确认）与五项只读 shadow 指标（P0）
  mode_packs/        模式包协议、运行时、模拟、迁移与导入导出
  writing_packs/     写作包协议、只读运行时、作者循环与工坊
  engine_workshop/   受限任务、隔离 worktree、门禁与审批
  routers/           /api 路由与鉴权
frontend/src/        Vue 3 前端（views / components / api）
tests/               后端 pytest 套件
docs/                部署、合规与阶段文档
assets/readme/       README 界面截图
scripts/             安装、诊断、验收与运维脚本
docker-compose.yml   单容器 + SQLite（可选 postgres profile）
```

---

## 项目状态与边界

**状态：public beta · 核心创作链路可用，接口与提示词仍在快速迭代。** 版本号见 [`VERSION`](VERSION)，详细变更见 [`CHANGELOG.md`](CHANGELOG.md)。

- **AI 产出需要人工审校**：生成质量取决于模型、提示词、参考语料与作者把关；它不会自动保证内容可发表、无版权风险或符合平台要求。
- **离线兜底仅用于演示与开发**：没有模型 Key 时，检索/生成会走确定性模板；文风蒸馏没有可用兜底。新增的写作包/引擎工坊模型路径在无真实模型条件下以离线模板与 FakeProvider 测试覆盖；上线使用前请用你的模型与题材实测质量、成功率与成本。
- **默认是单用户 / 自托管工具**：当前没有多租户、自助注册、团队权限、支付计费或托管 SaaS 形态；登录是单一口令门锁，会话保存在进程内。公网使用前请设置 `APP_PASSWORD` / `APP_SECRET_KEY`、HTTPS 反代与备份。
- **公网服务合规自行负责**：开源 ≠ 合规豁免。若把服务开放给不特定公众，需按适用规定完成生成式 AI 备案/安全评估、内容审核、AI 标识、用户协议与隐私政策等；详见 [`docs/LEGAL.md`](docs/LEGAL.md)（非法律意见）。
- **数据与密钥**：默认只写本机 SQLite 与 `.env`，无遥测、无统计回传；参考语料请只使用你拥有使用权的内容，不要提交真实 Key、`.env`、数据库或第三方受版权保护文本。
- **作者性层仍处于 Phase B1（含 Round 15 物件五项账/对白自然度/终章核心行动）**：软焦点层只接入了 Writer 初稿/流式/重生成与预检提示词；自动改写轮/补全/去 AI 味不带该块，规划 Agent 与候选/文学仲裁评分尚未注入，未启用 Creative Spark。Round 12 新增 `must_not`/`ending_action`、写后验收与分层 `quality.delivery`；Round 13 新增自动返修复验、证据定位修复、审计重试、时间/数字/口供/位置/持有人事实账本、上一章账本注入 Writer、卷权重与母题上限。**返修/门禁仍会保留“无法修复/更差则回退原稿”的失败路径**；`must_not violated`/状态或事实冲突/终章失败仍会阻断最终交付并给原文证据。clean 3×3 盲测（Round 12）显示作者性合约改善关系与情绪，但事实漂移未解；Round 13 产品默认链路为 3 故事 × seed101 × A/B 小样本复测（默认链路单章调用/耗时远高于 clean，未重复全网格），盲评包与两份 AI 辅助评审已回收（均 B 3/3 偏好，但非真人）。Round 14 修母题计数确定性、终章多动作闭环与二轮返修，并对“规矩体/格言体/金句体/热梗”对白加提示与 mid 检测；B 臂小样本最终交付 12/18（R13 11/18）、终章门 2/3（R13 1/3），但调用/tokens 明显上升、darkroom 终章回退；新增 R14 B vs R13 B 严格盲评包，内部独立 AI 盲评未确认整体改善（R13 总分均值 26.67 vs R14 26.00，对白/终章均分持平、R13 2:1 胜出，R14 仅《钟楼》更好），仍待 GPT/真人复核；自动指标与 AI 评审不能替代真人。Round 15 新增物件五项状态账/重复动作与状态冲突检测、对白自然度审计（格言/主题代言/声口趋同/热梗）与返修、终章 `core_action_fulfilled` 与末段延期检测；B 臂复测最终交付 13/18（R14 12/18）、《雨夜》3→5、《暗房》5→5、《钟楼》4→3，但新门 0 次主动命中，且出现 ferry ch6 审计连续 invalid_json、darkroom ch6 状态账把回忆句误判为再次烧毁并复写结尾动作块、ferry 旧表重复取交未检出；自动交付 +1 章不能当作文学质量改善。已备 R15 B vs R14 B 同版式严格盲评包（映射独立保存），**真人盲评尚未进行**，AI 评审与自动指标不能替代真人；本轮未扩 3×3 或 10–12 章。Round 16 落地确定性修复（回忆句保护、审计 JSON 容错/缺字段口径、物件 `from_holder` 持有人一致性、别名修正、延期正则收紧、结尾收束块复写检测）；定向 209、全量 6972 通过，B 臂复测最终交付 8/18（R15 13/18），但最终样本新检查 0 次主动命中，失败仍来自既有事实/状态/must_not/结构门与 ferry ch6 终章审计连续 invalid_json；开发期中断试跑曾触发持有人冲突（含真实重复取交与三类误报，已收窄规则），精确率/召回率仍待验证。R16 B 下降不归因于新规则也不构成改进证据；对白审计仍偏宽（0 high），真人盲评仍未进行，下一轮优先审计 JSON 稳定性与旧门不确定判定。随后收到一份 Codex AI 辅助盲评（评的是 R15 B vs R14 B，非真人）：R15 34.67 vs R14 33.67、偏好 3:0，但对白自然度与终章完成度均分持平、结尾维度反低；且报告混入 R13 旧包结尾并有多处跨稿/跨故事误引，不是干净盲评，只能作弱辅助信号。其抓到的 R15 darkroom ch6 重复收束已被 R16 `no_closure_repeat` 覆盖；R15 belltower ch6“填完了”与“姓名那栏空着、照片也没贴”同段矛盾为自动门漏检新问题，列入 Round17；真人盲评仍未进行。Round 17 已落地两项 P0（审计 JSON 漏闭括号无损修复 + 表单完成声明与空栏矛盾检测）；定向 211、全量 6974 通过，CI success；R17 B 审计 18/18 reviewed、结构 18/18、连续性 13/18、物件 18/18、对白 18/18、终章门 1/3（ferry 通过），但两项新检查在最终 B 均 0 触发，最终交付 7/18（R16 8/18），失败主因为旧事实 uncertain/证据未定位、母题超限与 2 章 ending_action 越界，成本与重试上升；不能宣称最终交付改善，真人盲评仍待安排。随后收到同一 R15 包的第二份 GPT-6 AI 辅助盲评（非真人）：R14 30.00 vs R15 29.33（与 Codex 胜负相反）、R15 偏好 2:1；对白均分持平、终章偏低；两份 AI 均未确认 R15 改善；GPT-6 回查出更多 R17 自动门未覆盖的状态/时间/物件矛盾（R14 暗房医院口供与显影液、R14 雨夜班次与旧表、R15 钟楼报考/钥匙/铜锤、R14 钟楼时间/怀表转手），列 Round18 扩展候选；仍需真人在干净上下文盲评，未扩网格。Round 18 落地旧事实门降噪（引号归一化、`not_referenced` 扩展、custody 别名/转交/收置/销毁与 location 位移确定性更新）、显性矛盾四类扩展（材料/口供/时间线/物件转手）与终章余韵边界（≤30 字短余韵，长尾声仍失败）；定向 218、全量 6981 通过，CI success；90 章校准命中 9 条、R17 事实失败 5 章回放 5/5 通过。R18 B 最终交付 11/18（R17 7/18）、事实连续性 17/18（R17 13）、终章门 2/3（R17 1/3）、事实确定性更新生产命中 7 章（R17 1）、整章重试 9→6、calls/tokens -13%/-17.5%、正文 -13.3%；但新显性矛盾规则生产 0 命中，残余失败来自旧时间粒度 `fact_uncertain`、烧毁记录本未出现的 `irreversible_state_uncertain`、暗房钥匙链式转交被 `object_repeat_action` 判重、ferry 长尾声返修未改正文及母题超限 3 章；独立采样且文本更短，不能将 7/18→11/18 全归因于代码或宣称文学质量改善；对白审计仍偏宽（0 high），真人盲评仍待安排。Round 19 收窄了 R18 暴露的三个旧门误报（时间粒度、烧毁物未出现、链式转手）及基准发现的跨材料/隐式交接/地点限定误报，定向 222、全量 6985 通过、CI success；新领域合成核心集 35 例 precision/recall 1.0、困难改写 0/6（合并召回 66.7%）、自然语料 8.6M 字同章规则 0 命中、历史 246 文件仅 2 已知真阳性、R18 残余回放 3/3 清除；但未新增 B 臂/故事/模型/seed 或真人盲评，核心基准为作者构造自动标签，本轮代码只做离线回放/合成验证，不能把 R18 的 11/18 或核心集 100% 当作开放域平台能力证明。Round 20 新增语义裁判原型（advisory、无默认阻断）与人工/盲评材料包：新模型 Zhipu GLM-4-Flash 在 41 例作者自动标签基准上 recall 94.4%、困难改写 6/6，但 FP 18、precision 48.6%、FPR 78.3%，第二轮复核未纠正；留出 seed202/303（Round12 旧合同 36 章）中 seed202 AI 预标 5 条候选作者复查均疑似误报（非人工标签）；确定性与语义并集覆盖 18/18 正例但会送入 18 个 FP，因此语义裁判暂只适合人工前筛，不能进阻断链路。已备好 36 章人工标注包（空白标签+隔离 AI 预标）与 R18/R17 匿名盲评包（9 文件，映射外置），但**尚无真人标签、真人盲评或更强模型验证**；语义裁判原型合入后定向 226、全量 6989 通过、CI success（advisory、默认不阻断）；需要负责人实际安排真人完成人工标注与盲评，才能回答平台泛化能力。

### Round 21：B 站视频观点对照与 AI 多模型双向盲评（2026-12-29，未发版）

- **B 站视频 BV1EVSpziE67 逐条对照**（本地证据 `docs/evidence/round21-ai-blind-review-20261229/bilibili_video_vs_current_status.md`）：完整读取 485 段机器转写 + 高赞评论，对照 R13–R20。结论：去 AI 味表层规则、事实/物件/终章一致性有工程改善，但视频核心的“均摊匠气/无作者重点”“饺子醋/作者偏爱/活人感”“为何感/刻意展示设定”“每 2000 字展示体”“留白不足/OOC 与具体意外”仍**未解决或未度量**；不能把 R18 自动交付 11/18（R17 7/18）当作文学质量证明。
- **AI 多模型双向盲评**（本地证据 `docs/evidence/round21-ai-blind-review-20261229/ai_blind_review_report.md`）：用 R20 匿名包（R18 B vs R17 B, seed101）跑 DeepSeek v4.1-flash（与生成同族）、OpenRouter free NVIDIA Nemotron 3.5 Super VL、Zhipu GLM-4-Flash × 3 故事 × 2 顺序（稿一/稿二互换）= 18 次。**不是真人评审。** 结果：DeepSeek 6/6 选第一位置、Nemotron 4/5；两者故事级偏好 3/3、2/3 翻转，可比维度胜者 35/35、21/21 全部翻转；Zhipu 是唯一顺序较稳者（ferry 稳定 R17、darkroom 稳定 R18、belltower 不确定），但内容引文仅 55.9% 有效、`pov_control` 5/6 缺失且多模板占位，只能算弱信号。18 次严格票数 R18 8 : R17 8 : 不确定 2 是反平衡假象，**没有 AI 共识**；长度偏差未观察到（选更长稿 50%，p=1.0）。结论：**AI 盲评不能直接替代真人判文学胜负，只能提供批评线索/前筛；双向顺序、短逐字引文、更强且非同族模型、合规校验与少量真人锚点缺一不可。** 本轮无 tracked 代码改动、未新增默认链路 B 臂。

### Round 22a：AI 评审校准 v2（单稿锚定 + 分维短上下文；2026-12-29，未发版）

- **单稿锚定 1–5 分**（每次只看一稿，无稿一/稿二位置）：便宜档 4 模型 × 3 故事 × 2 版本 × 2 重复 = 48 次全部完成——DeepSeek V4.1 Flash Eco（OpenDesign 中国站 0.27×）、DeepSeek V4.1 Flash 1214（0.42×）、HY4 Flash（1×）、Zhipu GLM-4-Flash。Eco/1214/HY4 引文有效率 93.8%/91.0%/96.5%、重测完全一致 95.8%/98.6%/86.1%、±1 分内 100%；Zhipu 引文 76.4%、分数严重膨胀（均值 4.46/5、70 个 5 分、0 个 1–2 分），仅作弱参照。
- **结果**：没有一致结论——ferry 上 Eco/1214 偏 R17、HY4/Zhipu 不稳定；darkroom 3/4 偏 R18 但 DeepSeek 差值仅 +0.04（基本持平）、Zhipu +0.36 且分数膨胀；belltower Eco/1214 tie、HY4 偏 R17、Zhipu 偏 R18；286 个故事×维度比较中 225 个（78.7%）tie，R17 更高 37、R18 更高 24。**单稿设计消除了成对位置偏差，但未给出“R18 文学更好/更差”的可靠结论**；仍需 1 名真人锚点校准绝对分尺度。
- **分维短上下文成对对照**（ferry，2 维 × 4 模型 × 双向 = 16 次）：**8/8 模型×维度对全部翻转**；6 对总选第一位置、2 对（Zhipu）总选第二位置。缩短上下文/拆维度没有消除位置偏差；**成对 AI 盲评暂不再投入**。
- **OpenDesign 接入与额度**：新密钥是中国站密钥，正确端点 `https://api.opendesign.cn/v1`（国际站 401）；已写入 Windows User 环境变量 `OPENDESIGN_API_KEY`/`OPENDESIGN_BASE_URL`（不回显/不入库/不提交）；`thinking: disabled` 可关闭 DeepSeek/HY4 reasoning。Go 额度最耐用：DeepSeek V4.1 Flash Eco 0.27×（7 天预估 266,933 请求/月 $220）> Flash 1214 0.42×（173,333/$140）> Flash 0.5×（145,600/$120）；HY4 1×（3,920/$60）约耗 Eco 3.7 倍额度；Kimi K3.1 Pro/K3.2 已停用（本次烧额度主因）。
- 人工作为锚点包已备好（《雨夜渡口》甲/乙 + 6 题，约 20 分钟，映射隐藏）：`docs/evidence/round22-ai-review-calibration-20261229/human_anchor/anchor_packet.md`；**尚未作答/解码**。报告：`docs/evidence/round22-ai-review-calibration-20261229/ai_review_calibration_report.md`。

### Round 24–26：参考书优先（2026-12-29，未发版）

- **R24 受控 A/B**（`docs/evidence/round24-reference-style-ab-20261229/`）：同一模型/同一新故事，仅换参考书——《大奉打更人》vs《剑来》。输出句长 20.1 vs 29.7、语气词/千字 4.2 vs 1.6，分别跟着参考书档案走；把旧固定约束设为优先时，《剑来》句长 29.7→19.0、感叹号 0.8→0，证明固定规则会压平参考书特征。
- **R25 三篇参考书优先成品**（`docs/evidence/round25-reference-stories-20261229/`）：系统流→大奉、都市恋爱→青梅、修仙重生→凡人，各 6 章、合计约 6.02 万字；三篇分别向各自参考书的句长/对白/语气词/感叹号密度靠拢（R23 固定提示版作为对照）。参考书只在本机做统计/短片段提示，未复制书正文入库。
- **R26 代码落地**：`prompts.py` 在有 `style_profile` 时改用【参考书优先（文风裁决）】——参考书档案/叙事档案/风格/片段为主，通用“去 AI 腔/短应答≤4字≤1/3/无意义语气词不成段/少感叹号/少四字格/禁段尾升华”等降为参考书无相应习惯时的兜底；`build_user_prompt` 对白工艺同样分流；`engine.py` 生成/重生成两处传入 `style_profile`。**无参考书项目提示词逐字不变**（新增 4 测试覆盖）。风格门禁/节奏改写/定向返修已有部分按档案分位推导；剩余对话类全局阈值仍待继续收口。

### Round 27：参考书优先端到端验证与剩余冲突收口（2026-12-29，未发版）

- **蒸馏档案附带参考片段**：`build_reference_profile` 新增 `style_excerpts`（清洗后语料确定性取开场 + 对白/叙述短片段，≤4 段×700 字），`_profile_block` 渲染【参考书片段（只体会语感，不照抄）】；旧 profile 无该键时兼容。
- **降级题材基调/方法块**：有 `style_profile` 时 `build_system_prompt` 不再注入 `tone_block`/`method_pack_block`（如“笑点主要长在叙述里，不靠堆对白”）；无参考书时行为不变。
- **端到端验证**（`docs/evidence/round27-reference-e2e-20261229/`）：隔离项目 + 参考书《大奉打更人》前 300 真实章 + 产品默认 `generate_next_segment`。107 个 3000 字切块时阈值是参考书派生的 `chapter_p25=0.174 / 段数 68.0`（`fallback_used=false`；`chapters=560` 是 14 章滑窗样本行数，不是全局回退），ch2 因对白 0.154<0.174 被重写；换 300 整章后放宽到 `0.2188 / 57.75`；加片段 + 降级 tone/method 后 ch1：句长 30.8→22.7（参考 19.7）、对白 27.8%→41.6%、感叹 0→0.3/千字、无重写。仍非精确复刻，且本次旁路叙事蒸馏（`style_narrative` 空）。
- 新增 3 个测试（片段确定性/渲染/降级 tone/method）；`tests/test_reference_first_prompt.py` 共 7 个。剩余：完整叙事蒸馏、更多默认 craft 块审计、连续性门时间判定、`style_excerpts` 脱敏/开关。

### Round 28：旧叙事蒸馏 E2E、ch2 阈值来源与连续性时间门修正（2026-12-29，未发版；已由 Round 29 新全本分析取代）

- **真实叙事蒸馏跑通（balanced）**：隔离项目 + 参考书前 300 整章（1,596,968 字）+ 产品默认 `generate_next_segment`，不 monkeypatch。run 1 `success`，30 章、594 条规则、拒绝 80 条、316.66s；full 档未跑（全书 5.1M 字，工具原始估算 281min）。
- **ch2 未被全局阈值改写**：`gate_limits` 为参考书派生（`reference_novels=[1]`、`fallback_used=false`），对白硬下限 21.88%、段数下限 57.75；ch2 对白 40.4%、段数 72，两项未触发。ch2 重写 1 轮的唯一原因是幽默密度门（参考书 `笑点=0.37/千字` 的 50%），重写后仍 0.0（`no_gain`），候选仍落库；其理由文本仍硬编码“不要靠堆对白”，与参考书幽默规则冲突。
- **阈值来源更正**：`chapters=560` 是参考书 40 个连续 14 章滑窗的样本行数（有重叠），不是“回退全局 560 章档案”；107 个 3000 字切块复现 `fallback_used=false`、`chapter_p25=0.174`、段数 68.0（目标 3000 折算 51.0），仍是参考书派生、但切块口径偏严。R27 QA/报告与 README/CHANGELOG 已更正。
- **连续性时间门**（`backend/app/generation/continuity_guard.py`）：修复“第二天/次日凌晨”被误报“章内时间倒退（14:00→01:45）”；按段推 effective day，跨天跳过、同日/当天凌晨仍报。新增 4 测试；`test_continuity_guard.py` 38 passed，定向 8 文件 152 passed。R28 ch2 无 high 时间冲突（有 1 条 medium 章界地点），成功落库。提交 `c9e884a`。
- **完整叙事的文风副作用**：R28 ch1 句长 27.3 / 对白 31.6% / 感叹 0.0 / 语气词 1.7，对比 R27 无叙事档案的 22.7 / 41.6% / 0.3 / 3.2（非受控 A/B）。机制：完整叙事激活【语感硬指标】，`prose_contract.extract_targets` 从第一块取对白 17.7%（合同 14–22%，与硬下限 21.88% 仅剩 0.12pp 交集），`compact=True` 又隐藏 profile 的“句长 19.7 / 对白 24%”，只留 30.6/30.4 锚。另：反向禁忌“参考作者从不使用”与语料不符（“随即”前 300 章用 5 次、“然而”62 次），ch1 因此被重写。列为下一轮修复。

### Round 29：镜头档案实验（narrative_lens，非蒸馏引擎）E2E 与预检接线（2026-12-29，未发版）

- **改走新管线**：当前代码里新全本分析为 `kind="narrative_lens"`（`app/eval/` 自适应管线：全本信号扫描 + 高信号章模式卡/镜头 + 成对验证 + 门禁），不再跑旧 `kind="narrative"` 594 条规则。full 档扫描本轮参考书 300 章（1,596,968 字；不是全书 5.1M），**130.91s / 23 次调用 / 73,701+13,483 tokens**，产出 **20 张模式卡 + 5 个候选镜头**；5 个镜头均被门禁拒绝（active=0），prompt 只注入 8 张模式卡。
- **接入预检**：旧 `_require_distill_ready` 只认 `style_narrative`，新镜头档案单独跑完会被挡。新增 `lens_profile_ready()`（指纹匹配 + 模式卡/active 镜头），预检旧档案优先、其次新档案；+2 测试。
- **E2E**（无 `style_narrative`，仅 `style_profile` + 新镜头档案）：ch1 3,538 字 / 对白 36.5% / 句长 22.7 / 感叹 0.0 / 语气词 4.0，**0 重写**；ch2 2,700 字 / 对白 42.8% / 句长 23.7 / 感叹 0.0 / 语气词 4.4，**2 轮重写**（参考书派生：极短对白 4.4%、段数 57.75），最终 `style_gate` passed、无 continuity 冲突、成功落库。新管线让 ch1 回到 R27 的短句水平，不再像旧 R28 被 594 规则 + prose contract 拉到 27.3 字。
- **时间门二次修复**：首次 ch2 的引号内未来约定“两点，我准时到”被当成当前 02:00，触发 14:00→02:00 误报；新增 `_in_quoted_future_plan()` 排除未来约定，`三点到了` 当前陈述仍参与；`test_continuity_guard.py` 39 passed，同库重跑 ch2 成功。另发现 `render_lens_block` 在 0 active 镜头时仍写“至少用下面 2 个镜头自检”（实际只有模式卡），列下一轮。

### Round 30：蒸馏引擎 Phase 0 与 300 章真实 pilot（2026-12-29，未发版）

- **Phase 0 代码（`2094da5`）**：修 `POST /api/novels/{id}/process` 的 `queued` 卡死（`queued` 可执行、仅 `running` 跳过）；`process_in_background` 用 `usage_scope(source=corpus_pipeline:<nid>)` 并把 calls/tokens/耗时写回 `pipeline_json`；生成预检接受新引擎（pipeline done + active 书级规则卡）；新增 3 测试。
- **真实 pilot**（大奉前 300 章，`deepseek-v4.1-flash-1214`）：`corpus_pipeline` **300.81s / 72 次调用 / 374,086 tokens**，产出 **71 张规则卡（44 active）+ 16 场景类型 + 45 条归纳规则**；无旧 narrative/lens，两章 E2E 均通过：ch1 3,723 字/对白 27.7%/句长 24.8/0 重写；ch2 2,684 字/对白 44.6%/句长 21.9/1 重写（改善）。system 3,843–3,876 字符（旧 R28 10,337）。另见 `docs/QA-round30-corpus-engine-pilot-2026-12-29.md`。
- **待修**：部分新卡文案被清洗成病句（`场景切换用或独立成行`、`不要停在式总结句上`）；active 仅 11 维；场景类型嵌套过细；旧 `_style_narrative` WARN 噪声；项目1 ch2 的 `plot_continuity` 阻断需复核；金额成本需配置单价。旧蒸馏代码仍未删，迁移按 `docs/research/distillation-migration-plan-2026-12-29.md` 分阶段推进。

### Round 31：蒸馏引擎 pilot 问题 follow-up（2026-12-29，未发版）

- **规则卡清洗不再制造病句**（`style/rule_induction.py`）：仅标点引号（`“……”`）保留；含文字/专名的示例引号替换为 `“……”` 占位，不再删空；`用“外婆的擀面杖”式比喻` 不再变 `用式比喻`。新增单测断言。
- **新引擎项目旧档 WARN 降噪**：`project_narrative` / `project_narrative_safe` 加 `quiet`；`_style_narrative` 在项目无旧 `style_narrative` 时静默；旧档项目仍保留 WARN。
- 定向 5 文件 **32 passed**；全量门禁 **tests=7006 failures=0 errors=0 skipped=0，1349.110s（22m29s）**；提交 `d9d7b10`，CI `52490958441` success。本轮未重跑真实引擎，卡片修复由单测锁住、下轮 pilot 验证。

### Round 32：修复后 300 章重跑 + Phase 1 guardrails A/B（2026-12-29，未发版）

- **重跑验证**：300 章、280.72s / 70 次调用 / 367,575 tokens；68 卡（37 active / 17 场景 / 45 归纳规则 / 20 passed）；active 12 维（新增段落编排、潜台词）；卡文案 **0 条残句**；旧档 WARN **0 次**；两章均落库、无 high 连续性冲突（无 guardrail ch2 1 条 medium 章界地点）。
- **Phase 1 guardrails**（`b599aab`）：新增 `style/guardrails.py`，确定性计算笑点/纯对白/短句/标点/情绪基线，仅新引擎项目注入；不复制旧硬配额合同；+3 测试。
- **A/B（同批卡片，每臂 n=1）**：无 guardrail——ch1 2,613 字/对白 11.6%/style_gate false；ch2 3,828 字/对白 32.2%/false（段数 57<57.75）。有 guardrail——ch1 2,732 字/对白 21.6%/false（差 0.28pp）；ch2 3,581 字/对白 49.7%/true、0 冲突。方向看似改善但随机性大，**质量对齐未达成**；两臂 top-8 仅 1 张对白卡，下一步加检索维度配额。
- **CI 回归修复**（`ee0c23c`）：重生成路径 guardrails/`_archive_rhythm` 的无界 `novel_chunks` 读取改为按章号有界抽样（≤300/≤120 章），SQL 守卫测试通过；全量门禁 **tests=7009**（24m08s），CI `52505331578` success。

### Round 33：检索维度配额 + 2 书 × 2 故事 × 2 章/臂 A/B（2026-12-29，未发版）

- **检索维度最低配额**（`4c0b269`）：`对白风格≥2、人物描写≥1、节奏控制≥1`；BM25 后从末尾替换超配额的非 manual 卡；+1 测试。
- **A/B（8 cell / 16 章目标）**：大奉、剑来各 300 章重新跑 `corpus_pipeline`（大奉 264.7s/67 次/326,792 tokens/70 卡 28 active；剑来 306.25s/70 次/352,031 tokens/70 卡 21 active；两本 0 残句）。× 2 故事（都市系统、修仙重生）× 2 章 × 2 臂：
  - plain：8/8 落库、7/8 style_gate pass、0 high 连续性冲突；对白 28.4–41.9% 全过下限（R32 无配额时 ch1 仅 11.6%）。
  - guard：6/8 落库（2 个 ch2 high 连续性：时间 `04:20→01:01`、跨章事实冲突）、保存中 4/6 pass；对白 28.4–42.7%。
  - 每格 n=1、引擎产物跨次随机大（大奉 R32 37 active/12 维→R33 28 active/10 维）；**不能判定 guardrail 因果**。
- **gate 边界复核**：段数 57/45 都恰差 0.75 段，prompt 原本没有段数下限（旧 prose contract 才有）；已在 guardrail 块追加“自然段至少 ceil(min) 段；对白≥X%”硬门禁行（A/B 后加，未复测）。时间/plot 连续性失败证据截断，需保存失败候选正文复核。全量门禁 **tests=7010**（22m45s），CI `52516173551` success。

### Round 34：冻结引擎快照 A/B、硬门禁复测与连续性误报诊断（2026-12-29，未发版）

- **冻结快照**：从 R33 证据重建大奉/剑来 `corpus_pipeline` 产物（70 卡/28 active/18 场景；70 卡/21 active/15 场景，逐条一致），消除每次重跑引擎的快照噪声。
- **硬门禁有效**：guard 臂 17/17 落库章节全部满足段数下限并过 style gate；plain 臂 15 个落库章节中 3 次段数失败（57/45/45，恰差 0.75）、2 次极短纯对白、1 次对白占比失败，10/15 过 gate。
- **时间误报修复**（`ba30d9b`）：`07:00→06:30`、`07:30→07:00`、`07:30→05:50` 来自“差不多六点半”“要是干到七点半”“苏晴约的七点”等计划/假设/约定句；同一失败候选复检 **high=0**，r2 剑来 guard 同格 4 章全过。跨章“今天/次日”误报补进 COMPARE/DEFEND 日期推进提示，r3 大奉 guard 同格 4/4 通过。
- **诊断留痕**：阻断异常保留候选正文/完整证据（不进 422 JSON）；时间证据取钟点所在句并带前锚点；plot 冲突保留双方原文/段号/offset。
- **当前代码 guard 组合**（r2 剑来 guard + r3 大奉 guard）8/8 落库、8/8 过 gate、0 阻断；r2 plain 8/8 落库、6/8 过 gate。但为自适应复跑、非单次随机 A/B，**仍不切默认/不删旧 `narrative`**。
- **消耗**：R34 36 章生成共 4,133,447 tokens / 1,177 次调用（~115k tokens/章、~33 次/章）；两本 300 章蒸馏合计 678,823 tokens。消耗大头在生成链；`cost_cny` 全为 0.0（本次未计价，不能当免费）。代码 CI `52530406176` **success**；全量门禁 **tests=7014**（24m54s）。

### Round 35：最终提交上的 2 次重复完整 A/B（2026-12-29，未发版）

- **基线 `4a9b4dc`**：冻结 R33 快照，2 书 × 2 故事 × 2 章 × 2 臂 × 2 重复 = **32 章**。
- **结果**：**32/32 落库、0 连续性/审校阻断**；style gate **27/32**（plain 14/16、guard 13/16）。5 个失败全部含段数 57/45（57、57、45、45、45），其中 2 章同时极短纯对白 10.5%/8.9%。
- **根因**：`ensure_min_paragraphs` 把 57.75/45.75 先 `int()` 成 57/45，确定性兜底停住后闸门仍按小数判失败；模拟向上取整后 3/5 立即过 gate。
- **决定**：**不进入 Phase 2**；guard 未优于 plain，段数 bug 修复后需在 `d5f70f2` 上复验，并单独处理极短纯对白。
- 消耗：32 章 3,615,933 tokens / 1,055 次调用（guard 1,784,500 / 526 次，plain 1,831,433 / 529 次）；长度中位 guard 2,860 vs plain 3,260，>3600 分别 5/16、3/16。

### Round 36：段数取整、审校可观测性、事实前置与调用画像（2026-12-29，未发版）

- **段数修复**（`d5f70f2`）：`ensure_min_paragraphs` 向上取整（57.75→58、45.75→46）；R35 保存正文模拟 3/5 失败章过 gate，剩余 2 章是极短纯对白。
- **审校可观测性**：`ComparisonIncomplete` 带安全分类（timeout/rate_limit/invalid_response/...）、尝试次数、retryable；不存原始报错/正文；不额外重试。
- **事实/时间前置**：新增 `written_continuity_brief`，把已写台账事实 + 最后一章结尾 + 时间推进规则注入章纲起草与全书/状态先行大纲。
- **长度评估**：R35 8/32 >3600、1/32 >4800；启用硬闸会多一轮压缩/重写且与 2026-12-04「整章不卡字数」冲突，**暂不启用**。
- **调用画像**：大奉 guard 2 章 69 次/203,490 tokens（生成主链 65 次/196,374）；top 为 plot_fulfillment 37.3k、plot_design 32.0k、chapter_state 29.7k、attribution_fix 21.3k；后台素材调研 4 次/7.1k。已加 `chapter_state.attach` 同版本幂等。
- 验证：定向 20 文件 **445 passed**（38.848s）；代码提交 `d5f70f2`，CI `52547335478` **success**；全量门禁 **tests=7025**（24m26s）。

### Round 37：极短纯对白硬门禁（2026-12-30，未发版）

- **提示补口径**（`079a6d5`）：guardrail 硬门禁行增加「极短纯对白段（整段只有 ≤4 字引语）占比 ≤ 4.4%，不得连续 3 段、六段内不得出现 3 次」；数值取运行时判罚带，作者豁免不写。
- **确定性兜底修复**：`_merge_generated_dialogue` 原先「判罚带带 policy 就不并段」⇒ 新引擎永远只能靠模型重写；现改为「无硬超限仍不并；硬超限时必须并，但不并两段纯对白（保说话人归属）」；`split_dialogue_turns` 后再并一次。
- **最终段数幂等兜底**：补段后仍会被去 AI 味/复述/剧情返修吃掉（46→45）；在 `plot_fulfillment.finish` 前再补一次，已达标零成本。
- **验证**：离线模拟 2 失败章 7.8%→4.08%、11.9%→3.7%（gate ✓、未并两段对白）；端到端大奉×修仙 guard 2/2（merged=3，7.4%→3.9%、6.4%→3.8%）、剑来×修仙 guard 2/2、回归格 2/2（ch1 44→46 补段生效）。
- 定向 21 文件 **399 passed**（31.591s）；CI `52563559071` **success**；全量门禁 **tests=7031**（26m07s）。仍不切默认，第 2 轮跑完整 A/B 与新旧对照。

### Round 38：门禁与 AI 腔降级为「只记录」，不再整章重写（2026-12-30，未发版）

- **用户反馈**：门禁太严，读着不像 AI 的稿子被拦下重修后反而 AI 味出现；早期三篇长篇“怎么改都不烧心”，新生成的修仙/恋爱文反而自然。
- **量化旧门禁**（只读真实库）：项目 6（64 章，旧 `style_narrative`）里 60 章有 **35 章 gate 失败、24 章触发整章重写**，违规项是旧 13 项文风指纹（短句占比 23、段长均值 17、句长 CV 14…）。
- **默认关闭两个整章重写入口**（`2a0418f`）：`rewrite_on_style_gate=False`、`rewrite_on_ai_flavor=False`；门禁失败与 AI 腔只记录，结构项继续由补段/并段/定向补白兜底；deslop 定向改句保留。
- **告警与重写解耦**（`641640e`）：关掉重写后告警不能一起消失；`rewrite_info` 仍 `alert=True`，`rewritten_chars=None`、`rounds=[]`、`rewrite_disabled=True`。
- **证据**：legacy 臂有 1 章因「段数 55<57.75」整章重写，句长 27.70→23.91、段数 55→66；新默认走确定性补段。8 章 A/B 两臂 `implicit_ai_detection` 全 0.0、gate 全过，自动指标测不出 AI 味差异——问题更可能来自旧路径项目。
- 定向 21 文件 **354 passed**；全量门禁 **tests=7032**（19m58s）；CI `52578197865` **success**。

### Round 39：旧项目盲评（2026-12-30，未发版）

- 项目 6《本群禁止飞升》两章（第13、20 章，历史 gate 失败且触发过 2 轮重写）做匿名 A/B/C 盲评：每章三份 = 历史原稿 / 旧行为重写 / 新默认重写。
- 结果：**「烧心」两章都选新默认（default）**；「自然」第13章选旧行为、第20章两份都不自然；**历史原稿两章全败**。
- 限定：第13章旧行为因原文超长跳过整章重写，两臂都未真重写，不能归因于「重写」；第20章是真对比（旧行为重写 1 轮后段数 213→111、句长 14.5→18.0、CV 0.581→0.882，被评不自然）。
- 下一步：保持降级不回滚；「自然度」应针对句长/短句，而不是整章重写；旧路径提示层本身仍有 AI 味，根治靠切新引擎（Phase 2）。

### Round 40：Phase 2 第一步——向导默认改用新引擎分析（2026-12-30，未发版）

- **向导默认不再跑旧叙事蒸馏**（`b3b12f0`）：`_q_distill` 新增推荐项「使用参考书分析结果」，`default = DISTILL_REUSE`；旧档位保留为高级选项，显式选才跑旧 `narrative`。
- **提交后说明新引擎状态**：新增 `_engine_ready_note`，就绪/运行中/失败/无参考书四种状态分别提示，避免作者点生成才撞 409。
- 前端零改动即可生效（向导卡片 options/default 由后端驱动）；旧档位仍可用，不是回退默认。
- 验证：定向 15 文件 **242 passed**（8.377s）；CI `52595082924` success；全量门禁 **tests=7037**（15m07s）。
- Phase 2 剩余：前端工作台按钮/进度接新引擎、老项目回填、旧入口 deprecated、旧能力（forbidden/humor/L2/规划）评估、真实盲评复验。

### Round 42：前端工作台切新引擎（去掉默认档位）+ 旧引擎能力差距（2026-12-30，未发版）

- **后端项目级 API**（`37ceb46`）：`GET /projects/{id}/style-engine/status`（每本参考书 pipeline 状态/卡数/场景类型/`engine_ready`）、`POST /projects/{id}/style-engine/run`（触发分析，可单本/`force`）。
- **前端工作台重建**：步骤①主按钮改为「保存并开始分析参考书」，新增每本书的分析状态卡；旧「提炼档位」整块收进「旧版文风提炼（高级 · 仅在需要旧文风档案 / L2 人物声纹时展开）」折叠，回滚可用。
- **能力差距**：旧引擎仍独有 6 项（594 规则、prose contract、L2 人物/声纹、forbidden、humor 手法、plot_structure）；文风写法可切新引擎，但这 6 项未迁移，**现在不能删旧引擎**。清单见 `docs/evidence/round42-style-engine-ui-20261230/capability_gap.md`。
- 验证：后端 8 条新 API 测试 + 定向 137 passed；前端 vue-tsc/vitest 628 条/build 全过；全量门禁 **tests=7046**（24m01s）；CI `52604638223` success。

### Round 43：补 L2 人物/声纹（2026-12-30，未发版）

- **查证**：声纹卡基础设施已存在且不依赖旧档（`voice_cards.py` 从 `NovelChunk` 抽台词建 `StyleVoiceCard`，生成时 `_voice_card_block` 已注入）。
- **补缺口**（`b8a3ce9`）：把声纹卡接进 `corpus_pipeline` 第 8 步——参考书分析完成前自动建卡（幂等、失败不阻断）；状态接口与前端分析卡透出「声纹卡 N 张」。
- 验证：新增 3 条测试；定向 8 文件 127 passed；前端 typecheck/build 通过；全量门禁 **tests=7049**（28m38s）；CI `52613649061` success。
- 仍差：参考书人物性格/背景档案、人物映射质量（参考角色与项目角色不同名时映射为空）。

### Round 44：补 L2 人物写作档案（2026-12-30，未发版）

- **查证**：人物档案抽取/渲染基建已存在（`character_profile.py` 六字段 + `render_character_profile`，抽取 `narrative._extract_character_profiles`），只绑在旧 `style_narrative` 上。
- **补齐**（`4566d92`）：新表 `StyleCharacterProfile`（书级、跨项目复用，**不写旧 `style_narrative`**）；`character_profile_store.py` 自动建档案（复用旧抽取，每角色 1 次调用、最多 6 个）+ 按「项目人物同名」渲染注入；`corpus_pipeline` 第 9 步自动生成；状态接口/前端显示「人物档案 N 份」。
- 验证：新增 7 条测试；定向 11 文件 **191 passed**；前端 typecheck/build 通过；全量门禁 **tests=7057**（28m03s）；CI `52622492645` success。
- 仍差：同名映射依赖（不同名不注入，需人物映射 UI）、每本约 +6 次调用成本。

### Round 45：新流程真实跑一次（上传 → 分析 → 生成）（2026-12-30，未发版）

- **真实跑通**：副本库（真实库只读）→《云边有个小卖部》(16 章/14.1 万字)→ `corpus_pipeline` **290.3s**（87 active 卡 / 13 场景 / 8 声纹卡 / 6 人物档案，`engine_ready=True`）→ 项目生成 2 章（ch1 2890 字/51 段/对白 0.388/仅段数未达标；ch2 3385 字/71 段/0.399/gate 通过；均未重写）。
- **修掉两个真实跑才暴露的问题**（`1f6aba9`）：
  1. **人物档案六字段全空**（旧引擎同样）——旧 `normalize` 的严格 `claims` 路径丢弃模型直出的六字段；改为非严格分支直取 + 标注 `model_claimed_unverified` + 自写渲染；
  2. **新引擎项目命中旧 `style_distills` 库**——`_style_narrative` 在 `corpus_engine_ready` 且无旧档时直接返回 `None`，旧叙事档案块不再混入。
- 验证：真实重建 6 份档案全字段非空（渲染 1443 字）；两章 prompt 均含声纹块与人物档案块；定向 11 文件 **192 passed**；全量门禁 **tests=7063**（26m38s）；CI `52638027288` success。
- 仍差：档案放宽为「模型归纳」（已标注）、ch1 段数波动只记录、pipeline 模型调用未计量、人物映射 UI。

### Round 46：镜头档案 + 章纲结构参考（书级迁移，改进版）（2026-12-30，未发版）

- **迁移两块旧档独有能力，但不照搬旧实现**（`b923f9c`）：
  - 镜头：旧项目级 → 新**书级** `StyleNarrativeLens`；去掉离线成对验证（旧 fast 档 16 次/本 → **4 次/本**），改「生成后按失败信号更新胜率、`usage>=5 且 win_rate<0.35` 自动 retired」的在线进化；不写仓库注册表、不存原文例子、按章动态渲染 2 镜头 + 3 模式卡。
  - 结构：旧自由文本三维规则（需专名表脱敏）→ 新**确定性统计**（`story_map` 标签，零调用）+ **1 次结构化编排卡**（场景类型/节拍/钩子/伏笔跨度，禁专名）。
- 真实 E2E：pipeline **308.1s**（R45 基线 290.3s，+17.8s；+5 次调用/本）；3 镜头 / 8 模式卡 / 5 编排卡 / 4 行结构统计；两章 gate 均通过、prompt 均含镜头块。
- E2E 发现并修掉「项目 overlay 把第 2 段镜头块降级成只剩名字」的缺陷（overlay 仍走书级渲染）。
- 验证：定向 16 文件 **258 passed**；前端 typecheck/build 通过；全量门禁 **tests=7085**（26m39s）；CI `52687299338` success。
- 仍差：镜头冷启动无离线验证、结构统计长书稳定性待观察、forbidden/humor 手法未迁移。

### Round 47：跨章审校降级 + 镜头排序保底 + forbidden/humor 接卡（2026-12-30，未发版）

- **修跨章审校丢整章**（`72fdb36`）：`prior` 定位失败先重试一次；仍失败且可重试时默认降级记录 `continuity_unconfirmed` 并放行（`settings.continuity_incomplete_degrade=True`），非可重试错误仍阻断。R46 观察到的约 20% 失败率预期消除。
- **修镜头排序**：未用镜头 0.45、已用未满 5 次保底 0.5，修复「一失败就被未用镜头挤掉」。
- **forbidden 迁移**：新表 `StyleForbidden`；pipeline 抽 3 章一次调用，真实 E2E 产出 **4 维 32 条**；生成侧 `_style_forbidden` 统一 RAG/同步生成/流式/重生成四处消费点。
- **humor 接卡**：新引擎读书级 `dim=幽默手法` 卡，旧项目仍读旧档。
- 验证：真实 E2E pipeline 388.5s（100 卡 / 3 镜头 / 4 结构卡 / 32 条禁忌）；两章 gate 一过一未过（段数 50）；生成 61 次 / 194,856 tokens；定向 20 文件 **285 passed**；全量门禁 **tests=7102**；CI success。
- 仍差：forbidden 重写轮实战验证、镜头退休长跑、结构参考大纲 A/B、人物映射 UI、pipeline 用量计量。

### Round 48：长跑复核 + forbidden 重写实战 + 结构 A/B + pipeline 计量（2026-12-30，未发版）

- **10 章长跑**：成功 7 章、gate 全过；**镜头退休真实触发**（2 个镜头 usage=5 / win_rate=0.32 → retired）；`comparison_incomplete` 0 次；ch2 连续性硬冲突（时间倒退）丢整章 1/10；ch6/7 网络 DNS 抖动失败。
- **forbidden 重写实战**（真实 provider）：四维 32 条禁忌全部出现在重写提示词；含 7 个禁忌词的草稿重写后 55 字、不再含禁忌词。
- **结构 A/B**：结构块 316 字成功注入规划层；两次节点规划（各 3 节点/4 节拍）差异**不明显**，需扩大样本。
- **pipeline 计量**（`735281d`）：`usage_scope(project_id=0, source="corpus_pipeline:<id>")` + 按来源聚合写回 `pipeline_json.usage`，单测覆盖；长跑用的旧代码尚无真实数字。
- 验证：定向 16 文件 **246 passed**；全量门禁 **tests=7103**（25m05s）；CI success。
- 仍差：人物映射 UI、连续性硬冲突降级策略、镜头退休阈值偏激进（10 章退 2/3）、结构 A/B 样本不足。

### Round 56：forbidden 写库前逐词回查（P0 数据门禁）（2026-12-30，未发版）

- 针对 R55 基线发现的污染（30 个禁忌词里 6 个其实是原文常用词）：**写库前用整本语料逐词回查，出现次数 > 0 即丢弃并记录次数**；`force` 重跑先清旧行，抽取失败/全部被拒也不留旧脏数据；产物带 `payload.verification` 可审计。
- 真实重跑 novel 10：入库 **30 词、0 个在原文出现（precision 100%）**，拒收 4 个假禁忌（`然而` 10、`紧接着` 1、`他知道，` 3、`我告诉你` 1）；对比 R55 的 80% / 6 个错词。
- 附带发现未修：force 重跑已有库会撞 `style_rule_cards` 唯一键（旧 weak 节拍卡未清），验证时临时绕过，列入下一轮。
- 验证：定向 3 文件 **28 passed**；全量门禁 **tests=7106**（26m25s）；CI success。

### Round 57：重跑可靠性 + 规则卡证据门禁 + 人物档案字段级证据（2026-12-30，未发版）

- **修 force 重跑唯一键冲突**：pipeline force 前清掉该书旧书级卡（`manual_` 保留）；已有 30 张旧卡的 novel 10 重跑成功（`card_purge=30`）。
- **P1 规则卡证据门禁**：整本语料回查 `source.evidence`；无证据/不可定位 → `weak`（不进生成），`source.evidence_gate` 留痕；真实验证 active 18 张全部 located（18/18）。
- **P2 人物档案字段级证据**：claims 逐条定位 + 关系人名/经历章号兜底；无依据字段标 `inferred`，渲染加「〔推断〕」；真实验证 23/36 字段有证据。
- forbidden 继续生效：32 词、7 个假禁忌被拒、入库 0 错。
- 验证：真实重跑 68 次调用 / 358,475 tokens；定向 19 文件 **284 passed**；全量门禁 **tests=7115**（25m24s）；CI success。

### Round 58：人物档案扩证据量（推断质量取决于证据量）（2026-12-30，未发版）

- 依据「推断不准是因为信息量不够」：人物档案证据从 **6 章/6K 字/单窗口**扩到 **12 章/18K 字/每章最多 2 窗口/最多 16 窗口**；prompt 最多拼 16 段，并告知模型证据量；新增 `evidence_stats`（提及/覆盖章/窗口/字数/等级）落库并在渲染块显示。
- 真实对照（同一本书、同一模型重建 6 份档案）：**字段 verified 13→17、inferred 13→9**；**程霜、王莺莺六字段全部 verified**（R57 王莺莺只有「身份」verified）；球球行为倾向 18 条、程霜 13 条。
- 成本：6 次调用 / **89,087 tokens**（约 15K tokens/角色）；渲染块 2,097 字。
- 验证：定向 19 文件 **285 passed**；全量门禁 **tests=7116**（25m01s）；CI success。
- 仍差：9/36 字段仍纯推断（身份/关系描述缺 claim）；对高频主角仍是抽样（可做全量出场聚合）；成本上升。

### Round 59：人物深度画像（全量出场 map-reduce + agent 按需提卡）（2026-12-30，未发版）

- **按需独立 job**（`kind=character_deep`）：不阻塞 `corpus_pipeline`；lite 档案立即可用，deep 完成后覆盖；状态接口/前端显示「深度画像 N 份」。
- **用户/agent 可控**：可指定 `characters`、`max_characters`（1–6）、`max_groups`（1–16）；agent 动作目录新增「启动人物深度画像」（确认卡后执行），服务端补全角色/人数/成本预估。
- **map→verify→reduce**：map 只抽「字段+事实+逐字引文+章号」，引文回原文定位后才汇总；字段证据优先用已验证观察（`observed_extracts`），避免 reduce 没给 claims 时字段全变推断。
- **真实验证（修复后）**：刘十三 2 组+reduce，**3 次调用 / 24,865 tokens / 56 条观察通过（1 条被拒）**；身份/说话方式/行为倾向 verified、关系网/关键经历 observed_extracts、性格底线 inferred，状态 `deep_partially_verified`，渲染 648 字。
- **真实验证抓到并修掉**：第一版 reduce 只返回 `fields.claims` 不给正文 → 档案渲染为空；`d938675` 兼容 `fields` 包装 + claims 合并 + 已验证观察兜底字段正文。
- 验证：定向 10 文件 **148 passed**；前端 typecheck/build 通过；全量门禁 **tests=7125**（28m24s）；CI success。
- 仍差：前端角色勾选/按钮、并发 map、深度画像对生成/对话的 A/B、inferred 注入策略。

### Round 61：deep 画像注入预算放大 + A/B 重跑（2026-12-31，未发版）

- **deep 档案注入预算放大**（`c8b1aed`）：每角色 700→**1600 字**、整块 2400→**4800 字**、列表 4→8 条、关系 3→5 人、条目 60→80 字、说话方式 140→240 字；lite 保持原预算。
- **A/B 重跑**（同项目/大纲各 3 章）：deep 组 **gate 3/3**、AI 腔 1/0/1、对白 .274/.429/.292；lite 组 gate 2/3（ch3 段数 46）、AI 腔 2/2/1、对白 .341/.505/.338；prompt 人物档案块 deep **2,109 字** vs lite 1,381 字（+53%）。
- 深度画像本身：2 角色、**6 次调用 / 53,230 tokens / 73 秒**、114 条观察全部通过；A/B 总墙钟 1,291s。
- 验证：定向测试通过；全量门禁 **tests=7127**（14m51s）；CI success。
- 仍差：3 章小样本、无盲评、人物对话场景未测；盲评无优势则 deep 定位为「点名/对话专用」。

### Round 62：人物映射 / 深度画像面板 / 档案可信度 / 镜头退休阈值（2026-12-31，未发版）

- **人物映射**（`7947379`）：`projects.character_map`（JSON）+ `GET/PUT /api/projects/{id}/character-map`（未知人名 400 且不覆盖旧值）；`style-engine/status` 新增 `character_map`、每本书 `voice_card_names`/`profile_names`。声纹按映射**强制配对**并在提示块标「对应参考角色：X，只借语气不照搬人名」；人物档案按映射用**项目角色名**渲染并标「对应参考角色」，参考书人名仍不进正文。
- **深度画像面板**（`StyleCharacterPanel.vue`）：角色多选（≤6）、组数 1–16、`calls=角色×(组数+1)` 成本预估、启动后台 job、4s 轮询 status/stage/进度/错误。
- **人物档案可信度**：面板显示 lite/deep 份数与每本书 deep 份数，并说明〔推断〕/〔推断·深度证据〕标记规则。
- **镜头退休阈值**：`usage>=5 & win_rate<0.35` → **`usage>=8 & win_rate<0.25`**（排序保底同口径）；7 次失败仍 active、8 次失败 retired、win_rate 0.4 用满 10 次仍 active。
- 验证：定向 10 文件 **154 passed / 0 failed（16.044s）**；`vue-tsc --noEmit` 与 `vite build` 通过；全量门禁 **tests=7133 failures=0 errors=0 skipped=0（24m27s）**（R61 7127，+6；`gate/full-gate.xml`，SHA-256 `1E45ED43C62C5A8898B90919F42DA095BC7571E859D4ECD8A7682FD61E1F5260`）；CI `52814586329` **success**。
- 仍差：人工标注、真实服务验证、deep 盲评/对话 A/B、`inferred` 注入策略、weak/manual 卡策略、结构参考 A/B、连续性硬冲突、map 并发。

### Round 63：真实服务 + 浏览器点验（2026-12-31，未发版）

- 在真实 8000 服务 + 真实库 `backend/novel_dev.db` 上验证 R62：启动自动补 `projects.character_map` 列与 `style_character_profiles` 表（含 `depth`）；SPA 同源托管正常。
- **人物映射**：GET/PUT 正常，非法项目人物/非法参考角色均 400 且不覆盖旧值；浏览器改「许南→智哥」保存成功，服务端 GET 确认；验证后回滚为 `{}`。
- **深度画像**：API job 35（刘十三 1 组）**2 次调用 / 20,504 tokens / 33 条观察**，档案 `deep_fields_verified`；浏览器 job 36（程霜 1 组）从「预估 2 次/2 分钟」→ running `程霜: reduce 2/2（轮询中）`→ success（30 条观察），可信度 lite 0 → deep 2。
- **发现**：深画像完成后书级计数「参考书 1 份（其中深度 1 份）」需手动刷新才更新；job 36 `usage.calls=4` 与 `result.calls=2` 口径不一致（原因未核实）；`.env` `LLM_PROVIDER=zhipu` 与实际生效 OpenCodeGo 不一致（渠道来自 DB 设置）。
- **已修（Round 64）**：深画像完成后自动刷新书级计数；深度画像计量 source 改为按 job（`character_deep:<novel>:<job>`，project_id 写真实项目），第二个 job 不再把上一次调用算进来；启动日志打印实际生效的 writer/distiller 路由，`.env.example` 注明「数据库模型设置优先于 .env」。
- 真实库新增 2 份 deep 档案 + 2 条 job（有意保留）；WAL checkpoint 后主库 SHA-256 `7C81EAFE…F3D`；验证前备份 `D:/Temp/novel_dev-realcheck-20261231.db`（`52C4C465…2A07`）。
- 服务已停、临时 `dist` 已删、自开 Edge 窗口已关；无代码改动，本轮不跑全量门禁（R62 的 `tests=7133` 已绿）。

### Round 64：修 R63 真实环境发现的 3 个问题（2026-12-31，未发版）

- **深画像完成后自动刷新书级计数**：组件在「运行中 → 终态」时 emit `books-changed`，父组件静默重拉 `style-engine/status`（不闪加载态）；新增 2 条 vitest。
- **深画像计量按 job 归属**（`b5221bc`）：source 改为 `character_deep:<novel>:<job>`、`project_id` 写真实项目（旧代码固定 0）；完成状态行同时打印结果计数与真实计量（`N 次调用 / tokens`），第二个 job 不再把上一次的 token 算进来；新增 2 条后端测试。
- **启动日志打印实际生效 LLM 路由**：真实服务启动实测 `writer=opencode-go/deepseek-v4.1-flash；distiller=同`，`.env` 的 `LLM_PROVIDER=zhipu` 确实不是生效值；`.env.example` / README 注明「数据库模型设置优先于 .env」。
- 验证：前端 `vue-tsc` exit 0、`vitest` **630 passed**（10.01s）、`vite build` 8.29s；全量门禁 **tests=7135 failures=0 errors=0 skipped=0，1434.873s（23m55s）**（R62 7133，+2；XML SHA-256 `92063390…1A00`）；代码提交 `b5221bc`，CI `52836846195` **success**。
- 遗留：历史 `character_deep:10` 累计 usage 行不迁移；`result.calls` 与 `usage.calls` 口径差异保留（状态行同时展示）；成本看板按 source 的聚合未核对。

### Round 66–68：deep 盲评 + 角色对话 A/B + AI 预判（2026-12-31，未发版）

- **章节匿名盲评包**（R66）：复用 R61 的 lite/deep 各 3 章，随机 A/B 成 6 篇 + 评分表 + 答案 key + 打包/统计脚本（不重新生成、不计费）。
- **角色对话注入新引擎档案**（R67，代码 `d4a4de7`）：原先角色对话只认旧叙事档案，**完全不注入 lite/deep 人物档案**；新增 `render_reference_character_block`（deep 优先、支持 `character_map`）并接入 roleplay system；+2 测试。lite vs deep 对话 A/B：各 3 次调用（deep 19,772 tokens / lite 19,382；lite 重建 12,632），档案块 918 vs 646 字，产出 3 对匿名对话包。
- **AI 辅助盲评**（R68，provisional）：同一模型正常 + 换位各评一轮（12 次调用）。**章节 3/3 两轮结论相反**（两轮都偏好位置 A）→ 位置偏置，不能据此判 deep/lite；**角色对话 dlg1/dlg2 两轮都判 lite 胜**（维度均值 lite 4.5 vs deep 3.67 总体）。临时结论：**deep 暂不做默认**（保持 lite 默认 + 按需点名）；`inferred` 注入本轮不涉及（真实 deep 档案六字段均 verified/observed_extracts）。
- 验证：定向测试通过；全量门禁 **tests=7137 failures=0 errors=0 skipped=0，1429.945s（23m50s）**（R64 7135，+2；XML SHA-256 `DE37ECEE…254A`）；代码提交 `d4a4de7`，CI `52850487464` **success**。
- 待人工：R66 章节包（6 篇，15–20 分钟）与 R67 对话包（3 对，5–10 分钟）仍未判；人工结果为准，届时再定 deep 默认与否。

### Round 69：结构参考 A/B + 连续性降级 + map 并发（2026-12-31，未发版）

- **结构参考大纲 A/B**（`740f48e`）：副本库为 novel 10 建结构产物（5 卡/4 统计，1 次调用），结构块 300 字（6 候选→3 条）；同一 outline 两次规划，节点都 5；with 版 beats 3/397 字/与结构块二元组重合 3，without 版 beats 4/435 字/重合 0；结构规则复制检查 clean。结论：结构参考**确实进入提示并改变规划**（主要是最后节点不再提前写结局），但 1 组样本不能证明整体质量提升。
- **连续性硬冲突降级**：新增 `CONTINUITY_HARD_CONFLICT_POLICY=block|downgrade`（默认 block，旧行为不变）；downgrade 时保存正文并在 `quality_json.continuity_guard` 标 `downgraded=true`/`final_high`，长跑不再因一次硬冲突丢整章；+2 单测覆盖两条路径。
- **深画像 map 并发**：`CHARACTER_DEEP_MAP_CONCURRENCY`（1–6，默认 3）+ 线程池；每个任务 `copy_context` 保留 project/source 计量；+1 Barrier 单测证明真并行且上下文不丢；未测真实墙钟。
- 验证：全量门禁 **tests=7140 failures=0 errors=0 skipped=0，1427.576s（23m48s）**（+3；XML SHA-256 `D98B82F6…E861`）；代码提交 `740f48e`，CI `52895521820` **success**。
- 仍待：更多结构 A/B 样本、连续性长跑复现、deep 人工盲评。

### Round 70：旧蒸馏引擎下线评估（2026-12-31，未发版）

- **结论：现在不能下线。** 真实库只读审计（HEAD `9181cfb`）：53 项目中 11 个仍有旧 `style_narrative`，9 个有参考语料项目**全部 old-only**；被引用的 5/6/7/10 四本书 `pipeline_json.status=done` **0/4**，5/6/7 没有任何新引擎产物；新引擎仅 3 故事底图 / 39 场景类型 / 24 声纹 / 2 人物档案 / 0 镜头 / 0 结构。
- **切换顺序仍是旧优先**：预检 `reusable_narrative → lens → corpus`；旧档案存在时新人物档案/guardrails/规划结构被主动跳过（`engine.py:2264/4882/5055/5075`、`plot_structure.py:230`、`guardrails.py:217`）。
- **消费侧缺 6 项**：roleplay 声纹、导出包、审计/返修、草稿助手、旧档案复用库、人物模板；`book_digest` 是独立功能需单独决策。
- **下线条件 C1–C7 全部未满足**（`out/retirement_checklist.json`）；建议先做 Phase 1：把 10/11/12 的新 pipeline 跑到 done，并灰度「新引擎就绪时新优先」；再补 roleplay 声纹。
- 本轮无代码改动、不跑门禁（引用 R69 的 `tests=7140`）。

### Round 71：Phase 1 新引擎补全 + 「新引擎优先」灰度（2026-12-31，未发版）

- **真实库补全**（`pipeline 10/11/12`）：三本 `pipeline_json.status=done`；用量/墙钟 10 68 次/448,270 tokens/414.6s、11 87/308,701/614.5s、12 80/294,157/878.3s；每本新增镜头/结构/声纹与场景类型，人物档案 6/6/5（10 从备份恢复 2 份 deep）。
- **规则质量警告**：10 25 条/16 通过（0.64）、11 45/31（0.689）、**12 45/2（0.044，异常，禁引用）**；`story_map` 旧+新各 1 行未去重。
- **「新引擎优先」灰度**（`d636afa` + 测试修正 `49882ca`）：`prefer_corpus_engine`（env `PREFER_CORPUS_ENGINE`，默认 false）且 `corpus_engine_ready` 时，预检/`_style_narrative`/人物档案/guardrails/结构/旧禁忌/语感合同让位新引擎；6 条单测；旧行为默认不变。
- 真实 `backend/.env` 已设 `PREFER_CORPUS_ENGINE=1`（未提交）；项目 51/52/53 `ready/preferred=true`、预检 pass、旧档块为 None、新 guardrails 264 字、结构 5 条；人物档案 0 字（项目人物与档案不同名，`character_map` 为空）。
- 真实服务验证：`/healthz` 200；项目 51 `engine_ready=true`、novel10 done（卡 28/声纹 8/档案 6/deep 2/结构卡 5）；`/preflight` 200（warn 3 条，未阻断）。
- 验证：全量门禁 **tests=7147 failures=0 errors=0 skipped=0，1415.369s（23m35s）**（+7；XML SHA-256 `A3904314…2194`）；CI `52911487905` **success**（首轮 `52909485859` 因旧源文本断言失败，已修正）。
- Phase 1 前备份 `D:/Temp/r71-gold/novel_dev-before-phase1.db`（SHA `75353F0B…95BD`）；收尾主库 SHA `782186B9…5FD9`。
- 仍待 Phase 2：roleplay 声纹/导出/审计/草稿/复用库/模板；12 重建；story_map 去重；5/6/7 迁移或冻结。

### Round 72：Phase 2 —— 规则质量门 / story_map 复核 / 映射 / roleplay 声纹（2026-12-31，未发版）

- **规则质量门**（`20fbad1`）：`MIN_RULE_PRECISION=0.3`，`corpus_engine_ready` 拒绝 precision<0.3 的书；novel12（precision 0.044）实测 `ready=false`（无项目引用，不重建）。
- **story_map 复核**：R71 说的「重复行」实为 append-only 版本历史（v1/v2，`load_story_map` 取最新）；**不需要清理**。
- **character_map**：真实库 51/52/53 设 `程野→刘十三、许南→程霜、外婆→王莺莺`；人物档案块 0→**2,759 字**（含「对应参考角色」），声纹块 125 字。
- **roleplay 声纹**：`roleplay/chat.py` 注入新 `StyleVoiceCard`（说话习惯+3 条样本，支持 character_map/别名）；+4 测试；旧块保留。
- **消费侧取舍**：导出包/审计/返修/草稿/复用库/人物模板 Phase 2 **不新建**，保持旧引擎只读 legacy，Phase 3 最终取舍；**5/6/7 冻结**（不跑新 pipeline，成本未测）。
- 验证：全量门禁 **tests=7153 failures=0 errors=0 skipped=0，1423.706s（23m44s）**（+6；XML SHA-256 `4AFA7092…40D5`）；CI `52917079322` **success**。
- 真实库：51/52/53 映射写入后 SHA-256 `0602649…04E6`；Phase1 前备份仍在 `D:/Temp/r71-gold/novel_dev-before-phase1.db`。
- 仍待：Phase 3（旧引擎下线前的 final 取舍/删除、5/6/7 迁移决策、导出/审计新实现与否）。

### Round 73：Phase 3 —— 旧引擎冻结（写入口 409 + UI 收起）（2026-12-31，未发版）

- **旧引擎写入口冻结**（`7142376`）：`legacy_engine_frozen`（env `LEGACY_ENGINE_FROZEN`）；distill / resume / build-narrative / artifacts rework / style-distills apply / character-template / template apply / persona save+complete / style-narrative repair → **409**；新选参考语料也不再自动排队旧 distill。
- **UI**：`style-engine/status` 透出 `legacy_frozen`；工作台隐藏「旧版文风提炼」并显示冻结提示。
- **保留**：历史 `style_narrative`/`style_distills`/旧任务只读（jobs、conflicts、personas 列表等 GET 仍 200）；旧项目仍可用已有档案生成。
- 灰度：代码默认 false；真实 `backend/.env` 已设 `LEGACY_ENGINE_FROZEN=1`（本地，不提交），回滚只需改回 0。
- 验证：全量门禁 **tests=7157 failures=0 errors=0 skipped=0，1429.503s（23m50s）**（+4；XML SHA-256 `8CA578FA…883D`）；CI `52922827797` **success**；真实服务 `POST /distill` 409、`GET /distill/jobs` 200；主库 SHA `002260D9…4FAF`。
- 未做（Phase 4）：代码/旧测试/数据表删除、导出/审计/草稿/复用库/模板的最终去留、5/6/7 永久 legacy 决策。

### Round 74：Phase 4A —— 安全归档 + 旧入口清理（2026-12-31，未发版）

- **旧数据只读归档**：7 个文件 / **52,011,080 bytes**（projects 53、style_distills 11、旧任务 36、模板 1、摘要 1、artifacts 12、chunks 676）；`manifest.json` 含逐文件 SHA-256；源库 SHA `002260D9…4FAF`。**数据库未删行/表**。
- **旧 UI 删除**：`ProjectWorkspace.vue` 删除整个「旧版文风提炼」块（-78 行）；前端 typecheck/build 通过。
- **Agent 旧动作过滤**：`legacy_engine_frozen=true` 时 `narrative_rebuild` / `style_narrative_repair` / `character_template_apply|clear` 不再出现在目录/匹配。
- **代码删除仍阻塞**：6 个项目仍引用 5/6/7（无新引擎产物），旧代码被新引擎共享工具 import；43 个旧测试/共享模块待拆分后再删。
- **Phase 4B 数据清空（用户要求）**：旧引擎数据已删除——`style_distills` 11→0、旧任务 31→0、artifacts 12→0、chunks 676→0、模板 1→0、有 `style_narrative` 项目 11→0；保留 book_digest 3、character_deep 2 与新引擎表/正文。VACUUM 后库 652MB→**465MB**，SHA `35880401…47E4`；清空前备份 `D:/Temp/r74-gold/novel_dev-before-wipe.db`。51/52/53 仍 ready/pass；5/6/10/11/47/50 需用新引擎重做。代码未整文件删除（provider/tier/book_digest 等共享工具仍被新引擎 import），旧写入口保持 409。
- 验证：全量门禁 **tests=7158 failures=0 errors=0 skipped=0，1395.876s（23m16s）**（+1；XML SHA-256 `41B4CB19…1F02`）；CI `52928202415` **success**。

### Round 75：新引擎共享层拆分（代码收口 step 1，2026-12-31，未发版）

- **拆出 4 个共享模块**：`app/llm/routing.py`（provider 选择）、`app/style/run_status.py`（任务状态）、`app/style/notices.py`（通知投递）、`app/style/chapter_sampling.py`（章节加载/采样/来源 hash）。
- **新引擎改用新模块**：`corpus_pipeline`、`dimension_discovery`、`character_deep`、`character_deep_jobs`；旧 `style/narrative.py`/`style/jobs.py` 保留同名 wrapper（-153/-71 行），旧调用方行为不变。
- CI 抓到一次拆分事故：替换 provider 函数时误删 `_FAILURE_LABELS/_FAILURE_NEXT_STEPS/_FAILURE_ORDER`，5 条失败归因测试 `NameError`；`281b3d2` 已从拆分前版本恢复。
- 验证：定向 8 文件全过；全量门禁 **tests=7158 failures=0 errors=0 skipped=0，1557.637s（25m57s）**（XML SHA-256 `41ACCEDE…DC82`）；CI `52965259837` **success**。
- **仍未删除**：38 个 app 文件 / 47 个测试仍 import `style.narrative`；新引擎剩余直接依赖（character_profile_store 2 函数、consistency 2、dimension_registry 1、forbidden_library/incremental/digest 等）；旧模块/旧端点/43 个旧测试/旧表列尚未删除，需 step 2。

### Round 76：删除旧产物打包/审核/返修链（代码收口 step 2，2026-12-31，未发版）

- **删除完整旧功能链**：`agents/artifact_review.py`（249 行）、`style/artifact_pack.py`（351 行）、`POST /artifacts/rework` 端点与请求体（projects.py -39）、旧任务自动打包/审核调用（jobs.py -54）、2 个旧测试文件（-173 行）；合计 **-868 行**。
- 依据：Phase 4B 已清空 `distill_artifacts/chunks` 与旧任务，旧写入口冻结，前端无该链路；`DistillArtifact` 表/模型保留空壳，不动 DB。
- 验证：定向全过；全量门禁 **tests=7149 failures=0 errors=0 skipped=0，1503.216s（25m03s）**（R75 7158，-9；XML SHA-256 `8DBA0884…4FCE`）；CI `52973825024` **success**。
- 仍待 step 3：旧人物模板链、镜头任务、增量/审计/导出资料链、`style/narrative.py`/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

### Round 77：删除旧人物模板链（代码收口 step 3，2026-12-31，未发版）

- **删除整条旧功能链**：`style/character_template.py`（305 行）、`CharacterTemplateView.vue`（536 行）、5 个模板端点 + 2 个请求体 + 级联豁免（projects.py -179）、`narrative.py` 失效 `extract_character_template`（-139）、`jobs.py` 模板任务分支（净 -17）、生成侧提示注入（-24）、助手动作 apply/clear（-79）、前端 API/类型/路由/入口（净 -112，另有整页 536）、旧测试与断言（净 -81）；合计 **29 文件、-1,573 / +104（净 -1,469 行）**。
- 依据：旧数据已清空（`character_templates` 1→0）、旧写入口冻结、前端模板页唯一入口移除；能力由人物深度画像 + 角色卡 + 项目资产替代。`CharacterTemplate` 表/`character_template_id` 列与历史 kind 标签保留（不动 DB）。
- 验证：后端定向 7 文件 71 条、`import app.main`、前端 `vue-tsc --noEmit`/`vite build`/**72 文件 630 条 vitest** 全过；全量门禁 **tests=7147 failures=0 errors=0 skipped=0，1583.598s（26m24s）**（R76 7149，-2；XML SHA-256 `F276A42F…3C85`）；CI `52986549819` **success**；代码 `7c073ab` + 前端用例修复 `f446cab`。
- 仍待 step 4：旧镜头任务 `lens_jobs.py` + `/lenses` + 前端镜头卡；增量/审计/导出资料链；`style/narrative.py`（8,690 行）/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

### Round 78：删除旧镜头任务链（代码收口 step 4，2026-12-31，未发版）

- **删除整条旧功能链**：`style/lens_jobs.py`（335 行）+ 只被它使用的 `eval/evolution.py`（281）、`eval/consolidation.py`（305）、`eval/lens_registry.py`（131）；`POST /distill` 的 `kind=narrative_lens` 分支与 `GET /projects/{id}/lenses` 端点（projects.py 净 -63）、engine 旧镜头预检/JSON 渲染/JSON 反馈（净 -73）、助手 lens 动作/卡片/只读工具（净 -153）、jobs 自动排镜头 + incremental 估算 + config 开关（净 -96）、前端镜头面板/API/类型（净 -202）、旧测试（净 -670）；合计 **26 文件、-2,366 / +58（净 -2,308 行）**。
- 依据：真实库实测 53 项目 `narrative_lenses` 非空 **0**、`distill_runs` 无 `narrative_lens` 行；新引擎镜头已改为书级产物（`style_narrative_lenses` + `lens_library`），与旧项目级 JSON 无重叠。`projects.narrative_lenses` 列保留为项目战绩 overlay，历史 kind 标签保留。
- 验证：后端定向 13 文件 143 条、`import app.main`、前端 `vue-tsc --noEmit`/`vite build`/**72 文件 628 条 vitest** 全过；CI 首轮抓到跨本地月时间炸弹（`test_llm_metering` 月度预核算例读真实时钟），`8013eb2` 只钉时钟不改断言修复；全量门禁 **tests=7123 failures=0 errors=0 skipped=0，1671.692s（27m52s）**（R77 7147，-24；XML SHA-256 `439438D5…AEB`）；CI `53000250693` **success**；代码 `c75eb69` + `8013eb2`。
- 仍待 step 5：增量/审计/导出资料链（`incremental.py`、`audit_narrative.py` 等）；`style/narrative.py`（8,690 行）/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

### Round 79：删除旧增量预演/续跑辅助链（代码收口 step 5，2026-12-31，未发版）

- **删除整条辅助链**：`style/incremental.py`（357 行）、`GET /projects/{id}/distill/plan` 与 resume 的 `incremental` 字段（projects.py -41）、助手 `preview_distill_plan` 工具/动作 + 续跑卡数字（registry -55 / catalog -15）、`jobs.py` 增量准备/empty_run/阶段与回执字段（净 -59）、前端预算面板与 API/类型（净 -73）、旧测试 14 条（净 -315）；合计 **12 文件、-920 / +5（净 -915 行）**。
- 依据：该链只服务旧叙事蒸馏的片级断点预算；续跑本身由 `project_narrative(resume=True)` 复用 `distill_chunks`，旧任务与旧数据已冻结/清空。
- 验证：后端定向 9 文件 343 条、`import app.main`、前端 `vue-tsc --noEmit`/`vite build`/完整 vitest 全过；全量门禁 **tests=7110 failures=0 errors=0 skipped=0，1504.093s（25m04s）**（R78 7123，-13；XML SHA-256 `97EC87C8…D2E0`）；CI `53011651043` **success**；代码 `eff9dde`。
- 仍待 step 6：旧档案审计链（`audit_narrative.py`/`prompt_audit.py`/工序链两步/体检端点）；`style/narrative.py`（8,690 行）/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

### Round 80：删除旧档案审查/提示词体检链（代码收口 step 6，2026-12-31，未发版）

- **删除整条审计链**：`agents/audit_narrative.py`（274 行）、`agents/prompt_audit.py`（297 行）、`skills/prompt_health_audit/v1.json`（50 行）、工序链 `review_narrative`/`review_prompt` 两步（净 -66）、诊断 `inspect_prompt_health`/`prompt_health_audit`（净 -17）、修复端点自证体检（净 -25）、claim/narrative 注释（-3）、旧测试 20 条（净 -202）；合计 **16 文件、-972 / +38（净 -934 行）**。
- 依据：两个模块审的都是旧项目级 `style_narrative` JSON，旧数据已清空、写入口冻结；新引擎对应能力是书级规则卡/forbidden 库/guardrails。保留「修档案」端点（它依赖 `narrative_conflicts`，只删了自证体检）与只读冲突体检端点。
- 验证：后端定向 10 文件 157 条、`import app.main`、persona/workflow 单文件全过；工序列表面板 11 步→9 步；全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1505.766s（25m06s）**（R79 7110，-22；XML SHA-256 `E1456631…B9AA`）；CI `53021832981` **success**；代码 `b79228d` + 口径修复 `25d24f1`。
- 仍待 step 7：`style/narrative.py`（8,690 行）/`jobs.py` 旧执行体与旧文风档案库/应用链；38 app / 47 tests 仍 import narrative。

### Round 81：抽离叙事维度与档位配置共享层（代码收口 step 7a，2026-12-31，未发版）

- **把公共契约从旧执行体拆出**：新增 `style/narrative_dimensions.py`（161 行：维度白名单/内置维度定义/声音维度/反向禁忌/声音名正则）与 `style/tier_config.py`（235 行：三档配置、`resolve_tier`/`list_tiers`/`tier_with_sampling`、档位指纹哈希）；`style/narrative.py` 8,688→**8,328 行**（净 -360），改为从新模块 import；更新 17 个 app 文件 import 位置。合计 **19 文件、+457/-427（净 +30，搬家效应）**。
- 依据：档位是 API/指纹/成本的配置契约，维度清单是产品定义，都不该依赖 8 千行旧蒸馏执行体；拆完 narrative 剩余依赖集中在旧提炼/旧渲染/规则反馈/内容 hash。
- 验证：`compileall app`、`import app.main` 通过；定向 20 文件 268 条全过；全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1502.470s（25m02s）**（与 R80 同数；XML SHA-256 `3593422D…C86B`）；CI `53037768680` **success**；代码 `2d5ed9c`。
- 仍待 step 7b：抽 `prose_features`/`content_hash`/`llm_json`/`rule_scoring`，迁移 `digest`/`forbidden_library`/`character_profile_store`/`consistency` 剩余依赖；仍 19 个 app 文件 import narrative（7 新引擎/保留 + 12 旧执行体/渲染）。

### Round 82：抽离文体特征/JSON/hash/评分共享层（代码收口 step 7b，2026-12-31，未发版）

- **抽 7 个工具模块**：`prose_features.py`（128，零 LLM 文体指标）、`rule_scoring.py`（212，评分配置/数字对账/规则反馈权重）、`content_hash.py`（87，版本号/档案指纹/语料 hash）、`llm_json.py`（39）、`beat_prompt.py`（39）、`forbidden_prompts.py`（31）、`character_extract.py`（23）；`style/narrative.py` 8,328→**7,844 行**（净 -484）。
- 迁移保留模块：`consistency`、`character_profile_store`、`forbidden_library`、`digest`、`replay`、`retrieval/build_cards`、`rule_induction`；`engine`/`projects`/`diagnostic`/`action_proposals` 的 hash/评分引用也切到新模块。合计 **21 文件、+602/-547（净 +55）**。
- 定向 `test_style_tier` 与 CI 抓到两次误切（4 个旧 prompt 函数、`_PACING_CLAIMS`/`_EVIDENCE_SPLIT`/`strip_rule_evidence` 导出）→ `7e87e60` 已从 R81 HEAD 原样恢复，AST 集合对比确认只少有意迁移的符号。
- 验证：`compileall app`、`import app.main` 通过；定向 15 文件全过；全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1535.605s（25m36s）**（与 R81 同数；XML SHA-256 `BAADBB42…76A5`）；CI `53076559907` **success**；代码 `1b54e34` + 修复 `7e87e60`。
- 仍待 step 7c：抽 `character_names` 解掉 `digest` 最后 3 个旧依赖；然后删旧执行体/旧渲染与旧文风档案库/应用链。仍 **11 个 app 文件** import narrative（5 保留模块旧能力 + 6 纯旧执行体）。

### Round 83：抽离角色名清洗共享层（代码收口 step 7c，2026-12-31，未发版）

- **新增 `style/character_names.py`**（381 行）：占位符/虚词黑名单、`_CJK_RE`、`_resolve_name_artifacts`、`_NAME_CONT_STOP`、`_extend_name_candidates`、前后补字（`_expand_names_from_corpus`/`_expand_names_backward`）、`_enhance_names_with_corpus`；纯正则 + 语料词频自证，不读 DB/不调模型。
- `style/narrative.py` 7,844→**7,486 行**（净 -358）；`style/digest.py` 的 4 个名字符号改从新模块导入，**不再 import `style.narrative`**。合计 **3 文件、+395/-372（净 +23）**。
- 验证：`compileall app`、`import app.main` 通过；AST 对比确认只少迁移的 10 个符号；定向 12 文件 157 条全过；CI 首轮抓到素材后台线程跨测试串扰（`19727a5` 加 autouse fixture 停 worker + 清队列，断言不变）；全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1480.805s（24m41s）**（与 R82 同数；XML SHA-256 `39CC8D03…E160`）；CI `53085785544` **success**；代码 `706ee25` + `19727a5`。
- 仍待 step 7d：删旧执行体/旧渲染（`jobs` distill 体、`rework`、`prompts`、`draft_assist`、`chapter_outline`、`wizard`）与旧文风档案库/应用链；仍 **10 个 app 文件** import narrative（4 保留模块旧能力 + 6 纯旧执行体）。

### Round 84：删除旧维度重蒸/回放/范围原型（代码收口 step 7d，2026-12-31，未发版）

- **删除三条无生产调用方的死代码**：`style/rework.py`（154，旧维度级重蒸原型）、`style/replay.py`（257，旧回放合成原型）、`style/scope.py`（273，旧蒸馏范围轴）；连同 `test_narrative_rework.py` / `test_style_replay.py`（12 条 + legacy 清单 1 条）。合计 **9 文件、+7/-931（净 -924 行）**。
- 保留 `narrative_scope` / `scope_json` 列（历史数据壳），模型注释标注旧模块已删。
- 验证：`compileall app`、`import app.main` 通过；定向 skill/authority/legacy 套件全过；门禁首轮 (`f7ac21f`) 唯一失败是素材并发抓页用例跨线程串扰（`2a351d4` 加强 fixture 等线程退出，断言不变）；全量门禁 **tests=7075 failures=0 errors=0 skipped=0，1483.389s（24m43s）**（R83 7088，-13；XML SHA-256 `B78BDFAD…2BA0`）；CI `53094721711` **success**；代码 `f7ac21f` + `2a351d4`。
- 仍待 step 7e：删旧文风档案库/应用链与旧档案渲染块（动 `projects`/`engine`/`diagnostic` + 前端档案库面板）；仍 **9 个 app 文件** import narrative。

### Round 85：删除旧文风档案库浏览/应用链（代码收口 step 7e，2026-12-31，未发版）

- **删除整条库 UI/端点/助手入口**：4 个端点（列表/详情/归档/应用）+ 请求体 + `_sd_summary/_sd_detail`（projects -159）、助手 `distill_apply`（动作/待确认/提卡）与只读工具 `get_style_distill_detail`、前端 3 个 API + 4 个类型 + `PendingActionKind.distill_apply` + 项目页「文风档案库」面板（净 -205）；合计 **12 文件、+2/-462（净 -460 行）**。
- 依据：`style_distills` 已清空（11→0），旧写入口冻结，前端面板唯一入口移除。保留表/模型空壳与旧蒸馏写库逻辑（下一步随旧执行体删除）。
- 验证：后端定向 8 文件 120 条、`import app.main`、前端 `vue-tsc`/`vite build`/完整 vitest 全过；全量门禁 **tests=7075 failures=0 errors=0 skipped=0，1471.124s（24m31s）**（与 R84 同数；XML SHA-256 `29511182…B3C0`）；CI `53100070337` **success**；代码 `271ec18`。
- 仍待 step 7f：删旧档案渲染块与旧蒸馏执行体（`jobs` 旧 distill、`prompts._narrative_block`、`wizard/chapter_outline/draft_assist` 的 `narrative_digest`），最后删 `style/narrative.py`；仍 **9 个 app 文件** import narrative。

---

## 测试与质量

仓库以“可复现的验证”为一等公民。最近一次全量门禁（2027-01-02，隔离 worktree，HEAD `39155b4`）：

- **后端**：6,854 条 pytest 用例通过（0 failed / 0 errors / 0 skipped；1489.504s（24m49s）；XML SHA-256 `BE074BEB26CA0B1E86A88EBBA71BE8282667062A4A489FA358CC8ED272FFFE95`）
- **前端**：72 个测试文件 / 621 条用例通过；`vue-tsc --noEmit` 与生产构建通过（构建后已清理 `dist`）
- **端到端**：关键链路另有真实浏览器 E2E 验证（创作工坊、章节视图、设定面板、写作面板清单、引擎工坊隔离门禁与审批等）

CI：[`.github/workflows/quality.yml`](.github/workflows/quality.yml) 在 push / PR 时执行前端类型检查、测试、构建，以及后端全量 pytest 并上传 JUnit XML 门禁报告。

```bash
# 后端（仓库根目录；先安装 backend/requirements.txt）
python -m pytest -p no:cacheprovider

# 前端
cd frontend
npm ci
npm run typecheck
npm test
npm run build
```

> 测试数字为 2026-12-27 快照；后续会随功能变化更新。

---

## 贡献

欢迎 Issue 与 Pull Request！这是一个仍在快速演进的工程，尤其欢迎：

- 真实长篇写作场景的 Bug 报告、可用性反馈与模型/渠道适配；
- 新的声明式 ModePack / WritingPack 示例、评测用例与提示词改进；
- 文档、安装体验、跨平台与前端可访问性改进。

提交前请留意：

1. **大改动先开 Issue 对齐**：说明场景、方案与影响范围，避免与正在进行的设计冲突。
2. **保持小而聚焦的 PR**：附上验证方式（相关测试、手动验证步骤或截图）；涉及生成/审批/工坊边界时，请保留人工审批、只读约束与门禁，不要绕过。
3. **不要提交敏感内容**：真实 API Key、`.env`、SQLite 数据库、个人隐私、第三方受版权保护语料或未授权样章。
4. **提交信息**：说明动机、改动与验证结果；建议添加 `Signed-off-by`（DCO）。安全相关问题不要在公开 Issue 中贴出可用利用或真实密钥，请先私下联系维护者。
5. **许可证**：贡献默认按 MIT 许可纳入本项目（inbound = outbound）。

---

## 许可证

本项目以 [MIT License](LICENSE) 开源，版权归 **AI Novel Generator authors** 所有。

- 可以自由使用、复制、修改、合并、发布、分发、再许可和/或销售本软件，只需在副本或实质部分中保留版权声明与许可声明。
- 第三方依赖各自适用其自身许可；本仓库不包含模型权重或 API Key，模型渠道的使用受其各自服务条款约束。
- 软件按「现状」提供，不附带担保；生成内容的使用与发表请自行核对上游模型条款、版权与适用法规。

更多数据与合规说明见 [`docs/LEGAL.md`](docs/LEGAL.md)；部署与安全清单见 [`docs/DEPLOY.md`](docs/DEPLOY.md)。

---

<sub>如果这个项目对你有帮助，欢迎 Star、试用反馈或提交 Issue；也欢迎把你在真实长篇里遇到的问题带回来。</sub>

### Round 86：删除旧蒸馏同步构建/自动排队/重建动作（代码收口 step 7f-1，2026-12-31，未发版）

- **删除 3 个非直接写入口**：`POST /projects/{id}/build-narrative`（同步 42 分钟端点，注释明写「全仓零调用方」）、`_maybe_auto_distill`（选参考语料后自动排队旧 distill）与 `auto_distill_on_reference` 配置、助手动作 `narrative_rebuild`；旧测试同步删除。合计 **6 文件、+8/-196（净 -188 行）**。
- 验证：`compileall app`、`import app.main` 通过；定向 4 文件全过；全量门禁 **tests=7073 failures=0 errors=0 skipped=0，1476.042s（24m36s）**（R85 7075，-2；XML SHA-256 `6FA2065C…0A8`）；CI `53107696276` **success**；代码 `be4f09a`。
- 仍待 step 7f-2：直接端点 `/distill`、`/distill/resume` + 旧蒸馏档位面板/进度 + 向导/助手启动动作；再删 `style/jobs.py` 旧执行体与旧档案渲染块，最后删 `style/narrative.py`。

### Round 87：旧蒸馏不再由向导/助手/动作提案启动（代码收口 step 7f-2，2026-12-31，未发版）

- **删掉服务端所有自动/助手触发旧蒸馏的路径**：动作提案 `start_distill`（kind/前提/执行器/端点/请求体）、助手动作 `distill_start`/`distill_resume` 与待确认 kind、registry 提卡与“档位选项”通道、向导 `_start_distill` 及 3 处自动起跑（改为只落档位偏好）、工序链/阶段卡的 start_distill 动作、前端 kind/文案/自动接管/工序显示。合计 **18 文件、+26/-350（净 -324 行）**。
- 保留项目页手动蒸馏按钮与 `/distill`、`/distill/resume` 端点（下一刀删除）。
- 验证：后端定向 6 文件、前端 `vue-tsc`/`vite build`/完整 vitest 全过；CI 首轮抓到漏改的 `test_distill_tools`（仍断言已删的续跑动作），`1d1b5cb` 删 7 条用例；全量门禁 **tests=7063 failures=0 errors=0 skipped=0，1460.914s（24m21s）**（R86 7073，-10；XML SHA-256 `EBC5C4B7…A265`）；CI `53117530320` **success**；代码 `b6696e7` + `1d1b5cb`。
- 仍待 step 7f-3：删 `/distill`、`/distill/resume` 端点与项目页旧蒸馏面板/进度、`style/jobs.py:run_distill_job` 执行体与旧档案写库；再删旧档案渲染块与 `style/narrative.py`。

### Round 88：旧文风蒸馏引擎彻底删除（代码收口 step 7f-3，2027-01-01，未发版）

- **删完最后一层旧引擎**：执行体 `style/jobs.py:run_distill_job`（含调查/自动维度/自动建卡/续跑进度/终端回执/预计耗时/心跳 7 个辅助函数）、直接端点 `POST /distill` 与 `POST /distill/resume`、旧档案渲染（`_narrative_block` / `_style_narrative` / `narrative_digest` / `_narrative_text` 全部恒空或恒 `None`）、助手冲突体检/修复（`get_style_conflicts` / `style_narrative_repair` / `style_conflicts`）、项目页旧蒸馏面板与进度/轮询/「继续提炼」、`api.startDistill` / `resumeDistill`、`DistillProgress.vue`、KgWorkspace 冲突面板；写作面板体检改用 `style-engine/status.engine_ready`。
- **整文件删除** `style/narrative.py`（7486 行）、`style/narrative_conflicts.py`、`style/forbidden_usage.py`、`retrieval/build_cards.py` 及 21 个只测旧行为的测试；23 个测试改 import 到共享模块。合计 **72 文件、+310/−15859（净 −15549 行）**，删除 26 个文件。
- 保留只读端点 `GET /distill/jobs`、`GET /distill/jobs/{id}`（书摘要/深画像复用）与 `projects.style_narrative` 历史列；角色个性端点不动。
- 验证：`compileall app`、`import app.main` 通过；前端 `vue-tsc` exit 0、`vite build` exit 0（9.28s）、完整 vitest 72 文件 / 621 条全过；`--collect-only` 475 文件 / 6854 用例（R87 7063，−209）；全量门禁 **tests=6854 failures=0 errors=0 skipped=0，1479.255s（24m39s）**（首轮在 `2003295` 抓到 1 条旧契约断言，`6caf38d` 只改该测试后重跑全绿；XML SHA-256 `7D4E866F…A387`）；代码提交 `d0b6a8b` + `2003295` + `6caf38d`，CI `53136316809` **success**（backend/frontend 均 success）。

### Round 89：删除旧检索目录链、作者自查回路与旧档案角色读取（代码收口 step 7f-4，2027-01-01，未发版）

- **删掉旧文风档案最后的运行时消费面**：五级目录/卡表检索链 11 个模块（`catalog_store` / `catalog_config` / `catalog_paths` / `l4_lexicon` / `rule_text` / `skeleton` / `adoption` / `anchor` / `tools` / `trace` / `budget`，−3731 行）、默认关闭的写后作者自查 `generation/author_research.py`（−555）、轨迹监察 `agents/inspection.py`（−288）。
- **助手失去 6 个只读工具**：`browse` / `search` / `rule` / `anchor` / `similar` / `inspect_retrieval_trace`（registry −295 行、白名单 65→59、动作目录 −2 项）；`retrieval_logs` 不再写入新行（表保留）。
- **旧档案角色读取全下线**：`style/layers.py`（134 行）与 4 个调用点（角色卡参考语料、章纲结构规划旧结构维、角色扮演旧档案/声音词典、`/roleplay/characters` 参考书角色组）；`engine._backfill_character_evidence` 删除；生成提示词的【检索目录】骨架块与 `catalog_skeleton` 参数删除。
- **死配置清理**：`auto_build_catalog` / `auto_discover_dimensions` / `distill_investigation`（全仓零消费）删除；前端 `AssistantDataDetail` 删 6 个工具标签。
- 合计 **32 文件、+62/−6025（净 −5963 行）**，删除 14 个后端文件；保留 `retrieval/bm25` / `search` / `strategies` / `views` / `brief`（新引擎与联网搜索仍在用）。
- 验证：`compileall app`、`import app.main` 通过；`--collect-only` 475 文件 / 6844 用例（R88 6854，−10）；前端 `vue-tsc` exit 0、`vite build` exit 0（12.49s）、完整 vitest 72 文件 / 621 条全过；后端定向两批 34 文件全过；全量门禁首轮 `6100515` 抓到 legacy 并发压测的 SQLite 写锁（旧轨迹写库删除后长事务暴露），`97989a1` 在 QA 建 run 后显式 commit 修复（压测 20/20、耗时 6.0s→1.38s），重跑全量门禁 **tests=6844 failures=0 errors=0 skipped=0，1607.541s（26m47s）**（首轮 `6100515` 1 条并发写锁失败，`97989a1` 修复后重跑全绿；XML SHA-256 `6A4D567A…58F0`）；代码提交 `835e09a` + `6100515` + `97989a1`。

### Round 90：数据库/本地数据收尾 + 新引擎端到端验收 + 旧轨迹清理（2027-01-02，未发版）

- **删旧模型/列/表并清掉全部读取**：`StyleDistill` / `RetrievalLog` / `RuleQualityStat` 三个模型（models.py −194 行）与 `Project.style_narrative` 列；`db.py` 旧迁移项与 `retrieval_logs` 索引兜底（−43/+7）；27 个 app 文件的读取路径（engine 的档案/合同/笑点判据、workflow 判据改为 `corpus_engine_ready`、capability_inventory 改盘点规则卡等）。
- **交付独立迁移脚本** `backend/scripts/drop_legacy_schema.py`（435 行）：dry-run 默认、`VACUUM INTO` 备份 + SHA、DROP 3 表 + DROP 1 列、SQLite<3.35 rebuild 兜底、`integrity_check`、幂等、默认拒绝真实库。**在真实库副本上演练通过**（72→69 表、`projects` 35→34 列、关键表行数一致、`integrity ok`、迁移后 `ensure_schema` 不重建旧表）。**2027-01-02 已在用户确认后对真实库执行**：旧 3 表 + `style_narrative` 列已删、`style_warnings` 已建（72→70 表）、行数一致、`integrity ok`，执行前备份 `7C8C…2851`，执行后 SHA `71ED…8A3A`（详见 Round 92）。
- **新引擎端到端验收（真实负结论）**：副本库 + `zhipu/glm-4-flash` 跑「分析参考书 → 生成一章」，分析可跑完、规则可写入，但验证通过率 `precision 0.067 < 0.3` → `corpus_engine_ready=False` → 生成被预检拒绝、无正文。期间发现并修复一个**既存 bug**：`rule_induction._json` 只认 JSON 对象，模型返回顶层数组时静默 0 规则（基线同样存在）；修复后解析正确，卡点归因为模型口径（历史成功用 `opencodego/deepseek-v4.1-flash`，需确认 key/额度复跑）。
- **清旧轨迹形参**：`trace` / `trace_ctx` 全删（registry 2 处签名、assistant 5 个函数签名 + 2 处构造），`tool_trace` 前端事件保留；`retrieval_logs` 不再写入（表已删）。
- 另外删除 `backend/data/catalog/` 30 个陈旧 JSON（gitignored、代码零引用）。
- 合计 **49 文件、+1190/−1061（净 +129 行）**；代码提交 `694e489` + `258a10b` + `39155b4`。
- 验证：`compileall`/`import app.main` 通过；`--collect-only` 476 文件 / 6854 用例；前端 `vue-tsc` exit 0、vitest 72 文件 / 621 条全过；后端定向 20+ 文件全过；全量门禁 **tests=6854 failures=0 errors=0 skipped=0，1489.504s（24m49s）**（XML SHA-256 `BE074BEB…FE95`）；E2E 证据见 `docs/evidence/round90-e2e-acceptance-20270101/`（attempt1/fix/attempt2 全保留）。

### Round 91：剩余产品缺口优先级修复（2027-01-02，未发版）

- **P0 文风告警历史**：新增 `style_warnings` 表（`project_id / segment_no / generation_id / payload / created_at`，每项目上限 500）；`warning_store` 从桩恢复为真实落库/倒序读数；`GET /kg-v3/style-warnings` 恢复历史；生成落库带 `generation_id`。新表由启动时 `create_all` 建（纯新增；旧历史不可回填）。
- **P1 角色逐字证据**：诊断 `read_distill_evidence` 改读书级 `StyleVoiceCard.lines`：逐字台词 claim + `quote_locations`（`instr` 字面定位 chunk/chapter/offset），`coverage` 明确标注“台词样本、非旧 profile claim 账本”，无数据 `complete=False` 不假装完成。
- **P2 搞怪基调笑点基线**：新增 `style/humor_baseline.py`（`from_chapters` / `for_novel` / `for_project`，零模型）；`corpus_pipeline` 步骤 1b 落 `pipeline_json.humor_baseline`；`engine._humor_rewrite_reason(db, ...)` 恢复旧两条判据（笑点密度 < 基准 50% / 纯对白段 > 基准+0.15），旧书现算 ≤200 章并进程内缓存。
- 合计 **12 文件、+1483/−225**；代码提交 `8699a01`（前置 agent 视图修复 `92fb52d`）。
- 验证：`compileall`/`import app.main` 通过；`--collect-only` 476 文件 / 6893 用例（+35）；定向 18 文件 + 两个脚本型测试（51/51、41/41）全过；前端未改；**本地未跑全量门禁（用户明确许可省时）**，以 CI 远程全量验证：CI `53198235866` **success**（backend/frontend 均 success；HEAD `8699a01`）。


### Round 92：真实库执行 R90 legacy schema 迁移（2027-01-02，运维记录）

- 在 8000 无监听、外部 `VACUUM INTO` 备份（SHA `7C8C2456…2851`）+ dry-run 后，对 `backend/novel_dev.db` 执行 `backend/scripts/drop_legacy_schema.py --apply --allow-real`：删除 `style_distills` / `retrieval_logs` / `rule_quality_stats` 三表与 `projects.style_narrative` 列（72→69 表、35→34 列），行数全保留、`integrity_check=ok`。
- 随后 `ensure_schema()` 建出 R91 的 `style_warnings` 表（70 表）；迁移后副本冒烟：`/api/projects`、`/api/projects/51`（无 `style_narrative`）、`style-engine/status`（`engine_ready=true`）、`kg-v3/style-warnings`（空历史形状）、`workflow` 全部 200。
- 真实库 SHA：`358804018DBC81433B9556697530FC5A3A730104CD2D543B34514456B54C47E4` → **`71EDE3C99E23C1B18ABEBB335344949CFA3AF21D6EF674B3298B0FF36A618A3A`**；备份 `D:/Temp/novel_dev-pre-r90-20270102.db` 与 `D:/Temp/r92-real-backup/…` 保留（各 465MB），回退只需停服后复制回。
- 旧历史审计行（`retrieval_logs` 604、`style_distills` 0、`rule_quality_stats` 汇总）随迁移删除；`style_warnings` 从下一次生成开始写入。
- 证据：`docs/evidence/round92-real-db-migration-20270102/`（`migration_report.md`、`migration.json`、dry-run/apply 原始输出）。


### Round 93：质量验证——多段 A/B 与多书健全性（2027-01-02，验证记录）

- 同书连续 3 段旧 vs 新 A/B（项目 51 / 书 10 / 段 3–5，同 `deepseek-v4.1-flash`）：两侧各 3/3 段落库；旧侧闸门 2/3（段 5 自然段数不足）、新侧 3/3（段 4 长度 136.8% 仍 passed）。两位独立盲评：评审员 1 新 66:旧 64（新胜 2 组）、评审员 2 新 64:旧 55（新胜 3 组）；段 3/4 两位一致判新胜，段 5 分歧。共同问题：跨段箱子/侧袋/信封线索重启、时间线漂移。
- 多书健全性：书 10/11 `ready=True`，书 12 `precision=0.044` → `ready=False`，预检 0 调用抛 `ValueError`；书 11 正向段 1 `passed=false`（5,910 字=预算 328.3%、`repetition=degenerate`、6 条 AI 腔超阈），段 2 恢复（1,862 字、passed）。
- 成本：同口径整链旧 ≈3.41M tokens vs 新 ≈0.56M（旧 ≈6.1×）；生成一步旧 ≈1.23×。
- 用户决定：**长度不做限制**（只记录/提示，不硬拦截、不自动压缩）；**退化复读只提示 + 手动重生成**（不自动重试）。
- 证据：`docs/evidence/round93-quality-validation-20270102/`（`validation_report.md`、`validation.json`、盲评原文、客观指标）。

### Round 94：跨段连续性审计（2027-01-02，只读审计）

- 定位 R93 物件漂移根因：**不是旧/新引擎差异**（两侧 prompt 前 76 行 74–76 行一致），而是共享物件事实层矛盾——KG 同时有 `信封`（程野）与 `牛皮纸信封`（许南）、`story_cards` 逐实体同步不去重、prompt 同时渲染两个 owner；【物品持有事实】块只在当前段有提及才出现；普通项目没有物件连续性守卫。
- 修复方案 P0（KG 物件归并 + story_cards 去重/owner 裁决 + 回填）、P1（物品持有单一账本注入）、P2（普通项目检查，默认只报告）、P3（界面/助手查询纠正）。
- 证据：`docs/evidence/round94-continuity-audit-20270102/`（`continuity_audit.md`/`.json`）。

### Round 95：P0+P1 物品身份归并与物品持有账本（2027-01-02，未发版）

- **P0**：新增 `app/kg/item_identity.py`（保守归并：exact / alias / containment_alias；`信封`+`牛皮纸信封` 合并、两只行李箱不合并；owner 取最新实体、冲突单列）；`story_cards.sync_from_project` 改「一组一卡」；回填脚本 `backend/scripts/backfill_item_identity.py`（dry-run 默认、`--apply --allow-real` 才写）。
- **P1**：新增 `app/kg/item_ledger.py`（一组一行；owner 与设定卡同源；无当前段提及回退全部组；冲突写「另有旧记录」）；`engine._item_holding_text` 接入；`render_for_project` 对 KG 导入的别名卡去重（作者手写卡保留）。
- **真实库**：项目 51 回填只更新 `story_cards` #297（owner 许南→程野、备注追加合并别名/另记持有者），不禁用卡；行数不变、`integrity ok`；WAL checkpoint 后 SHA `71EDE3C9…8A3A` → `DE42CAAE…DD3E`；执行前备份 `D:/Temp/novel_dev-pre-item-identity-20270102.db`（`59C58B72…75CF`）。
- 修复后 prompt：物品持有账本单行 `牛皮纸信封（曾用名：信封、信）：归 程野 持有（KG 属性）；另有旧记录：许南`；道具卡只剩 4 张（别名卡 `信封` 不再渲染）。
- 合计 **8 文件、+1685 / −5**；代码提交 `9f049ef`；验证：`compileall`/`import` 通过、`--collect-only` 478 文件 / 6902 用例、定向 13 文件全过；全量门禁 **tests=6902 failures=0 errors=0 skipped=0，1461.713s（24m21s）**（XML SHA-256 `014969A8F433EBD30155C4EEF891E4E9FD9FFEF039CB1EC76FFE47E7B1E3C8DF`）。
- 证据：`docs/evidence/round95-item-identity-20270102/`（`p0_p1_report.md`、`p0_p1.json`、`dryrun_project51.txt`）。


### Round 96：P2 普通项目物件连续性检查（只报告不阻断，2027-01-02，未发版）

- 新增 `app/generation/object_continuity.py`（确定性、零模型调用）：`possible_holder_conflict`（非账本持有者以把/塞/放/递等动作处置物品；紧邻且不跨标点；句含账本持有者不判）、`object_action_restart`（与前两段同一物件动作句子 LCS≥12 或 10-gram Jaccard≥0.45）、`ledger_conflicts`（账本旧记录结构化列出）。
- 接入 `engine._assemble_quality`（同步/流式）与 `regenerate_segment_stream`：仅当项目有物品账本时写 `quality["object_continuity"]`，最多 3 条 warning「物件连续性提示（仅报告，不阻断）：…」；**不改 `passed`、不触发重写、不阻断**。
- R93 6 段正文基线复跑：旧侧 3 段 0 命中；新侧段 3 命中 1 条 `object_action_restart`（信封描述与上一段高度重合），其余 0；误报收紧（「趁许南…，把信封…」不再误判）。
- 合计 **4 文件、+452**；代码提交 `903dbae`；新测试 5 条；定向回归全过；`--collect-only` 479 文件 / 6907 用例；全量门禁 **tests=6907 failures=0 errors=0 skipped=0，1439.828s（23m59s）**（XML SHA-256 `38B995073A7D382150611CC84E74901444F395277B1B2D04DB9440A6F7367CC7`）。
- 证据：`docs/evidence/round96-object-continuity-report-20270102/`（`p2_report.md`、`r93_baseline_check.json`）。


### Round 97：P3 物件账本只读查询 + 修复后引擎实跑验证（2027-01-02，未发版）

- **R97-1 实跑验证（PASS 8/8）**：真实库副本 + `opencode-go/deepseek-v4.1-flash` 生成项目 51 段 4（63.661s / 17 次 / 42,840 tokens / 1711 字，`passed=True`、`length=ok`、`repetition=ok`）——prompt 物品持有事实只剩单行 `牛皮纸信封（曾用名：信封、信）：归 程野 持有（KG 属性）；另有旧记录：许南`（旧 `权属（own）` 两条 0 次出现）；道具卡 4 张无单独「信封」；`quality.object_continuity={checked_items:4, issues:[], passed:true, ledger_conflicts:[牛皮纸信封/程野/许南]}`。证据 `docs/evidence/round97-p012-verify-20270102/`。
- **P3 只读物件账本**：`app/kg/item_ledger.py` 新增 `project_object_ledger`（一组一行 + `ledger_conflicts` + 设定卡 owner；零模型、只读）；`GET /api/projects/{id}/object-ledger`；助手只读工具 `get_object_ledger` + 动作目录 `object_ledger`；项目页「参考书分析」下新增「物件账本」面板（名称/曾用名/归谁/来源/旧记录/设定卡 owner 不一致提示 + 刷新），`initialize()` 时加载。
- 合计 **9 文件、+362/−1**；代码提交 `217e051`；前端 `vue-tsc` exit 0、vitest 72 文件/621 条、`vite build` exit 0（9.19s）；后端定向 6 文件全过；`--collect-only` 479 文件 / 6910 用例；全量门禁 **tests=6910 failures=0 errors=0 skipped=0，1450.138s（24m10s）**（XML SHA-256 `3602E5562A079C463105E9E0B087F013944D3A9D719DE927AFFF9657857D3711`）。
- 证据：`docs/evidence/round97-object-ledger-p3-20270102/`（`p3_report.md`、`sample_project51.json`）。


### Round 98：P3 物件账本纠正面 + 真实 8000 界面走查（2027-01-02，未发版）

- **纠正面**：`item_ledger.py` 新增 `correct_owner`（组内全部 KG 成员实体 `held_by` + 关联设定卡 `owner`）、`disable_duplicate_card`（仅限同组重复启用的 KG 导入别名卡，置 `enabled=False` 不删行）、`merge_items`（source 写法并入 target 最新实体 `aliases`，由归并规则接管）与 `ledger_duplicate_cards`；均写 `object_ledger_corrections` 审计（新表：`project_id/action/item_name/payload/created_at`，只追加）。`project_object_ledger` 返回新增 `duplicate_cards`。
- **写接口**：`POST /api/projects/{id}/object-ledger/correct-owner`（`{item, owner}`）、`POST .../disable-duplicate`（`{card_id}`）、`POST .../merge`（`{source, target}`）；项目不存在 404、校验失败 400；零模型调用。
- **界面**：物件账本面板每行加「改持有者」内联编辑与「合并到…」；底部列出「待处理重复卡」可「禁用」；三类写操作先在**面板内显示确认卡**（`role="alertdialog"`，确认执行/取消），确认后才写，成功用返回账本刷新并提示；不再使用 `window.confirm`（走查中发现原生确认框无法在后台输入下确认，当日改为面板内确认卡，提交 `0203139`）。
- **真实 8000 浏览器走查**：uvicorn 指向真实库 `VACUUM INTO` 副本（真实库只读、SHA 未变），Edge 新窗口走完 4 步读取 + 三次写操作（牛皮纸信封 程野→许南；禁用重复卡 `信封 #295`；合并 行李箱→二十四寸行李箱），截图 8 张 + 审计/状态 JSON 归档 `docs/evidence/round98-object-ledger-corrections-20270102/ui/`；写入后账本 3 行、`object_ledger_corrections` 3 行、`integrity ok`，API 与助手 `get_object_ledger` 同源一致。
- 合计 **7 文件、+732/−6**；功能提交 `0e4f053` + 确认卡修正 `0203139`；测试新增 4 条（`test_object_ledger.py` 共 7 条）；定向回归全过；前端 `vue-tsc` exit 0、vitest 72 文件/621 条、`vite build` exit 0；`--collect-only` **480 文件 / 6914 用例**；全量门禁 **tests=6914 failures=0 errors=0 skipped=0，1458.288s（24m18s）**（R97 6910，+4；XML SHA-256 `23739C746B4EF46D300A0BA4C437445A8E99B54A4115C92647CB5E0E492940D2`）；CI `53309075222` **success**（backend/frontend 均 success；HEAD `d6dd035`）。
- 证据：`docs/evidence/round98-object-ledger-corrections-20270102/`（`p3_corrections_report.md`、`ui/`、`gate/`、`out/`）。

