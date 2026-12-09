# 章纲质检运行手册

本目录是章纲质检的平台能力入口。只处理章纲、人物卡、时间线与标题，不读写小说正文。

## 1. 前置条件

- 在仓库根目录运行，Python 依赖已安装；
- 模型走 `assistant` 角色，默认配置见 `backend/config/providers.yaml`：
  - `provider: zhipu`，`model: glm-4-flash`；
  - `max_tokens: 131072`（由 provider 按模型上限裁剪）；
  - `timeout: 60`，`budget_floor: true`；
  - 可用 `ASSISTANT_*` 环境变量或「模型设置」页覆盖。
- 语义体检与去重计划只调用 `assistant`，不需要写作模型；
- 不要在测试或脚本里直接写 `backend/novel_dev.db`。

## 2. 只读体检（不调模型）

```powershell
python -m backend.tools.outline_qa similarity --project 50
python -m backend.tools.outline_qa timeline --project 50
python -m backend.tools.outline_qa characters --project 50
python -m backend.tools.outline_qa titles --project 50
python -m backend.tools.outline_qa gate --project 50
```

`gate` 退出码：`0=pass`、`1=warn`、`2=block`。要校验前缀不变，加
`--prefix-backup <含 outline 数组的快照.json>`。

## 3. 语义体检（调模型，只读）

```powershell
python -m backend.tools.outline_qa audit --project 50 --from 35 --to 1000 `
  --severity high,medium --cache D:\Temp\project50_audit_cache.json `
  --json D:\Temp\project50_audit.json
```

- 只保留 `high/medium`；分块失败不拖垮整轮；
- `--cache` 按「提示词版本 + 内容哈希」缓存，内容不变不重复调模型；
- 全程只读，不写库。
- 输出与报告会记录模型调用次数、输入/输出 tokens、耗时、缓存命中率。
- API 审计默认缓存到 `backend/backups/outline-qa/cache/project<id>_audit.json`。

**审计 rubric（v3）**：

- 每条问题必须带 `evidence` 原文引用；没有引用的条目直接丢弃；
- `semantic_duplicate / repetitive` 必须引用前后两章的重复动作或决定；
- `timeline` 必须引用两个明确时间锚点，过夜、等待、后章已解释的改口不算；
- `character` 只报同一情境下动机/称呼/关系的直接冲突，新规则揭示不算；
- `plot_hole` 只报同一事实两处直接冲突或本章承诺过的因果未兑现，“前文没有铺垫”不算；
- “提议→受阻→改口”“决定→执行→后果”等正常推进不报；
- 提示词版本已升到 `audit-v3`，旧缓存不会命中。

前端入口：项目 → 章纲页 → 「章纲体检」卡片 → `语义体检`。
对应 API：`POST /api/projects/{id}/outline/qa/audit`，轮询
`GET /api/projects/{id}/outline/qa/jobs/{job_id}`。

## 3.1 成本与停止规则

- 单轮去重硬上限 60 章，超过会被截断到 60；
- 改善率 = 本轮修掉的问题数 / 上一轮问题数（按「章号 + 类型」计）；
- 连续 2 轮改善低于 30% 时建议停止继续自动改写；
- 最新一轮已无问题直接停止；报告不足 3 轮时不误判停止；
- `low` 默认不送模型；审计只请求 `high/medium`。

## 4. 去重（默认 dry-run）

```powershell
python -m backend.tools.outline_qa dedup --project 50 `
  --audit D:\Temp\project50_audit.json `
  --prefix-backup D:\Temp\project50_outline_backup_20261209.json --dry-run
```

确认提案后加 `--apply` 写库：

```powershell
python -m backend.tools.outline_qa dedup --project 50 `
  --audit D:\Temp\project50_audit.json `
  --prefix-backup D:\Temp\project50_outline_backup_20261209.json `
  --apply --keep-backups 20
```

硬约束：只改目标章标题与概要；总章数不变；前缀章逐字不动；写库前自动快照。
前端入口：`生成去重计划` → 审阅 → `应用改写`（会二次确认）。

## 5. 门禁

```powershell
python -m backend.tools.outline_qa gate --project 50
```

- `pass`：可以进入批量写作；
- `warn`：可写，但需人工确认警告项；
- `block`：禁止进入批量写作；
- 未跑语义审计时，`checks.semantic` 显示 `not_run`，不会伪装成通过。

对应 API：`POST /api/projects/{id}/outline/qa/gate`；前端在同卡片点 `运行门禁`。

## 5.1 写作接入

- `POST /api/generate-loop` 开始前自动跑 `prewrite` 门禁；`block` 时返回 409：
  `{"error":"writing_gate_blocked","stage":"prewrite","gate":{...}}`，不烧模型额度；
- 章标签跨过 10 的整数倍时自动跑 `watermark` 门禁，写入
  `plot_bible.outline_qa.last_watermark`；
- 水位检查 `block` 时保留已写章节、停止后续段，响应带 `blocked: true` 与 `watermark`；
- 局部章纲允许从第 N 章开始（如第 43 章），只要求章号连续；
- `POST /api/generate-plan` 返回只读 `writing_gate` 预览，不写库；
- 短篇或没有章纲的项目自动 `skipped`，不会误拦。

## 6. 备份规范

- 目录：`backend/backups/outline-qa/<YYYY-MM-DD>/`；
- 文件名：`project<id>_<prefix>_<timestamp>.json`；
- `prefix`：`before_dedup`、`before_timeline`、`before_restore`；
- 每个项目默认保留最近 20 份，跨日期目录统计；
- CLI 用 `--keep-backups N` 调整，`0` 表示不清理；
- 旧版平铺快照（直接在 `backend/backups/outline-qa/` 下）仍可读取，不自动迁移。

没有实际改动时不会写快照（例如时间线已经是单调递增）。

## 7. 回滚（3 条命令）

```powershell
# 1) 找最近快照
Get-ChildItem backend/backups/outline-qa -Recurse -Filter 'project50_before_*.json' |
  Sort-Object LastWriteTime -Descending | Select-Object -First 5 FullName

# 2) 恢复（去掉 --confirm 可先预演）
python -m backend.tools.outline_qa restore --project 50 --backup <快照.json> --confirm

# 3) 复验
python -m backend.tools.outline_qa gate --project 50
```

恢复前会自动把当前状态再拍一份 `before_restore` 快照，回滚本身也可回滚。

## 8. 常见问题

- **503 / 未配置模型渠道**：检查 `assistant` 的 provider、api_key、base_url、model；
- **审计全部失败**：先看 provider 连通性与 `assistant_timeout`，再重试单块；
- **前缀不一致**：`--prefix-backup` 选错快照。先 `restore` 到该快照，或换与当前章纲匹配的备份；
- **测试库守卫拒绝启动**：显式设置临时库，例如
  `$env:DATABASE_URL='sqlite:///D:/Temp/qa_run.db'`；
- **JSON 字段不落库**：更新 `plot_bible` 必须 `deepcopy` 后整体赋值，不能原地改。

## 9. 测试

```powershell
$env:DATABASE_URL='sqlite:///D:/Temp/qa_run.db'
cd backend
python -m pytest tests/test_outline_qa_core.py tests/test_outline_qa_properties.py `
  tests/test_outline_qa_gate.py tests/test_outline_qa_audit.py `
  tests/test_outline_qa_dedup.py tests/test_outline_qa_dedup_io.py `
  tests/test_outline_qa_timeline_io.py tests/test_outline_qa_api.py `
  tests/test_outline_qa_workers.py tests/test_outline_qa_fixtures.py `
  tests/test_outline_qa_backup.py tests/test_outline_qa_cost.py -q
```

`tests/conftest.py` 会拒绝任何指向真实开发库的测试；新增能力必须带测试。
