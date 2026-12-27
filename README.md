# AI 小说生成器 · AI Novel Generator

> **把"写一部长篇网文"拆成一套可工程化、可验证、可防漂移的全栈生成系统。**
> A full-stack AI novel-generation engine: hybrid RAG retrieval, a knowledge-graph
> drift guard, **bounded hierarchical context**, a **globally-shared style-distillation
> library**, and a **dual-model Writer / Assistant agent architecture** — with a
> verification culture built on byte-level evidence, not vibes.

<p align="center">
  <b>FastAPI</b> · <b>Vue 3 + Vite + TypeScript</b> · <b>SQLAlchemy / SQLite（默认）/ PostgreSQL+pgvector（可选）</b> ·
  <b>RRF Hybrid Retrieval</b> · <b>Knowledge Graph</b> · <b>Agent Workflow</b>
</p>

<p align="center">
  <a href="https://37kr8ly196kgggyob7w.traesite.cn"><b>🔗 在线介绍页 · Live introduction site</b></a>
  &nbsp;|&nbsp;
  <a href="https://37kr8ly196kgggyob7w.traesite.cn/features.html"><b>功能详解 · Features</b></a>
  &nbsp;|&nbsp;
  <a href="https://37kr8ly196kgggyob7w.traesite.cn/architecture.html"><b>架构 · Architecture</b></a>
  &nbsp;|&nbsp;
  <a href="https://37kr8ly196kgggyob7w.traesite.cn/gallery.html"><b>▶ 实测画廊 · Gallery</b></a>
</p>

> 演示站四个页面共用一套深色编辑台视觉，视频与截图都来自启动前后端后的真实操作，
> 非设计稿或后期合成：
>
> - **66 秒产品漫游**（可分章节跳转）：书稿工作台 → 生成控制台 → 语料库 → 我的小说 →
>   助手工作台 → 知识图谱。录屏分两段续播，避免等待段空转。
> - **11 张界面截图**：可分类筛选、点击灯箱放大，覆盖工作台、助手、知识图谱、大纲室、
>   章节大纲、人物卡、素材、剧场、诊断与语料库。
> - 对话生成一段真实发生在 31 万字的长篇里：输入「帮我续写下一段，800 字左右」，助手读取
>   正文与设定后给出推进方向，点开写作面板即流式生成正文。

---

## ✨ Why this belongs on a résumé

This is **not** a "call an LLM in a loop" demo. It is a small production-shaped system
where the hard problems are the ones senior engineers actually care about:

- **Context that doesn't blow up.** Long novels need prior context, but naive full-history
  concatenation explodes token budget. I built a **bounded hierarchical summary tree**
  (segment → volume → main-spine) with a *provable coverage invariant* — the prior-context
  block must continuously cover every segment `1..N` with **no holes**. At 300 segments the
  prior block dropped to **5.4% of the old naive size** (`uncovered == []`), verified
  offline and independently re-audited by a separate operator.
- **A style library you distill once and reuse forever.** Upload a corpus (e.g. *Dream of the
  Red Chamber*), distill its voice into a reusable profile at one of **three tiers**
  (完整 / 平衡 / 快速), and **any project** can apply it. Distillation lands in a
  **globally-shared, idempotent** library — no re-distilling per project.
- **Drift guard via knowledge graph.** Deterministic rule extraction of characters / plot-holes
  / relations feeds *generation-time reminders* so the model doesn't forget open threads or
  contradict established characters.
- **Dual-model agent architecture.** Writer and Assistant roles run on **separate model
  configs** (`ProviderRegistry` two-track), with concurrent isolation, autonomous diagnosis,
  and a **proposal → approval → commit/rollback** workflow for edits. 单条审批的状态转移
  由 **LangGraph 子图**编排（状态机仍是唯一事实来源，见「审批流与 LangGraph 子图」）。
- **Verification as a first-class deliverable.** Every meaningful change ships with an
  offline-verifiable test, a byte-level `sha256` proof that unrelated modules were untouched,
  and an adversarial "try to break it" harness.

---

## 🧭 Architecture

```mermaid
flowchart TD
    Corpus[语料 / Corpus · txt] -->|UTF-8 解析 + 自动分章| Chunks[叙事切分 Chunks]
    Chunks -->|BM25 + 向量 embedding| Store[(SQLite 默认 / PG+pgvector 可选)]
    Chunks -->|LLM 软 schema 抽取（规则兜底）| KG[(知识图谱 KG)]
    KG -->|生成前提醒 reminders| Gen[分段生成环 Generation Loop]
    Store -->|RRF 融合召回| Gen
    Gen -->|段级总结| Tree[层级摘要树 Summary Tree]
    Tree -->|有界前情 compose_prior| Gen
    Gen -->|Writer 续写| LLM1[Writer Model]
    Gen -->|Assistant 诊断/提案| LLM2[Assistant Model]
    Corpus -->|文风蒸馏| Lib[(全局蒸馏库 StyleDistill · 三档)]
    Lib -->|apply 复用| Gen
    Lib -->|叙事档案摘要| Bible[剧情圣经 / 章纲 AI 起草]
    Author[世界观 / 角色卡 / 设定卡] -->|作者意图层| Gen
    Ledger[(伏笔台账 · open)] -->|只注入未回收| Gen
```

**Generation data flow:** `KG reminders` + user **plot-bible** → merged constraints (one
authoritative merge, used twice: static system layer + near-end user reminder) →
`summary_tree.compose_prior` assembles **bounded layered prior** (main-spine / recent / volume)
→ RAG context (M2) → LLM writes → segment summary → append to `generations` + roll into the
summary tree (L1→ lazily L2/L3) → next segment reads the tree.

Every segment also receives the author-side layer: `plot_bible.background`（一句话世界 / 硬规则 /
势力与地点）以及伏笔台账里 **status=open** 的条目；已回收 / 已放弃的伏笔不会再次注入。

---

## 🔁 审批流与 LangGraph 子图

编辑提案仍守原来的产品红线：Assistant 不能写，人审批后系统才落库。
**单条审批的状态转移由 LangGraph 子图编排**，实现在
`backend/app/agents/approval_graph.py`：

- **图里只有三种动作**：`approve` / `reject` / `apply`；未知动作进入 `invalid` 节点，
  直接抛 `InvalidTransition`（路由映射为 409）。
- **状态事实仍在状态机**：`backend/app/agents/proposals.py` 的 `ALLOWED_TRANSITIONS` +
  `validate_action` 是唯一判定。图节点只调用 `approve_proposal` / `reject_proposal` /
  `apply_proposal`，不另抄一份状态集合。
- **刻意留在图外的路径**：批量 `apply-selected`（整批同事务）与版本回滚
  `restore_version` 仍是显式实现；Writer 主链路与工具白名单一字未动。
- **依赖与注入**：`langgraph==1.2.23`（`backend/requirements.txt`）；图在模块级编译一次，
  请求级 SQLAlchemy Session 通过 `RunnableConfig.configurable.db` 注入节点。
- **一致性测试**（仓库根，先激活 `backend/venv`）：

  ```bash
  python -m pytest tests/test_approval_graph.py -q
  ```

  覆盖：pending 直接 apply 被拒、approve 不写业务表、approve→apply 写 Version、
  reject 后不可再 approve、未知动作走 invalid；另断言图的节点/动作集合与
  `ALLOWED_TRANSITIONS` 同源，防止「改了转移表忘了接图」。

对外端点不变：`POST /api/assistant/proposals/{id}/approve|reject|apply`。

---

## ✍️ 作者侧创作层（P0 / P1）

生成链路之外，还有一层「作者意图」数据，优先级高于从正文反推的 KG 事实：

- **世界观**：`plot_bible.background` 存一句话世界 / 硬规则 / 势力与地点，每段提示词都会带上；
  工作台可直接编辑，AI 补全只给建议、作者采纳后才落库。
- **角色卡**：身份 / 能力 / 声纹 / 量级 / 关系六组；声纹包含自称、句长、句末、口头禅、禁用词、
  语气底色。角色卡在居中模态卡片里编辑，支持拖拽调整窗口大小。批量建卡后若仍有角色缺失，
  会自动再补一轮（最多一次），仍失败才交给手动重生成。
- **设定卡视图**：`story_cards` 六类卡（人物 / 势力 / 场景 / 道具 / 规则 / 自定义）。
  角色卡保存、重生成、移除时会按快照**智能合并**：字段仍等于上次同步值才更新，
  作者手改过的字段保留；移除角色时未手改的镜像卡删除、手改过的停用。
- **伏笔台账**：独立表 `foreshadow_ledger`，三态 open / resolved / dropped，
  记录埋设章、计划回收章、实际回收章、依据与回收说明；生成只注入 `open` 条目，
  旧 `plot_bible.foreshadowing` 可通过导入接口迁移。
- **语料前置的引导**：顺序为方向 → 参考语料 → 蒸馏档位 → 题材/故事 → 风格/篇幅/章数/大纲；
  答完蒸馏步骤就后台开跑。剧情圣经与章纲 AI 起草优先读取蒸馏档案，
  蒸馏完成后再用档案重建角色卡也不会覆盖手写卡。
- **按题材动态组装的向导**：步骤登记表（`wizard_registry.py`，23 步 + 8 个题材族）是
  「有哪些步骤、哪些受保护、哪些可跳过」的单一来源；`wizard_planner.py` 在题材确定后
  让模型决定剩余追问顺序，`wizard_guard.py` 校验模型输出（步骤必须在登记表内、受保护步骤
  不许跳过、自定义问题只能落到白名单字段），校验不过就整条丢弃、回落到确定性序列。
  连续失败 2 次即熔断成确定性流程。重排只作用于「最后一个已答步骤之后」，已答前缀不动。
  开关：`WIZARD_PLANNER_MODE` / `WIZARD_PLANNER_MAX_CALLS` / `WIZARD_PLANNER_ATTEMPTS`。
- **生成可信度**：计划未就绪（规划失败 / 仍是占位节点）时，`planning_guard_mode` 可在
  「只报告」与「409 `needs_planning` 阻断」之间切换；扩展规划只允许在权威清单内追加，
  段号不复用。每段落库前记段契约，手动改正文后自动重算总结 / 摘要树 / 图谱，
  `GET /api/projects/{id}/generation-status` 可查最近一次生成状态。
- **KG 角色名过滤**：抽取侧对 2–4 字候选做形态与功能词校验、剔除职业泛称；judge 按书域隔离，
  参考语料里的角色不会被当成作者自己书里的人物。
- **长期记忆**：`assistant_memories` 存作者明确要求记住的偏好（人称、称呼、禁忌），
  每次问答整段进提示词；历史对话可用 `scripts/backfill_assistant_memory.py` 一次性回填。
- **工作台交互**：顶部双轨工作流条展示蒸馏 / 大纲 / 正文各步完成度；KG 工作台分栏 +
  标签懒加载；章纲支持行内编辑；助手工作台支持角色卡弹窗编辑、会话历史与长期记忆。

### 让人物记住前文

在「写作」里直接续写单章。可和助手讨论并确认人物卡的修改，也可在「项目设置 → 生成控制台 → 设定卡 → 人物卡」
填写眼下打算、还不知道的事、说话方式和一两句台词示例。
例如，店主想留住合伙人，平时叫她“小乔”，外人在场时改叫“乔老板”。写手会参考角色卡和前文中
能确定说话人的对白。没有角色卡也能写，听众不明的语气只在跨章重复出现后才会被参考。

展开右侧「审阅 → 本章记忆」，可查看经历、约定、称呼、位置、物件、知情人和行动后果。
点开事件能读到原句，从交接记录跳回前一章。只有经过核验的终稿变化才进入后文。
改稿会使依赖旧版本的记录失效。可以补录当前章，也可在目标章从首个缺口连续补录，
每完成一章就保存一次。遇到冲突先看上一条原文，核对后再继续。停止或刷新后已核实的章节仍然保留。
单章超过 32,000 字、章号重叠、一章多稿或章节缺失时，请先整理正文。系统不会自行猜测哪一稿生效。

### 何时试用分角色合演

日常创作建议先用带角色卡的普通写作。多人各有打算、话不能说破、临场反应会改变结局时，
分场编辑可能提出「让人物先演一场？」。读完本章的角色名单、模型和用量上限后，
选择「普通写作」「取消写作」或「仅本次同意合演」。建议 10 分钟有效，授权只用一次。
直接调用普通生成、聊天中的同意、任务重试和设置项均无法授权。写作中可请求停止，
已经发出的请求仍可能产生费用。可在「本章记忆 → 合演记录」或「运行诊断」核对调用情况。

合演支持 2 至 8 个角色。每个角色独立回应两轮，读取自己的资料、记忆和现场能感知到的事。
编排、世界、协调、场记、对白背景、动作和事务各处理一个环节，最后由写手整合成章。
核心环节失败会回到普通写作，补充环节失败会标记未采用的内容。试演不直接写入章节事实。
若已设置 `CANDIDATE_POOL_SIZE` 大于 1，原有候选中会留一份普通稿作对照，默认只生成一稿。
多人合演可能增加重复对白或让情节停在原地，建议结合成稿和选稿说明判断效果。

### 开篇与费用控制

原创作品在向导初次构思和第一章动笔前，可由模型提供素材池，程序分别抽取要办的事、阻碍与代价。
在「本章记忆 → 开篇种子」可查看本次正文的抽签结果。相同种子和素材池能复现抽签，正文仍有随机性。
指定开头、续写已有作品或快速写作时跳过正文抽签。

以下设置在后端环境中默认开启，设为 `false` 后重启后端即可分别关闭。它们使用兼容的在线模型。
费用按供应商实际用量计算，表中请求次数不含已有的规划、写手、审校与候选稿调用。

| 环境变量 | 每次额外调用 | 生效条件 |
|---|---|---|
| `CHAPTER_STATE_ENABLED` | 每章提取、复核及必要的补证共至多 4 次 | `WORLD_STATE_ENABLED` 和 `CONTINUITY_GUARD_ENABLED` 开启。写前提示还依赖 `CONTINUITY_GUARD_PROMPT_ENABLED` |
| `ENSEMBLE_PROPOSALS_ENABLED` | 判断是否建议至多 1 次。手动批准后另加最多 `7 + 2 × 人数` 次，每次最多 960 个输出 token | 在写作界面发起符合条件的单章创作。开关仅允许建议 |
| `OPENING_SEEDS_ENABLED` | 每次构思或首章抽签至多 1 次 | `PLOT_DESIGN_ENABLED` 开启 |

快速写作跳过上述写前建议、抽签和写后提取。信息来源与持有关系的核对依赖原文证据，
别名、同名物件和含蓄转述仍可能漏判，发现疑点可回到原章核对。

---

## 🎭 三项核心能力（2026-12）

**去 AI 味 · 引擎而非工作台。** 39 条 AI 腔规则（腔调 / 写法 / 排序；带参考语料冲突裁决）先被
`catalog.locate()` 定位到句，再由 `deslop_guard` 定向重写：只改被标记的句子、删除优先，护栏
（字数 92–108%、段数 ±10%、对白不整段删、strict 规则必须真降、总分必须降）不过就**保留原稿**。
最多 3 轮收敛（边际收益 <10% 停手），落 `rounds` / `stop_reason` / `original_text`；「还原这一段」
把正文与摘要一起退回。前端常驻只有**写作面板上的三态开关**（关 / 只报告 / 自动改写）与正文一行
提示，逐轮分数 / 护栏原因 / diff / 豁免 / 再跑一次都在 L3 质量报告的折叠节里——不占界面。
另有隐性文风检测（11 维，参考语料 MAD 基线）以只读行进 L3，不阻断生成。

**文游 · 大分区 + 世界状态引擎。** 五款模式（角色剧场 / 酒馆 / 冒险 / 跑团 / 模拟）挂在
`/projects/:id/play` 分区首页（`play_session` 存档：可继续 / 另开 / 封存）。统一世界状态引擎
（`generation/play_world.py`，纯函数）把每轮 `changes` 聚合为 `objects`（scene / character /
relationship / resource / rule / item），带 R1–R17 代码级校验（未知对象来源、透支拒绝、单位不符
拒绝、`op=set` 只允许 engine、秘密逐字段脱敏…）。分支树 + 显式存档点（从存档点继续不继承之后的
变更）；物品栏结构化（`op/qty/unit/owner`）+ 来源白名单；跑团数值检定（属性/技能修正、DC、
成长写回）；地图与场景移动（`places` 节点 + 邻接表 + 移动代价）。`writer_snapshot()` 把选定分支
投影成作者可用的公开状态（过滤秘密、校验分支路径），正文写作可直接引用某一场排演。

**大纲 · 两段式提案态。** agent 聊天里先出**全书简介 + 分卷走向**（`answer` / `overview` / `volumes`
三键，整份 ≤800 字），作者「同意并深入 / 改一改 / 先不要」之后才展开细节。四道防偷跑闸：schema
`extra="forbid"`、字数上限、提示词禁令、`_DETAIL_MARKS` 正则（命中 → 带原因重试一次 → 仍违规截断并
提示，不静默放行）。确认后 `to_architecture()` 确定性补出时间线（零模型调用），pipeline 跳过
`architecture` 阶段；`proposal_gate()` 做分卷级确定性门禁，`block` → 409 且提案仍 `pending`。

---

## 🛠 Tech stack

| Layer | Choice |
|---|---|
| Backend | **FastAPI** · Python **3.11–3.13**（3.13 实测）· `psycopg2-binary==2.9.13`（含 cp313 wheel）· SQLAlchemy 2 · Pydantic v2 (Strict) |
| Storage | **SQLite（默认，零配置）** · PostgreSQL + **pgvector**（可选，生产规模向量检索） |
| Retrieval | Pure-Python **BM25 × dense-vector RRF fusion** |
| Knowledge graph | LLM soft-schema extractor (v3.0, 批量合并抽取) + deterministic rule extractor 作离线兜底 |
| Generation | Layered-prior engine + segment summary chain · **planning guard / segment contracts** |
| Style | **Globally-shared distillation library**, 3 tiers, idempotent upsert |
| Frontend | **Vue 3 + Vite + TypeScript**, semantic design tokens (WCAG AA) |
| Agents | Writer/Assistant role isolation, `ProviderRegistry` two-track, proposal/approval workflow · **LangGraph approval subgraph**（approve / reject / apply，状态机仍为唯一事实来源） |
| LLM providers | DashScope · 智谱 GLM · OpenRouter · SiliconFlow · MiniMax · OpenAI 兼容 · 本地确定性兜底 |

---

## 🚀 Quick start

### 启动前环境自检

这是只读检查，不会写入数据库，也不会输出 `.env` 中的密钥：

```bash
python scripts/doctor.py
python scripts/doctor.py --json       # 给 CI 或诊断工具读取
python scripts/doctor.py --strict     # warning 也作为失败
```

Windows 用户也可以运行 `scripts\\doctor.cmd`。它会检查 Python、Node.js、npm、
虚拟环境、前端依赖、`.env`、SQLite 文件、端口和正在运行的后端健康状态。
缺少 `backend/.env` 属于警告，因为离线模板仍可启动。检查通过后再运行
`start-dev.bat`，遇到启动问题先保存自检输出和后端日志。

首次安装可以运行 Windows PowerShell 脚本：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
```

脚本会创建缺失的 `backend/venv`，安装后端依赖，按 `package-lock.json` 安装前端依赖，
并且只在 `backend/.env` 不存在时从示例复制。已有配置和数据库不会被覆盖。

```bash
# 0) 环境要求
#    Python 3.11–3.13（3.13 实测）；requirements.txt 会装 psycopg2-binary==2.9.13（带 cp313 wheel）
#    Node 18 / 20 / 22+（Vite 6 的 engines 要求；本仓在 Node 24 实测构建通过）

# 1) 后端：默认 SQLite，零配置，首次启动自动建表
cd backend
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000     # 由此启动时 SQLite 落在 backend/novel_dev.db

# 2) key（可选：不配也能起服务，但能力会降级——见下方「离线能力边界」）
#    EMBEDDING_PROVIDER=dashscope  EMBEDDING_MODEL=text-embedding-v3
#    LLM_PROVIDER=dashscope        LLM_MODEL=qwen-plus

# 3) 前端：按 lock 精确复现安装（回到仓库根再进 frontend）
cd ../frontend
npm ci                 # 必须用 npm ci；npm install 会按 ^ 范围重新解析，装出不同版本
npm run dev            # http://localhost:5173 , /api proxies to :8000
```

Windows **cmd.exe** 用户可直接复制下面这段（本仓已在含单引号的用户目录下实测）：

```bat
:: 窗口 1：后端（在仓库根目录执行）
cd backend
pip install -r requirements.txt
if not exist .env copy .env.example .env
uvicorn app.main:app --reload --port 8000

:: 窗口 2：前端（另开一个 cmd，在仓库根目录执行）
cd frontend
npm ci
npm run dev
```

**什么时候才需要 PostgreSQL。** 默认 SQLite 就能跑完整流程（开发、单机、几千段以内）。
只有确实需要 **pgvector 向量索引 / 生产规模并发** 时才切换：

```bash
docker compose up -d     # 在仓库根执行：起 ankane/pgvector:pg16，映射 5432
# 然后改 backend/.env：
#   注释掉 DATABASE_URL=sqlite:///./novel_dev.db
#   取消注释 DATABASE_URL=postgresql+psycopg2://novel:novel@localhost:5432/novel
```

**种子语料目录。** `/api/novels/seed` 读 `SEED_DIR`（默认 `data/seed`）。相对路径一律按
**仓库根**解析，与在哪个目录启动 uvicorn 无关；目录不存在或不是目录时接口返回 **400**
并回显解析后的绝对路径，不再返回看起来成功的 `200 []`。仓库**不自带语料文本**，
需要自己把拥有使用权的 `.txt` 放进 `data/seed/`（该目录下的 txt 已被 git 忽略），
重复调用按 `source_url` 幂等。

Endpoints（完整列表见服务起来后的 Swagger：`http://localhost:8000/docs`）。
下面所有命令都是**单行、双引号**写法，Windows cmd.exe / PowerShell / macOS / Linux 均可直接复制；
JSON 里的内层引号用 `\"` 转义。

```bash
curl -X POST http://localhost:8000/api/novels/seed                 # 导入 data/seed/*.txt（目录缺失返回 400）
curl -F "file=@小说.txt" http://localhost:8000/api/novels/upload   # upload
curl "http://localhost:8000/api/novels/{id}/search?q=林夜&k=5"      # M2 hybrid search
curl -X POST http://localhost:8000/api/projects -H "Content-Type: application/json" -d "{\"title\":\"我的小说\",\"mode\":\"quick\",\"target_length\":5000}"   # create project
curl -X POST "http://localhost:8000/api/projects/{pid}/build-kg?novel_id={id}"  # M3 KG
curl -X POST http://localhost:8000/api/generate -H "Content-Type: application/json" -d "{\"project_id\":1,\"novel_ids\":[1],\"max_chars\":800}"   # M4 write a segment
curl -X POST http://localhost:8000/api/projects/{pid}/distill -H "Content-Type: application/json" -d "{\"tier\":\"balanced\"}"   # distill style library

# 作者侧创作层
curl http://localhost:8000/api/projects/{pid}/background            # 世界观（一句话世界 / 硬规则 / 势力与地点）
curl -X POST http://localhost:8000/api/projects/{pid}/story-cards/sync   # 从剧情圣经 / KG 补设定卡
curl http://localhost:8000/api/projects/{pid}/foreshadows           # 伏笔台账（open / resolved / dropped）+ KG 联动清单
curl -X POST http://localhost:8000/api/projects/{pid}/foreshadows/import-kg   # 把 KG 未填坑登记进台账（按标题去重）
```

**示例自检。** 上面每条 `curl` 都可以用一条命令核对端点是否真实存在（不需要启动服务）：

```bash
cd backend && python scripts/verify_readme_examples.py
```

脚本会解析本 README 里的 `curl` 示例，逐个比对 FastAPI 路由表并打印 `PASS/FAIL` 与
README 行号；同时检查 `data/seed`、`requirements.txt`、`package-lock.json` 是否存在。
有失败时退出码为 1，可直接放进 CI。文档示例改了就重跑这一条即可。

---

## 🔌 离线能力边界（哪些有兜底，哪些没有）

| 能力 | 缺 key / 缺参考语料时 | 说明 |
|---|---|---|
| Embedding / 混合检索 | ✅ 有兜底 | 自动降级 `LocalFallbackProvider`（确定性哈希词袋向量）+ 纯 Python BM25；链路能跑通，但**语义质量远低于真实模型，仅限开发/测试** |
| 自由生成（无参考语料） | ✅ 有兜底 | 降级 `LocalFallbackLLMProvider`，用确定性模板把角色 / 未填坑 / 前情回显成正文；**不是可发布的正文** |
| **文风蒸馏** | ❌ **没有可用兜底** | 模板只产出占位文本，不产出蒸馏规则。未配可用 key 时整次蒸馏必然失败（全部语料块无规则），不会静默产出一份空档案 |

### 蒸馏失败怎么读

失败报错按**真实原因**分桶，每个桶附一句可执行动作，照做即可定位：

| 桶 | 含义 | 首先检查 |
|---|---|---|
| `no_key` | 没有可用 key | `.env` 的 `DISTILLER_API_KEY` / `WRITER_API_KEY`，或「模型设置」里给蒸馏单独选模型 |
| `auth` | key 无效或无权限 | key 与 `base_url` 是否配套（换渠道要换 key）、key 是否被禁用 |
| `rate_limit` | 限流 / 配额用尽 | 稍后重试或换账号；同渠道换其它免费模型绕不开账号级日限额 |
| `model_not_found` | 模型名不存在 | `providers.yaml` / `.env` 里的模型名（含大小写与后缀） |
| `network` | 不可达 / 超时 | `base_url` 是否可达，代理 / 防火墙 / DNS |
| `truncated` | 输出被截断、JSON 不完整 | 调高 `distiller.max_tokens`，或换不把思维链写进 `content` 的模型 |
| `protocol` | 返回的不是约定 JSON | 换指令遵循更好的模型，确认推理过程没混进 `content` |
| `unknown` | 未归类 | 看后端日志里的原始异常 |

### `distiller_max_tokens = 32768` 为什么这么大

蒸馏一次要输出 11 个维度的规则 JSON，且部分模型把 **reasoning 也计入 completion**。
8192 时实测：30 章三路对照里 deepseek 有 16 章触顶、qwen 30/30 章触顶并有一章整章失败；
单章 completion 峰值 32,805 token、输出文本最长 13,782 字，reasoning 占 completion 的 71%。
调到 32768 后两路截断归零。它是**输出上限**而非每次实际消耗，只有长章或带 reasoning 的模型
才会用满；语料更短或模型更稳时可在 `providers.yaml` 或 `DISTILLER_MAX_TOKENS` 下调。

---

## 🔬 Engineering rigor (the part I'm proudest of)

### 发布门禁

仓库自带 `.github/workflows/quality.yml`。每次 push 或 pull request 会分别执行前端
类型检查、前端测试、生产构建，以及后端 6374 口径 pytest、Python 编译检查。
后端门禁始终生成 `gate.xml` 并作为构建产物上传，发布说明只引用 XML 中的
`tests`、`failures`、`errors` 和 `skipped` 数字，不使用终端最后一行代替证据。

This project treats **evidence** as a deliverable:

- **Bounded prior with a proof.** `compose_prior` always reports `uncovered` (always `[]`);
  a *separate* operator (`test_summary_tree.py`, 73 assertions) re-derives coverage from the
  rendered text and fails if it disagrees. No self-reported truth.
- **Byte-level non-regression.** Refactors ship with a `sha256` comparison proving untouched
  modules are bit-for-bit identical (`verify_determinism.py`).
- **Adversarial verification harnesses.** Sentinel rule (`verify_sentinel.py`, 97 assertions +
  1.16M chars of real corpus, zero false positives), deep-attack suites against the agent
  (`qa4_verify_deep_attacks.py`), and a real-browser end-to-end panel check
  (`_verify_prior_panel.js`, 27 assertions).
- **Build gates.** Frontend ships only when `vue-tsc --noEmit` + `vite build` both pass;
  backend gets a real `uvicorn` HTTP smoke test across the full chain.
- **State machine and graph cannot drift.** `tests/test_approval_graph.py` asserts the
  LangGraph subgraph's node/action sets against `ALLOWED_TRANSITIONS`: adding a transition
  without wiring the graph (or vice versa) fails CI instead of silently diverging.

---

## 🗺 Status & roadmap

**Shipped (M1–M6):** data layer → hybrid retrieval → knowledge-graph drift guard →
segmented generation loop → Vue3 frontend → acceptance. Plus the globally-shared style
distillation library and the dual-model agent workflow.

**Shipped after M6:** KG v3.0 LLM extraction（软 schema + schema 漂移归一，规则抽取保留为
离线兜底）与批量合并抽取 worker；蒸馏失败按因分桶报错；SQLite 默认 + PostgreSQL/pgvector 可选；
前端 lock 可复现安装（`npm ci`）。

**作者侧创作层 P0/P1：** 世界观（一句话世界 / 硬规则 / 势力与地点）；
角色卡六组结构与声纹质量收尾；设定卡视图与角色卡快照智能同步（手改字段保留、移除角色时删/停）；
独立伏笔台账与只注入未回收项的提示词；向导参考语料前置、蒸馏提前启动，剧情圣经 / 章纲接入蒸馏档案；
角色卡与设定卡编辑改为可拖拽缩放的居中模态卡片。

**测试与审批编排：** 组件级 `vitest`（`useModalResize` 拖拽缩放、
工作台的写作执行看板与 KG 登记交互）；LangGraph 审批子图
（`app/agents/approval_graph.py`，只承载单条 approve / reject / apply 的状态转移；
批量 apply-selected 与版本回滚仍走显式实现，Writer 主链路不变）。

**生成可信度与工作台：** 规划就绪闸与权威内扩展规划、段契约、
手动改稿后重同步总结 / 摘要树 / 图谱、叙事 digest；KG 角色名过滤与 judge 书域隔离；
向导角色卡增删改与步骤自愈；双轨工作流条、KG 分栏与章纲行内编辑；长期记忆与历史回填脚本。

**Agent 驱动向导：** 步骤登记表 + 模型规划路线 + 校验器兜底（见上文「按题材动态组装的向导」）。
真实 LLM 端到端跑通悬疑 / 仙侠两条路线，均提交成功；仙侠路线含 `power_system` 一步。

**可私有化交付（阶段 A–D）：** 登录门锁（设 `APP_PASSWORD` 才启用）、密钥静态加密（`APP_SECRET_KEY`）、
Docker 镜像与同源托管；LLM 用量计量 + 成本看板 + 预算护栏（含按项目上限）；评测 / 回归看板
（确定性指标 + 同范围基线对比）；成品导出（TXT / Markdown / EPUB 3）+ AI 内容标识 + 发布前检查。

**三项核心能力（2026-12）：** 去 AI 味引擎化（39 条规则句级定位 + 多轮收敛 + 原稿还原 + 豁免 + 主题信号/正向意象保护）、
文游（大分区 + 世界状态引擎 + 分支树 / 物品栏 / 数值检定 / 地图）、大纲两段式提案态（见上文）。

**Upgrade 3（2026-12-26）：** 真实执行活动流（工具开始/完成、阶段心跳、收尾待确认、刷新快照与本机历史）、
文游阅读舞台与真实数据反馈（session 真读、引擎账本、
preview-check 风险预告、沉浸阅读、真节点地图）、生成链路去 AI 腔闭环与「本场质感卡」、
以及带规模上限的可选闭合性大纲协议 v2（`Plan.closure` + `closure_gate`；须显式 `protocol_version=2`
启用，legacy 默认不变；确定性通过不冒充文学语义通过）。

**Upgrade 4（2026-12-26）：** 五种文游各有专属体验（跑团属性/技能声明→真实检定明细/成长；酒馆对白优先、
公开关系账本与作者私下风向；模拟经营六时段、资源趋势与决策时间线；冒险选项风险语义）+
题材无关的复杂叙事织网 v3（`Plan.story_web` + `story_web_gate`）：嵌套层、因果汇聚、开卷公平线索、
读者/角色知情边界、关系弧与情感债、母题首尾变义、承诺兑现；时间循环只是可选装置，仅它叠加 closure v2。
深度规划页面默认启用 v3 并可调复杂度；确定性门禁只保证结构闭合，不冒充文学评审。

> AI 腔检测已接入重写反馈链路（解决方案库、复发计数与复读闸门）。
> 审批状态机仍是唯一事实来源（`ALLOWED_TRANSITIONS`），子图只负责编排。

---

## 许可证

本项目以 [MIT License](./LICENSE) 开源，版权归 **AI Novel Generator authors** 所有。

- 可以自由使用、复制、修改、合并、发布、分发、再许可和/或销售本软件，只需在副本或实质部分中保留版权声明与许可声明。
- 第三方依赖各自适用其自身许可；本仓库不包含模型权重或 API Key，模型渠道的使用受其各自服务条款约束。
- 软件按「现状」提供，不附带担保；生成内容的使用与发表请自行核对上游模型条款、版权与适用法规。

更多数据与合规说明见 [`docs/LEGAL.md`](docs/LEGAL.md)；部署与安全清单见 [`docs/DEPLOY.md`](docs/DEPLOY.md)。

---

<sub>Scratch harnesses matching `_exp_*` / `_probe_*` / `_verify_*` and local dev databases are
git-ignored and excluded from this repository; the tracked verification scripts cited above live in
`backend/` and `tests/`.</sub>
