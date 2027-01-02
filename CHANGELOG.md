# 变更记录

格式：`## 版本（YYYY-MM-DD）` + 分组条目（新增 / 变更 / 修复 / 安全）。
版本号与根目录 `VERSION` 一致，`/healthz` 的 `version` 字段就是它。

## Round 98：P3 物件账本纠正面 + 真实 8000 界面走查（2027-01-02，未发版）

### 新增

- `ObjectLedgerCorrection` 表（`object_ledger_corrections`，只追加审计：project_id/action/item_name/payload/created_at）。
- `item_ledger.py`：`correct_owner`、`disable_duplicate_card`、`merge_items`、`ledger_duplicate_cards`；`project_object_ledger` 返回 `duplicate_cards`。
- 写接口：`POST /api/projects/{id}/object-ledger/correct-owner`、`/disable-duplicate`、`/merge`（404/400；零模型调用）。
- 前端：物件账本面板每行「改持有者」「合并到…」+ 底部「待处理重复卡」禁用；**面板内确认卡**（确认执行/取消）；`api.correctObjectOwner/disableObjectDuplicate/mergeObjectItems` 与 `ObjectLedgerDuplicateCard` 类型。
- 测试：`test_object_ledger.py` 新增 4 条（共 7 条）。

### 真实 8000 走查

- 真实库只读 + `VACUUM INTO` 副本；uvicorn 8000 + Edge 新窗口走完读取与三次写操作（改持有者 牛皮纸信封 程野→许南；禁用重复卡 信封 #295；合并 行李箱→二十四寸行李箱），8 张截图与 `write_ops_state.json` 归档；副本审计 3 行、账本 3 行、`integrity ok`；真实库 SHA 未变 `DE42CAAE…DD3E`。
- 走查发现原生 `window.confirm` 在后台窗口输入下无法确认，改为面板内确认卡（`0203139`）后重跑全部通过。

### 验证

- 合计 7 文件 +732/-6；提交 `0e4f053` + `0203139`；前端 typecheck/vitest 72 文件 621 条/build 全过；后端定向全过；collect 480 文件 / 6914 用例；全量门禁 **tests=6914 failures=0 errors=0 skipped=0，1458.288s（24m18s）**（XML SHA-256 `23739C746B4EF46D300A0BA4C437445A8E99B54A4115C92647CB5E0E492940D2`）；CI `53309075222` **success**（backend/frontend 均 success；HEAD `d6dd035`）。

## Round 97：P3 物件账本只读查询 + 修复后引擎实跑验证（2027-01-02，未发版）

### 新增

- `app/kg/item_ledger.py::project_object_ledger`：一组一行的只读物件账本投影（owner/来源/冲突/设定卡 owner）。
- `GET /api/projects/{project_id}/object-ledger`（只读）；助手只读工具 `get_object_ledger`（registry 白名单 + ToolSpec + action_catalog `object_ledger`）。
- 前端：`ObjectLedgerItem/ObjectLedgerResponse` 类型、`api.objectLedger`、项目页「物件账本」面板（`ProjectWorkspace.vue`）。
- 新测试 `backend/tests/test_object_ledger.py`（3 条）+ legacy 白名单。

### 实跑验证（R97-1）

- 修复后引擎（P0+P1+P2）在真实库副本生成项目 51 段 4：1711 字 / 63.661s / 17 次 / 42,840 tokens / `passed=True`；prompt 单行信封账本、道具卡无别名重复、`quality.object_continuity` issues=0；**PASS 8/8**，真实库未写。

### 验证

- 合计 9 文件 +362/-1；提交 `217e051`；前端 typecheck/vitest/build 全过；后端定向 6 文件全过；collect 479 文件 / 6910 用例；全量门禁 **tests=6910 failures=0 errors=0 skipped=0，1450.138s（24m10s）**（XML SHA-256 `3602E5562A079C463105E9E0B087F013944D3A9D719DE927AFFF9657857D3711`）。

## Round 96：P2 普通项目物件连续性检查（只报告不阻断，2027-01-02，未发版）

### 新增

- `backend/app/generation/object_continuity.py`：确定性物件连续性检查（`possible_holder_conflict` / `object_action_restart` / `ledger_conflicts`），零模型调用。
- `engine._assemble_quality` 与 `regenerate_segment_stream` 接入 `_attach_object_continuity_report`：写 `quality["object_continuity"]` 与最多 3 条 warning，**不改 passed / 不重写 / 不阻断**；无物品账本不写键。
- 新测试 `backend/tests/test_object_continuity.py`（5 条）+ legacy 白名单。

### 验证

- R93 基线复跑：旧侧 3 段 0 命中、新侧段 3 命中 1 条 restart、其余 0；误报已收紧。
- 合计 4 文件 +452；提交 `903dbae`；定向回归 + collect 479 文件 / 6907 用例通过；全量门禁 **tests=6907 failures=0 errors=0 skipped=0，1439.828s（23m59s）**（XML SHA-256 `38B995073A7D382150611CC84E74901444F395277B1B2D04DB9440A6F7367CC7`）。

## Round 93–95：质量验证、连续性审计与物品身份/持有账本（2027-01-02，未发版）

### 验证与决定

- **R93 质量验证**：同书连续 3 段旧 vs 新 A/B（同 `deepseek-v4.1-flash`）——旧 2/3 过闸、新 3/3 过闸（段 4 长度 136.8%）；两位盲评新略优（新 66:旧 64 / 新 64:旧 55），段 3/4 一致判新胜、段 5 分歧。多书健全性：书 12 precision 0.044 被正确拦截（0 调用），书 11 段 1 超长 328%+退化复读、段 2 恢复。成本同口径旧 ≈6.1× 新。
- **用户决定**：长度不做限制（仅记录/提示）；退化复读只提示 + 手动重生成（不自动重试）。
- **R94 审计**：跨段物件漂移根因是共享物件事实层矛盾（KG `信封`/`牛皮纸信封` 双实体 + story_cards 不去重 + prompt 双 owner），非引擎 A/B 差异。

### 新增 / 修复（R95 P0+P1）

- 新增 `app/kg/item_identity.py`：保守归并同一物件多实体（exact / alias / containment_alias），owner 取最新实体、冲突单列；`story_cards.sync_from_project` 一组一卡；回填脚本 `backend/scripts/backfill_item_identity.py`（dry-run 默认、`--apply --allow-real`）。
- 新增 `app/kg/item_ledger.py`：一组一行的物品持有账本（owner 与设定卡同源、无提及回退全部组、冲突写旧记录）；`engine._item_holding_text` 接入；`render_for_project` 去重 KG 导入的别名卡（作者卡保留）。
- 真实库项目 51 回填：仅更新 `story_cards` #297（owner 程野、备注合并别名/另记许南），不禁用卡；SHA `71EDE3C9…8A3A` → `DE42CAAE…DD3E`；备份 `D:/Temp/novel_dev-pre-item-identity-20270102.db`。
- 合计 8 文件、+1685/-5；提交 `9f049ef`；定向 13 文件 + collect 478 文件/6902 用例通过；全量门禁 **tests=6902 failures=0 errors=0 skipped=0，1461.713s（24m21s）**（XML SHA-256 `014969A8F433EBD30155C4EEF891E4E9FD9FFEF039CB1EC76FFE47E7B1E3C8DF`）。

## Round 92：真实库执行 R90 legacy schema 迁移（2027-01-02，运维记录）

- 8000 无监听、外部 `VACUUM INTO` 备份（`7C8C2456…2851`）+ dry-run 后，对 `backend/novel_dev.db` 执行 `drop_legacy_schema.py --apply --allow-real`：删除 `style_distills` / `retrieval_logs` / `rule_quality_stats` 与 `projects.style_narrative`（72→69 表、35→34 列），行数全保留、`integrity_check=ok`；随后 `ensure_schema()` 建出 `style_warnings`（70 表）。
- 迁移后副本冒烟：`/api/projects`、`/api/projects/51`（无 `style_narrative`）、`style-engine/status`（`engine_ready=true`）、`kg-v3/style-warnings`（空历史形状）、`workflow` 均 200。
- 真实库 SHA：`35880401…47E4` → **`71EDE3C99E23C1B18ABEBB335344949CFA3AF21D6EF674B3298B0FF36A618A3A`**；备份保留（各 465MB）；证据 `docs/evidence/round92-real-db-migration-20270102/`。

## Round 91：剩余产品缺口优先级修复（2027-01-02，未发版）

### 新增 / 变更

- **文风告警历史（P0）**：新增 `StyleWarning` 模型（`style_warnings` 表）；`warning_store` 恢复真实落库/倒序读/500 条裁剪/失败隔离；`GET /kg-v3/style-warnings` 恢复历史；生成落库携带 `generation_id`。
- **角色逐字证据（P1）**：诊断 `read_distill_evidence` 改读书级 `StyleVoiceCard.lines`，生成带 `quote_locations`（chunk/chapter/start/end）的逐字 claim；`coverage` 标注来源为台词样本、非旧 claim 账本；无数据 `complete=False`。
- **搞怪笑点基线（P2）**：新增 `style/humor_baseline.py`（书级确定性基线，零模型）；`corpus_pipeline` 落 `pipeline_json.humor_baseline`；`_humor_rewrite_reason` 恢复旧判据（搞怪基调下密度 < 50% 或纯对白段 > +0.15），旧书首轮现算 ≤200 章并缓存。

### 说明

- 合计 **12 文件、+1483/−225**；提交 `8699a01`（前置 `92fb52d`）。
- `style_warnings` 为新增表，下次服务启动由 `create_all` 建；旧历史不可回填。

### 验证

- `compileall`/`import app.main` 通过；`--collect-only` 476 文件 / 6893 用例；定向 18 文件 + 脚本型 51/41 全过；
- 未跑本地全量门禁（用户许可）；CI `53198235866` **success**（backend/frontend 均 success）。

## Round 90：数据库/本地数据收尾 + 新引擎端到端验收 + 旧轨迹清理（2027-01-02，未发版）

### 删除/变更

- 删 `StyleDistill` / `RetrievalLog` / `RuleQualityStat` 模型与 `Project.style_narrative` 列（models.py -194 行）；`db.py` 旧迁移项与 `retrieval_logs` 索引兜底（-43/+7）；schemas 的 `ProjectOut.style_narrative`；
- 27 个 app 文件清掉旧档案读取：`engine`（authority snapshot / forbidden / character profile / prose contract / humor 判据）、`agents/{diagnostic,text_quality,workflow,workflow_stages}`、`style/{rule_cards,rule_scoring,warning_store,guardrails,dimension_discovery,digest}`、`routers/{assistant,assistant_wizard,auto_repair,kg_v3,projects,style_repair}`、`wizard_facts`、`kg/corpus_ingest`；
- `agents/workflow._distill` 改为只认 `corpus_engine_ready`；`capability_inventory` 改盘点 `style_rule_cards`；`_KEEP_ON_PROJECT_DELETE` 去掉 `style_distills`/`retrieval_logs`；
- 新增迁移脚本 `backend/scripts/drop_legacy_schema.py`（dry-run/备份/DROP 3 表 + DROP 1 列/rebuild 兜底/integrity/幂等/默认拒绝真实库）；**2027-01-02 已对真实库执行**（备份+apply+ensure_schema，见 Round 92）；
- 清旧检索轨迹形参：`ToolRegistry.invoke` / `invoke_tool` 的 `trace`、`assistant` 5 个函数的 `trace_ctx` 与构造；`tool_trace` 保留；
- 修复 `rule_induction._json` 只认 JSON 对象的既存 bug（模型顶层数组/包裹数组），并新增 215 行解析回归测试；
- 删除 `backend/data/catalog/` 30 个陈旧 JSON（本地、gitignored）。

### 说明

- 合计 **49 文件、+1190/-1061（净 +129 行）**；提交 `694e489` + `258a10b` + `39155b4`。
- **E2E 验收未通过**（真实负结论）：`glm-4-flash` 验证 precision 0.067 < 0.3 → `corpus_engine_ready=False` → 生成被预检拒绝；累计 233 次调用 / 854,455 tokens / 约 51 分钟；历史成功口径为 `opencodego/deepseek-v4.1-flash`，需确认 key/额度后复跑。

### 验证

- `compileall`/`import app.main` 通过；`--collect-only` 476 文件 / 6854 用例；前端 typecheck/vitest（72 文件 / 621 条）全过；后端定向 20+ 文件全过；
- 全量门禁（`39155b4`，隔离 worktree）：**tests=6854 failures=0 errors=0 skipped=0，1489.504s（24m49s）**（XML SHA-256 `BE074BEB26CA0B1E86A88EBBA71BE8282667062A4A489FA358CC8ED272FFFE95`）。

## Round 89：删除旧检索目录链、作者自查回路与旧档案角色读取（代码收口 step 7f-4，2027-01-01，未发版）

### 删除

- 旧目录/卡表链 11 个模块：`retrieval/catalog_store`、`catalog_config`、`catalog_paths`、`l4_lexicon`、`rule_text`、`skeleton`、`adoption`、`anchor`、`tools`、`trace`、`budget`（-3731 行）；
- 写后作者自查 `generation/author_research.py` 与 `author_research_enabled` 配置（-555 行）；engine 两处调用块与 quality 字段同步删除；
- 轨迹监察 `agents/inspection.py`（-288 行）与助手 6 个只读工具（browse/search/rule/anchor/similar/inspect_retrieval_trace）；registry 轨迹写入机制（-295 行）与动作目录 2 项；
- `style/layers.py`（-134 行）与 4 个旧档案调用点（角色卡参考语料 / 章纲结构规划旧结构维 / 角色扮演旧档案与声音词典 / `/roleplay/characters` 参考书角色组）；`engine._backfill_character_evidence`；
- 生成提示词【检索目录】骨架块与 `catalog_skeleton` 参数；死配置 `auto_build_catalog` / `auto_discover_dimensions` / `distill_investigation`；
- 前端 `AssistantDataDetail` 6 个工具标签；测试 6 文件 -147 行。

### 说明

- 合计 **32 文件、+62/-6025（净 -5963 行）**，删除 14 个后端文件；保留 `retrieval/bm25` / `search` / `strategies` / `views` / `brief` 与 `retrieval_logs` 表。
- 代码提交 `835e09a` + 测试同步 `6100515` + 并发写锁修复 `97989a1`。

### 验证

- `compileall app`、`import app.main` 通过；`--collect-only` 475 文件 / 6844 用例（R88 6854，-10）；
- 前端 typecheck / vitest（72 文件 / 621 条）/ build 全过；后端定向 34 文件全过；
- 首轮门禁 `6100515`：`tests=6844 failures=1`（legacy 并发 QA 脚本 SQLite `database is locked`）；`97989a1` 在 `assistant/qa` 建 run 后显式 commit（running 先落库再收证据），压测 2 次 20/20 通过（6.0s → 1.38s）；
- 全量门禁（`97989a1`，隔离 worktree）：**tests=6844 failures=0 errors=0 skipped=0，1607.541s（26m47s）**（XML SHA-256 `6A4D567AF1200483EC7B97380084BA9E7C63E6117D513C7BB15EEDBDBC8E58F0`）。

## Round 88：旧文风蒸馏引擎彻底删除（代码收口 step 7f-3，2027-01-01，未发版）

### 删除

- `style/jobs.py:run_distill_job` 旧执行体与 `_run_investigation` / `_auto_discover_dimensions` / `_auto_build_catalog` / `_resume_progress` / `_next_prompt` / `_terminal_payload` / `_estimate_expected_minutes` / `_make_heartbeat_writer`（jobs -492 行）；
- `POST /projects/{id}/distill`、`POST .../distill/resume` 与 `DistillStartRequest`（projects -300 行）；
- 旧档案模块：`style/narrative.py`（7486 行）、`style/narrative_conflicts.py`、`style/forbidden_usage.py`、`retrieval/build_cards.py`（-8728 行）；
- 旧档案渲染：`engine._style_narrative` 恒 `None`、`prompts._narrative_block` 恒空串、`draft_assist._narrative_text` 恒空串，`chapter_outline` / `wizard` 去掉 `narrative_digest` 注入，`_require_distill_ready` 去掉旧档案分支（engine -60 / prompts -26 行）；
- 助手：冲突体检工具 `get_style_conflicts`、修复卡 `style_narrative_repair`、`style_conflicts` 动作与 `legacy_keys`（catalog -40 / registry -75 / pending -3 行）；
- 前端：项目页旧蒸馏面板/进度/轮询/恢复、「继续提炼」、`api.startDistill`/`resumeDistill`/`DistillStartResponse`、`DistillProgress.vue`、KgWorkspace 冲突面板；写作面板体检改问 `style-engine/status.engine_ready`（-882 行）；
- 测试：21 个整文件删除 + 23 个文件改 import / 删「只测已删行为」的用例（-5195 行）。

### 说明

- 合计 **72 文件、+310/-15859（净 -15549 行）**；代码提交 `d0b6a8b` + 测试同步 `2003295` + 门禁抓到的 1 条旧契约同步 `6caf38d`。
- 保留：`GET /distill/jobs` 与 `.../distill/jobs/{id}`（书摘要/深画像复用）、`projects.style_narrative` 历史列、`/style-narrative/personas*`、任务登记/进度/收尾/reaper。

### 验证

- `compileall app` 通过；`import app.main` 通过；前端 typecheck/build/vitest（72 文件 / 621 条）全过；`--collect-only` 475 文件 / 6854 用例（R87 7063，-209）；
- 全量门禁（`6caf38d`，隔离 worktree）：**tests=6854 failures=0 errors=0 skipped=0，1479.255s（24m39s）**（首轮 `2003295` 仅 1 条旧契约断言失败，`6caf38d` 只改该测试；XML SHA-256 `7D4E866F7A0EB1F24CF2EF7EEEF99E629809F105C59236A467E41451FCCDA387`）；CI `53136316809` **success**（backend/frontend 均 success）。

## Round 87：旧蒸馏不再由向导/助手/动作提案启动（代码收口 step 7f-2，2026-12-31，未发版）

### 删除

- 动作提案 `start_distill`：`ACTION_KINDS` / 前提算法 / 执行器 / 端点映射 / `build_action_body` 分支（action_proposals -41 行）；
- 助手动作 `distill_start` / `distill_resume`（catalog -38 / pending -6 / registry -75 行）与 `propose_action` 的“档位选项”通道；
- 向导 `_start_distill` 与 3 处自动起跑（改为只落 `narrative_tier` 偏好，-32 行）；
- 工序链 `distill` 步骤写动作与阶段卡 `start_distill`（-9 行）；
- 前端 `PendingActionKind` 两个成员、助手文案、`creativeExecution` 蒸馏自动接管、`workflowDisplay` 映射（-10 行）；
- 旧测试约 -100 行。

### 说明

- 合计 **18 文件、+26/-350（净 -324 行）**；代码提交 `b6696e7`。
- 项目页手动蒸馏 UI 与 `/distill`、`/distill/resume` 端点保留（下一刀删除）。

### 验证

- `compileall app` 通过；`import app.main` 通过；后端定向 6 文件全过；前端 typecheck/build/vitest 全过；
- CI 首轮 `53115243788` 失败：漏改的 `backend/tests/test_distill_tools.py` 仍断言已删的 `distill_resume` 动作/卡；`1d1b5cb` 删除 7 条用例（断言未放宽）；
- 全量门禁 **tests=7063 failures=0 errors=0 skipped=0，1460.914s（24m21s）**（R86 7073，-10；XML SHA-256 `EBC5C4B7AFAC0085AAB276C1E20C0DCF2C0A59A61202A82AB2AC258B1F6FA265`）；CI `53117530320` **success**（首轮 `53115243788` 因漏改 `test_distill_tools` 失败，`1d1b5cb` 修复）。

### 未完成

- step 7f-3：删 `/distill`、`/distill/resume` 端点与旧蒸馏面板/进度、`style/jobs.py:run_distill_job` 执行体与旧档案写库；再删旧档案渲染块与 `style/narrative.py`。

## Round 86：删除旧蒸馏同步构建/自动排队/重建动作（代码收口 step 7f-1，2026-12-31，未发版）

### 删除

- `POST /projects/{id}/build-narrative` 同步构建端点（projects.py -70 行）；
- `_maybe_auto_distill` 自动排队与调用（-56 行）及 `config.auto_distill_on_reference`（-5 行）；
- 助手动作 `narrative_rebuild`（catalog -20 行）；
- 旧测试：`narrative_rebuild` 用例、自动排队冻结用例、build-narrative 409 断言（-38 行）。

### 说明

- 合计 **6 文件、+8/-196（净 -188 行）**；代码提交 `be4f09a`。
- `build-narrative` 注释自证「全仓零调用方」；自动排队只对旧引擎生效；新引擎入库时已自动跑 `corpus_pipeline`。

### 验证

- `compileall app` 通过；`import app.main` 通过；定向 4 文件全过；
- 全量门禁 **tests=7073 failures=0 errors=0 skipped=0，1476.042s（24m36s）**（R85 7075，-2；XML SHA-256 `6FA2065CB55B7EFF6DF9C44A44F68CCC2D2DE135643C236FE78E2471AF58C0A8`）；CI `53107696276` **success**。

### 未完成

- step 7f-2：直接端点 `/distill`、`/distill/resume`、旧蒸馏面板/进度、向导/助手启动动作；
- 再删 `style/jobs.py` 旧执行体与旧档案渲染块，最后删 `style/narrative.py`；仍 9 个 app 文件 import narrative。

## Round 85：删除旧文风档案库浏览/应用链（代码收口 step 7e，2026-12-31，未发版）

### 删除

- 4 个库端点（`GET /projects/style-distills`、`GET /style-distills/{id}`、`POST /style-distills/{id}/archive`、`POST /projects/{id}/style-distills/apply`）+ `StyleDistillApplyRequest` + `_sd_summary/_sd_detail/_tier_name`（projects.py -159 行）；
- 助手写动作 `distill_apply`（动作目录 / 待确认 kind+endpoint+method / 提卡逻辑）与只读工具 `get_style_distill_detail`（白名单 / impl / 参数 / ToolSpec）；
- 前端 `api.listStyleDistills/archiveStyleDistill/applyStyleDistill`、4 个库类型、`PendingActionKind.distill_apply`、项目页「文风档案库」面板/状态/函数、助手显示文案（净 -205 行）。

### 说明

- 合计 **12 文件、+2/-462（净 -460 行）**；代码提交 `271ec18`。
- 保留 `StyleDistill` 表/模型空壳、`_KEEP_ON_PROJECT_DELETE` 豁免与旧蒸馏写库逻辑（下一步随旧执行体删除）。
- 依据：Phase 4B 后 `style_distills` 为空、旧写入口冻结、前端面板唯一入口移除。

### 验证

- `compileall app` 通过；`import app.main` 通过；
- 后端定向 8 文件 120 条全过；前端 `vue-tsc --noEmit`、`vite build`、完整 vitest 全过；
- 全量门禁 **tests=7075 failures=0 errors=0 skipped=0，1471.124s（24m31s）**（与 R84 同数；XML SHA-256 `29511182F12DAAD3B99C27BEDEA59B267C971131A91B47B85C5D6B04457CB3C0`）；CI `53100070337` **success**。

### 未完成

- step 7f：删旧档案渲染块与旧蒸馏执行体，最后删 `style/narrative.py`；仍 9 个 app 文件 import narrative。

## Round 84：删除旧维度重蒸/回放/范围原型（代码收口 step 7d，2026-12-31，未发版）

### 删除

- `backend/app/style/rework.py`（154 行：旧维度级重蒸原型，无端点/无调用方）；
- `backend/app/style/replay.py`（257 行：旧回放合成原型，无调用方）；
- `backend/app/style/scope.py`（273 行：旧蒸馏范围轴，已被 `scope_json` 历史列取代）；
- `backend/tests/test_narrative_rework.py`、`backend/tests/test_style_replay.py`（12 条用例）与 legacy 脚本清单 1 条。

### 说明

- 合计 **9 文件、+7/-931（净 -924 行）**；代码提交 `f7ac21f`。
- 保留 `narrative_scope` / `scope_json` 列（历史数据壳）；`models.py` 注释标注旧 `app.style.scope` 已删。
- 更新 `test_skill_packaging` / `test_authority_body_repair` 里对 `style.scope` 的过期说明。

### 验证

- `compileall app` 通过；`import app.main` 通过；
- 定向 `test_skill_packaging` / `test_authority_body_repair` / `test_legacy_script_suite` 全过；
- 门禁首轮（`f7ac21f`）唯一失败是素材并发抓页用例的跨线程串扰（历史任务 URL 被计入）；`2a351d4` 加强 `test_materials.py` 隔离 fixture（禁启动 worker + 等线程退出），断言不变，`test_materials` 63 条全过；
- 全量门禁 **tests=7075 failures=0 errors=0 skipped=0，1483.389s（24m43s）**（R83 7088，-13；XML SHA-256 `B78BDFAD782ACD5DA45150F990BA16FF6C3EA45576560EE8FAA9CD5D91B42BA0`）；CI `53094721711` **success**。

### 未完成

- step 7e：删旧文风档案库/应用链与旧档案渲染块；仍 9 个 app 文件 import narrative。

## Round 83：抽离角色名清洗共享层（代码收口 step 7c，2026-12-31，未发版）

### 变更

- 新增 `backend/app/style/character_names.py`（381 行）：占位符/虚词黑名单、`_CJK_RE`、`_resolve_name_artifacts`、`_NAME_CONT_STOP`、`_extend_name_candidates`、`_expand_names_from_corpus`、`_expand_names_backward`、`_enhance_names_with_corpus`；
- `style/narrative.py` 7,844→7,486（净 -358 行），改为 import 新模块；
- `style/digest.py` 的 4 个名字符号改从 `character_names` 导入，不再 import `style.narrative`。

### 说明

- 合计 **3 文件、+395/-372（净 +23）**；代码提交 `706ee25`。
- 名字判定只依赖正则与语料词频自证；`_build_character_name_index`（依赖图谱/项目上下文）仍留在旧执行体内部。

### 验证

- `compileall app` 通过；`import app.main` 通过；AST 对比确认只少迁移的 10 个符号；
- 定向 12 文件 157 条全过；CI 首轮 `53084265958` 因素材后台线程跨测试串扰失败（`test_materials` 并发抓页用例多计历史 URL）；`19727a5` 加 autouse fixture 停 worker + 清队列，断言不变，该文件 63 条全过；
- 全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1480.805s（24m41s）**（与 R82 同数；XML SHA-256 `39CC8D03EF48352A7CCD93BF764E73B1E67FEA92566C9E6D94D8AA48F249E160`）；CI `53085785544` **success**（首轮 `53084265958` 因素材线程串扰失败，`19727a5` 修复）。

### 未完成

- step 7d：删旧执行体/旧渲染与旧文风档案库/应用链；仍 10 个 app 文件 import narrative。

## Round 82：抽离文体特征/JSON/hash/评分共享层（代码收口 step 7b，2026-12-31，未发版）

### 变更

- 新增 `backend/app/style/prose_features.py`（128 行）：`build_deterministic_features`；
- 新增 `backend/app/style/rule_scoring.py`（212 行）：`RULE_SCORE_VERSION`、`RuleScoringConfig`、`DEFAULT_RULE_SCORING`、`_rule_text`/`_numeric_claims`/`_claim_tolerance`、`_bump_rule_weight`、`record_narrative_feedback`；
- 新增 `backend/app/style/content_hash.py`（87 行）：`NARRATIVE_VERSION`、`narrative_fingerprint`、`corpus_content_hash`；
- 新增 `backend/app/style/llm_json.py`（39）、`beat_prompt.py`（39）、`forbidden_prompts.py`（31）、`character_extract.py`（23）；
- `style/narrative.py` 8,328→7,844（净 -484 行）；consistency / character_profile_store / forbidden_library / digest / replay / build_cards / rule_induction 及 engine/projects/diagnostic/action_proposals 的引用切到新模块。

### 说明

- 合计 **21 文件、+602/-547（净 +55）**；代码提交 `1b54e34`。
- 抽取事故（两轮）：误删 `_is_statistical_evidence`/`_build_subtext_prompt`/`_build_humor_prompt`/`_build_scene_template_prompt`（`test_style_tier` 报 `NameError`），以及误切 `_PACING_CLAIMS`/`_EVIDENCE_SPLIT` 与 `strip_rule_evidence` 导出（CI 20 条失败）；`7e87e60` 已从 R81 HEAD 原样恢复并迁移 strip。

### 验证

- `compileall app` 通过；`import app.main` 通过；定向 15 文件全过；
- 全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1535.605s（25m36s）**（与 R81 同数；XML SHA-256 `BAADBB42395F270ED4132F6C1FE5B6293A101C54F19BD0BC96CB31E1A5DF76A5`）；CI `53076559907` **success**（首轮 `53073975039` 因误切常量/`strip_rule_evidence` 导出失败，`7e87e60` 修复）。

### 未完成

- step 7c：`character_names` 解 `digest` 最后 3 个旧依赖；删旧执行体/旧渲染与旧文风档案库/应用链；仍 11 个 app 文件 import narrative。

## Round 81：抽离叙事维度与档位配置共享层（代码收口 step 7a，2026-12-31，未发版）

### 变更

- 新增 `backend/app/style/narrative_dimensions.py`（161 行）：`NARRATIVE_DIMENSIONS`、`BUILTIN_DIM_DEFINITIONS`、`CHARACTER_VOICE_DIMENSION`、`DEPRECATED_DIMENSIONS`、`FORBIDDEN_DIMENSIONS`、`FORBIDDEN_SECTION_MARKER`、`RENDERABLE_LEGACY_DIMENSIONS`、`_DEDICATED_PROMPT_DIMS`、`_PLOT_BEARING_DIMS`、`_VOICE_NAME_PREFIX_RE`；
- 新增 `backend/app/style/tier_config.py`（235 行）：`SAMPLE_RATIO`/`MIN_SAMPLE_CHARS`、`TIER_*`/`DEFAULT_TIER`、`NarrativeTier`、`TIER_REGISTRY`、`resolve_tier`、`tier_with_sampling`、`list_tiers`、`_tier_signature`；
- `style/narrative.py` 改为从两个新模块 import，删除对应定义块（8,688→8,328，净 -360 行）；17 个 app 文件改 import 位置（dimension_registry / rule_cards / rule_induction / narrative_conflicts / character_card_gen / roleplay / wizard_facts / wizard_actions / projects / assistant_wizard / workflow_stages / jobs / engine / diagnostic / rework 等）。

### 说明

- 合计 **19 文件、+457/-427（净 +30）**；代码提交 `2d5ed9c`。行数净增是「定义搬家 + 新模块文件头」效应。
- 新模块不 import 旧 `style.narrative`，无循环依赖；旧测试的 `from app.style.narrative import ...` 仍可用（re-export）。

### 验证

- `python -m compileall app` 通过；`import app.main` 通过；
- 定向 20 文件 268 条全过（档位/采样 106 + 规则/摘要/声音/工序 162）；
- 全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1502.470s（25m02s）**（与 R80 同数；XML SHA-256 `3593422DC61DF2AC7D2B9A47B5553129D9077E301E043ED135A939590FF1C86B`）；CI `53037768680` **success**。

### 未完成

- step 7b：抽 `prose_features` / `content_hash` / `llm_json` / `rule_scoring`，迁移 `digest` / `forbidden_library` / `character_profile_store` / `consistency`；仍 19 个 app 文件 import narrative。

## Round 80：删除旧档案审查/提示词体检链（代码收口 step 6，2026-12-31，未发版）

### 删除

- `backend/app/agents/audit_narrative.py`（274 行）与 `backend/app/agents/prompt_audit.py`（297 行）；
- `backend/app/agents/skills/prompt_health_audit/v1.json`（50 行）；
- 工序链 `review_narrative` / `review_prompt`：`STEPS`、`_CRITERIA_ORDER`、`_CRITERIA`、`STEP_WRITE_KINDS`、两个判据函数、生成闸门里的提示词体检拦截（净 -66 行）；
- 诊断能力 `inspect_prompt_health` 与任务类型 `prompt_health_audit`（diagnostic / diagnostic_skills / registry，净 -17 行）；
- 修复端点落库后的重跑体检与响应 `audit` 字段（projects.py 净 -25 行）；
- `claim_guard` 的 `audit_narrative` 工具名与 narrative 两处注释；
- 旧测试 20 条（审计 7、提示词体检参数化 11、warn 1、skill 能力 1）。

### 说明

- 合计 **16 文件、-972 / +38（净 -934 行）**；代码提交 `b79228d`。
- 保留修档案端点 `POST /style-narrative/repair` 与其动作（依赖 `narrative_conflicts`/`forbidden_usage`，未删）；只读冲突体检端点保留。
- 活跃 skill 目录 8→7 份；`skills_archive` 未动。

### 验证

- 后端定向 10 文件 157 条全过；`import app.main` 通过；persona/voice 与 workflow 单文件全过；
- 全量门禁 **tests=7088 failures=0 errors=0 skipped=0，1505.766s（25m06s）**（R79 7110，-22；XML SHA-256 `E14566317D36AF27879157F470F06C37E76781D33266AF4BFEE86BC26523B9AA`）；CI `53021832981` **success**（首轮 `53020044000` 因 skill 目录断言 8→7 失败，`25d24f1` 修复）。

### 未完成

- `style/narrative.py`/`jobs.py` 旧执行体与旧文风档案库/应用链；38 app / 47 tests 仍 import narrative。

## Round 79：删除旧增量预演/续跑辅助链（代码收口 step 5，2026-12-31，未发版）

### 删除

- `backend/app/style/incremental.py`（357 行：`plan_incremental` / `incremental_summary` / `prepare_incremental_run` / aux 失效与改挂）；
- `GET /projects/{id}/distill/plan` 端点与 `POST /distill/resume` 的 `incremental` 响应字段（projects.py -41 行）；
- 助手 `preview_distill_plan` 只读工具、`distill_plan_preview` 动作与续跑卡增量数字（registry -55 / action_catalog -15 行）；
- `jobs.py` 增量准备块、`empty_run` 空跑、stage/回执里的复用/重跑/补维字段（净 -59 行）；
- 前端 `api.previewDistillPlan`、`DistillPlanResponse` 类型与助手中断回执预算段落（净 -73 行）；
- 旧测试 14 条（`test_style_incremental.py` 11 + 蒸馏工具 2 + legacy 脚本清单 1）。

### 说明

- 合计 **12 文件、-920 / +5（净 -915 行）**；代码提交 `eff9dde`。
- 续跑端点保留：`project_narrative(resume=True)` 自身复用 `distill_chunks`，删掉的只是「提前算预算」与旧 scope 改挂。

### 验证

- 后端定向 9 文件 343 条全过；`import app.main` 通过；
- 前端 `vue-tsc --noEmit`、`vite build`、完整 vitest 全过；
- 全量门禁 **tests=7110 failures=0 errors=0 skipped=0，1504.093s（25m04s）**（R78 7123，-13；XML SHA-256 `97EC87C8B8DE4B7C23E9AAAEBAA30D6180BE4A6BE32C910B7836AC385275D2E0`）；CI `53011651043` **success**。

### 未完成

- 旧档案审计链（`audit_narrative.py`/`prompt_audit.py`/工序链两步/体检端点）；
- `style/narrative.py`/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

## Round 78：删除旧镜头任务链（代码收口 step 4，2026-12-31，未发版）

### 删除

- `backend/app/style/lens_jobs.py`（335 行）、`backend/app/eval/evolution.py`（281）、`backend/app/eval/consolidation.py`（305）、`backend/app/eval/lens_registry.py`（131）；
- `POST /projects/{id}/distill` 的 `kind=narrative_lens` 分支与 `GET /projects/{id}/lenses` 端点（projects.py 净 -63 行）；
- engine 旧镜头预检放行、旧 JSON 渲染分支、旧 JSON 反馈分支（净 -73 行）；
- 助手动作 `lens_distill_start` 与只读工具 `get_lens_archive` / 动作 `lens_archive`（净 -153 行）；
- `style/jobs.py` 自动排镜头、`incremental.py` 镜头后台调用估算、`config.auto_lens_distill`（净 -96 行）；
- 前端镜头档案面板、`api.lensArchive`、`LensArchive*` 类型、`lens_distill_start` 附签（净 -202 行）；
- 旧测试 24 条（eval 镜头 7 / 自进化镜头 8 / 蒸馏工具镜头卡 7 / 预检镜头 2）。

### 说明

- 合计 **26 文件、-2,366 / +58（净 -2,308 行）**；代码提交 `c75eb69`。
- CI 首轮抓到跨本地月边界时间炸弹 `test_llm_metering` 月度预核算例（`pre_call_guard` 读真实时钟），`8013eb2` 只钉测试时钟、断言不变。
- 保留 `projects.narrative_lenses` 列（项目战绩 overlay）、书级镜头表与 `lens_library`、历史 kind 标签。
- 依据：真实库 `narrative_lenses` 非空 0、无 `narrative_lens` 任务行；旧写入口已冻结。

### 验证

- 后端定向 13 文件 143 条全过；`import app.main` 通过；
- 前端 `vue-tsc --noEmit`、`vite build`、完整 vitest **72 文件 628 条**全过；
- 全量门禁 **tests=7123 failures=0 errors=0 skipped=0，1671.692s（27m52s）**（R77 7147，-24；XML SHA-256 `439438D5CCAE9DD245091F060A0B7738EF5D41DC2C1C7C3164869E1608C89AEB`）；CI `53000250693` **success**（首轮 `52996880925` backend 因跨月时间炸弹失败，`8013eb2` 修复）。

### 未完成

- 增量/审计/导出资料链、`style/narrative.py`/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

## Round 77：删除旧人物模板链（代码收口 step 3，2026-12-31，未发版）

### 删除

- `backend/app/style/character_template.py`（305 行）、`frontend/src/views/CharacterTemplateView.vue`（536 行）；
- 5 个模板端点（`GET /projects/character-templates`、`GET .../{id}`、`POST /projects/{id}/character-template`、`POST .../character-templates/apply`、`DELETE .../character-template`）与 2 个请求体（projects.py -179 行）；
- `style/narrative.py` 末尾已失效的 `extract_character_template`（-139 行）；
- `style/jobs.py` 的 `kind == "character_template"` 任务分支（净 -17 行）；
- 生成侧提示注入 `_character_template_block` 与 prompts/profiles 参数（-24 行）；
- 助手动作 `character_template_apply` / `character_template_clear`（净 -79 行）；
- 前端 API client 5 方法、4 类型、路由 `/projects/:id/templates`、资产页模板卡、工作台入口（净 -112 行，另有整页 536）。

### 说明

- 合计 **29 文件、-1,573 / +104（净 -1,469 行）**；代码提交 `7c073ab`，前端导航用例修复 `f446cab`。
- `CharacterTemplate` 表 / `character_template_id` 列 / 历史 kind 标签保留（DB 兼容，不动迁移）。
- 曾应用模板的项目不再注入模板（能力移除，非缺陷）。

### 验证

- 后端定向 7 文件 71 条全过；`import app.main` 通过；
- 前端 `vue-tsc --noEmit`、`vite build`、完整 vitest **72 文件 630 条**全过；
- 全量门禁 **tests=7147 failures=0 errors=0 skipped=0，1583.598s（26m24s）**（R76 7149，-2；XML SHA-256 `F276A42F8A23FC457A4B1648F4CAD4BF3EDD2E74938BACFD82B7240AC6BC3C85`）；CI `52986549819` **success**。

### 未完成

- 旧镜头任务、增量/审计/导出资料链、`style/narrative.py`/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

## Round 76：删除旧产物打包/审核/返修链（代码收口 step 2，2026-12-31，未发版）

### 删除

- `backend/app/agents/artifact_review.py`（249 行）、`backend/app/style/artifact_pack.py`（351 行）；
- `POST /projects/{id}/artifacts/rework` 端点 + `ArtifactReworkRequest`（projects.py -39 行）；
- `style/jobs.py` 的 `_pack_and_review_artifact` 及 2 处调用（-54 行）；
- `backend/tests/test_artifact_pack.py`、`backend/tests/test_artifact_review.py`（-173 行）。

### 说明

- 旧数据已在 Phase 4B 清空；旧写入口冻结；前端无该链路。`DistillArtifact` 表/模型保留空壳。
- 合计 **-868 行**；代码提交 `12fb7be`。

### 验证

- 定向（action_catalog / project assets / distill_jobs / freeze / style API）全过；
- 全量门禁 **tests=7149 failures=0 errors=0 skipped=0，1503.216s（25m03s）**（R75 7158，-9；XML SHA-256 `8DBA0884D2AFB32D183553619F661278CF37A1DB60F3BD3FB07A16815B674FCE`）；
- CI `52973825024` **success**。

### 未完成

- 旧人物模板、镜头任务、增量/审计/导出资料链、`style/narrative.py`/`jobs.py` 旧执行体；38 app / 47 tests 仍 import narrative。

## Round 75：新引擎共享层拆分（代码收口 step 1，2026-12-31，未发版）

### 变更

- 新增共享模块：`backend/app/llm/routing.py`（`resolve_distill_provider`）、`backend/app/style/run_status.py`（任务状态）、`backend/app/style/notices.py`（`emit_notice`）、`backend/app/style/chapter_sampling.py`（章节加载/采样/来源 hash）。
- 新引擎调用方改用新模块：`style/corpus_pipeline.py`、`style/dimension_discovery.py`、`style/character_deep.py`、`style/character_deep_jobs.py`；`character_deep_jobs` 通知不再依赖旧 `_terminal_payload`。
- 旧 `style/narrative.py` / `style/jobs.py` 对应函数保留兼容 wrapper（-153 / -71 行）。
- 修复：`281b3d2` 恢复拆分误删的 `_FAILURE_LABELS` / `_FAILURE_NEXT_STEPS` / `_FAILURE_ORDER`（首轮 CI 5 条失败归因测试 NameError）。

### 验证

- 定向 8 文件全过；`test_distill_error_branches` / `test_distill_fixes` 修复后通过；
- 全量门禁 **tests=7158 failures=0 errors=0 skipped=0，1557.637s（25m57s）**（XML SHA-256 `41ACCEDE88C954B6E175633CD30939560C819EE4043855F1C66D48309493DC82`）；
- 代码提交 `d61a6bd` + `281b3d2`；CI `52965259837` **success**。

### 未完成（step 2）

- 38 个 app 文件 / 47 个测试仍 import `style.narrative`；剩余直接依赖需迁移；
- 旧模块（7,828 行）、旧端点、43 个旧测试、旧表列尚未删除。

## Round 74：Phase 4A —— 安全归档 + 旧入口清理（2026-12-31，未发版）

### 变更

- **旧数据归档**（只读）：`docs/evidence/round74-phase4-20261231/archive/` 7 文件 / 52,011,080 bytes；含 projects 53、style_distills 11（压缩 23.8 MB）、旧任务 36、模板 1、summary 1、artifacts 12、chunks 676；`manifest.json` 记录逐文件 SHA-256 与源库 SHA `002260D9…4FAF`。**未删数据库行/表**。
- **前端旧 UI 删除**：`ProjectWorkspace.vue` 移除旧版文风提炼块（-78 行）。
- **Agent 旧动作过滤**（`action_catalog.py`）：冻结时 `narrative_rebuild`、`style_narrative_repair`、`character_template_apply`、`character_template_clear` 从 `list_actions`/`match_actions` 移除；默认 false 不变。

### 测试 / 验证

- `tests/test_action_catalog.py` +1（冻结隐藏/解冻恢复）；定向 action_catalog/freeze/style API/persona 全过；
- 前端 `vue-tsc`、`vite build` 8.12s 通过（dist 已删）；
- 全量门禁 **tests=7158 failures=0 errors=0 skipped=0，1395.876s（23m16s）**（R73 7157，+1；XML SHA-256 `41B4CB19A245D2A9703F46BE09297E84EE5BB289659222906F8430444FCB1F02`）；
- 代码提交 `4571ee1`；CI `52928202415` **success**。

### 未做（Phase 4B，阻塞）

- **不能完整删除**：6 个项目仍引用 5/6/7（无新引擎产物），11 个项目仍依赖 `style_narrative`；
- 旧代码（`style/narrative.py` 等）、43 个旧测试、旧只读端点、旧表删除/归档后清理；
- 导出/审计/草稿/复用库/模板最终去留；5/6/7 迁移或永久 legacy。

### Phase 4B：旧引擎数据清空（2026-12-31，用户要求）

- `style_distills` 11→0、旧任务（narrative/narrative_lens）31→0、distill_artifacts 12→0、
  distill_chunks 676→0、character_templates 1→0、有 `style_narrative` 项目 11→0；
- 保留 book_digest 3、character_deep 2、新引擎表与正文数据；
- 备份 `D:/Temp/r74-gold/novel_dev-before-wipe.db`（清空前 SHA `002260D9…4FAF`）；
- VACUUM 后主库 464,977,920 bytes，SHA `358804018DBC81433B9556697530FC5A3A730104CD2D543B34514456B54C47E4`；
- 51/52/53 仍 ready/预检 pass/档案 2,759 字；5/6/10/11/47/50 旧档案已无，需新引擎重做；
- 代码未整文件删除（共享 provider/tier/book_digest 仍被新引擎 import）；旧写入口保持 409 冻结。

## Round 73：Phase 3 —— 旧引擎冻结（写入口 409 + UI 收起）（2026-12-31，未发版）

### 变更

- **冻结配置**（`backend/app/config.py`）：`legacy_engine_frozen`（env `LEGACY_ENGINE_FROZEN`，默认 false）。
- **写入口 409**（`backend/app/routers/projects.py`）：FastAPI 依赖 `_legacy_engine_guard` 加在 distill/resume、build-narrative、artifacts rework、style-distills apply、character-template(+apply)、persona save/complete、style-narrative repair；`_maybe_auto_distill` 冻结时跳过。
- **UI**（`frontend`）：`StyleEngineStatus.legacy_frozen`；`ProjectWorkspace` 隐藏旧版文风提炼并提示。

### 测试 / 验证

- 新增 `backend/tests/test_legacy_engine_freeze.py` 3 条；定向 17 passed；`vue-tsc` exit 0、`vite build` 8.39s。
- 全量门禁 **tests=7157 failures=0 errors=0 skipped=0，1429.503s（23m50s）**（R72 7153，+4；XML SHA-256 `8CA578FAA17518E7CA61E91B855F1BC45A7DD13B8F6D5D3F59B26B80A030883D`）；
- 代码提交 `7142376`；CI `52922827797` **success**；
- 真实服务：`/healthz` 200、项目 51 `legacy_frozen=true`、`POST /distill` 409、`GET /distill/jobs` 200；主库 SHA `002260D9…4FAF`。

### 未做（Phase 4）

- 删除旧代码/43 个旧测试/旧数据表；导出/审计/草稿/复用库/模板最终去留；5/6/7 永久 legacy 决策。

## Round 72：Phase 2 —— 规则质量门 / story_map 复核 / 映射 / roleplay 声纹（2026-12-31，未发版）

### 变更

- **规则质量门**（`backend/app/style/corpus_pipeline.py`）：`MIN_RULE_PRECISION=0.3`；`corpus_engine_ready` 读取 `pipeline_json.rules.precision`，低于阈值直接判不就绪。novel12（0.044）实测 `ready=false`。
- **roleplay 声纹**（`backend/app/roleplay/chat.py`）：`_new_voice_block` 从 `StyleVoiceCard` 取角色说话习惯 + 3 条样本，支持 `character_map` 与 `scope.aliases`；`build_system`/`run_chat` 注入；旧 `_voice_block` 保留。
- 测试：`test_prefer_corpus_engine.py` +1（低精度不就绪）、`test_roleplay_new_voice.py` 4 条、`tests/test_roleplay.py` system 注入断言。

### 数据 / 决策

- 真实库 51/52/53 设 `character_map`（程野→刘十三、许南→程霜、外婆→王莺莺）；人物档案块 0→2,759 字；声纹块 125 字。
- `story_map` 复核：append-only 版本历史（v1/v2），读取取最新，**不是重复 bug**（更正 R71）。
- 导出/审计/返修/草稿/复用库/人物模板 **不新建**，保持旧引擎只读 legacy；5/6/7 **冻结**不跑新 pipeline。

### 验证

- 全量门禁 **tests=7153 failures=0 errors=0 skipped=0，1423.706s（23m44s）**（R71 7147，+6；XML SHA-256 `4AFA7092B643D0FCC164C06F497F2D7597626F3A6017ADD6EF8FD26D064940D5`）；
- 代码提交 `20fbad1`；CI `52917079322` **success**；真实库 SHA `0602649…04E6`。

## Round 71：Phase 1 新引擎补全 + 「新引擎优先」灰度（2026-12-31，未发版）

### 变更

- **新引擎优先灰度**（`backend/app/config.py`、`style/corpus_pipeline.py`、`generation/engine.py`、`generation/plot_structure.py`、`style/guardrails.py`）：`prefer_corpus_engine=false`（默认）→ `true` 且 `corpus_engine_ready` 时，预检跳过旧 `reusable_narrative`；`_style_narrative` 返回 None；新人物档案/guardrails/结构/新禁忌启用；旧语感合同与旧禁忌让位。调用签名 `_prose_contract_block(project, db)` / `_allow_dialogue_merge(project, db)`。
- **测试**：新增 `test_prefer_corpus_engine.py` 6 条；`tests/test_upgrade3_craft.py` 源文本断言更新。

### 真实迁移

- 真实库 novel 10/11/12 `corpus_pipeline(force=True)` 全部 `done`：68/448,270/414.6s、87/308,701/614.5s、80/294,157/878.3s。
- 规则通过率 10 0.64、11 0.689、**12 0.044（异常）**；story_map 每本旧+新 2 行未去重。
- 10 的 force 重建曾覆盖 deep 档案，已从 Phase 1 前备份恢复刘十三/程霜 deep（4 lite + 2 deep）。
- 真实 `backend/.env` 设 `PREFER_CORPUS_ENGINE=1`（未提交）；51/52/53 预检通过、旧档块为 None、新结构 5 条；人物档案 0 字（名字不匹配、无 mapping）。
- 真实服务 `/healthz` 200、51 `engine_ready=true`、`/preflight` 200（warn 3 条）。

### 验证

- 全量门禁 **tests=7147 failures=0 errors=0 skipped=0，1415.369s（23m35s）**（R70 7140，+7；XML SHA-256 `A3904314809CBE2E0BE0022618825567C129BB1D162C79F02636E15C0ACB2194`）；
- 代码提交 `d636afa` + 测试修正 `49882ca`；CI `52911487905` **success**（首轮 `52909485859` failed，已修正）。
- 备份 `D:/Temp/r71-gold/novel_dev-before-phase1.db`（`75353F0B…95BD`）；收尾主库 SHA `782186B9…5FD9`。

## Round 70：旧蒸馏引擎下线评估（2026-12-31，未发版）

### 评估结论

- 真实库只读审计（`audit.py`）：53 项目、11 个仍有 `style_narrative`、9 个有参考语料项目全部 old-only；被引用的 5/6/7/10 四本书新 pipeline `status=done` **0/4**；5/6/7 无任何新引擎产物；新引擎 3 故事底图 / 39 场景类型 / 24 声纹 / 2 人物档案 / 0 镜头 / 0 结构。
- 预检仍旧优先（`_require_distill_ready`: reusable_narrative → lens → corpus）；旧档案存在时新人物档案/guardrails/规划结构被跳过；消费侧缺 roleplay 声纹、导出包、审计/返修、草稿助手、旧档案复用库、人物模板 6 项；`book_digest` 独立于本下线目标。
- 下线条件 C1–C7 全部未满足（`out/retirement_checklist.json`），结论：**不能下线**。

### 建议

- Phase 1：10/11/12 跑完 corpus_pipeline 并置 done + 灰度「新引擎优先」；
- Phase 2：补 roleplay 声纹（最小缺口），再评估其余消费侧；
- Phase 3+：迁移/冻结 5/6/7 项目，再冻旧任务、弃用端点、删除与归档。

- 本轮无代码改动、不跑门禁（引用 R69 的 `tests=7140`）；证据 `docs/evidence/round70-old-engine-retirement-20261231/`。

## Round 69：结构参考 A/B + 连续性降级 + map 并发（2026-12-31，未发版）

### 新增 / 变更

- **结构参考大纲 A/B（实验）**：副本库 `build_plot_structure_for_novel` 生成 5 卡/4 统计（1 次调用）；同一 outline 两次 `plan_nodes_with_llm`（带/不带 `structure_block`）：节点都 5，with beats 3/397 字/结构二元组重合 3，without beats 4/435 字/重合 0；复制检查 clean。结论：结构参考进入规划提示并改变输出（最后节点不提前写结局），单样本不证明质量提升。
- **连续性硬冲突降级**（`backend/app/config.py` + `generation/engine.py`）：`CONTINUITY_HARD_CONFLICT_POLICY=block|downgrade`（默认 block 不变）；downgrade 保存正文并写 `downgraded=true`/`final_high`，不再整章丢弃。
- **深画像 map 并发**（`style/character_deep.py`）：`CHARACTER_DEEP_MAP_CONCURRENCY`（1–6，默认 3）；ThreadPoolExecutor + `contextvars.copy_context()` 保留计量归属；结果按组序合并。

### 测试

- `test_character_deep.py` +1（Barrier 证明 2 组并行 + 线程内 usage context 保留）；
- `test_continuity_guard.py` +2（downgrade 保存/默认 block 仍抛）；
- 全量门禁 **tests=7140 failures=0 errors=0 skipped=0，1427.576s（23m48s）**（+3；XML SHA-256 `D98B82F682F6AE473E31188F81265121AED446527F4B6002406761C70033E861`）；
- 代码提交 `740f48e`，CI `52895521820` **success**。

## Round 66–68：deep 盲评 + 角色对话 A/B + AI 预判（2026-12-31，未发版）

### 新增

- **章节匿名盲评包**（R66）：复用 R61 的 lite/deep 各 3 章 → 6 篇随机 A/B、评分表、答案 key、`build_pack.py`/`score_blind.py`。
- **角色对话注入新引擎人物档案**（R67，`d4a4de7`）：`render_reference_character_block`（deep 优先、支持 `character_map`）接入 `roleplay/chat.py` 的 system；此前角色对话只认旧 `style_narrative.characters`，新引擎 lite/deep 档案完全未注入。

### 实验

- lite vs deep 角色对话 A/B：同角色（刘十三）、同 3 问；deep 3 次/19,772 tokens，lite 3 次/19,382 tokens，lite 重建 1 次/12,632 tokens；档案块 918 vs 646 字；每条 6 条证据；产出 3 对匿名包。
- AI 辅助盲评（R68，provisional）：12 次调用（正常 + 换位各一轮）。章节 3/3 split（两轮都偏好位置 A，位置偏置）；对话 dlg1/dlg2 两轮一致判 lite 胜，dlg3 split；总体均值 lite 4.5 vs deep 3.67。

### 结论（临时）

- deep 暂不做默认：保持 lite 默认、deep 按需（点名/深画像任务）；
- `inferred` 注入策略不涉及：真实 deep 档案六字段为 verified/observed_extracts，无 inferred；
- 章节 deep/lite 胜负必须人工盲评（AI 评委位置偏置已实测）。

### 测试

- 后端 +2（角色对话档案渲染/注入）；全量门禁 **tests=7137 failures=0 errors=0 skipped=0，1429.945s（23m50s）**（R64 7135，+2；XML SHA-256 `DE37ECEE23346AEBCCEA8D02FABE2499D62BB1BC1B1C4A69C367902FB9B5254A`）；
- 代码提交 `d4a4de7`，CI `52850487464` **success**。

## Round 64：修 R63 真实环境发现的 3 个问题（2026-12-31，未发版）

### 修复

- **深画像计量按 job 归属**（`backend/app/style/character_deep_jobs.py`）：source `character_deep:<novel>` → `character_deep:<novel>:<job>`；`usage_scope(project_id=0)` → `project_id=run.project_id`；完成状态行同时写 `result` 计数与真实 `usage.calls/tokens`。修复「第二个 job 把第一个 job 的 token 算进来」（R63 job36 `calls=4` = job35 2 + job36 2）。
- **深画像完成后刷新书级计数**（`frontend/src/components/StyleCharacterPanel.vue` + `ProjectWorkspace.vue`）：仅在「运行中 → 终态」emit `books-changed`，父组件 quiet 重拉 `style-engine/status`，不再需要手动点「刷新状态」。
- **启动打印实际 LLM 路由**（`backend/app/main.py`）：数据库模型设置 > `.env` > providers.yaml 默认；启动日志输出 writer/distiller 生效值。`.env.example` 注明优先级。

### 测试

- 后端 +2：`test_deep_usage_summary_is_per_job`、`test_deep_job_scopes_metering_by_job_and_project`；
- 前端 +2：`styleCharacterPanel.test.ts`（running→success emit 一次；一直 running 不 emit）；
- 真实服务启动日志实测：`writer=opencode-go/deepseek-v4.1-flash；distiller=opencode-go/deepseek-v4.1-flash`；
- 前端 `vue-tsc` exit 0、`vitest` **630 passed**（10.01s）、`vite build` 8.29s；
- 全量门禁 **tests=7135 failures=0 errors=0 skipped=0，1434.873s（23m55s）**（R62 7133，+2；XML SHA-256 `92063390FBF8BF0805D3943B44514A6F3C4AA5A8580E4E675E78619727361A00`）；
- 代码提交 `b5221bc`，CI `52836846195` **success**。

### 遗留

- 历史 `character_deep:10` 累计 usage 行不迁移（新 job 才按 job 记账）；
- `result.calls`（builder 逻辑调用数）与 `usage.calls`（provider 实计）差异保留，状态行同时展示；
- 成本看板对 per-job source 的展示/聚合未核对。

## 真实服务 + 浏览器点验（2026-12-31，未发版）

### 验证

- 真实 8000 服务 + 真实库启动：自动补 `projects.character_map` 列、建 `style_character_profiles` 表（含 `depth`）；SPA 同源托管正常。
- 人物映射：GET/PUT 200；非法项目人物/参考角色 400 且不覆盖；浏览器改「许南→智哥」保存后服务端确认；验证后回滚 `{}`。
- 深度画像：API job 35（刘十三，`max_groups=1`）2 次调用 / 20,504 tokens / 33 条观察，`deep_fields_verified`；浏览器 job 36（程霜）预估 2 次/2 分钟 → running（`程霜: reduce 2/2`）→ success（30 条观察），可信度 lite 0 → deep 2。

### 已知问题（待下一批）

- 深画像完成后书级计数「参考书 1 份（其中深度 1 份）」不自动刷新，需手动「刷新状态」。
- job 36 `usage.calls=4` 与 `result.calls=2` 口径不一致（原因未核实）。
- `.env` `LLM_PROVIDER=zhipu` 与实际生效 `OpenCodeGo` 不一致（渠道来自 DB 设置）。

### 状态

- 真实库新增 2 份 deep 档案 + 2 条 job（有意保留）；WAL checkpoint 后主库 SHA-256 `7C81EAFEA825B2B5B83FF31085A45B0128CE9117C78E52FE820616B76EB97F3D`；验证前备份 `D:/Temp/novel_dev-realcheck-20261231.db`。
- 服务已停、临时 `dist` 已删、自开 Edge 窗口已关；无代码改动，不跑全量门禁。

## 人物映射 / 深度画像面板 / 档案可信度 / 镜头退休阈值（2026-12-31，未发版）

### 新增

- **人物映射**：`projects.character_map`（JSON，迁移自动补列）+ `GET/PUT /api/projects/{id}/character-map`；`PUT` 校验项目人物（`plot_bible.characters`）与参考角色（声纹卡/人物档案），未知人名 **400** 且不改已存映射；`style-engine/status` 透出 `character_map`、`voice_card_names`、`profile_names`。
- **深度画像面板**（`frontend/src/components/StyleCharacterPanel.vue`）：角色多选（≤6）、组数 1–16、调用/分钟/token 预估、启动 `character-profiles/deep` 后台 job、4s 轮询状态与进度。
- **人物档案可信度显示**：lite/deep 份数、每本书 deep 份数、〔推断〕/〔推断·深度证据〕标记规则说明。

### 变更

- **声纹映射**：`retrieve_voice_cards(..., mapping)` / `render_voice_block_for_project` 读项目映射；`_map_cards_to_characters` 支持强制配对（优先于自动打分），渲染标「对应参考角色：X，只借语气不照搬人名」。
- **人物档案映射**：`render_character_profiles_block` 支持映射，按项目角色名渲染参考档案并标「（对应参考角色：X，只借行为逻辑）」；悬空映射退化为空块。
- **镜头退休阈值**（`backend/app/style/lens_library.py`）：`usage>=5 & win_rate<0.35` → **`usage>=8 & win_rate<0.25`**（常量 `RETIRE_MIN_USAGE`/`RETIRE_WIN_RATE`，排序保底同口径）。

### 测试

- 新增：映射强制配对、档案映射渲染、GET/PUT 校验、状态名字透出、7/8 次退休边界、win_rate 0.4 不退休。
- 定向 10 文件 **154 passed / 0 failed / 0 errors / 0 skipped，16.044s**；`vue-tsc --noEmit` 与 `vite build` 通过（构建后删 `dist`）；全量门禁 **tests=7133 failures=0 errors=0 skipped=0，1467.728s（24m27s）**（R61 7127，+6；XML SHA-256 `1E45ED43C62C5A8898B90919F42DA095BC7571E859D4ECD8A7682FD61E1F5260`）；CI `52814586329` **success**。

## deep 画像注入预算放大 + A/B 验证（2026-12-31，未发版）

### 变更

- **deep 档案渲染预算**（`backend/app/style/character_profile_store.py`）：检测 `depth="deep"` 或 `evidence_stats.level="deep"`，单角色 700→1600 字、整块 2400→4800 字、行为/底线/经历列表 4→8 条、关系 3→5 人、条目 60→80 字、说话方式 140→240 字；lite 保持原预算。
- 测试：`test_character_profile_store.py` +1（同一内容 deep 渲染更长、多出第 5 个关系人）。

### A/B 验证（同项目/大纲，各 3 章）

- deep 组：gate **3/3**、AI 腔 1/0/1、对白 .274/.429/.292；prompt 人物档案块 **2,109 字**。
- lite 组：gate **2/3**（ch3 段数 46）、AI 腔 2/2/1、对白 .341/.505/.338；档案块 1,381 字。
- 深度画像：2 角色、6 次调用 / 53,230 tokens / 73 秒、114 条观察全部通过；A/B 总墙钟 1,291s。
- 全量门禁 **tests=7127 failures=0 errors=0 skipped=0，890.627s（14m51s）**（`gate/full-gate.xml`，SHA-256 `ED8BE0970F9E58F6FAB3559DADD0C9603B14C7802873E862C4FED5F9BE22667D`）；代码提交 `c8b1aed`，CI `52805514790` **success**；文档提交/最终 CI 见交付说明。
- 仍差：3 章小样本、无盲评、人物对话场景未测。

## 人物深度画像（全量出场 map-reduce，按需 + agent 可提卡）（2026-12-30，未发版）

### 新增

- **深度画像 builder**（`backend/app/style/character_deep.py`）：全书出场窗口 → 每组 16K 字、最多 `max_groups` 组；map 只抽「field+fact+逐字 quote+章号」并回原文核验；reduce 汇总六字段 + claims；字段证据优先用已验证观察（`observed_extracts`），其余 inferred/observed_names/chapter_located。
- **独立后台任务**（`backend/app/style/character_deep_jobs.py`）：复用 `DistillRun` 状态/进度/通知，`usage_scope(source="character_deep:<novel>")` 计量；成功写 `depth="deep"` 覆盖 lite 档案。
- **API**（`backend/app/routers/projects.py`）：`POST /projects/{id}/character-profiles/deep`（characters/max_characters/max_groups/novel_id/force，活动任务防重 + 成本预估）；`GET` 返回 lite/deep 份数与最近任务；status 每本书增 `character_profiles_deep`。
- **agent 可控**（`agents/action_catalog.py` + `pending_actions.py` + `registry._operation_payload`）：动作 `character_deep_start`（触发词「深度画像/角色深度画像/人物深度画像」），服务端补角色白名单、人数/组数校验与成本预估，用户确认卡后执行。
- `models.py`：`StyleCharacterProfile.depth`；`db.py` 迁移项；前端类型 + 状态卡显示。

### 真实验证与门禁

- 刘十三 2 组+reduce（修复后）：**3 次调用 / 24,865 tokens / 56 条观察通过（1 条被拒）**；身份/说话方式/行为倾向 verified、关系网/关键经历 observed_extracts、性格底线 inferred，状态 `deep_partially_verified`，渲染 648 字。
- 真实验证抓到并修掉：第一版 reduce 只返回 `fields.claims` 不给正文，导致「48 条观察全过、档案渲染为空」；`d938675` 兼容 `fields` 包装 + 合并 claims + 用已验证观察兜底字段正文，并在 prompt 中写死「字段内容 + claims」格式。
- 定向 10 文件 **148 passed**；前端 `vue-tsc --noEmit` / `vite build` 通过；全量门禁 **tests=7125 failures=0 errors=0 skipped=0，1704.088s（28m24s）**（`gate/full-gate.xml`，SHA-256 `FDE5C326833474981906C15C838E146A9D3721A73CC041574F326F3329E813DE`）；代码提交 `b3da58e`，CI `52775628607` **success**；文档提交/最终 CI 见交付说明。
- 仍差：前端角色勾选/按钮、并发 map、深度画像 A/B、inferred 注入策略。

## 人物档案扩证据量（推断质量取决于证据量）（2026-12-30，未发版）

### 变更

- **人物档案证据扩容**（`backend/app/style/character_profile_store.py`）：`MAX_SOURCE_CHAPTERS 6→12`、`EXCERPT_BUDGET 6000→18000`、每章最多 2 窗口、最多 16 窗口；`_excerpts_for` 取章内首/尾窗口；新增 `_evidence_stats`（提及次数/覆盖章/窗口数/送入字数/等级 rich|medium|thin），写入 `profile.evidence_stats` 与 `source.evidence_level`；渲染块显示「证据：16 窗口/16 章/提及 1453 次（证据充足）」。
- **prompt**（`backend/app/style/character_profile.py`）：正文最多拼 16 段（原 6 段）；新增 `evidence_note` 参数，告知模型全本提及/覆盖章/窗口数，允许基于证据推断但尽量给 claims。
- 测试：`test_character_profile_store.py` +1（证据量落库与渲染）。

### 真实验证与门禁

- 同一本 reference book 重建 6 份档案：字段 **verified 13→17、inferred 13→9**；程霜、王莺莺六字段全部 verified；球球行为倾向 18 条、程霜 13 条；6 次调用 / **89,087 tokens**；渲染块 2,097 字。
- 定向 19 文件 **285 passed**；全量门禁 **tests=7116 failures=0 errors=0 skipped=0，1501.314s（25m01s）**（`gate/full-gate.xml`，SHA-256 `B8EAD3582C58B3F382DFBC270B2E68B1A0024A9FF393BC15CF3E72F75F5F77C0`）；代码提交 `310e50c`，CI `52757009646` **success**；文档提交/最终 CI 见交付说明。

## 重跑可靠性 + 规则卡证据门禁 + 人物档案字段级证据（2026-12-30，未发版）

### 修复

- **force 重跑唯一键冲突**（`backend/app/style/corpus_pipeline.py`）：新增 `_purge_book_cards`，`force=True` 时在第 1 步前按 `source.novel_id` 清掉该书全部 `project_id=0` 卡（`manual_` 保留）；状态写 `card_purge`。已有 30 张旧卡的参考书重跑成功。
- **规则卡证据门禁（P1）**（新 `backend/app/style/card_quality.py`）：整本语料去空白归一化后核验 `source.evidence`（high/low/quote…）引文能否定位（容忍 `|`/`/`/换行/省略号拼接）；无证据或定位失败 → `status="weak"`（不进生成），`source.evidence_gate` 记录原因；pipeline 新增 `enforce_card_evidence` 步骤与状态 `card_evidence`。
- **人物档案字段级证据（P2）**（`backend/app/style/character_profile_store.py`）：优先用模型 `claims`（field+quote）逐条定位到对应章节片段；关系网人名、关键经历「第N章」做确定性兜底；无依据字段 `inferred`，渲染加「〔推断〕」；新增 `field_evidence` 与四档 `evidence_status`，`source.kind` 改 `fields_with_field_evidence`。

### 测试与真实验证

- 测试：`test_card_quality.py`（5）、pipeline +2、人物档案 claims 用例。
- 真实重跑（副本库，已有 30 张旧卡）：pipeline `done`，用量 **68 次 / 358,475 tokens**；`card_purge=30`；卡证据 checked 51 / located 50 / demoted 1，**active 18 张全 located**；forbidden 32 词、7 个被拒、入库 0 错；人物档案 6 份、**23/36 字段有证据**（verified 13 / inferred 13 / observed_names 4 / chapter_located 6）。
- 定向 19 文件 **284 passed**；全量门禁 **tests=7115 failures=0 errors=0 skipped=0，1524.090s（25m24s）**（`gate/full-gate.xml`，SHA-256 `93206FD1977944C4FE515C76E0B0734632D1A54418672AAC94E627E704352914`）；代码提交 `a1edd06`，CI `52747211330` **success**；文档提交/最终 CI 见交付说明。

## forbidden 写库前逐词回查（P0 数据门禁）（2026-12-30，未发版）

### 修复

- **forbidden 假禁忌**（`backend/app/style/forbidden_library.py`）：R55 基线发现 30 个禁忌词里 6 个其实是原文常用词（`然而` 10 次、`但是` 3 次等）。新增写库门禁：用**整本语料**逐词回查，`occurrences > 0` 即拒收并记录次数；`force=True` 先删旧行（抽取失败/全部被拒也不留旧脏数据）；无有效词返回 `no_verified_rules`；payload 增 `verification`（规则/语料长度/被拒词）。
- 测试：`test_forbidden_library.py` +3（语料出现的词被拒并记次数、全部被拒时 force 清旧行、force 失败也清旧行）。

### 真实验证与门禁

- 副本库重跑 novel 10：pipeline `done`，用量 **64 次调用 / 367,992 tokens**；入库 **30 词、`stored_invalid=[]`、precision=1.0**；拒收 4 个假禁忌（`然而` 10、`紧接着` 1、`他知道，` 3、`我告诉你` 1）；R55 的 6 个假禁忌全部不再入库。
- 定向 3 文件 **28 passed**；全量门禁 **tests=7106 failures=0 errors=0 skipped=0，1585.121s（26m25s）**（`gate/full-gate.xml`，SHA-256 `B0E98EE50D182538714B5E1B61B433D239B0E69C3AFECA6556CCA63F0C1E64D5`）；代码提交 `8b75ddb`，CI `52736997336` **success**；文档提交/最终 CI 见交付说明。
- 已知未修：force 重跑已有库时旧 weak 节拍卡撞唯一键（列为下一轮）。

## pipeline 模型用量计量 + 长跑/实战验证（2026-12-30，未发版）

### 新增

- **pipeline 用量计量**（`backend/app/style/corpus_pipeline.py`）：`run_corpus_pipeline` 拆为公开包装 + `_run_corpus_pipeline_body`；包装用 `usage_scope(project_id=0, source="corpus_pipeline:<novel_id>")` 包住整轮，结束后 `_pipeline_usage` 按来源 + 起始时间聚合 `llm_usage_events`（调用数 / total_tokens），写回 `raw_novels.pipeline_json.usage`；聚合/写回失败只 WARN，不影响主流程。
- 测试：`test_corpus_pipeline.py` +1（monkeypatch 聚合函数，验证结果与状态都含用量）。

### 验证（本轮 10 章长跑与两个实战脚本）

- 长跑：pipeline 376.6s；生成 178 次调用 / 828,549 tokens；7/10 章成功且 gate 全过；镜头退休真实触发（2 个镜头 usage=5、win_rate=0.32 → retired）；`comparison_incomplete` 0 次；ch2 连续性硬冲突（时间倒退）丢整章；ch6/7 网络 DNS 抖动。
- forbidden 重写实战：真实 provider 重写提示 770 字，四维禁忌全命中；含禁忌词的草稿重写后 55 字且不含禁忌词。
- 结构 A/B：结构块 316 字注入规划层，带/不带各 3 节点、各 4 节拍，本样本差异不明显（需扩大样本）。
- 定向 16 文件 **246 passed**；全量门禁 **tests=7103 failures=0 errors=0 skipped=0，1505.034s（25m05s）**（`gate/full-gate.xml`，SHA-256 `5D0D86B346A946A41E85B4F1D335A08AF234CAC4330BB818346FCD6A483239E1`）；代码提交 `735281d`，CI `52714987607` **success**；文档提交/最终 CI 见交付说明。

## 跨章审校降级 + 镜头排序保底 + 书级禁忌/humor 接卡（2026-12-30，未发版）

### 修复

- **跨章审校不再丢整章**（`backend/app/generation/plot_fulfillment.py` + `config.py`）：`_compare` 对 `prior` 定位失败也重试一次（更严格「逐字唯一」提示）；`enforce` 遇 `comparison_incomplete` 且可重试时，按 `settings.continuity_incomplete_degrade`（默认 True）记录 `continuity_unconfirmed` 并放行，非可重试错误（预算超限/HTTP 4xx）仍阻断。
- **镜头排序先验**（`backend/app/style/lens_library.py`）：未用镜头 0.45、已用未满 5 次保底 0.5、`usage≥5` 用真实胜率，避免「一失败就被未用镜头挤掉」。

### 新增

- **书级反向禁忌**（`backend/app/models.py` `StyleForbidden` + `backend/app/style/forbidden_library.py`）：pipeline 抽样 3 章、一次调用产出四维禁忌词（每维≤8），丢弃含角色名/书名条目；`engine._style_forbidden(db, project, narrative=None)` 按「旧档 → 调用方解析档案（含旧库命中）→ 书级」取用，替换 RAG/同步生成/流式生成/重生成四处消费点。
- **humor 接卡**：`_humor_rewrite_block(db, project)` 新引擎项目读书级 `dim=幽默手法` 卡，旧项目不变。
- `corpus_pipeline` 第 12 步 `run_forbidden`；测试新增 `test_forbidden_library.py`（6）、`test_humor_block.py`（4），更新 pipeline/镜头/审校/幽默测试。

### 真实验证与门禁

- E2E（副本库）：pipeline **388.5s**（100 active 卡 / 18 场景 / 8 声纹 / 6 档案 / 3 镜头 + 8 模式卡 / 4 结构卡 + 4 统计 / **4 维 32 条禁忌**）；两章 3387 字（gate 通过）与 2193 字（段数 50 未达标）；生成 61 次 / 194,856 tokens。
- 定向 20 文件 **285 passed**；全量门禁 **tests=7102 failures=0 errors=0 skipped=0，1558.391s（25m58s）**（`gate/full-gate.xml`，SHA-256 `CE1640FA9328C1F2A8F472AE9E6C7DA64AEEA2403721C2C48186D4CECD4E18ED`）；代码提交 `72fdb36`，CI `52700711484` **success**；文档提交/最终 CI 见交付说明。

## 镜头档案 + 章纲结构参考迁入新引擎（书级，改进版）（2026-12-30，未发版）

### 新增

- **书级表**（`backend/app/models.py`）：`StyleNarrativeLens`（镜头 + 模式卡）、`StylePlotStructure`（结构统计 + 编排卡），多项目复用。
- **镜头库**（`backend/app/style/lens_library.py`）：3 章抽样挖模式 + 1 次镜头发现（**无离线成对验证**，4 次调用/本）；用声纹卡角色名/书名做确定性脱敏、不存原文例子；渲染按本章大纲动态挑 2 镜头 + 3 模式卡；`apply_lens_usage` 把使用战绩写项目 overlay（书级不按项目写胜率）。
- **结构库**（`backend/app/style/structure_library.py`）：`story_map` 标签的确定性结构统计（情绪峰位置/间隔、节拍构成、章长、每章场景数，零调用）+ 1 次结构化编排卡（场景类型/节拍/钩子/伏笔跨度，禁专名与剧情摘要）。
- **接线**：`corpus_pipeline` 第 10/11 步（幂等、失败不阻断）；`plot_structure.for_project` 无旧档时读新结构产物（旧路径不变、仍 fail closed）；`engine._lens_prompt_block` 书级渲染；`engine._apply_lens_feedback` 在无完整镜头档时委托 overlay；状态接口/前端透出「镜头 N 个 · 结构卡 K 张」。
- **修复**：项目 overlay 会让镜头块误判成旧项目完整档、第 2 段起丢失提问/信号；改以 `library=book_overlay` 判定并仍走书级渲染。
- 测试：`test_lens_library.py`（9）、`test_structure_library.py`（7）、pipeline（+3）、状态接口（+1）。

### 真实验证与成本

- 副本库跑《云边有个小卖部》：pipeline **308.1s**（R45 基线 290.3s，+17.8s）；3 镜头 / 8 模式卡 / 5 编排卡 / 4 行结构统计；生成 2 章（3166 字 / 4135 字，gate 均 true），生成用量 54 次 / 211,992 tokens。
- 定向 16 文件 **258 passed**；前端 `vue-tsc --noEmit` / `vite build` 通过；全量门禁 **tests=7085 failures=0 errors=0 skipped=0，1599.415s（26m39s）**（`gate/full-gate.xml`，SHA-256 `ABA04628F86254E3B9778A97E7D146AAD9635207D4CB46C6F0914278D7CD57BB`）；代码提交 `b923f9c`，CI `52687299338` **success**；文档提交/最终 CI 见交付说明。

## 新流程真实验证：人物档案修复 + 旧档案库隔离（2026-12-30，未发版）

### 修复

- **人物写作档案六字段全空**（`backend/app/style/character_profile_store.py`）：旧 `normalize_character_profile(..., sources=...)` 的 Strict 路径只接受模型 `claims` 数组，而真实 provider 直出六字段、无 claims → 字段全丢（旧引擎 `style_narrative.characters` 同样全空，是长期空壳）。改为 `sources=None` 非严格分支直取模型字段，`evidence_status=model_claimed_unverified`，空字段不落库，渲染自写短标签并标注「模型归纳，非逐句原文证据」。
- **新引擎项目命中旧 `style_distills` 库**（`backend/app/generation/engine.py::_style_narrative`）：项目无 `style_narrative` 且 `corpus_engine_ready` 为真时直接返回 `None`，不再经 `_degraded_narrative` 从旧库捞历史档（同时省掉全量语料 hash）；判据失败退回旧路径。
- 测试：`test_character_profile_store.py` 改写 6 条、新增 `test_style_narrative_engine_isolation.py` 3 条。

### 真实验证（Round45 E2E）

- 副本库（真实库只读）跑《云边有个小卖部》：pipeline 290.3s（87 active 卡 / 13 场景 / 8 声纹卡 / 6 人物档案）；生成 2 章（ch1 2890 字/51 段/对白 0.388，仅段数未达标；ch2 3385 字/71 段/0.399，gate 通过；均 0 重写）。
- 档案真实重建后六字段非空（刘十三 10 条行为倾向 / 6 条底线 / 6 人关系网 / 8 条经历），渲染 1443 字；两章 prompt 均含声纹块与人物档案块；旧叙事档案块（文笔量化审计/篇幅优先/已采纳的新写作维度）消失。
- 生成用量：59 次调用 / 186,806 tokens（项目维度）；`pipeline.usage=null`（未按项目计量）。
- 定向 11 文件 **192 passed**；全量门禁 **tests=7063 failures=0 errors=0 skipped=0，1598.153s（26m38s）**（`gate/full-gate.xml`，SHA-256 `1CFC0D8C4B18FCF9207521FEFAAF20CE792D0A62B1B05BA840486CFA06E22721`）；代码提交 `1f6aba9`，CI `52638027288` **success**；文档提交/最终 CI 见交付说明。

## 补 L2 人物写作档案：新引擎自动生成与注入（2026-12-30，未发版）

### 新增

- **新表 `StyleCharacterProfile`**（`backend/app/models.py`）：书级人物写作档案（身份/说话方式/行为倾向/性格底线/关系网/关键经历），跨项目复用；**不写旧 `style_narrative`**，避免项目被判定成旧路径。
- **生成与渲染**（`backend/app/style/character_profile_store.py` 新）：`build_character_profiles_for_novel`（幂等、章文本有界 ≤300 章、角色名单取声纹卡、复用 `_extract_character_profiles`、每角色一次调用、最多 6 个）；`render_character_profiles_block`（只注同名项目人物，≤2400 字）。
- **接线**：`corpus_pipeline` 新增 `run_character_profiles` 第 9 步（失败不阻断）；`engine._character_profile_block`（新引擎版，与旧 `prompts._character_profile_block` 互斥）；`GET /style-engine/status` 加 `character_profiles`；前端状态卡显示「人物档案 N 份」。
- 测试：`test_character_profile_store.py`（4）+ `test_corpus_pipeline.py`（+2）+ `test_style_engine_api.py`（+1）。

### 测试与门禁

- 定向 11 文件 **191 passed**（14.591s）；前端 `vue-tsc --noEmit` 与 `vite build` 通过（`dist` 已清理）。
- 全量门禁 **tests=7057 failures=0 errors=0 skipped=0，1682.842s（28m03s）**（`gate/full-gate.xml`，SHA-256 `E7E2A2D949F260F9A1830F8611BAB4CACC4EB720E6495A0695E0B3541CFB3AAD`）；代码提交 `4566d92`，CI `52622492645` **success**；文档提交/最终 CI 见交付说明。

## 补 L2 人物/声纹：参考书分析自动建声纹卡（2026-12-30，未发版）

### 新增

- **声纹卡接入 corpus_pipeline**（`backend/app/style/corpus_pipeline.py`）：新增 `run_voice_cards: bool = True`，第 8 步调用 `build_voice_cards_for_novel(db, novel_id, force=force, provider=provider)`，`_save_state(voice_cards=...)`；异常只写 `voice_cards.error`，不阻断主产物。幂等由 `build_voice_cards_for_novel` 自身保证。
- **状态透出**（`backend/app/routers/projects.py`）：`GET /api/projects/{id}/style-engine/status` 每本书新增 `voice_cards`（active `StyleVoiceCard` 数）。
- **前端**：`StyleEngineBook.voice_cards`；参考书分析状态卡显示「声纹卡 K 张」。
- 说明：声纹卡基础设施（抽取/映射/渲染/注入）此前已存在且不依赖旧 `style_narrative`，本轮只补“自动生成”这一环。

### 测试与门禁

- `test_corpus_pipeline.py` +2（自动建卡、失败不阻断）；`test_style_engine_api.py` +1（状态透出声纹卡）。
- 定向 8 文件 **127 passed**；前端 `vue-tsc --noEmit` 与 `vite build` 通过（`dist` 已清理）。
- 全量门禁 **tests=7049 failures=0 errors=0 skipped=0，1718.106s（28m38s）**（`gate/full-gate.xml`，SHA-256 `FFE2A1669595BE8AFF3D543E8388A2DFE8D05A8449019825DCCC39B3144FB1C9`）；代码提交 `b8a3ce9`，CI `52613649061` **success**；文档提交/最终 CI 见交付说明。

## 前端工作台切新引擎（去掉默认档位）+ 项目级分析 API（2026-12-30，未发版）

### 新增与变更

- **项目级参考书分析 API**（`backend/app/routers/projects.py`）：
  - `GET /api/projects/{id}/style-engine/status`：每本参考书 `status/error/chapters/cards/cards_active/scene_types/usage/finished_at` + `engine_ready`；
  - `POST /api/projects/{id}/style-engine/run`：入队 `corpus_pipeline`，支持单本 / `force`；书不在项目参考语料、项目无参考书均返回 400。
- **前端工作台**（`frontend/src/views/ProjectWorkspace.vue`）：主按钮改为「保存并开始分析参考书」，新增参考书分析状态卡；旧「提炼档位」收进「旧版文风提炼（高级）」`<details>` 折叠，保留旧按钮供回滚。
- 客户端与类型：`StyleEngineBook` / `StyleEngineStatus` / `StyleEngineRunResponse`，`styleEngineStatus` / `runStyleEngine`。
- **能力差距清单**：`docs/evidence/round42-style-engine-ui-20261230/capability_gap.md`（旧引擎 6 项独有能力与建议迁移顺序）。

### 测试与门禁

- 新增 `backend/tests/test_style_engine_api.py`（8 条）；定向 7 文件 **137 passed**（9.876s）。
- 前端 `vue-tsc --noEmit` 通过、vitest **71 文件 / 628 条全过**、`vite build` 通过（`dist` 已清理）。
- 全量门禁 **tests=7046 failures=0 errors=0 skipped=0，1441.276s（24m01s）**（`gate/full-gate.xml`，SHA-256 `99235A18AC2BA2E4B329D52BD3F433FD4B2A85E95A7AB93D83BC562F5EB1E440`）；代码提交 `37ceb46`，CI `52604638223` **success**；文档提交/最终 CI 见交付说明。

## Phase 2 第一步：向导默认改用新引擎分析（2026-12-30，未发版）

### 变更

- **向导默认不跑旧叙事蒸馏**（`backend/app/wizard_flow.py`）：`_q_distill` 新增始终出现的推荐项「使用参考书分析结果」（`DISTILL_REUSE`），`card.default` 改为它；`why` 文案说明「参考书入库已自动分析，旧档位是高级选项」。旧档位 full/balanced/fast 保留，显式选才跑旧 `narrative`。
- **提交后说明新引擎状态**（`backend/app/routers/assistant_wizard.py`）：新增 `_engine_ready_note`；`corpus_engine_ready` 为真提示「已就绪可直接写」，pipeline `queued/running/cleaned/not_started` 提示「还没跑完」，失败提示「去工作台重试」，无参考书返回空串。
- 前端无需改动：向导卡片选项与默认值由后端 `_q_distill` 驱动。

### 测试与门禁

- 新增 `backend/tests/test_wizard_engine_note.py`（4 条）；定向 15 文件 **242 passed**（8.377s）。
- 全量门禁 **tests=7037 failures=0 errors=0 skipped=0，906.703s（15m07s）**（R38 7032，+5；`gate/full-gate.xml`，SHA-256 `D4B7F1ACF481DBA8F5B5B51B211C5204FE61ADE2ED6F92EDCF6EA1095D456C0F`）；代码提交 `b3b12f0`，CI `52595082924` **success**；文档提交/最终 CI 见交付说明。

## 旧项目盲评：降级后「烧心」两章全胜，原稿全败（2026-12-30，未发版）

### 证据

- 项目 6《本群禁止飞升》第13章、第20章（历史 gate 失败且触发过 2 轮重写）做匿名 A/B/C 盲评：历史原稿 / 旧行为（门禁与 AI 腔触发整章重写）/ 新默认（只记录、不整章重写）。
- 用户判断：**「烧心」两章都选新默认**；「自然」第13章选旧行为、第20章两份都不自然；**历史原稿两章都没被选**。
- 限定：第13章旧行为因原文 5026 字 > 4800 上限触发 `rewrite_skip_oversize`，两臂都未真重写；第20章是真对比（旧行为重写 1 轮，段数 213→111、句长 14.5→18.0、CV 0.581→0.882、短句 0.092→0.204，被评不自然）。
- 解读：「自然」与「烧心」不是同一件事——13 章旧行为句长更长、短句更少显自然，新默认字数更多、短句更多显更烧心；旧路径提示层本身仍有 AI 味（第20章「都不自然」）。
- 决定：保持 `rewrite_on_style_gate=False` / `rewrite_on_ai_flavor=False` 不回滚；要提升自然度应针对句长/短句；根治旧项目 AI 味靠切新引擎（Phase 2）。
- 证据目录：`docs/evidence/round39-old-project-blind-20261230/`（`blind_review.md`、`arms_metrics.json`、`blind_results.json`、`r39_report.md`）；真实库只读复制、未改。

## 门禁与 AI 腔降级：默认只告警，不整章重写（2026-12-30，未发版）

### 变更

- **新增开关**（`backend/app/config.py`）：`rewrite_on_style_gate=False`、`rewrite_on_ai_flavor=False`。门禁失败与 AI 腔/规则库命中默认只记录，不再触发整章重写；需要恢复旧行为时设为 True。
- **触发面收窄**（`backend/app/generation/engine.py`）：`_should_rewrite(..., include_ai_flavor=...)` 拆分 AI 腔与反向禁忌；续写 `_rewrite_rounds` 与重生成 `regenerate_segment_stream` 的入口/复检都只在开关开启时把 gate 失败/规则库命中计入重写理由。结构项继续由确定性后处理兜底（`ensure_min_paragraphs` / `merge_ultra_short_dialogue` / `_dialogue_floor_rewrite_once`）；`deslop_mode` 定向改句保持默认 `rewrite`。
- **告警与重写解耦**（`641640e`）：重生成路径的“最终告警”独立检测，`rewrite_info` 仍 `alert=True`，但 `rewritten_chars=None`、`rounds=[]`，并新增 `rewrite_disabled` 标记；避免关掉重写后前端只看到“一切正常”。

### 证据与测试

- 只读真实库：项目 6（64 章，旧 path）60 章有 35 章 gate 失败、24 章重写，违规项为旧 13 项文风指纹。
- A/B（2 故事 × 2 章 × 2 模式，8 章）：两臂 gate 4/4、`implicit_ai_detection` 全 0.0；legacy 臂唯一触发重写的一章 `reasons_in=['自然段数 55 低于下方 57.75']`，重写后句长 27.70→23.91、段数 55→66。
- 定向 21 文件 **354 passed**（25.192s）；全量门禁 **tests=7032 failures=0 errors=0 skipped=0，1197.647s（19m58s）**（`gate/full-gate.xml`，SHA-256 `9A0E217FD254FE7FD740F1B6B84CB6A06E3D85E74CEE1AD009D08939939810E8`）；代码提交 `2a0418f` + `641640e`，CI `52578197865` **success**；文档提交/最终 CI 见交付说明。

## 极短纯对白硬门禁：提示、确定性并段与最终段数兜底（2026-12-30，未发版）

### 修复

- **硬门禁进提示**（`backend/app/style/guardrails.py`）：guardrail 的「本章硬门禁」行补「极短纯对白段（整段只有 ≤4 字引语）占比 ≤ X%，不得连续 N 段、六段内不得出现 3 次」；数值取运行时 `gate_limits`，`authorial_waiver` 时不写。
- **确定性并段**（`backend/app/generation/engine.py`）：`_merge_generated_dialogue` 不再因 `policy` 存在就整体跳过；硬超限（`force_ratio`/`require_zero`）时并段，但强制 `allow_dialogue_merge=False`，不把两段纯对白拼成一段。
- **拆段后再并**：`split_dialogue_turns` 可能把多人挤一段拆成新的极短段，落库前再并一次，并把两轮结果写进 `quality.merge_final`。
- **最终段数幂等兜底**：`ensure_min_paragraphs` 之后仍有模型改写会并段删段（R37 实测 46→45），在 `plot_fulfillment.finish` 前幂等再补；已达标 `already_met`，零额外调用。

### 验证

- 新增 `backend/tests/test_ultra_dialogue_merge.py`（4 条）+ `test_style_guardrails.py`（2 条）；定向 21 文件 **399 passed**（31.591s）。
- 离线模拟 2 失败章：7.8%→4.08%、11.9%→3.7%，gate ✓，`prev_dlg/next_dlg=0`。
- 端到端复跑：大奉×修仙 guard 2/2（merged=3）、剑来×修仙 guard 2/2、回归格 2/2（ch1 44→46 补段）。
- 全量门禁 **tests=7031 failures=0 errors=0 skipped=0，1567.214s（26m07s）**（R36 7025，+6；`gate/full-gate.xml`，SHA-256 `85BF819EAE5CDCCA6E4432ADFBD9AF77BF346174ECDE0E8A9317C3F537497162`）；代码提交 `079a6d5`，CI `52563559071` **success**；文档提交/最终 CI 见交付说明。

## 最终提交 2 次重复 A/B + 段数取整/审校可观测性/事实前置（2026-12-29，未发版）

### 新增与修复

- **R35 完整 A/B（`4a9b4dc`）**：冻结 R33 快照，2 书×2 故事×2 章×2 臂×2 重复=32 章；32/32 落库、0 连续性/审校阻断；gate 27/32（plain 14/16、guard 13/16）；5 个失败全含段数 57/45，2 章同时极短纯对白 10.5%/8.9%。决定不进入 Phase 2。
- **段数修复（`d5f70f2`）**：`ensure_min_paragraphs` 向上取整；R35 保存正文模拟 3/5 失败章过 gate，剩余 2 章极短纯对白。
- **审校可观测性**：`ComparisonIncomplete` 增加安全错误分类、尝试次数、retryable，`to_dict` 透出；不存原始报错/正文，不额外重试。
- **事实/时间前置**：新增 `continuity_brief.written_continuity_brief`，注入章纲起草与全书/状态先行大纲。
- **调用画像与幂等**：大奉 guard 2 章 69 次/203,490 tokens（生成主链 65 次/196,374）；`chapter_state.attach` 同版本幂等。长度硬闸暂不启用（R35 8/32 >3600，且与 2026-12-04 口径冲突）。

### 测试与门禁

- 定向 20 文件 **445 passed**（38.848s）；全量门禁 **tests=7025 failures=0 errors=0 skipped=0，1466.203s（24m26s）**（R34 7014，+11；`gate/full-gate.xml`，SHA-256 `E13EDF2D7B9B272930DCDAB524AC63522E89B8690C4A33D976B4AD97FD369EA3`）；代码提交 `d5f70f2`，CI `52547335478` **success**；文档提交/最终 CI 见交付说明。

## 冻结快照 A/B、硬门禁复测与连续性误报诊断（2026-12-29，未发版）

### 修复与诊断

- **连续性失败留痕**（`ba30d9b`）：`ContinuityBlocked` 保留 `candidate_text`/`diagnostics`（不进 422 `to_dict`）；时间冲突证据改为钟点所在句并附 `prev_evidence`/`prev_paragraph`；plot 冲突附双方原文/段号/offset。
- **时间误报修复**：`continuity_guard._in_clause_plan` 识别假设/估算/约定/聊天约时间，扩展引号内未来计划词；R1 剑来 guard 失败候选（`07:00→06:30` 等 3 条 high）复检 high=0。
- **跨章日期推进提示**：`plot_fulfillment.COMPARE/DEFEND` 明确前章“今天”与本章次日“今天都过了”可同时成立；r3 大奉 guard 同格复跑通过。
- **冻结快照 A/B**（`docs/evidence/round34-frozen-ab-hardgate-20261229/`）：R33 快照重建后逐条一致；r1/r2 各 16 章、r3 4 章。guard 17/17 落库章节过 gate；plain 15 个落库章节 10/15 过 gate（3 次段数 57/45/45、2 次极短纯对白、1 次对白占比 14.1%）。
- **当前代码 guard 组合** 8/8 落库、8/8 过 gate；r2 plain 8/8 落库、6/8 过 gate；非单次随机 A/B，仍不切默认。R34 36 章共 4,133,447 tokens / 1,177 次调用；生成 ~115k tokens/章，远高于蒸馏；`cost_cny` 全为 0.0（本次未计价，不能当免费）。

### 测试与门禁

- 定向 16 文件 **270 passed**（18.193s）；全量门禁 **tests=7014 failures=0 errors=0 skipped=0，1493.946s（24m54s）**（R33 7010，+4；`gate/full-gate.xml`，SHA-256 `326AE67BF029B50DF5AC2651EAF2BD6693D80BCA8F0BD3CB8ADB5A5675E6B94C`）；代码提交 `ba30d9b`，CI `52530406176` **success**；文档提交/最终 CI 见交付说明。

## 检索维度配额 + 2 书 × 2 故事 × 2 章/臂 A/B（2026-12-29，未发版）

### 新增与变更

- **规则卡检索维度配额**（`backend/app/style/rule_cards.py`）：`_MIN_DIM_QUOTA` 对白风格 2、人物描写 1、节奏控制 1；BM25 后从末尾替换超配额非 manual 卡；+1 测试。
- **guardrail 明示硬门禁**（`backend/app/style/guardrails.py`）：`render_guardrails_block` 追加“自然段至少 ceil(段数.min) 段；对白字占比 ≥ X%”（57.75→58 段、21.88%→≥21.9%）；生成/重生成都在 gate limits 之后调用。此修复在 A/B 之后加入，未参与本轮 A/B。
- **A/B**（`docs/evidence/round33-ab-2books-2stories-20261229/`）：大奉、剑来各 300 章重新跑新引擎（大奉 264.7s/67 次/326,792 tokens/70 卡 28 active；剑来 306.25s/70 次/352,031 tokens/70 卡 21 active；0 残句）；2 书×2 故事×2 章×2 臂。plain：8/8 落库、7/8 style_gate pass、0 high 连续性、对白 28.4–41.9%；guard：6/8 落库（2 个 ch2 high 连续性）、保存中 4/6 pass、对白 28.4–42.7%。每格 n=1、引擎产物跨次随机大，不能判定 guardrail 因果。
- **gate 边界**：段数 57/45 都恰差 0.75 段，prompt 原无段数下限；时间 `04:20→01:01`、plot 冲突证据截断，需保存失败候选正文复核。

### 测试与门禁

- 定向 15 文件 **197 passed**（15.220s）；全量门禁 **tests=7010 failures=0 errors=0 skipped=0，1365.103s（22m45s）**（`gate/full-gate.xml`，SHA-256 `21FAC91C8AB38410356D4959D1964FAA2BD214777122621DD8BD27DAF8505F29`）；代码提交 `4c0b269`，CI `52516173551` **success**；文档提交/最终 CI 见交付说明。

## 修复后引擎重跑 + Phase 1 guardrails A/B（2026-12-29，未发版）

### 新增与修复

- **确定性 guardrails**（`backend/app/style/guardrails.py` 新）：从参考书确定性计算笑点/叙述承载/纯对白/短句/感叹/问号/省略/情绪基线；仅无旧 `style_narrative` 的新引擎项目注入【参考书补充基线（只作校准，不是硬配额）】；不复制旧硬配额合同。`build_system_prompt` 加 `guardrails_block`，生成/重生成两处接线；+3 测试。
- **重跑验证**（`docs/evidence/round32-engine-guardrail-ab-20261229/`）：300 章、280.72s/70 次调用/367,575 tokens；68 卡（37 active）/17 场景/45 归纳规则（20 passed）；active 12 维；卡文案无残句；旧档 WARN 0 次；两章落库、无 high 连续性冲突。
- **A/B（同批卡片，每臂 n=1）**：无 guardrail ch1 对白 11.6%、style_gate false；ch2 对白 32.2%、false（段数 57<57.75）。有 guardrail ch1 对白 21.6%、false（差 0.28pp）；ch2 对白 49.7%、true、0 冲突。方向看似改善但随机性大，质量对齐未达成；两臂 top-8 仅 1 张对白卡，下一步加检索维度配额。
- **有界读取修复**（`ee0c23c`）：重生成路径的 `guardrails`/`_archive_rhythm` 无界 `novel_chunks` 文本读取改为按章号索引抽样（≤300/≤120 章），SQL 守卫测试恢复；`b599aab` 的 CI 因此曾失败 1 条。

### 测试与门禁

- 定向 15 文件 **196 passed**（15.143s）；全量门禁 **tests=7009 failures=0 errors=0 skipped=0，1447.777s（24m08s）**（R31 7006，+3；`gate/full-gate.xml`，SHA-256 `7F7AEBB85496A21A619011267E508F6434617604B9290FE6103FF9388FF0FF83`）；代码提交 `b599aab` + `ee0c23c`，修复提交 CI `52505331578` **success**；文档提交/最终 CI 见交付说明。

## 蒸馏引擎 pilot 问题 follow-up（2026-12-29，未发版）

### 修复

- **规则卡示例占位**（`backend/app/style/rule_induction.py`）：`_clean_rule` 不再把引号示例删空；仅标点引号保留，含文字/专名引号替换为 `“……”`，避免 `用或独立成行`、`不要停在式总结句上`、`用式比喻` 等残句。`backend/tests/test_rule_cards.py` 增加断言。
- **旧档 WARN 降噪**（`generation/engine.py`、`style/narrative.py`）：`project_narrative` / `project_narrative_safe` 加 `quiet`；新引擎项目无旧 `style_narrative` 时不再刷“生成路径拒绝同步提炼”。

### 测试与门禁

- 定向 5 文件 **32 passed**（5.504s）；全量门禁 **tests=7006 failures=0 errors=0 skipped=0，1349.110s（22m29s）**（`gate/full-gate.xml`，SHA-256 `FA4F966C1F05A5D2B1E5BBB27F74E8651A7BD9487DFC8C86326E48E28C214BC0`）；代码提交 `d9d7b10`，CI run `52490958441` **success**（backend + frontend）；文档提交/最终 CI 见交付说明。本轮未重跑真实引擎。

## 蒸馏引擎 Phase 0 与 300 章真实 pilot（2026-12-29，未发版）

### 修复与变更

- **手动重跑卡死**（`backend/app/style/corpus_pipeline.py`）：`/novels/{id}/process` 先把状态写 `queued`，后台曾把 `queued` 当忙碌返回 skipped；现仅 `running` 判忙，`queued` 继续执行。
- **引擎用量/耗时计量**（`backend/app/ingestion/queue.py`）：生产入口 `process_in_background` 包 `usage_scope(source=corpus_pipeline:<nid>)`；跑完从 `llm_usage_events` 汇总 calls/prompt/completion/total/cost/模型/角色与 `last_run_elapsed_sec` 写回 `pipeline_json`。本轮 pilot：72 次调用、345,345 prompt + 28,741 completion、300.81s。
- **生成预检接入新引擎**（`generation/engine.py`、`corpus_pipeline.corpus_engine_ready`）：pipeline done/skipped + active 书级规则卡即可放行；旧 narrative / lens 仍兼容。新增 3 测试。
- **300 章 pilot**（`docs/evidence/round30-corpus-engine-pilot-20261229/`）：71 张规则卡（44 active）、16 场景类型、45 条归纳规则（20 passed）；无旧 narrative/lens 生成两章通过：ch1 3,723 字/对白 27.7%/句长 24.8/0 重写；ch2 2,684 字/对白 44.6%/句长 21.9/1 重写（改善）；system 3,843–3,876 字符（旧 R28 10,337）。旧 R28 对照：316.66s/30 章/594 规则。
- **发现问题**：部分 active 卡文案清洗成病句（`场景切换用或独立成行`、`不要停在式总结句上`）；active 仅覆盖 11 维；场景类型嵌套过细；旧 `_style_narrative` WARN 噪声；另一项目 ch2 两次 `plot_continuity` 阻断；`cost_cny=0` 因未配置单价。

### 测试与门禁

- 定向 12 文件 **198 passed**（13.221s）；全量门禁 **tests=7006 failures=0 errors=0 skipped=0，1355.458s（22m35s）**（R29 7003，+3；`gate/full-gate.xml`，SHA-256 `D85035F54C9B62C7C6024EB24102806F43333FDB27F8445E747A84754FCFECFB`）；代码提交 `2094da5`，CI run `52484052946` **success**（backend + frontend）；文档提交/最终 CI 见交付说明。

## 镜头档案实验（narrative_lens，非蒸馏引擎）E2E 与预检接线（2026-12-29，未发版）

### 新增与修复

- **新管线接入生成预检**（`backend/app/style/lens_jobs.py`、`generation/engine.py`）：新增 `lens_profile_ready(project)`——镜头档案指纹匹配且模式卡/active 镜头非空即可；`_require_distill_ready()` 先复用旧 `style_narrative`，未命中时接受新全本档案，不再强迫先跑旧 narrative。+2 测试（单独新档案通过；空/来源不匹配仍拒）。
- **新全本 E2E**（`docs/evidence/round29-fullbook-lens-e2e-20261229/`）：`kind="narrative_lens"` full 档扫描参考书 300 章（1,596,968 字），**130.91s / 23 次调用 / 87,184 tokens**，20 张模式卡 + 5 候选镜头（0 active / 5 rejected），无旧 `style_narrative`。ch1 3,538 字 / 对白 36.5% / 句长 22.7 / 0 重写；ch2 2,700 字 / 对白 42.8% / 句长 23.7 / 2 轮（参考书派生：极短对白 4.4%、段数 57.75），最终 `style_gate` passed、无 continuity 冲突。
- **时间门：引号内未来约定**（`continuity_guard.py`）：首次 ch2 的“两点，我准时到”（引号内未来约定）被当成当前 02:00，误报 14:00→02:00；新增 `_in_quoted_future_plan()`（准时/待会/明天/“我到/你来/两点见”等）按参考时间排除，`三点到了` 当前陈述仍参与；+1 测试，`test_continuity_guard.py` 39 passed。
- **新发现（下一轮）**：`render_lens_block` 在 active 镜头=0 时仍写“至少用下面 2 个镜头自检”但无镜头条目；5/5 候选镜头被门禁拒；旧 `_style_narrative` 仍打缺旧档 WARN（不阻断）；ch2 极短对白 rewrite 轮与最终 hard 口径不一致。

### 测试与门禁

- 定向 11 文件 **192 passed**（11.823s）；全量门禁 **tests=7003 failures=0 errors=0 skipped=0，1361.189s（22m41s）**（R28 7000，+3；`gate/full-gate.xml`，SHA-256 `DB16FE4D1CBBBDAE09C54290D01386D36251011CD0E58C59ACC518CE2CA9BDC7`）。代码提交 `d515ddc`、`abba51d`，CI run `52472542550` **success**（backend + frontend）；文档提交/最终 CI 见交付说明。

## 真实叙事蒸馏 E2E、ch2 阈值来源与连续性时间门（旧 narrative；2026-12-29，未发版；已由 Round 29 取代）

### 修复与变更

- **连续性门时间判定**（`backend/app/generation/continuity_guard.py`）：章内时钟单调性此前完全没用 `day`，且不认“第二天/次日/翌日”，把“下午两点→第二天凌晨一点四十五”误报为“章内时间倒退（14:00→01:45）”。新增 `_DAY_MARK_RE` 与 `_day_sequence_by_paragraph()`（过滤空段、段落 1-based；相对天 +1、绝对 `第X天` 取 X）；跨天跳过倒退判定，同日（含“当天凌晨”）仍报，保留日期钟点/flashback 豁免。新增 4 测试，`backend/tests/test_continuity_guard.py` 38 passed。
- **R27 阈值来源更正**：`chapters=560` 是参考书 40 个连续 14 章滑窗的样本行数（有重叠），不是“回退全局 560 章档案”。107 个 3000 字切块复现 `fallback_used=false`、`chapter_p25=0.174`、`段数=68.0`（4000 基准；目标 3000 折算 51.0）；300 整章为 0.2188/57.75。真实问题是切块口径偏严，不是全局回退；已更正 R27 QA/报告及 README。
- **真实叙事蒸馏 E2E**（`docs/evidence/round28-reference-e2e-distill-20261229/`）：balanced 档（全维度、30 章）、无 monkeypatch，run 1 success，316.66s，594 规则，拒绝 80；full 档未跑（5.1M 字估算 281min）。ch2 成功落库：对白 40.4%、段数 72，高于参考书硬下限 21.88%/57.75，**未被全局阈值改写**；唯一重写理由是幽默密度门（参考书 0.37/千字 的 50%），重写后仍 0.0（`no_gain`），且理由仍硬编码“不要靠堆对白”。
- **完整叙事的提示副作用（下一轮修）**：激活【语感硬指标】后，`prose_contract.extract_targets` 从第一块取对白 17.7%（6 块中位 21.2%），合同“对白 14–22%”与硬下限 21.88% 仅剩 0.12pp 交集；`compact=True` 隐藏 profile 的“句长 19.7 / 对白 24%”，只留 30.6/30.4 锚，ch1 从 R27 的 22.7/41.6% 变为 27.3/31.6%（非受控对照）。反向禁忌声称“参考作者从不使用”，但前 300 章“随即”5 次、“然而”62 次，ch1 因此被重写。

### 测试与门禁

- 连续性文件 38 passed；定向 8 文件 **152 passed**（9.903s）；全量门禁 **tests=7000 failures=0 errors=0 skipped=0，1364.877s（22m44s）**（R27 6996，+4；`gate/full-gate.xml`，SHA-256 `DEF4B0FC0E7CF143297511B0A2AE0090D88A304C4C6843B72E6329D118B6AD46`）。代码提交 `c9e884a`，CI run `52463975070` **success**（backend + frontend）；文档提交/最终 CI 见交付说明。

## 参考书片段蒸馏与端到端验证（2026-12-29，未发版）

### 新增与变更

- **蒸馏档案附带参考片段**（`backend/app/style/pipeline.py`）：`build_reference_profile` 新增 `style_excerpts`（清洗后语料确定性取开场 + 对白/叙述短片段，≤4 段×700 字）；`_profile_block` 渲染【参考书片段（只体会语感，不照抄人物/地名/情节）】；旧 profile 无该键时兼容，不 bump schema（旧项目需重蒸才有片段）。
- **参考书优先时降级题材基调/方法块**（`backend/app/generation/prompts.py`）：有 `style_profile` 时不再注入 `tone_block` / `method_pack_block`（如“笑点主要长在叙述里，不靠堆对白”）；无参考书时行为逐字不变。
- **端到端验证**（`docs/evidence/round27-reference-e2e-20261229/`）：隔离项目 + 参考书《大奉打更人》前 300 真实章 + 产品默认 `generate_next_segment`。107 个 3000 字切块时阈值是参考书派生的 `chapter_p25=0.174 / 段数 68.0`（`fallback_used=false`；`chapters=560` 是 14 章滑窗样本行数，不是全局回退），ch2 因对白 0.154<0.174 被重写；换 300 整章后放宽到 `0.2188 / 57.75`；加片段 + 降级 tone/method 后 ch1：句长 30.8→22.7（参考 19.7）、对白 27.8%→41.6%、感叹 0→0.3/千字、无重写。仍非精确复刻；本次旁路叙事蒸馏（`style_narrative` 空），真实项目需先 POST /distill。
- 新增 3 个测试（片段确定性/渲染/降级 tone/method）；`tests/test_reference_first_prompt.py` 共 7 个。剩余：完整叙事蒸馏、更多默认 craft 块审计、连续性门时间判定、`style_excerpts` 脱敏/开关。

### 测试与门禁

- 定向 10 文件 **135 passed**（12.072s，含新测试）；全量门禁 **tests=6996 failures=0 errors=0 skipped=0，1364.176s（22m44s）**（R26 6993，+3）；代码提交 `f5870fe`，CI run `52456385121` **success**（backend + frontend）。文档提交/最终 CI 见交付说明。

## 参考书优先提示层级（2026-12-29，未发版）

### 新增与变更

- **R24 参考书 A/B**（`docs/evidence/round24-reference-style-ab-20261229/`）：同模型/同故事，仅换参考书《大奉打更人》vs《剑来》。输出句长 20.1 vs 29.7、语气词/千字 4.2 vs 1.6，跟着参考书档案走；旧固定约束优先时《剑来》句长 29.7→19.0、感叹 0.8→0，证明固定规则会压平参考书特征。
- **R25 三篇参考书优先成品**（`docs/evidence/round25-reference-stories-20261229/`）：系统流→大奉、都市恋爱→青梅、修仙重生→凡人，各 6 章、合计约 6.02 万字；分别向参考书句长/对白/语气词/感叹号密度靠拢。书正文只在本地统计/短片段提示，未复制入库/上传。
- **R26 代码落地**（`backend/app/generation/prompts.py`、`engine.py`）：有 `style_profile` 时系统提示改用【参考书优先（文风裁决）】——参考书档案/叙事档案/风格/片段为主；通用“去 AI 腔 / 短应答≤4 字≤1/3 / 无意义语气词不成段 / 少感叹号 / 少四字格 / 禁段尾升华 / 禁情绪直陈”等降为参考书没有相应习惯时的兜底，冲突时以参考书为准；`build_user_prompt` 的对白工艺块同样分流，不再用固定短应答/语气词限制压参考书。无参考书时原提示词逐字保留。生成/重生成两处调用传入 `style_profile`。
- 新增 `tests/test_reference_first_prompt.py` 4 测试（有档案/无档案的 system 与 user 提示分流）。风格门禁/节奏改写/定向返修已有部分按档案分位推导；剩余对话类全局阈值仍待继续收口。

### 测试与门禁

- 定向 7 文件 **114 passed**（10.140s，含新测试）；全量门禁 **tests=6993 failures=0 errors=0 skipped=0，1371.267s（22m51s）**（R22a 6989，+4）；代码提交 `d9c0f49`，CI run `52405870696` **success**（backend + frontend）。无参考书项目提示词逐字不变；本轮未改模型/数据库/前端。

## AI 评审校准 v2：单稿锚定与分维短上下文（2026-12-29，未发版）

### 新增与变更

- **单稿锚定评分校准**（`docs/evidence/round22-ai-review-calibration-20261229/ai_review_calibration_report.md`）：每次只看一稿，按 12 维 1–5 锚点评分 + 逐字引文校验；便宜档 4 模型 × 3 故事 × 2 版本 × 2 重复 = 48 次全部完成。DeepSeek V4.1 Flash Eco（OpenDesign 中国站 0.27×）、DeepSeek V4.1 Flash 1214（0.42×）、HY4 Flash（1×）、Zhipu GLM-4-Flash。Eco/1214/HY4 引文有效率 93.8%/91.0%/96.5%，重测完全一致 95.8%/98.6%/86.1%，±1 内 100%；Zhipu 引文 76.4%、均值 4.46/5、70 个 5 分/0 个 1–2 分，仅作弱参照。
  - 结果：**没有一致结论**——ferry Eco/1214 偏 R17、HY4/Zhipu 不稳定；darkroom 3/4 偏 R18 但 DeepSeek 仅 +0.04（基本持平）、Zhipu +0.36 且膨胀；belltower Eco/1214 tie、HY4 偏 R17、Zhipu 偏 R18；286 个故事×维度比较 225 个 tie（78.7%），R17 更高 37、R18 更高 24。单稿消除了成对位置偏差，但没有证明 R18 文学更好/更差；仍需 1 名真人锚点。
- **分维短上下文成对对照**（ferry，2 维 × 4 模型 × 双向 = 16 次）：**8/8 模型×维度对全部翻转**；6 对总选第一位置、2 对（Zhipu）总选第二位置。缩短上下文/拆维度没有消除位置偏差；成对 AI 盲评暂不再投入。
- **OpenDesign 中国站接入**：用户新 `sk-amr-…` 密钥为中国站密钥，正确端点 `https://api.opendesign.cn/v1`（国际站 `amr-link.open-design.ai/v1` 返回 401）；已把 `OPENDESIGN_API_KEY` 与 `OPENDESIGN_BASE_URL` 写入 Windows User 环境变量（不回显、不入库、不提交）。`thinking: {"type":"disabled"}` 可关闭 DeepSeek/HY4 reasoning。
- **OpenDesign Go 额度检索**（`opendesign_go_quota_research.md`）：Go 官方月最高 $220 / 7 天 $55 / 5 小时 $18；最耐用 DeepSeek V4.1 Flash Eco 0.27×（7 天预估 266,933 请求、月 $220）> Flash 1214 0.42×（173,333/$140）> Flash 0.5×（145,600/$120）；HY4 1×（3,920/$60）约耗 Eco 3.7 倍额度；Kimi K3.1 Pro/K3.2 已停用（本次烧额度主因）。
- **人工作为锚点包**：`human_anchor/anchor_packet.md`（《雨夜渡口》甲/乙 + 6 题，约 20 分钟，映射隐藏）；尚未作答/解码。

### 测试与门禁

- 本轮无 tracked 代码改动；仅 ignored `docs/evidence/` 脚本/结果 + README/CHANGELOG 文档。未修改测试、未新增默认链路 B 臂、未重跑本地全量门禁；文档提交 CI 见交付说明。LLM 调用使用临时 DB + metering no-op；真实库未改动。

## B 站视频观点对照与 AI 多模型双向盲评（2026-12-29，未发版）

### 新增与变更

- **B 站视频 BV1EVSpziE67 为什么 AI 写不好小说 × 项目现状**（`docs/evidence/round21-ai-blind-review-20261229/bilibili_video_vs_current_status.md`）：完整读取 485 段转写（无官方字幕）+ 高赞评论，逐条对照 R13–R20 的门禁/生成机制。结论：去 AI 味表层规则、事实/物件/终章一致性有工程改善；核心的均摊匠气/无作者重点、饺子醋/作者偏爱/活人感、为何感/展示体、留白/OOC 与具体意外仍未解决或未度量。R18 作者性门 14/18 是合成门，文学层恒为 `null/not_automated`；不能把 11/18 当文学质量。README 同步把去 AI 味规则数 39 修正为代码实测 40。
- **AI 多模型匿名双向盲评**（`docs/evidence/round21-ai-blind-review-20261229/ai_blind_review_report.md`、`ai_blind_review_results.json`）：用 R20 的 R18 B vs R17 B 匿名包，DeepSeek v4.1-flash（同族，self-preference 风险）、OpenRouter free NVIDIA Nemotron 3.5 Super VL、Zhipu GLM-4-Flash × 3 故事 × 2 顺序（稿一/稿二互换）= 18 次 strict JSON 评审；引文逐字校验，多给引文与内容无效分开；3 个畸形 raw 仅做语法恢复（保留原文）。**AI 辅助，不是真人。**
  - 结果：DeepSeek 6/6、Nemotron 4/5 选第一位置；故事级偏好 3/3、2/3 翻转；两序可比维度胜者 35/35、21/21 全部翻转；DeepSeek 6/6 至少 10 维同 winner。Zhipu 是唯一顺序较稳者（ferry 稳定 R17、darkroom 稳定 R18、belltower 不确定），但内容引文仅 55.9% 有效（71/127）、`pov_control` 5/6 缺失、17/72 条理由为示例占位、2 个响应改进建议为模板，只能算弱信号。18 次严格票数 R18 8 : R17 8 : 不确定 2 是反平衡假象（10 票来自 5 对翻转），**无 AI 共识**；长度偏差未观察到（偏好/维度选更长稿 50.0%/52.0%，p=1.0/0.685），主导是位置偏差。
  - 与 R18 自动门禁（事实 17/18 vs 13/18、终章门 2/3 vs 1/3、最终 11/18 vs 7/18）仅 darkroom 方向重合，ferry 的 Zhipu 结论反向，belltower 平局/不确定；**不能写“AI 验证 R18 更好/更差”，也不能用 AI 盲评替代真人或接阻断**。可做批评线索/前筛；下一步应双向必跑、分维短上下文、更强非同一家族模型、合规门槛 + 少量真人锚点。
- 研究/rubric：`docs/evidence/round21-craft-research-20261229/`（12 维 craft 标准与外部研究；R19/R20 美术/语义裁判结论见前）。

### 测试与门禁

- 本轮**无 tracked 代码改动**（仅新增 ignored `docs/` 证据/脚本 + README/CHANGELOG 文档）；未修改测试、未新增默认链路 B 臂、未重跑本地全量门禁；文档提交后 CI 结果见交付说明。真实库未改动，LLM 调用使用临时 DB + metering no-op。

## LLM 语义矛盾裁判原型、新 seed 留出集与人工标注/盲评材料包（2026-12-29，未发版）

### 新增与变更

- **带逐字证据核对的 LLM 语义矛盾裁判原型**（`backend/app/authoriality/semantic_judge.py`，advisory，默认验收链路未调用）：两轮生成+严格复核；current_quote/prior_quote 必须逐字回查（跨章缺/过短拒绝；同章材料/表单允许另一端在正文）；供应商/JSON/复核失败 fail-closed `uncertain`；模型声称 contradiction 无候选降 uncertain；不写库、不改正文、不自动阻断/通过。新增 `tests/test_semantic_judge.py` 4 测试。
- **新模型评估**（Zhipu `glm-4-flash-250414`；更强 `glm-4.6`/`glm-4.5-air` 余额不足 429 code 1113、MiniMax 402、SiliconFlow 无 key）：合成 41 例（作者自动标签）TP17/FP18/FN1/TN5，precision 48.6%、recall 94.4%、FPR 78.3%；困难改写 6/6（确定性规则 0/6），核心 35 例 TP11/FP18/FN1/TN12；确定性 ∪ 语义覆盖正例 18/18 但 18 FP 全来自语义裁判。**结论：高召回候选队列/人工前筛，不可自动阻断/通过。**
- **新 seed 留出集**：Round12 seed202+303 B 臂 36 章（旧合同/旧提示，未用于 R13–R19 规则设计）；seed202 18 章 AI 预标（非人工标签）：reviewed 17/invalid_json 1、contradiction 5/uncertain 13、5 条通过逐字证据候选、12 条被拒；作者复查 5/5 疑似误报；留出 36 章同章确定性规则 0 命中。**无人工标签、无真人盲评。**
- **人工/盲评材料包**：`heldout_human_annotation/`（36 章文本+空白 36 行标注表+指南；AI 预标隔离于 `ai_prelabels_do_not_show_before_first_pass/`）；`blind_review_r18b_vs_r17b/`+zip（9 文件匿名盲评包，无映射/AI 评分；映射单独保存）；`HUMAN_REVIEW_COORDINATOR.md`。真人标注/盲评尚未执行。

### 测试与门禁

- 代码提交 `e067f0a`；定向 12 文件 **226 passed / 0 failed / 0 errors / 0 skipped，15.956s**（R19 222，+4）；全量门禁 **tests=6989 failures=0 errors=0 skipped=0，1032.254s（17m12s）**（R19 6985，+4）；CI 代码 run `52355923017` **success**。文档提交/最终 CI 见交付说明。语义裁判原型为 advisory，默认验收链路未调用；未扩网格/未生成新 B 臂，真人标注/盲评待负责人安排。

## 独立域验证与旧门残余误报收窄（2026-12-29，未发版）

### 修复与变更

- **旧门残余误报收窄**（`authoriality/acceptance.py`）：
  - 时间粒度：`time` 事实区分日期与钟点；共享钟点、仅补充出发时刻（如“明天九点”→“九点面试，七点半去车站”）不再判改期；同一天钟点互斥/不同日期仍判改期。修复 R18 belltower ch3 `fact_uncertain`。
  - 烧毁物未出现：模型 `consistent`+空证据+正文完全未出现主体/核心指代 → `not_referenced`（`llm+absent_guard`）；正文出现主体仍降 `uncertain` 阻断。修复 R18 belltower ch6 `irreversible_state_uncertain`。
  - 链式转手：同章 `handed_over` 构成按序无重复/无自环 A→B→C 连续链时不再判 `object_repeat_action`；非连续/同一人分散重复仍阻断。修复 R18 darkroom ch4 暗房钥匙误判。
  - 基准驱动补强：材料矛盾加材料族约束（显影/定影/相纸/胶卷），避免跨材料同段误报；物件转手豁免支持隐式交接（推到/放到等）并要求前持有人或至少两名人物，修复“推到沈墨面前”误报且保留 R14 ferry ch5 旧表再现命中；钟点地点限定扩至东/西/南/北站/岸/线/门/区/码头。
- **测试**：新增 4 个测试（时间粒度+报告、烧毁物未出现/点名阻断、链式转手/无关重复、跨材料/隐式交接/地点限定硬负例）；前端/`prompts.py`/模型/迁移未改。**未新增 B 臂采样、未扩 3×3 或 10–12 章**。

### 独立验证（确定性，无 LLM）

- 新领域合成核心集 35 例（12 正/23 负；档案馆/医院/物业/公交/钥匙链新角色场景）：TP12 FP0 FN0 TN23，precision 1.0 / recall 1.0 / FPR 0.0。
- 困难改写集 6 例（未针对措辞调参）：0/6 命中（“我去了医院”vs“我没去医院”、“从没去过”、“原封不动+配好”、代词转手、面试钟点、同义完成声明）；合并正例召回 12/18（66.7%）、FP 0——公开规则召回缺口，非通用语义理解。
- 自然语料同章规则扫描（《诡秘之主》《foreign_demo》《房东他不想修仙-前五章》）：**8,602,423 字 / 131,338 段，0 命中**；历史证据目录 246 个结果文件仅 2 个已知真阳性，无新增误报。
- R13–R18 B 臂 108 章显性矛盾回放仍 9 命中（R18 0）；R17 事实失败 5 章回放 5/5 通过；R18 三个残余旧门误报回放 3/3 清除。
- 边界：核心/困难集为作者实现后构造、自动标注，非独立人工金标；未新增故事/模型/seed B 臂采样；R18 B 11/18 仍是 `4609b6b` 的独立采样，本轮代码只做离线回放/合成验证；真人盲评仍未进行。详见 `docs/QA-round19-independent-validation-2026-12-29.md`。

### 测试与门禁

- 代码提交 `0d752b0`；定向 11 文件 **222 passed / 0 failed / 0 errors / 0 skipped，15.337s**（R18 218，+4）；全量门禁 **tests=6985 failures=0 errors=0 skipped=0，1013.903s（16m53s）**（R18 6981，+4）；CI 代码 run `52344214936` **success**。文档提交/最终 CI 见交付说明。

## 旧事实门降噪、显性矛盾扩展与终章余韵边界（2026-12-28，未发版）

### 修复与变更

- **旧事实门降噪**（`authoriality/acceptance.py`）：
  - `evidence_in_text` 证据定位去空白时忽略引号类标点（保留汉字/数字/语序），修复 R17 ferry ch6 口供引文“后引号在句号前/后”差异导致的 `fact_event_evidence_invalid`。
  - `not_referenced` 原因词扩展（未再提取/无原文可定位/未找到/无原文），R17 darkroom ch3 空证据原因不再阻断。
  - 事实合并支持 custody 别名（如“旧胶卷”→“旧胶卷底片”）用已验证事件补正轻微转述失配；custody 已验证事件带转交/收置/销毁原文线索或前序转交事件 → 确定性 `updated`；location 带人物移动线索 → 确定性 `updated`（新增 `deterministic_fact_event` / `deterministic_transfer` / `deterministic_fact_update` source）。无转交/移动线索的持有/位置变化仍 `uncertain`，时间/数字/`contradicted` 不自动覆盖。
- **显性矛盾从表单扩展至口供/材料/时间线/物件转手**（`_explicit_state_contradictions`，统一 `explicit_state_contradiction` + `kind`）：
  - 保留 `form_completion_conflict`（表单填完 vs 空栏/未贴/未签）。
  - 新增 `material_state_conflict`：同段同材料既“没拆封”又“已配好/用过/底片挂在里头”；先没拆封再拧开配药的合法递进不报。
  - 新增 `testimony_reversal_conflict`：前章同说话人旧口供原文含某谓语，本章相邻段明确否定且未明示改口；问句/假设/计划变更/明示改口（“根本没”“改口/说谎”）不报；为排除“未来计划/气话改主意”误报，旧口供为明天/打算/就来/不来了等计划或本章明示“说的是/气头上/想了一夜/照常来了/只是没提/原定”等改主意语境也不报（`4609b6b`）。
  - 新增 `timeline_countdown_conflict`（紧邻上一章“还有 N 天”，本章明确跨日却仍写 N 天）与 `timeline_clock_conflict`（同一船次/末班旧口供钟点 vs 本章新场景钟点不一致，且前章未记录新钟点、日期/方向限定一致）。
  - 新增 `object_handoff_conflict`：前章对象/事实账本仍由甲持有，本章乙直接掏出/解开持有关键物件（表/钥匙/钟锤/信物等），且无转交/归还文本或当前对象事件合法转交；合法转交、另一块表、同持有人不报。
- **终章 ending 越界**：`SYSTEM`/`REPAIR_SYSTEM` 由“最后一段字面覆盖、最后动作后立刻结束”校准为“最后连续 3 段内完整覆盖并完成最后动作 + 最后动作后至多一句 ≤30 字、无新人物/关键物件/信息/谜团/新场景/主题总结的余韵”；新增 `authorial_ending_afterglow_chars=30`（0–120 可调）与 `_ending_evidence_tail_chars` 确定性校验；>30 字/定位不到降级 `uncertain` 并阻断，长尾声/新场景继续失败；`no_new_*`/`no_undo_choices`/`no_theme_summary`/`no_closure_repeat` 未放宽。返修载荷带 `ending_afterglow_chars`。
- **测试**：新增 7 个测试（短/长余韵、引号归一化+not_referenced、别名/转交/销毁/位移/不静默漂移、材料、口供含气话反例、时间线、对象转手反例）；更新 1 个旧事实测试（位置带移动线索 → updated）。前端/`prompts.py`/模型/迁移未改。

### 测试与验证

- 代码提交 `f224629` → `4609b6b`；定向 11 文件 **218 passed / 0 failed / 0 errors / 0 skipped，16.364s**（R17 211，+7）；全量门禁 **tests=6981 failures=0 errors=0 skipped=0，1116.809s（18m36s）**（R17 6974，+7）；CI 代码 run `52328909481` **success**。
- **离线校准**（R13–R17 B 共 90 章，`calibrate_round18.py`）：显性矛盾命中 **9 条**——handoff 3（R13 钟楼旧怀表、R14 ferry 旧表再现、R15 ferry 旧表再现）、testimony 2（R14 暗房医院口供、R16 ferry 卫生院口供）、material 1（R14 暗房显影液未拆封 vs 已配好）、clock 1（R14 ferry 10 点多 vs 9 点半）、countdown 1（R15 钟楼跨日仍“四天后”）、form 1（R15 报名表，R17 已覆盖）；R17 旧报告 0。R17 事实失败 5 章回放 **5/5 事实门通过**；终章回放 R16 darkroom tail 0 恢复、R17 belltower tail 0 可过、R17 darkroom tail 835 仍阻断。
- **开发期诊断误报**：首版 `f224629` 未纳入诊断试跑在 belltower ch2 将“气头上说明天去省城、第二天照常来”误报为口供反转；`4609b6b` 排除未来计划/气话改主意语境并加反例单测；最终 B 臂用 `4609b6b` 重新独立采样。
- **默认链路 B 臂复测（R17→R18，3 故事 × seed101 × 18 章，独立采样）**：最终交付 **11/18（61.1%）**（R17 7/18，38.9%）；结构 18/18、连续性 15/18（R17 13）、事实连续性 **17/18（R17 13）**、物件 17/18（R17 18）、作者性 14/18（R17 11）、对白 18/18、审计 reviewed 18/18；终章门 **2/3**（R17 1/3；darkroom/belltower 通过、ferry 长尾声失败）；阻断码 `fact_uncertain` 6→1、`fact_event_evidence_invalid` 1→0、`motif_cap_exceeded` 4→3、`finale_ending_action_failed` 2→1、`must_not_uncertain` 1→0、`object_repeat_action` 0→1、`irreversible_state_uncertain` 0→1；新 `explicit_state_contradiction` 生产 **0**。事实账本确定性 updated 生产命中 **7 章/7 条**（R17 1；转交 5 + 位移 2）；终章余韵规则实际参与 darkroom/belltower 两章通过。残余旧门噪声：belltower ch3 时间粒度 `fact_uncertain`、ch6 烧毁记录本未出现 `irreversible_state_uncertain`、darkroom ch4 暗房钥匙链式转交被 `object_repeat_action` 判重、ferry ch6 长尾声返修 2 轮未改正文；母题超限 3 章。
- 成本 calls 571→497（-13.0%）、tokens 2.86M→2.36M（-17.5%）、耗时 -12.2%、整章重试 9→6、返修 15 章/24 轮/9 改→11 章/20 轮/7 改、正文 36,283→31,445（-13.3%）。独立采样且文本更短，不能把 7/18→11/18 全归因于代码，也不能称文学质量改善；新显性矛盾规则生产 0 命中，仅 90 章校准/单测验证；对白审计仍偏宽（0 high）；AI 评审不能替代真人，真人盲评仍待安排。未扩 3×3 或 10–12 章。详见 `docs/QA-round18-old-fact-gate-contradictions-ending-2026-12-28.md`。

## 审计 JSON 漏闭括号无损修复与表单显性状态矛盾检测（2026-12-28，未发版）

### 修复与变更

- **审计 JSON 漏闭合括号容错**（`authoriality/acceptance.py`）：真实 provider 探针复现 R16 ferry ch6 `invalid_json` 根因为字段完整但根对象漏 1 个 `}`（8,470 字，`{` 60/`}` 59，`finish_reason=stop`；补 1 个 `}` 后 10 审计键全解析）。新增 `_json_closers_for_unbalanced` / `_extract_json_detailed`：仅在非字符串内截断、括号可配对、缺失 ≤6、末尾非逗号/冒号时只补配对括号后解析；字符串中/逗号后截断仍失败重问，不编造字段。`run_audit` 记录每轮 `audit_json_repairs`（attempt/raw_chars/repaired/method/score），`JSON_RETRY_ADDENDUM` 增括号配对自检；仍 fail-closed。
- **表单完成声明与空栏显性矛盾**（`acceptance.py`）：`_explicit_state_contradictions` 在相邻 3 段窗口内匹配文书名词（报名表/同意书/合同/证明等，取最长最具体）、完成声明（填完/写完/填好/写好+了、签名签好、照片贴好等）与空字段（姓名/照片/签名/日期等 + 空着/没贴/未签等，限同一小句）；`whole` 声明与任一空字段冲突，`signature` 仅与空签名冲突（“签名已签好、日期空着”不报），先否后补写/否定句不报。命中 → `explicit_state_contradiction`（continuity）阻断、`continuity_passed=False`、交付失败，并带 `explicit_contradictions` 回灌返修；`REPAIR_SYSTEM` 增修正规则。R13–R16 共 72 章离线校准仅命中 R15 belltower ch6 报名表一例。
- **测试**：新增 2 个测试函数（漏根 `}` 自动修复+attempts=1+截断不修；表单矛盾检测+阻断/交付/返修+合法状态不误报）；前端/`prompts.py`/迁移未改。

### 测试与验证

- 定向 11 文件：**211 passed / 0 failed / 0 errors / 0 skipped，24.687s**（`gate/targeted-tests.xml`）。
- 全量后端门禁（`d37ace4`，隔离 worktree）：**tests=6974 failures=0 errors=0 skipped=0，1491.145s（24m51s）**（R16 6972，+2）；XML SHA-256 `E78F7211D7C6EE43110953FFC9C6909428F45E2F9EA38073D0CA1C51D632E49C`；CI `52304251451` **success**。
- 默认链路 B 臂复测（3 故事 × seed101 × 18 章，独立采样）：最终交付 **7/18（38.9%）**（R16 8/18）；结构 18/18、连续性 13/18、物件 18/18、对白 18/18、**审计 reviewed 18/18**（R16 17/18，无 invalid_json）、终章门 1/3（ferry 通过）、core 3/3 passed；失败为 `fact_uncertain` 6、`fact_event_evidence_invalid` 1、`motif_cap_exceeded` 4、`finale_ending_action_failed` 2、`must_not_uncertain` 1。calls 525→571、tokens 2.52M→2.86M、整章失败重试 5→9 次。证据：`docs/evidence/round17-audit-json-contradiction-20261228/run/analysis/summary.md|json`。
- **两项新检查在 R17 最终 B 均 0 触发**：18 章全部首轮严格解析（自动闭括号修复未用上）、无表单显性矛盾复现；能力由真实探针、单测与 72 章离线校准验证，生产命中仍待更大样本。ferry 终章门首次全过仍被旧事实账阻断。

### 边界

- 只重跑 B 臂且独立采样；最终交付 8/18→7/18，不能宣称改善；新增检查未增加阻断，失败主要来自旧事实/母题/ending 越界。成本与重试上升，主要来自既有 `ComparisonIncomplete`/`ContinuityBlocked`/429。
- 审计 JSON 18/18 reviewed 不能全归因于自动闭括号修复（本轮未触发）；表单矛盾检测 0 误报但仅在有限 72 章/单一样式校准；真人盲评仍未进行，AI 盲评不能替代；未扩 3×3 或 10–12 章。详见 `docs/QA-round17-audit-json-contradiction-2026-12-28.md`。

### 补充：第二份 R15 B vs R14 B GPT-6 AI 辅助盲评回收（2026-12-28，非真人）

- 用户提供 GPT-6 盲评 JSON（署名 AI 辅助；故事三另经独立 AI 复核，非真人）；解码：**R15 29.33 vs R14 30.00（R14 高 0.67，与 Codex 的 R15 +1.0 胜负相反）**，偏好 R15 2:1；对白自然度 3.33/3.33 持平；终章完成度 R15 2.67 vs R14 3.00；《暗房》R15 36 vs R14 28、《钟楼》R14 35 vs R15 25；矛盾 R15 4 vs R14 6。两份 AI 均未确认 R15 整体改善。
- **回查成立的新矛盾（R15–R17 自动门未覆盖）**：R14 darkroom 医院口供/显影液拆封与配好状态；R14 ferry 班次十点二十 vs 九点半、旧表寄放；R15 belltower 报考进度/钥匙/铜锤（报名表“填完/空栏”R17 已覆盖）；R14 belltower 时间跳跃/怀表转手与笔误“雪还我，细碎的”。据此 Round18 应把显性矛盾层从表单扩展至口供/材料状态/时间线/物件转手，先离线校准。
- 报告校验：48 条引文片段 3 条未在指定稿找到（R15 ferry ending residual 误引 R15 belltower ch6；“接不住那根细线”为改写；R15 darkroom 引文把陈屿写成老陈并拼接复写块）；仍需真人盲评，未扩网格。详见 `docs/QA-round15-objects-dialogue-finale-2026-12-28.md` §4.2 与 `gpt6_r15b_vs_r14b_decoded.md`。

## 确定性修复：状态账回忆句、审计 JSON 容错、物件持有人与结尾复写（2026-12-28，未发版）

### 修复与变更

- **状态账回忆/否定提及保护**（`authoriality/acceptance.py`）：`_state_reference_only` 识别“前序不可恢复物件 + 回忆/否定提示（烧掉的/已经烧/烧成灰/灰烬/抹干净/记得/想起…）+ 无新破坏动作提示”；`_apply_state_events` 对同类破坏动作的回忆句标记 `reference_only` 并跳过冲突；`_prior_checks_base` 将此类原始 violated 降为 consistent（`llm+reference_guard`）。真实“又烧/复用/找回”仍阻断；审计提示同步要求回忆/否定句判 consistent。
- **审计 JSON 容错、重问与缺字段口径**：`_extract_json` 支持直接 JSON、代码围栏、前后解释、多对象、尾随逗号（平衡花括号扫描 + 审计键打分，无审计键视为无效）；`run_audit` 在 `invalid_json` 后改用 `SYSTEM + JSON_RETRY_ADDENDUM`、temperature 0.2、max_tokens 12288 重问，记录 raw 长度/头尾与 `audit_parse_lengths`。报告新增 `object_ledger_available / object_continuity_evaluated / dialogue_style_evaluated`；旧 raw 缺 `object_events/dialogue_style` 仅标未评估，新口径/历史已有相应字段时 fail-closed（`object_events_missing` / `dialogue_style_missing`）；`delivery.object_continuity_passed` 未评估为 None 并增 `object_continuity_evaluated`。
- **物件持有人与别名**：`object_events` 新增 `from_holder`（仅从别人处取得/交付时填对方；`handed_over` 默认 actor；`_infer_from_holder` 对“陈伯手边/阿宁手里”等保守推断）；`_apply_object_events` 对交出/接收/使用/处理/烧毁/泼倒/消耗做持有人漂移检测 → `object_holder_conflict`（使用类仅当 from_holder 明确为他人；合法转交/自用不误报；同章重复抽取同一迁移用章首持有人集合豁免；冲突不更新持有人/状态）；重复交物仅在交出方不是现持有人时判 `object_state_conflict`。`_object_same` 只接受前后缀省略并排除“第二/另一/不同/新”差异，`旧表≠旧怀表`、`第二卷旧胶卷≠旧胶卷`；返修提示/载荷带 `from_holder`。
- **延期正则与结尾收束块复写**：延期模式删除泛“回头”和裸“没有/还没/尚未”匹配，收紧为明确待办语义（等…去/说/回来、明天…再说/拿回去、回头再说/再取、先/再…取出来/拿回去、还没完成/去/取/办…）；仍抓 R13 ferry“明天雨停了…拿回去看看”、R14 darkroom“先把片子取出来”，不误报“回头看”“街上一个人也没有。”。新增 `_finale_closure_repeat`（末段与前文任一段最长连续重叠 ≥20 字）；`_normalize_finale` 追加第 9 项确定性检查 `no_closure_repeat`（`FINALE_KEYS` 仍 8 项），复写 → `finale_no_closure_repeat_failed`、`finale_passed=False`，`finale_gate.closure_repeat` 留痕；审计/返修提示增加不得复写收束块规则。
- **测试**：`tests/test_authorial_repair_facts.py` 新增 6 个测试函数（回忆句 vs 真再烧、JSON 解析/重问、缺字段未评估 vs fail-closed、持有人/别名/合法转交/同章重复/跨章再交出、延期正反例、结尾复写与返修载荷）；无前端/`prompts.py`/迁移改动。

### 测试与验证

- 定向 11 文件：**209 passed / 0 failed / 0 errors / 0 skipped，21.099s**（`gate/targeted-tests.xml`）。
- 全量后端门禁（提交 `b33863f`，隔离 worktree）：**tests=6972 failures=0 errors=0 skipped=0，1551.834s（25m52s）**（Round15 基线 6966，+6）；XML SHA-256 `888C914793F477AE41485B93BEE85E1DDFE15F0D93A98CE9D9FC20649AF2DC42`；CI `52287527279` **success**（backend + frontend）。
- 默认链路 B 臂复测（3 故事 × seed101 × 18 章，同夹具独立采样）：最终交付 **8/18（44.4%）**（R15 13/18）；结构 17/18、连续性 12/18、事实 14/18、物件 16/17 已审、作者性 12/18、对白 17/17 已审（0 high/3 medium/均值 3.94）、must_not 1 violated/1 uncertain/81；《雨夜》4/6、《暗房》3/6、《钟楼》1/6；calls 513→525、tokens 2.38M→2.52M、正文 +5.2%；整章重试 5 次（不计入 usage）。证据：`docs/evidence/round16-deterministic-fixes-20261228/run/analysis/summary.md|json`。
- **新门最终 B 样本 0 次主动命中**：61 条物件事件/0 冲突；无复写失败、无延期提示、无缺字段、无对白 high；17/17 已审章均返回并使用新字段。失败均来自既有门/结构 + 1 章终章审计 `invalid_json`（ferry ch6 连续两轮 invalid_json；增强解析/重问未解决）。

### 边界

- 只重跑 B 臂且独立采样；最终交付 13/18→8/18 不能归因于新规则（最终样本无任何新增阻断码），也不能当作改进证据；R16 是确定性防线与测试收口，默认链路审计噪声（事实/状态/must_not 不确定）与 JSON 稳定性仍待解决。
- 开发期中断试跑曾实际触发持有人冲突（含真实重复取交与合法转交/自用/同章重复抽取三类误报），据此收窄规则；最终样本 0 触发，精确率/召回率未验证。`no_closure_repeat` 在 R15 darkroom ch6 的 59 字复写、延期正则在历史/R16 的正反例仅有单测/离线回放证据。
- 对白审计仍偏宽（0 high、3 medium、均值 3.94），未校准；真人盲评未进行，AI 不能替代；未扩 3×3 或 10–12 章。详见 `docs/QA-round16-deterministic-fixes-2026-12-28.md` §3.4–§4。

### 补充：R15 B vs R14 B Codex AI 辅助盲评回收（2026-12-28，非真人）

- 用户提供 Codex 盲评报告 JSON（署名为 AI 辅助，非真人）；解码：**R15 34.67 vs R14 33.67（+1.0），偏好 R15 3:0，但对白自然度 4.00/4.00 持平、终章完成度 2.67/2.67 持平、结尾维度 R15 低 0.33**；相邻两轮 Codex（R13/R14/R15）总分 34.33→34.00→34.67，对白始终 4.00、终章 3.33→2.67→2.67，未显示对白/终章持续改善。
- 评审准确指出 R15 darkroom ch6 重复关门/离店（与 R16 `no_closure_repeat` 目标一致；R16 最终样本未复现），并新发现 R15 belltower ch6 报名表“填完了”与“姓名空着、照片没贴”同段矛盾（R15/R16 自动门漏检，列 Round17）；主题化对白仍多于自动 high 判定。
- 报告自身存在跨稿/跨故事误引与两处 **R13 旧包结尾内容混入**（belltower 稿二“城西钟表零件厂…”/“钟锤别磕…”实为 R13，不在 R15 包），另有“我——”标点差异及整体 43 条引文 5 条未在指定稿找到、R15 darkroom“胶卷回盒”疑误读；**不是干净盲评**，只作弱 AI 辅助信号，不能替代真人。详见 `docs/QA-round15-objects-dialogue-finale-2026-12-28.md` §4.1 与解码报告。

## 关键物件五项状态账、对白自然度审计与终章核心行动兑现（2026-12-28，未发版）

### 新增与变更

- **关键物件五项状态账 + 重复动作检测**（`authoriality/acceptance.py`、`authoriality/context.py`）：审计新增 `object_events`（≤12 条：object/action/actor/recipient/holder_after/state_after/evidence）与 `object_ledger_after` 五项字段（`first_seen_chapter / holder / state / last_seen_chapter / irreversible_action` + history）；同章同物件同动作 ≥2 条不同逐字证据 → `object_repeat_action`；跨章 `burned/destroyed/poured/consumed` 后复用、`processed` 后重复冲洗、`handed_over` 后无归还再交出、`lost` 后无找回再用 → `object_state_conflict`；证据未定位 → `object_event_evidence_invalid`；`object_continuity_passed` 纳入连续性与 `delivery`；前序物件账注入下一章 Writer 提示并向审计/返修回灌，返修提示禁止重复交物/冲洗/泼倒/烧毁或删事实绕检。
- **对白自然度审计**（`acceptance.py`、`config.py`）：审计新增 `dialogue_style {naturalness 1–5, issues:[{type,severity,quote,reason}], summary}`，类型覆盖 `maxim`（格言/箴言/对仗道理）、`theme_spokesperson`（主题道具代言）、`voice_convergence`（声口趋同/句式回声）、`meme`（热梗/模板口号）、`over_explained`（解释过满）；引文逐字定位+去重，raw 带字段时追加确定性多人同句式回声（high），旧 raw 缺字段默认通过；默认 `authorial_dialogue_max_high_issues=0`，high 按类型映射 `dialogue_*` 阻断并纳入作者性，medium 仅记录；`dialogue_naturalness/dialogue_issues` 回灌返修，`REPAIR_SYSTEM` 要求逐条改写并区分声口。未改 `prompts.py`。
- **终章核心行动兑现**（`acceptance.py`）：`FINALE_KEYS` 增 `core_action_fulfilled`（8 项）；审计要求核心关系/调查/见证/交接/封楼/取片/和解在末章内完成并产生结果，停在“等雨停再去/明天再拿回去/先把片子取出来/回头再说”等延期/待办即 failed/uncertain；`_finale_deferral_hints` 扫描末 3 段，模型判 passed 但命中时自动降级 uncertain；新增阻断码 `finale_core_action_fulfilled_uncertain/failed`，`finale_gate.deferral_hints` 留痕；原多动作 `ending_action` 门保留。
- **测试**：`tests/test_authorial_repair_facts.py` 新增 4 条（物件五项/重复/状态冲突/证据无效、Writer 物件注入、对白 high 阻断+返修载荷+旧 raw 兼容、终章延期降级/干净收束）；无前端/迁移/提示词金标准改动。

### 测试与验证

- 定向 11 文件：**203 passed / 0 failed / 0 errors / 0 skipped，20.694s**（`gate/targeted-tests.xml`）。
- 全量后端门禁（提交 `78634d0`，隔离 worktree）：**tests=6966 failures=0 errors=0 skipped=0，1547.372s（25m47s）**（Round14 基线 6962，+4）；XML SHA-256 `A03D32460649ABD5EA793D06317452AE41AC2BDEE46E8881B55ACBF5D13739F7`；CI `52262612543` **success**（backend + frontend）。
- 默认链路 B 臂复测（3 故事 × seed101 × 18 章，同夹具独立采样）：最终交付 **13/18（72.2%）**（R14 12/18），作者性 15/18（R14 13/18），must_not 0 violated/0 uncertain/81（R14 2/3/87）；《雨夜》3→5、《暗房》5→5、《钟楼》4→3；calls 489→513（+4.9%）、tokens 2.21M→2.38M（+7.9%）、正文 −6.4%；整章 `ContinuityBlocked` 重试 4 次（不计入 usage）。证据：`docs/evidence/round15-objects-dialogue-finale-20261228/run/analysis/summary.md|json`。
- **新门本轮 0 次主动命中**：70 条物件事件/0 冲突；对白 0 high/2 medium/自然度均值 4.0；末段延期 0；`core_action_fulfilled` 2/2 passed（1 章未评）。17/17 物件/对白通过仅表示已审章未报问题，不能证明 R14 盲评指出的问题已消失。
- 盲评包：保留 R14 B vs R13 B 原包；新备 R15 B vs R14 B 严格盲评包 `review_package_r15b_vs_r14b/`（10 文件 + ZIP；9 维/6 必答；稿一/稿二 2:1 平衡；包内无来源/映射/自动指标；映射单独存 `run/analysis/blind_mapping_r15b_vs_r14b/`）。**真人盲评未进行，AI 不能替代**；未扩 3×3 或 10–12 章。

### 边界与已知问题

- 只重跑 B 臂且独立采样，最终交付 +1 章（《雨夜》+2、《钟楼》−1、《暗房》持平）不能归因于新机制或当作文学质量提升；calls/tokens 上升且未计入 4 次整章重试。
- R15 ferry ch6 终章审计连续 3 次 `invalid_json`（未评、无返修，正文停在“弯腰去够缆绳”）；darkroom ch6 被旧状态账把回忆句“烧掉的那张合影底片……”误判为再次烧毁（该章其余自动层与 must_not 均通过），且末段复写中段收束动作块（最长重叠 59 字，R14 无）；belltower ch6 `core_action_fulfilled=passed` 但 `ending_action=failed`（结尾超出合同到上车/过钟楼）；ferry 旧表 ch4→ch5→ch6 重复取交未被物件账检出；延期正则会把“回头看”误判为延期（R15 B 未触发）。
- 对白审计偏宽（17 章全 4 分、0 high、仅 2 medium），快速通读仍见疑似主题代言/箴言式句未被标 high；需用真人标注校准 high/medium 边界。详见 `docs/QA-round15-objects-dialogue-finale-2026-12-28.md` §3.4、§5。

## 终章闭环返修、母题计数校准与格言体/人机感对白治理（2026-12-28，未发版）

### 修复与变更

- **母题 `overused` 确定性化**（`authoriality/acceptance.py`）：`mention_count` 已知时只按 `> motif_cap` 判定（`used=false` → false；仅计数缺失回退模型原始 `overused`），不再信任模型“4 次/上限 4 仍 overused=true”的自相矛盾标记；`normalize_report` 及内部函数默认 `motif_cap` 统一为 4；审计提示明确等于上限必须 false。
- **终章闭环增强**：审计提示要求多动作 `ending_action` 由最后一段按顺序覆盖每个动作/对象/方向，动作后不得延伸/新增画面；`no_theme_summary` 同步把对白格言/口号式主题代言纳入；`_evidence_issues` 纳入“证据不在最后一段/未定位”的终章项，证据修复在阻断数不增时允许将无根据 passed 纠正为有证据 failed（`localized_better`）；`REPAIR_SYSTEM` 与 `_repair_prompt` 增加多动作尾段规则、`last_paragraph`、`finale_checks`、`repair_attempt_note`；当首轮终章候选未采纳（无效/未改/更差）且仍有 finale 阻断时，用当前最优稿再给一次重写最后 1–3 段的返修机会（最多 2 轮，历史记 `retry_finale`），其他阻断仍按原逻辑提前停。
- **对话去人机感 / 去“规矩体·格言体·金句体·热梗”**（`ai_flavor_catalog.py`、`prompts.py`、`deslop_guard.py`）：针对“不烧心”式 AI 短剧模板台词（“规矩不能坏”“先把规矩立住，路才能越走越宽”“贵是贵点，但吃了不烧心”），在系统 AI 腔自查块、Writer user【对白工艺】、返修系统提示与去 AI 味改写提示中加入明确禁令：人物不用完整/对仗/可摘抄的格言、口号、人生道理总结关系或替作者宣讲价值观，不用网络热梗/流行语制造生活感；表态/劝人/辩解改为具体动作、推诿、反问、答非所问、改口或半截话；每个角色保持自己的句长、称呼与回避方式。新增 mid 提示规则 `p_dialogue_maxim`（“格言/口号式对白”，阈值 2，只提示不硬判；规则总数 39→40，可定位 36→37），同步更新 `p_dialogue_maxim` 提示句与去 AI 味提示，并更新重生成提示词金标准哈希（测试注释登记为第⑯处基线变更）。
- **测试基线**：更新规则库总数/可定位数/豁免后候选数的旧断言（`tests/test_qa_core3_p1p2.py`、`tests/test_qa_upgrade2.py`、`backend/tests/test_qa_core3_deslop.py`，并把格言样例加入饱和语料）；新增母题确定性、终章证据修复、终章二轮返修、提示词/规则测试。

### 测试与验证

- 定向回归（Round14 相关 15 文件）：**237 passed，0 failed，29.261s**（`gate/targeted-tests.xml`）。规则数基线更新后本地 194 条规则/去 AI 味相关测试全过。
- 全量后端门禁（`c22e114`，隔离 worktree，Python 3.13.14，根 `pytest.ini` 默认收集）：**tests=6962 failures=0 errors=0 skipped=0，1549.5s（25m49s）**；XML SHA-256 `E46ED5194DB88B3B2825ECBA0C2ED04F6E8197B40841006C41CD09FD233D7837`；日志/XML 在 `docs/evidence/round14-finale-dialogue-20261228/gate/`。
- CI：`87acac1` run `52238804066` failure（9 条旧规则数基线断言），`c22e114` run `52241223281` **success**；详见 `docs/QA-round14-finale-dialogue-2026-12-28.md`。
- 产品默认链路 B 臂复测（同 Round13 夹具：3 故事 × seed101 × B，13 entries/6 policies，`clean=False, fast_mode=False`，18/18 章；A 未重跑）：**最终交付 12/18（66.7%）**（Round13 B 11/18），终章门 **2/3**（Round13 1/3）；《钟楼停摆之前》4/6（R13 2/6）、《暗房里的潮声》5/6 持平、《雨夜渡口》3/6（R13 4/6）；`p_dialogue_maxim` 命中 1→0；调用 350→489、tokens 1.49M→2.21M。证据在 `docs/evidence/round14-finale-dialogue-20261228/`。
- 新增严格盲评包 `review_package_r14b_vs_r13b/`（R14 B vs R13 B，9 维含对白自然度/终章完成度，稿一/稿二位置平衡，包内无来源/映射/自动指标）。内部独立会话 AI 盲评（DeepSeek，非真人/GPT）：**总分均值 R13 26.67 vs R14 26.00；对白自然度 3.33 vs 3.33、终章完成度 2.67 vs 2.67（均持平）；对白更自然与终章更好均 R13 2:1 胜出**；R14 仅《钟楼》明显更好，六稿无“规矩不能坏/不烧心”逐字模板但格言化/主题代言/声口趋同仍在，自动门漏检大量物件重复/状态矛盾。**未确认 R14 改善对白/终章**，详见 `docs/QA-round14-finale-dialogue-2026-12-28.md` §4.1。

### 边界

- 两次 B 为独立生成、采样不同，且只重跑 B 臂；差异不能全归因于代码，A/clean 对照仍看 Round12/13。
- R14 调用/tokens 较 R13 上升约 39.7%/48.1%，最终通过仅 +1 章；darkroom ch6 仍终章失败（返修 2 轮后 5 项阻断），belltower ch6 的 ending_action passed 语义覆盖可能偏宽（最后一段未完整覆盖全部子动作的确定性核对仍缺）。
- `retry_finale` 路径仅在单测中覆盖，本次 18 章未实际触发；`p_dialogue_maxim` 命中 1→0 只是弱信号，不能证明“人机感已解决”。新增盲评包后的内部独立 AI 盲评未确认整体改善（R13 总分更高、对白/终章 2:1 胜出，R14 仅钟楼更好），并审出大量自动门漏检的物件重复/状态矛盾；仍需 GPT 6.3/真人盲评复核。
- 格言/热梗禁令容易与“生活化口语”冲突：仍保留“该说清的事实要说清、允许留白但不猜谜”的边界，不鼓励堆砌语气词/热梗；mid 规则不阻断，避免新误杀。

## 章节合同自动返修、证据修复、事实账本与母题上限（2026-12-28，未发版）

### 新增与变更

- **自动返修闭环**（`authoriality/acceptance.py`、`generation/engine.py`）：`must_not` / `required_change` / 不可逆状态 / 事实 / 终章门 / 母题超限阻断时，把逐条阻断证据与前序账本回灌给定向返修编辑（append-only 的独立 system prompt，temperature 0.3），候选全文重新验收；按 `(阻断数, 已确认违反数, 证据未定位数)` 保留最优稿，通过立即停，最多 `AUTHORIAL_CONTRACT_REPAIR_ROUNDS`（默认 2）轮；返修调用失败重试 2 次；候选长度/收束/不变校验失败或无改善回退。同步/流式在 `_refine_draft` 后、`_assemble_quality` 前执行，返修改正文后重算全部终稿指标并重新生成摘要；重生成路径同口径；`quality.authorial_contract_audit.repair` 记录轮次/前后阻断/每轮结果。
- **证据定位修复与审计重试**：`run_audit` 传输/JSON 重试默认 3 次（`AUTHORIAL_CONTRACT_AUDIT_ATTEMPTS`，退避）；`evidence_in_text` 仍逐段校验；发现 `must_not`/`required_change`/状态/事实/终章证据未定位或未返回时，追加一次“证据定位修复回合”（只修列出条目、逐字复制定位、找不到写 uncertain），评分更优才采用；`evidence_repair` 留痕。
- **账本降噪**：状态事件 subject 为剧情圣经人物名、常见日常动作（递汤/端茶/让座/普通门/拔插头/断线修好）时降为 `other`；`handed_over/burned/destroyed/consumed/lost` 需命中关键物件线索或合同文本，防止鱼丸汤/工具箱/人名进入不可逆账本；`power_off/closed/opened/healed/injured` 继续语义降噪。
- **关键事实账本**：审计新增 `fact_events`（≤10 条：`time/number/testimony/location/custody`，含 subject/value/holder/speaker/evidence）与 `prior_fact_checks`（`consistent/contradicted/updated/not_referenced/uncertain`）及 `fact_ledger_after`；无明确 `updated` 的时间/数字/位置/口供/持有人变化不静默覆盖旧账；时间按日别名、数字按中英文数字归一做保守确定性比对，custody 有已验证 `handed_over/returned/found/reacquired` 自动更新，口供交 LLM 判断；事实冲突/不确定/证据无效计入连续性阻断；**本章未提及 → `not_referenced` 不阻断**（`7f3b4e6` 校准：不再因事实主体/说话人（主角）在正文出现而把未提及升级为 `uncertain`；默认链路严格版 53 条 `fact_uncertain` 中 52 条为此类误杀）。
- **Writer 前置账本注入**（`authoriality/context.py`）：`build_soft_selection(..., focus_history=...)` 取最近已审阅验收的 `ledger_after` / `fact_ledger_after`，在下一章 Writer 提示加入前序不可逆状态块与前序关键事实块（各≤12 条）；trace 记计数；无历史/账本不出现。
- **卷权重、冷却窗口与母题上限**：`resolve_current_volume` 从当前生效全书总纲 `volumes` 解析当前卷；焦点权重 `scene 4 / chapter 3 / volume 2 / book 1`（pinned +0.75、scene_priority +0.25）；volume 条目按卷名/卷号/起止章匹配，未解析/非当前卷记 `volume_scope_not_resolved`/`volume_not_current`；书/卷焦点冷却 1 章、复读或 `overused` 冷却 2 章；最近 4 章用满 2 次窗口上限（`authorial_motif_window/window_max`）；提示词加入“焦点使用纪律/母题上限”（每焦点默认正文出现 ≤`AUTHORIAL_MOTIF_CAP`=4 次）；审计 `focus_usage` 新增 `mention_count/overused`，超限触发 `motif_cap_exceeded` 阻断、作者性失败与返修/冷却；返修提示包含 `focus_entries/focus_usage`。
- **质量/助手/前端**：`delivery` 增加 `fact_continuity_passed`、`repair`；`author._quality_brief` 增加 `contract_repair`/`contract_fact_summary`；前端 `ContractAcceptanceReport.vue` 新增返修/证据修复、关键事实账本、母题计数与超限展示，`manuscriptReview.ts` 对事实/母题/返修失败 fail-closed（`api/types.ts` 同步）；审阅栏与助手讨论提示带事实/母题证据。
- **配置**（`app/config.py`）：`authorial_contract_repair_enabled/rounds`、`authorial_contract_audit_attempts`、`authorial_contract_evidence_repair_enabled`、`authorial_motif_cap/window/window_max`。

### 测试与验证

- 后端新增 `tests/test_authorial_repair_facts.py`（自动返修/候选保留/平局重试、证据定位修复、审计重试、账本降噪、五类事实账本与确定性/LLM 分工、前序未提及不阻断、母题上限/冷却/窗口、卷权重与解析、Writer 账本注入、助手摘要）；既有测试更新（motif 提示、卷触发权重、`prior_state_checks` 夹具）。**后端全量门禁（最终代码 `7f3b4e6`）tests=6957 failures=0 errors=0 skipped=0（1611.6s）**；定向 15 文件 219 passed；前端 `vue-tsc` 退出 0、71 文件 628 tests passed、`vite build` 成功（114 文件 / 3,130,335 bytes，dist 已删）。XML/日志/前端日志存档于 `docs/evidence/round13-repair-default-20261228/gate/`（校准前 3d32977 门禁另存 `*-3d32977.*`）。
- 新增 ignored 默认链路复测夹具 `docs/evidence/round13-repair-default-20261228/`（`round13_worker.py`/`round13_orchestrator.py`/`analyze_round13.py`，产品默认 `clean=False, fast_mode=False`）；默认链路 3 故事 × seed101 × A/B 小样本复测、自动汇总、匿名真人盲评包与差异/限制见 `docs/QA-repair-facts-default-2026-12-28.md`。

### 边界

- 自动返修只改正文一次成稿（2 轮上限），候选未改善/无法通过时保留原稿并仍阻断；不能保证所有失败都能修复（默认链路校准后仍有母题超限、must_not/required_change、不可逆状态不确定、终章动作不确定等真实阻断）。
- 事实账本/状态账本依赖审计模型提取；确定性规则只覆盖保守的信号（不可恢复物、数字/日别名、持有人转交），口供/长句等仍由 LLM 判断，仍可能漏报或误报；首轮默认链路曾把“前序事实本章未提及”因主角名出现而误判为 `uncertain`（52/53 条），校准后记 `not_referenced` 不阻断，但“未提及”与“悄悄变化”仍由模型判定，召回不保证。
- 默认链路复测为小样本（3 故事 × 1 种子 × A/B），非 3×3 全网格；默认链路同时启用既有状态/连续性/自动重写层，A/B 差异不能单独归因于新验收门；真人盲评由用户完成，AI 评审不能替代。
- Writer 提示用上一章账本（非实时重新扫描）；只注入最近一次已审阅验收的账本；无作者策略旧项目仍零调用零变化。

## 章节合同写后验收：must_not / 不可逆状态账本 / 终章收束门 / 多层交付（2026-12-28，未发版）

### 新增与变更

- **章节策略新字段**（`authoriality/contract.py`）：`must_not: list[str]`（最多 8 条、每条 ≤240 字；清洗/去重/拒绝空串）与 `ending_action: str | None`（≤240 字，合同指定最后动作）；旧策略缺省为空/`None`，无 DDL；`build_effective`/`serialize_contract`/`meta_payload.limits` 暴露，HTTP 接口与前端策略面板同步（逐行输入、回显、超限中文报错）。
- **写后验收模块**（新增 `authoriality/acceptance.py`）：仅在当前章策略含 `required_change`/`must_not`/`ending_action`/`finale` 或已有历史验收时触发（无策略零调用零变化）；一次审计模型调用（thinking off、temperature 0、解析失败重试 1 次）输出 `quality.authorial_contract_audit`：
  - `must_not_results` 按 `must_not_001...` 逐条返回 `satisfied|violated|uncertain` + 原文证据；漏项/证据不实 → `uncertain`；`violated`/`uncertain` 均阻断最终交付；
  - `required_change_check`；`state_events`（烧毁/销毁/用尽/交出/遗失/拆开/关闭/停电/伤口等；对普通电器/门/断线动作降噪）与 `ledger_after`；`prior_state_checks`；
  - 不可逆账本：烧毁/销毁/用尽对象再现由确定性规则直接判 `violated`（覆盖 LLM 漏报）；交出/遗失仅在明确归还/找回可 `reacquired` 并解除；`not_referenced` 与正文出现主体矛盾降级 `uncertain`；
  - 终章独立收束门（`chapter_role=finale`）：情绪承诺、无新人物、无新物件、无新谜团、不撤销已落地选择、不主题说破、停在 `ending_action`（证据必须来自最后一段）；
  - 焦点 `focus_usage` 与 `changed_since_last`；证据校验 `evidence_in_text` 支持多段原文摘引（按省略号切分，每段必须逐字存在），拒绝改写/编造；
  - 审计不可用/结果无效按 fail-closed 处理（写入 `blocking`，不静默放行）。
- **作者性焦点冷却**（`authoriality/context.py`）：书级焦点使用后冷却 1 章；`changed_since_last=false`（复读）冷却 2 章；章/场作用域显式触发绕过冷却；`omitted_entries.reason="authorial_focus_cooldown"`，trace 记 `focus_cooldown`/`focus_history_chapters`；提示词新增 must_not/ending_action 块与“再次出现须带来变化”的使用纪律。卷权重因现有 volume 作用域不解析仍未实现。
- **分层质量/交付**（`acceptance.build_delivery`）：`quality.delivery` 拆分 `structure_passed` / `continuity_passed` / `authorial_passed` / `finale_required|finale_passed` / `literary_passed=null (not_automated)` / `final_delivery_passed` / `blocking`；触发验收时 `quality.passed=final_delivery_passed`，连续性/终章失败必为最终交付未通过。文学表现不自动判通过。
- **接入**：`_assemble_quality`（同步/流式终稿）与 `regenerate_segment_stream` 调用 `_attach_authorial_contract_acceptance`；fast mode 下合同验收仍运行；`/api/generate-plan` 预检同口径；`agents/author._quality_brief` 暴露最终交付与阻断；`run_assistant_agent` 新增 `CONTRACT_ACCEPTANCE` 错误码；warnings 带阻断摘要与原文证据。
- **前端**：`api/types.ts` 增补新类型；`AuthorialContractPanel.vue` 增加 must_not/ending_action；`manuscriptReview.ts` 最优先输出“最终交付/章节合同验收”（失败状态固定“最终交付未通过”，不被“已采纳”覆盖）；新增 `ContractAcceptanceReport.vue` 展示五层、阻断、must_not、状态事件/前序核对、终章逐项与证据；审阅栏接入，目录图标在交付阻断时不显示已采纳。`literary_passed=null` 明确显示“未自动评估/需人工评审”。

### 测试与验证

- 后端新增 `tests/test_authorial_acceptance.py` 25 条；定向 13 文件 XML **tests=176 failures=0 errors=0 skipped=0**、time=11.538s；后端全量门禁（隔离 worktree + 只读 demo DB + 独立临时库）：XML **tests=6938 failures=0 errors=0 skipped=0**、time=1569.481s；XML SHA256 `3af10f2efc51288434e71253ba9bb5a469b0ea3213fba48556a40ce11b0157d6`；日志 20,340 bytes / SHA256 `d6370dce836ef44d2d31e23adadc8a6516f0e843c611dc86fb9476f29b7f7c7d`（归档 `docs/evidence/round12-contract-gates-20261228/gate/`）。
- 前端：typecheck exit 0；**71 files / 618 passed**；build exit 0（15.84s，114 files / 3,108,980 bytes；构建后 `dist` 已删除）。
- 真实模型实验（3 个故事 × 3 个种子 101/202/303 × A 无合约 / B 合约+新门禁 × 6 章 = 108 章；OpenCode Go `deepseek-v4.1-flash`、clean 隔离、seed 经网关透传）：18/18 链完成；A 结构 68.5%（仅旧口径）vs B 结构 100%；B 连续性 75.9%、作者性 61.1%、终章门 44.4%、最终交付 55.6%（30/54）。B 未通过 24 章中 9 章含已确认内容问题（12 条 must_not 违反、4 条 required_change 违反、1 条物件冲突、6 项终章 failed 等）、11 章仅因证据不实/账本噪声/无法确认、4 章审计不可用。3 位独立 AI 编辑盲评 9 对：B 被偏好 6/9、均分 18.56 vs A 17.89（感动/关系/误读/结尾更高，潜台词/细节/追读略低），但 B 硬矛盾 48 vs A 41、A/B 均 0 篇成熟短篇、各 2/9 有保留推荐；说明新门禁让“最终交付”不再伪装通过，但未自动修复正文事实漂移。自动指标、盲评全文、限制见 `docs/QA-contract-acceptance-2026-12-28.md` 与 `docs/evidence/round12-contract-gates-20261228/`。

### 边界

- 门禁只判不自动改写；`must_not violated`/状态冲突/终章失败会阻断最终交付并给证据，不自动重写原稿；自动返修留待下一阶段。
- 卷权重未实现；状态账本与冷却依赖已验收章节历史；实验沿用 clean 隔离模式（关闭可选状态/连续性/自动重写层），产品默认链路与真人盲评仍待后续；不启用 Creative Spark/v4 校准块/候选池改动。

## 作者性合约：章节级变化/兑现与结构化误读（2026-12-28，未发版）

### 新增与变更

- **章节策略 `required_change`**（`authoriality/contract.py`、`context.py`）：逐章策略可填写“本章必须发生的变化 / 关系突破 / 兑现”（≤240 字）；旧策略缺省为 `None`，不改既有表列。`build_effective` 暴露该字段，Writer trace `chapter_policy.required_change` 留痕。
- **收尾章语义**：`closure_level=high` 或 `chapter_role in {climax, finale}` 视为收尾章——即使没填 `required_change`，提示词也自动要求一次不可逆选择/关系突破/兑现，并要求结果发生在正文里、不要用新秘密/新悬念收尾。收尾章不再注入**书级** `underwrite`（“只留悬念/不要重新交代”），在 `omitted_entries` 记 `reason="book_underwrite_deferred_to_closing"`、trace 记 `book_underwrite_deferred_ids`；章作用域 `underwrite` 仍可选入，前中场行为不变。提示词新增“本章必须发生的变化 / 兑现（优先于留白、省略与‘不先开口’偏好）”块；收尾章末尾不再写“不要解释/不要重复展开”的抑制句。
- **结构化 `pov_misread`**：作者条目/Agent 提议可带 `pov_character`（视角人物，≤64 字）、`misread_target`（误读对象，≤240 字）、`misread_action`（可见行动，≤240 字）；三项须同时给出，或全部留空走旧文本模式；非 `pov_misread` 不得携带。Writer 渲染为“会误读（视角人物：…；误读对象：…）：… 可见行动：…；不要用旁白解释，让读者从对方反应里看出不对”。旧条目的 `pov_attention.misreads` 字符串列表形状不变。
- **UI / Agent 工具**：`AuthorialContractPanel.vue` 新增“本章必须发生的变化/兑现”输入与结构化误读三项输入/展示（新增 `pov_misread` 时三项必填）；`AuthorialProposalChatCards.vue` 展示结构化误读；`propose_authorial_contract` schema 与 `added` 投影保留三项字段；`action_catalog.py` 摘要同步；`api/types.ts` 增补可选字段（旧条目/旧场景请求形状兼容）。

### 测试与验证

- 后端定向：`tests/test_authoriality_contract.py`、`tests/test_authorial_context.py`、`tests/test_authorial_shadow.py`、`tests/test_action_catalog.py`、`backend/tests/test_registry_invoke_whitelist.py`、`backend/tests/test_scene_prose.py`、`tests/test_prompt_override_wiring.py`、`tests/test_opening_prompt.py` 全部通过；新增覆盖：`required_change` 持久化/投影、收尾章书级 underwrite 省略与 trace、无 required_change 仍强制不可逆选择、非收尾章对照、结构化误读校验/落库/提议/渲染、工具 schema。
- 前端：`npm run typecheck` exit 0；`npx vitest run` **70 files / 602 passed**（+1 用例）；`npm run build` exit 0（11.25s，114 files / 3,069,785 bytes；构建后 `dist` 已删除）。
- 后端全量门禁（隔离 worktree、叠加最终工作区代码、复制只读 `backend/novel_demo.db`、独立临时库/临时目录）：XML **tests=6913 failures=0 errors=0 skipped=0**、time=1414.548s（上一版 6906，+7 条新增/更新用例）；XML SHA256 `5c1d5919a3770047f334790faf5df8844b35679b236f878da5aad09327f52b58`；日志 19,552 bytes / SHA256 `fe1d560d1808d11bb20160224be0598ee4deadaf7331ce5ce9eb0eaf83cd2f02`（归档于 `docs/evidence/round11-authorial-chain-20261228/gate/`）。
- 真实模型（OpenCode Go `deepseek-v4.1-flash`，thinking off；隔离 SQLite，clean 模式）：连续 6 章 A 链（无合约）vs B 链（章节级合约），各章真实模型生成。A：26 次调用 / 75,337 tokens，5/6 passed（ch3 挂旧极短对白闸），5 次重写；B：21 次调用 / 63,632 tokens，6/6 passed、0 重写（ch5/ch6 极短对白豁免各 1 次影子违规）。B 提示词 6/6 带 `required_change` 与结构化误读，ch5/ch6 自动省略 2 条书级 underwrite；链结论、连续性问题与盲评包见 ignored 文档 `docs/QA-authorial-chain-2026-12-28.md` 与 `docs/evidence/round11-authorial-chain-20261228/`。B 链在关系推进/收束上明显优于 A，但仍有连续性矛盾（ch5 已拆信/烧票，ch6 又称未拆并取出该票）与终章新钩子；clean 模式关闭了连续性守卫/状态层，需产品默认链路复测。

### 边界

- 本轮不启用 v4 写作校准块；不启用 Creative Spark、不改文学仲裁/候选评分；收尾章书级 underwrite 限缩仅作用于 Writer 软层选择，不修改作者存储的合约条目。

## 作者性小迭代：留白章节的极短对白闸门影子化（2026-12-28，未发版）

### 变更

- **闸门范围**：仅当当前章选入作者 `confirmed/pinned` 且作用域命中的 `silence` 或 `pov_misread` 时，把 `极短纯对白段占比` 这一项单章硬闸降级为影子记录（`backend/app/authoriality/context.py`、`backend/app/generation/engine.py`、`backend/app/style/consistency.py`、`backend/app/style/scene_prose.py`、`backend/app/generation/prompts.py`、`backend/app/routers/generation.py`）；`proposed/retired`、作用域不适用、无合约或仅有其它条目时行为完全不变。
- **影子留痕**：`generation_gate` 新增 `waivers`、`waived_violations`；`quality.style_gate` 仍保留原阈值/当前值/原话 reason，`scene_prose` 对应 issue 标 `hard=false, waived=true`；质量告警追加“作者性合约放宽（仅记录，不阻断）”。`authorial_context` trace 新增 `gate_waivers`（门槛指标、shadow_only、原因、来源 kinds/条目 IDs）。`passed` 不再因这一项失败，但长度、段数、其它硬指标不受影响。
- **提示词/预检/重生成同步**：豁免章节的配额块与场景行文指导不再写“必须为 0/避免连续超过 N 段”，改为“作者已确认留白/误解，短答可独立成段，不再按段数或占比硬判；只在真正承载沉默、回避或关系变化时使用”；`_prepare_generation`、`regenerate_segment_stream` 与 `/api/generate-plan` 共享同一份豁免；重写提示不把已豁免项当必改项。
- **未采纳的实验**：真实重跑时临时测试过一段基于好文章研究的写作校准块（v4），但盲评收益混杂（偏好 v4 6/10，且无任何一对达到真正动人；短答更多、存在连续性错误），**未纳入生产**；只保留实验证据与说明。

### 测试与验证

- 定向回归：`tests/test_authorial_context.py`、`backend/tests/test_scene_prose.py`、`backend/tests/test_dialogue_exemption.py`、`backend/tests/test_short_story_mode.py`、`tests/test_regenerate_auto_rewrite.py`、`backend/tests/test_regenerate_rewrite_guard.py`、`backend/tests/test_rewrite_oversize_skip.py`、`tests/test_prompt_override_wiring.py`、`tests/test_opening_prompt.py` 共 **117 项、0 failed / 0 errors / 0 skipped**（XML `D:/Temp/r10-waiver-targeted.xml`，归档于 `docs/evidence/round10-ab-authoriality-20261227/gate/targeted-tests.xml`）。
- 全量门禁（隔离 worktree、叠加最终工作区代码并复制只读 `backend/novel_demo.db`；临时库/临时目录隔离）：XML **tests=6906 failures=0 errors=0 skipped=0**、time=1629.922s（上一版 6899，+7 条为本次新增）；XML SHA256 `b538b1dd1fdc2020fb832f1704b928b7c273d480e273b9138e56c830b41093c0`；日志 20,538 bytes / SHA256 `c7632197b30cc5dd87d496f926ff3004f08946529140fd8f1ced3019d99cc508`（归档于 `docs/evidence/round10-ab-authoriality-20261227/gate/`）。
- 真实模型复测（OpenCode Go `deepseek-v4.1-flash`，隔离 SQLite + 同快照配对）：v3 仅放宽闸门，10 章 `passed=10/10`（旧闸会拦 7/10），36 次调用 / 110,287 tokens，重写 1 次；v4 加临时写作校准 10/10 通过，30 次调用 / 107,915 tokens，0 重写。逐项诊断与好文章研究见 ignored 文档 `docs/QA-craft-diagnosis-2026-12-28.md`、`docs/QA-craft-research-2026-12-28.md`；本轮新增成功调用共 69 次 / 228,710 tokens（含 1 章探针 3 次 / 10,508 tokens）。
- 真实库 `backend/novel_dev.db`/`novel_demo.db` 未触碰；未启动主服务；未改前端。

### 边界

- 本次只放宽单章极短对白闸门；不代表正文质量/感动度已提升，也不替代人工盲评；连续小说情绪弧、合约章节语义（高收束章如何突破书级 `silence/underwrite`）是下一步，不在本次提交范围。

## 作者性 Phase B1：软焦点层接入 Writer 提示词 + prompt trace（2026-12-27，未发版）

### 新增

- **软焦点层选择/渲染与 prompt trace**（`backend/app/authoriality/context.py`）：
  - 只读加载作者确认/置顶合约；无生效条目且本章无作者策略 → `(None, None)`，旧提示词/quality 零变化。
  - 焦点候选 `scene_priority` + `obsession` 按 `(pinned 优先, scene_priority 优先, 原顺序)` 取前 `focus_count`（1–3）；被预算挤出者记 `omitted_entries.reason="focus_budget_exceeded"`（置顶被挤出另记 `pinned_but_over_budget`）。
  - 非焦点约束 `pov_notice/pov_ignore/pov_misread/silence/underwrite` 按当前章作用域全选；`proposed/retired/scope 不适用/volume 未解析` 逐条记原因且不进提示词。
  - 提示词块含**硬事实/安全优先声明**、章节角色/收束/停留预算/焦点上限（“上限，不要求凑满”，不制造每章配额）、非写不可瞬间、偏爱锚点、POV 注意/忽略/误读、不解释、允许省略与结束方式；不含内部 ID/阈值/理由码，不泄漏省略内容。
  - trace：`mode/version/chapter/contract_revision/injected/chapter_policy/focus_limit/soft_layer/omitted_entries/hard_layer{policy,channels[]}/prompt_block{chars,sha256}/roles/generator`，确定性与只读；`hard:safety_permissions` 恒记录，硬层通道记录存在与字符数（通道级，不逐条枚举事实）。
- **Writer 接线**：
  - `prompts.build_user_prompt(..., authorial_contract_block="")`：块插在质感卡后、【写作/续写指令】前；空块逐字节不变。
  - `_prepare_generation`（同步/流式初稿共用）：注入块，trace 存 `ctx["_authorial_context"]`；`_assemble_quality` 写 `quality["authorial_context"]`；`Generation.prompt_json` 含块。
  - `_build_generation_prompts`（重生成初稿）新增可选 `authorial_context_out`；`regenerate_segment_stream` 把 trace 写 `quality["authorial_context"]`（重生成原不存 prompt_json 的行为未改）。
  - `POST /api/generate-plan`（预检）：同一块进入 `user_prompt`，有生效合约时响应多 `authorial_context`，无生效时不出现该键。
  - 既有硬事实/安全/连续性/伏笔/物品/设定卡/章纲/复述护栏块不裁剪不替换；候选池共用同一 Writer prompt，但候选与仲裁评分未改；自动重写/补全/去 AI 味独立 prompt 未带该块。
- **文案同步**：`AuthorialContractPanel.vue` / `AuthorialProposalChatCards.vue` / `action_catalog.py` / `authoriality` docstring 更新为 Phase B1 语义（软焦点层注入 Writer 初稿/重生成/预检，硬事实优先，不自动改写已有正文，未确认前不生效）。

### 测试与验证

- 后端新增 12 条：`tests/test_authorial_context.py`（软层预算/置顶优先/省略原因/无配额、无合约与仅 proposed 零注入、trace/硬层通道/确定性/只读、`build_user_prompt` 空块逐字节与插入位置、同步/流式生成注入与 prompt/quality 持久化、重生成 prompt builder + `generate-plan` 预检、无合约零变化、硬层标签）。
- 定向回归 110 条通过（`test_authorial_context.py` / `test_authoriality_contract.py` / `test_authorial_shadow.py` / `test_prompt_override_wiring.py` / `test_opening_prompt.py` / `test_prompt_snapshot.py` / `test_regenerate_no_wasted_context.py` / `test_regenerate_style_narrative.py` / `test_action_catalog.py` / `test_registry_whitelist.py` / `test_rag_query_targeted.py` / `test_usage_api.py`）。
- 前端：更新 `authorialityContract.test.ts` 新文案断言；`vue-tsc --noEmit` exit 0；全量 `vitest run` **70 files / 601 passed**（10.46s）；`npm run build` exit 0（`✓ built in 10.90s`，114 files / 3,066,320 bytes，构建后已删除 `dist`）。
- 后端全量门禁（隔离 worktree，带入只读 `backend/novel_demo.db` 本地语料 fixture）：XML **tests=6899 failures=0 errors=0 skipped=0**、time=1390.808s（较 Round 9 6887 +12；skipped 0）；XML SHA256 `1d38f287a68dadd5793288a517f60e305ed0a4c7dac7cd3c27b89d6664a5c220`；日志 20,242 bytes / SHA256 `bebb93401f13125d38b55ec5ddb1f2d8776b0729b807c0035266dcb95d971244`。
- 本轮新增真实模型调用 **0 次**；未运行真实模型 A/B 或人工盲评；真实库 `backend/novel_dev.db` 未触碰。

### 边界与未完成

- **仅 Writer 软层**：规划 Agent（`plot_design`/`scene_rehearsal`/`literary_editor.prepare`）与候选/匿名选稿评分未注入或修改；`volume`/实际场景细分/`expires_when` 解析仍未做；硬层 trace 为通道级。
- **改写保护未做**：触发自动重写/补全/压缩/去 AI 味后使用独立 prompt，不携带该块；偏爱段落保护与改写后退化恢复仍归 Phase D。
- **未证明质量提升**：无真实模型 A/B、无人工盲评、无 shadow 阈值校准；下一步建议先做无预算的规划/改写链路核对，再按 2 臂 × ≥8 章 × 2 次初稿的样量报预算（约 0.2–0.4M tokens 级，运行前另报上限），再决定 Phase B2/C/D。

## 作者性合约（P0）+ 五项高精度 Shadow 指标（2026-12-27，未发版）

### 新增

- **作者确认的轻量作者性合约**（`backend/app/authoriality/contract.py`、`backend/app/routers/authoriality.py`、`models.AuthorialContract`、`main.py`）：
  - 新表 `authorial_contracts`（每项目一行；新表由 `Base.metadata.create_all` 自动建，不改既有表、不写真实库；项目删除时由既有反射清理自动带走）。
  - 条目字段：`id` / `kind`（`scene_priority/obsession/silence/underwrite/pov_notice/pov_ignore/pov_misread`）/ `text` / `source:author|agent` / `status:proposed|confirmed|pinned|retired` / `scope:book|volume|chapter|scene` + `scope_ref` / `confidence` / `expires_when` / `evidence[]` / 审计时间与 `decided_by`。作者条目 `confidence=1.0`；Agent 提议必须带 confidence 与 ≥1 条 evidence；拒绝控制字符/U+FFFD；容量 80 总条 / 50 活跃 / 20 待确认；同 kind+text+scope 去重。
  - **所有权**：Agent 只能写 `source=agent,status=proposed`（REST `/proposals` 或工具），`StrictRequest` 拒绝伪造 `source/status`；只有作者接口能确认/置顶/停用/恢复/改章节策略；确认后 `source` 仍保留 `agent`。作者写操作全部带 `expected_revision`，过期 409，未知字段/越界 422，项目/条目不存在 404。
  - 逐章策略：`chapter_role`（normal/setup/transition/aftermath/quiet/build_up/climax/finale）、`closure_level`（none/low/medium/high）、`linger_budget` 0–1、`focus_count` 1–3；各角色默认建议不同（安静章允许 none / 低预算，高潮/终章才高收束），均为可改建议、不是每章配额。`effective` 只投影当前章适用的 confirmed/pinned 条目（book/chapter/scene 前缀；volume 暂存但不解析）与章节策略。
  - API：`GET /api/projects/{id}/authorial-contract?chapter=N`、`POST .../entries`、`POST .../proposals`、`POST .../entries/{entry_id}/decision`、`PUT .../chapters/{chapter}`。
- **助手提议与作者确认入口**：
  - 助手工具 `get_authorial_contract`（只读）与 `propose_authorial_contract`（只追加 proposed 候选；不含 source/status 等作者字段）进入 `ALLOWED_READ_ONLY_TOOLS`、动作目录（`authorial_contract_read` / `authorial_contract_propose`）与 `model_tool_names()`；返回 `added/skipped/revision/pending_count/note`，不能确认/置顶/停用/改章节策略。
  - `AuthorialProposalChatCards.vue`（挂在 `AssistantWorkspace` 工具结果后）：本轮有 `propose_authorial_contract` 的 `added[]` 才渲染，显示 Agent 来源、状态、置信度与证据；作者点「确认并启用」→ 取最新合约 revision → 调作者 decision 接口；确认后来源仍为 Agent、状态作者已确认；失败/409 显示错误且不误标。普通对话不出现。
  - `AuthorialContractPanel.vue`（项目设置第 1 步）：条目列表（来源/状态/作用域/置信度/失效条件/证据）、确认/置顶/取消置顶/停用/恢复按钮、作者新增条目表单、逐章策略表单；`ProjectWorkspace` 接入。旧后端 404 温和降级、网络错误可重试。明示 P0 只保存与展示，不注入生成、不改正文。
- **五项高精度 Shadow 指标**（`backend/app/authoriality/shadow.py`；`GET /api/projects/{id}/authorial-shadow?generation_id=...`，省略取最新非空正文；`AuthorialShadowReport.vue` 挂在阅读区 `DeslopReport` 后，默认折叠）：
  1. `recap_restatement` 前情重述：最近 ≤3 个前序章 10-gram 覆盖（≥12 字连续或 ≥14 字且覆盖 ≥35%）+ `replay_guard.scene_replay_check`；`value=重述叙述句字符/全章叙述句字符`；排除对白占比 ≥50% 句子。
  2. `setting_label_repetition` 设定标签复读：从 `plot_bible.characters` 与启用 `StoryCard` 静态设定字段抽 3–28 字标签（≤160，排除示例台词/动态事实）；命中需「标签 + 断言/解释线索 + 前 5 章已出现或本章第 2 次起」，首次出场单次不判。
  3. `ending_summary_uplift` 章末总结/升华：只检查最后 2 个自然段、正文 ≥120 字；复用 `ai_flavor_catalog` 段尾升华/判断词与 `narrative_signals` 主题明示词，覆盖未来/命运式收尾与明示论点收尾；最后叙述句命中或 ≥2 句命中 → flagged。
  4. `rhythm_uniformity` 段落/句长均匀度：复用 `features.extract` 句长 CV 与 `ai_flavor_catalog._paragraph_cv`；要求 ≥20 句、≥5 个 ≥10 字段、对白占比 <55%；`sentence_cv<0.35` 且 `paragraph_cv<0.28` 才 watch，更严格阈值 flagged；仅结构提示。
  5. `pov_exposition` 视角越界/全知解释：只收明确全知/预知/命运口吻（`不知道的是/殊不知/谁也没想到/多年以后/宿命注定` 等，不纳入一般心理描写与「与此同时」），并检查已确认/置顶本章适用的 `pov_notice` 字面覆盖；同义改写可能误报，锚点缺失置信度仅 0.45；`pov_ignore/pov_misread` 语义不自动判。
  - 每条指标固定输出：稳定 `id`、`status`（clear/watch/flagged/insufficient_data）、`value`、`confidence`、`needs_human_confirmation`、`summary`、`evidence[]`（稳定 `ev_` ID、原文 quote、位置、说明；合约锚点标 `source="contract_anchor"`）、`exemptions[]`、`suggestion`、`signals`、`notes`；顶层 `mode="shadow"`、`blocking=false`、`disclaimer`。`watch/flagged` 必须人工确认；`insufficient_data` 不硬判（短章/对白密集/无前序/无标签等）。
  - **只读、不阻断、不自动改写**：GET 不写 generation/合约、不创建缺失合约行、不调用模型；报告组件无应用/返修/改写按钮；404/旧接口静默不渲染。

### 测试与验证

- 后端新增 26 条：`tests/test_authoriality_contract.py` 13 条 + `tests/test_authorial_shadow.py` 13 条（所有权/来源/CAS/作用域/章节策略/去重容量/工具权限与对话确认；五项指标正反例/确定性/只读 API/404/跨项目隔离）。前端新增 13 条：`authorialityContract.test.ts` 5 + `authorialShadowReport.test.ts` 4 + `authorialProposalChatCards.test.ts` 4。
- 定向回归：`test_registry_whitelist` / `test_action_catalog` / `test_assistant_readonly` / `test_assistant_agent_tools` / `test_eval_board` / `test_assistant_chat_stream_cards` / `test_dimension_discovery` / `test_registry_invoke_whitelist` 等通过。
- 后端全量门禁（隔离 worktree，全新临时 DB/临时目录）：XML **tests=6887 failures=0 errors=0 skipped=2**、time=1378.387s（6,885 条执行通过；2 条为隔离 worktree 缺少不入库本地语料 fixture 的环境跳过——`test_beat::test_on_real_reference_book_slots_are_few` 与 `test_era_dimension::test_no_false_positive_on_local_corpus`；用本机只读 `backend/novel_demo.db` 在同一 worktree 单独复跑这 2 条 → 2 passed，非代码失败）；XML SHA256 `68d60d445aeb45767ab6a5715c7bc11c1bcb6ec8133e1f04a19b480121fa4042`；日志 21,376 bytes / SHA256 `395f36b9073cd099f7b4c1b240caf163e02b1a8444e20e9da3d3c99bd1a4bf1a`。
- 前端：`vue-tsc --noEmit` exit 0；`vitest run` **70 files / 601 passed**（复核 9.87s；+3 files/+13 tests）；`npm run build` exit 0（`✓ built in 10.30s`，114 files / 3,066,166 bytes，构建后已删除 `dist`）。
- 本轮新增真实模型调用 **0 次**；未运行真实模型 A/B；真实库 `backend/novel_dev.db` 未触碰。

### 边界与未完成

- P0 只交付合约读写/投影与只读影子测量：**未把合约注入 Writer/规划/候选/文学仲裁提示词**，未启用 Creative Spark，未改 `literary_editor.py`/`deslop_guard.py`/生成默认行为；不宣称已提升正文“人味”。
- 阈值是保守起点，待人工盲评/参考语料校准；shadow 信号不等于 AI 作者身份，可能是有意写法（回环/反讽/对白推动/评书体等），必须人工确认，不自动返修。
- 语义指标（旧意象新义、对白关系变化、闲笔偏爱、故意留白）仍不自动判；`pov_exposition` 仅查明确全知线索与已确认 `pov_notice` 字面覆盖；volume 作用域仅保存展示、`effective` 暂不解析；正文跨多章时策略键暂取首个章号。
- 对话内提议卡依赖当轮 `tool_results`，不写入聊天历史；刷新后可在项目设置「作者性合约」继续确认/置顶/停用。
- 未用真实模型验证助手工具选用/提议质量、未做真实浏览器 E2E 与人工盲评；后续按规格 Phase B（硬/软分层注入 + prompt trace）→ C（文学仲裁增量 + continuity 硬门槛）→ D（重点场景 Creative Spark + 偏爱保护）推进，真实模型预算另报批。

## 深规划审校续跑提示 + 整份文本提案编码/差异校验 + 工具未启用明示（2026-12-27，未发版）

### 修复

- **深规划逐线审校失败窗口：原因可见、续跑有据**（`story_plan_pipeline.py` / `story_plan.py` / `StoryPlanView.vue`）：
  - 逐线审校失败时不再只写 `None`，持久化 `{phase, attempts, code, error}`；成功清除旧错。续跑只重试未完成窗口（已完成跳过），重试会把上次结构失败原因注入上下文，并像 `_call` 一样对 provider 套 `_TransientRetryProvider` 处理连接瞬断。
  - 引文证据匹配新增 `_evidence_quote_in_text`：忽略空白、中英文引号/冒号/逗号/分号/感叹问号等常见等价标点与末尾句号，仍要求 ≥6 字且为原文连续子串，不接受转述；用于逐线 `quote`/`basis_quote` 与广域分章审阅。
  - 停在「待处理审校」时任务 error 改为具体窗口/最近失败原因，并说明续跑只重试未完成项；`GET /story-room/deep/{id}` 新增 `pending_review`（未完成窗口、计数、作者建议数等，仅 failed 返回）；候选 turn 的 `planning_pipeline` 新增 `blueprint_unchecked_windows`。前端进度区与分章复核区列出窗口标签、失败原因、尝试次数与续跑范围；resume 开始时清掉上一轮旧明细，成功后 `pending_review` 为 null。
- **整份文本提案的编码与差异闸门**（`agents/proposals.py` / `pending_actions.py` / `chat_cards.py` / `registry.py`）：
  - 新增 `encoding_issues` / `ensure_encoding_clean`：拒绝 U+FFFD、不可见控制字符、未配对代理项；`fact_resolution` 在创建/批准/应用时对原文与解析后的规范 JSON 双重检查，拦截 `\ufffd` ASCII 转义绕过（422，不落提案/不写业务表）。`approve_proposal` 对历史 pending 乱码行也拒绝。
  - 新增 `describe_proposal_change` / `json_change_paths`：整份剧情圣经按 JSON 字段路径列出改动数（如「改动 1 处字段：characters[0].motivation」），整段正文按原/新字数与增删字数给摘要；卡片 detail 增加 `diff_summary`（JSON 修订另有 `changed_fields`），前端卡片展示「差异校验/改动字段数」。
  - 新增 `build_text_edit_proposal_action` 编码/JSON 校验与 `before_text` 差异摘要；`propose_text_edit`/`propose_text_fix` 读取目标原文（取不到时仍可起草，不阻断旧行为）。
  - `build_bible_edit_card`（【写设定】整份剧情圣经卡）：value 与 `after_text` 均须编码干净，deepcopy 后 JSON 差异必须**恰好只有** `characters[i].<field>` 一个路径，否则不出卡；合格卡带 `diff_summary`。
- **工具轮降级 / 未调用工具时明示「本次未启用工具」**（`routers/assistant.py` / `AssistantWorkspace.vue` / `assistantDisplay.ts`）：
  - `/assistant/chat/stream` 的 `done` 新增 `tool_fallback_reason`：工具轮普通异常时说明工具轮调用失败（安全截断原因）；需要工具但模型未调用（无 trace/results）时说明未调用；有工具结果/调用时不误报。`steps` 增加「工具状态 · 本次未启用工具」。
  - 回答模型收到同一事实（user 上下文 + system prompt）：本轮未启用工具，禁止声称已提卡/已调用工具/已提交待确认卡/「这就给你出卡」，只能说明无法提卡并建议重试。
  - 助手消息在 done 后显示 `.tool-off-notice`（`data-testid="tool-off-notice"`）：「本次未启用工具：<原因>。涉及改设定、改章纲或写操作的请求本次不会生成待确认卡，请稍后重试。」旧后端缺字段不渲染。

### 测试与验证

- 后端新增/补充 **+13 条**：`test_text_proposal_guard.py` 8 条（编码/转义绕过/卡片 diff/写设定卡防篡改/创建与批准 422 且零写入）；`test_story_plan_pipeline.py` +2（失败窗口原因持久化与续跑清除、引文归一化）；`test_story_plan.py` +1（路由 pending_review/error/续跑清空）；`test_assistant_chat_stream_cards.py` +2（工具轮失败明示与模型约束、无调用提示、不误报）。
- 前端新增 **+2 条**：`assistantDisplay.test.ts`（`toolFallbackNoticeText`）与 `storyPlan.test.ts`（待处理审校窗口与续跑范围 UI）。
- 全量门禁与构建（2026-12-27，隔离环境）：全量 pytest XML **tests=6861 failures=0 errors=0 skipped=0**、time=1046.384s（较上轮 6848 +13；XML SHA256 `381dedb2671efd502716efcd606dad332acd69a294f74414924bd1f896971bf6`，`D:/Temp/gate-20261227-fixes-r8b2.xml`）；`npx vue-tsc --noEmit` exit 0；`npx vitest run` **67 文件 / 588 passed**（+2，9.08s）；`npm run build` exit 0（`✓ built in 13.81s`，114 files / 2.89 MB，构建后清理 dist）。
- 定向回归：`tests/test_story_plan*.py`、`tests/test_story_web_pipeline.py`、`tests/test_blueprint_repair.py`、`tests/test_outline_proposal*.py`、`tests/test_assistant*.py`、`tests/test_action_proposals.py`、`tests/test_pending_operations.py`、`tests/test_qa_core3*.py` 等 37 文件通过；前端全量 vitest 通过。

### 更正与边界

- **对 R7 报告的更正**：Round 7 里 plot_bible 提案 `after_text` 出现的 4 处 U+FFFD，经复盘更可能是验收脚本 `assistant_probe.py` 按 2048 字节分块后逐块 `utf-8/replace` 解码造成的客户端损坏；服务端 `build_bible_edit_card` 只做 deepcopy + 单字段替换 + `json.dumps`，不会随机改坏其它字段。本轮服务端校验是防御性加固，不应被当作已复现服务端乱码 bug 的证据。
- 未在修后重新用真实 DeepSeek 跑完整深规划；真实窗口是否在 3 次内通过仍取决于模型输出，但现在失败原因可见、续跑带提示并更宽容。工具提示仅在流式 done 后展示；`/qa` 同步路径复用既有 `tool_fallback_reason`，未新增独立提示条。R7 发现的 OpenCode Go 工具轮连接重置/流式不稳定属上游问题，本轮未改。

## OpenCode Go 思考档位默认调整 + DeepSeek Flash 真实补测（2026-12-27，未发版）

### 变更

- **OpenCode Go 默认关思考**：`thinking_models.py` 中 `opencode-go / deepseek-v4.1-flash` 从「未验证、无开关」升级为已实测 `THINK_OFF_CAPABLE`（`levels=("off","default")`，实测记录写入表）；新增 `DEFAULT_THINKING_BY_PROVIDER={"opencode-go":"off"}` 与 `default_thinking_for()`，`config.effective_thinking()` 未显式配置时按渠道取默认（其它渠道仍 `high`）；`thinking_control_for()` 新增 `default` 字段供前端换渠道回填。显式保存的 `off/default/high/...` 仍优先于默认。
- **修复模型设置里思考档/预算地板保存不生效**：`LlmSettings.onSave` 此前漏传 `thinking` / `budget_floor`；新增 `roleSavePayloadToConfigIn()` 统一转换并保留两者。`RoleModelPanel` 的思考档位/说明改为按当前表单渠道+模型取 `thinking_options`，换渠道时默认档取该渠道 `default`（OpenCode Go → 关，不再硬编码 high）；标签补全（关/低/中/高/极高/最高/渠道默认）。
- **对话框内快捷切换思考档**：新增 `ThinkingQuickSelect.vue`，接入助手对话框页头（`role=assistant`）与写作面板操作栏（`role=writer`）。仅当当前角色 `thinking_control.mode!="none"` 时渲染；选项来自后端契约；保存 `PUT /api/settings/llm {role, provider, model, thinking}` 并刷新；失败显示「档位未保存」并回拉真实值；旧 mock 缺 API 时静默不渲染；窄屏（≤760px）隐藏快捷控件仍可在模型设置切换。
- **测试**：更新 `test_thinking_models.py` / `test_thinking_setting.py` / `test_settings_roles.py`（OpenCode Go 默认 off、可关、`default` 映射、显式档优先、角色块叶子控件）；新增 `frontend/tests/vitest/llmThinking.test.ts` 9 条（标签/选项/回填/保存载荷、设置面板切渠道默认、快捷开关保存/失败/旧 mock 降级）。

### 真实模型验收（OpenCode Go `deepseek-v4.1-flash`，隔离库，非真实库）

- **向导 → 整体大纲**：真实 DeepSeek 驱动向导 12 个回答完成（`session.status=committed, result.stage=outline`），生成 7 段剧情圣经（synopsis/direction/conflicts/characters/relationships/foreshadowing/background）、4 个角色、4 条关系；细节见 `docs/QA-real-model-deepseek-r2-2026-12-27.md`。逐章章纲/ story-room 深规划未跑。
- **文风蒸馏**：30 章自造原创语料上传（novel_id=1）→ `fast` 档真实蒸馏 **54.3s 成功**（6/6 片、failed_chunks=0、136 规则、12 条入档 + 4 禁用项、11 维、无错误）。真实调用 102 次 / 142,707 tokens（成本与并发需关注）。
- **去 AI 味**：普通生成命中 0 条（hits=0，正确跳过不硬改；rerun applied=false）；AI 腔指令触发样本 hits=2，rewrite 模式真实改写 **1 轮**（before 10 → after 5 分，1079→1071 字，p_gaze 4 处 + p_simile_word 1 处），正文落库。
- **助手提案**：真实对话 SSE 第 1 次只在文字里写提案（`pending_actions=[]`，工具调用稳定性问题）；第 2 次明确要求调工具后产出 `proposal` 待确认卡（改 plot_bible 老周 motivation）；创建 pending → approve（approved）→ apply（applied，version_id 产生）后剧情圣经真实更新、助手版本快照 +1。
- **Engine Workshop 真实 Agent**：`mode_ui` 提案 `ep-b78457c25a` 由真实 DeepSeek `AgentEditRunner` 一次通过：**48.29s → pending_review**；改动 `frontend/src/api/modePacks.ts` + 新 `engineWorkshop_ep_b78457c25a.test.ts`；**门禁 ok=true**（`vue-tsc` 17,028ms + `vitest` 37 passed，4,581ms）；Agent 用量 1 次 / 4,572 tokens；随后人工拒绝（未应用主工作区）。
- **用量合计**（上述 wizard/蒸馏/去AI味/助手对话/Engine 全部）：136 次调用 / prompt 184,139 + completion 65,968 = **250,107 tokens**（reasoning 0、cached 50,432；全部 `opencodego/deepseek-v4.1-flash`）；按 OpenCode 注释单价估算 list cost ≈ **$0.060–0.067（约 ¥0.43–0.48）**，实际 Go 套餐扣减以平台账单为准。
- **浏览器 UI 验收**：设置页三栏默认「关」；助手改为渠道默认保存后 writer/distiller 不变；助手页头与写作面板快捷开关均真实 PUT/回读生效；7 步 / 3 截图 / 0 console error / 0 page error（`docs/QA-thinking-switch-ui-2026-12-27.json`）。
- **门禁与构建**：全量 pytest XML **tests=6848 failures=0 errors=0 skipped=0**、time=1314.056s（较上轮 +2 条后端用例；SHA256 `a3b56609bef5fa813769a9f209e94f542fce54ae26139107bfe3c085d1f9cf7b`）；`npx vue-tsc --noEmit` exit 0；`npx vitest run` **67 文件 / 586 passed**（新增 `llmThinking.test.ts` 9 条）；`npm run build` exit 0（`✓ built in 8.79s`，114 files / 2.89 MB，构建后清理 dist）。

### 边界

- 篇幅问题按用户决定不修复；DeepSeek 仍会超出字数目标（短篇仅告警接受）。
- 未做：story-room 全书总纲深规划与逐章章纲真实模型生成、Engine Workshop 真实 Agent 提案的批准应用（本轮仅拒绝）、Engine 其它任务类型真实 Agent、助手提案的逐卡质量评测、MiniMax/OpenRouter 对照、Docker 一键启动、真实作者验收。

## 许可证切换为 MIT（2026-12-27，未发版）

### 变更

- 根 `LICENSE` 由专有许可（保留所有权利 + 单独授权）切换为标准 **MIT License**，版权行为 `Copyright (c) 2026 AI Novel Generator authors`：可自由使用、复制、修改、合并、发布、分发、再许可和/或销售，仅需保留版权声明与许可声明；软件仍按「现状」提供、无担保。
- 同步更新 `docs/LEGAL.md`：许可范围改为 MIT（明确不授予商标/品牌权、第三方依赖与模型渠道条款独立、贡献按 MIT inbound=outbound 并建议 DCO）；保留数据落盘与出网清单、无遥测声明；把「为什么不做备案」改写为「开源不等于合规豁免」——自用/私有化与面向不特定公众的公开服务区分，后者仍需按适用规定履行生成式 AI 备案/安全评估、内容审核与标识等义务（非法律意见）。
- `README.md` 末尾新增「许可证」章节；`frontend/package.json` 与 `frontend/package-lock.json` 根包元数据补充 `"license": "MIT"`。第三方依赖许可清单与 `NOTICE`/贡献指南/安全披露文件尚未单独补齐（后续开源发布清单）。

## 创作工坊 · WritingPack 接入写作台日常流程（章节视图页 / 设定面板页 / 写作面板清单，2026-12-27，未发版）

### 新增

- **章节视图、设定面板升级为写作台一等只读页面**：新增 `/projects/:id/chapter-view` 与 `/projects/:id/setting-panel`（共用 `WritingPackSurfaceView.vue`），复用 `GET /api/projects/{pid}/writing-packs/runtime`：章节视图页由启用的 `chapter_view` 写作包声明列并只读真实章纲/草稿/正文字数；设定面板页由启用的 `setting_panel` 写作包渲染真实剧情圣经/人物动机/关系/伏笔/启用中的设定卡。支持多个同类启用包、空态（未启用时只看既有编辑入口保持原样）、跨页互链（另一类已启用时显示数量）、刷新/重试、移动端无横向溢出；`WritingPackRenderer` 复用、Vue 插值转义，无新增后端/DB。
- **写作台与章纲页入口**：`ProjectWorkspace` 书头新增「章节视图」「设定面板」两个 ghost 入口（保留 创作工坊/项目设置/开始写；`more-pages` 三条页面入口不变）；`ChapterOutlineView` hero 新增「章节视图（只读）」；`WritingWorkshopView` 运行视图章节/设定 tab 新增「打开章节视图页 / 打开设定面板页」；两份独立页面跨页互链。原路由与旧编辑页一行未改。
- **写作工作流清单进入写作面板**：`WritingPanel.vue`（写作台与助手共用的写作抽屉）在段切换栏下新增可折叠「写作包检查清单」——`WritingPackGuide` 新增 `collapsible` 模式（原生 `<details>`，默认收起，摘要显示包数/包名；展开后步骤清单限高 190px 内部滚动），数据自取启用的工作流包 runtime；只读对照，不参与生成判定、不改提示词/工序链/正文。无启用工作流包时节点整个不渲染（旧界面不变）；API 失败/旧 mock 缺方法静默降级。助手右栏默认完整卡保持不变。
- **验证**：`vue-tsc --noEmit` exit 0；`vitest` **66 文件 / 577 passed**（新增 `writingPackSurfaceView.test.ts` 4 条 + `writingPackGuide.test.ts` +2 条）；隔离预览真实浏览器 E2E **12 步 / 7 截图 / 0 console/page error**：入口 → 空态 → 启用三内置 → 从章纲页进章节视图页（真实雨夜渡口 3 章表）→ 跨页设定面板页（阿澄/老周/关系/伏笔/3 设定卡）→ 助手「更多→写作面板」打开 `WritingPanel` 验证默认收起/展开清单（`scrollHeight 415 / clientHeight 190`）→ 工坊运行视图跳独立页 → 停用章节/工作流后章节页空、设定页仍在、写作面板清单节点消失 → 刷新持久化/移动端 390 无溢出 → 预览 DB 逐字段快照一致（只读）/内置声明不变/默认目录未触碰。全量 pytest 门禁 XML：**tests=6846 failures=0 errors=0 skipped=0**（1302.461s，与 Round 4 同口径）；生产构建 exit 0（`✓ built in 8.94s`，114 files / 2.88 MB，构建后清理 dist）。

### 边界与未完成

- WritingPack 仍为只读声明式：独立页面与写作面板清单不写正文/章纲/设定/数据库，不改提示词/生成/工序链，不替换既有写作台编辑与项目设置抽屉。写作面板 E2E 走助手「更多→写作面板」只看模式（写作台 `开始写第一段` 为 continue 模式会自动触发生成；预览库无草稿时既有写前检查返回 409，与本轮改动无关、未修改）；真实助手模型未调用。

## 创作工坊 · 把「包 + 工坊」推广到写作（WritingPack v1，2026-12-27，未发版）

### 新增

- **WritingPack v1 协议 + 创作工坊**（`backend/app/writing_packs/`、`/api/writing-packs/*`、`/projects/:id/writing-workshop`）：把文游「包 + 工坊」的治理范式推广到写作侧，先落地三类**只读声明式写作包**：`workflow`（写作工作流步骤+检查清单）、`chapter_view`（只读章节视图列配置）、`setting_panel`（只读设定面板分组）。包只能引用白名单数据源/字段/版式（`extra=forbid`，无任意公式/HTML/脚本，不写数据库、不改提示词与既有生成/章纲/设定管线）；未启用时旧界面与旧行为完全不变。
- **自然语言生成 / 修改写作包 + 校验预览自检**：新增「创作工坊」页与 API；用一句需求生成或修改完整 JSON 写作包（真实助手模型走 JSON + 校验/样例预览失败回灌修复循环，FakeProvider 单测覆盖；未配置模型时用离线示范模板并明确标注「未调用真实模型」，不支持的需求明确失败）。生成/编辑后必须通过 `validate_pack_dict` + 中性样例预览自检；编辑内置模板自动 fork 自定义副本（内置声明不变）；编辑自定义包 revision+1 并重置启用状态；`base_revision` CAS 防覆盖。离线编辑示范支持给工作流追加检查项（`「」`/冒号写法），其他修改提示配置助手模型。
- **三块真实作品数据只读运行视图**：`GET /api/projects/{pid}/writing-packs/runtime` 只读读取当前项目 `Project/StoryCard/ChapterDraft/Generation` 数据，按已启用写作包渲染：① 写作工作流清单（可同时展示多个启用包）；② 章节视图（章名/章纲摘要/已列章纲/已写正文/正文+草稿字数，章数取章纲、草稿、正文覆盖并集，兼容字符串/字典章纲与 JSON 字符串字段）；③ 设定面板（故事梗概、人物 role/motivation、关系、待回收伏笔、启用中的设定卡；按 `max_items` 截断并显示空态）。`story_cards` 只含启用卡、按项目隔离；运行视图与校验均为只读。
- **内置三模板**（默认不启用任何项目，需按作品手动启用）：`suspense-workflow`「悬疑三幕工作流」（开篇立约/线索埋设/收束与回收/修订复核，4 步 12 项）、`suspense-chapter-board`「悬疑章板」（5 列章节视图）、`character-motive-panel`「人物动机板」（5 组设定面板）；另可在工坊用离线模板生成自定义副本。启用/停用按项目记录（`enabled_projects`），包与状态只存本地文件目录 `backend/data/writing_packs/`（`writing_pack_dir`，已 `.gitignore`）；内置模板幂等播种，内置声明不被启停改写。
- **前端**：新增 `WritingWorkshopView.vue`（工坊：需求输入、4 个示例、生成/修改、写作包列表、来源/校验/启用徽标、样例预览、生成与修复记录、校验并刷新、启用/停用；运行视图：三类子 tab + 真实作品数据渲染 + 空态 + 只读边界）；通用只读渲染器 `WritingPackRenderer.vue`（Vue 插值转义，不用 `v-html`，`<img onerror>` 只作纯文本）；`ProjectWorkspace` 书头新增「创作工坊」入口；`AssistantContextPanel` 在工序链之前新增 `WritingPackGuide.vue`「写作包清单」（启用中的工作流清单 + 创作工坊链接；无启用工作流包时不渲染，API 失败/旧 mock 缺方法静默降级，旧工序链不受影响）。移动端 390px 无横向溢出。
- **验证**：新增后端 50 条（协议/校验/渲染/离线模板/助手修复循环/存储/启停/API，参数化展开 45+5）、前端 10 条；定向回归 138 passed（写作包 50 + ModePack/旧文游局 88）；前端 `vue-tsc` exit 0、`vitest` 65 文件 / 571 passed、`npm run build` exit 0（109 files，构建后清理 dist）；全量 pytest 门禁 XML：**tests=6846 failures=0 errors=0 skipped=0**（1308.725s，6796 + 新增 50）；隔离预览真实浏览器 E2E 13 步 / 11 截图 / 0 console/page error：写作台入口 → 启用三内置模板 → 运行视图渲染真实作品数据（雨夜渡口 3 章章纲、阿澄/老周动机关系、2 伏笔、3 设定卡）→ 离线生成定制设定面板并校验启用（运行视图 2 张设定面板）→ 修改内置工作流 fork（内置不变、新检查项进入助手右栏清单）→ 停用后助手清单消失且旧工序链仍在 → 刷新持久化/移动端无溢出/项目 DB 逐字段快照前后一致（只读）/内置声明不变/默认目录未触碰。

### 边界与未完成

- 本轮是「包 + 工坊」推广到写作的**第一块**：新增只读运行视图与助手工作流清单，**未**替换既有写作台章节编辑/项目设置抽屉，也**未**让写作包参与生成/提示词或修改正文/章纲/设定数据；未做真实模型生成写作包的 E2E；无导入导出/删除/迁移/搜索。整体持久目标仍未完成。

## 模式工坊 · 第三阶段 引擎工坊（2026-12-27，未发版）

### 新增

- **受限引擎工坊（`/api/engine-workshop/*` + `/projects/:id/engine-workshop`）**：只接受三类受限任务——补运行时原语（`runtime_primitive`）、修模式 UI（`mode_ui`）、加通用状态类型（`state_type`）。任务只能修改各自白名单内的已有源文件，并且必须新增符合命名规则的定向测试（后端 `tests/test_engine_workshop_*.py`、前端 `frontend/tests/vitest/engineWorkshop*.test.ts`）；禁止改已有测试、DB、`models.py`/`db.py`、认证/密钥、CI、依赖或真实 ModePack 数据。提案走 `draft → running → pending_review → approved | rejected` 状态机（失败可重试、草稿/失败可放弃），所有运行/批准/拒绝/放弃都带 revision CAS，非法迁移返回 409。
- **隔离 worktree + 不触碰用户工作区的基线快照**：运行时用临时 `GIT_INDEX_FILE` + `read-tree`/`add -A`/`write-tree`/`commit-tree` 为当前工作区（含未提交改动与未跟踪未忽略文件）生成悬空基线 commit，再 `git worktree add --detach` 到被忽略的运行数据目录；用户 HEAD、index、暂存区与工作文件完全不变（测试断言 index 哈希/HEAD/status 前后一致）。执行器只在 worktree 内按受限 `find/replace` 编辑；`AgentEditRunner` 调用配置的助手模型并要求输出 JSON edits（未配置模型时明确失败，不伪装成功）；`DemoSqrtRunner` 为 `runtime_primitive` 提供不调用模型的 sqrt 示例，真实修改表达式 DSL 与 schema 并新增 8 条定向 pytest。无论通过、失败还是异常，worktree 与门禁临时目录都会清理。
- **真实门禁**：后端在 worktree 内用独立临时 `DATABASE_URL` / `MODE_PACK_DIR` / `PYTEST_DEBUG_TEMPROOT` 跑真实 pytest（ModePack、ModePack API、旧文游局回归 + 新增定向测试），后端失败不会被任何执行器文本覆盖；前端在 worktree 内（临时 node_modules 目录链接）跑真实 `vue-tsc --noEmit` 与相关 Vitest。门禁结果与失败尾部输出会保存并脱敏绝对路径；门禁失败/执行器失败/异常一律 `failed`，不可批准。
- **人工审批与安全应用**：门禁通过只进入 `pending_review`；批准前基地工作区保持原样。批准时重新复核白名单变更集、逐文件校验运行前记录的基线 sha256，再用 `git apply --check` → `git apply` 写入工作树；若任何文件在提案生成后被修改/创建则返回 409、不写任何文件并保留待审批。**批准不 `git add`、不 commit、不 push、不触碰真实数据库**；拒绝/放弃不改工作区。提案记录（`backend/data/engine_workshop/proposals/`，已忽略）不含绝对 worktree/gate 路径。
- **引擎工坊前端**：新页面 `/projects/:id/engine-workshop`，入口位于模式工坊英雄区「引擎工坊」；提供三类任务说明/白名单/门禁域、助手模型或离线演示执行器选择、`target_file` 选择、示例需求、创建并运行、按状态筛选的提案队列、待审批/已批准/已拒绝/失败/已放弃徽标、变更文件列表、diff 只读预览、门禁检查项与可展开尾部输出、批准/拒绝/放弃的二次确认（批准可填备注、拒绝必填理由、明确不暂存/不 commit/不 push）、审计记录、错误与冲突展示；桌面与 390px 移动端均可用。`App.vue` / `ProjectNav.vue` 将新路由归入「文游」，旧路由与旧页面行为不变。
- **验证**：新增后端 21 条（服务/git 隔离/执行器 17 + API 4）、前端 7 条；定向回归 109 passed；前端 63 文件 / 561 条通过、`vue-tsc` 0、`npm run build` exit 0（107 files，构建后清理 dist）；全量 pytest 门禁 XML：**tests=6796 failures=0 errors=0 skipped=0**（1297.425s，6775 + 新增 21）；隔离预览真实浏览器 E2E 9 步 / 10 截图、0 console/page error：离线演示创建两条 sqrt 提案 → 真实 worktree + 真实 pytest 门禁（96 passed，64.55s）→ 两条均待审批（沙箱未改）→ 批准一条（沙箱仅 3 文件变更、HEAD 不变、暂存区为空、新原语实际求值 `sqrt(9)=3.0` 且负数报可读错误）→ 拒绝另一条（其文件未应用）→ 刷新持久化/移动端无横向溢出/真实工作区 HEAD、文件哈希与 status 不变。另用临时 worktree 的示例 `mode_ui` 补丁人工核验真实前端门禁（`vue-tsc` 通过、`vitest` 33 passed），不纳入依赖 `node_modules` 的全量自动门禁。

### 边界与未完成

- 本轮只完成**受限版**第三阶段；持久目标中「把同一套包 + 工坊推广到写作工作流、章节视图、设定面板」尚未开始，整体目标仍未完成。
- **真实模型驱动引擎任务未做真实 E2E**：未配置/未调用计费模型；`mode_ui` / `state_type` 由助手模型执行器支持且未配置时明确失败，产品内离线演示仅覆盖 `runtime_primitive` 的 sqrt 示例；`state_type` 未有独立真实门禁运行记录。
- 批准后不自动 commit/push、不自动暂存、不在真实主工作区自动重跑整仓门禁；E2E 的批准只发生在沙箱基线仓库，真实主工作区未应用演示补丁。无 queued/运行中取消、多进程锁、依赖自动安装、任意脚本/网络/文件访问或新建源文件能力。

## 模式工坊 · 第二阶段 扩展钩子（2026-12-27，未发版）

### 新增

- **ModePack v2 协议 + 权限声明**：在 v1 基础上增加 `permissions`（默认全关闭）、`panels`、`hooks`；`scripts` / `network` / `filesystem` 一律不允许授予（必须为 false，填 true 校验拒绝），`custom_panels` / `rule_hooks` 需显式为 true 才能使用对应扩展。内置修仙包升级为 v2，带 2 个声明式自定义面板（道途总览 / 身心状态），未授权规则钩子与任何脚本/网络/文件能力。
- **声明式自定义面板**：`panels` 只选属性/派生指标（1–8 个）与版式（`cards` / `bars`），不写 HTML/模板/脚本；引擎快照返回由当前账本实时计算的只读面板值（含派生与比例），工坊预览基础初值与派生公式，`PackStageView` 通用渲染（桌面/移动端），旧包/旧存档无面板时保持原样。
- **局部规则钩子（受限 DSL，不是任意脚本）**：`hooks` 在每次行动的动作效果与结果分支结算后、结局判定前，按声明顺序各求值一次；`when` 为安全公式，为真则应用 1–4 条受限效果（只能改基础属性并按边界 clamp）；触发记录写入事件 `triggers`、事件文本、写作投影与日志，可参与结局判定；最多 8 条，不递归、不循环。离线魔道扩展示例新增「魔性侵蚀」钩子（魔道值 ≥ 30 时心魔 +2）并更新自定义面板。
- **版本迁移 v1 → v2**：新增 `migrations.py`（确定性、无副作用、拒绝未知/未来/缺失版本）；旧 `mode-pack.v1` 包在校验/导入/读取时自动迁移为 v2，仅补默认安全权限，不改数值与规则；读取旧记录/旧局快照只在内存迁移，不重写历史文件，旧文游存档继续可读可行动；未知版本返回可读校验错误。
- **模式包导入导出**：`GET /api/mode-packs/{id}/export` 导出 `mode-pack-export.v1` 信封（仅规则包 + 最小来源，附件下载；不含存档/路径/内部记录/密钥）；`POST /api/mode-packs/import` 接受导出信封或裸包，强制 96 KB 上限、再次校验 + 自动模拟，一律存为草稿（不自动启用）；id/名称冲突自动另存副本不覆盖已有包，来源与迁移信息写入生成记录。工坊 UI 新增「导入 JSON」「导出 JSON」，展示迁移/副本提示、导入来源与原版本；非法 JSON、校验失败、版本过新均有可读错误且不改动已有包。
- **安全与验证**：导入只当数据处理、不执行任何脚本/外链/路径；写端点沿用同源保护；权限校验、面板指标绑定、钩子目标/公式校验均覆盖正反例；后端新增 20 条测试、前端新增 7 条；隔离预览完成真实 `exportModePack` 下载 → 改包导入（带面板+钩子）→ 启用 → 行动触发钩子 → 投影含触发；并将第一阶段 v1 存档复制到新环境实际打开、行动成功验证线上迁移。

### 边界与未完成

- 本轮完成第二阶段（扩展钩子）；**第三阶段隔离 worktree 引擎工坊、以及向写作工作流/章节视图/设定面板推广尚未开始**。整体持久目标仍未完成。
- 「局部公式/脚本」以安全 DSL 条件 + 受限效果钩子实现，**不是图灵完备或任意代码脚本**；`scripts`/`network`/`filesystem` 权限被明确拒绝，这是刻意边界，不是遗漏。自定义面板仅 `cards`/`bars` 两种声明式版式，无自由模板/拖拽布局。
- 真实模型仍仅由 FakeProvider 单测覆盖修复流程；本轮预览/导入导出验证均为离线模板与手工构造的导出 JSON，未调用真实计费模型。自动模拟仍不是玩法质量/平衡验证。
- 旧版记录/旧局快照为只读迁移（不回写磁盘）；`store.put_record` 仅在后续显式写入时把对象升级为 v2。若未来出现 v3，需要新增迁移步骤并补「未知版本在列表/导出中的表现」测试。

## 模式工坊 · 第一阶段 MVP（2026-12-27，未发版）

### 新增

- **ModePack v1 协议 + 通用数值模拟运行时**（`backend/app/mode_packs/`）：题材无关的声明式规则包（属性组、20–30 基础属性 + 派生公式、加权动作/分支、回合/时段、结局、写作投影、可选自动玩家优先级）；安全 AST 公式 DSL（无任意代码执行）；确定性数值账本、回合推进、条件/结局判定与通用回合上限兜底；结构化快照与只读「给写作模型的投影」。
- **内置修仙宗门示范模式包**：5 组 24 基础 + 6 派生共 30 项属性、10 个动作（打坐/闭关/冲关/炼丹/历练/宗门任务/参悟/大比/养息/渡劫）、6 个结局；`autoplay` 仅用于自动模拟，不影响玩家操作。
- **Agent 自生成 / 自修复模式包**：自然语言新建或修改 → 输出完整 ModePack JSON → schema/公式/语义校验 → 12 局自动模拟；解析、校验或模拟失败时把具体错误回灌 Agent 重试（默认最多 3 次），全过程记录尝试次数、错误、说明与 token 用量。未配置模型时诚实回退到离线示范模板，并明确标注「未调用真实模型」；离线仅支持修仙示范与「魔道值」示例扩展。
- **工坊 API 与模式包局**：`/api/mode-packs/*` 列表/详情/生成或修改/校验/模拟/启用/停用；`/api/projects/{pid}/pack-play/*` 概览/开局/读档/行动。编辑内置包自动 fork 定制副本；编辑自定义包 revision+1 并回到草稿；旧 revision 不可启用；启用前重新跑完整校验 + 24 局模拟；开局固定规则快照（旧存档不受后续改包影响）；行动 `request_id` 幂等。
- **模式工坊前端**（`/projects/:id/workshop`）：自然语言生成台、模式库、分组属性/派生公式/动作分支/结局/写作投影预览、自动模拟报告（检查项、结局分布、动作覆盖、告警、样例局与投影）、Agent 尝试与校验记录、草稿「校验并启用」/停用/重新模拟；如实标注真实模型 / 离线模板 / 内置来源。
- **通用模式包局舞台**（`/projects/:id/pack-play/:sid` 与 `PackStageView.vue`）：按组显示全部属性与派生值、条件动作可用性与原因、末回合进度、结局横幅、倒序事件日志与数值变化、可复制的写作投影、结束态只读回看与另开一局；支持移动端。
- **文游入口扩展**：`PlayHub` 保留原 4 款游戏与旧局，同时展示已启用自定义模式卡片与模式包局存档（继续/回看/另开），并提供「模式工坊」入口；旧 `/play/:sid`、`TheatreView` 与旧 `/play/sessions` 零改动。

### 边界与未完成

- 本轮只完成第一阶段（L1 声明式 ModePack + 数值运行时 + 生成修复 + 预览/启用 + 文游入口）；第二阶段扩展钩子（自定义面板、脚本/公式扩展、版本迁移、导入导出、权限声明）与第三阶段隔离 worktree 引擎工坊尚未实现。
- 真实模型生成链路仅由 FakeProvider 单元测试覆盖「解析/校验/模拟失败 → 回灌修复 → 通过」；未用真实计费模型跑端到端，本轮预览全为本地离线模板。自动模拟只检验结构健壮性与结局收敛，不证明玩法平衡或文学质量；未验证真实模型对不同题材的生成成功率。
- 无删除/重命名模式包 UI；生成过程为同步请求（无流式进度）；「预览」是规则与模拟报告预览，试玩在启用后经文游入口进入；不改 `models.py` / `db.py`，不触碰真实开发库。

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

## 界面整理（2026-12-27，未发版）

### 变更

- **章纲工作台**：标题导览 + 四项状态概览（已确认 / 缺失 / 正文已写·无章纲 / 超出末章）先行；区间读取与区间状态并排为紧凑工具带；逐章明细改为带状态细条的展开卡；大纲 Agent、全书剧情计划、AI 起草收进可展开抽屉，降低首屏表单噪声。加载、编辑、确认勾选、写入校验与 QA 流程不变。
- **知识图谱工作台**：新增加载导读与只读/当前模块状态胶囊；语料摄取与本书范围并排成状态卡；八个模块改为编号标签段；片段预览增加注入指标卡；空态、列表、提示词与面板层级统一。按标签读取、筛选、关系/告警/抽取/文风审计逻辑不变。
- **文游入口**：角色剧场不再暴露 `scene` / `tavern` 内部键，改为「开一局 · 场景 / 酒馆」中文模式入口；四张游戏卡等高、按钮底对齐。修复移动端项目导航图标把文字顶成两行的问题。
- **窄屏顶栏**：≤760px 改为「项目/工具行 + 主导航行」两层，子页面（文游/助手/章纲/图谱）的「书架 / 写作 / 文游 / 助手」不再被压成竖排；桌面端保持原布局。

### 边界

- 仅前端版式与文案调整，无后端/接口/数据迁移改动；其他旧管理页（角色卡、素材包、模板、力量体系、副本、流派包）本轮只共享项目导航与移动顶栏改动，未逐页重做。知识图谱的密集真实数据态尚未在预览库验证。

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
- **合规物**：根 `LICENSE`（当时为专有许可，保留所有权利 + 单独授权；**2026-12-27 已切换为 MIT，见顶部条目**）、`docs/LEGAL.md`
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
