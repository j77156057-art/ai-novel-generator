# 私有化部署手册（阶段 A · 1.0.0）

面向「一台自己的机器 / 一台自己的容器，数据不出门」的部署方式。
默认**单容器 + SQLite + 同源托管前端**：一条命令起，不需要 nginx，不需要 Postgres。

> 只想本机开发跑起来？用根目录 `start-dev.bat` 就够，本文件讲的是**交付给别人的那套**。

---

## 1. 三步起服务（Docker，推荐）

```bash
# 1) 准备配置：口令与渠道 key 都在这里，别提交进版本库
cp backend/.env.example .env
#    必改：APP_PASSWORD=<至少 8 位口令>
#    要用模型：填对应渠道的 *_API_KEY（见下表）
#    可选：APP_SECRET_KEY=<一串长随机串>（库里 key 加密存）

# 2) 构建（BUILD_ID 进镜像，/healthz 里能看到）
docker build -t ai-novel-generator:1.0.0 \
  --build-arg BUILD_ID=$(git rev-parse --short HEAD) .

# 3) 起
docker compose up -d --build
#    浏览器打开 http://<主机>:8000 → 输入 APP_PASSWORD
```

健康检查（容器自带 HEALTHCHECK，也可手打）：

```bash
curl -s http://127.0.0.1:8000/healthz | python -m json.tool
```

`/healthz` 里该看的四个字段：

| 字段 | 含义 |
|------|------|
| `ok` | `build_time <= started_at` **且** `build_id != "unknown"`。`false` = 代码比进程新（要重启），或镜像没带构建标识（构建时漏了 `--build-arg BUILD_ID=`） |
| `version` | 仓库根 `VERSION` 的值（1.0.0）。来源见 `version_source`：`file` = 读到了 `VERSION`，`default` = 文件缺失回落 `0.0.0`（镜像里出现 `default` 说明构建上下文漏了 `COPY VERSION`） |
| `build_id` | 就是构建时传进去的那个；和 `docker image inspect` 的构建参数对一眼即可确认「跑的是哪个镜像」 |
| `secrets_unreadable` | 进程启动以来解不开的密文次数。非 0 说明 `APP_SECRET_KEY` 换了/清了（见 §6） |

## 2. 不用 Docker（裸机）

```bash
# 后端
python -m venv backend/venv
backend/venv/bin/pip install -r backend/requirements.txt
# 前端产物（也可以不构建：直接用 Vite dev :5173 代理 /api）
cd frontend && npm ci && npm run build && cd ..
# 起（STATIC_DIR 可省：默认就是 frontend/dist）
APP_PASSWORD=<至少 8 位口令> DATABASE_URL=sqlite:///./novel.db \
  backend/venv/bin/uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --workers 1
```

## 3. 环境变量表

**门锁 / 交付（阶段 A 新增，全部默认关闭）**

> 例外提醒：这一组里**只有 CORS 是「默认收紧」**（`allow_origins` 由 0.x 的 `["*"]` 变为
> `APP_CORS_ORIGINS`，留空 = 同源不收跨站）。跨端口直连（Vite `5173 → 8000` 不走代理）
> 会预检 400、响应无 `ACAO`；要放开就把来源写进 `APP_CORS_ORIGINS`（如
> `http://127.0.0.1:5173`）。同源部署（Vite `/api` 代理、后端同源托管产物）不受影响。

| 变量 | 默认 | 说明 |
|------|------|------|
| `APP_PASSWORD` | 空 | 站点口令。**空 = 不启用登录**（与改造前完全等价）。非空必须 ≥8 字符，否则启动即报错。设了之后：`/healthz`、`/api/auth/login`、以及**前端壳与静态资源**（`GET`/`HEAD` 且非 `/api/*`）放行，其余全要登录——**数据全在 `/api/*` 后面**，`/docs`、`/redoc`、`/openapi.json`、`/health` 也要登录 |
| `APP_SESSION_TTL_HOURS` | `12` | 会话有效期（小时） |
| `APP_COOKIE_SECURE` | `false` | 给 cookie 加 `Secure`。https 反代正常会自动带；反代没传 `X-Forwarded-Proto` 时用它兜住 |
| `APP_CORS_ORIGINS` | 空 | 允许跨站携带 cookie 的来源（逗号分隔）。**空 = 同源**（同源托管时不需要它）。要跨端口直连开发态就必须写这里 |
| `APP_SECRET_KEY` | 空 | 密钥静态加密口令。**空 = api_key 明文落库**（与改造前一致）。设了则落库为 `enc:v1:…`，读出自动解密。**设了就别再改/清**（§6） |
| `BUILD_ID` | 空 | 构建标识。空 → 回落 `git rev-parse --short HEAD` → 再回落 `unknown`（`unknown` 会让 `/healthz` 的 `ok` 变 false） |
| `STATIC_DIR` | 空 | 前端产物目录。空 → 仓库根 `frontend/dist`；目录不存在则不挂同源托管（不报错） |
| `BACKUP_DIR` | 空 | 备份目录。空 → 仓库 `experiments/diagnostics/backups`。容器里指向 `/data/backups` |
| `USAGE_UTC_OFFSET_HOURS` | `8` | 阶段 B · 成本看板：把 UTC 时刻换算成「本地日期」的时区偏移（小时）。决定按日/按月的成本聚合与预算「今天/本月」的重置时刻；不在东八区就改它（如 `-5`、`5.5`） |

**数据 / 模型**（原有，只列最关键的；完整清单见 `backend/.env.example`）

| 变量 | 默认 | 说明 |
|------|------|------|
| `DATABASE_URL` | `sqlite:///./novel_dev.db` | 容器里是 `sqlite:////data/novel.db`（4 个斜杠 = 绝对路径，落在数据卷上） |
| `SEED_DIR` | `data/seed` | 种子语料目录（相对路径按仓库根解析）。容器里是 `/app/data/seed` |
| `DASHSCOPE_API_KEY` / `ZHIPU_API_KEY` / `MINIMAX_API_KEY` / `SILICONFLOW_API_KEY` / `OPENROUTER_API_KEY` / `OPENAI_API_KEY` / `OPENCODE_GO_API_KEY` / `LOCAL_LLM_API_KEY` | 空 | 各渠道 key。留空则该渠道不可用（自动降级本地模板） |
| `COMMAND_CODE_GOAT_KEY` | 空 | Command Code 网关 key，**只从环境变量读**、不落库 |
| `WEB_SEARCH_*` | 关 | 联网搜索（Tavily / Brave / Serper / 博查 / Exa / SearXNG） |

## 4. 数据卷

**这个应用的持久数据只有一处：`/data`（命名卷 `novel-data`）。**

```
/data/novel.db          主库（SQLite）
/data/backups/*.db      诊断中心「创建备份」产出的备份
/data/backups/restored/ 恢复到副本（不覆盖主库）
```

- 容器可以随便删掉重建：`docker compose down && docker compose up -d --build`，数据都在卷里。
- 想搬走：`docker run --rm -v novel-data:/data -v "$PWD:/out" alpine tar czf /out/novel-data.tgz -C /data .`
- ⚠️ **绑挂载（bind mount）注意 uid**：容器用 uid `10001`（非 root）跑。`-v ./data:/data` 时宿主目录要 `chown 10001`，否则启动时建不了库（`docs/doctor.py` 的「数据卷 /data 可写」这项会直接报出来）。
- 模型 key 存在**库里**（`app_settings` 表，设置页写入），不在环境变量里——所以备份 `.db` 等于备份了 key。设了 `APP_SECRET_KEY` 才只有密文。

## 5. 备份与恢复

界面：诊断中心 → 「备份」。或者命令行：

```bash
# 备份（用 SQLite 原生 backup API，不锁死主库）
docker compose exec app python -c "from app.routers.diagnostics import _make_backup; print(_make_backup().name)"
# 下载指定文件（**必须带 filename**；缺/带 .. / 绝对路径/非 .db → 422）
curl -OJ "http://127.0.0.1:8000/api/diagnostics/backup/download?filename=<文件名>"
```

> 阶段 A 起 `GET /api/diagnostics/backup/download` **不再每次 GET 现造一份整库备份**：
> 以前一边点下载一边多出一份 600MB+ 的拷贝。现在只发**已存在**的文件，文件名由
> `POST /api/diagnostics/backup` 返回的 `download_url` 带过来。

恢复（**不覆盖主库**，先恢复到副本再手工替换）：

1. 诊断中心 → 备份列表 → 「恢复到副本」→ 得到 `<名字>-restore-<时间戳>.db`；
2. 校验：`sqlite3 <副本> "PRAGMA quick_check;"` → 期望 `ok`；
3. 停服务 → 备份现有 `/data/novel.db` → 用副本替换 → 起服务。

## 6. 丢了 `APP_SECRET_KEY` 怎么办

`APP_SECRET_KEY` **不是**用来登录的，它是「把库里 api_key 加密再存」的那把钥匙。
症状与处置：

| 症状 | 病因 | 处置 |
|------|------|------|
| `/healthz` 的 `secrets_unreadable` > 0 | 口令被换/清空了，老密文解不开 | 把 `APP_SECRET_KEY` **改回原值**即可全部救回（密文还在库里）。找不到原值就只能重新填一遍 key |
| 设置页显示「已配置」但调用厂商 401 | 同上，key 解密失败读成空/读到密文 | 同上 |
| 还没设 `APP_SECRET_KEY`，只是想让**已有**的明文 key 变密文 | 加密只作用于「设了口令之后写入的值」 | `APP_SECRET_KEY=... python scripts/encrypt_settings.py`（默认预演，看清要改哪些键）→ 再 `--apply`。幂等，可重复跑 |

**换钥匙没有迁移路径**（本期不做重加密）：要换就先解回明文（`APP_SECRET_KEY=<老值> python scripts/encrypt_settings.py --decrypt` 不支持——直接改回老值即可），再在设置页重新保存一次 key。

> 不加解密脚本是有意的：一个能批量吐明文 key 的脚本，等于给「拿到机器的人」多留一扇门。

## 7. 升级与回滚

```bash
# 升级
docker compose down            # 只停，不删卷
docker build -t ai-novel-generator:1.0.1 --build-arg BUILD_ID=$(git rev-parse --short HEAD) .
APP_VERSION=1.0.1 docker compose up -d

# 回滚（镜像标签 + 之前那份备份）
docker compose down
docker compose exec app python -c "..."   # 或直接把 /data/backups/ 里的 .db 拷回 novel.db
APP_VERSION=1.0.0 docker compose up -d
```

- **表结构不变更**：阶段 A 零迁移（不新增表、不新增列），升级只需重启；老库直接能被新版本打开。
- 回滚安全前提：升级前先做一次备份（诊断中心或 §5 的命令）。升级后若新版本写过数据，回滚要连库一起回滚。

## 8. 安全清单（交付前逐条打勾）

- [ ] `APP_PASSWORD` 已设且 ≥8 位（`curl http://<主机>:8000/api/diagnostics` 应回 401）
- [ ] `APP_SECRET_KEY` 已设且**已单独留存**（丢了等于所有 key 要重填）
- [ ] `.env` 没有进版本库（`.gitignore` 已覆盖 `.env*`，只白名单 `.env.example`）
- [ ] 公网暴露时前面套 https 反代（cookie 的 `Secure` 才会带；或 `APP_COOKIE_SECURE=true`）
- [ ] `/data` 卷在备份策略里
- [ ] 不需要的渠道 key 留空（少一个 key 少一处泄露面）
- [ ] 成本看板（`/usage`）：需要控成本就设日/月预算上限（元）并按需填模型单价；
      没填单价的模型只记 token、不计金额也不受预算约束

## 9. 已知边界

- **会话存在进程内**：`--workers 1` 是硬要求（`CMD` 里就是 1）。多 worker 时登录态只落在处理登录的那个进程，表现为「刚登录完又跳回登录页」。要横向扩，得把 `app/security/auth.py` 的 `_sessions` 换成共享存储（Redis/DB）——本期不做。
- **重启即登出**：同上（内存会话不落盘）。
- **前台放行、数据面要登录**：设了 `APP_PASSWORD` 后，前端壳与静态资源（`GET`/`HEAD` 且非 `/api/*`）匿名可取——不然浏览器连登录页都加载不出来；**所有业务数据仍在 `/api/*` 后面**，未登录一律 401。壳子里只有 HTML/JS/CSS，不含任何业务数据。
- **`/docs`、`/redoc`、`/openapi.json`、`/health` 也要登录**：这几条是运维面（完整接口清单 + 内部探针），即便不是 `/api/` 前缀也在保护名单里。想在本地直连看接口，临时把 `APP_PASSWORD` 置空即可。
- **`/healthz` 是唯一匿名探针**：只回版本/时间戳/pid/构建标识，不含任何业务数据或 key（`/health` 不是，它要登录）。
- **备份目录在容器里是 `/data/backups`**：不在卷里就会随容器一起消失。

## 10. 排障

| 现象 | 先看这里 |
|------|----------|
| 打开首页只看到一段 JSON `{"detail":"需要登录"}` | 说明前端产物没挂上（`STATIC_DIR` 目录不存在）⇒ 请求落到了 catch-all 之前的门锁上。确认 `STATIC_DIR=/app/frontend/dist` 且 `index.html` 在；挂上之后首页会正常回 HTML、由页面引导去 `/login` |
| 页面能开、但每个操作都 401 | 门锁生效中且还没登录：去 `/login` 输口令 |
| 直接访问 `/docs` 回 401 | 正常：Swagger 与 `/openapi.json` 在保护名单里，先登录（或临时置空 `APP_PASSWORD`） |
| 登录后立刻又跳登录页 | 用了多 worker，或反代剥离了 `Set-Cookie` |
| `/healthz` 的 `ok=false` | 代码比进程新（重启）或 `build_id=unknown`（构建漏了 `--build-arg BUILD_ID=`） |
| 备份下载 422 | 没带 `filename`，或文件名带路径/不是 `.db` |
| 备份下载 404 | 该文件不在备份目录里（先「创建备份」，用返回的 `download_url`） |
| `python scripts/doctor.py` | 只读自检：环境、依赖、端口、口令是否设、备份目录可写 |
| 写生成回 402 `budget_exceeded` | 今日/本月花费达上限且开启了拦截：在 `/usage` 调高上限、把上限填 0（不限）或关闭「超限时拦截」；也可等本地日期跨天/跨月 |
| 看板成本全是 ¥0 或显示「未计价」 | 还没给模型配单价：`/usage` → 模型单价填「元 / 百万 token」，格式 `渠道:模型`（如 `dashscope:qwen-plus`）。历史行不追溯重算 |
| 看板今日/本月已用与本地日期不符 | `USAGE_UTC_OFFSET_HOURS` 不是你所在时区（默认 `8` = 东八区） |
| 评测回 400「还没有可评测的正文」 | 该项目还没有非空生成章节：先写至少一章再评测 |
| 评测回 400「超过单次上限 2000」 | 改用按项目分别评测（范围选某个项目） |
| 导出回 409「发布前检查有阻断项」 | preflight 有 block（无正文 / 未确认的一致性 blocking finding）：回写作台处理并确认，或在导出面板点「仍要导出」（`force=true`） |
| 导出回 400「尚无生成内容」 | 该项目还没有非空正文：先写至少一段再导出 |

## 11. 成本看板与预算护栏（阶段 B）

入口：顶栏工具区硬币图标 → `/usage`（或直接 `GET /api/usage/summary?days=30`）。

- **计量从哪来**：每次真实模型调用成功后，provider 出口写一行 `llm_usage_events`
  （角色 / 渠道 / 模型 / 各类 token / 流式标记 / 项目 / 来源 / 本地日期）。
  计量随调用自动发生，不需要开开关；本地模板兜底（LocalFallback）零成本、不记行。
- **成本怎么算**：看板「模型单价」填 **元 / 百万 token**（输入、输出分开），键写
  `渠道:模型`（渠道小写，如 `dashscope:qwen-plus`；`dashscope:*` 为该渠道通配价）。
  **不内置价格**；没配单价的调用显示「未计价」且不参与预算累计——先把单价填上，
  已有行不会追溯重算（只影响之后的新调用）。
- **预算怎么拦**：设了日/月上限且开启「超限时拦截」后，超过上限的下一次
  `/api/generate`、`/api/generate-stream`、`/api/regenerate-stream`、`/api/generate-loop`
  会在调模型前直接回 **402** `detail.error=budget_exceeded`；其它入口（助手、蒸馏等）真实调用前
  同样由 provider 层兜底拦截。关闭「超限时拦截」只在看板提醒；日/月上限填 0 = 不限。
- **口径**：「今天/本月」按 `USAGE_UTC_OFFSET_HOURS`（默认东八区）切分，不是 UTC 日切。
  未计价 / 未上报的调用计入调用次数与未计价数，不计入金额。
- **边界**：单次长调用中途超预算不会被中断（下一次调用才拦）；不走本服务的直连调用
  不在计量范围。

### 按项目维度的预算（阶段 B 扩展）

- **设置**：`/usage` → 「项目预算」选项目 + 日/月上限（元，0 = 不限）→ 保存
  （接口：`PUT /api/usage/config` 的 `project_budgets`，整张覆盖）。
- **怎么判**：项目上限与全局上限**同时生效**，任一超限即拦。超限的 402 detail
  `scope` 为 `project_daily` / `project_monthly` 并带 `project_id`；全局超限时 scope
  仍是 `daily` / `monthly`（优先报全局）。别的项目的花费不算在本项目头上。
- **项目归属从哪来**：写生成四入口（`/api/generate`、`/api/generate-stream`、
  `/api/regenerate-stream`、`/api/generate-loop`）会标注 `project_id` / `source`；
  助手、蒸馏、KG 抽取等入口不归属项目（只受全局上限约束）。
- **排障**：某项目写生成回 402 且 `scope=project_daily` → 是该项目自己的上限满了：
  在「项目预算」调高/清零，或关闭「超限时拦截」；其它项目不受影响。

## 12. 评测/回归看板（阶段 C）

入口：顶栏工具区烧瓶图标 → `/eval`（或直接 `GET /api/eval/runs`）。

- **它回答什么**：换了模型 / 调了提示词 / 改了规则之后，质量是变好还是变差？
  对**已落库的正文**逐章算确定性指标，自动和同范围上一次评测（基线）对比。
- **零成本**：不调模型、不读网络、不依赖参考语料；同一份正文任何时候重跑结果一致。
- **7 项指标**：套路词密度（低好）、重复句覆盖（低好）、句去重率（高好）、20-gram 重复率
  （低好）、对白占比（中性）、章均字数（中性）、平均句长（中性）。
- **怎么判回归**：仅方向性指标朝坏方向严格变差即标回归（不设阈值）；中性指标只给变化量；
  范围分「某个项目」与「全部项目」，两种范围的基线各自独立；首次评测无基线。
- **操作**：选范围（全部项目或某个项目）→ 可选标签（如「模型 B」）→ 运行评测；
  历史评测保留在下方列表可随时点开对比。
- **边界**：评的是已有正文，不替你重新生成样本（换模型要先生成再评）；指标是启发式代理，
  不等同文本来源鉴定；单次最多评 2000 章（全部项目太多时请按项目分别评）。

## 13. 成品导出、AI 内容标识与发布前检查（阶段 D）

入口：项目工作台 →「项目设置 → 生成控制台」→「导出成品…」（旧「导出 txt」按钮保持不变、行为不变）。

- **统一导出**：`GET /api/projects/{id}/export?format=txt|md|epub&ai_label=true|false&force=false`
  —— TXT 与旧 `export-txt` **逐字节一致**；参数非法 422、项目不存在 404、无正文 400。
  响应头：`X-Export-Format`、`X-AI-Label`（`applied` / `disabled` / `not_applicable`）、
  `X-Preflight-Status`（`ok|warn|block`）。
- **AI 内容标识**：默认开启（`ai_label=true`），写入文件头 + 每章末 + EPUB 元数据与标识页；
  `ai_label=false` 时导出物内不留任何 AI 痕迹（作者可控，合规兜底靠默认值）；
  正文全部为作者手写（`source=user`）时为 `not_applicable`，不写标识。
- **发布前检查**：`GET /api/projects/{id}/preflight`（只读、零 LLM、不落库），固定 5 项：
  `body`（无正文 = block）、`word_count`（warn）、`coherence`（未确认 blocking finding = block）、
  `continuity`（warn）、`eval_regression`（最近一次同范围评测有回归 = warn）。整体 `ok|warn|block`。
- **阻断**：preflight 为 `block` 且 `force=false` → 导出 **409**（中文 detail）；`force=true` 可越闸；
  `warn` 不阻断。
- **注意**：导出只读、不落库、不调模型；评的是已落库正文，不会替你重新生成样本。
