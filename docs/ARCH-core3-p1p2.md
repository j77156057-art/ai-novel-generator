# 增量架构设计：core3 P1/P2 收尾 + 4 条 P4 挂账

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `4d12406`（四批 core3 已合并推送，工作区干净） |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 需求来源 | `docs/PRD-core3.md` §2.6（A8–A12）/ §3.7（B16–B18）/ §4.6（C9–C10）；`docs/ARCH-core3.md` §1.2/§1.4/§6 |
| 范围 | A8 / A9 / A10 / A11 / A12 · B16 / B17 / B18 · C9 / C10 · P4 四条（B4-O2 / B3-O2 / B2-O2 / B2-O4） |
| 本轮节奏 | **一次实现完、只跑一次全量门禁**（B10 收口口径 5766+） |
| 文档性质 | 增量设计 + 任务分解。**已有 ARCH 给过方向的一律细化，不另起炉灶** |

---

## 0. 开工前必须知道的 5 个坑（已取证）

| # | 坑 | 证据 | 处置 |
| --- | --- | --- | --- |
| **Z1** | **`tests/test_play_sessions.py:125` 断言幂等重放也是 201**（`assert first.status_code == again.status_code == 201`） | `tests/test_play_sessions.py:125` | 修 B2-O2（重放返回 200）**必然**要改这一行的期望值。这是修正预期、不是放宽断言。**✅ team-lead 已批准（见 §7-U1）** |
| **Z2** | `outline_proposal.generate()` 干净返回时 `info["violations"]` 仍是上一轮的残留 | `outline_proposal.py:217-222`（`info["violations"] = violations` 写在 `if not violations: return` **之后**） | B4-O2：把赋值上移到 `if` 之前（一行） |
| **Z3** | `POST /outline/qa/gate` 吃的 `outline: list[str]` 是**章纲**。提案态没有章纲（`project.outline` 为空 / 提案只有 volumes）→ 硬套 `evaluate_gate` 会被 `if not outline: blocking.append("章纲为空")` **必然 block** | `routers/outline_qa.py:197-226`；`outline_qa/gate.py:113-114` | C10 的「提案通过门禁」改为**分卷级确定性门禁** `outline_proposal.proposal_gate()`，复用 `similarity.find_adjacent_duplicates` + `titles.check_titles`（§4.3） |
| **Z4** | `watchQaJob(jobId, kind)` 的 `kind` 守卫**只有 `audit` / `dedup`**：`if (... \|\| (kind !== "audit" && kind !== "dedup")) { rememberQaJob(null,null); return }` | `ChapterOutlineView.vue:778-783` | C10 的 repair 前端入口必须**同时**扩 `kind` 联合与 `rememberQaJob` 类型，否则点了按钮静默什么都不发生 |
| **Z5** | `world_state` payload / `render_for_prompt` / `project_public` 三者都有既有测试比对形状 | `tests/test_play_world.py`、`tests/test_theatre_writer_snapshot.py` | B16 的 `places` **必须「空则不出键」**（`places.nodes` 为空时不写 `"places"`）→ 未启用地图时三者逐字节等于改造前（§3.2） |

---

## 1. 全局约束（沿用 `ARCH-core3.md` §1.2 / §6，此处只列本轮新数据）

### 1.1 零 DDL 落点（证明）

| 新数据 | 落点 | 容量 | DDL |
| --- | --- | --- | --- |
| 规则豁免 | `projects.plot_bible["ai_flavor_exemptions"]`（`list[str]`，元素是 **rule_id**） | < 1 KB | ❌ `plot_bible` 是 `JSON` |
| 再跑一次留痕 | `generations.quality_json` 的 `deslop.rerun` 键 | < 2 KB | ❌ `quality_json` 是 `Text` |
| 地图节点 / 邻接表 / 移动留痕 | `theatre_turn.payload["world_state"]["places"]` | ~0.5–3 KB/回合 | ❌ `payload` 是 `JSON` |
| 单回合移动声明 | `theatre_turn.payload["round"]["move"]` | < 200 B | ❌ |
| 地点节点定义（冻结） | `theatre_turn.payload["scene"]["place_nodes"]`（根行） | ~1 KB/场 | ❌ |
| 提案的分卷级门禁回执 | `AssistantMessage.payload["gate"]`（kind=`outline_proposal`） | < 1 KB | ❌ |
| `story_turn` → 提案的指针 | `story_turn.payload["proposal_id"]` | 8 B | ❌ |
| 新 `dedupe_key` 前缀 | `deslop-rerun:`（13）/ 无新 kind | — | ❌ |

**验收命令**（收口必跑）：

```bash
git diff --stat backend/app/models.py backend/app/db.py     # 必须输出为空
```

**本轮不新增任何 `AssistantMessage.kind`**（`play_session` / `outline_proposal` / `story_turn` / `theatre_turn` 已够用）。

### 1.2 新增 JSON 键命名（跨文件唯一口径）

| 键 | 位置 | 类型 | 语义 |
| --- | --- | --- | --- |
| `ai_flavor_exemptions` | `project.plot_bible` | `list[str]` | 已豁免的 **rule_id**（不是 label）；元素必须 ∈ `{r.id for r in RULES}` |
| `exempted` | `deslop_guard.build_report()` 出参 | `list[str]` | 本次被豁免的 rule_id（只读回显，不进 `scan()`） |
| `rerun` | `quality["deslop"]` | `dict` | 见 §2.3 |
| `lessons` | `deslop_rewrite_once` 出参 `info` / `_prompt` 入参 | `str` | 记忆块渲染文本（空串 = 没注入） |
| `places` | `world_state` | `dict \| 缺键` | 见 §3.2；**节点数为 0 时不出键** |
| `current` / `nodes` / `moves` / `spent` / `adjacency` / `budget` | `world_state.places` | 见 §3.2 | — |
| `place_nodes` | 根 `theatre_turn.payload["scene"]` | `list[dict]` | `freeze()` 冻结的地点节点定义（B17） |
| `move` | `theatre_turn.payload["round"]` | `dict` | `{to, cost, reason}`；**无移动时不出键** |
| `proposal_id` | `story_turn.payload` | `int \| null` | C9：该轮对话产出的提案行 id |
| `gate` | `outline_proposal.payload` | `dict` | C10 分卷级门禁回执 |
| `status` | `ai_detection.detect()` 出参 | `str` | A10：跟随 `mode` 参数（默认仍是 `"shadow"`） |

### 1.3 新增端点

| 方法 | 路径 | 文件 | 用途 |
| --- | --- | --- | --- |
| `GET` | `/api/projects/{pid}/deslop-exemptions` | `routers/deslop.py` | 已有豁免 + 候选规则清单 |
| `PUT` | `/api/projects/{pid}/deslop-exemptions` | `routers/deslop.py` | 写 `plot_bible["ai_flavor_exemptions"]` |
| `POST` | `/api/projects/{pid}/generations/{gid}/deslop-rerun` | `routers/deslop.py` | A11 再跑一次 |

**为什么 `PUT /deslop-exemptions` 而不是复用 `PUT /deslop-mode`**：`ModeBody.mode` 是单值枚举（`off/report/rewrite`），把 `list[str]` 塞进同一 body 会破坏它的 `StrictRequest` 契约与既有 L2 开关调用方（`WritingPanel.vue:600`）。**独立端点 = 只增不改**（ARCH §6.6）。

### 1.4 新增 HTTP 错误

| 码 | 场景 | detail |
| --- | --- | --- |
| 409 | 项目级三态开关为「关」时点再跑一次 | `文风引擎已关闭，请先在写作面板打开` |
| 409 | 再跑一次 / 提按门禁 block | `提案未通过门禁：…` |
| 422 | 豁免里含未知 rule_id | `未知的规则编号：p_foo` |
| 422 | 豁免列表超长（> 8 条） | `最多豁免 8 条规则，请先取消几条` |
| 409 | 再跑一次时 `text_version` 不符 | `正文已更新，请刷新后重试`（沿用 restore 文案） |

---

## 2. 去 AI 味（A9 / A10 / A11 / A12 / A8）

### 2.1 A9 「豁免这条规则」

#### 2.1.1 存储与语义

`project.plot_bible["ai_flavor_exemptions"] = ["p_dash", "t_muse"]`

- **按 `rule_id`，不按 `label`**。理由（三条）：① `rule_id` 是 `locate()` / `scan()` / `_STRICT_RULE_IDS` / `rewrite_reasons` 全部共用的稳定键；② `label` 是显示文案（`凝视动作密集`），改文案会让豁免静默失效；③ L3 折叠节**不显示 rule_id**（PRD §2.5）但前端手上只有 `deslop.rules[].id`，提交回后端的就是它。
- **上限 8 条**（避免把规则库豁免成空转）。
- **语义**：本项目不再因这条规则**触发重写 / 进入强制项**。规则本身仍在提示词里（`prompt_block()` 不改）。

#### 2.1.2 过滤层：`catalog.scan()` 加一个可选入参

```python
# backend/app/generation/ai_flavor_catalog.py
def scan(text: str, reference_texts: Iterable[str] | None = None,
         *, exempt: Iterable[str] = ()) -> dict:
    """`exempt` = 已豁免的 rule_id 集合。
    - 被豁免的规则**不进 `rules`**（→ 不进 enforced / rewrite_reasons）；
    - 缺省 `()` → 返回结果与改造前**逐字节相同**（零回归）。
    """
    skip = {str(item) for item in (exempt or ()) if str(item)}
    for rule in RULES:
        if rule.id in skip:
            continue
        ...
```

配套（同文件，可选入参）：

```python
def locate_all(text: str, *, exempt: Iterable[str] = ()) -> list[Span]
def rewrite_reasons(text: str, reference_texts=None, *, exempt: Iterable[str] = ()) -> list[str]
```

**为什么放 `scan` 内而不是调用方各自过滤**：`scan` 有 5 个消费点（`deslop_guard.build_report` / `deslop_guard` 多轮循环的 before-after / `engine._catalog_rewrite_reasons` ×2 / `engine` 的 `quality["ai_flavor_catalog"]` 报告）。写在调用方 = 5 处漂移，其中 `after` 那一路漏了会**直接错判护栏**（after 的 score 里还含被豁免规则的命中）。

**关键约束**：`deslop_rewrite_once()` 内部的 **before 与 after 两次 `build_report()` 必须用同一份 `exempt`**，否则 `after["score"] >= before["score"]` 的护栏判据失真。

#### 2.1.3 穿透链路（逐点签名变更）

| 文件:函数 | 变更 |
| --- | --- |
| `ai_flavor_catalog.scan(text, reference_texts, *, exempt=())` | 新增 kwarg（见上） |
| `ai_flavor_catalog.locate_all(text, *, exempt=())` | 新增 kwarg |
| `ai_flavor_catalog.rewrite_reasons(text, reference_texts, *, exempt=())` | 新增 kwarg |
| `deslop_guard.flagged_sentences(text, limit=12, *, report=None, exempt=())` | 新增 kwarg → 透传 `locate_all` |
| `deslop_guard.build_report(text, reference_texts=None, *, exempt=())` | 透传 `scan` + `flagged_sentences`；出参加 `"exempted": sorted(skip)` |
| `deslop_guard.deslop_rewrite_once(..., *, reference_texts=None, force_gaze=False, gaze_max=6, exempt=(), lessons="")` | `before`/`after` 两次 `build_report` 都带 `exempt`；`_prompt` 带 `lessons`（A12） |
| `engine._catalog_rewrite_reasons(text, reference_texts, *, exempt=())` | 新增 kwarg → `catalog.rewrite_reasons(..., exempt=exempt)` |
| `engine._flavor_exemptions(project) -> tuple[str, ...]`（新私有） | 读 `plot_bible["ai_flavor_exemptions"]`，只保留合法 rule_id，失败返回 `()` |
| `engine._deslop_guard(...)` | 函数头算一次 `exempt = _flavor_exemptions(project)`，传给 `build_report` / `deslop_rewrite_once` / `_catalog_rewrite_reasons` |

**对 `rewrite_reasons` 的影响**（team-lead 直接问的点）：豁免规则从 `scan().rules` 里消失 → 不在 `enforced` → `rewrite_reasons()` 不再输出它 → `engine._catalog_rewrite_reasons` 消费侧（`engine.py:7189 / :7353` 的重写轮）自然不再提到它。**不需要改 `rewrite_reasons` 的逻辑**，只透传。

**对 `reference_texts` 冲突裁决（`_CONFLICT_RATIO` / `_CONFLICT_MIN_HITS`）的影响**：**没有**——豁免是「跳过这条规则」，冲突裁决是「这条规则参考作者也这么写」。两者正交，豁免先于冲突裁决（`if rule.id in skip: continue` 在最前）。

#### 2.1.4 端点

```python
# backend/app/routers/deslop.py（与 /deslop-mode 同文件）
EXEMPT_KEY = "ai_flavor_exemptions"
MAX_EXEMPTIONS = 8

class ExemptionsBody(StrictRequest):
    exemptions: list[str] = Field(default_factory=list, max_length=MAX_EXEMPTIONS)

@router.get("/deslop-exemptions")
def get_exemptions(pid: int, db: Session = Depends(get_db)):
    """已有豁免 + 可选规则清单（前端只显示 label，提交时回 id）。"""
    book = _project(db, pid)
    from app.generation import ai_flavor_catalog as catalog
    return {
        "exemptions": _exemptions(book),
        "rules": [{"id": r.id, "label": r.label, "category": r.category,
                   "severity": r.severity} for r in catalog.RULES],
    }

@router.put("/deslop-exemptions")
def put_exemptions(pid: int, body: ExemptionsBody, db: Session = Depends(get_db),
                   request: Request = None):
    _same_origin(request)
    book = _project(db, pid)
    valid = {r.id for r in catalog.RULES}
    unknown = [item for item in body.exemptions if item not in valid]
    if unknown:
        raise HTTPException(422, f"未知的规则编号：{unknown[0]}")
    bible = dict(book.plot_bible) if isinstance(book.plot_bible, dict) else {}
    bible[EXEMPT_KEY] = list(dict.fromkeys(body.exemptions))   # 去重、保序
    book.plot_bible = bible
    db.commit()
    return {"exemptions": bible[EXEMPT_KEY]}
```

#### 2.1.5 验收

- **双向**：① 加 `p_dash` 到 `exempt` → `scan("他停了一下——又走。"*20)["rules"]` 里**没有** `p_dash`、`enforced` 为空、`rewrite_reasons(...) == []`；② 移出豁免 → 原样恢复。
- 缺省 `exempt=()` 时 `scan()` 返回与改造前**逐字节相同**（回归基线断言）。
- `PUT /deslop-exemptions` 写进 `plot_bible`，`GET` 读回；未知 id → 422；9 条 → 422。
- 端到端：豁免后跑 `_deslop_guard`，被豁免规则命中的段落**不再进入 `flagged`**、`stop_reason == "below_threshold"`。

---

### 2.2 A12 记忆进主链（「上次改不动的那条」提前写进提示词）

#### 2.2.1 db 与 provider 的可用性（team-lead 直接问的点）

`engine._deslop_guard(db, project, provider, text, ...)` —— **`db` 就在手上**（`db` 是第一个入参，`_catalog_reference_texts(db, project)` 已经在用它查 `NovelChunk`）。所以不需要新通路。

#### 2.2.2 接口

```python
# backend/app/generation/engine.py（新私有函数，紧邻 _catalog_reference_texts 放置）
def _deslop_lessons(db, project) -> str:
    """把 `ai_flavor_memory` 里「试过还会犯」的教训渲染成重写提示词块。

    与 `routers/assistant_generation.py:378-379` 同一口径（`exclude_flagged=True`
    → 已知无效的建议不再喂给模型）。读不到 / 无记忆 → 返回 ""（**逐字节不变**）。
    """
    try:
        from app.agents import ai_flavor_memory
        items = ai_flavor_memory.load_memories(
            db, getattr(project, "id", None), exclude_flagged=True)
        return ai_flavor_memory.render_memory_block(items)
    except Exception:  # noqa: BLE001 —— 记忆是旁路，读不到不能拖垮生成
        logging.getLogger(__name__).warning("AI 腔记忆读取失败", exc_info=True)
        return ""
```

```python
# backend/app/generation/deslop_guard.py
def _prompt(text, flagged, gaze_count, gaze_max, *, lessons: str = "") -> tuple[str, str]:
    ...
    block = f"\n\n【上一轮没改动的教训】\n{lessons}" if lessons.strip() else ""
    user = f"""下面这段正文有一些 AI 味句子。……
【原文】
{text}{block}
"""
```

**注入位置 = `_prompt` 的 user 末尾**（不是 system、不是 writer 的生成提示词）。理由：PRD §2.6 A12 说的是「上次改不动的那条」，语义上属于**去 AI 味重写这一轮**的上下文；writer 的初始提示词走 `catalog.prompt_block()`（无 db、被 `test_ai_flavor_catalog.py:208-222` 断言内容），把项目记忆塞进去会打穿那组断言且拿不到 db。

`lessons` 为空时 `block == ""` → prompt **逐字节等于改造前**（护栏测试用 fake provider，但这是防止真实行为漂移的底线）。

#### 2.2.3 验收

- 构造一条 `AIFlavorMemory` 行（`project_id` 命中）→ 用 recording provider 跑 `deslop_rewrite_once`，断言 user prompt 含该行 `solution` 文本。
- 无记忆行 → user prompt 与改造前逐字节相同（fixture 文本比对）。
- `exclude_flagged=True` 生效：`flagged_ineffective=True` 的行**不出现**在 prompt 里。
- 读记忆抛异常 → `_deslop_guard` 仍返回 `(text, info)`，不吞掉整轮（异常隔离）。

---

### 2.3 A11 「再跑一次」端点

#### 2.3.1 怎么借到多轮循环（**不复制粘贴第二套**）

`engine._deslop_guard` 是**模块级函数**，直接 `from app.generation.engine import _deslop_guard` 即可复用。唯一障碍是它开头就把「项目三态开关 / 全局配置」判定成 `off` 或 `report` → 作者手工点「再跑一次」会被门挡住。

**方案：加一个 kwarg，不动循环体。**

```python
def _deslop_guard(db, project, provider, text, *, max_chars, chapter,
                  summary: str | None = None,
                  force_mode: str | None = None) -> tuple[str, dict | None]:
    """`force_mode="rewrite"` → 忽略项目/全局三态开关（作者显式点「再跑一次」）。
    缺省 None → 行为与改造前完全一致。
    ⚠️ 项目级开关为 "off" 时 `force_mode` **不覆盖**（关 = 明确不想跑），
       端点据此返回 409。
    """
```

判定顺序（改后）：① `deslop_enabled` 为假 → 返回 `(text, None)`；② 读项目级 `deslop_mode`；③ `stored == "off"` → 返回 `(text, None)`（**`force_mode` 不越过这一条**）；④ `force_mode in ("report","rewrite")` → 用它；否则用 stored / 全局。

**只有这一处改动**，多轮循环（`while rounds < max_rounds` + 护栏 + `stop_reason` + `original_text`）**一行不改**。

#### 2.3.2 语义（结果怎么落 `quality["deslop"]`）

| 项 | 规则 |
| --- | --- |
| `original_text` / `original_summary` | **只在原本不存在时写入**（= 引擎**第一次**动手之前的原稿）。已有且未 `restored` → **保留不动** |
| `restored` | 再跑成功后置 `False`（正文又变了；原稿仍在，可再还原一次） |
| `rounds` / `stop_reason` / `rounds_detail` / `before_score` / `after_score` / `hits` / `score` / `rules` / `flagged` / `gaze_count` / `rewrite` | 用本次 `info` **覆盖**（L1/L3 显示最新一次引擎状态） |
| `rerun` | 新增键，**追加**历史，`passes` 上限 3 |

```jsonc
"rerun": {
  "count": 1,                            // 第几次再跑
  "at": "2026-10-20T08:00:00+00:00",
  "before_text_version": "<sha256>",
  "applied": true,
  "passes": [                            // 最多 3 条，最新的在后
    {"rounds": 1, "stop_reason": "below_threshold",
     "before_score": 2, "after_score": 0,
     "rounds_detail": [{"round":1,"before_score":2,"after_score":0,
                        "applied":true,"reason":"","attempt":1}]}
  ]
}
```

#### 2.3.3 端点实现要点（**顺序不能错**）

```
POST /api/projects/{pid}/generations/{gid}/deslop-rerun
Body: { expected_text_version: <sha256> }
```

| # | 步骤 | 失败 |
| --- | --- | --- |
| 1 | `_same_origin(request)` | 403 |
| 2 | `_project(db, pid)` + `gen = db.get(Generation, gid)` + `gen.project_id == pid` | 404 |
| 3 | `text_version(gen.text) != body.expected_text_version` | **409** `正文已更新，请刷新后重试` |
| 4 | 读项目级开关：`stored == "off"` | **409** `文风引擎已关闭，请先在写作面板打开` |
| 5 | 取 provider（`get_llm_provider()` 或 `get_assistant_provider()`，**与 `engine` 同一入口**）；`LocalFallbackLLMProvider` | **503** `请先配置写作模型` |
| 6 | **快照后释放事务**：`before_text = gen.text; before_raw = gen.quality_json; before_summary = gen.summary`；`db.rollback()` | —（学 `routers/theatre.py:223`「不在模型调用期间占用数据库连接」） |
| 7 | `new_text, info = _deslop_guard(db, project, provider, before_text, max_chars=None, chapter=plot_progress.single_chapter(gen.chapter_range), summary=before_summary, force_mode="rewrite")` | `info is None` → **409** 带可读原因 |
| 8 | `rounds == 0`（一轮都没采纳）→ **不写正文**，直接返回 `{"applied": false, "deslop": <原样>}` | 200 |
| 9 | 合并 `quality`（§2.3.2）+ CAS：`UPDATE … WHERE id AND project_id AND text == before_text AND quality_json == before_raw` | `rowcount != 1` → rollback + **409** |
| 10 | commit、`db.refresh(gen)`，返回 `{"generation_id", "text_version", "applied": true, "deslop": <合并后的>}` | — |

**不做 `rebuild_summary_tree`**（与 restore 不同）：restore 是把正文退回旧稿、必须在旧摘要上重建；rerun 是**新改写**，摘要本来就已经对应旧正文，`provider.summarize` 不在 rerun 范围内 → 摘要与正文会不一致。

> **这是个真实缺口**。处置：rerun 成功后把 `quality["deslop"]["summary_stale"] = True`，并在响应里带 `"summary_stale": true`；前端 L3 折叠节显示「摘要未同步，可在写作面板重生成本段摘要」。**不做静默**（PRD 的「不静默放行」纪律）。列为 §7-U2 待拍板。

#### 2.3.4 验收

- 双向：① 正文有可改项 → `applied=true`、`text` 变了、`quality["deslop"]["rounds"] >= 1`、`original_text` 是再跑**之前**的正文（首次）或**保留的首次原稿**（二次）；② 正文干净（`hits < min_hits`）→ `applied=false`、正文逐字节不变、`stop_reason` 有值。
- `expected_text_version` 不符 → 409；项目开关 `off` → 409；无 provider → 503。
- **不重复复制循环**：源码级断言 —— `routers/deslop.py` 里**不出现** `while rounds <` / `deslop_rewrite_once`（只能通过 `engine._deslop_guard`）。
- 已 `restored=true` 的段再跑 → `restore` 端点仍可再还原一次（`restored` 被置回 False）。

---

### 2.4 A10 `ai_detection` 的 `status` 跟随 `mode` + 结果进 L3

#### 2.4.1 后端（一行）

```python
# backend/app/ai_detection/engine.py:136
return {
    "engine": "implicit-ai-flavor-v1", "mode": mode, "status": mode,   # ← 原为 "shadow"
    "overall_score": overall,
    "risk_level": "high" if overall >= 0.32 else "review" if overall >= 0.15 else "low",
    ...
}
```

**零回归保证**：唯一调用点 `engine.py:9515` 传的是 `mode="shadow"`（`detect_implicit_ai(text, ..., mode="shadow", ...)`）→ 返回值与改造前**逐字节相同**。测试同时覆盖 `mode="shadow"` 与 `mode="report"` 两种入参。

#### 2.4.2 L3 展示（前端）

`risk_level` / `overall_score` 在 `types.ts:872-874` **已有类型**，只是没被消费。展示位放在 `DeslopReport.vue`（§2.5）里的「隐性文风」小行，**不进 `checks()` 的 `results`**：

**为什么不进 `checks()`**：`checks()` 的 `state` 只有 `ok / issue / unknown` 三态，`manuscriptReview()` 把 `issues.length` 用来算 `status = "有疑点"` 并决定待审队列。把 `risk_level="high"` 映射成 `issue` 会让**每个高风险段永久挂进审阅队列**——与 PRD Q11「不阻断、不参与重写触发」相悖；映射成 `unknown` 又等于说「没检测」，语义错。所以放折叠节里做**只读提示**。

展示文案：`隐性文风偏离 {Math.round(score*100)}%（{high→"偏高" / review→"需留意" / low→"正常"}）· 仅作参考，不参与重写触发`（`data-testid="deslop-implicit"`）。

#### 2.4.3 验收

- 后端：`detect_implicit_ai(text, mode="report")["status"] == "report"`；`mode="shadow"`（缺省）时输出与改造前逐字节相同。
- 前端：`quality.deslop` 缺失但 `quality.implicit_ai_detection` 存在时，折叠节仍渲染「隐性文风」行；`risk_level="high"` **不产生** `review.issues` 条目（vitest 断言 `manuscriptReview(...).issues` 不含该 label）。

---

### 2.5 A8 L3 质量报告「文风引擎」折叠节 + 还原 / 再跑 / 豁免按钮

#### 2.5.1 组件（新文件）

`frontend/src/components/DeslopReport.vue`

```ts
const props = defineProps<{
  projectId: number;
  generationId: number;
  textVersion: string;                              // 空串 → 两个按钮禁用
  text: string;                                     // 当前正文（diff 的 after 侧）
  deslop?: GenerationQuality["deslop"] | null;
  implicit?: GenerationQuality["implicit_ai_detection"] | null;
}>();
const emit = defineEmits<{ (e: "restored" | "rerun"): void }>();
```

**挂载点**：`frontend/src/views/ProjectWorkspace.vue` 的 `review-rail` 内，紧跟 `LiteraryReading` 之后（现 `:5436-5441` 附近），与既有 `WorldMemory` / `ChapterLedger` 同一层级：

```html
<DeslopReport
  v-if="readingSegment && (readingSegment.quality?.deslop || readingSegment.quality?.implicit_ai_detection)"
  :key="'deslop-' + readingSegment.id"
  :project-id="projectId" :generation-id="readingSegment.id"
  :text-version="readingSegment.text_version || ''" :text="readingSegment.text || ''"
  :deslop="readingSegment.quality.deslop" :implicit="readingSegment.quality.implicit_ai_detection"
  @restored="afterRevision" @rerun="afterRevision" />
```

（`afterRevision` 是既有函数，`ProjectWorkspace.vue` 已用于 `RevisionStudio` 的 `@applied`/`@refresh`。）

#### 2.5.2 折叠节内容（**逐条对应 PRD §2.5 的 L3 要求**）

```
<details class="deslop-report" data-testid="deslop-report">
  <summary>文风引擎 · 改写 N 轮 · AI 味 7 → 2</summary>      ← 与 deslopLine 同源文案
  ① 触发规则（中文标签，不显示 id / 阈值 / 正则）
     每个 chip 右侧一个「豁免」按钮（A9）
  ② 每轮前后分表：第 N 轮 | before → after | 采纳? | 拒绝原因
  ③ 护栏拒绝原因（rounds_detail[].reason，applied=false 的行）
  ④ 原文 / 改写 diff：compareManuscripts(deslop.original_text, text)
  ⑤ 隐性文风：risk_level / overall_score（A10）
  ⑥ 三个干预按钮：还原这一段 / 再跑一次 / （每规则一个豁免按钮）
</details>
```

**五条硬约束**：

| # | 约束 | 做法 |
| --- | --- | --- |
| 1 | **不常驻**（V7：常驻元素 ≤ 1 行文字 + 1 开关） | 整块包在 `<details>`；`deslopLine` 已在正文卡片（`WritingPanel.vue:1681`），L3 **不再重复** L1 那一行 |
| 2 | **不显示 rule_id / 阈值 / 正则** | 只渲染 `deslop.rules[].label`；`hint` 作为 `title` attr（可读原因，PRD 未禁） |
| 3 | **diff 复用既有 util**，不新写算法 | `compareManuscripts` / `changeLocations` / `revisionExcerpt`（`@/utils/revisionDiff`） |
| 4 | 还原按钮**只在折叠节内** | 不在 `WritingPanel` 的正文卡片上加 |
| 5 | `restored=true` 时只显示「已还原为原稿」+ 禁用还原按钮 | `deslop.restored` |

#### 2.5.3 三个按钮的调用

```ts
async function restore() {  // 还原这一段（A6 端点已存在）
  const res = await api.restoreDeslop(props.projectId, props.generationId, props.textVersion);
  emit("restored");
}
async function rerun() {    // 再跑一次（A11 新端点）
  const res = await api.deslopRerun(props.projectId, props.generationId, props.textVersion);
  if (!res.applied) note = "这一段的 AI 味已经在阈值内，没有再做改动。";
  emit("rerun");
}
async function exempt(ruleId: string) {   // 豁免这条规则（A9 新端点）
  const current = await api.deslopExemptions(props.projectId);
  await api.setDeslopExemptions(props.projectId, [...current.exemptions, ruleId]);
  emit("rerun");   // 豁免后建议重跑，但**不自动跑**（避免误触 LML 调用）
}
```

**`api` 新封装**（`frontend/src/api/client.ts`，紧跟既有 `restoreDeslop:1380`）：

```ts
deslopExemptions: (projectId: number) =>
  request<DeslopExemptions>(`/projects/${projectId}/deslop-exemptions`),
setDeslopExemptions: (projectId: number, exemptions: string[]) =>
  request<{ exemptions: string[] }>(`/projects/${projectId}/deslop-exemptions`,
    jsonInit("PUT", { exemptions })),
deslopRerun: (projectId: number, generationId: number, expectedTextVersion: string) =>
  request<DeslopRerunResult>(
    `/projects/${projectId}/generations/${generationId}/deslop-rerun`,
    jsonInit("POST", { expected_text_version: expectedTextVersion })),
```

#### 2.5.4 验收

- 单测（vitest）：`DeslopReport.spec.ts`
  - 折叠节默认关闭（`details.open === false`）；`data-testid="deslop-report"` 存在
  - 只渲染 `label`，**断言渲染文本里不含** `p_dash` / `凝视动作密集` 之外的 rule_id（正则 `/\bp_[a-z_]+|t_[a-z_]+|o_[a-z_]+/` 不命中）
  - 有 `rounds_detail` 时渲染 N 行前后分；`applied=false` 时渲染拒绝原因
  - `deslop.original_text` 存在时渲染 diff（调用 `compareManuscripts`）
  - `restored=true` 时还原按钮 `disabled`
  - `textVersion` 为空串时两个按钮 `disabled`（防「没有版本还发 CAS」）
- 静态扫描断言（V7）：`WritingPanel.vue` 的正文卡片区里 `deslop` 相关常驻元素仍为「1 行 + 1 个 select」（既有测试 `deslop-line` / `deslop-switch` 两个 `data-testid` 不变，**不新增**第三个）。

---

## 3. 文游地图与场景移动（B16 / B17 / B18）

### 3.1 为什么 `places` 是**新顶层键**而不是 `objects` 的新 kind

| 方案 | 结论 | 理由 |
| --- | --- | --- |
| 加 `"place"` 到 `OBJECT_KINDS` | ❌ | ① `objects[kind][target].after` 的语义是「对象的状态值」，而地点需要**图结构**（邻接表 + 当前节点 + 移动历史 + 预算），塞进 `after` 会把 `_structured()`（`item`/`resource` 的结构化 `after` 分支）语义搅乱；② `render_for_prompt` 的 `out[kind]` 会多出 `place` 桶并**进 `truncated` 计数**（40 条上限会被地点挤掉真正的状态）；③ `validate_changes` 的 R 表要为 `place` 新开一条（scene 那条是「不校验」，而地点必须严格校验）；④ 改 `OBJECT_KINDS` 会让 `from_payload` 的 `if kind not in OBJECT_KINDS: continue` 行为变化 |
| **`world_state["places"]` 独立顶层键** | ✅ | 与 `objects` 正交：`objects` 管「对象的状态」，`places` 管「图 + 当前位置 + 移动留痕」。`objects` 的折叠/校验/投影**一行不改**，零回归 |

### 3.2 schema（字段级）

```python
# backend/app/generation/play_world.py
PLACES_MOVES_LIMIT = 20
MAX_PLACE_NODES = 24
MOVE_COST_MIN, MOVE_COST_MAX = 1, 5

@dataclass(frozen=True)
class PlaceNode:
    name: str                       # 节点名（= StoryCard(kind="scene").title，或开场 place）
    location: str = ""              # B17：StoryCard.fields["location"]
    time: str = ""                  # B17：fields["time"]
    atmosphere: str = ""            # B17：fields["atmosphere"]
    senses: str = ""                # B17：fields["senses"]
    card_id: int | None = None      # 来源 StoryCard.id
    neighbors: tuple[str, ...] = () # 邻接表（只存**正向声明**，建图时补反向边）
    origin: str = "card"            # "card" | "opening"

@dataclass(frozen=True)
class PlaceMove:
    turn_id: int
    seq: int
    to: str
    origin_from: str
    cost: int
    reason: str
    accepted: bool
    reject_reason: str

@dataclass(frozen=True)
class Places:
    current: str | None = None
    nodes: dict[str, PlaceNode] = field(default_factory=dict)
    moves: tuple[PlaceMove, ...] = ()
    spent: int = 0
    adjacency: str = ""             # "" | "declared" | "fallback_fully_connected"
    budget: int | None = None       # 来自 rule 卡；None = 无上限
    origin: str = ""                # "" | "card" | "opening" | "inherited"

# WorldState 末尾**追加**一个带默认值的字段（位置必须在最后，避免打乱既有构造）
@dataclass(frozen=True)
class WorldState:
    version: str = WORLD_STATE_VERSION
    objects: dict = field(default_factory=dict)
    ledger: tuple = ()
    checkpoint: int | None = None
    turn_count: int = 0
    dropped: tuple = ()
    places: Places = field(default_factory=Places)      # ← 新增，必须有默认值
```

落库 JSON（`theatre_turn.payload["world_state"]["places"]`）：

```jsonc
{
  "current": "旧仓库",
  "nodes": {
    "旧仓库": {
      "location": "北港码头西侧", "time": "深夜", "atmosphere": "霉味",
      "senses": "滴水声", "card_id": 7,
      "neighbors": ["北港码头", "渡口"], "origin": "card"
    },
    "北港码头": {"location": "", "time": "", "atmosphere": "", "senses": "",
                 "card_id": 4, "neighbors": ["旧仓库"], "origin": "card"}
  },
  "moves": [{"turn_id": 12, "seq": 1, "to": "旧仓库", "origin_from": "北港码头",
             "cost": 1, "reason": "绕到后巷", "accepted": true, "reject_reason": ""}],
  "spent": 1,
  "adjacency": "declared",
  "budget": null,
  "origin": "card"
}
```

#### 3.2.1 **老数据兼容（硬要求）**

| 场景 | 行为 |
| --- | --- |
| 老回合 payload **无 `"places"` 键** | `from_payload` → `Places()`（空） |
| `places` 节点数为 0 | **`to_payload` / `render_for_prompt` / `project_public` 三处都「不出 `places` 键」** → 三者输出与改造前**逐字节相同**（Z5） |
| `version` 仍是 `play-world-v1` | **不升版**。`places` 是只增键；`from_payload` 缺键即空 → 老行照读 |
| `payload["places"]` 形状坏掉（不是 dict / nodes 不是 dict） | 忽略该键 → `Places()`，不抛 |
| 老回合无 `round["move"]` | 该回合不产生移动（正确：老回合本来没有移动语义） |
| 单个节点 | `adjacency="declared"` 但 `neighbors` 为空 → 任何移动都 `not_adjacent`（合理：只有一处的场景不能移动） |
| 零节点 | 地图未启用，`places` 不出键 |

### 3.3 建图与折叠（`aggregate` 的扩展）

`aggregate(turns, *, scene, secrets, prior)` 增加 `places` 段（**不影响 objects 段**）：

```python
def build_places(scene: dict | None, prior: Places | None = None) -> Places:
    """从冻结的 `scene["place_nodes"]` 建初始图。零 IO、零 LLM。
    - 节点来自 place_nodes（B17 由 freeze() 冻结）
    - 邻接表：正向声明补**反向边**（无向图）
    - 若**所有**节点都没有声明 neighbors → adjacency="fallback_fully_connected"
      （任意两节点互通，cost 由 move.cost 给）→ 避免「有图但走不动」的假功能
    - current：优先 prior.current；否则匹配 scene["place"] 的节点名；
      否则由 scene["place"] 合成一个 origin="opening" 节点
    - budget：从 engine_cards 里 kind="rule" 且 fields 含"移动预算"的卡读（整数）
    """
```

每回合折叠（在 `_apply()` 之后、`aggregate` 的 `for turn` 循环内）：

```python
    move = turn.get("move") if isinstance(turn, dict) else None
    if isinstance(move, dict):
        places, rejected = _apply_move(places, move, turn_id=..., seq=...)
```

`_apply_move` 的拒绝表（**新 R13–R16**，与既有 R1–R12 同一套 `reject_reason` 风格）：

| # | `reject_reason` | 条件 |
| --- | --- | --- |
| R13 | `unknown_place` | `to` 不在 `nodes`（或地图未启用） |
| R14 | `not_adjacent` | `adjacency == "declared"` 且 `to not in nodes[current].neighbors` |
| R15 | `move_budget_exhausted` | `budget is not None` 且 `spent + cost > budget` |
| R16 | `move_contains_secret` | `to` / `reason` 含 `seat.secret`（复用 `_contains_secret`，`SECRET_MIN_LEN=3` 同 R7） |
| R17 | `malformed_move` | `to` 空 / `cost` 不是 1..5 的整数 |

- 被拒 → 记 `PlaceMove(accepted=False)`，`current` **不变**（与 objects 段「拒绝不进权威快照」同一纪律）。
- `moves` 保留最后 `PLACES_MOVES_LIMIT=20` 条。
- **`spent` 只在 accepted 时累加**。

### 3.4 模型怎么声明移动

```python
# backend/app/generation/theatre.py
class Move(StrictRequest):              # 名字与 theatre.Move(前端 TS) 冲突？
    """一次场景移动声明。**可选字段**，老 JSON 不带 → 行为不变。"""
    to: Name                            # 目标地点名，≤80 字（复用 theatre.Name）
    cost: int = Field(default=1, strict=True, ge=1, le=5)
    reason: OptionalText = ""           # 可观察原因

class Result(StrictRequest):
    consequence: Text
    hook: Text
    end: bool = Field(strict=True)
    changes: list[StateChange] = Field(default_factory=list, max_length=8)
    move: Move | None = None            # ← 新增可选字段（StrictRequest 兼容）
```

> **命名冲突检查**：后端 `theatre.py` 目前**没有**叫 `Move` 的类（确认：`class` 列表只有 `Seat/Continuity/Opening/Action/Shift/StateChange/Decision/Result/AdventureResult/SimulationResult/PlanRequest/Plan`）。前端 TS 有 `interface Move`（是「角色行动」`{action,speech,leave}`）——**不同层、不同语义、不同字段**，为避免跨层混淆，后端类命名为 **`PlaceMove`**（`to/cost/reason`），与 `play_world.PlaceMove`（留痕）区分：留痕类叫 **`MoveLog`**。⚠️ 工程师务必按此命名，别混。

`advance()` 落库：

```python
    if result.move is not None:
        extra["move"] = {"to": result.move.to, "cost": result.move.cost,
                         "reason": result.move.reason}
```

**无移动时 `extra` 里不出现 `move` 键** → 老形状不变（Z5 同纪律）。

**HOST 提示词**（`MODE_RULES` 的 `host_rule`）：仅当本场地图启用时追加一段，**否则逐字节不变**：

```python
def _place_rule(places) -> str:
    """地图启用时的 HOST 追加约束；无地图返回 ""（prompt 逐字节不变）。"""
    if not places.nodes or places.adjacency == "fallback_fully_connected":
        return ""
    return ("\n本场有已冻结的场景地图。人物要换地点时，在 JSON 另加 "
            "move 对象：{\"to\":\"相邻地点名\",\"cost\":1,\"reason\":\"可观察原因\"}。"
            "只能移动到 places.current 的 neighbours 里列出的地点；"
            "当前地点不许直接跳到不相邻处，也不要自行发明地点名。不要在没有移动时写 move。")
```

`advance()` 里：`host = HOST + host_rule + _place_rule(world.places)`。

### 3.5 B17 复用 `StoryCard(kind="scene")`

```python
# backend/app/generation/theatre.py（新私有函数，紧邻 runtime_cards 放置）
def runtime_places(db, project) -> list[dict]:
    """把启用的场景卡冻结成地点节点定义（B17）。
    fields 里读 location / time / atmosphere / senses（沿用 theatre.py:340-342 的字段名）；
    邻接表读 fields["neighbors"] / ["neighbours"] / ["相邻"] / ["links"]，
    以逗号 / 顿号 / 斜杠 / 换行分隔。**不进 engine_cards**（32 张上限与
    writer_snapshot 的 scene.cards 投影都不动）。
    """
```

`freeze()` 返回值**加一个键**：

```python
    return dict(chapter=opening.chapter, place=opening.place, conflict=opening.conflict,
                cast=cast, mode=opening.mode,
                engine_cards=runtime_cards(db, project),
                place_nodes=runtime_places(db, project))     # ← 新增
```

**为什么不做进 `runtime_cards`**：`runtime_cards()` 限 32 张且 kinds 是 `("faction","item","rule","custom")`（`theatre.py:378`）。把 `scene` 加进去会：① 挤掉其它卡（32 上限）；② 改变 `writer_snapshot` 的 `scene.cards` 投影内容（`:259`）；③ 改变 `public["engine_cards"]` 的提示词内容（`test_theatre.py:86-91` 的多条 `in / not in` 断言有风险）。**新键零风险**。

`writer_snapshot` 的 `scene` 投影**不加 `place_nodes`**（5 个键不动）→ `test_theatre_writer_snapshot.py:104-113` 的精确断言不受影响。地图数据走 `world_state.places` 的新键（§3.6）。

### 3.6 投影与注入

| 函数 | 改动 |
| --- | --- |
| `render_for_prompt(state, *, limit=40)` | `if state.places.nodes: out["places"] = {...}`（`current` / `nodes[name] = {neighbors, …}` / `adjacency` / `budget_left`）。**无节点时不加键** |
| `project_public(state, private_values)` | 同理，仅在有节点时加 `places`（每个字段过 `_public_text(value, secrets, 300)`；命中私密串的节点整条丢弃）。`ledger` 仍不投 |
| `to_payload(state)` | 同理只增键；无节点不写 |
| `from_payload(payload, *, fallback_turns=None)` | 读 `"places"`，形状坏则 `Places()` |
| `seed_for_inherit(previous_state, ...)` | 追加 `"places"`（`origin="inherited"`，`moves=[]`，`spent` 保留，`current` 保留）→ 跨场继承地图 |

**`render_for_prompt` 的 `places` 形状**（给模型看的）：

```jsonc
"places": {
  "current": "北港码头",
  "nodes": {"北港码头": {"neighbors": ["旧仓库"], "location": "…", "atmosphere": "…"},
            "旧仓库":   {"neighbors": ["北港码头"], "location": "…"}},
  "adjacency": "declared",
  "budget_left": null
}
```

### 3.7 前端（B16 前端部分）

`TheatreView.vue` 在状态面板（B8 已改为读 `world_state`）里加一段「地点」：

- 当前地点：`world_state.places.current`；本场没有 `places` → 整段不渲染。
- 可达地点 chips = `places.nodes[current].neighbors`；点 chip → 把 `action` 输入框预填 `去{地点}`（**不自动发请求**，玩家自己再点行动）。
- 移动留痕：`places.moves` 最近 3 条（`to` / `from` / `cost` / `reject_reason`）。
- TS 类型（`frontend/src/api/theatre.ts`）：`WorldPlaces` / `PlaceNode` / `MoveLog` 三个 interface，字段名照抄后端 snake_case。

### 3.8 B18 一键送入正文

**现状**：`WritingPanel.vue` 已有 `theatreRoundId` 下拉（`:1802`）并把它作为 `theatre_round_id` 传给 `api.generate`（`client.ts:1170`）；`TheatreView.vue` **没有入口**。

**三条改动**（不新增后端）：

| 文件 | 改动 |
| --- | --- |
| `TheatreView.vue` | 回合结果卡片上加按钮 `<button data-testid="theatre-to-writing" @click="sendToWriting(roundId)">送入正文</button>` → `router.push({name:"workspace", params:{id:pid}, query:{theatre_round:String(roundId)}})` |
| `ProjectWorkspace.vue` | 读 `useRoute().query.theatre_round`：`onMounted` 与 `watch(() => route.query.theatre_round)` → 打开 `WritingPanel`（`open=true`、`mode="view"`）并传 `:initial-theatre-round="Number(...)"` |
| `WritingPanel.vue` | 新 prop `initialTheatreRound?: number \| null`。`open` 变 true 且该 prop 有值时：`theatreRoundId.value = String(...)` + **触发一次 `api.theatre(pid)` 拉 `theatreRecords`**（否则下拉 `theatreRound` computed 为 null，用户看到空选择器） |

**不硬编码路由名**：`workspace` 是既有 route name（`router/index.ts:30`）。

### 3.9 验收（B16 / B17 / B18）

- `tests/test_play_world.py`（追加）：
  - **建图**：2 个 scene 卡（其一声明 `neighbors: "旧仓库"`）→ `nodes` 里两边互相可达（反向边补齐）。
  - **全联通兜底**：2 个卡都不声明 neighbors → `adjacency == "fallback_fully_connected"`，任意移动 accepted。
  - **R13/R14/R15/R16/R17** 逐条各有测试（双向：合法移动 accepted、非法移动 `accepted=False` 且 `current` 不变）。
  - **不串状态**：分支 A 移动到 `旧仓库`，兄弟分支 B 的 `places.current` 仍是 `北港码头`（`aggregate` 天然按 `path` 祖先链）。
  - **跨场继承**：`seed_for_inherit` 带 `places`（`moves == []`、`current` 保留、`origin="inherited"`）。
  - **空则不出键（Z5）**：无 scene 卡 → `to_payload()` / `render_for_prompt()` / `project_public()` 三者**都不含 `"places"` 键**（与改造前逐字节相同的基线断言）。
  - **老数据兼容**：`from_payload({"version":"play-world-v1","objects":{...}})`（无 places）→ `Places()`，不抛。
- `tests/test_theatre.py`（**只追加**）：`Result` 不带 `move` 时 `round` 无 `move` 键、HOST prompt 与改造前逐字节相同（无地图）；带 `move` 时 `round.move` 落库。
- `tests/test_theatre_writer_snapshot.py`：既有 151 行**全绿**（无改动）。
- 前端：`TheatreView` 的 `data-testid="theatre-to-writing"` 点击后 `router.push` 的 query 含 `theatre_round`（vitest mock router）；`WritingPanel` 收到 `initialTheatreRound` 时 `theatreRoundId` 被预填且 lobby 被拉一次。

---

## 4. 大纲（C9 / C10）

### 4.1 C9 `/story-room` 的 `draft` 模式新增「先出提案」

#### 4.1.1 方案选型：加 `mode` 新值，**不加布尔字段**

| 方案 | 结论 | 理由 |
| --- | --- | --- |
| `Turn.propose_first: bool = False` | ❌ | 与 `mode` 存在非法组合（`discuss` + `propose_first` 语义冲突），校验逻辑要写交叉判断；且 `mode` 会被写进 `story_turn.payload["mode"]` 并在前端 StoryPlanView 渲染，布尔字段在响应里没有任何对应位 |
| **`Turn.mode: Literal["discuss","draft","manual","propose"]`** | ✅ | 一个字段表达一件事。既有三个值的语义与分支**一行不改**；新增值只多一个 `if` 分支 |

**`DeepTurn` 继承 `Turn`**，`proposal_id` 的 `exclude` 双处处理**不变**（`routers/story_plan.py:929-931`）。`mode="propose"` **不允许**配 `confirm_deep_planning`（`DeepTurn` 是 `/deep` 专用），无需额外守卫——`/deep` 端点收到的 `mode` 仍走原路径。

#### 4.1.2 校验与分支

```python
class Turn(StrictRequest):
    base: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    parent_id: int | None = Field(default=None, gt=0)
    message: str = Field(min_length=1, max_length=3000)
    mode: Literal["discuss", "draft", "manual", "propose"]      # ← 加一个值
    section: story.Section | None = None
    plan: story.Plan | None = None
    restart: bool = False
```

`create()` 里新增（在既有校验之后、`ask()` 之前）：

```python
    if body.mode == "propose":
        if body.section or body.plan is not None:
            raise HTTPException(422, "先出提案只接受方向说明，不能指定局部字段或提交完整总纲")
```

**既有校验的兼容性核对（逐条）**：

| 既有校验 | `mode="propose"` 时的结果 |
| --- | --- |
| `if not body.message.strip() or (body.mode == "manual") != (body.plan is not None): 422` | `(False) != (False)` → 通过 ✓ |
| `if body.section and (body.mode != "draft" or not draft): 422` | `section is None` → 通过 ✓ |
| `if body.mode == "draft" and discussion_only(body.message)` | 不触发（mode 不是 draft）；**提案路径要自己判一次**：`discussion_only(message)` 为真 → 422「你要求先讨论，请选『只讨论』」（与 draft 同款，防止作者写「先别出提案」被忽略） |
| `scope` 计算 | `mode != "draft"` → `scope = []` ✓ |

#### 4.1.3 提案分支的实现（复用既有 `outline_proposal`，不新写模型调用）

```python
    if body.mode == "propose":
        from app.generation import outline_proposal as proposal_mod
        from app.routers import outline_proposal as proposal_api

        context = proposal_api._context(project, body.message.strip(),
                                        previous=draft if isinstance(draft, dict) else None)
        db.rollback()                       # 不在模型调用期间占事务（学 routers/theatre.py:223）
        try:
            proposal, info = proposal_mod.generate(provider, context)
        except ValueError as exc:
            raise HTTPException(502, str(exc))
        answer = proposal.answer
        memo = memo                  # 提案不动备忘
        new = draft or {}
        proposal_row = proposal_api._persist(
            db, pid, signature=..., fingerprint=story.fingerprint(project, active),
            message=body.message.strip(), proposal=proposal, info=info,
            source="story_room", request_id=body.request_id)
```

**落库两条行**（**关键设计**）：

| 行 | kind | 作用 |
| --- | --- | --- |
| ① `AssistantMessage(kind="outline_proposal")` | 提案本体（供 `/outline-proposals/{id}/accept|revise|reject` 复用既有端点） |
| ② `AssistantMessage(kind="story_turn")` | 本轮**对话**（`answer = proposal.answer`、`plan = 原 draft`、`payload["proposal_id"] = ①.id`、`payload["mode"]="propose"`） |

**为什么两条都要**：`detail()` / `lineage()` / `get_turn()` / `rows()` 全部只认 `story.TURN`；现有 `checks`（如 `parent.payload["base"]`、`current`/`parent_id` 链）也都建立在 `story_turn` 上。只写提案行会让 `/story-room` 的会话连续性断掉（前端 StoryPlanView 依赖 `conversation` 链）。写两条 = **会话链零改动** + **提案复用既有四端点**。

`detail()` 加一个派生字段（`routers/story_plan.py:412-414`）：

```python
    proposal = None
    if payload.get("proposal_id"):
        row_p = db.get(AssistantMessage, int(payload["proposal_id"]))
        if (row_p is not None and row_p.project_id == pid
                and row_p.kind == outline_proposal.KIND):
            proposal = outline_proposal_router._out(row_p)
    return dict(id=tid, conversation=lineage(db, pid, row), audit=audit,
                proposal=proposal,
                **{k: v for k, v in payload.items() if k not in (
                    "signature", "report", "report_source", "edit_number", "preserve")})
```

> `proposal_id` 本身也会随既有 `**{...}` 摊平出现（它不是 5 个被排除键之一）→ 响应里既有 `proposal_id` 也有 `proposal`（对象）。**只增不改**。

#### 4.1.4 前端（C9 前端）

`StoryPlanView.vue`：`mode` 选择器加第 4 项 `propose`（label「先出提案」，说明「只出全书简介与分卷走向，确认后再展开细节」）。提交后响应里的 `proposal` 渲染成提案卡（三个按钮已由 C3 提供 → 直接调 `/outline-proposals/{id}/accept|revise|reject`）。

#### 4.1.5 验收

- `Turn.model_validate({... mode:"propose"})` 通过；`mode="propose"` + `section="overview"` → 422；+ `plan={...}` → 422。
- 端到端（fake provider 返回合法提案 JSON）：`POST /story-room` `mode="propose"` →
  - 响应 `proposal.status == "pending"`、`plan` 未变、`outline` 未被写（查 `project.outline`）
  - `GET /story-room`（room）能看到这条 `story_turn`（会话不断）
  - `POST /outline-proposals/{id}/accept` 能正常接受（既有端点）
- **不影响** `tests/test_story_plan.py` / `test_story_plan_pipeline.py`（`mode` 既有三值的路径逐字节不变）。

### 4.2 C10-a 提案态与 `outline_qa.gate` 联动

#### 4.2.1 为什么不能直接调 `evaluate_gate`（Z3）

`evaluate_gate(outline: list[str], timeline, characters, ...)`（`outline_qa/gate.py:55`）的第 113-114 行：

```python
if not outline:
    blocking.append("章纲为空")
```

提案态 `project.outline` 为空（`_precondition_propose_outline` 的前提就是 `has_outline == False`）→ **必然 block**。而提案本身只有 `overview` + `volumes`，没有章级章纲 —— 硬造一份假章纲去喂 gate，等于用一个必然误报的判据做阻断。

#### 4.2.2 方案：**分卷级确定性门禁** `proposal_gate()`

```python
# backend/app/generation/outline_proposal.py（新函数）
def proposal_gate(proposal: Proposal) -> dict:
    """提案态的分卷级确定性门禁（**不跑 evaluate_gate**）。

    复用 outline_qa 的确定性判据（不新写相似度算法）：
      - `find_adjacent_duplicates(rows, threshold=0.4, stopwords=[])`
        → 相邻卷的 goal 模板化重复 → blocking
      - `check_titles(rows, max_repeat=3, max_duplicate_types=5)`
        → 卷名重复 → warning
    提案专属两条：
      - synopsis 与 ending 的二元组重合 ≥ 0.8 → warning（结局只是复述梗概）
      - volumes 末尾章 < 2 → 已在 Proposal.contiguous 拦（这里只兜底）

    `rows` = 每卷渲染一行 `f"第{v.start}卷《{v.title}》：{v.goal}；转折：{v.turn}"`
    ⚠️ 用「卷」不用「章」：`evaluate_gate._chapter_numbers` 认 `第N章`，
       喂「第N章」会被误当章号 → 章号不连续误报。

    Returns: {"status": "pass"|"warn"|"block", "blocking": [...], "warnings": [...],
              "checks": {...}, "source": "proposal_gate_v1"}
    """
```

#### 4.2.3 联动点：`accept` 的 `deep=true` 前跑一次

```python
# routers/outline_proposal.py: accept_proposal（:286）
    gate = outline_proposal.proposal_gate(proposal)
    if body.deep and gate["status"] == "block":
        raise HTTPException(409, "提案未通过门禁：" + "；".join(gate["blocking"][:3]))
    # 留痕（写进 payload，不额外建行）
    row.payload = {**row.payload, "gate": {**gate, "generated_at": _now()}}
```

- `status == "warn"` → 放行，响应里带 `gate` 让前端在卡上提示。
- `status == "block"` → **409，不允许深入**（= PRD「提案通过门禁才允许深入」）。
- `deep=false`（快速粗纲）→ **不拦**（它本来就只是 `plan_outline`，不展开细节；门禁的意义在「深入」）。

**这条是对 C10 的实现级解读**，PRD 原文没有区分「提案门禁」与「章纲门禁」（§3.6 只写「提案通过门禁才允许深入」）。列为 **§7-U3 待拍板**。

#### 4.2.4 验收

- `proposal_gate` 单测：
  - 8 卷但相邻两卷 goal 高度相似（≥0.4）→ `status == "block"`，`blocking` 有可读原因。
  - 卷名全用「第一段/第二段/…」→ `warnings` 有 `check_titles` 的重复类型提示。
  - 干净提案 → `status == "pass"`。
  - **双向**：`block` 时 `accept(deep=true)` → 409 且 `outline_proposal.payload["status"]` 仍是 `pending`（没被消费）；`pass`/`warn` 时 → 200 且 `payload["gate"]` 落库。
- 既有 `tests/test_outline_qa_*.py`（十来个文件）**全绿**（`outline_qa/gate.py` 一行未改）。

### 4.3 C10-b `repair` 端点的前端入口

**现状**：`routers/outline_qa.py:140` `POST /{project_id}/outline/qa/repair` 存在；`client.ts` **没有**封装；`ChapterOutlineView.vue` 的 QA 面板有 门禁 / 语义体检 / 去重 / 应用改写 四个按钮，**没有 repair**。

**三处改动**：

| 文件 | 改动 |
| --- | --- |
| `frontend/src/api/client.ts`（紧跟 `startOutlineQaDedup:2579`） | 新增 `startOutlineQaRepair(projectId, body: {from_chapter?, to_chapter?, severity?, max_chapters?}) → request<{status: string; job_id?: number}>(.../outline/qa/repair, jsonInit("POST", body))` |
| `frontend/src/views/ChapterOutlineView.vue` | ① `qaRunning` 的联合类型扩 `"repair"`；② `watchQaJob` / `rememberQaJob` 的 `kind` 联合扩 `"repair"`（**Z4**：`:781` 的守卫 `kind !== "audit" && kind !== "dedup"` → 改成 `!["audit","dedup","repair"].includes(kind)`，否则按钮点了静默无反应）；③ 按钮 `<button data-testid="qa-repair" :disabled="qaRunning !== null" @click="runQaRepair">修复章纲</button>`；④ `runQaRepair()` 与 `runQaAudit()` 同构（`startOutlineQaRepair` → `rememberQaJob(id,"repair")` → `watchQaJob(id,"repair")`）；⑤ `qaRunningLabel` 映射加 `repair: "修复章纲"` |
| 同上 | repair 的 job 结果形状要按 `run_qa_repair_job` 的 `result` 实际字段渲染（工程师开工时先读该函数的返回值，别照抄 audit 的 `issues` 形状） |

#### 4.3.1 验收

- 前端 vitest：`runQaRepair` 会调 `api.startOutlineQaRepair` 并把 `job_id` 交给 `watchQaJob(kind="repair")`；`kind="repair"` 不被守卫吞掉（断言 `rememberQaJob` 被调用、`qaRunning === "repair"`）。
- 后端不改（复用既有端点）。
- 既有 `tests/test_outline_qa_*.py` 全绿。

---

## 5. P4 挂账（4 条）

| # | 问题 | 文件:行 | 改动 | 验收 |
| --- | --- | --- | --- | --- |
| **B4-O2** | `generate()` 干净返回时 `info["violations"]` 是上一轮残留 | `outline_proposal.py:217-222` | 把 `info["violations"] = violations` **上移到 `if not violations:` 之前**（1 行） | 构造「第 1 轮越界、第 2 轮干净」的 fake provider：`info["truncated"] is False` **且** `info["violations"] == []` |
| **B3-O2** | `world_state_warning` 拼原因不滤空串 → 出现「：；；」 | `theatre.py:207-211` | `reasons = "；".join(r for r in (str(item.get("reject_reason") or "").strip() for item in dropped[:3] if isinstance(item, dict)) if r)` —— 加最外层 `if r` 过滤 | 构造 3 条 `reject_reason=""` 的 dropped → 返回值**不含**「：；」/「；；」；构造带原因的可读 |
| **B2-O2** | `POST /play/sessions` 幂等重放也返回 201 | `routers/play.py:222-226`、`:249-251` | 端点签名加 `response: Response`；两条重放分支（提前 `existing is not None` 与 `IntegrityError` 兜底）里 `response.status_code = 200` | 首次 201、重放 200、signature 不符 409。**必须把 `tests/test_play_sessions.py:125` 改成 `assert first.status_code == 201 and again.status_code == 200`**（Z1，需 team-lead 确认） |
| **B2-O4** | `GET /play/sessions` 每局一次 `_branch_rows`（N+1） | `routers/play.py:195-203` | **建议不改**（局数很少，收益接近零）。若顺手做：`_row_out(db, pid, row, turns=None)` 让 `list_sessions` 一次查全部 `theatre_turn` 后按 `path[0]` 分组传入 | 记录备查即可 |

---

## 6. 任务列表（单次门禁，按实现顺序）

> 本轮**一次实现完、只跑一次全量门禁**（T5.9）。任务按实现依赖排，不按批次跑门禁。
> 文件路径省略 `backend/` / `frontend/` 前缀时按上下文。

| 任务 | 需求 | 关键文件 | 依赖 | 验收（可执行） | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T5.1 去 AI 味：豁免 + 记忆进主链** | A9 + A12 | `generation/ai_flavor_catalog.py`（`scan/locate_all/rewrite_reasons` 加 `exempt`）、`generation/deslop_guard.py`（`flagged_sentences/build_report/deslop_rewrite_once/_prompt` 加 `exempt`+`lessons`）、`generation/engine.py`（`_flavor_exemptions` / `_deslop_lessons` 新增；`_catalog_rewrite_reasons` 与 `_deslop_guard` 透传）、`routers/deslop.py`（`GET/PUT /deslop-exemptions`）、`tests/test_deslop_exemptions.py`（新）、`tests/test_deslop_lessons.py`（新） | — | ① 缺省 `exempt=()` 时 `scan()` 输出与改造前**逐字节相同**（回归基线断言）；② 豁免 `p_dash` 后 `enforced == []` 且 `rewrite_reasons() == []`；③ 未知 rule_id → 422；9 条 → 422；④ 有 memory 时 rewrite prompt 含该教训，无 memory 时 prompt 与改造前逐字节相同；⑤ `flagged_ineffective=True` 的行不进 prompt；⑥ 读记忆抛异常仍返回 `(text, info)` | +170 / +150 |
| **T5.2 再跑一次端点 + 隐式状态跟随** | A11 + A10(后端) | `generation/engine.py`（`_deslop_guard` 加 `force_mode`）、`routers/deslop.py`（`POST /generations/{gid}/deslop-rerun`）、`ai_detection/engine.py`（`:136` `status: mode`）、`tests/test_deslop_rerun.py`（新）、`tests/test_implicit_ai_detection.py`（追加） | T5.1（`_deslop_guard` 已带 `exempt`/`lessons`） | ① **源码级**：`routers/deslop.py` 不含 `while rounds <` / `deslop_rewrite_once`（只能借 `engine._deslop_guard`）；② 双向：可改→`applied=true`+正文变+`rounds>=1`；干净→`applied=false`+正文逐字节不变；③ `expected_text_version` 不符 409、项目开关 `off` 409、无 provider 503；④ `original_text` 只在首次写入，二次 rerun 保留首次原稿；⑤ `detect(..., mode="report")["status"] == "report"`，`mode="shadow"` 输出与改造前逐字节相同 | +200 / +60 |
| **T5.3 地图与场景移动** | B16 + B17 | `generation/play_world.py`（`PlaceNode`/`PlaceMove`/`Places`/`build_places`/`_apply_move`/`to_payload`/`from_payload`/`render_for_prompt`/`project_public`/`seed_for_inherit`）、`generation/theatre.py`（`PlaceMove` 模型 + `Result.move`、`advance()` 落库 + `_place_rule`、`runtime_places()`、`freeze()` 加 `place_nodes`）、`tests/test_play_world.py`（追加）、`tests/test_theatre.py`（只追加） | —（与 T5.1/T5.2 并行） | ① 空则不出键：无 scene 卡时 `to_payload`/`render_for_prompt`/`project_public` **都不含 `"places"`**（逐字节基线）；② 反向边补齐 + `fallback_fully_connected`；③ R13–R17 逐条双向；④ 兄弟分支不串 `current`；⑤ `seed_for_inherit` 带 `places` 且 `moves == []`；⑥ 老 payload 无 `places` → `Places()` 不抛；⑦ 无地图时 HOST prompt 逐字节不变；⑧ `test_theatre.py` 既有 445 行全绿；⑨ `test_theatre_writer_snapshot.py` 151 行全绿 | +330 / +120 |
| **T5.4 提案入口 + 提案门禁** | C9 + C10(a) | `routers/story_plan.py`（`Turn.mode` 加 `propose`、`create()` 提案分支、`detail()` 加 `proposal`）、`generation/outline_proposal.py`（`proposal_gate()`）、`routers/outline_proposal.py`（`accept` 联动 409 + `payload["gate"]`）、`tests/test_outline_proposal_storyroom.py`（新） | —（与 T5.1–T5.3 并行） | ① `mode="propose"` + `section`/`plan` → 422；② 端到端：响应有 `proposal`、`project.outline` 未变、`GET /story-room` 仍能看到该 `story_turn`；③ `proposal_gate` 双向（相邻卷相似→block；干净→pass）；④ `block` 时 `accept(deep=true)` → 409 且提案仍 `pending`；⑤ 既有 `test_story_plan.py` / `test_story_plan_pipeline.py` 全绿 | +230 / +150 |
| **T5.5 P4 挂账 3 条** | P4 | `generation/outline_proposal.py`（B4-O2）、`generation/theatre.py`（B3-O2）、`routers/play.py`（B2-O2）、`tests/test_play_sessions.py`（**改期望值 201→200**，Z1） | —（独立，随时可做） | ① B4-O2：`truncated=False` 时 `violations == []`；② B3-O2：空 `reject_reason` 不产生「；；」；③ B2-O2：首次 201 / 重放 200 / 冲突 409；④ B2-O4 不做（记录在文档） | +30 / +10 |
| **T5.6 前端：L3 文风引擎折叠节** | A8 + A9(前端) + A10(前端) | `components/DeslopReport.vue`（新）、`views/ProjectWorkspace.vue`（挂载）、`api/client.ts`（3 个封装）、`api/types.ts`（`DeslopRerun` / `DeslopExemptions` / `DeslopImplicit`）、`components/DeslopReport.spec.ts`（新） | T5.1, T5.2 | ① 折叠节默认关闭；② 只渲染 `label`，断言文本不含任何 `rule_id` 形态；③ N 行前后分 + 拒绝原因 + diff（走 `compareManuscripts`）；④ `restored=true` → 还原按钮 disabled；⑤ `textVersion` 空 → 两个按钮 disabled；⑥ `risk_level="high"` **不产生** `issues` 条目；⑦ `WritingPanel` 的 `data-testid="deslop-line"`/`deslop-switch"` 仍存在且**没有新增**常驻元素（V7） | +300 / +80 |
| **T5.7 前端：地图面板 + 一键送入正文** | B16(前端) + B18 | `views/TheatreView.vue`（地点段 + `theatre-to-writing`）、`api/theatre.ts`（`WorldPlaces`/`PlaceNode`/`MoveLog`）、`views/ProjectWorkspace.vue`（route.query 传递）、`components/WritingPanel.vue`（`initialTheatreRound` prop + lobby 预拉） | T5.3 | ① 无 `places` 时整段不渲染；② 点 chip 只预填 action、不发请求；③ 点 `theatre-to-writing` → `router.push({name:"workspace", query:{theatre_round}})`；④ `WritingPanel` 收到 prop 时下拉被预填且只拉一次 lobby | +220 / +70 |
| **T5.8 前端：提案入口 + repair 入口** | C9(前端) + C10(b) | `views/StoryPlanView.vue`（`propose` 模式 + 提案卡）、`views/ChapterOutlineView.vue`（repair 按钮 + `kind` 联合扩 `repair`）、`api/client.ts`（`startOutlineQaRepair`） | T5.4 | ① `propose` 模式提交后渲染提案卡（三按钮复用）；② `qa-repair` 按钮存在且 `watchQaJob(kind="repair")` 不被守卫吞（断言 `rememberQaJob` 被调）；③ `npm run build` + `vitest` 绿 | +200 / +60 |
| **T5.9 全量门禁 + 零 DDL 复核** | B10 | — | T5.1–T5.8 | ① `tests=5766+ failures=0 errors=0 skipped=2`（**XML 读数**，带 HEAD）；② `git diff --stat backend/app/models.py backend/app/db.py` 为空；③ 不 push | — |

### 6.1 依赖图

```mermaid
graph TD
    T51["T5.1 A9豁免 + A12记忆进主链"] --> T52["T5.2 A11再跑一次 + A10后端"]
    T51 --> T56["T5.6 前端 L3 折叠节<br/>A8+A9+A10"]
    T52 --> T56
    T53["T5.3 B16地图 + B17节点"] --> T57["T5.7 前端地图 + B18送入正文"]
    T54["T5.4 C9提案入口 + C10门禁"] --> T58["T5.8 前端提案 + repair"]
    T55["T5.5 P4 三条挂账"]
    T56 --> T59["T5.9 全量门禁 + 零DDL"]
    T57 --> T59
    T58 --> T59
    T55 --> T59
```

**可并行**：`T5.1`→`T5.2` 一条线；`T5.3`、`T5.4`、`T5.5` 三条独立线（不同文件、不同测试）；`T5.6` 在 `T5.1/T5.2` 后；`T5.7` 在 `T5.3` 后；`T5.8` 在 `T5.4` 后。

### 6.2 三条硬风险

| 风险 | 落位 | 说明 |
| --- | --- | --- |
| **空则不出键（Z5）** | T5.3 + T5.5 | `places` 在无节点时不写进 `to_payload` / `render_for_prompt` / `project_public` —— 否则 `test_play_world.py` 与 `test_theatre_writer_snapshot.py` 的形状断言会红 |
| **`scan()` 缺省行为逐字节不变** | T5.1 | `exempt=()` 的默认路径必须是原路径。任何「顺手重构 `scan`」都会打穿 `test_ai_flavor_catalog.py`（232 行）与 `test_deslop_guard.py` 的护栏基线 |
| **幂等重放的期望值变更（Z1）** | T5.5 | `test_play_sessions.py:125` 必须从 `== 201` 改成「首次 201 / 重放 200」。**开工前要让 team-lead 明确批准这一处既有测试的期望值修改** |

### 6.3 四项「不能提前开工」的守卫

| 项 | 阻塞 |
| --- | --- |
| T5.6（前端 L3） | 必须等 T5.1 的豁免端点 + T5.2 的 rerun 端点上线，否则三个按钮里两个打空 |
| T5.7（地图前端） | 必须等 T5.3 的 `world_state.places` 形状定稿 |
| T5.8（提案前端） | 必须等 T5.4 的 `detail.proposal` + `Turn.mode="propose"` |
| T5.2（rerun） | 必须等 T5.1 把 `exempt`/`lessons` 加进 `_deslop_guard`，否则 rerun 与生成链的判据不一致（同一段文本两套口径） |

---

## 7. 待明确事项 —— **全部已拍板（team-lead 已批准，实现时按下表结论执行，不要再问）**

> 2026-10 定稿：U1 / U2 / U3 由 team-lead 明确批准按本表「我的判断」列执行；U4 / U5 记录备查。
> **工程师开工时这三项是已决事项，不是开放问题。**

| # | 事项 | 结论（已批准） | 理由 | 状态 |
| --- | --- | --- | --- | --- |
| **U1** | 修 B2-O2 必须改 `tests/test_play_sessions.py:125` 的期望值（`== 201` → 首次 201 / 重放 200） | **改**。这是修正预期值，不是放宽断言（201→200 是**更严格**的语义：幂等重放不该宣称「创建」） | 铁律是「不放宽断言、不加 skip、不改期望值让测试变绿」——但这里是**行为变了、期望值跟着变**（正是 PRD/QA 要求的行为）。不改则 B2-O2 无法修 | ✅ team-lead 已批准；已核实该行原文是 `assert first.status_code == again.status_code == 201` |
| **U2** | `deslop-rerun` 成功后摘要与正文不一致（rerun 不改摘要，restore 才改） | **不静默**：置 `quality["deslop"]["summary_stale"] = true`，响应带 `summary_stale: true`，L3 显示「摘要未同步，可重生成本段摘要」。**不在 rerun 里调 `provider.summarize`** | rerun 是「再改一次正文」，摘要仍是上一版正文的摘要。静默会让摘要说 A、正文是 B——正是 §2.5 记载的那条教训。走 `summarize` 又会把「作者点一下」变成「多一次模型调用」 | ✅ team-lead 已批准（「不额外烧 LLM」） |
| **U3** | C10 的「提案门禁」是否接受改成分卷级 `proposal_gate()`（复用 `find_adjacent_duplicates` + `check_titles`），而不是 `evaluate_gate` | **接受**。`evaluate_gate` 对空章纲必然 `block("章纲为空")`，硬套等于「提案永不允许深入」= 功能死 | 见 §4.2.1（Z3）。另一条路是等提案被接受并生成章纲后再跑 gate（那已经是「深入之后」了，不满足「通过门禁才允许深入」） | ✅ team-lead 已批准；已核实 `gate.py:113` 确为 `if not outline: blocking.append("章纲为空")` |
| **U4**（补） | `places` 邻接表「全联通兜底」是否可在作者未声明 `neighbors` 时自动生效 | **可**，但 `adjacency` 字段必须写明 `"fallback_fully_connected"`，且 HOST 提示词在兜底态**不下发** `move` 约束（不鼓励无图乱走） | 没有兜底则「作者只建了场景卡没写邻接表 → 地图完全走不动」= 假功能；有兜底但不标注则作者无法分辨 | ✅ 记录备查 |
| **U5**（补） | B2-O4（N+1）是否顺手修 | **不修**，只记录 | 局数极少（一项目通常 1–3 局），改善接近零，改动反而多一个函数签名（`_row_out(db, pid, row, turns=None)`） | ✅ 记录备查 |

---

## 8. 共享知识增量（补齐 `ARCH-core3.md` §6）

### 8.1 命名

| 类别 | 规范 | 例 |
| --- | --- | --- |
| 后端「移动声明」类 | `theatre.PlaceMove`（`to/cost/reason`） | 与前端 TS `Move`（角色行动）**不同层不同语义**，别混 |
| 后端「移动留痕」类 | `play_world.MoveLog` | 与 `PlaceMove` 区分 |
| 前端 TS「角色行动」 | `Move`（既有，`api/theatre.ts`） | **不改名** |
| 豁免键 | `plot_bible["ai_flavor_exemptions"]` | 值是 **rule_id** |
| 提案门禁 | `outline_proposal.proposal_gate()` / `proposal_gate_v1` | 与 `outline_qa.gate.evaluate_gate` 区分 |

### 8.2 新增 TS 类型（`api/types.ts` / `api/theatre.ts`，**不新增类型文件**）

```ts
// api/types.ts
export interface DeslopExemptions { exemptions: string[]; rules: { id: string; label: string; category: string; severity: string }[] }
export interface DeslopRerunResult {
  generation_id: number; text_version: string; applied: boolean;
  summary_stale?: boolean;
  deslop?: GenerationQuality["deslop"];
}
export interface DeslopRerun { count: number; at: string; before_text_version: string; applied: boolean;
  passes: { rounds: number; stop_reason: string; before_score: number; after_score: number;
            rounds_detail: { round: number; before_score: number; after_score: number;
                             applied: boolean; reason: string; attempt?: number }[] }[] }
export interface OutlineProposalGate { status: "pass" | "warn" | "block"; blocking: string[]; warnings: string[];
  checks?: Record<string, unknown>; source?: string; generated_at?: string }

// api/theatre.ts
export interface PlaceNode { location: string; time: string; atmosphere: string; senses: string;
  card_id: number | null; neighbors: string[]; origin: string }
export interface MoveLog { turn_id: number; seq: number; to: string; origin_from: string;
  cost: number; reason: string; accepted: boolean; reject_reason: string }
export interface WorldPlaces { current: string | null; nodes: Record<string, PlaceNode>;
  moves: MoveLog[]; spent: number; adjacency: string; budget: number | null; origin: string }
```

`GenerationQuality["deslop"]` 追加 `rerun?: DeslopRerun`；`GenerationQuality` 追加 `deslop.summary_stale?: boolean`。

### 8.3 状态机增量

| 对象 | 增量 |
| --- | --- |
| `theatre_turn.payload["places"]` | `current` 只能沿 `nodes[current].neighbors` 迁移（`declared` 态）；被拒的移动不改变 `current` |
| `outline_proposal` | 新增第 4 个终态前检查：`accept(deep=true)` 时 `gate.status == "block"` → **不消费提案**（仍 `pending`） |
| 去 AI 味「再跑一次」 | 不引入新状态；`restored: true → false`（rerun 成功后），`rerun.count` 单调递增 |

### 8.4 测试纪律（沿用 + 本轮新增两条）

| 类别 | 要求 |
| --- | --- |
| **「缺省路径逐字节不变」**（本轮新增） | 任何给既有函数新增可选入参/新增 JSON 键的改动，都必须有一条「不传新参数 / 新键为空时输出与改造前逐字节相同」的基线断言（`scan(exempt=())`、`to_payload()` 无 places、`_prompt(lessons="")`） |
| **删除/收敛类改动要源码级断言**（沿用） | A11 必须断言 `routers/deslop.py` 里没有第二套多轮循环；A12 必须断言 prompt 里没 memory 时无变化 |
| 双向测试（沿用） | 豁免 / 移动 / 提案门禁 / rerun 全部要「达标采纳 + 不达标拒绝」两侧 |
| 门禁（沿用） | `export PYTEST_DEBUG_TEMPROOT=<全新空目录>` + `--basetemp=<全新目录>` + `--junitxml=<路径>`；**只从 XML 读** `tests/failures/errors/skipped` |

---

## 9. 验收标准映射（PRD ↔ 本设计）

| PRD 判据 | 落位 | 本设计的断言 |
| --- | --- | --- |
| A V1–V7（A1–A7） | 已由批次 1 交付 | 本轮必须**全绿不回退**：`test_ai_flavor_catalog.py` / `test_deslop_guard.py` / `test_deslop_rounds.py` / `test_deslop_restore.py` |
| **A8** L3 折叠节 + 还原按钮 | T5.6 | `DeslopReport.spec.ts`：折叠默认关闭、只显 label、N 行前后分、diff、还原按钮在节内且 `restored` 后 disabled |
| **A9** 豁免 | T5.1 + T5.6 | `test_deslop_exemptions.py`：豁免后 `enforced==[]` + `rewrite_reasons()==[]`；`PUT/GET` 往返；422 边界 |
| **A10** `status` 跟随 `mode` + risk 进 L3 | T5.2 + T5.6 | `test_implicit_ai_detection.py`：`status == mode`；前端折叠节渲染 `risk_level` 且不产生 `issues` |
| **A11** 再跑一次 | T5.2 + T5.6 | `test_deslop_rerun.py` 双向 + 源码级「无第二套循环」 |
| **A12** 记忆进主链 | T5.1 | `test_deslop_lessons.py`：有记忆进 prompt、无记忆逐字节不变、flagged 记忆不进 |
| B V1–V9（B1–B15） | 已由批次 1–3 交付 | 全绿不回退（`test_theatre.py` / `test_theatre_writer_snapshot.py` / `test_play_world.py` / `test_play_sessions.py` / `test_rulesets_tabletop.py`） |
| **B16** 地图与移动 | T5.3 + T5.7 | `test_play_world.py`：建图/反向边/兜底/R13–R17/分支隔离/继承/空则不出键 |
| **B17** 复用 scene 卡 | T5.3 | `runtime_places()` 单测：location/time/atmosphere/senses 进 node；`place_nodes` 在根行冻结；**不进 `engine_cards`**（断言 `len(engine_cards)` 不变） |
| **B18** 一键送入正文 | T5.7 | 前端：`theatre-to-writing` → `router.push(query.theatre_round)` → `WritingPanel.theatreRoundId` 预填 |
| C V1–V7（C1–C8） | 已由批次 4 交付 | 全绿不回退（`test_outline_proposal.py`） |
| **C9** `/story-room` 先出提案 | T5.4 + T5.8 | `test_outline_proposal_storyroom.py`：`mode="propose"` 端到端 + `detail.proposal` + `project.outline` 未变 |
| **C10** 提案门禁 + repair 入口 | T5.4 + T5.8 | `proposal_gate` 双向 + `accept(block)→409` 且提案仍 pending；前端 `qa-repair` 可用 |
| 零 DDL | T5.9 | `git diff --stat backend/app/models.py backend/app/db.py` 为空 |
| 5766 口径门禁 | T5.9 | XML 读数 `tests=5766+ failures=0 errors=0 skipped=2` |

---

## 10. 交付前自检

- [ ] `models.py` / `db.py` 零改动
- [ ] 零新增 `AssistantMessage.kind`
- [ ] `places` 空则不出键（三处：`to_payload` / `render_for_prompt` / `project_public`）
- [ ] `scan(exempt=())` / `_prompt(lessons="")` 输出与改造前逐字节相同
- [ ] `deslop_rewrite_once` 的 before / after 用**同一份** `exempt`
- [ ] `routers/deslop.py` 里**没有**第二套多轮循环
- [ ] `Result.move` 是可选字段、无移动时 `round` 不出 `move` 键
- [ ] 无地图时 HOST prompt 逐字节不变
- [ ] `Turn.mode` 既有三值路径逐字节不变
- [ ] `watchQaJob` 的 `kind` 守卫已扩到 `repair`（Z4）
- [ ] `test_play_sessions.py:125` 期望值已按 U1 批准修改
- [ ] `outline_qa/gate.py` 一行未改
- [ ] L3 折叠节不显示 rule_id / 阈值 / 正则；常驻元素仍 ≤ 1 行 + 1 开关
- [ ] 只跑一次全量门禁，XML 读数，未 push
