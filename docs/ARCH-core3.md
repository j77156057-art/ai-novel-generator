# 架构设计：去 AI 味引擎化 / 文游分区与世界状态引擎 / 大纲两段式

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `5d58e54`（父提交 `7753631` 阶段 D） |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 需求来源 | `docs/PRD-core3.md`（669 行，唯一来源，编号 A1–A12 / B1–B18 / C1–C10） |
| 文档性质 | 架构设计 + 任务分解（只写「怎么实现」，不重设计需求） |
| 门禁口径 | 5766 用例，只认 XML JUnit |

---

## 0. 开工前必须知道的 6 个坑（全部已取证，会直接导致返工）

> 这一节是本文档最高价值的内容。**每一条都是我在读代码时发现的、PRD 未覆盖或描述有偏差的地方。** 工程师按 PRD 字面实现会踩坑。

| # | 坑 | 证据 | 后果 | 本文档的处置 |
| --- | --- | --- | --- | --- |
| **X1** | **`backend/app/generation/world_state.py` 已经存在**（152 行，是「写后检查末章」的写作用模块，与文游无关），且 `app/ai_detection/world_state.py` 也存在 | `ls backend/app/generation/world_state.py`；`world_memory.py:11` `from app.ai_detection import world_state as audit` | PRD B1 要求「新增 `generation/world_state.py`」→ **直接覆盖既有模块，`world_memory.py` / `plot_progress` 链路全断** | 文游世界状态引擎改名 **`backend/app/generation/play_world.py`**（§3.1）。**PRD B1 的文件名按此修正** |
| **X2** | **PRD §2.3 的规则分类数错了**：写「17 条 `literal`（`t_*`）+ 6 条 `regex`」，但 `t_*` 共 17 条里有 **4 条是 regex**（`t_negation` / `t_summary` / `t_jargon` / `t_yuqi`）。实际 `literal` = **13** 条，`regex` = **6** 条 | `ai_flavor_catalog.py:161-278` 逐条核对 | 分类表与实现对不上，工程师会以为漏了 4 条 | §2.1 给出**逐条 35 行**的权威分类表（含 metric / 定位粒度 / 与 `count` 的关系） |
| **X3** | **删 `_label()` 的四条正则会打破既有测试**：`backend/tests/test_deslop_guard.py:38-40` 断言 `{"凝视动作","冒号揭示"} ⊆ {item["label"] for item in report["flagged"]}`——**集合精确匹配**，而 catalog 的 `Rule.label` 是「凝视动作密集」「冒号揭示密集」 | `test_deslop_guard.py:35-40`；`ai_flavor_catalog.py:250,256` | 删正则后 label 变长 → 既有测试红 | 引入 **`FLAG_LABELS: dict[rule_id, 短标签]`**（键是 rule_id，**不是正则**）。判定统一走 `locate()`，标签表保留 → **正则删除 + 测试仍绿**（§2.2） |
| **X4** | **`flagged_sentences()` 不能按「是否超阈值」过滤**：`p_colon_reveal` 阈值 3，`test_deslop_guard.py` 的 `ORIGINAL` 只有 1 处冒号；若只标记 exceeded 规则，`"冒号揭示" in labels` 失败 | `ai_flavor_catalog.py:257`（threshold=3）；`test_deslop_guard.py:31,38-40` | 同上 | `flagged_sentences()` **保持「不看阈值」语义**，对全部 34 条可定位规则取命中句，按规则优先级取前 K=12（§2.2） |
| **X5** | **`story_plan.Architecture.timeline` 是必填**（`min_length=2`），且 pipeline 在 `artifacts["architecture"]` 存在时**仍会 `Architecture.model_validate`** | `story_plan.py:114`；`story_plan_pipeline.py:981-983` | PRD C5「提案的 overview+volumes 直接预置为 `artifacts["architecture"]`」→ **ValidationError，深入态直接崩** | `outline_proposal.to_architecture()` **确定性地合成 timeline**（每卷起始章一个 Event + 末章一个收束 Event），并加 `last >= 2` 硬约束（§4.4） |
| **X6** | **`secrets.randbelow` 被既有测试 monkeypatch 到 `theatre.stage.secrets`** 且断言 `roll.assert_called_once_with(20)` + `check == dict(roll=12, difficulty=12, success=True)` | `tests/test_theatre.py:406-422` | B13 若把掷骰搬进 `rulesets/tabletop.py`、或改默认值 → **既有测试红** | **骰子必须仍由 `theatre.advance()` 掷、恰好一次**；ruleset 只接收 `roll` 入参；**无规则配置时 `difficulty` 必须仍是 12、修正为 0**（§3.8） |

**另有 3 条「不要动」的既有语义**（PRD 已提，此处给出精确行号）：

| 不动 | 位置 | 依赖它的测试 |
| --- | --- | --- |
| `writer_snapshot()` 的 `path` 链校验 | `theatre.py:141-158` | `tests/test_theatre_writer_snapshot.py:140-151` |
| `writer_snapshot()` 的秘密隔离（`private_values` / `public_text`） | `theatre.py:165-175` | 同上 `:121-126`（扫 11 个私密串） |
| `models.py` / `db.py` | 全文 | 铁律 2（`git diff --stat` 必须为空） |

---

## 1. 全局技术决策

### 1.1 架构模式

| 层 | 模式 | 说明 |
| --- | --- | --- |
| 后端 · 世界状态 | **纯函数内核 + 薄适配层** | `play_world.py` 零 DB、零 LLM、零 IO，可逐函数单测；`theatre.py` / `routers/play.py` 只做适配 |
| 后端 · 规则层 | **策略模块**（每款游戏一个纯函数模块，不进 DB） | `generation/rulesets/tabletop.py` |
| 后端 · 去 AI 味 | **检测（纯函数）/ 重写（LLM）/ 护栏（纯函数）三层分离**，沿用现状 | `ai_flavor_catalog` → `deslop_guard` → `engine._deslop_guard` 循环 |
| 后端 · 大纲 | **提案态前置闸门**，不改既有八阶段 | `outline_proposal.py` + `story_plan_pipeline` 的 `if role in artifacts` 复用 |
| 前端 | 现有 Vue3 + `<script setup>` 组合式，**不引入新状态库** | 状态面板改为读后端投影（B8） |

### 1.2 零 DDL 落点总表（**证明**）

| 新数据 | 落点 | 容量 | 是否 DDL |
| --- | --- | --- | --- |
| 世界状态快照（每回合） | `AssistantMessage(kind="theatre_turn").payload["world_state"]` | ~1–8 KB/回合 | ❌ `payload` 是 `JSON`（`models.py:1944`） |
| 一局（session）元数据 | `AssistantMessage(kind="play_session").payload` | ~0.5 KB/局 | ❌ `kind` 是 `String(32)`（`models.py:1942`），`"play_session"` 12 字符 |
| 存档点 | `play_session.payload["checkpoints"]` | 每点 ~120 B | ❌ |
| 被丢弃的 `changes` | `theatre_turn.payload["round"]["dropped"]` | ≤8 条/回合 | ❌ |
| 去 AI 味原稿 / 轮次 / 停止原因 | `generations.quality_json` 的 `deslop` 键 | 6–15 KB/被改写段 | ❌ `quality_json` 是 `Text`（`models.py:819`） |
| 规则豁免 | `projects.plot_bible["ai_flavor_exemptions"]` | < 1 KB | ❌ `plot_bible` 是 `JSON` |
| 大纲提案 | `AssistantMessage(kind="outline_proposal").payload` | ~2 KB/提案 | ❌ `"outline_proposal"` 16 字符 |
| 新增 `dedupe_key` | `String(128)`，前缀 ≤ 24 字符 | — | ❌ `UniqueConstraint(project_id, dedupe_key)`（`models.py:1936-1940`） |

**验收命令**（每个批次收口必跑）：

```bash
git diff --stat backend/app/models.py backend/app/db.py     # 必须输出为空
```

### 1.3 新增 `AssistantMessage.kind` 值（全部 ≤ 32 字符）

| kind | 长度 | 用途 | 幂等键前缀 |
| --- | --- | --- | --- |
| `play_session` | 12 | 文游一局的元数据 | `play-session:` |
| `outline_proposal` | 16 | 大纲提案态 | `outline-proposal:` |

既有同构值：`theatre_turn` / `theatre_plan` / `story_turn` / `story_active` / `story_review` / `outline_turn`。

### 1.4 与 PRD 的 3 处**实现级偏离**（需 team-lead 知悉）

| # | PRD 写法 | 本设计 | 理由 |
| --- | --- | --- | --- |
| **Y1** | B5：`play_session.payload` 承载 `world_state` 快照 | 快照改落 **`theatre_turn.payload["world_state"]`**（每回合一份、不可变）；`play_session.payload` 只存 `genre / mode / root_id / ruleset / checkpoints / status` | 一局含**分支树**，单行快照无法表达多分支（违反 V1「互不串状态」）；写 `play_session` 需要每回合 `UPDATE` 一行，与 `theatre_turn` 的 append-only 纪律冲突。改后：分支隔离天然成立、`detail()` 幂等、「从存档点继续不继承之后变更」自动成立 |
| **Y2** | B1：新增 `generation/world_state.py` | 改名 `generation/play_world.py` | 见 §0-X1 |
| **Y3** | C5：提案 `overview`+`volumes` 直接作为 `artifacts["architecture"]` | 经 `to_architecture()` **确定性合成 timeline** 后再预置 | 见 §0-X5 |

---

## 2. 能力一：去 AI 味引擎化（A1–A12）

### 2.1 `catalog.locate()` 契约（A1）

#### 2.1.1 数据结构

```python
# backend/app/generation/ai_flavor_catalog.py（新增，RULES / 阈值 / severity 一行不改）

@dataclass(frozen=True)
class Span:
    """一条规则在 text 中的一次命中。"""
    rule_id: str                 # 如 "p_gaze"
    label: str                   # Rule.label（中文长标签，如「凝视动作密集」）
    category: str                # tone | prose | order
    severity: str                # high | mid
    span: tuple[int, int]        # 命中单元在 text 中的 [start, end)，左闭右开
    sentence: str                # 命中句：text[start:end].strip()[:160]
    paragraph: int               # 段序号（_paragraph_spans 的下标，从 0 起）
    granularity: str             # "token" | "sentence" | "paragraph"
```

#### 2.1.2 接口签名

```python
def locate(text: str, rule_id: str) -> list[Span]:
    """某条规则在 text 中的全部命中位置，按 span 起点升序。

    - rule_id 不存在 → 抛 KeyError（fail loud，不返回 [] 掩盖写错 id）
    - p_para_cv（metric=paragraph_cv）恒返回 []：段长变异系数是**全局统计量**，
      原理上不可定位到句/段（它的值由全文段长分布决定，不存在「命中处」）。
      它只作为提示级约束写进重写提示词，不作为标记句、不作为 strict 判据。
    """

def locate_all(text: str) -> list[Span]:
    """全部 34 条可定位规则的命中，按 (rule 优先级, span 起点) 排序。"""

def sentence_spans(text: str) -> list[tuple[int, int]]:
    """带偏移的切句。口径必须与 deslop_guard._sentences() 完全一致
    （含「残引号并回上一句」规则），由 parity 测试保证。"""

def paragraph_spans(text: str) -> list[tuple[int, int]]:
    """带偏移的切段。与 _paragraphs() 同口径：按任意换行切，丢弃空段。"""

def flag_label(rule_id: str) -> str:
    """标记句短标签。FLAG_LABELS 覆盖历史四类，其余回落 Rule.label。"""
```

#### 2.1.3 35 条规则的定位分类表（**权威版，修正 PRD §2.3 的计数错误**）

| # | rule_id | metric | severity | 定位粒度 | `locate()` 返回什么 | 与 `scan().count` 的关系 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `t_muse` | literal | mid | token | `re.finditer(re.escape(pattern))` 每处一条 | `== count` |
| 2 | `t_air_freeze` | literal | high | token | 同上 | `== count` |
| 3 | `t_time_stop` | literal | high | token | 同上 | `== count` |
| 4 | `t_pupil` | literal | high | token | 同上 | `== count` |
| 5 | `t_eye_flash` | literal | high | token | 同上 | `== count` |
| 6 | `t_negation` | regex | high | token | `re.finditer(rule.pattern)` | `== count` |
| 7 | `t_wuwei` | literal | mid | token | 同 literal | `== count` |
| 8 | `t_ice` | literal | mid | token | 同 literal | `== count` |
| 9 | `t_smile` | literal | mid | token | 同 literal | `== count` |
| 10 | `t_meaningful` | literal | mid | token | 同 literal | `== count` |
| 11 | `t_unnotice` | literal | mid | token | 同 literal | `== count` |
| 12 | `t_lightheavy` | literal | mid | token | 同 literal | `== count` |
| 13 | `t_enough` | literal | mid | token | 同 literal | `== count` |
| 14 | `t_rhetoric` | literal | mid | token | 同 literal | `== count` |
| 15 | `t_summary` | regex | mid | token | `re.finditer` | `== count` |
| 16 | `t_jargon` | regex | mid | token | `re.finditer` | `== count` |
| 17 | `t_yuqi` | regex | mid | token | `re.finditer` | `== count` |
| 18 | `p_dash` | dash_density | high | token | `text.find("——")` 每处一条（2 字） | `== count` |
| 19 | `p_uplift` | uplift_ratio | high | **paragraph** | 每命中段一条；`span` = **该段末句**的 span（可直接重写），`paragraph` = 段序号 | `== count`（`_uplift_stats` 的 hits） |
| 20 | `p_punct` | punct_density | mid | token | `：` 与 `；` 每处一条 | `== count` |
| 21 | `p_simile` | simile_density | mid | token | `_SIMILE_MARKERS.finditer` | `== count` |
| 22 | `p_parallel` | regex | mid | token | `re.finditer` | `== count` |
| 23 | **`p_para_cv`** | paragraph_cv | mid | **不可定位** | **恒 `[]`** | `count` 是「参与统计的段数」，与命中无关 |
| 24 | `p_inventory` | inventory_count | high | **paragraph** | 每命中段一条；`span` = 该段内**首个** `_ITEM_PATTERN` 命中所在句 | `== count` |
| 25 | `p_recall_list` | recall_count | mid | **paragraph** | 每命中段一条；`span` = **该段首句**（即 `_RECALL_HEAD` 命中处） | `== count` |
| 26 | `p_dialogue_jam` | dialogue_jam_count | mid | **paragraph** | 每命中段一条；`span` = `_DIALOGUE_JAM` 首次命中所在句 | `== count` |
| 27 | `p_gaze` | gaze_density | mid | token | 内联正则 `看着\|盯着\|看了一眼\|看了眼\|望了\|瞥了` 的 `finditer` | `== count` |
| 28 | `p_opening_repeat` | opening_repeat | mid | **paragraph** | 取出现次数**最多**的段首 4 字（并列取字典序最小），返回所有以它开头的段；`span` = 该段首句。**出现次数 < 2 时返回 `[]`** | `count == 1` 时 `locate` 为 `[]`（单次出现不构成「重复」）；`count >= 2` 时 `== count` |
| 29 | `p_colon_reveal` | colon_reveal | mid | token | `：(?![“「])` 的 `finditer`（span 长度 1） | `== count` |
| 30 | `p_emotion_gesture` | emotion_gesture | mid | token | 内联大正则的 `finditer` | `== count` |
| 31 | `p_dialogue_explain` | dialogue_explain | mid | token | 内联正则 `“[^”]{0,40}(?:因为\|所以\|就是\|意思是\|也就是说)[^”]{0,40}”` 的 `finditer` | `== count` |
| 32 | `p_clue_dump` | clue_dump_count | mid | **paragraph**（PRD §2.3 归为 B 类，**实际实现是段落级**） | 每命中段（段内线索词 ≥3）一条；`span` = 首个线索词命中所在句 | `== count` |
| 33 | `o_sequence` | sequence_markers | high | token | `_SEQUENCE_MARKERS.finditer` **全部出现处** | **`>= count`**（`count` = 不同标记数，`locate` = 全部出现处） |
| 34 | `o_numbering` | numbering | mid | token | `rule.pattern` 的 `finditer` | `== count` |
| 35 | `o_conclusion` | regex | mid | token | `re.finditer`（`(?m)` 多行） | `== count` |

**统计**：`literal` 13 / `regex` 6 / `metric` 16（含 1 条不可定位）。**可定位 34 条**，`p_para_cv` 不可定位。

#### 2.1.4 定位一致性不变量（必须写测试）

> **LOCATE-COUNT-INVARIANT**：对除 `o_sequence`（`>=`）与 `p_para_cv`（恒 `[]`）外的 33 条规则，
> `len(locate(text, rid)) == scan(text)["rules"][i]["count"]`，**当 `count >= 2` 或该规则为 token/sentence 级**。
> `p_opening_repeat` 在 `count == 1` 时 `locate` 返回 `[]`（见上表第 28 行）。

这条不变量是「定位能力没有改变判据」的可执行证明——**`_measure()` 一行不改，只把 `findall` 换成 `finditer`**，所以 `scan()` 的 `value` / `count` / `exceeded` / `conflict` / `enforced` 全部不变。这是 A1「不改 RULES 与阈值」的技术保证。

#### 2.1.5 带偏移切句的算法（`sentence_spans`）

必须复刻 `deslop_guard._sentences()`（`deslop_guard.py:46-65`）的口径，包括「残引号并回上一句」：

```python
_SENT_SPLIT = re.compile(r"(?<=[。！？!?])\s*")

def sentence_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = 0
    pieces = [m for m in _SENT_SPLIT.finditer(text or "")]
    # 1) 用 finditer 的 match.end() 作为切点，得到 [start, end) 区间序列
    # 2) 对每个区间：strip 后若首字符 ∈ "”」" 且 spans 非空
    #    → 把该字符并回上一个区间（上一个区间 end 扩到该字符之后），
    #      剩余部分若非空则另起新区间
    # 3) 丢弃 strip 后为空的区间
    return spans
```

**Parity 测试（必须写）**：`[text[s:e].strip() for s, e in catalog.sentence_spans(t)] == deslop_guard._sentences(t)`，样本覆盖：跨句引号、单换行、空行、连续省略号、结尾无标点。

> **为什么必须 parity**：`deslop_guard._sentences()` 的注释记录了一个真实生产 bug（第 30 章 `flagged=0`）。切句口径一旦漂移，标记句会整体消失，而护栏测试用的是 fake provider，**测不出来**。

### 2.2 `deslop_guard.flagged_sentences()` 改造 + 删除 `_label()`（A2）

#### 2.2.1 删除与保留

| 符号 | 处置 | 理由 |
| --- | --- | --- |
| `_GAZE_RE`（`:21`） | **删除** | 与 catalog `p_gaze` 内联正则**逐字相同** |
| `_BARE_COLON_RE`（`:31`） | **删除** | 与 catalog `p_colon_reveal` 相同 |
| `_EMOTION_GESTURE_RE`（`:22-26`） | **删除** | 与 catalog `p_emotion_gesture` 相同 |
| `_DIALOGUE_EXPLAIN_RE`（`:27-29`） | **删除** | 与 catalog `p_dialogue_explain` **不同**（`{0,60}` vs `{0,40}`）→ 统一到 catalog 的 `{0,40}`。已核对 `test_deslop_guard.py` 的 `_STRICT_ORIGINAL` 三句对白均 < 40 字，**不回归** |
| `_label()`（`:92-101`） | **删除** | 由 `catalog.locate_all()` + `flag_label()` 取代 |
| `_DIALOGUE_RE`（`:17`） | **保留** | 护栏用（对白字符占比 ≥ 90%），**不是规则判定** |
| `_sentences()`（`:46-65`） | **保留为薄包装** | `return [text[s:e].strip() for s, e in catalog.sentence_spans(text)]`；护栏与 parity 测试用 |
| `_STRICT_RULE_IDS`（`:36`） | **保留不变** | `("p_colon_reveal", "p_dialogue_explain")` |
| `build_report()` 的 `hits`/`score`/`rules`/`gaze_count` | **一行不改** | 全部来自 `catalog.scan()`；改它会让 6 个护栏测试红 |

#### 2.2.2 短标签表（保住既有测试，删掉正则）

```python
#: 标记句短标签。**键是 rule_id，不是正则**——判定统一走 catalog.locate()，
#: 这里只决定提示词与前端显示哪个名字。覆盖历史 deslop_guard._label() 的四类，
#: 其余规则回落 Rule.label。
FLAG_LABELS: dict[str, str] = {
    "p_gaze": "凝视动作",
    "p_colon_reveal": "冒号揭示",
    "p_emotion_gesture": "情绪配动作",
    "p_dialogue_explain": "对白解释",
}

def flag_label(rule_id: str) -> str:
    return FLAG_LABELS.get(rule_id) or _RULE_BY_ID[rule_id].label
```

#### 2.2.3 新 `flagged_sentences()`

```python
def flagged_sentences(text: str, limit: int = 12, *, report: dict | None = None) -> list[dict]:
    """抽出可指认的 AI 味句子。

    `report` 传入 build_report 已算好的 catalog.scan() 结果，避免重复扫描；
    不传则内部自行 scan（保持既有调用方兼容）。
    """
    spans = catalog.locate_all(text)
    order = _rule_priority(report or catalog.scan(text))   # {rid: (sev_rank, -count, rid)}
    spans.sort(key=lambda s: (order[s.rule_id], s.span[0]))
    out, seen = [], set()
    for s in spans:
        key = (s.sentence, s.rule_id)
        if key in seen:
            continue
        seen.add(key)
        out.append({"label": catalog.flag_label(s.rule_id), "rule_id": s.rule_id,
                    "severity": s.severity, "sentence": s.sentence,
                    "span": [s.span[0], s.span[1]], "paragraph": s.paragraph})
        if len(out) >= limit:
            break
    out.sort(key=lambda item: item["span"][0])     # 输出按正文顺序，提示词可读
    return out
```

**输出键向后兼容**：`label` / `sentence` 是既有键（`deslop_guard._prompt()` 与 `engine.py:2734` 读它们）；`rule_id` / `severity` / `span` / `paragraph` 是新增键，**只增不改**。

**不变量**：`build_report()` 的返回值里，`hits` / `score` / `gaze_count` / `rules` 与改造前**逐字节相同**（同一段文本）。→ 6 个 `deslop_rewrite_once` 护栏测试全绿。

### 2.3 `parse_quality()` 透传（A3）

`backend/app/generation/repetition.py:1039-1065` 的 return 字典**追加三行**（沿用既有 `**({...} if isinstance(...) else {})` 范式）：

```python
        **({"deslop": data["deslop"]}
           if isinstance(data.get("deslop"), dict) else {}),
        **({"ai_flavor_catalog": data["ai_flavor_catalog"]}
           if isinstance(data.get("ai_flavor_catalog"), dict) else {}),
        **({"implicit_ai_detection": data["implicit_ai_detection"]}
           if isinstance(data.get("implicit_ai_detection"), dict) else {}),
```

**纪律（沿用既有）**：老行没有这三个键 → **键整体缺席**（不是 `None`、不是 `{}`）——「没测过」不能被读成「零问题」。

**已验证无旁路**：`routers/generation.py` 的四处 `parse_quality`（`:264` `:1196` `:1326` `:1532`）与 `routers/assistant_generation.py:1272` 全部走同一函数，无端点直返 `quality_json`。

**前端**：`frontend/src/api/types.ts` 的 `GenerationQuality`（`:657`）追加三个可选字段（形状见 §2.6）；`frontend/src/utils/manuscriptReview.ts:167-200` 的三项 check 随之复活。

### 2.4 多轮收敛循环（A4）

#### 2.4.1 配置（`backend/app/config.py`，`deslop_*` 区块之后追加）

```python
    #: 检出即重写的最多轮数（§5-Q1 定稿 3，可配 1–5）。
    deslop_max_rounds: int = Field(default=3, ge=1, le=5)
    #: 单段重写的 token 上限（§5-Q2）。按 max_chars 折算：约 2.2 token/字 + 标记句开销。
    deslop_max_tokens_per_segment: int = Field(default=131072, ge=4096, le=262144)
    #: 单轮 AI 味总分下降不足此比例即停手（边际收益衰减）。
    deslop_min_gain_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
```

#### 2.4.2 `_deslop_guard()` 新签名与循环

```python
def _deslop_guard(
    db, project: Project, provider, text: str, *,
    max_chars: int | None,
    chapter: int | None,
    summary: str | None = None,          # 新增：引擎动手前的摘要（可能为 None）
) -> tuple[str, dict | None]:
```

循环体（`deslop_rewrite_once` 单轮语义**不变**）：

```python
original_text, original_summary = text, summary
rounds_detail: list[dict] = []
rounds, stop_reason = 0, ""
last_rewrite: dict | None = None
info = {  # 既有键全部保留，形状不变
    "mode": mode, "hits": report["hits"], "score": report["score"],
    "gaze_count": report.get("gaze_count"), "force_gaze": force_gaze,
    "rules": report["rules"][:8], "flagged": report["flagged"][:8],
    "rewrite": None,
}
while rounds < max_rounds:
    report = deslop_guard.build_report(text, reference_texts)
    force_gaze = int(report.get("gaze_count") or 0) > gaze_max
    if not force_gaze and report["hits"] < min_hits:
        stop_reason = "below_threshold"; break
    if not report["flagged"]:
        stop_reason = "no_flagged"; break
    if _segment_tokens(text, flagged) > token_cap:
        stop_reason = "token_cap"; break
    candidate, rewrite = deslop_guard.deslop_rewrite_once(
        provider, text, report["flagged"], max_chars,
        reference_texts=reference_texts, force_gaze=force_gaze, gaze_max=gaze_max)
    rounds_detail.append({"round": rounds + 1, "before_score": rewrite["before_score"],
                          "after_score": rewrite["after_score"], "applied": rewrite["applied"],
                          "reason": rewrite["reason"], "attempt": rewrite["attempt"]})
    last_rewrite = rewrite
    if not rewrite["applied"]:
        stop_reason = "guard_rejected:" + (rewrite["reason"] or "未采纳"); break
    gain = (rewrite["before_score"] - rewrite["after_score"]) / max(1, rewrite["before_score"])
    text = candidate
    rounds += 1
    if gain < min_gain_ratio:
        stop_reason = "marginal_gain"; break
else:
    stop_reason = "max_rounds"
```

#### 2.4.3 `quality["deslop"]` 落库形状（写入侧 `engine.py:9837`）

```jsonc
{
  "mode": "rewrite",
  "hits": 3, "score": 7, "gaze_count": 2, "force_gaze": false,
  "rules": [ /* 前 8 条，形状不变 */ ],
  "flagged": [ /* 前 8 条，形状见 §2.2.3 */ ],
  "rewrite": { /* 最后一轮 deslop_rewrite_once 的 info，形状不变；applied 键必须保留 */ },
  // —— 新增 ——
  "rounds": 2,
  "stop_reason": "marginal_gain",
  "rounds_detail": [ {"round":1,"before_score":7,"after_score":3,"applied":true,"reason":"","attempt":1}, … ],
  "before_score": 7, "after_score": 2,
  "original_text": "……",        // 仅 applied=True 的段有；否则缺键
  "original_summary": null,      // 可能为 null（见下）
  "restored": false
}
```

**必须守住的既有契约**：`backend/tests/test_author_roles.py:400,425` 读 `quality["deslop"]["rewrite"]["applied"]` → `rewrite` 键与 `applied` 键**必须保留**。`rounds_detail` 与 `rewrite` 内容重复是有意的（`rewrite` 保持单轮形状供旧代码读）。

**`original_summary` 可能为 NULL 的原因**（`engine.py:9285-9288`）：`_deslop_guard` 在 `provider.summarize(text)` **之前**调用。若此前 `summary_dirty` 为假，摘要尚未算过 → `original_summary = None`，还原时不改 `generations.summary`。

### 2.5 「还原这一段」（A6）

#### 2.5.1 端点

```
POST /api/projects/{pid}/generations/{gid}/deslop-restore
Body: { "expected_text_version": "<sha256>" }
```

| 步骤 | 动作 | 失败 |
| --- | --- | --- |
| 1 | `db.get(Generation, gid)` + `project_id` 校验 | 404 |
| 2 | `text_version(gen.text) != body.expected_text_version` | **409** `正文已更新，请刷新后重试` |
| 3 | 读 `quality_json` → `quality["deslop"]`；缺 `original_text` | **409** `这一段没有可还原的文风改写` |
| 4 | `quality["deslop"].get("restored") is True` | **409** `这一段已经还原过，不能重复还原` |
| 5 | CAS 写回：`UPDATE generations SET text=:orig, summary=:orig_sum, quality_json=:q WHERE id=:gid AND project_id=:pid AND text=:cur_text AND quality_json=:cur_raw`（`rowcount != 1` → rollback + 409） | 409 |
| 6 | `quality["deslop"]["restored"] = True`；`quality["deslop"]["restored_at"] = <iso>` | — |
| 7 | `engine.rebuild_summary_tree(db, project, provider)`（`engine.py:3983`） | 记录 warning，不回滚正文 |
| 8 | 返回 `{"generation_id", "text_version", "restored": true, "summary_tree": stats}` | — |

**实现要点（PRD §2.5 的五条，逐条落位）**：① 连摘要一起退（step 5）；② `text_version` CAS（step 2+5 双重）；③ `restored=true` 留痕（step 6）；④ 不可重复还原（step 4）；⑤ 触发 `rebuild_summary_tree`（step 7）。

#### 2.5.2 载体与体积

- 载体：`generations.quality_json` 的 `deslop.original_text`（PRD D3 已定稿）。
- 体积：仅 `rewrite.applied=True` 的段翻倍；单段 2–5k 字 → `quality_json` +6–15 KB。
- 逃生口（P2，不在本期）：改存 unified diff。

### 2.6 文件清单（能力一）

| 文件 | 动作 | 关键改动 |
| --- | --- | --- |
| `backend/app/generation/ai_flavor_catalog.py` | 改 | 新增 `Span` / `locate` / `locate_all` / `sentence_spans` / `paragraph_spans` / `flag_label` / `FLAG_LABELS` / `_RULE_BY_ID`；`RULES` / 阈值 / `_measure` / `scan` / `rewrite_reasons` / `prompt_block` **一行不改** |
| `backend/app/generation/deslop_guard.py` | 改 | 删 4 条正则 + `_label()`；`flagged_sentences()` 改吃 `locate_all()`；`_sentences()` 改薄包装；`build_report` / `deslop_rewrite_once` / `_prompt` 逻辑不变 |
| `backend/app/generation/repetition.py` | 改 | `parse_quality()` 追加 3 个透传键（`:1039-1065`） |
| `backend/app/generation/engine.py` | 改 | `_deslop_guard()`（`:2705-2756`）改多轮 + 落 `original_text` / `original_summary` / `rounds` / `stop_reason` / `rounds_detail`；调用点（`:9273-9278`）传 `summary=summary` |
| `backend/app/config.py` | 改 | 新增 `deslop_max_rounds` / `deslop_max_tokens_per_segment` / `deslop_min_gain_ratio` |
| `backend/app/routers/deslop.py` | **新** | `POST /generations/{pid}/{gid}/deslop-restore`（A6）；P2 的 `deslop-rerun`（A11）留同一文件 |
| `backend/app/ai_detection/engine.py` | 改（P1/A10） | `:136` `"status": "shadow"` → `"status": mode`（**默认仍传 `mode="shadow"`，不改调用点**，故不回归） |
| `backend/tests/test_ai_flavor_catalog.py` | 改 | 追加 `locate()` 34 条逐条断言 + `p_para_cv` 空断言 + 不变量断言 |
| `backend/tests/test_deslop_guard.py` | 改 | 追加 parity 测试 + 源码级断言（4 条正则已删）+ 双向护栏测试 |
| `backend/tests/test_deslop_restore.py` | **新** | 还原链路（正文+摘要同时回退 / 409 / 重复还原 409） |
| `backend/tests/test_deslop_rounds.py` | **新** | V3（恰好 3 轮停手）/ V4（护栏拒绝不进入第 2 轮） |
| `frontend/src/api/types.ts` | 改 | `GenerationQuality` 追加 `deslop` / `ai_flavor_catalog` / `implicit_ai_detection` |
| `frontend/src/utils/manuscriptReview.ts` | 改 | L1 一句提示 + L3 折叠节（复活 `:167-200` 死代码） |
| `frontend/src/components/WritingPanel.vue` | 改 | L2 三态开关（关 / 只报告 / 自动改写） |
| `frontend/src/views/ProjectWorkspace.vue` | 改（P1/A8） | L3 折叠节挂载点 |

---

## 3. 能力二：文游 = 大分区 + 多款游戏 + 统一世界状态引擎（B1–B15）

### 3.1 模块与命名

| 项 | 值 | 理由 |
| --- | --- | --- |
| 引擎模块 | **`backend/app/generation/play_world.py`** | 避开既有 `generation/world_state.py`（写作用，152 行）与 `ai_detection/world_state.py`（§0-X1） |
| 规则层 | `backend/app/generation/rulesets/__init__.py` + `tabletop.py` | 每款一个纯函数模块，不进 DB |
| 路由 | **`backend/app/routers/play.py`** | PRD B5 已建议；避开 `tests/test_theatre.py:17` 的 `from app.routers import theatre` |
| 前端 | `frontend/src/views/PlayHub.vue`（新）、`frontend/src/views/TheatreView.vue`（**保留不改语义**） | PRD §3.9 |

### 3.2 世界状态 schema v1（**字段级，B1 必须先冻结**）

#### 3.2.1 Python 数据结构

```python
# backend/app/generation/play_world.py
from __future__ import annotations
from dataclasses import dataclass, field

WORLD_STATE_VERSION = "play-world-v1"
OBJECT_KINDS = ("scene", "character", "relationship", "resource", "rule", "item")
LEDGER_LIMIT = 50
MAX_OBJECTS_IN_PROMPT = 40

@dataclass(frozen=True)
class ObjectEntry:
    kind: str                # OBJECT_KINDS 之一
    target: str              # 与 StateChange.target 逐字相同（不做 casefold / strip 之外的归一）
    after: str | dict        # 自由文本（v1 / legacy）或结构化（B11 起 item/resource）
    reason: str              # 可观察原因，≤300 字
    turn_id: int             # 最后一次变更所在的 theatre_turn.id
    seq: int                 # 该对象在**本分支**上的第几次变更（从 1 起）
    origin: str              # "model" | "card" | "engine" | "inherited" | "legacy_text"
    origin_ref: str          # "card:7" | "turn:12" | ""（无来源）
    mixed: bool = False      # legacy 文本与结构化混用时置 True（前端显示「数量未跟踪」）
    depleted: bool = False   # qty 归零（不删除条目）

@dataclass(frozen=True)
class LedgerEntry:
    turn_id: int
    seq: int
    kind: str
    target: str
    before: str | dict | None
    after: str | dict
    reason: str
    accepted: bool
    reject_reason: str       # accepted=False 时为可读原因；True 时为 ""

@dataclass(frozen=True)
class WorldState:
    version: str = WORLD_STATE_VERSION
    objects: dict[str, dict[str, ObjectEntry]] = field(default_factory=dict)
    ledger: tuple[LedgerEntry, ...] = ()
    checkpoint: int | None = None
    turn_count: int = 0
    dropped: tuple[LedgerEntry, ...] = ()    # 仅**本回合**被丢弃的条目
```

#### 3.2.2 落库 JSON（`theatre_turn.payload["world_state"]`，Y1 偏离）

```jsonc
{
  "version": "play-world-v1",
  "objects": {
    "item": {
      "旧船票": {
        "after": {"name": "旧船票", "qty": 2, "unit": "张", "owner": "秋"},
        "reason": "本轮行动消耗",
        "turn_id": 12, "seq": 3,
        "origin": "model", "origin_ref": "card:7",
        "mixed": false, "depleted": false
      }
    },
    "scene": {
      "北港": {"after": "夜色已深", "reason": "船离岸", "turn_id": 11, "seq": 1,
               "origin": "model", "origin_ref": "", "mixed": false, "depleted": false}
    }
  },
  "ledger": [
    {"turn_id": 12, "seq": 3, "kind": "item", "target": "旧船票",
     "before": {"name": "旧船票", "qty": 3, "unit": "张", "owner": "秋"},
     "after":  {"name": "旧船票", "qty": 2, "unit": "张", "owner": "秋"},
     "reason": "本轮行动消耗", "accepted": true, "reject_reason": ""},
    {"turn_id": 12, "seq": 0, "kind": "item", "target": "万能钥匙",
     "before": null, "after": "一把万能钥匙", "reason": "模型凭空给出",
     "accepted": false, "reject_reason": "unknown_item：道具卡与既有状态里都没有「万能钥匙」"}
  ],
  "checkpoint": 12,
  "turn_count": 12,
  "dropped": [ /* 同上 accepted=false 的那几条 */ ]
}
```

**键命名纪律**：`objects[kind][target]` 用 **target 逐字原样**作键（不做 casefold / 归一），与前端 `latestChanges` 的 `change.kind + "\u0000" + change.target`（`TheatreView.vue:104-108`）**完全等价** → 前后端一套口径（B1 要求）。

#### 3.2.3 接口签名

```python
# —— 聚合 ——
def empty_state() -> WorldState
def aggregate(turns: list[dict], *, scene: dict | None = None) -> WorldState
    """turns = [{id:int, changes:[...], ...}]，按 path 顺序（root → 当前）。
    纯函数：零 DB、零 LLM、零 IO。同一输入必得同一输出（detail() 幂等）。"""

# —— 校验（B9）——
def known_objects(scene: dict, prior: WorldState) -> dict[str, set[str]]
def validate_changes(changes: list[dict], known: dict[str, set[str]],
                     *, secrets: list[str] = ()) -> tuple[list[dict], list[LedgerEntry]]
    """返回 (accepted, dropped)。dropped 的 reject_reason 可读。"""

# —— 应用（写回）——
def apply_turn(prior: WorldState, turn: dict, *, scene: dict,
               secrets: list[str] = ()) -> WorldState
    """= aggregate 的单步增量版。**注入与校验必须走同一个入口**（B2 与 B9 同批）。"""

# —— 序列化 ——
def to_payload(state: WorldState) -> dict
def from_payload(payload: dict | None, *, fallback_turns: list[dict] | None = None) -> WorldState
    """payload 缺失 / 版本不符 → 用 fallback_turns 重算（历史行兼容）。"""

# —— 投影 ——
def render_for_prompt(state: WorldState, *, limit: int = MAX_OBJECTS_IN_PROMPT) -> dict
    """注入 public 的聚合块。不得含 hook / memories / plans / secret。"""
def project_public(state: WorldState, private_values: list[str]) -> dict | None
    """writer_snapshot 用。空状态返回 None（不是 {}）。"""

# —— 继承（B3）——
def seed_for_inherit(previous_state: WorldState, *, from_turn_id: int,
                     chapter: int) -> dict
    """返回 scene["world_state_seed"]。只带快照，不带 ledger。"""
```

### 3.3 `after` 从自由文本升级为结构化（B11）的兼容方案

#### 3.3.1 `StateChange` 扩展（**不改 `after` 类型**）

```python
# backend/app/generation/theatre.py:71-78，StateChange 追加 4 个**可选**字段
class StateChange(StrictRequest):
    kind: Literal["scene", "character", "relationship", "resource", "rule", "item"]
    target: Name
    before: OptionalText = ""
    after: Text                              # ← 类型与约束不变（≤300 字，必填）
    reason: OptionalText = ""
    # —— B11 新增，全部可选，缺省即 legacy ——
    op: Literal["gain", "lose", "set"] | None = None
    qty: int | None = Field(default=None, strict=True, ge=1, le=9999)
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8)] = ""
    owner: Name | None = None
```

**兼容性证明**：
- `StrictRequest` 是 `extra="forbid"`（`schemas.py:19`）→ 模型多写字段会 422。但**新增的是可选字段**，老 JSON 不带这些键 → pydantic 用默认值 → **完全兼容**。
- `after: Text` 保持必填字符串 → `tests/test_theatre.py` 的 `HOST` JSON（`:21`，**根本没有 `changes` 键**）与历史 445 行测试**零影响**。
- `frontend/src/api/theatre.ts` 的 `StateChange` 追加 4 个可选字段即可。

#### 3.3.2 引擎侧双形态（`compute_after`）

| 输入 | 分支 | 结果 |
| --- | --- | --- |
| `op` 与 `qty` 都非空，且 `kind ∈ {item, resource}` | **结构化** | 走数量运算（§3.3.3），`origin="model"`，`after` 存 `{name, qty, unit, owner}` |
| `op` 为空（老回合 / 模型没给） | **legacy** | `after` = `change["after"]` 原文（str），`origin="legacy_text"`，`mixed` 由 §3.3.4 决定 |
| `op` 非空但 `kind ∉ {item, resource}` | **拒绝** | `reject_reason="op_only_for_item_resource"` |
| `op == "set"` 且 `origin != engine/author` | **拒绝** | `reject_reason="model_cannot_set_balance"`（模型不能直接改余额，V5） |

#### 3.3.3 数量运算规则（引擎算，模型只声明）

| 情形 | 规则 |
| --- | --- |
| 首次出现 + `op="gain"` | `qty_new = change.qty` |
| 首次出现 + `op ∈ {"lose","set"}` | **拒绝** `reject_reason="no_prior_balance"` |
| `op="gain"` | `qty_new = qty_old + change.qty` |
| `op="lose"` | `qty_new = qty_old - change.qty`；**`qty_new < 0` → 拒绝**，`reject_reason="insufficient：{target} 现有 {qty_old}，尝试消耗 {change.qty}"`，余额不变（V5） |
| `op="set"`（仅 engine/author） | `qty_new = change.qty` |
| `qty_new == 0` | 保留条目，`qty=0`，`depleted=True`（**不删除**，保留可读性） |
| `unit` 与旧条目不同 | 拒绝 `reject_reason="unit_mismatch：{old} vs {new}"`（不做单位换算） |
| `owner` 变化 | 允许（交接），写进 `ledger` |
| `target` 相同但 `name` 不同 | 拒绝 `reject_reason="name_mismatch"` |

**余额上限**：`qty_new > 9999` → 拒绝 `reject_reason="balance_overflow"`。

#### 3.3.4 新旧混合时的聚合口径

同一 `(kind, target)` 上：

- **结构化优先**：一旦该对象有结构化条目，之后的 legacy 变更**只更新 `reason` 与 `turn_id`/`seq`**，`after` 的 `qty`/`unit`/`owner` 保持结构化值不变，`mixed=True`。
- 反向（先 legacy 后结构化）：结构化变更以 `qty_old = None` 起算 → 视为「首次出现」，只接受 `op="gain"`。
- `mixed=True` 的条目在前端物品栏显示「数量未跟踪」，不参与「余额不足」判定。

#### 3.3.5 历史数据兼容（445 行测试 + 线上老回合）

| 场景 | 行为 |
| --- | --- |
| 老 `theatre_turn.payload` 无 `world_state` 键 | `from_payload(None, fallback_turns=chain)` → 用 `aggregate(chain)` 重算 |
| 老 `changes[].after` 是自由文本 | 全部走 legacy 分支，`objects[kind][target].after` 是 `str` |
| `world_state.version != "play-world-v1"` | 同上，回退重算 |
| `changes` 键整体缺失（`test_theatre.py:21` 的 `HOST`） | `aggregate` 返回 `empty_state()` |
| `changes` 里有脏数据（`kind` 不在六类 / `target` 空） | 丢弃，`reject_reason="malformed"` |

**不变量**：`aggregate(turns)` 对**同一输入**永远返回同一 `WorldState` → `GET /theatre/{tid}` 幂等（`test_theatre.py:268` `assert http.get(...).json() == end`）。

### 3.4 聚合规则（fold 口径）

```
输入：turns（path 顺序，root → 当前），scene（可选，用于校验白名单）
objects = {}          # (kind, target) → ObjectEntry
ledger  = []
for turn in turns:
    accepted, dropped = validate_changes(turn.changes, known, secrets)
    for ch in accepted:
        key = (ch.kind, ch.target)
        prev = objects.get(key)
        seq  = (prev.seq + 1) if prev else 1
        after, extra = compute_after(prev, ch)
        objects[key] = ObjectEntry(..., turn_id=turn.id, seq=seq, after=after, **extra)
        ledger.append(LedgerEntry(turn_id=turn.id, seq=seq, kind, target,
                                  before=prev.after if prev else None,
                                  after=after, reason=ch.reason, accepted=True))
    for ch in dropped:
        ledger.append(LedgerEntry(..., accepted=False, reject_reason=...))
ledger = ledger[-LEDGER_LIMIT:]        # 50
```

**四条口径**：

1. **后写覆盖**：`(kind, target)` 相同取最新 —— 与前端 `latestChanges` 一致。
2. **不删除**：模型无法删除对象（`StateChange` 无 delete 语义）；数量归零用 `depleted` 表达。
3. **拒绝的不进 `objects`**：被校验丢弃的条目只进 `ledger`（可审计），**绝不污染权威快照**（PRD §3.6 风险提示 2）。
4. **ledger 封顶 50**：可回放最近 50 条；`objects` 不封顶（按实际对象数增长）。

**容量**：`ledger` 50 × ~200 字 ≈ 10 KB/回合上限（实际远小于，因为只有 50 条历史 + 本回合）；`objects` 按对象数。一局 20 回合（`theatre.py:21` `LIMIT=20`）× 多分支，量级与现有 `theatre_turn` 相当。

### 3.5 校验位设计（B9，**必须与 B2 同批**）

#### 3.5.1 已知对象来源

```python
def known_objects(scene: dict, prior: WorldState) -> dict[str, set[str]]:
    cast   = {c["name"] for c in scene.get("cast") or [] if isinstance(c, dict)}
    cards  = scene.get("engine_cards") or []      # runtime_cards() 冻结的 faction/item/rule/custom
    card_by_kind = defaultdict(set)
    for card in cards:
        if isinstance(card, dict) and card.get("title"):
            card_by_kind[str(card["kind"])].add(str(card["title"]))
    prior_targets = {kind: set(objs) for kind, objs in prior.objects.items()}
    return {
        "character":    cast | prior_targets.get("character", set()),
        "relationship": cast | prior_targets.get("relationship", set()),
        "item":         card_by_kind["item"]  | prior_targets.get("item", set()),
        "resource":     card_by_kind["item"] | card_by_kind["custom"]
                        | card_by_kind["faction"] | prior_targets.get("resource", set()),
        "rule":         card_by_kind["rule"] | prior_targets.get("rule", set()),
        "scene":        None,          # None = 不校验（场景可自由命名）
    }
```

#### 3.5.2 拒绝规则表（每条都要有测试）

| # | `reject_reason` | 条件 |
| --- | --- | --- |
| R1 | `malformed` | `kind` 不在六类 / `target` 空 / `after` 非 str |
| R2 | `unknown_character` | `kind=character` 且 `target ∉ cast ∪ prior.character` |
| R3 | `unknown_relationship` | `kind=relationship` 且 `target ∉ cast ∪ prior.relationship` |
| R4 | `unknown_item` | `kind=item` 且 `target ∉ item卡 ∪ prior.item`（**B12 来源白名单**） |
| R5 | `unknown_resource` | `kind=resource` 且 `target ∉ {item,custom,faction}卡 ∪ prior.resource` |
| R6 | `unknown_rule` | `kind=rule` 且 `target ∉ rule卡 ∪ prior.rule` |
| R7 | `contains_secret` | `target` / `after` / `reason` 任一包含某个 `seat.secret`（长度 ≥3） |
| R8 | `op_only_for_item_resource` | `op` 非空但 `kind ∉ {item, resource}` |
| R9 | `model_cannot_set_balance` | `op == "set"` 且来源不是 engine/author |
| R10 | `insufficient` | 数量运算透支（V5） |
| R11 | `no_prior_balance` / `unit_mismatch` / `name_mismatch` / `balance_overflow` | 见 §3.3.3 |
| R12 | `too_many` | 单回合 `changes` > 8（`Result.changes` 已 `max_length=8`，此条是防御） |

**R7 是新增的、也是最重要的**：`changes` 由 HOST 产出，HOST 提示词禁止写心理，但**无代码级秘密过滤**。`writer_snapshot` 的秘密隔离（`theatre.py:165-175`）只作用于投影，不过滤落库的 `changes`。世界状态是跨轮权威事实，一旦混入秘密会持续泄漏。→ **B9 必须包含 R7**。

#### 3.5.3 丢弃不等于报错

- 丢弃的条目进 `payload["round"]["dropped"]`（可读原因），回合**照常落库**（V3）。
- 丢弃率 > 50% 且本回合 `changes` ≥ 4 条 → `public["world_state_warning"] = "上一轮有 N 条状态变化未通过校验：…"` 注入下一轮提示词（提示词层收敛，不阻断）。
- `writer_snapshot` 的 `events[].changes`（`theatre.py:239`）**改为只输出 `accepted` 的条目**？—— **不改**。`theatre.py:239` 是既有投影，151 行测试依赖其形状；`dropped` 单独走新键 `events[].dropped`。

### 3.6 跨分支 / 跨场继承（B3）

#### 3.6.1 分支内（同一场）

`rounds` = `path` 祖先链 + 当前行（`routers/theatre.py:115-120`）→ `aggregate(rounds)` 天然只含祖先 → **兄弟分支不串状态**（`test_theatre.py:265-266` `assert "分支甲" not in str(branch)` ✓）。

#### 3.6.2 跨场（`inherit()`，`theatre.py:445-475`）

**只追加，不改既有校验**：

```python
def inherit(scene, previous, selection):
    # ... 既有 409/422 校验一行不改 ...
    scene["retained"] = items
    scene["plans"] = plans
    scene["previous"] = dict(id=selection.source, chapter=..., place=...)
    # —— B3 追加 ——
    scene["world_state_seed"] = play_world.seed_for_inherit(
        play_world.from_payload(previous.get("world_state"),
                                fallback_turns=previous.get("rounds") or []),
        from_turn_id=selection.source,
        chapter=scene["chapter"])
```

**`world_state_seed` 形态**（快照 + 血缘，不带 ledger）：

```jsonc
{
  "version": "play-world-v1",
  "from_turn_id": 123,
  "inherited_at_chapter": 4,
  "objects": { /* 与 §3.2.2 同构，origin 全部改写为 "inherited"，
                 turn_id 保留原值，reason 前缀「继承自第 3 场：」 */ }
}
```

**四条纪律**：

1. **章节约束沿用既有**：`if scene["chapter"] < previous["scene"]["chapter"]: raise 409`（`:446-447`）**一行不改**。
2. **全量继承，不做「选择保留」**：世界状态是客观事实；「选择保留」是私密记忆（`recollections`）的语义。`Continuity` schema（`:43-46`）**不改**。
3. **不带 `ledger`**：避免把上一场的变更历史带进新场。
4. **私密过滤**：`seed_for_inherit` 内再跑一次 R7（`contains_secret`），因为 `previous` 是 `detail()` 的返回值，其 `rounds[].changes` 未过秘密过滤。

**`advance()` 消费 seed**：`aggregate()` 的第一轮输入 = `scene.get("world_state_seed")` 的 `objects`（作为 `prior`），再按本场 `rounds` 折叠。

**回归风险**：`test_theatre.py:313` `assert "私人" not in host and "戒备" not in host and "past" not in host` —— `world_state` 注入 `public` 时必须确认不含私密串。R7 保证。

### 3.7 投影（B4，`writer_snapshot()` 只追加）

```python
# theatre.py:246-264，safe 字典构造**之后**、content_hash **之前**追加：
    world = play_world.from_payload(payload.get("world_state"),
                                    fallback_turns=[r["round"] for r in public_rounds_raw])
    safe["world_state"] = play_world.project_public(world, private_values)
    safe["content_hash"] = text_hash(json.dumps(safe, sort_keys=True, ...))
```

`project_public` 规则：

| 项 | 规则 |
| --- | --- |
| 空状态 | 返回 **`None`**（不是 `{}`）—— 与 `parse_quality` 的 `None` vs `{}` 纪律一致 |
| 私密过滤 | `target` / `after` / `reason` 逐个过 `public_text(value, private_values, limit=300)`；命中私密串 → 该字段置 `""`；**整条对象三个字段全空则丢弃该对象** |
| `ledger` | **不投影**（只投影 `objects` + `checkpoint` + `turn_count`） |
| 形状 | `{"version","objects":{kind:{target:{after,reason,turn_id,seq,depleted}}},"checkpoint","turn_count"}` |
| 确定性 | 纯函数 → `content_hash` 稳定（`test_theatre_writer_snapshot.py:133` ✓） |

**回归验证**：
- `path` 校验（`:141-158`）**一行不改** → `:140-151` 三个 409/404 测试绿。
- 秘密隔离（`:165-175`）**一行不改**；fixture 无 `changes` → `world_state = None` → `:121-126` 的 11 个私密串扫描零风险。
- `content_hash` 会因新增键而变化，但测试只断言「同输入稳定」与「兄弟分支不同」，两者仍成立（`:129-137`）。
- `snapshot["characters"]` 精确相等断言（`:109-113`）不受影响（不动 `characters`）。

### 3.8 数值与检定（B13–B15）

#### 3.8.1 掷骰位置（**硬约束**，§0-X6）

```python
# theatre.py:607-609，掷骰仍在 advance() 内，恰好一次
if mode == "tabletop":
    roll = secrets.randbelow(20) + 1          # ← 不动！tests/test_theatre.py:421 断言 called_once_with(20)
    check = rulesets.tabletop.resolve_check(
        roll=roll,                             # ← ruleset 只接收 roll，不自己掷
        actor=player, actor_state=..., rules=..., declared_dc=None)
    public["check"] = extra["check"] = dict(
        roll=check.roll, difficulty=check.difficulty, success=check.success)
```

**`public["check"]` 三字段形状不变**（`roll` / `difficulty` / `success`）→ `writer_snapshot` 的 `theatre.py:223-231` 校验不受影响。

**默认值必须让既有测试绿**：`roll=12`（mock `randbelow` 返回 11）+ `difficulty=12` + 修正 0 → `total=12 >= 12` → `success=True` ✓（`tests/test_theatre.py:422`）。

#### 3.8.2 ruleset 接口

```python
# backend/app/generation/rulesets/tabletop.py（纯函数，零 LLM、零 DB）
DEFAULT_DC = 12
DEFAULT_ATTRIBUTE_VALUE = 10
DEFAULT_ATTRIBUTES = ("体魄", "心智", "社交")
MAX_SKILL_RANK = 5

@dataclass(frozen=True)
class Rules:
    attributes: tuple[str, ...] = DEFAULT_ATTRIBUTES
    dc_table: dict[str, int] = field(default_factory=dict)   # {"撬锁": 15, "说服": 10}
    default_dc: int = DEFAULT_DC
    source: str = "default"                                   # "card" | "default"

@dataclass(frozen=True)
class ActorState:
    name: str
    attributes: dict[str, int]          # {"体魄": 12, ...}
    skills: dict[str, int]              # {"潜行": 3}
    attributes_missing: bool = False

@dataclass(frozen=True)
class CheckResult:
    roll: int            # 1..20（调用方传入）
    difficulty: int     # 1..100
    success: bool
    modifier: int
    attribute: str | None
    skill: str | None
    breakdown: dict     # {"attr_mod","skill_mod","dc_source","rules_source"}

def load_rules(engine_cards: list[dict]) -> Rules
def load_actor_state(seat: dict, cards: list[dict]) -> ActorState
def resolve_check(*, roll: int, actor: str | None, actor_state: ActorState | None,
                  rules: Rules, attribute: str | None = None,
                  skill: str | None = None, declared_dc: int | None = None) -> CheckResult
def apply_growth(actor_state: ActorState, result: CheckResult, rules: Rules) -> ActorState
```

#### 3.8.3 公式与边界

| 项 | 规则 |
| --- | --- |
| 属性修正 | `attr_mod = clamp((value - 10) // 2, -5, +5)`；缺属性 → `value = 10` → `attr_mod = 0`，`attributes_missing=True` |
| 技能修正 | `skill_mod = clamp(rank, 0, 5)`；缺技能 → 0 |
| `total` | `roll + attr_mod + skill_mod` |
| `success` | `total >= difficulty` |
| `difficulty` | `declared_dc` → `rules.dc_table[skill]` → `rules.default_dc`（12）；**钳制到 `[1, 100]`**（`writer_snapshot:225` 校验） |
| `roll` | 调用方保证 `1..20`（`writer_snapshot:224` 校验）；ruleset 内部再 assert |
| 成长 | `success=True` 且 `skill` 非空 → `skills[skill] = min(rank+1, 5)`，写回 `objects["character"][name]`（`origin="engine"`） |
| 成长写回 | 走 `play_world` 的 **engine origin**（`op="set"` 只允许 engine/author，R9） |

#### 3.8.4 来源优先级（B14 / B15，Q9 已定稿）

**属性（B14）**：
1. `seat["profile"]`（`roster()` 的 `fields`，`theatre.py:307`）里键为 `体魄` / `心智` / `社交` 的整数值；
2. `seat["profile"]["attributes"]` 形如 `"体魄:12,心智:9"` 的字符串；
3. `StoryCard(kind="character").fields`（`roster()` 已把 `card:*` 合并进 `profile`，`theatre.py:344`）；
4. 缺失 → `DEFAULT_ATTRIBUTE_VALUE=10` + `attributes_missing=True`，开场在 `public["world_state"]["character"][name]["attributes_missing"]` 标注。

**规则（B15）**：
1. `scene["engine_cards"]` 中 `kind="rule"` 的卡（`runtime_cards()`，`theatre.py:373-386`），`fields` 含 `dc` / `属性` / `技能` / `难度`；
2. 解析失败 → 回落 `Rules()` 缺省，`source="default"`。

**只改 `tabletop`**：`adventure` / `simulation` / `scene` / `tavern` 的裁决逻辑**一行不改**（PRD §3.9）。

### 3.9 分区形态与 session（B5–B8）

#### 3.9.1 `play_session` payload

```jsonc
{
  "signature": "<sha256 of request body>",
  "genre": "adventure",           // adventure | tabletop | simulation | theatre
  "mode": "adventure",            // 既有 5 值，**不变**（Q12）
  "title": "暴雨中的边境车站",
  "root_id": 12,                  // theatre_turn 根行 id
  "ruleset": {"source": "card", "attributes": ["体魄","心智","社交"], "dc_table": {"撬锁": 15}},
  "checkpoints": [{"turn_id": 15, "label": "拿到船票", "created_at": "2026-10-20T08:00:00Z"}],
  "status": "active",             // active | sealed
  "sealed_at": null
}
```

**genre ↔ mode 映射**（Q12：mode 值不变）：

| genre | 允许的 mode | 中文名 |
| --- | --- | --- |
| `adventure` | `adventure` | 文字冒险 |
| `tabletop` | `tabletop` | 跑团 |
| `simulation` | `simulation` | 模拟经营 |
| `theatre` | `scene` / `tavern` | 角色剧场（内部保留两个 mode） |

#### 3.9.2 端点（新文件 `backend/app/routers/play.py`）

| 方法 | 路径 | 请求体 | 响应 |
| --- | --- | --- | --- |
| GET | `/api/projects/{pid}/play/sessions` | — | `{sessions:[Session], genres:[{genre,label,description,modes}]}` |
| POST | `/api/projects/{pid}/play/sessions` | `{request_id, genre, mode?, title?}` | 201 `{session}` |
| GET | `/api/projects/{pid}/play/sessions/{sid}` | — | `{session, performance}`（`performance` = 既有 `theatre.branch()` 形状 + `world_state`） |
| POST | `/api/projects/{pid}/play/sessions/{sid}/checkpoints` | `{turn_id, label}` | `{session}` |
| POST | `/api/projects/{pid}/play/sessions/{sid}/seal` | — | `{session}` |

`Session` 出参：`{id, genre, mode, title, root_id, status, turn_count, last_turn_id, checkpoints, created_at, sealed_at}`。

**幂等**：`dedupe_key = "play-session:" + request_id`；重复请求比对 `signature`，不符 → 409（同 `routers/theatre.py:196-198` 范式）。

**与既有 `/theatre` 的关系（重要）**：

- `POST /api/projects/{pid}/theatre` **一行不改**（445 行测试）。
- 开新场**不自动建 session**（否则 `test_theatre.py` 的 `assert not list_messages(db, 1)` 等断言会因多出的 `play_session` 行而红——`list_messages` 是否过滤 kind 需工程师实测确认；为安全起见**由前端显式建 session**）。
- PlayHub 的「开一局」流程：① `POST /play/sessions` 拿 `sid` → ② `POST /theatre`（带 `opening`）拿 `root_id` → ③ `PATCH` 回填 `root_id`（用 `POST /play/sessions/{sid}/bind` `{root_id}`）。
  - **新增端点** `POST /api/projects/{pid}/play/sessions/{sid}/bind`，body `{root_id}`，校验该 `root_id` 是本项目的 `theatre_turn` 根行（`path == []`），否则 409。

#### 3.9.3 分支树与存档点（B7）

- **自动存档**：每回合一条 `theatre_turn`（Q8，零额外成本）→ 前端把 `room.history` 的每一行都当可回溯节点。
- **手动打点**：`POST /play/sessions/{sid}/checkpoints` 写 `play_session.payload["checkpoints"]`。
- **从存档点继续**：前端用 `checkpoint.turn_id` 作为 `parent_id` 调 `POST /theatre` → 新分支的 `path` 祖先链止于该 turn → `aggregate()` 只含该 turn 及其祖先 → **V4「不继承存档点之后的变更」自动成立**。
- **分支树渲染**：数据来自 `summary()` 既有 `parent_id` / `root` / `number`（`routers/theatre.py:59-66`），前端由平铺按钮（`TheatreView.vue:614-620`）改树形。
- **`world_state.checkpoint`**：聚合时取 `play_session.payload["checkpoints"]` 里**最近一个在当前分支上**的 `turn_id`；`play_world` 不知道 session，故由 `routers/play.py` 在返回时覆盖。

#### 3.9.4 状态面板读引擎投影（B8）

- `GET /api/projects/{pid}/theatre/{tid}` 的 `branch()` 返回值**追加** `world_state`（`play_world.to_payload(from_payload(...))`）。
- `TheatreView.vue:104-116` 的 `latestChanges` / `stateGroups` **删除**，改为读 `current.world_state.objects`。
- **口径一致性测试**：构造一段 `changes`，断言前端 TS 实现（vitest）与后端 `aggregate()` 对同一输入产出相同的 `(kind, target) → after` 映射。

### 3.10 `advance()` 注入 world_state（B2）

```python
# theatre.py:596-601，public 构造之后、ask() 之前
    world = play_world.apply_turn(
        play_world.from_payload(scene.get("world_state_seed")),
        {"id": len(rounds) + 1, "changes": []},        # 本回合尚未产出
        scene=scene, secrets=_seat_secrets(scene))
    world = play_world.aggregate(rounds, scene=scene) if rounds else world
    public["world_state"] = play_world.render_for_prompt(world)
```

**必须确认的既有断言**（`tests/test_theatre.py`）：

| 断言 | 位置 | 风险 | 保证 |
| --- | --- | --- | --- |
| `all(x not in host for x in ["信念","极短","快哉","memory"])` | `:91` | `world_state` 不得含私密 | R7 + `render_for_prompt` 只输出 `objects` |
| `"灯芯是谁换的" not in prompt`（hook 不泄漏） | `:98` | `world_state` 不得含 hook | `render_for_prompt` 不读 `hook` |
| `all("查清旧信" not in c.args[1] for c in call_args_list[-2:])` | `:137` | plans 不泄漏 | `world_state` 不含 plans |
| `context["player"] == "秋" and "私人" not in str(context)` | `:419` | — | R7 |
| `public["period"] == i+1 and public["previous_state"] == ...` | `:442` | 既有键不能被覆盖 | 只**新增** `world_state` 键 |
| `"plans" not in json.loads(host_prompt)` | `:139` | — | 不新增 `plans` 键 |

**`render_for_prompt` 输出形状**：

```jsonc
{
  "scene":        {"北港": {"after": "夜色已深", "reason": "船离岸", "since_turn": 11}},
  "character":    {"秋": {"after": "…", "reason": "…", "since_turn": 12,
                          "attributes": {"体魄": 12}, "skills": {"潜行": 3}}},
  "relationship": {…}, "resource": {…}, "rule": {…}, "item": {…},
  "truncated": 0
}
```

**体积控制**：`objects` 总数 > `MAX_OBJECTS_IN_PROMPT`（40）时按 `turn_id` 降序取前 40，`truncated` 记被裁掉的条数。

### 3.11 落库（B2 的写侧）

```python
# routers/theatre.py:229-234，data 构造时追加
    world_after = play_world.apply_turn(world_before, {"id": <new row id?>, "changes": result["changes"]},
                                        scene=scene, secrets=_seat_secrets(scene))
```

**时序问题**：`turn_id` 是自增主键，落库前拿不到。解法：**先 `db.add(row)` + `db.flush()` 拿 `row.id`，再把 `world_state` 写回 `row.payload`**（`payload` 是 JSON 列，flush 后可直接改对象再 commit）。`routers/theatre.py` 现有写法是 `db.add(row)` 后直接 `db.commit()`；改为 `db.add(row); db.flush(); row.payload = {**data, "world_state": play_world.to_payload(world)}; db.commit()`。

**`dropped` 落点**：`data["round"]["dropped"] = [e.__dict__ for e in world.dropped]`（可读原因，V3）。

### 3.12 文件清单（能力二）

| 文件 | 动作 | 关键改动 |
| --- | --- | --- |
| `backend/app/generation/play_world.py` | **新** | §3.2–§3.5 全部（~450 行，纯函数） |
| `backend/app/generation/rulesets/__init__.py` | **新** | 空 |
| `backend/app/generation/rulesets/tabletop.py` | **新** | §3.8（~180 行，纯函数） |
| `backend/app/generation/theatre.py` | 改 | `StateChange` +4 可选字段；`advance()` 注入 `world_state`（`:596-601`）+ tabletop 检定（`:607-609`）；`inherit()` 追加 `world_state_seed`（`:445-475`）；`writer_snapshot()` 追加投影（`:246-264`）；HOST 提示词补 `op/qty/unit/owner` 说明（`:544-553`） |
| `backend/app/routers/theatre.py` | 改 | 落库时写 `payload["world_state"]` + `round.dropped`（`:229-234`）；`branch()` 返回值追加 `world_state`（`:111-124`） |
| `backend/app/routers/play.py` | **新** | §3.9.2 六个端点 |
| `backend/app/main.py`（或路由注册处） | 改 | `include_router(play.router)` |
| `frontend/src/views/PlayHub.vue` | **新** | 分区首页（4 款游戏 + 已开的局） |
| `frontend/src/views/TheatreView.vue` | 改 | B8 状态面板改读后端投影（删 `:104-116` 折叠）；B7 树形渲染（`:614-620`）；物品栏面板 |
| `frontend/src/api/theatre.ts` | 改 | `StateChange` +4 可选字段；新增 `WorldState` / `ObjectEntry` / `PlaySession` 类型 |
| `frontend/src/api/client.ts` | 改 | 6 个 `/play/*` 端点封装 |
| `frontend/src/router/index.ts` | 改 | `/projects/:id/play` 下加子路由（`hub` / `:sid`） |
| `tests/test_play_world.py` | **新** | 聚合 / 校验 / 数量运算 / 继承 / 投影 / 幂等 |
| `tests/test_play_sessions.py` | **新** | B5 端点 + 分区形态 |
| `tests/test_rulesets_tabletop.py` | **新** | 检定公式 / 属性来源 / 规则来源 / 成长 |
| `tests/test_theatre.py` | 改 | 追加 world_state 相关断言（**既有 445 行断言一行不改**） |

---

## 4. 能力三：大纲两段式提案态（C1–C10）

### 4.1 模块与模型（C1）

```python
# backend/app/generation/outline_proposal.py（新文件）
from app.generation.story_plan import Overview, Volume
from app.schemas import StrictRequest

KIND = "outline_proposal"
MAX_SYNOPSIS = 400
MAX_VOLUMES = 8
MAX_VOLUME_TEXT = 60
MAX_ANSWER = 2000
MAX_TOTAL = 800

class ProposalOverview(Overview):                 # 复用 story_plan.Overview，收紧 synopsis
    synopsis: str = Field(min_length=1, max_length=MAX_SYNOPSIS)

class ProposalVolume(Volume):                     # 复用 story_plan.Volume，收紧 goal/turn
    goal: str = Field(min_length=1, max_length=MAX_VOLUME_TEXT)
    turn: str = Field(min_length=1, max_length=MAX_VOLUME_TEXT)

class Proposal(StrictRequest):                    # extra="forbid" → 闸 1
    answer: str = Field(min_length=1, max_length=MAX_ANSWER)
    overview: ProposalOverview
    volumes: list[ProposalVolume] = Field(min_length=1, max_length=MAX_VOLUMES)

    @model_validator(mode="after")
    def contiguous(self):                          # 与 story.Architecture 同规则
        last = 0
        for volume in self.volumes:
            if volume.start != last + 1 or volume.end < volume.start:
                raise ValueError("从第 1 章开始连续分卷，卷与卷之间不能重叠或留空")
            last = volume.end
        if last < 2:
            raise ValueError("全书至少 2 章，否则无法生成时间线骨架")
        return self
```

> **为什么提案态就要校验分卷连续性**：`to_architecture()`（§4.4）要求 `Architecture` 校验通过；若留到确认时才炸，作者已经等了一轮。**并且 `last >= 2` 是 §0-X5 的硬约束。**

### 4.2 四道闸（C1）

| 闸 | 实现 | 位置 |
| --- | --- | --- |
| **1 schema 硬约束** | `Proposal` 继承 `StrictRequest`（`extra="forbid"`），只接受 `answer` / `overview` / `volumes` | `parse_proposal()` |
| **2 字数上限** | `synopsis ≤ 400`、`goal`/`turn ≤ 60`、卷数 ≤ 8；**整份输出 ≤ 800 字**（`len(answer)+len(premise)+len(synopsis)+len(ending)+Σ(len(goal)+len(turn))`） | `parse_proposal()` 末尾 |
| **3 提示词禁令** | `SYSTEM` 明确「本轮只出全书简介与分卷走向。不写章号级事件、不列人物全名清单、不写伏笔埋设与回收、不写时间线。」 | `SYSTEM` 常量（参照 `outline_room.SYSTEM:70`） |
| **4 服务端后置校验** | `_DETAIL_MARKS` 正则扫章级标记；命中 → **带原因重试一次**；仍命中 → **截断并提示作者**（不静默放行） | `scan_detail_leak()` + `generate()` |

```python
_DETAIL_MARKS = re.compile(
    r"第\s*[0-9一二三四五六七八九十百]+\s*章|埋设|回收|伏笔|时间线|出场章|章纲")

def parse_proposal(raw: str) -> Proposal:
    """闸 1 + 2。抛 ValueError（可读中文）。"""

def scan_detail_leak(proposal: Proposal) -> list[str]:
    """闸 4。返回违规片段列表（空 = 通过）。
    只扫 answer / premise / synopsis / ending / 各卷 goal / turn，不扫 title（卷名允许含「章」）。"""

def generate(provider, context: dict, *, attempts: int = 2) -> tuple[Proposal, dict]:
    """闸 4 完整版：命中 → 带 violations 重试一次 → 仍命中则截断并返回 truncated=True。"""
```

`generate()` 返回的 `info`：`{"attempts": int, "violations": [str], "truncated": bool, "chars": int, "note": str}`。

**截断语义**（闸 4 兜底）：仍违规时**不静默放行**——`answer` 中违规句替换为「（此处细节已略去，请确认方向后再展开）」，`truncated=True`，并在返回给作者的 `answer` 末尾追加「⚠️ 模型本轮越界写了章级细节，已截断」。`overview` / `volumes` 若违规则整条置空并要求作者「改一改」。

### 4.3 落库与三动作（C3 / C4）

#### 4.3.1 落库

`AssistantMessage(kind="outline_proposal", role="assistant", dedupe_key="outline-proposal:"+request_id, payload=...)`

```jsonc
{
  "signature": "<sha256>",
  "status": "pending",              // pending | accepted | rejected | superseded
  "base_fingerprint": "<story.fingerprint(project, active)>",
  "answer": "…", "overview": {…}, "volumes": [ … ],
  "violations": [], "attempts": 1, "truncated": false, "chars": 612,
  "synthesized_timeline": true,
  "parent_proposal_id": null,       // 「改一改」时指向上一版
  "source": "agent" | "http",
  "created_at": "2026-10-20T08:00:00Z"
}
```

**纪律（V3）**：**不写** `project.outline`、**不写** `story_active`（`story_plan.ACTIVE`）。

**过期判定**：`base_fingerprint` 用 `story.fingerprint(project, story_plan.active_row(db, pid))`（`story_plan.py:215-221`）；确认时重算，不符 → 409。

#### 4.3.2 端点（新文件 `backend/app/routers/outline_proposal.py`）

| 方法 | 路径 | 请求体 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/projects/{pid}/outline-proposals` | `{request_id, message, parent_id?}` | 非 agent 路径；服务端调模型（闸 4 完整版）。**C9/P1** |
| GET | `/api/projects/{pid}/outline-proposals` | — | 历史列表（C8/P1） |
| POST | `/api/projects/{pid}/outline-proposals/{id}/accept` | `{base_fingerprint, deep: bool}` | 同意并深入（Q5：`deep=true` 默认走 `/story-room/deep`，`false` 走快速 `plan_outline`） |
| POST | `/api/projects/{pid}/outline-proposals/{id}/revise` | `{request_id, message}` | 改一改 → 新提案，`parent_proposal_id=id`，旧提案置 `superseded`；**仍不构造细节**（V6） |
| POST | `/api/projects/{pid}/outline-proposals/{id}/reject` | — | 先不要 → `rejected`，留痕 |
| PUT | `/api/projects/{pid}/outline-proposals/{id}` | `{overview, volumes}` | 作者手改（Q6，沿用 `story-room` 的 `manual` 范式）；改完仍 `pending` |

#### 4.3.3 提案卡（C3）

复用 `pending_actions.build_action_proposal_action()`（`pending_actions.py:594`），**不新造卡片机制**。卡片本身**不落库**（该函数 docstring 明确）。三动作通过 `options` 的 `body_patch` 机制给出：

```python
build_action_proposal_action(
    project_id=pid, kind="outline_proposal",
    title="先出一版全书简介与分卷走向",
    detail={"proposal_id": id, "overview": {...}, "volumes": [...]},
    action_endpoint=f"/api/projects/{pid}/outline-proposals/{id}/accept",
    action_body={"base_fingerprint": fp, "deep": True},
    options=[
        {"label": "同意并深入", "body_patch": {"deep": True}},
        {"label": "快速出粗纲", "body_patch": {"deep": False}},
        {"label": "改一改",   "body_patch": {"_action": "revise"}},
        {"label": "先不要",   "body_patch": {"_action": "reject"}},
    ],
    risk_level="low")
```

### 4.4 深入态衔接（C5）——**关键修正**

#### 4.4.1 问题

`story_plan_pipeline.run()`（`:981-983`）：

```python
for role, schema in schemas.items():
    if role in artifacts:
        artifacts[role] = schema.model_validate(artifacts[role]).model_dump()   # ← 必跑
```

`Architecture.timeline: list[Event] = Field(min_length=2, max_length=120)`（`story_plan.py:114`）是**必填**。直接把 `{overview, volumes}` 预置进 `artifacts["architecture"]` → `ValidationError`。

#### 4.4.2 `to_architecture()`

```python
def to_architecture(proposal: Proposal) -> dict:
    """把提案确定性地补成合法 Architecture（零模型调用）。"""
    events: list[Event] = []
    for i, vol in enumerate(proposal.volumes):
        events.append(Event(
            chapter=vol.start,
            time=f"第{vol.start}章起",
            cause=(proposal.volumes[i-1].turn if i else proposal.overview.premise),
            event=vol.goal,
            tension=min(5, 2 + i)))
    last = proposal.volumes[-1].end
    if events[-1].chapter != last:
        events.append(Event(chapter=last, time=f"第{last}章",
                            cause=proposal.volumes[-1].turn,
                            event=proposal.overview.ending, tension=5))
    return Architecture(overview=proposal.overview, volumes=proposal.volumes,
                        timeline=events).model_dump()
```

**校验通过条件**（`story_plan.py:125-127`）：`chapters == sorted(set(chapters))`、`chapters[0] == 1`、`chapters[-1] == last`。
- `Proposal.contiguous` 已保证 volumes 从 1 连续 → 各 `vol.start` 严格递增且首项为 1 ✓
- `last >= 2` 已由 `Proposal.contiguous` 保证 → 末章 Event 的章号与最后一个 `vol.start` 不同时才追加，避免重复 ✓
- `tension` 钳制在 `[2,5]` ✓

**诚实标注**：`payload["synthesized_timeline"] = True`；L3 报告与提案卡上显示「时间线骨架由分卷走向自动生成，深入构造时会被细化」——**不把合成内容当模型产出**。

#### 4.4.3 注入点

`routers/story_plan.py` 的 `DeepTurn`（`:50-51`）**新增可选字段**：

```python
class DeepTurn(Turn):
    confirm_deep_planning: Literal[True]
    proposal_id: int | None = Field(default=None, gt=0)      # 新增
```

`run_deep_story_plan_job()`（`:678`）在**算完 `context_key` 之后**（`:749-757`，避免 `if artifacts and payload.get("context_key") != context_key` 误判）注入：

```python
        if body.proposal_id:
            row = db.scalar(select(AssistantMessage).where(
                AssistantMessage.project_id == pid,
                AssistantMessage.kind == outline_proposal.KIND,
                AssistantMessage.id == body.proposal_id))
            if row is None or row.payload.get("status") != "pending":
                raise RuntimeError("提案不存在或已处理，请重新发起规划")
            if row.payload.get("base_fingerprint") != story.fingerprint(project, active):
                raise RuntimeError("提案已过期（作品资料已变化），请重新出提案")
            artifacts["architecture"] = outline_proposal.to_architecture(
                Proposal.model_validate({k: row.payload[k] for k in ("answer", "overview", "volumes")}
                                        | {"answer": row.payload["answer"]}))
            payload["proposal_id"] = body.proposal_id
            row.payload["status"] = "accepted"
```

> pipeline 的 `if "architecture" not in artifacts`（`:984`）分支天然跳过模型调用 → **V5「不重复调用 architecture 阶段」**。

### 4.5 agent 工具侧（C2）

#### 4.5.1 必须同步的四处（模块级 assert 会 fail loud）

`backend/app/agents/action_proposals.py:1015-1017`：

```python
assert set(PRECONDITIONS) == set(ACTION_KINDS), '每类动作都要有前提算法'
assert set(EXECUTORS) == set(ACTION_KINDS), '每类动作都要有执行器'
assert set(ACTION_ENDPOINTS) == set(ACTION_KINDS), '每类动作都要有端点'
```

→ 新增 `ACTION_KINDS` 项 `"propose_outline"` 时，**必须同时**加：

| 表 | 新项 |
| --- | --- |
| `ACTION_KINDS`（`:30-41`） | `"propose_outline"` |
| `PRECONDITIONS`（`:305-317`） | `_precondition_propose_outline` |
| `EXECUTORS`（`:815-826`） | `_exec_propose_outline` |
| `ACTION_ENDPOINTS`（`:868-879`） | `'/api/projects/{project_id}/outline-proposals'` |
| `build_action_body()`（`:882`） | `if kind == 'propose_outline': return {...}` |
| `registry.py` 的 `propose_action.kind` enum（`:4041-4050`） | `"propose_outline"` |
| `registry.py` 的工具参数 schema | `answer` / `overview` / `volumes` 三个 object 参数 |

#### 4.5.2 前提与执行器

```python
def _precondition_propose_outline(db, project, params):
    """与 _precondition_plan_outline 同源 + 追加「没有 pending 的提案」。"""
    payload = {
        'has_outline': bool(_outline_text(project)),
        'premise': (project.premise or '').strip(),
        'bible': project.plot_bible or {},
        'pending_proposals': sorted(_pending_proposal_ids(db, project)),
    }
    return _digest(payload), '项目还没有剧情大纲、设定未变，且没有待确认的提案'

def _exec_propose_outline(db, project, proposal, *, actor=None, background_tasks=None):
    """只落 outline_proposal 行（status=pending）。不写 project.outline / story_active。"""
    body = proposal.body_json if isinstance(proposal.body_json, dict) else {}
    try:
        parsed = outline_proposal.parse_proposal(json.dumps(body, ensure_ascii=False))
    except ValueError as exc:
        raise ActionProposalError('invalid_proposal', str(exc))
    violations = outline_proposal.scan_detail_leak(parsed)
    if violations:
        raise ActionProposalError('proposal_leaks_detail',
                                  '提案越界写了章级细节：' + '、'.join(violations[:3]))
    row = AssistantMessage(project_id=project.id, kind=outline_proposal.KIND,
                           role='assistant', text=parsed.answer,
                           dedupe_key='outline-proposal:' + str(body.get('request_id') or proposal.id),
                           payload={...})
    db.add(row); db.commit()
    return {'proposal_id': row.id, 'violations': [], 'note': '提案已保存，等待作者确认；确认前不会写入大纲。'}
```

#### 4.5.3 工具路径的闸 4 降级（**设计决策**）

`registry.py` 的 docstring 明确「工具实现 = 复用既有只读入口」「写操作不在本表」，工具 callable **拿不到 provider**（db session 由 router 注入，provider 不注入）。因此：

| 路径 | 闸 4 行为 |
| --- | --- |
| **agent 工具**（`propose_action(kind="propose_outline")`） | 模型本身就是调用者，**无法在工具内再调模型重试** → 服务端 `parse_proposal` + `scan_detail_leak` 校验，违规则**拒绝建卡**并把 `violations` 回灌给 agent 下一轮重出（不静默放行） |
| **HTTP 端点**（`POST /outline-proposals`） | 闸 4 完整版：服务端调模型 → 命中带原因重试一次 → 仍命中则截断 + 提示 |

`plan_outline`（既有）**语义一行不改**（既有 agent 行为与测试不变）；「先出提案」由 agent 提示词引导 + `propose_outline` 工具可用性实现。

### 4.6 文件清单（能力三）

| 文件 | 动作 | 关键改动 |
| --- | --- | --- |
| `backend/app/generation/outline_proposal.py` | **新** | `Proposal` / `ProposalOverview` / `ProposalVolume` / `SYSTEM` / `parse_proposal` / `scan_detail_leak` / `generate` / `to_architecture`（~260 行） |
| `backend/app/routers/outline_proposal.py` | **新** | §4.3.2 六个端点 |
| `backend/app/agents/action_proposals.py` | 改 | `ACTION_KINDS` + `PRECONDITIONS` + `EXECUTORS` + `ACTION_ENDPOINTS` + `build_action_body` 各加一项 |
| `backend/app/agents/registry.py` | 改 | `propose_action` 的 `kind` enum + `answer`/`overview`/`volumes` 参数 schema（`:4041-4080`） |
| `backend/app/routers/story_plan.py` | 改 | `DeepTurn.proposal_id`（`:50-51`）；`run_deep_story_plan_job` 注入 `artifacts["architecture"]`（`:749` 之后） |
| `backend/app/main.py`（或路由注册处） | 改 | `include_router(outline_proposal.router)` |
| `frontend/src/api/types.ts` / `client.ts` | 改 | 提案态类型与端点封装 |
| `frontend/src/views/StoryPlanView.vue` | 改（P1/C8） | 提案历史列表 |
| `tests/test_outline_proposal.py` | **新** | 双向测试（偷跑被拒/被截断、确认前 outline 不变、确认后 architecture 不重复调用） |

---

## 5. 任务列表（四批次，按依赖排序）

> **每批次末尾必须有「跑全量门禁」任务。** 门禁命令见 §7.1。
> 「规模」= 预估净增/净改行数。

### 批次 1 · 底座（**必须串行**：同一条生成链路，接口互相咬合）

| 任务 | PRD | 文件 | 依赖 | 验收标准 | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T1.1 世界状态引擎内核** | B1 | `backend/app/generation/play_world.py`（新）、`tests/test_play_world.py`（新） | — | ① `python -m pytest tests/test_play_world.py -q` 全绿；② **LOCATE 无关**：34 条聚合/校验/数量/继承/投影断言；③ `aggregate()` 对同一输入幂等（连续调用 3 次 `to_payload` 逐字节相同）；④ 12 条拒绝规则（R1–R12）逐条有测试；⑤ `from_payload(None, fallback_turns=...)` 对老 payload 兼容；⑥ `project_public` 空状态返回 `None` | +450 / +380 |
| **T1.2 注入 + 校验 + 落库（同批，硬风险）** | **B2 + B9** | `backend/app/generation/theatre.py`（`advance():596-601`、`StateChange:71-78`、HOST 提示词 `:544-553`）、`backend/app/routers/theatre.py`（`:111-124`、`:229-234`）、`tests/test_theatre.py`（**只追加**） | T1.1 | ① `tests/test_theatre.py` 445 行既有断言**全绿**；② V2：第 1 轮 `item` 变化，第 20 轮 `public["world_state"]` 仍含该道具（构造测试）；③ V3：未知对象的 `changes` 被丢弃且 `round.dropped` 有可读原因；④ R7：含 `seat.secret` 的 change 被丢弃；⑤ `git diff --stat backend/app/models.py backend/app/db.py` 为空 | +120 / +30 |
| **T1.3 跨场继承 + 写手投影** | B3 + B4 | `backend/app/generation/theatre.py`（`inherit():445-475`、`writer_snapshot():246-264`）、`tests/test_theatre_writer_snapshot.py`（**只追加**） | T1.2 | ① `tests/test_theatre_writer_snapshot.py` 151 行既有断言**全绿**（`path` 校验与秘密隔离一行未改）；② 跨场继承受章节约束（`chapter` 更早 → 409，既有）；③ 投影不含私密串（扫 11 个串）；④ `content_hash` 稳定 + 兄弟分支不同；⑤ 空状态投影为 `None` | +60 / +40 |
| **T1.4 去 AI 味：定位 + 统一判定** | A1 + A2 | `backend/app/generation/ai_flavor_catalog.py`、`backend/app/generation/deslop_guard.py`、`backend/tests/test_ai_flavor_catalog.py`、`backend/tests/test_deslop_guard.py` | —（与 T1.1–T1.3 并行） | ① V1：34 条规则逐条 `locate()` 非空断言 + `p_para_cv` 恒 `[]`；② LOCATE-COUNT-INVARIANT 断言；③ **parity 测试**：`catalog.sentence_spans` vs `deslop_guard._sentences`；④ V2 源码级断言：`_GAZE_RE` / `_BARE_COLON_RE` / `_EMOTION_GESTURE_RE` / `_DIALOGUE_EXPLAIN_RE` / `_label` 在 `deslop_guard` 源码中**已不存在**；⑤ `build_report()` 的 `hits`/`score`/`rules`/`gaze_count` 与改造前逐字节相同（回归基线断言）；⑥ `test_deslop_guard.py` 既有 8 个测试全绿 | +260 / +140 |
| **T1.5 去 AI 味：透传 + 多轮 + 还原** | A3 + A4 + A5 + A6 + A7 | `backend/app/generation/repetition.py`、`backend/app/generation/engine.py`、`backend/app/config.py`、`backend/app/routers/deslop.py`（新）、`backend/tests/test_deslop_rounds.py`（新）、`backend/tests/test_deslop_restore.py`（新）、`frontend/src/api/types.ts`、`frontend/src/utils/manuscriptReview.ts`、`frontend/src/components/WritingPanel.vue` | T1.4 | ① V5：`GET /api/projects/{pid}/generations` 的 `quality` 含三键；前端三项 check 能渲染；② V3：构造「单轮改不动」文本，恰好跑满 3 轮，`rounds == 3` 且 `stop_reason` 可读；③ V4：护栏必然拒绝的文本**不改正文且不进入第 2 轮**；④ V6：还原后 `text` 与 `summary` 同时回退 + 摘要树重建 + `text_version` 不匹配 409 + 重复还原 409；⑤ **双向测试**：达标采纳 + 不达标保留原稿；⑥ `test_author_roles.py:400,425` 的 `deslop_rewrite` 断言仍绿；⑦ V7：正文卡片常驻元素 ≤ 1 行文字 + 1 个开关（前端静态扫描断言） | +280 / +320 |
| **T1.6 批次 1 门禁** | B10 | — | T1.1–T1.5 | `tests=5766+ failures=0 errors=0 skipped=2`（XML 读数）；`git diff --stat backend/app/models.py backend/app/db.py` 为空 | — |

### 批次 2 · 分区形态（与批次 1 后半段可并行；依赖 B1 schema 冻结 = T1.1 完成）

| 任务 | PRD | 文件 | 依赖 | 验收标准 | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T2.1 session 存储 + 路由** | B5 | `backend/app/routers/play.py`（新）、`backend/app/main.py`、`tests/test_play_sessions.py`（新） | T1.1（schema 冻结） | ① 6 个端点契约测试；② `dedupe_key` 幂等 + signature 不符 409；③ V1：同一项目 ≥ 2 款游戏 ≥ 2 个存档，**互不串状态**（各 session 的 `root_id` 聚合结果互不相交）；④ genre↔mode 映射校验（`theatre` 款允许 `scene`/`tavern`）；⑤ `bind` 校验 `root_id` 是本项目根行 | +280 / +220 |
| **T2.2 分区首页** | B6 | `frontend/src/views/PlayHub.vue`（新）、`frontend/src/router/index.ts`、`frontend/src/api/client.ts`、`frontend/src/api/theatre.ts` | T2.1 | ① V1：分区首页可见 4 款游戏；② 每局可继续 / 另开 / 封存；③ `npm run build` + `vitest` 绿；④ 既有 `TheatreView.vue` 路由不变（5 模式下拉保留） | +320 / +60 |
| **T2.3 批次 2 门禁** | B10 | — | T2.1, T2.2 | 同 T1.6 | — |

### 批次 3 · 三条并行线（只在世界状态 schema 上有交集，schema 已在批次 1 定稿）

| 任务 | PRD | 文件 | 依赖 | 验收标准 | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T3.1 分支树 + 存档点 + 状态面板** | B7 + B8 | `frontend/src/views/TheatreView.vue`（`:100-116`、`:414-419`、`:614-620`）、`frontend/src/api/theatre.ts`、`backend/app/routers/play.py`、`tests/test_play_sessions.py` | T1.3, T2.1 | ① V4：分支树渲染 ≥ 3 层、节点可跳转；② 显式存档点可创建、可从存档点继续，且**从存档点继续不继承存档点之后的变更**；③ B8：前端 `latestChanges`/`stateGroups` 已删除，状态面板读 `world_state.objects`；④ **口径一致性测试**：前端折叠实现与后端 `aggregate()` 对同一输入产相同映射 | +260 / +120 |
| **T3.2 物品栏结构化 + 来源白名单** | B11 + B12 | `backend/app/generation/play_world.py`、`backend/app/generation/theatre.py`（`StateChange`、HOST 提示词）、`frontend/src/views/TheatreView.vue`、`frontend/src/api/theatre.ts`、`tests/test_play_world.py` | T1.2（含 B9 校验位） | ① V5：余额 2 消耗 3 → 引擎拒绝透支并记原因，余额不变；② 模型无法直接改余额（`op="set"` 被 R9 拒）；③ B12：`runtime_cards()` 之外的物品被丢弃；④ **legacy 兼容**：老自由文本 `after` 全部走 legacy 分支，445 行既有测试全绿；⑤ `mixed=True` 条目前端显示「数量未跟踪」 | +200 / +180 |
| **T3.3 数值检定 + 属性来源 + 规则来源** | B13 + B14 + B15 | `backend/app/generation/rulesets/__init__.py`（新）、`backend/app/generation/rulesets/tabletop.py`（新）、`backend/app/generation/theatre.py`（`:607-609`、`:296-348`、`:373-386`）、`tests/test_rulesets_tabletop.py`（新） | T1.1（`objects.character` 写入协议） | ① V6：属性/技能修正不同时 `public["check"].success` 随之变化；② `roll`/`difficulty`/`success` **三字段形状不变**，`writer_snapshot` 校验仍通过；③ **既有测试绿**：`secrets.randbelow` 恰好调用一次且参数为 20；默认 `difficulty == 12`、修正 0 时 `roll=12 → success=True`；④ 成长写回后下一轮修正值生效；⑤ B15：规则优先从 `StoryCard(kind="rule")` 读，解析失败回落缺省并记 `source="default"`；⑥ 只改 `tabletop`，其他 4 个 mode 裁决不变 | +240 / +200 |
| **T3.4 批次 3 门禁** | B10 | — | T3.1–T3.3 | 同 T1.6 | — |

### 批次 4 · 收口

| 任务 | PRD | 文件 | 依赖 | 验收标准 | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T4.1 大纲两段式** | C1–C6 | `backend/app/generation/outline_proposal.py`（新）、`backend/app/routers/outline_proposal.py`（新）、`backend/app/agents/action_proposals.py`、`backend/app/agents/registry.py`、`backend/app/routers/story_plan.py`、`tests/test_outline_proposal.py`（新） | T1.6（**批次 1 门禁绿后才开工**，避免与 theatre 改动叠在同一轮门禁里） | ① V1：第一段回复只含简介 + 分卷走向；② V2：单次输出 ≤ 800 字（服务端断言）；③ V3：确认前 `project.outline` 与 `story_active` 均无变化（查库断言）；④ V4：构造偷跑响应 → 重试一次仍违规 → 截断 + 提示，**不静默放行**；⑤ V5：确认后 pipeline **不重复调用** `architecture`（`provider.chat` 调用计数断言）；⑥ V6：「改一改」多轮后仍为提案态；⑦ `action_proposals.py` 的三条模块级 assert 通过；⑧ `tests/test_story_plan.py` / `tests/test_story_plan_pipeline.py` / `tests/test_outline_room.py` 全绿 | +420 / +300 |
| **T4.2 全量门禁 + 零 DDL 复核** | B10 | — | T4.1 | ① `tests=5766+ failures=0 errors=0 skipped=2`（XML 读数，注明 5766 口径与 HEAD）；② `git diff --stat backend/app/models.py backend/app/db.py` 为空；③ 不 `git push` | — |

### 5.1 任务依赖图

```mermaid
graph TD
    T11["T1.1 世界状态引擎内核<br/>B1"] --> T12["T1.2 注入+校验+落库<br/>B2+B9（同批硬风险）"]
    T12 --> T13["T1.3 继承+写手投影<br/>B3+B4"]
    T14["T1.4 locate+统一判定<br/>A1+A2"] --> T15["T1.5 透传+多轮+还原<br/>A3-A7"]
    T11 --> T16["T1.6 批次1门禁"]
    T13 --> T16
    T15 --> T16

    T11 --> T21["T2.1 session存储+路由<br/>B5"]
    T21 --> T22["T2.2 分区首页<br/>B6"]
    T22 --> T23["T2.3 批次2门禁"]

    T13 --> T31["T3.1 分支树+存档点+状态面板<br/>B7+B8"]
    T21 --> T31
    T12 --> T32["T3.2 物品栏+白名单<br/>B11+B12"]
    T11 --> T33["T3.3 数值检定<br/>B13+B14+B15"]
    T31 --> T34["T3.4 批次3门禁"]
    T32 --> T34
    T33 --> T34

    T16 --> T41["T4.1 大纲两段式<br/>C1-C6"]
    T34 --> T41
    T41 --> T42["T4.2 全量门禁+零DDL复核<br/>B10"]
```

**并行窗口**：`T1.4`（去 AI 味定位）与 `T1.1–T1.3`（文游底座）**完全并行**（不同文件、不同测试）；`T2.1/T2.2` 在 `T1.1` 完成后即可与 `T1.2–T1.5` 并行；`T3.1/T3.2/T3.3` 三条线并行。

### 5.2 四项「不能提前开工」的守卫

| 项 | 阻塞任务 | 若提前开工的后果 |
| --- | --- | --- |
| B11 物品栏（T3.2） | T1.1（`objects.item` schema）+ T1.2（B9 校验位） | 没有 B9，来源白名单无处挂 → 模型凭空造物直接污染物品栏 |
| B13 数值（T3.3） | T1.1（`objects.character` 写入协议） | 成长写回与物品 `owner` 在同一处交汇，协议不定会互相覆盖 |
| B7 分支树（T3.1） | T2.1（session 承载 checkpoint）+ T1.1（状态快照） | 「从存档点继续」拿不到存档点当时的状态 |
| B8 状态面板（T3.1） | T1.1（投影函数） | 继续用前端折叠 → 前后端两套口径长期漂移 |

### 5.3 两条硬风险在任务列表中的落位

| 风险 | 落位 |
| --- | --- |
| **B2 与 B9 必须同批** | 合并为**单个任务 T1.2**（不是两个任务）。`play_world.apply_turn()` 是注入与校验的**唯一入口**，不存在「只注入不校验」的代码路径 |
| **B4 只追加** | T1.3 的验收标准第 ① 条明确「`path` 校验与秘密隔离一行未改」；`writer_snapshot` 的 `public_text` / `private_values` 逻辑**不重构**，只在 `safe` 字典构造后追加一个键 |

---

## 6. 共享知识（跨文件 / 跨批次约定）

### 6.1 命名规范

| 类别 | 规范 | 例 |
| --- | --- | --- |
| Python 模块 | `snake_case`；**避开既有同名模块** | `play_world.py`（不是 `world_state.py`） |
| Python 函数 | `snake_case`；纯函数前缀 `aggregate` / `validate` / `render` / `project` | `play_world.aggregate` |
| Python 类 | `PascalCase`；数据类用 `@dataclass(frozen=True)` | `ObjectEntry` |
| JSON 键（payload） | `snake_case`；版本串用 `kebab-case` | `"version": "play-world-v1"` |
| TS 接口 | `PascalCase`；字段 `snake_case`（与后端 JSON 一致，**不做 camelCase 转换**） | `WorldState.objects` |
| HTTP 路径 | `/api/projects/{pid}/<资源>`；资源用**复数** | `/play/sessions` |
| `AssistantMessage.kind` | `snake_case`，≤ 32 字符 | `play_session` |
| `dedupe_key` | `<kind>:<request_id>`，≤ 128 字符 | `play-session:9f2c…` |

### 6.2 JSON 键命名总表（**跨文件唯一口径**）

| 键 | 位置 | 类型 | 语义 |
| --- | --- | --- | --- |
| `version` | `world_state` | `str` | 固定 `"play-world-v1"`；不符则回退重算 |
| `objects` | `world_state` | `dict[kind][target]` | 聚合后的当前状态 |
| `ledger` | `world_state` | `list[LedgerEntry]` | 最近 50 条变更（含被拒的） |
| `checkpoint` | `world_state` | `int \| None` | 最近存档点 `turn_id` |
| `turn_count` | `world_state` | `int` | 本分支回合数 |
| `dropped` | `world_state` / `round` | `list[LedgerEntry]` | 本回合被丢弃的条目 |
| `seq` | `ObjectEntry` / `LedgerEntry` | `int` | 该对象在本分支上的第几次变更 |
| `origin` | `ObjectEntry` | `str` | `model` / `card` / `engine` / `inherited` / `legacy_text` |
| `origin_ref` | `ObjectEntry` | `str` | `card:<id>` / `turn:<id>` / `""` |
| `mixed` | `ObjectEntry` | `bool` | legacy 与结构化混用 |
| `depleted` | `ObjectEntry` | `bool` | 数量归零（条目保留） |
| `accepted` / `reject_reason` | `LedgerEntry` | `bool` / `str` | 校验结果 |
| `world_state_seed` | `scene` | `dict` | 跨场继承的快照（不含 ledger） |
| `checkpoints` | `play_session.payload` | `list[{turn_id,label,created_at}]` | 手动存档点 |
| `root_id` | `play_session.payload` | `int` | 绑定 `theatre_turn` 根行 |
| `original_text` / `original_summary` | `quality["deslop"]` | `str` / `str\|None` | 引擎动手前的原稿 |
| `rounds` / `stop_reason` / `rounds_detail` | `quality["deslop"]` | `int` / `str` / `list` | 多轮收敛留痕 |
| `restored` / `restored_at` | `quality["deslop"]` | `bool` / `str` | 已还原留痕 |
| `synthesized_timeline` | `outline_proposal.payload` | `bool` | 时间线由分卷走向合成（非模型产出） |
| `base_fingerprint` | `outline_proposal.payload` | `str` | `story.fingerprint` 快照 |

### 6.3 错误码与 HTTP 状态（**统一用中文 detail**，沿用既有风格）

| HTTP | 场景 | detail 示例 |
| --- | --- | --- |
| 404 | 资源不存在 / 跨项目 | `找不到这部作品` / `找不到这段排演` |
| 409 | 前提已变 / CAS 失败 / 重复操作 | `正文已更新，请刷新后重试` / `这次请求编号已用于另一轮排演` / `这一段已经还原过，不能重复还原` |
| 422 | 参数不合法 / 状态机不允许 | `请扮演仍在场的角色。` / `提案越界写了章级细节：第3章、伏笔` |
| 502 | 模型失败 | `模型返回的行动或裁决不符合规则` |
| 503 | 未配置模型 | `请在模型设置里配置助手模型后再开演。` |

**纪律**：错误 detail **不得包含角色私密串**（`test_theatre.py:278` `assert "private" not in response.text and "secret" not in response.text`）。

### 6.4 状态机

| 对象 | 状态 | 转移 |
| --- | --- | --- |
| `ActionProposal` | `pending → approved → applied` / `pending → rejected` / `approved → stale` | 既有（`action_proposals.py:44-58`），**不改** |
| `play_session` | `active → sealed` | 封存后不可开新回合；可「另开一局」 |
| `outline_proposal` | `pending → accepted` / `pending → rejected` / `pending → superseded` | `accepted`/`rejected`/`superseded` 为终态 |
| `theatre_turn` | 无状态（append-only，`path` 不可变） | **不改** |
| 去 AI 味轮次 | `below_threshold` / `no_flagged` / `token_cap` / `guard_rejected:*` / `marginal_gain` / `max_rounds` | 终态写进 `stop_reason` |

### 6.5 类型定义放哪

| 层 | 位置 | 规则 |
| --- | --- | --- |
| 后端请求体 | `app/schemas.py::StrictRequest` 子类 | **必须** `extra="forbid"` |
| 后端内部数据结构 | 各模块内 `@dataclass(frozen=True)` | 不进 `models.py` |
| 后端 DB 模型 | `app/models.py` | **本项目零改动** |
| 前端 API 类型 | `frontend/src/api/types.ts`（通用）+ `frontend/src/api/theatre.ts`（文游专用） | **不新增类型文件** |
| 前端工具函数 | `frontend/src/utils/` | 纯函数，可 vitest 单测 |

### 6.6 前后端接口契约同步

| 约定 | 说明 |
| --- | --- |
| **单一真相源** | 后端 `play_world.to_payload()` / `parse_quality()` 的输出形状是唯一真相；前端 TS 接口**照抄字段名**（snake_case，不转 camelCase） |
| **新增键只增不改** | 后端加键 → 前端加可选字段；**永不重命名/删除已发布的键** |
| **`None` vs `{}` 语义** | `None` = 未检测/无数据；`{}` = 查过且为空。**不得互换**（`parse_quality` 既有纪律） |
| **契约测试** | 每个新端点至少一条「响应键集合 == TS 接口键集合」的前端 vitest 断言 |
| **口径一致性** | 世界状态的「折叠」逻辑**只存在于后端**；前端不得再实现第二套（B8） |

### 6.7 测试纪律（铁律 6 的落地）

| 类别 | 要求 |
| --- | --- |
| 护栏类 | **双向测试**：达标采纳 + 不达标保留原稿（去 AI 味、物品数量、检定、提案闸） |
| 临时文件 | 一律 `tmp_path` / `tempfile`，**不写死 `<temp>` 路径** |
| 门禁 | `export PYTEST_DEBUG_TEMPROOT=<全新空目录>` + `python -m pytest -p no:cacheprovider --basetemp=<全新目录> --junitxml=<路径>`；**只从 XML 读** `tests/failures/errors/skipped` |
| 不伪造 | 不放宽断言、不加 `skip`、不改既有测试的期望值 |
| 源码级断言 | 删除类改动（如删 4 条正则）必须有「源码中已不存在」的断言（V2） |
| 回归基线 | 改动 `build_report` 等既有返回形状时，必须有「与改造前逐字节相同」的断言 |

---

## 7. 附录

### 7.1 门禁命令（每批次收口必跑，逐字执行）

```bash
cd "C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce"

# 1) 全新空目录（铁律 5）
export PYTEST_DEBUG_TEMPROOT="$(mktemp -d)"
BASETEMP="$(mktemp -d)"

# 2) 全量 + XML
python -m pytest -p no:cacheprovider --basetemp="$BASETEMP" \
  --junitxml="reports/gate-<批次号>.xml"

# 3) 只从 XML 读数（不用终端最后一行、不用退出码）
python - <<'PY'
import xml.etree.ElementTree as ET, sys
root = ET.parse("reports/gate-<批次号>.xml").getroot()
s = root if root.tag == "testsuite" else root.find("testsuite")
print(f"tests={s.get('tests')} failures={s.get('failures')} "
      f"errors={s.get('errors')} skipped={s.get('skipped')}")
PY

# 4) 零 DDL 复核
git diff --stat backend/app/models.py backend/app/db.py     # 必须为空

# 5) 不 push
```

**报数格式**：`5766 口径 · HEAD <sha> · tests=… failures=… errors=… skipped=…`

### 7.2 关键类图

```mermaid
classDiagram
    class WorldState {
        +str version
        +dict~kind,dict~target,ObjectEntry~~ objects
        +tuple~LedgerEntry~ ledger
        +int|None checkpoint
        +int turn_count
        +tuple~LedgerEntry~ dropped
    }
    class ObjectEntry {
        +str kind
        +str target
        +str|dict after
        +str reason
        +int turn_id
        +int seq
        +str origin
        +str origin_ref
        +bool mixed
        +bool depleted
    }
    class LedgerEntry {
        +int turn_id
        +int seq
        +str kind
        +str target
        +str|dict|None before
        +str|dict after
        +str reason
        +bool accepted
        +str reject_reason
    }
    class PlayWorld {
        +empty_state() WorldState
        +aggregate(turns, scene) WorldState
        +apply_turn(prior, turn, scene, secrets) WorldState
        +validate_changes(changes, known, secrets) tuple
        +known_objects(scene, prior) dict
        +to_payload(state) dict
        +from_payload(payload, fallback_turns) WorldState
        +render_for_prompt(state, limit) dict
        +project_public(state, private_values) dict|None
        +seed_for_inherit(prev, from_turn_id, chapter) dict
    }
    class StateChange {
        +str kind
        +str target
        +str before
        +str after
        +str reason
        +str|None op
        +int|None qty
        +str unit
        +str|None owner
    }
    class Rules {
        +tuple~str~ attributes
        +dict~str,int~ dc_table
        +int default_dc
        +str source
    }
    class ActorState {
        +str name
        +dict~str,int~ attributes
        +dict~str,int~ skills
        +bool attributes_missing
    }
    class CheckResult {
        +int roll
        +int difficulty
        +bool success
        +int modifier
        +str|None attribute
        +str|None skill
        +dict breakdown
    }
    class TabletopRuleset {
        +load_rules(engine_cards) Rules
        +load_actor_state(seat, cards) ActorState
        +resolve_check(roll, actor, state, rules, attr, skill, dc) CheckResult
        +apply_growth(state, result, rules) ActorState
    }
    class Span {
        +str rule_id
        +str label
        +str category
        +str severity
        +tuple~int,int~ span
        +str sentence
        +int paragraph
        +str granularity
    }
    class AiFlavorCatalog {
        +locate(text, rule_id) list~Span~
        +locate_all(text) list~Span~
        +sentence_spans(text) list~tuple~
        +paragraph_spans(text) list~tuple~
        +flag_label(rule_id) str
        +scan(text, reference_texts) dict
    }
    class Proposal {
        +str answer
        +ProposalOverview overview
        +list~ProposalVolume~ volumes
    }
    class OutlineProposal {
        +parse_proposal(raw) Proposal
        +scan_detail_leak(proposal) list~str~
        +generate(provider, context, attempts) tuple
        +to_architecture(proposal) dict
    }

    WorldState "1" *-- "many" ObjectEntry : objects
    WorldState "1" *-- "many" LedgerEntry : ledger/dropped
    PlayWorld ..> WorldState : produces
    PlayWorld ..> StateChange : consumes
    TabletopRuleset ..> Rules : uses
    TabletopRuleset ..> ActorState : reads/writes
    TabletopRuleset ..> CheckResult : produces
    AiFlavorCatalog "1" *-- "many" Span : produces
    OutlineProposal ..> Proposal : validates
```

### 7.3 关键调用流

```mermaid
sequenceDiagram
    participant FE as 前端 TheatreView
    participant RT as routers/theatre.py
    participant TH as generation/theatre.py
    participant PW as generation/play_world.py
    participant LLM as Provider
    participant DB as AssistantMessage

    Note over FE,DB: ① 续演一轮（B2 注入 + B9 校验 + 落库）
    FE->>RT: POST /api/projects/{pid}/theatre {parent_id, event, player?, move?}
    RT->>RT: branch(db, pid, parent) → scene, rounds（path 祖先链）
    RT->>PW: from_payload(scene.world_state_seed / 上一回合 world_state, fallback_turns=rounds)
    PW-->>RT: WorldState(prior)
    RT->>TH: advance(provider, scene, rounds, event, player, move)
    TH->>PW: aggregate(rounds, scene) → world_before
    TH->>PW: render_for_prompt(world_before)
    PW-->>TH: public["world_state"]（聚合快照，不含 hook/secret/plans）
    TH->>LLM: ask(ACTOR + actor_rule, {public, self, memory, past, plans})
    LLM-->>TH: Decision
    TH->>LLM: ask(HOST + host_rule, public, schema)
    LLM-->>TH: Result{consequence, hook, end, changes[]}
    TH-->>RT: round dict
    RT->>PW: apply_turn(world_before, {changes}, scene, secrets)
    PW->>PW: validate_changes → (accepted, dropped)  [R1–R12]
    PW->>PW: compute_after（数量运算 / legacy 分支）
    PW-->>RT: WorldState(after) + dropped
    RT->>DB: add(Message(kind="theatre_turn", payload={path, round, scene?}))
    RT->>DB: flush() → row.id
    RT->>DB: row.payload["world_state"] = to_payload(after); round["dropped"] = [...]
    RT->>DB: commit()
    RT-->>FE: branch(...) + world_state

    Note over FE,DB: ② 写手投影（B4，只追加）
    FE->>TH: writer_snapshot(db, pid, round_id)
    TH->>TH: path 链校验（:141-158，不改）+ private_values（:165-175，不改）
    TH->>PW: from_payload(payload.world_state, fallback_turns=public_rounds)
    TH->>PW: project_public(world, private_values)
    PW-->>TH: dict | None
    TH->>TH: safe["world_state"] = ...; content_hash
    TH-->>FE: snapshot

    Note over FE,DB: ③ 去 AI 味多轮（A4）+ 还原（A6）
    FE->>RT: （生成链路内部）engine._deslop_guard
    RT->>PW: catalog.scan(text) / locate_all(text)
    loop rounds < deslop_max_rounds
        RT->>LLM: deslop_rewrite_once(provider, text, flagged)
        LLM-->>RT: candidate
        RT->>RT: 护栏（字数/段数/对白/strict/总分）
        RT->>RT: gain < 10% → stop_reason=marginal_gain
    end
    RT-->>DB: quality["deslop"] = {rounds, stop_reason, original_text, original_summary}
    FE->>RT: POST /generations/{pid}/{gid}/deslop-restore {expected_text_version}
    RT->>DB: CAS UPDATE text/summary/quality_json WHERE text=cur AND quality_json=cur
    RT->>RT: rebuild_summary_tree(db, project, provider)
    RT-->>FE: {restored: true, text_version}
```

---

## 8. 待明确事项（PRD 与代码都推不出的点）

> **不含** PRD §5 已定稿的 12 项决策（Q1–Q12 / D1–D4）。

| # | 事项 | 我的判断 | 理由 | 影响面 |
| --- | --- | --- | --- | --- |
| **U1** | `list_messages(db, 1)` 是否会读到新增的 `play_session` / `outline_proposal` 行？ | **先实测再决定**。若会读到，则 `POST /theatre` **绝不自动建 session**（已按此设计）；若不会，可考虑自动建 | `tests/test_theatre.py:102,141,320` 断言 `assert not list_messages(db, 1)`。`list_messages` 的 kind 过滤逻辑未在本次取证范围内 | T2.1 的 `bind` 端点设计 |
| **U2** | 世界状态快照放 `theatre_turn.payload`（Y1）还是 `play_session.payload`（PRD 原意）？ | **放 `theatre_turn.payload`**（Y1） | 一局含分支树，单行快照无法表达多分支；`play_session` 每回合 UPDATE 与 append-only 纪律冲突 | B5 / B7 / B8 全部任务 |
| **U3** | `to_architecture()` 合成的时间线是否可接受？ | **可接受，但必须标注 `synthesized_timeline=True` 并在 UI 说明** | `Architecture.timeline` 必填是硬约束（§0-X5）。替代方案是「确认时再调一次模型只补 timeline」，但那会破坏 V5「不重复调用 architecture」的断言 | T4.1 |
| **U4** | `p_dialogue_explain` 从 `{0,60}` 收紧到 `{0,40}` 是否会漏判真实长对白？ | **按 catalog 的 `{0,40}` 统一**（PRD A2 要求消除两套漂移），但记为**已知行为变化** | catalog 版本是对齐参考语料调过的；deslop_guard 的 `{0,60}` 是无出处的手写值。已核对既有测试不依赖 60 | T1.4 |
| **U5** | 检定公式从 `roll >= difficulty` 改为 `roll + mod >= difficulty` 后，是否需要给作者一个「显示修正值」的 UI？ | **需要最小显示**：`public["check"]` 三字段不变，但回合流里应显示「掷骰 12 + 修正 3 = 15 vs DC 12」 | 玩家需要知道为什么成功/失败；`writer_snapshot` 只校验三字段，不禁止额外键 | T3.3 前端 |
| **U6** | `deslop_max_tokens_per_segment` 的默认值 | **131072**（与 `deslop_guard.py:218` 现有的 `max_tokens=131072` 一致） | PRD §5-Q2 只说「单段 token 上限 + N 轮硬顶」，没给数值。沿用现状最安全 | T1.5 |
| **U7** | 提案态「整份输出 ≤ 800 字」的计数字段 | `len(answer)+len(premise)+len(synopsis)+len(ending)+Σ(len(goal)+len(turn))`（**不含** `title`） | PRD §4.2 只说「≤ 800 字」；卷名不承载剧情，计入会让 8 卷的合法提案被误杀 | T4.1 |
| **U8** | 物品 `unit` 是否需要单位换算（张/份/箱）？ | **不做换算**，单位不同即拒绝（`unit_mismatch`） | 换算需要领域知识表，属新语义；PRD 未要求 | T3.2 |
| **U9** | `MAX_OBJECTS_IN_PROMPT = 40` 是否合适？ | **40**（可配） | 一局 20 回合 × 每回合 ≤8 条变更 = 理论上限 160 个对象；40 能覆盖绝大多数场景，超出时 `truncated` 提示 | T1.1 |
| **U10** | 前端是否需要「世界状态变更历史」面板（读 `ledger`）？ | **不做**（本期只做当前状态面板 B8） | PRD §3.9 未列；`ledger` 主要服务于审计与回放，前端展示属范围扩大 | — |
| **U11** | 提案态 `answer` 字段是否允许作者手改？ | **允许**（Q6 已定稿手改简介/走向；`answer` 是「给作者的话」，手改价值低但无害） | — | T4.1 |
| **U12** | `secrets` 过滤（R7）的最小长度阈值 | **≥ 3 字符**（沿用 `writer_snapshot:174` 的 `len(...) >= 3`） | 与既有秘密隔离口径一致；2 字秘密误杀风险高 | T1.1 / T1.2 |

---

## 9. 交付前自检清单

- [ ] 零 DDL：`git diff --stat backend/app/models.py backend/app/db.py` 为空
- [ ] 6 个坑（§0）全部已在实现中规避
- [ ] 3 处偏离（§1.4 Y1–Y3）已向 team-lead 报备
- [ ] 34 条规则逐条有 `locate()` 断言；`p_para_cv` 恒空
- [ ] 4 条硬编码正则已删且有源码级断言
- [ ] `build_report()` 返回形状回归基线断言通过
- [ ] 世界状态 schema v1 字段级冻结（§3.2）
- [ ] B2 与 B9 在同一任务（T1.2）
- [ ] B4 只追加，`path` 校验与秘密隔离一行未改
- [ ] 掷骰仍在 `theatre.advance()`、恰好一次、默认 DC=12
- [ ] `action_proposals.py` 三条模块级 assert 通过
- [ ] 每批次各跑一次全量门禁，XML 读数
- [ ] 未 `git push`、未 `commit --amend`、未 `reset --hard`、未 `checkout --`
