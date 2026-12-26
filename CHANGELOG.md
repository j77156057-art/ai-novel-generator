# 变更记录

格式：`## 版本（YYYY-MM-DD）` + 分组条目（新增 / 变更 / 修复 / 安全）。
版本号与根目录 `VERSION` 一致，`/healthz` 的 `version` 字段就是它。

## Upgrade 4（2026-12-26，未发版）

### 新增

- **五种文游模式专属体验**：跑团新增属性/技能声明→同源预告→一次骰子→`check_detail`（修正、总值、难度/规则来源、成长）→账本/writer snapshot 条件投影；酒馆新增对白优先舞台、话题/氛围、公开关系卡与仅作者可见的私下风向；模拟经营新增六时段权威轴、资源仪表、accepted-ledger-only 趋势与逐时段决策记录；冒险选项可带 approach/risk/stakes 元数据并严格 3 项对齐；共享舞台保留极限兼容，模式根 class/配色/组件独立。
- **题材无关复杂叙事织网 v3**：`StoryWeb`（嵌套叙事层、承重因果节点、秘密/公平线索、读者/角色知情授予、承诺、关系弧与情感债、母题变奏、结局汇聚）；`outline_qa/story_web_consistency.story_web_gate` 12 组确定性判定与稳定违规码、预算不截断、`semantic="not_run"`。
- **真正的生成与入口**：`story_architect.py` 装置配方/层方案/母题种子/最低复杂度；v3 pipeline 新增 `story_web` 阶段与 v3-only 审阅补充，整合器/复用产物前后强制拒坏；时间循环装置可选叠加 closure v2；`DeepTurn` 增 `planning_profile/planning_complexity/protocol_version`，`StoryPlanView` 可选 v3/v2/经典并显示织网门禁摘要；`story_web_chapter_guidance`/`story_web_execution_card` 接入分章与写作卡。

### 修复

- 跑团前端选项被原生 select 长选项撑破 390px（57px 溢出）→ `width/max-width 100% + min-width:0`；旧回合无 `check_detail` 不再空白猜测、不补算。
- 酒馆不再让通用战斗式节拍抢主视觉；被拒关系变化不进公开关系/趋势；模拟资源趋势不再无账本可依却伪造曲线。
- `_finish` 不再因 alignment 违规格把 checks 误重置为全绿；`story_web` 预算/对齐违规各组保留 `ok=False`。
- 旧 v2 严格入口只存在测试的问题：HTTP deep 协议现在真正把 `protocol_version/closure_v2/planning_complexity` 注入 context，并兼容旧签名/恢复任务。
- **织网生成健壮性**：`story_architect` 识别否定/排除时间装置（如「不可依赖时间循环」）与双时间线，避免误贴 loop 标签；StoryWeb 提供硬约束速查+正文原文库+按违规逐条的修复 hint（引文门禁不放松）；揭示/兑现节点须落在对应章承重节点（接受 reveal/finale/reversal/payoff/turn，拒 setup/echo）；模型调用对明确网络/限流瞬断做同尝试内短重试，不消耗 3 次纠错机会；整合器可安全 patch `story_web.*` 并由终态门禁复验，风险项写入 answer/memo；分章 guidance 提醒 summary 150–280 字上限。

### 兼容 / 边界

- legacy 与 closure v2 调用数、prompt、检查形状不改；非时间 v3 不要求 `time_model/time_events/trick_points/closure`；时间循环 v3 才叠加 closure v2。`models.py`/`db.py` 未改。
- 织网阶段只做确定性结构闭合与有界重试，不冒充文学评审；不同模型/多题材的生成成功率与文学质量尚未统计或 A/B 盲评；未接入「先出提案→同意并深入」的协议透传；模拟初始资源/独立 KPI 与酒馆持久话题未扩后端模型。

## Upgrade 3（2026-12-26，未发版）

### 新增

- **真实执行活动流**：`exec_event` 增加工具 `start_tool`（执行前 `running`）、不改语义阶段的 `pulse` 心跳、`tool.message` 错误/未执行原因、`done.pending_count` 与可读收尾；前端 `ExecActivity` 重做为当前动作控制台（实时计时、阶段轨、合并行、ARIA、移动端、错误可见），`applyExecEvent` 修乱序回退与终态残留，本机对话历史保存只读执行快照。
- **闭合性大纲协议 v2**：可选 `Plan.closure: ClosureContract` + 纯函数 `outline_qa/closure_consistency.closure_gate`（互逆因果、授权回边、轮次完整、真嵌套、理论前置/代价、公平线索、知识见证、payoff/ending 因果收束、预算）；`evaluate_gate` 接入 `checks["closure"]`；pipeline 在 `protocol_version=2` 下严格生成/重试/拒绝并投影到章纲/写作执行卡。
- **本场质感卡**：`generation/narrative_texture.py` 从真实总纲（当前章到期弧光、已到阶段伏笔、时间线）与公开世界物件生成 ≤900 字正向写法卡，接入首稿与重生成 user prompt；空数据保持提示词逐字节不变。
- **文游舞台 v3**：`/play/:sid` 读取本局排演、local/difficulty/roles 真恢复与锁定、宣布式可达性同源、世界状态读引擎账本（接受/拒绝分列）、tabletop 只读检定预告/难度档/选择卡、沉浸阅读模式、真实场景底图与人物印章、原件重建的 PlaceMap 节点图、PlayHub 中文与移动端/错误反馈。

### 修复

- 正文流心跳把「写正文」打回「思考」且不恢复；`done` 覆盖瞬逝 `needs_human` 后不可读；SSE 失败回退 `/qa` 留下旧错误阶段与旧步骤；工具轮异常静默降级。
- deslop 把参考语料 `conflict` 规则算进 hits/score/force_gaze/反馈；纯主题明示句无法进入改写候选、删除主题句因分数上升被拒；跨轮累计可删到原文约 78%；不拒绝新增 high；丢弃 `p_lyric_close` 正向指标；重生成丢失语感合同/镜头/目录与去 AI 腔。
- `prose_contract` 的反抒情句与「允许意象收束」提示冲突；文游 declared 可达性回退全联通与后端矛盾、被拒变化当事实展示、角色/模式 422 从 UI 可达、存档点用 turn_id 当回数、多数步骤与焦点/aria 缺口。

### 变更

- `ExecState` / `AssistantChatStreamEvent` / `GenerationQuality` 类型补齐（`maxSeq/message/pendingCount`、`exec_event` 联合、`positive/conflicts`）。

## 1.0.0（2026-12-25）

**阶段 A · 可私有化交付**：让这套东西能被「装到别人自己的机器上、数据不出门」地用起来。
全部能力**默认关闭**——不设 `APP_PASSWORD` / `APP_SECRET_KEY` 时，行为与 0.x 逐字节等价，
既有 5510 条断言零改动。

> 唯一一处**有意的默认收紧**：CORS 不再默认放开（`allow_origins` 从 `["*"]` 变为
> `APP_CORS_ORIGINS`，留空 = 同源不收跨站）。同源部署（Vite `/api` 代理、后端同源托管
> 前端产物）不受影响；要跨端口/跨域直连见 `docs/DEPLOY.md` §3。详见下方「变更」。

### 新增

- **版本基线**：根 `VERSION`（`1.0.0`）+ `backend/app/version.py`
  （`read_version()` / `resolve_build_id()`）；`/healthz` 新增 `version` / `version_source` /
  `build_id` / `secrets_unreadable` 四个键（旧键一个不动）。
  `ok` 判据要求 `build_id != "unknown"`：镜像里文件 mtime 是构建时间，光看 `build_time`
  说明不了「跑的是不是当前代码」。
- **登录门锁**（设 `APP_PASSWORD` 才启用）：`backend/app/security/auth.py` 纯 ASGI 中间件
  （**不用** `BaseHTTPMiddleware`，否则与 SSE 流冲突）+ 进程内会话（12h TTL、最多 8 条、
  超限淘汰最旧）+ 每 IP 5 次/60 秒失败限流。白名单三条：`/healthz`、`/api/auth/login`、
  以及**前端壳与静态资源**（`GET`/`HEAD` 且非 `/api/*`，否则浏览器加载不出登录页）；
  其余一律 401 `{"detail": "需要登录"}`——**业务数据全在 `/api/*` 后面**，
  `/docs`、`/redoc`、`/openapi.json`、`/health` 这几条运维面也要登录。
  新增 `POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/session`。
- **密钥静态加密**（设 `APP_SECRET_KEY` 才启用）：`backend/app/security/secret_box.py`，
  形态 `enc:v1:<Fernet>`，只加密 `*.api_key` 与 `web_search.api_key`；
  **绝不动 `kg.worker.*`**（那边用 SQL 字符串比较时间戳，加密即崩）。
  写入点 2 处、读取点 5 处全链路透明解密。离线回填工具 `scripts/encrypt_settings.py`
  （默认预演，`--apply` 才写，幂等）。
- **容器化与同源托管**：`Dockerfile`（node:22 构建前端 → python:3.12-slim 运行，非 root uid
  10001，HEALTHCHECK 用镜像内 python 打 `/healthz`）、`.dockerignore`、
  `docker-compose.yml` 的 `app` 服务（`db` 降级为 `--profile postgres`）；
  `backend/app/spa.py` 同源托管前端产物（`STATIC_DIR` 存在才挂）；
  `BACKUP_DIR` 可配（容器里落 `/data/backups`）。
- **前端登录**：`frontend/src/views/LoginView.vue` + `/login` 路由 + 全局前置守卫；
  三处 `fetch` 统一处理 401（含 SSE）避免「过期后一直转圈」。
- **合规物**：根 `LICENSE`（专有许可，保留所有权利 + 单独授权）、`docs/LEGAL.md`
  （许可范围 / 无担保 / 数据落盘清单 / 出网清单 / 不遥测声明 / 本阶段不做生成式 AI 备案的依据
  与阶段 C 必须补的项）、`docs/DEPLOY.md`（部署 · 备份 · 升级回滚 · 丢 key 处置）。
- `backend/app/config.py` 新增 `app_password` / `app_secret_key` / `app_session_ttl_hours` /
  `app_cookie_secure` / `app_cors_origins` / `build_id` / `static_dir` / `backup_dir`；
  `.env.example` 补齐这些说明与 5 个缺失的渠道 key 名。
- 依赖新增 `cryptography==51.0.1`（仅加密功能用到，未设 `APP_SECRET_KEY` 时不初始化）。
- `scripts/doctor.py` 增三项自检：口令是否设（且 ≥8 位）、加密口令是否设、备份目录/数据卷可写。

### 变更

- **备份下载不再现造整库**：`GET /api/diagnostics/backup/download` 改为**必须带 `filename`**
  （缺失 / 含 `..` / 绝对路径 / 非 `.db` → 422；不存在 → 404），只发已存在的文件。
  以前每次 GET 都现场拷一份整库（600MB+ 起）。
  `POST /api/diagnostics/backup` 的 `download_url` 相应带上 `?filename=…`；
  前端「下载诊断备份」= 先建一份再按返回的 filename 下载。
- **CORS 收窄（有意的默认行为变更）**：`allow_origins` 从 `APP_CORS_ORIGINS`（逗号分隔）
  来，**留空即不放开跨站**（同源托管不需要 CORS）。此前是 `["*"]`。
  影响面：跨端口直连（Vite `5173 → 8000` **不走代理**、或以浏览器直连另一个源）会
  预检 400、响应无 `ACAO`；要放开就把来源写进 `APP_CORS_ORIGINS`。
  实际不受影响：Vite `/api` 代理同源、容器内前端产物由后端同源托管。
  除此之外，不设 `APP_PASSWORD`/`APP_SECRET_KEY` 时行为与 0.x 一致。
- 前端 `package.json` 版本 `0.1.0` → `1.0.0`（与 `VERSION` 对齐）。

### 安全

- 口令比较走 `sha256` + `hmac.compare_digest`（长度不同也常数时间）；登录/登出写审计日志
  `event=auth.login …`，**不记口令**。登出在服务端**真删**会话记录（只清 cookie 等于没退）。
- `APP_PASSWORD` 非空但 <8 字符 → 启动期 fail fast（不静默启用弱口令）。
- `.dockerignore` 排除本机 `.env*` 与 `*.db`：真机密钥与真实数据不会随构建上下文进镜像层。

### 已知边界

- 会话在进程内：`--workers 1` 是硬要求，重启即登出；多 worker 需改用共享会话存储。
- `APP_SECRET_KEY` 一旦产生了密文就**不能更换**（本期不做重加密迁移），丢了只能重新填 key。
- 设了 `APP_PASSWORD` 后 `/docs`、`/redoc`、`/openapi.json`、`/health` 也要登录（只有
  `/healthz`、登录接口、前端壳放行）。

### 阶段 B · 成本看板（Writer 计量 / 预算护栏）

把「花了多少 token、值多少钱、还剩多少预算」从日志搬进库里与看板上。**默认不限制**：
不设预算上限时与阶段 B 之前逐字节等价；不配置单价时只记 token、成本显示「未计价」，
不把未知当 0 元。

- **计量**：新表 `llm_usage_events`（`models.LlmUsageEvent`，由 `create_all` 自动建，零迁移项）。
  由 `llm/provider.py` 的成功出口统一写入：角色（writer / assistant / distiller / kg_extract /
  unknown）、渠道、实际应答模型、prompt / completion / reasoning / cached / total tokens、
  流式标记、finish_reason、本地日期 `usage_date`、项目与来源（`usage_scope` contextvar，缺省 NULL）。
  流式渠道不回 usage 也记一行（tokens 为 NULL，计入「未上报用量」）；写入失败只告警，绝不影响调用。
- **计价**：单价在成本看板配置（`app_settings` 的 `usage.pricing_json`，元 / 百万 token，
  键 `渠道:模型`，`渠道:*` 通配）。**不内置任何价格**——未配单价的调用 `cost_cny = NULL`，
  不虚构成本、不参与预算累计（看板单独显示未计价调用数）。
- **成本看板**：`GET /api/usage/summary?days=30`（`days` 1..366）+ `GET/PUT /api/usage/config`；
  前端 `/usage`（`UsageView.vue`，顶栏工具区「成本看板」硬币图标入口）：预算状态条
  （今日/本月进度与 402 拦截态）、总览卡片、每日趋势（有定价按元画、未定价按调用次数画）、
  按角色/模型聚合、最近调用明细、预算与单价设置（窗口内未定价模型可一键填入）。
- **预算护栏**：可配日/月上限（元，0 = 不限）+ `enforce` 开关（默认开，只有设了上限才生效）。
  超限且启用拦截时：`/api/generate`、`/api/generate-stream`、`/api/regenerate-stream`、
  `/api/generate-loop` 在调模型前返回 **402**（`detail.error = "budget_exceeded"`，带
  scope / 已用 / 上限 / 中文说明）；provider 层 `pre_call_guard` 在真实调用前兜底
  （非路由入口同样被拦，抛 `BudgetExceededError`，继承 `RuntimeError` 不破坏既有兜底链）。
  关闭 `enforce` 时仅在看板显示「已超出」、不拦；读配置/汇总异常时告警并放行（旁路控制不拖垮生成）。
- **时区**：按日/按月的切分用 `USAGE_UTC_OFFSET_HOURS`（默认 `8`，东八区），不是 UTC 日切。
- **测试**：新增 `tests/test_llm_metering.py`（35 条）+ `tests/test_usage_api.py`（29 条），
  共 64 条：定价校验/解析、计量写入与上下文、预算状态与拦截、汇总补零与聚合、
  provider 出口接线（guard 在请求前 / 成功调用落库 / role 标签）、`/api/usage/*` 契约与 402。
  既有 5615 条断言零改动。
- **边界**：预算拦截只能拦住「调用前已超限」——单次长调用（如整章生成）期间发生的花费要等
  下一次调用才会被拦；不计价的模型不产生金额，也不受预算约束（会显示未计价调用数）。
  计量写入是每次调用一行的同步短事务（SQLite WAL、单 worker），不改变既有调用语义。

### 阶段 B 扩展 · 按项目维度的预算护栏（2026-12-25）

阶段 B 留了两处尾巴：`llm_usage_events.project_id` / `source` 两列虽然建了，但生成入口
从没调过 `usage_scope`，两列恒为 NULL；预算也只有全局一档。本次补齐。

- **项目归属计量**：`/api/generate`、`/api/generate-stream`、`/api/regenerate-stream`、
  `/api/generate-loop` 在调引擎期间设置 `usage_scope(project_id, source)`，真实 LLM 调用
  落库的 `project_id` / `source` 从此有值。流式入口用 `_scoped_stream` 逐次 `next()`
  套上下文——不能整个 `for` 循环外包 `with usage_scope(...)`：SSE 生成器由线程池逐次
  `next()` 推进，ContextVar 的 token 必须在创建它的同一个 Context 里 reset，否则
  「Token was created in a different Context」会把整条流打断（首轮门禁实测 6 条流式用例
  因此失败，已修）。
- **按项目预算**：`app_settings` 新增 `usage.project_budgets_json`
  （`{"<项目ID>": {"daily_limit_cny": .., "monthly_limit_cny": ..}}`）。
  **与全局上限同时生效**（任一超限即拦）：全局超限的 scope 仍是 `daily` / `monthly`
  （优先，保持既有语义）；项目超限的 scope 为 `project_daily` / `project_monthly` 且
  402 detail 带 `project_id`，消息写「本项目（#id）…」。项目只累计自己 `project_id`
  的已计价调用；`enforce` 关闭时照旧只提醒不拦；全 0 条目归一化移除。
- **API**：`PUT /api/usage/config` 增加 `project_budgets`（整张覆盖，`{}` 清空；
  坏键/坏值 400）；`GET /api/usage/config` 回显；`GET /api/usage/summary` 新增
  `by_project`（窗口内按项目聚合，含项目标题，NULL 归属不计入）与 `project_budgets`
  （已配置项目的今日/本月已用、exceeded/blocked 状态）。
- **前端** `/usage`：新增「按项目用量」面板；设置区新增「项目预算」编辑（下拉选项目 +
  日/月上限 + 当前已用/已拦截状态）。
- **测试**：新增 22 条（`tests/test_llm_metering.py` 17 + `tests/test_usage_api.py` 5）：
  项目预算校验/解析、项目级超限与全局优先级、别的项目不受影响、summary 的
  `by_project`/`project_budgets`、402 `project_daily` 契约、`usage_scope` 接线
  （同步 `/generate` 与流式 `/generate-stream` 真实进入引擎时上下文正确且退出恢复）。
- **边界**：项目维度只覆盖 writer 生成四入口（正文 / 流式 / 重写 / 连写）；助手、蒸馏、
  KG 抽取等其它入口仍只受全局预算约束、`project_id` 为 NULL。
- **全量门禁（5701 口径，XML）**：`tests=5701 failures=0 errors=0 skipped=2`（含 2 轮：
  首轮暴露流式 ContextVar 跨 yield 缺陷 6 条红 → 修 `_scoped_stream` 后全绿）。

### 阶段 C · 评测 / 回归看板（2026-12-25）

给「换模型 / 调提示词 / 改规则」一个能自查质量的落点：对已落库正文跑**确定性**指标，
与同范围上一次评测自动比基线，朝坏方向变差即标回归。**零 LLM、零网络、不依赖参考语料**，
同一份正文重跑结果一致。

- **新表** `eval_runs`（`models.EvalRun`，`create_all` 自动建，无迁移项、无外键）。
  一次运行存聚合指标、逐章明细、基线 run id、delta、回归项列表（JSON 快照：基线记录
  之后被删也不影响历史展示）。
- **指标（7 项，离线可复现）**：`template_per_k` 套路词密度（低好）、
  `repetition_coverage` 重复句覆盖（低好）、`unique_sentence_ratio` 句去重率（高好）、
  `dup20` 20-gram 重复率（低好）、`dialogue_ratio` 对白占比（中性，与生成闸门同一把尺）、
  `avg_chars` 章均字数（中性）、`avg_sentence_len` 平均句长（中性）。复用
  `app.ai_detection.features.extract` / `app.generation.repetition` / `app.style.stylometry`，
  不另写平行口径。
- **基线 / 回归**：基线 = **同范围**（同一项目 / 同为「全部项目」）上一次评测；仅方向性
  指标朝坏方向**严格变差**即标回归（不设魔法阈值，delta 与 regressed 随记录落库）；
  中性指标只展示变化量、不判好坏；首次评测无基线。
- **API**：`POST /api/eval/runs`（`{project_id?, label?}`，project_id 省略 = 全部项目；
  项目不存在 404 / 没有可评测正文 400 / 不创建空评测 / 单次上限 2000 章）、
  `GET /api/eval/runs?limit=20`（摘要 + 指标定义）、`GET /api/eval/runs/{id}`
  （逐章明细 + 基线对比）。
- **前端** `/eval` 评测看板（`EvalView.vue`，顶栏工具区烧瓶图标入口）：选范围 + 标签 →
  运行评测；结论条（回归项 / 无回归 / 首次）；7 个指标卡（值、较基线变化、好坏色、回归标）；
  逐章明细；历史评测列表可点击切换。
- **测试**：新增 `tests/test_eval_board.py`（11 条）：指标确定性与方向一致性、空文本、
  聚合均值、回归方向与中性不判、基线隔离（项目 / 全部）、错误条件不落空记录、
  章节上限与 label 截断、列表/详情、HTTP 契约（404/400/422）。
- **边界**：评的是「已落库正文」的质量，不重新调用模型生成样本（换模型后的效果对比仍需
  先各自生成再评）；指标是启发式代理（`template_per_k` 依赖套路词表），不是来源鉴定；
  中性指标不做回归判定；`app.ai_detection.detect` 的 `overall_score` 依赖参考语料基线、
  无参考语料时恒为 0，故未采用为指标。
- **全量门禁（5712 口径，XML）**：`tests=5712 failures=0 errors=0 skipped=2`。

### 阶段 D · 成品导出、AI 内容标识与发布前检查（2026-12-25）

把作品变成「能拿出去发布」的成品：TXT 之外新增 Markdown 与 EPUB 3；导出物默认带 AI
生成内容标识（可关）；导出前一次调用给出发布前检查结论。**零 DDL、零新依赖**。

- **统一导出** `GET /api/projects/{id}/export?format=txt|md|epub&ai_label=&force=`：TXT 与旧
  `export-txt` **逐字节一致**（旧端点与前端「导出 txt」按钮行为不变）；参数非法 422 /
  项目不存在 404 / 无正文 400；响应头 `X-Export-Format` / `X-AI-Label` / `X-Preflight-Status`。
- **EPUB 3**：`backend/app/exporting.py` 用标准库 `zipfile` 生成（`mimetype` 首条 STORED、
  `META-INF/container.xml`、`OEBPS/content.opf`、`nav.xhtml`、逐章 xhtml、固定时间戳，
  `dc:identifier` = uuid5(项目 + plain_txt sha256)）；同输入逐字节可复现；章节分组与
  `_export_body` 同口径。
- **AI 生成内容标识**：默认开启（`ai_label=true`），写入文件头 + 每章末 + EPUB
  `dc:description` / `dc:contributor` / `notice.xhtml`；`ai_label=false` 导出物不留任何 AI 痕迹；
  正文全部为作者手写（`source=user`）时 `X-AI-Label: not_applicable`（不写标识）。
- **发布前检查** `GET /api/projects/{id}/preflight`（`backend/app/preflight.py`；只读、零 LLM、
  不落库）：固定 5 项 `body` / `word_count` / `coherence` / `continuity` / `eval_regression`，
  聚合 `ok|warn|block`；block 仅两类（无正文、未确认的 coherence blocking finding）。
- **阻断联动**：preflight 为 block 且 `force=false` → 导出 **409**（中文 detail）；
  `force=true` 可越闸；warn 不阻断。
- **前端**：`ProjectWorkspace.vue` 新增「导出成品…」按钮与导出面板（格式、AI 标识开关、检查结果、
  block 时「仍要导出」）；展示纯函数抽到 `utils/preflightDisplay.ts`；原「导出 txt」一行未动。
- **测试**：`tests/test_stage_d_export.py`（54 条）+ `frontend/tests/vitest/preflightDisplay.test.ts`
  + `exportPanel.test.ts`（9 条）；既有 5712 条断言零改动。
- **边界**：导出与检查都只读、不落库、不调模型（评的是已落库正文）；`dc:creator` 固定「未署名」；
  关闭 AI 标识不留审计记录；跨章连续性报告 `stale` 一律跳过。
- **全量门禁（5766 口径，XML）**：`tests=5766 failures=0 errors=0 skipped=2`
  （临时目录下 `gate-20261225-stage_d4.xml`）。前两轮各 1 条红是**本机环境噪声**：
  会话设了指向固定临时目录的 `PYTEST_DEBUG_TEMPROOT`，旧临时目录累积后子进程
  pytest 垃圾回收被 safe-delete 钩子拦下（>50 文件）→ `test_seed_dir_resolution` 退出码 1；
  改用全新临时根后全绿（该脚本单独跑同样 exit 0，5 条断言全过）。
